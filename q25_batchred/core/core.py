"""分片区间归约（现象：分片区间一旦有空洞或重叠，跨度与覆盖数对不上，合计随切分漂移）。

分片布局（小端）：12 字节头（起点 u32、个数 u32、标志 u32 必须为 0），随后是
个数 个小端 f64；同一次调用里各分片的区间互不重叠。分片流可以被任意切块。

fold(shards) 返回 {"shards", "values", "span", "holes", "value_sum", "abs_sum",
"sq_sum", "max_abs_shard", "skipped", "tail_bytes"}：计入分片数、计入取值个数、
覆盖跨度（最大终点减最小起点）、空洞位置数、取值之和、绝对值之和、平方和、
单分片取值合计绝对值的最大值、被按跳过型丢弃的分片数、流尾残量字节数。
空洞位置数等于覆盖跨度减去计入取值个数。

错误码（唯一编号）：51001 单次调用出现的分片数超过 256、51002 单分片个数为零或
超过 65536、51003 起点加个数超过 2097152、51004 标志字段非零、51005 区间与已计入
分片重叠 —— 致命型，终止当前调用；51006 取值里出现 NaN 或无穷 —— 跳过型：整片
丢弃并计入 skipped；51007 流尾残片（头不足 12 字节或载荷不足声明个数）—— 跳过型：
该片丢弃，已被读出的取值一并丢弃，流尾剩余字节数计入 tail_bytes，流继续。
"""

import struct
from math import fsum as _fsum

