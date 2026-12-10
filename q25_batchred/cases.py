
"""分片区间构造（按种子生成；验收侧另有未公开的畸形与极端构造）。

分片布局（小端）：12 字节头（起点 u32、个数 u32、标志 u32 必须为 0），随后是
个数 个小端 f64。分片可以被任意切块，头与取值的边界都可能落在块中间；同一次
调用里各分片的区间互不重叠。位置总空间为 0 到 2097152。

返回 (字节串, 分片起始偏移列表)。
"""
import random
import struct

MAXPOS = 2097152
MAXCNT = 65536
MAXSH = 256


def shard(start, vals, flags=0):
    n = len(vals)
    return (struct.pack("<III", start, n, flags)
            + struct.pack("<%dd" % n, *vals))


def chain(count, each, start=0, base=0.0, step=0.0):
    """造一串首尾相接的分片。"""
    out = []
    marks = []
    at = start
    off = 0
    for _ in range(count):
        vals = [base + step * ((off + j) & 0xFFFF) for j in range(each)]
        marks.append(off)
        out.append(shard(at, vals))
        off += 12 + each * 8
        at += each
    return b"".join(out), marks


def _spread(rnd, n, lo, hi, total):
    """在 [lo, hi) 里放 n 段互不重叠的区间。"""
    span = hi - lo
    starts = sorted(rnd.sample(range(lo, lo + span - n), n))
    return [(starts[k], max(1, min(4, (starts[k + 1] - starts[k]) // 2)))
            for k in range(n - 1)] + [(starts[-1], min(4, lo + span - starts[-1]))]


def stream(case="sparse", seed=7):
    """返回 (字节串, 分片起始偏移列表)。"""
    rnd = random.Random(seed)
    marks = []
    if case == "empty":
        return b"", [0]
    if case == "one":
        marks.append(0)
        return shard(7, [rnd.gauss(0.0, 1.0) for _ in range(5)]), marks
    if case == "adj":
        for start, cnt in ((0, 10), (10, 20), (30, 5)):
            marks.append(0)
        vals = []
        for start, cnt in ((0, 10), (10, 20), (30, 5)):
            vals.append(shard(start, [rnd.gauss(0.0, 1.0) for _ in range(cnt)]))
        return b"".join(vals), marks
    if case == "gaps":
        for start, cnt in ((0, 4), (10, 3), (100, 8), (108, 1)):
            marks.append(0)
        return b"".join(shard(start, [rnd.gauss(0.0, 1.0) for _ in range(cnt)])
                        for start, cnt in ((0, 4), (10, 3), (100, 8), (108, 1))), marks
    if case == "sparse":
        spec = _spread(rnd, 32, 0, 4096, 32)
        body = []
        for start, cnt in spec:
            body.append(shard(start, [rnd.gauss(0.0, 1.0) for _ in range(cnt)]))
        return b"".join(body), [0]
    if case == "numeric":
        body = [
            shard(0, [1e150, -1e150, 5e-324, -5e-324]),
            shard(4, [1e16 + 1.0, 1e16 - 1.0, 1e16]),
            shard(7, [-0.0, 0.0, 3.5]),
            shard(10, [1e-300, -1e-300, 1e150, -1e150]),
        ]
        return b"".join(body), [0]
    if case == "zeros":
        return shard(3, [0.0] * 17), [0]
    if case == "tiny":
        return shard(0, [0.5, -0.25]) + shard(5, [1.5]), [0, 28]
    if case == "adjacent":
        return chain(24, 40, start=0, base=-1.0, step=0.125)
    if case == "4kb":
        return chain(4, 128, start=0, base=0.5, step=0.0)
    if case == "1mb":
        return chain(64, 2048, start=0, base=0.5, step=0.0)
    if case == "4mb":
        return chain(256, 2048, start=0, base=0.5, step=0.0)
    if case == "perf":
        return chain(2, 2560, start=0, base=-2.0, step=0.0625)
    if case == "perf10":
        return chain(20, 2560, start=0, base=-2.0, step=0.0625)
    raise ValueError(case)


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / pairs / value / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 2] for i in range(0, n, 2)] or [b""]
    if mode == "value":
        return [data[i:i + 8] for i in range(0, n, 8)] or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
