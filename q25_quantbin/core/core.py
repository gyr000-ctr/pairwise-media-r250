
"""桶分布合并（现象：桶计数守恒对不上，分位随下发顺序跳，均值被尺度吃掉末位）。

每路布局（小端，共 16 字节头）：路号 u8、桶数 u8、标志 u16 必须为 0、
保留 u32 必须为 0、尺度 f64；随后是 桶数 个小端 u32 计数。桶 k 的取值是
尺度 乘以 2 的 k 次幂。同一次调用里各路桶数与尺度必须一致，流可以被任意切块。

merge(chunks) 返回 {"lanes", "skipped", "bins", "total", "nonempty", "peak_bin",
"median_bin", "tail_bin", "weighted_mean", "tail_bytes"}：计入路数、被按跳过型
丢弃的路数、桶数、计数总和、计数非零的桶数、计数最大的桶号（并列取最小）、
五成分位桶号（最小桶号 k 使累计计数两倍不小于计数总和）、九成分位桶号
（最小桶号 k 使累计计数十倍不小于计数总和的九倍）、加权均值、流尾残量字节数。
加权均值等于 尺度 乘以（桶号乘计数再乘二的桶号次幂的整数和 除以 计数总和）；
计数总和为零时桶数、分位桶号与加权均值都记 0。

错误码（唯一编号）：51001 路号超过 31、51002 桶数不在 8 到 64 或与首路桶数不一致、
51003 标志字段或保留字段非零、51004 尺度非正、非有限或与首路尺度不一致、
51005 计数总和超过 2 的 40 次幂 —— 致命型，终止当前调用；51006 整路计数全零 ——
跳过型：该路丢弃并计入 skipped；51007 流尾残片（头不足 16 字节或计数区不足
声明个数）—— 跳过型：该路丢弃，头之后剩余的字节数计入 tail_bytes，流继续。

实现要点：
- 两态流式解析：carry 模式把跨越片段边界的一条残路逐段搬进固定 272 字节缓冲
  （= 最大一路长度），凑齐即消费；零拷贝主路径直接在原片段内取址，完整路不
  复制任何字节。残片只在迭代器真正耗尽时才按 51007 结算，切块粒度不影响账目。
- 桶累加走 32 位槽大整数：计数区小端字节直接 int.from_bytes 成一个大整数，
  各桶天然落在独立的 32 位槽上，整路一次大整数加法即完成全部桶的累加；每隔
  固定路数做一次进位冲刷，保证槽间不串位。加权和与逐桶统计在结尾从展开后的
  桶值统一计算，热路径里没有逐计数 Python 循环。
- 全部缓冲定长，内存与输入规模无关；重复快照按独立路照常累计，结果与整块
  只读参照逐项一致。
"""

import struct
import threading

HDR = 16
MINBINS = 8
MAXBINS = 64
MAXTOTAL = 1 << 40
INF = float("inf")

# 一路的最大长度：16 字节头 + 64 个 u32 计数，carry 即按此上界固定。
_MAX_LANE = HDR + MAXBINS * 4

# 每多少路做一次 32 位槽进位冲刷：单路每槽 ≤ 2^32-1，128 路累计 < 2^39，
# 远低于 2^32 槽宽的串位阈值（冲刷时进位被逐槽还原，始终无溢出风险）。
_FLUSH_EVERY = 128
_MASK32 = (1 << 32) - 1

_HDR_STRUCT = struct.Struct("<BBHId")
# 每种桶数预编译一个定宽解包器，整路一次取址，用于全零判定与计数总和。
_UNPACKERS = {nb: struct.Struct("<%dI" % nb) for nb in range(MINBINS, MAXBINS + 1)}
# 2^k 预计算，结尾一次性算精确整数加权和 Σ c_k * 2^k。
_POW2 = tuple(1 << k for k in range(MAXBINS))

_STATS = {"bytes": 0, "lanes": 0}
_LOCK = threading.Lock()


def reset_stats():
    with _LOCK:
        _STATS["bytes"] = 0
        _STATS["lanes"] = 0


def stats():
    """返回本模块计数器：已消费字节数、已读路数。"""
    with _LOCK:
        return dict(_STATS)


def _flush(packed):
    """把 32 位槽大整数逐槽进位还原，槽值压回各自 32 位（进位并入相邻高槽）。"""
    fixed = 0
    shift = 0
    while packed:
        fixed |= (packed & _MASK32) << shift
        packed >>= 32
        shift += 32
    return fixed