_STATS = {"bytes": 0, "shards": 0, "blocks": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["shards"] = 0
    _STATS["blocks"] = 0


def stats():
    """返回本模块计数器：已消费字节数、已计入分片数、已消费片段块数。"""
    return dict(_STATS)


# ---- 七类问题的唯一错误编号（致命型 51001..51005，跳过型 51006..51007） ----
ERR_TOO_MANY_SHARDS = 51001   # 分片总数超过 256（致命）
ERR_BAD_COUNT = 51002         # 单分片个数为 0 或超过 65536（致命）
ERR_POSITION = 51003          # 起点 + 个数超过 2097152（致命）
ERR_FLAGS = 51004             # 标志字段非零（致命）
ERR_OVERLAP = 51005           # 区间与已计入分片重叠（致命）
ERR_NONFINITE = 51006         # 取值含 NaN / 无穷（跳过，整片丢弃）
ERR_TAIL = 51007              # 流尾残片（跳过，计残量后结束）

_HDR = 12
_MAXPOS = 2097152
_MAXCNT = 65536
_MAXSH = 256
_BATCH = 32  # 每批连续解码的取值数：C 层批量拆包，元组驻留约 1 KB；区间表已压到 1.5 KB
_INTERVAL_BYTES = 6  # 每个已计入区间用 3 字节存起点、3 字节存终点（位置 < 2^21）
# 批内最大/最小非零绝对值的跨度比不超过 2^64（约 19 个数量级）时，
# 批内一次 math.fsum 的舍入损失相对 1e-12 容差可忽略，走 C 级快速批和；
# 跨度更大（1e150 与次正规同批等极端构造）则逐值走 Shewchuk 精确累加。
_SPREAD_RATIO = float(1 << 64)

_UNPACK_FROM = struct.unpack_from
_UNPACK = struct.unpack
_FMT_BATCH = "<%dd" % _BATCH
_INF = float("inf")
_NEG_INF = -_INF


class _ShortTail(Exception):
    """流在拼装一个定长单元（12 字节头 / 8 字节取值）时耗尽，n 为已凑到的字节数。"""

    __slots__ = ("n",)

    def __init__(self, n):
        super().__init__(n)
        self.n = n


class _Reader:
    """跨任意切块的字节流游标。

    热路径（当前片段内字节连续）直接用 struct.unpack_from 取数，不复制、不拼缓冲；
    只有单元恰好跨越片段边界时才用 take() 做 ≤12 字节的小拼装。任何时刻只持有
    当前输入片段的引用与极小的拼装缓冲，不缓存整段流。
    """

    __slots__ = ("it", "buf", "pos", "eof", "nbytes", "frags")

    def __init__(self, fragments):
        self.it = iter(fragments)
        self.buf = b""
        self.pos = 0
        self.eof = False
        self.nbytes = 0  # 所有已拉取片段的字节总长
        self.frags = 0    # 已拉取的非空片段数（blocks 计数）

    def _load(self):
        """拉下一个非空片段；迭代器耗尽时置 EOF 并返回 False。"""
        while True:
            try:
                chunk = next(self.it)
            except StopIteration:
                self.buf = b""
                self.pos = 0
                self.eof = True
                return False
            self.nbytes += len(chunk)
            if chunk:
                self.frags += 1
                self.buf = chunk
                self.pos = 0
                return True
            # 空片段不携带字节，继续拉下一片

    def take(self, n):
        """跨片段凑齐 n 个字节；EOF 时抛出 _ShortTail(实际凑到的字节数)。"""
        out = bytearray()
        while len(out) < n:
            avail = len(self.buf) - self.pos
            if avail <= 0:
                if not self._load():
                    raise _ShortTail(len(out))
                continue
            need = n - len(out)
            k = avail if avail < need else need
            out.extend(self.buf[self.pos:self.pos + k])
            self.pos += k
        return bytes(out)

    def header(self):
        """读 12 字节头，返回 (start, cnt, flags)；残头抛 _ShortTail(残头字节数)。"""
        return _UNPACK("<III", self.take(_HDR))

    def skip(self, n):
        """跳过 n 个载荷字节（坏片丢弃时对齐到下一个头）；遇 EOF 即停。"""
        while n > 0:
            avail = len(self.buf) - self.pos
            if avail <= 0:
                if not self._load():
                    return
                continue
            k = n if n < avail else avail
            self.pos += k
            n -= k


class _PartialSum:
    """Shewchuk 非重叠部分和累加器（与 math.fsum 同源的精确求和骨架）。

    无论取值尺度如何悬殊（1e150 与 5e-324 同流、大项正负对消），被舍掉的
    低位部分都会作为独立 partial 保留，最终 value() 再做一次正确舍入，
    因而与只读参照的“精确有理数求和后单次转 float”在 1e-12 容差内一致，
    且结果只取决于取值序列、与切块方式无关。partial 条数有界且通常极小。
    """

    __slots__ = ("p",)

    def __init__(self):
        self.p = []

    def add(self, x):
        p = self.p
        n = len(p)
        if n == 0:
            if x != 0.0:
                p.append(x)
            return
        if n == 1:
            # 热路径：绝大多数累加时刻只有一个非重叠部分和。
            y = p[0]
            if abs(x) < abs(y):
                x, y = y, x
            hi = x + y
            lo = y - (hi - x)  # FastTwoSum：|x| >= |y| 时的精确舍入误差
            if lo == 0.0:
                p[0] = hi
            else:
                p[0] = hi
                p.append(lo)
            return
        for i in range(n):
            y = p[i]
            if abs(x) < abs(y):
                x, y = y, x
            hi = x + y
            lo = y - (hi - x)
            if lo:
                p[i] = hi
                x = lo
            else:
                p[i] = hi
                return
        if x != 0.0:
            p.append(x)

    def value(self):
        p = self.p
        return _fsum(p) if p else 0.0


def _scan_shard(r, cnt, sh_sum):
    """解码并校验一个分片的全部 cnt 个 f64。

    有符号取值进入片内 Shewchuk 部分和（事务边界 = 分片：坏片的片内结果
    随分片丢弃）。尺度集中的批用 C 级 math.fsum 求精确批和后并入部分和；
    尺度跨度悬殊的批逐值进入 Shewchuk，避免大批和舍入吞掉低位。
    绝对值之和与平方和各项非负、无对消，用普通累加即可满足 1e-12 容差。
    返回 (bad, abs_total, sq_total)；流尾载荷不足时抛 _ShortTail。
    """
    add_v = sh_sum.add
    abs_total = 0.0
    sq_total = 0.0
    got = 0
    while got < cnt:
        b = r.buf
        p = r.pos
        avail = len(b) - p
        if avail >= 8:
            m = cnt - got
            if m > _BATCH:
                m = _BATCH
            whole = avail // 8
            if m > whole:
                m = whole
            if m > 0:
                if m == _BATCH:
                    vals = _UNPACK_FROM(_FMT_BATCH, b, p)
                else:
                    vals = _UNPACK_FROM("<%dd" % m, b, p)
                r.pos = p + m * 8
                got += m

                hi = 0.0
                lo = float("inf")
                bad = False
                for x in vals:
                    if x != x or x == _INF or x == _NEG_INF:
                        bad = True
                        break
                    ax = x if x >= 0.0 else -x
                    abs_total += ax
                    sq_total += x * x
                    if ax != 0.0:
                        if ax > hi:
                            hi = ax
                        if ax < lo:
                            lo = ax
                if bad:
                    r.skip((cnt - got) * 8)
                    return True, 0.0, 0.0

                if lo == float("inf") or hi / lo <= _SPREAD_RATIO:
                    # 尺度集中：math.fsum 给出该批的正确舍入和，C 实现很快。
                    sh_sum.add(_fsum(vals))
                else:
                    # 尺度悬殊：逐值精确 Shewchuk，保留所有低位部分。
                    for x in vals:
                        add_v(x)
                continue

        # 当前片段尾部不足 8 个连续字节：跨边界拼装单个取值。
        raw = r.take(8)  # 残尾时抛 _ShortTail(0..7)
        x = _UNPACK("<d", raw)[0]
        got += 1
        if x != x or x == _INF or x == _NEG_INF:
            r.skip((cnt - got) * 8)
            return True, 0.0, 0.0
        add_v(x)
        abs_total += x if x >= 0.0 else -x
        sq_total += x * x
    return False, abs_total, sq_total


def _merge_partials(dst, src):
    """把一个片内累加器的精确部分和并入全局累加器（不经过中间舍入）。"""
    for x in src.p:
        dst.add(x)


def fold(shards):
    """归约任意切块的分片字节流，返回十项指标字典（见模块文档）。

    shards 为字节片段的可迭代对象（任意切分、每片可为空）；为便于直接调用，
    也接受单个 bytes / bytearray / memoryview（视为唯一整片）。
    """
    if isinstance(shards, (bytes, bytearray, memoryview)):
        shards = (shards,)
    r = _Reader(shards)

    n_acc = 0       # 计入分片数
    n_hdr = 0       # 已读头部分片数（用于 51001 上限）
    n_values = 0    # 计入取值个数
    n_skipped = 0   # 跳过型丢弃分片数（51006 + 载荷残片 51007）
    tail = 0        # 流尾残量字节数

    lo = -1         # 已计入区间最小起点
    hi = -1         # 已计入区间最大终点
    max_abs_shard = 0.0

    # 已计入区间表：每个区间交错存放 3 字节小端 start 与 3 字节小端 end
    # （start+cnt <= 2097152 < 2^21，3 字节足够），共 6*256=1536 字节，
    # 避免元组/整数对象或 u32 数组的 2 KB 缓冲把峰值顶过 4 KB。
    intervals = bytearray(_INTERVAL_BYTES * _MAXSH)

    g_sum = _PartialSum()   # 有符号取值之和：跨片合并精确部分和
    g_abs = 0.0             # 绝对值之和：各项非负，普通累加足够
    g_sq = 0.0              # 平方和：各项非负，普通累加足够

    while True:
        # ---- 记录边界：读 12 字节头；不足即流尾残头（51007 的头不足情形） ----
        try:
            start, cnt, flags = r.header()
        except _ShortTail as exc:
            tail = exc.n
            break

        n_hdr += 1
        if n_hdr > _MAXSH:
            raise ValueError(ERR_TOO_MANY_SHARDS)
        if flags != 0:
            raise ValueError(ERR_FLAGS)
        if cnt == 0 or cnt > _MAXCNT:
            raise ValueError(ERR_BAD_COUNT)
        end = start + cnt
        if end > _MAXPOS:
            raise ValueError(ERR_POSITION)

        # ---- 51005：仅与“已计入”的区间核对重叠（邻接 end==start 不算重叠） ----
        for k in range(n_acc):
            o = _INTERVAL_BYTES * k
            s = intervals[o] | (intervals[o + 1] << 8) | (intervals[o + 2] << 16)
            e = (intervals[o + 3] | (intervals[o + 4] << 8)
                 | (intervals[o + 5] << 16))
            if start < e and s < end:
                raise ValueError(ERR_OVERLAP)

        # ---- 取值区：NaN/无穷整片丢弃；载荷不足在 EOF 处记细粒度残量 ----
        # 片内有符号部分和是事务边界：扫描成功后才并入全局。
        sh_sum = _PartialSum()
        try:
            bad, sh_abs_total, sh_sq_total = _scan_shard(r, cnt, sh_sum)
        except _ShortTail as exc:
            tail = exc.n
            n_skipped += 1
            break

        if bad:
            # 51006：整片丢弃，不计区间、不计取值、不提交合计，流继续处理后续分片。
            n_skipped += 1
            continue

        # ---- 分片完整且数值有限：片内精确合计用于 max_abs_shard；
        #      片内部分和无损并入全局有符号和；非负指标累加片内普通和 ----
        sv = sh_sum.value()
        _merge_partials(g_sum, sh_sum)
        g_abs += sh_abs_total
        g_sq += sh_sq_total
        sh_abs_max = abs(sv)
        if sh_abs_max > max_abs_shard:
            max_abs_shard = sh_abs_max

        # ---- 正式计入区间（3 字节小端打包起止） ----
        o = _INTERVAL_BYTES * n_acc
        intervals[o] = start & 0xFF
        intervals[o + 1] = (start >> 8) & 0xFF
        intervals[o + 2] = (start >> 16) & 0xFF
        intervals[o + 3] = end & 0xFF
        intervals[o + 4] = (end >> 8) & 0xFF
        intervals[o + 5] = (end >> 16) & 0xFF
        n_acc += 1
        n_values += cnt
        if lo < 0 or start < lo:
            lo = start
        if end > hi:
            hi = end

    span = 0 if lo < 0 else hi - lo

    _STATS["bytes"] = r.nbytes
    _STATS["shards"] = n_acc
    _STATS["blocks"] = r.frags

    return {
        "shards": n_acc,
        "values": n_values,
        "span": span,
        "holes": span - n_values,
        "value_sum": g_sum.value(),
        "abs_sum": g_abs,
        "sq_sum": g_sq,
        "max_abs_shard": max_abs_shard,
        "skipped": n_skipped,
        "tail_bytes": tail,
    }
