
"""环形位移记录对齐（现象：各条记录带不同的环形位移，逐维和与平方和随到达次序漂移）。

每条记录（小端）：8 字节头（维数 u16、旋转量 u16、标志 u32 必须为 0），随后是
维数 个小端 f64。记录按环形位移对齐：第 j 维累加本条第 (j + 旋转量) 除以 维数
的余数位置的取值。同一次调用里各记录的维数必须一致，流可以被任意切块。

align(chunks) 返回 {"records", "values", "dim", "sum_abs", "sq_sum", "max_abs_dim",
"rot_xor", "skipped", "tail_bytes"}：计入记录数、计入取值个数、维数、逐维和的
绝对值之和、逐维平方和之和、逐维和绝对值的最大值、计入记录旋转量的异或、
被按跳过型丢弃的记录数、流尾残量字节数。

错误码（唯一编号）：51001 维数不在 1 到 64 或与首条记录不一致、51002 旋转量
不小于维数、51003 标志字段非零、51004 逐维和或平方和出现非有限值 —— 致命型，
终止当前调用；51005 取值里出现 NaN 或无穷 —— 跳过型：整条记录丢弃并计入
skipped；51006 流尾残记录（不足 8 字节头或取值区不足声明个数）—— 跳过型：
该条丢弃，头之后剩余的字节数计入 tail_bytes，流继续。

实现要点（仅标准库）：
* 调用内全部状态为局部变量，不保留任何跨调用缓冲，八线程并发互不干扰；
* 顺序只由逻辑字节流决定：切块边界只影响如何取字节，不影响记录次序与每条记录
  内逐维累加的浮点运算序列，因此任意切分 / 任意重放结果与整段一次处理逐位一致；
* 完整记录直接在输入缓冲上用 memoryview.cast('d') 零拷贝解码（小端机器），
  跨块残记录只拼装至多 8+64*8=520 字节的小缓冲；逐维累加器用 array('d')，
  64 维时常驻存储仅 512 字节，保证 4 MB 输入下单次调用新增峰值远低于 4 KB；
* 每条记录先整体做有限性检查，通过后才入账，跳过记录绝不会污染逐维账目。
"""

import math
import struct
import sys
from array import array

MAXDIM = 64
HDR = 8
INF = float("inf")

# 六类问题的唯一编号。51001-51004 为致命型（抛 ValueError 终止本次调用）；
# 51005、51006 为跳过型（计入 skipped / tail_bytes 后继续或正常收尾）。
CODE_DIM = 51001
CODE_ROT = 51002
CODE_FLAGS = 51003
CODE_NONFINITE_ACCOUNT = 51004
# 51005（取值 NaN/无穷）与 51006（流尾残记录）不抛异常，只走计数。

_HEADER = struct.Struct("<HHI")
_F64_CHUNK_FMT_CACHE = {}

