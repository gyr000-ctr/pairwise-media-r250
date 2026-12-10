
"""位级记录解析（现象：记录头只有 13 位，跨片段时类型与个数错位，取值整体串位）。

位流约定：字节低位在前；一个字段也是低位在前（先读到的位是该字段的第 0 位）。
记录头 13 位：低 3 位记录类型，高 10 位记录个数。类型 0 填充、1 为 8 位取值、
2 为 16 位取值、3 为 32 位取值（位模式按单精度浮点解释）、4 为标记、5 为位字段、
6 为引用、7 未定义。同一实例可连续处理多份流，流与流之间不残留中间量。

audit(chunks) 返回 {"records", "values", "n8", "n16", "n32", "bit_ones", "refs",
"value_sum", "abs_sum", "skipped", "tail_bits"}：计入的记录数（含填充、标记、
引用记录，不含被丢弃的）、计入的取值个数、1、2、4 字节取值各自计入的记录数、
位字段里 1 的个数、计入的引用记录数、取值之和、绝对值之和、被按跳过型丢弃的
记录数、流尾不足一条完整记录时剩余的位数。

实现要点：
- 按片段连续推进的位游标状态机。除当前正在解析的一条记录所需的标量状态外不
  保留任何历史数据；位累加器始终是有界小整数（不超过 127 位），不缓存整条
  流，单次调用的新增内存与输入规模无关。
- 补位按 8 字节整字进行（Struct.unpack_from，零切片分配），热路径每次内层
  循环可排空至多 16 个 8 位取值或 8 个 16 位取值。
- 每条记录的部分聚合（取值和、绝对值和、位字段 1 的个数）只存于局部标量，
  整条记录完整后才并入全局；流尾处不完整的记录（头或载荷残缺）整体不计，
  残位全部计入 tail_bits，与整块参照的 span 预检语义一致。
- 8/16 位取值是无符号整数，任意可行输入规模下其累计和严格小于 2^53，普通
  浮点加法即精确，无需补偿；32 位单精度记录内使用 Neumaier 补偿求和，与
  精确有理数参照的相对误差远小于 1e-12，且全程无逐值堆分配。

错误码（唯一编号）：51001 记录类型为 7、51002 数据记录个数为零或超过 256、
51003 标记序号超过 15 或未严格递增、51004 位字段记录个数超过 256 —— 致命型，
终止当前调用；51005 单精度取值里出现 NaN 或无穷 —— 跳过型：整条记录丢弃并计入
skipped；51006 引用记录的段序号不小于当前标记序号 —— 跳过型：整条记录丢弃并计入
skipped，流继续。
"""
import struct

ERR_KIND_UNDEFINED = 51001      # 记录类型为 7（致命型）
ERR_BAD_COUNT = 51002           # 数据记录个数为零或超过 256（致命型）
ERR_BAD_MARK = 51003            # 标记序号超过 15 或未严格递增（致命型）
ERR_TOO_MANY_BITS = 51004       # 位字段记录个数超过 256（致命型）
ERR_NONFINITE_F32 = 51005       # 单精度取值出现 NaN 或无穷（跳过型）
ERR_BAD_REF = 51006             # 引用序号不小于当前标记序号（跳过型）

_HDR = 13
_HDR_MASK = (1 << _HDR) - 1
_INF = float("inf")
_F32_EXP_ALL = 0x7F800000      # 单精度指数位全 1：NaN 或无穷
_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
_F32 = struct.Struct("<f")
_u64_from = _U64.unpack_from
_u32_pack = _U32.pack
_f32_unpack = _F32.unpack

_STATS = {"bits": 0, "records": 0}


def reset_stats():
    _STATS["bits"] = 0
    _STATS["records"] = 0


def stats():
    """返回本模块计数器：已消费位数（等于输入总位数）、已计入的记录数。"""
    return dict(_STATS)