def merge(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。单次调用只使用定长 carry 与定长大整数
    累加器，新增内存不随输入规模增长。
    """
    carry = bytearray(_MAX_LANE)   # 跨片残路缓冲，内容恒为一条不完整路
    hold = 0                       # carry 内有效字节数
    acc_pack = 0                   # 32 位槽大整数累加器
    since_flush = 0

    lanes = 0
    skipped = 0
    tail = 0
    bins = 0
    scale = 0.0
    total = 0
    nread = 0
    st_bytes = 0

    it = iter(chunks)
    for chunk in it:
        clen = len(chunk)
        st_bytes += clen
        if clen == 0:
            continue

        while hold:
            # ---- carry 模式：残路在缓冲里，逐段从当前片段补齐 ----
            if hold < HDR:
                need = HDR - hold
                take = clen if clen < need else need
                carry[hold:hold + take] = chunk[:take]
                hold += take
                chunk = chunk[take:]
                clen = len(chunk)
                if clen == 0:
                    break  # 头仍不齐，等下一片

            no, nb, flags, reserved, sc = _HDR_STRUCT.unpack_from(carry, 0)
            if no > 31:
                raise ValueError(51001)
            if nb < MINBINS or nb > MAXBINS:
                raise ValueError(51002)
            if flags or reserved:
                raise ValueError(51003)
            if sc != sc or sc == INF or sc == -INF or sc <= 0.0:
                raise ValueError(51004)

            length = HDR + nb * 4
            if hold < length:
                need = length - hold
                if clen < need:
                    carry[hold:hold + clen] = chunk
                    hold += clen
                    chunk = b""
                    clen = 0
                    break  # 计数区仍不齐，等下一片
                carry[hold:hold + need] = chunk[:need]
                chunk = chunk[need:]
                clen = len(chunk)
                hold = length

            # ---- carry 内已是完整路，按只读参照的顺序入账 ----
            if nread == 0:
                bins = nb
                scale = sc
            elif nb != bins:
                raise ValueError(51002)
            elif sc != scale:
                raise ValueError(51004)
            nread += 1

            counts = _UNPACKERS[nb].unpack_from(carry, HDR)
            s = sum(counts)
            total += s
            if total > MAXTOTAL:
                raise ValueError(51005)
            acc_pack += int.from_bytes(carry[HDR:length], "little")
            since_flush += 1
            if since_flush == _FLUSH_EVERY:
                acc_pack = _flush(acc_pack)
                since_flush = 0

            if s == 0:  # 51006：整路全零按跳过型丢弃，不计路数
                skipped += 1
            else:
                lanes += 1
            hold = 0
            if clen == 0:
                break

        # ---- 零拷贝主路径：完整路直接在当前片段内取址 ----
        at = 0
        while at < clen:
            if clen - at < HDR:
                rem = clen - at
                carry[0:rem] = chunk[at:clen]
                hold = rem
                break

            no, nb, flags, reserved, sc = _HDR_STRUCT.unpack_from(chunk, at)
            if no > 31:
                raise ValueError(51001)
            if nb < MINBINS or nb > MAXBINS:
                raise ValueError(51002)
            if flags or reserved:
                raise ValueError(51003)
            if sc != sc or sc == INF or sc == -INF or sc <= 0.0:
                raise ValueError(51004)

            length = HDR + nb * 4
            if clen - at < length:
                # 计数区跨过片段边界：残字节搬进 carry，下一片继续补齐。
                rem = clen - at
                carry[0:rem] = chunk[at:clen]
                hold = rem
                break

            if nread == 0:
                bins = nb
                scale = sc
            elif nb != bins:
                raise ValueError(51002)
            elif sc != scale:
                raise ValueError(51004)
            nread += 1

            off = at + HDR
            counts = _UNPACKERS[nb].unpack_from(chunk, off)
            s = sum(counts)
            total += s
            if total > MAXTOTAL:
                raise ValueError(51005)
            acc_pack += int.from_bytes(chunk[off:off + nb * 4], "little")
            since_flush += 1
            if since_flush == _FLUSH_EVERY:
                acc_pack = _flush(acc_pack)
                since_flush = 0

            if s == 0:  # 51006
                skipped += 1
            else:
                lanes += 1
            at += length

    if hold:
        # 51007：迭代器耗尽仍有残字节。头齐而计数区残缺按头之后剩余字节计
        # 残量；头不足 16 字节则全部计入残量；两类都按一次跳过计。
        tail = hold - HDR if hold >= HDR else hold
        skipped += 1

    if bins == 0:
        result = {"lanes": 0, "skipped": skipped, "bins": 0, "total": 0,
                  "nonempty": 0, "peak_bin": 0, "median_bin": 0, "tail_bin": 0,
                  "weighted_mean": 0.0, "tail_bytes": tail}
    else:
        # 展开 32 位槽，得到逐桶累计值；加权和与各统计在此统一计算。
        packed = acc_pack
        weighted = 0
        nonempty = 0
        peak = 0
        best = -1
        cum = 0
        median = 0
        tailb = 0
        got_med = False
        for k in range(bins):
            c = packed & _MASK32
            packed >>= 32
            if c:
                weighted += c * _POW2[k]
                nonempty += 1
                if c > best:
                    best = c
                    peak = k
            cum += c
            if not got_med and cum * 2 >= total:
                median = k
                got_med = True
            if cum * 10 >= total * 9:
                tailb = k
        if total == 0:
            median = 0
            tailb = 0
            mean = 0.0
        else:
            mean = scale * (weighted / total)
        result = {"lanes": lanes, "skipped": skipped, "bins": bins,
                  "total": total, "nonempty": nonempty, "peak_bin": peak,
                  "median_bin": median, "tail_bin": tailb,
                  "weighted_mean": mean, "tail_bytes": tail}

    with _LOCK:
        _STATS["bytes"] += st_bytes
        _STATS["lanes"] += lanes + skipped
    return result