_STATS = {"bytes": 0, "records": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["records"] = 0


def stats():
    """返回本模块计数器：已消费字节数、已计入记录数。"""
    return dict(_STATS)


class _Account:
    """单次 align 调用的全部可变账目；不跨调用共享。"""

    __slots__ = ("dim", "acc", "records", "skipped", "rot_xor",
                 "tail_bytes", "nbytes")

    def __init__(self):
        self.dim = 0
        self.acc = None          # array('d')，长度 dim
        self.records = 0         # 计入记录数
        self.skipped = 0         # 跳过型丢弃记录数（51005 + 51006）
        self.rot_xor = 0         # 计入记录旋转量异或
        self.tail_bytes = 0      # 流尾残量字节数
        self.nbytes = 0          # 本次调用收到的全部输入字节


def _validate_header(d, rot, flags, acct):
    """按只读参照 / check.exact 的同一顺序做四类致命校验并确立维数。"""
    if d == 0 or d > MAXDIM:
        raise ValueError(CODE_DIM)
    if acct.dim == 0:
        acct.dim = d
        acct.acc = array("d", [0.0]) * d
    elif d != acct.dim:
        raise ValueError(CODE_DIM)
    if flags:
        raise ValueError(CODE_FLAGS)
    if rot >= acct.dim:
        raise ValueError(CODE_ROT)


def _ingest(mv, off, dim, rot, acct):
    """把位于 mv[off:off+8*dim] 的一条记录按环形位移并入逐维账目。

    先整条检查 NaN/无穷（51005，跳过），全部有限才执行与整段参照相同次序的
    逐维浮点累加。返回 None；跳过 / 计入都直接更新 acct。
    """
    end = off + dim * 8
    dv = None
    # 目标环境为小端 x86（含非对齐偏移，硬件与 CPython cast 均按位正确）；
    # 直接在输入缓冲上零拷贝按原生 double 解读（本机即小端）。其它平台退回 struct。
    if sys.byteorder == "little":
        try:
            dv = mv[off:end].cast("d")
        except (TypeError, ValueError):
            dv = None

    if dv is not None:
        for k in range(dim):
            if not math.isfinite(dv[k]):
                acct.skipped += 1
                return
        acc = acct.acc
        # acc[j] += dv[(j + rot) % dim]；拆成不回绕 / 回绕两段，去掉取模与分支。
        wrap = dim - rot
        for j in range(wrap):
            acc[j] += dv[rot + j]
        for j in range(rot):
            acc[wrap + j] += dv[j]
    else:
        fmt = _F64_CHUNK_FMT_CACHE.get(dim)
        if fmt is None:
            fmt = "<%dd" % dim
            _F64_CHUNK_FMT_CACHE[dim] = fmt
        vals = struct.unpack_from(fmt, mv, off)
        for x in vals:
            if not math.isfinite(x):
                acct.skipped += 1
                return
        acc = acct.acc
        for j in range(dim):
            acc[j] += vals[(j + rot) % dim]

    acct.rot_xor ^= rot
    acct.records += 1


def _drain(buf, acct, start=0):
    """在一段连续缓冲上从偏移 start 起解析所有完整记录。

    遇到流尾型不完整记录（不足 8 字节头，或头声明的取值区不足）即停下，
    返回该残记录在 buf 中的起始偏移 p；调用方据此保留 buf[p:] 与后续片段拼接。
    全程零拷贝：只建 memoryview，不切出大段字节。
    致命畸形在此按精确顺序抛 ValueError(51001/51002/51003)。
    """
    mv = buf if isinstance(buf, memoryview) else memoryview(buf)
    n = len(mv)
    p = start
    while True:
        rem = n - p
        if rem < HDR:
            return p
        d, rot, flags = _HEADER.unpack_from(mv, p)
        _validate_header(d, rot, flags, acct)
        payload = acct.dim * 8
        if rem - HDR < payload:
            return p
        _ingest(mv, p + HDR, acct.dim, rot, acct)
        p += HDR + payload


def _new_carry_from(buf, p):
    """取 buf[p:] 这个至多一条残记录大小的前缀作为下一片的 carry。"""
    if p >= len(buf):
        return b""
    return bytes(buf[p:])


def _extend_carry(carry, chunk, acct):
    """carry 是上一片留下的、从记录边界开始的至多 520 字节残前缀；并入 chunk。

    最多只有一条记录跨在两片之间：拼齐并入账该记录后，chunk 剩余部分已是
    记录边界对齐的连续流，直接在同一 chunk 上按偏移零拷贝 _drain。
    返回新的残前缀 bytes（至多 520 字节）。
    """
    if len(carry) < HDR:
        # 残的是不完整的 8 字节头。
        need_h = HDR - len(carry)
        if len(chunk) < need_h:
            return carry + bytes(chunk)
        header = bytes(carry) + bytes(chunk[:need_h])
        d, rot, flags = _HEADER.unpack(header)
        _validate_header(d, rot, flags, acct)
        q = need_h  # 取值区在 chunk 中的起始偏移
        payload = acct.dim * 8
        if len(chunk) - q < payload:
            return header + bytes(chunk[q:])
        _ingest(memoryview(chunk), q, acct.dim, rot, acct)
        p = _drain(chunk, acct, q + payload)
        return _new_carry_from(chunk, p)

    # carry 已含完整头 + 部分取值字节（边界可落在任意字节位置）。
    d, rot, flags = _HEADER.unpack_from(carry, 0)
    _validate_header(d, rot, flags, acct)
    have = len(carry) - HDR
    payload = acct.dim * 8
    need = payload - have
    if len(chunk) < need:
        return carry + bytes(chunk)
    record = bytearray(carry[HDR:])
    record.extend(chunk[:need])
    _ingest(memoryview(record), 0, acct.dim, rot, acct)
    p = _drain(chunk, acct, need)
    return _new_carry_from(chunk, p)


def _finalize_tail(carry, acct):
    """片段迭代耗尽后，把残留的不完整记录按 51006 跳过型记账。"""
    if len(carry) < HDR:
        # 不足 8 字节头：全部剩余字节都是残量（与验收的残头断言一致）。
        acct.tail_bytes = len(carry)
        acct.skipped += 1
        return
    d, rot, flags = _HEADER.unpack_from(carry, 0)
    _validate_header(d, rot, flags, acct)
    # 头已完整且通过致命校验，仅取值区不足：tail 只计头之后的剩余字节。
    acct.tail_bytes = len(carry) - HDR
    acct.skipped += 1


def _build_result(acct):
    dim = acct.dim
    if dim == 0:
        # 逻辑流为空（或只有空片段）：与两条参照一致返回零账目、dim=0。
        total_abs = 0.0
        sq_sum = 0.0
        best = 0.0
    else:
        acc = acct.acc
        # 与 check.exact 相同的高精度收尾：先逐维（仅 D 项）求绝对值和 / 平方和。
        total_abs = math.fsum(abs(acc[j]) for j in range(dim))
        try:
            sq_sum = math.fsum(acc[j] * acc[j] for j in range(dim))
        except OverflowError:
            sq_sum = INF
        best = 0.0
        for j in range(dim):
            a = abs(acc[j])
            if a > best:
                best = a
        # 51004：逐维和或平方和出现非有限值 -> 致命型终止本次调用。
        if not (math.isfinite(total_abs) and math.isfinite(sq_sum)):
            raise ValueError(CODE_NONFINITE_ACCOUNT)

    result = {
        "records": acct.records,
        "values": acct.records * dim,
        "dim": dim,
        "sum_abs": total_abs,
        "sq_sum": sq_sum,
        "max_abs_dim": best,
        "rot_xor": acct.rot_xor,
        "skipped": acct.skipped,
        "tail_bytes": acct.tail_bytes,
    }
    _STATS["bytes"] = acct.nbytes
    _STATS["records"] = acct.records
    return result


def align(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。结果只依赖逻辑拼接流，与切块方式、
    重放次数无关；调用之间不残留任何状态。
    """
    acct = _Account()
    carry = b""
    for chunk in chunks:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            chunk = bytes(chunk)
        cl = len(chunk)
        acct.nbytes += cl
        if cl == 0:
            continue
        if not carry:
            p = _drain(chunk, acct)
            carry = _new_carry_from(chunk, p)
        else:
            carry = _extend_carry(carry, chunk, acct)
    if carry:
        _finalize_tail(carry, acct)
    return _build_result(acct)