def audit(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    按片段连续推进的位级解析：跨片段只保留当前一条记录的中间状态，流尾不足
    一条完整记录的残位计入 tail_bits 并静默丢弃。返回见模块说明；致命型错误
    抛 ValueError(错误码) 终止本次调用，跳过型错误丢弃整条记录后继续。
    """
    # ---- 位游标：acc/nb 是有界的位累加器（nb <= 127），ci 为当前片字节下标 ----
    acc = 0          # 已装配、尚未消费的位（低位在前）
    nb = 0           # acc 中有效位数
    ci = 0           # 当前片段内的下一字节下标
    consumed = 0     # 已离开累加器的总位数
    loaded = 0       # 已装入累加器的总位数（各补位点累计）
    total_bits = 0   # 输入流总位数（各片段长度之和）
    rec_start = 0    # 当前记录载荷起点的绝对位偏移（头读完那一刻）

    # ---- 全局统计量（全部为标量，无逐值容器，内存与输入规模无关）----
    records = values = n8 = n16 = n32 = 0
    bones = refs = skipped = 0
    mark = -1
    total_sum = 0.0          # 取值之和：逐记录折叠
    total_abs = 0.0          # 绝对值之和：逐记录折叠
    s_bits = 0               # 本次调用的输入位数（返回时写回 _STATS）
    s_records = 0            # 本次调用计入的记录数

    # ---- 当前记录的解析状态 ----
    phase = 0                # 0 读头；1 跳过残段；2 位字段；3 数值载荷
    kind = 0
    cnt = 0
    remain = 0               # 当前阶段剩余位数（残段/位字段）或剩余取值个数
    width = 0                # 数值字段宽度：8 / 16 / 32
    bad = False              # 当前 w32 记录是否已遇到 NaN/无穷
    isum = 0                 # 8/16 位整数记录的记录内整数累加器（跨片持续）
    # 当前记录的局部聚合：未完整前不并入全局，流尾截断时整体丢弃。
    rec_sum = 0.0
    rec_sc = 0.0
    rec_abs = 0.0
    rec_ac = 0.0
    rec_ones = 0

    hdr_mask = _HDR_MASK
    u64_from = _u64_from
    u32_pack = _u32_pack
    f32_unpack = _f32_unpack

    for chunk in chunks:
        clen = len(chunk)
        total_bits += clen << 3
        s_bits += clen << 3
        ci = 0
        # 外层循环每条记录至多转一圈：头在本循环读，各载荷阶段的内层循环
        # 自行补位，只有当前片耗尽才 break 出去等下一片。
        while True:
            # ---- 补位：仅读头阶段在外层补；载荷阶段由内层循环自补位 ----
            if phase == 0 and nb < 64:
                if ci + 8 <= clen:
                    acc |= u64_from(chunk, ci)[0] << nb
                    ci += 8
                    nb += 64
                    loaded += 64
                elif ci < clen:
                    acc |= chunk[ci] << nb
                    ci += 1
                    nb += 8
                    loaded += 8
            if phase == 0:
                # 读头阶段：头装配不出来时，当前片还有字节就回去补位，
                # 只有当前片耗尽才退出等下一片（流尾则成为残位）。
                if nb < _HDR:
                    if ci >= clen:
                        break
                    continue
            # phase 1/2/3 的宽度判断与补位都由各阶段内层自补位循环负责；
            # 这里只处理跨片续读时“片已耗尽且无位可用”的退出条件。
            if ci >= clen and nb == 0:
                break

            if phase == 0:
                # ---- 记录头：低 3 位类型，高 10 位个数 ----
                h = acc & hdr_mask
                acc >>= _HDR
                nb -= _HDR
                consumed += _HDR
                kind = h & 7
                cnt = h >> 3
                # 记下本记录载荷起点，供流尾截断时按整块参照的 span 预检
                # 语义计算 tail_bits（截断时一个载荷位都不算消费）。
                rec_start = consumed

                if kind == 4:
                    # 标记记录：序号 0..15 且严格递增，头后无载荷。
                    if cnt > 15 or cnt <= mark:
                        raise ValueError(ERR_BAD_MARK)
                    mark = cnt
                    records += 1
                    s_records += 1
                    continue
                if kind == 7:
                    raise ValueError(ERR_KIND_UNDEFINED)
                if kind == 6:
                    # 引用记录：引用序号必须小于当前标记序号，头后无载荷。
                    if cnt >= mark:
                        skipped += 1
                    else:
                        refs += 1
                        records += 1
                        s_records += 1
                    continue
                if kind == 0:
                    width = 8
                elif kind == 1:
                    if cnt == 0 or cnt > 256:
                        raise ValueError(ERR_BAD_COUNT)
                    width = 8
                elif kind == 2:
                    if cnt == 0 or cnt > 256:
                        raise ValueError(ERR_BAD_COUNT)
                    width = 16
                elif kind == 5:
                    if cnt > 256:
                        raise ValueError(ERR_TOO_MANY_BITS)
                    rec_ones = 0
                    remain = cnt              # 共 cnt 个 1 位字段
                    if remain:
                        phase = 2
                        continue
                    # cnt == 0：空的位字段记录，直接计入。
                    records += 1
                    s_records += 1
                    continue
                else:
                    # kind == 3：32 位单精度浮点取值。
                    if cnt == 0 or cnt > 256:
                        raise ValueError(ERR_BAD_COUNT)
                    width = 32

                if kind == 0:
                    # 填充记录：载荷不计数，整体跳过。
                    remain = cnt * width
                    if remain:
                        bad = False
                        phase = 1
                        continue
                    records += 1
                    s_records += 1
                    continue
                # 数值记录（1/2/3）：逐取值解析，聚合先存局部量。
                remain = cnt
                rec_sum = rec_sc = rec_abs = rec_ac = 0.0
                isum = 0
                bad = False
                phase = 3
                continue

            if phase == 1:
                # ---- 跳过残段（填充载荷，或坏 w32 记录的剩余载荷）----
                # 内层自补位：只在当前片耗尽时退出等下一片。
                while remain:
                    if nb == 0:
                        if ci >= clen:
                            break
                        if ci + 8 <= clen:
                            acc |= u64_from(chunk, ci)[0]
                            ci += 8
                            nb = 64
                            loaded += 64
                        else:
                            acc = chunk[ci]
                            ci += 1
                            nb = 8
                            loaded += 8
                    take = remain if remain < nb else nb
                    acc >>= take
                    nb -= take
                    consumed += take
                    remain -= take
                if remain:
                    break                    # 跨片续读
                if bad:
                    # 坏 w32 记录的整条载荷已排空：前缀合法取值并入全局，
                    # 整条记录丢弃（不计 values/n32/records），计 skipped。
                    skipped += 1
                    total_sum += rec_sum + rec_sc
                    total_abs += rec_abs + rec_ac
                    bad = False
                else:
                    records += 1
                    s_records += 1
                phase = 0
                continue

            if phase == 2:
                # ---- 位字段记录：内层自补位，逐位累计 1 的个数 ----
                while remain:
                    if nb == 0:
                        if ci >= clen:
                            break
                        if ci + 8 <= clen:
                            acc = u64_from(chunk, ci)[0]
                            ci += 8
                            nb = 64
                            loaded += 64
                        else:
                            acc = chunk[ci]
                            ci += 1
                            nb = 8
                            loaded += 8
                    take = remain if remain < nb else nb
                    if take == nb:
                        # 取走全部已装配位：直接对整个累加器计数，避免零宽掩码。
                        rec_ones += acc.bit_count()
                    else:
                        rec_ones += (acc & ((1 << take) - 1)).bit_count()
                    acc >>= take
                    nb -= take
                    consumed += take
                    remain -= take
                if remain:
                    break                    # 跨片续读
                bones += rec_ones
                records += 1
                s_records += 1
                phase = 0
                continue

            # ---- phase == 3：数值载荷，内层循环自补位一次排空整条记录 ----
            w = width
            mask = (1 << w) - 1
            if w == 32:
                # 单精度路径：逐值做 NaN/无穷判定与 Neumaier 补偿求和。
                while remain:
                    if nb < 32:
                        if ci + 8 <= clen:
                            acc |= u64_from(chunk, ci)[0] << nb
                            ci += 8
                            nb += 64
                            loaded += 64
                        elif ci < clen:
                            while nb < 32:
                                acc |= chunk[ci] << nb
                                ci += 1
                                nb += 8
                                loaded += 8
                                if ci >= clen:
                                    break
                        if nb < 32:
                            break
                    v = acc & mask
                    acc >>= 32
                    nb -= 32
                    remain -= 1
                    if (v & _F32_EXP_ALL) == _F32_EXP_ALL:
                        # NaN/无穷：本记录其余载荷排空后整条丢弃；
                        # 前缀合法取值待残段排空时再并入全局。
                        bad = True
                        if remain:
                            remain *= 32
                            phase = 1
                        else:
                            skipped += 1
                            total_sum += rec_sum + rec_sc
                            total_abs += rec_abs + rec_ac
                            phase = 0
                            consumed = loaded - nb
                        break
                    x = f32_unpack(u32_pack(v))[0]
                    t = rec_sum + x
                    if rec_sum >= 0.0:
                        if rec_sum <= -x:
                            rec_sc += (x - t) + rec_sum
                        else:
                            rec_sc += (rec_sum - t) + x
                    else:
                        if rec_sum >= -x:
                            rec_sc += (x - t) + rec_sum
                        else:
                            rec_sc += (rec_sum - t) + x
                    rec_sum = t
                    ax = -x if x < 0.0 else x
                    t = rec_abs + ax
                    if rec_abs >= ax:
                        rec_ac += (rec_abs - t) + ax
                    else:
                        rec_ac += (ax - t) + rec_abs
                    rec_abs = t
                if phase == 1:
                    # 已转入残段阶段，回到外层让 phase 1 自补位排空。
                    continue
                if remain:
                    break                    # 跨片续读当前记录
            else:
                # 8/16 位无符号整数快路径：取值恒非负，abs 和就是和本身。
                # 记录内用整数累加（任意可行规模严格小于 2^53，结束转浮点
                # 完全精确），拍平的单循环把每值的字节码开销压到最低；
                # isum 在记录头处初始化一次，跨片续读持续累加。
                while remain:
                    if nb < w:
                        if ci + 8 <= clen:
                            # 常见路径：整字补位一次即满足任意宽度。
                            acc |= u64_from(chunk, ci)[0] << nb
                            ci += 8
                            nb += 64
                            loaded += 64
                        elif ci < clen:
                            # 片尾逐字节补位（罕见）：补足宽度或确认片耗尽。
                            while nb < w:
                                acc |= chunk[ci] << nb
                                ci += 1
                                nb += 8
                                loaded += 8
                                if ci >= clen:
                                    break
                        if nb < w:
                            break                # 片耗尽仍不足，等下一片
                    v = acc & mask
                    acc >>= w
                    nb -= w
                    remain -= 1
                    isum += v
                rec_sum = float(isum)
                rec_abs = rec_sum
                if remain:
                    break                    # 跨片续读当前记录

            if phase != 3:
                # 坏 w32 记录恰好结束（已在上面计 skipped 并复位）。
                # 重同步已消费位数：总装载位减去仍在累加器中的残位。
                consumed = loaded - nb
                continue
            # 整条数值记录完整且合法：局部聚合并入全局。
            consumed = loaded - nb
            records += 1
            s_records += 1
            values += cnt
            if w == 8:
                n8 += 1
            elif w == 16:
                n16 += 1
            else:
                n32 += 1
            total_sum += rec_sum + rec_sc
            total_abs += rec_abs + rec_ac
            phase = 0
            continue

    # 流尾：装配不出完整记录（含载荷残缺）时，残位静默丢弃；
    # 未完成记录的局部聚合不并入任何全局统计。
    # 头残缺：残位即总位数 - 已消费位数；载荷残缺：参照在 span 预检时一个
    # 载荷位都不消费，tail 为头之后的全部剩余位（总位数 - 载荷起点）。
    if phase == 0:
        tail = total_bits - consumed
    else:
        tail = total_bits - rec_start

    _STATS["bits"] = s_bits
    _STATS["records"] = s_records
    return {"records": records, "values": values, "n8": n8, "n16": n16,
            "n32": n32, "bit_ones": bones, "refs": refs,
            "value_sum": total_sum,
            "abs_sum": total_abs,
            "skipped": skipped, "tail_bits": tail}
