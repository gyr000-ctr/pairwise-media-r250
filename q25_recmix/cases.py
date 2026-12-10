
"""环形位移记录构造（按种子生成；验收侧另有未公开的畸形与极端构造）。

每条记录（小端）：8 字节头（维数 u16、旋转量 u16、标志 u32 必须为 0），
随后是 维数 个小端 f64。记录按环形位移对齐：第 j 维累加本条第 (j + 旋转量) 除以
维数 的余数位置的取值。同一次调用里各记录的维数必须一致；流可以被任意切块，
头与取值的边界都可能落在块中间。

返回 (字节串, 每条记录起始偏移列表)。
"""
import random
import struct

MAXDIM = 64


def rec(dim, rot, vals, flags=0):
    assert len(vals) == dim
    return (struct.pack("<HHI", dim, rot, flags)
            + struct.pack("<%dd" % dim, *vals))


def const_rec(dim, rot, value, flags=0):
    return (struct.pack("<HHI", dim, rot, flags)
            + struct.pack("<%dd" % dim, *([value] * dim)))


def stream(case="mixed", seed=7):
    """返回 (字节串, 每条记录起始偏移列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", [0]
    if case == "one":
        return rec(4, 0, [0.5, -1.5, 2.25, -0.125]), [0]
    if case == "dim1":
        return b"".join(rec(1, 0, [float(i)]) for i in range(8)), [0]
    if case == "rot":
        vals = [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0]
        return b"".join(rec(8, r, vals) for r in (0, 1, 3, 5, 7)), [0]
    if case == "dim64":
        body = [rec(MAXDIM, r, [rnd.gauss(0.0, 1.0) for _ in range(MAXDIM)])
                for r in (0, 17, 63)]
        return b"".join(body), [0]
    if case == "mixed":
        body = []
        for i in range(6):
            dim = 8
            rot = (i * 3) % dim
            body.append(rec(dim, rot, [rnd.gauss(0.0, 1.0) for _ in range(dim)]))
        return b"".join(body), [0]
    if case == "numeric":
        body = [
            rec(4, 0, [1e150, -1e150, 5e-324, -5e-324]),
            rec(4, 1, [1e16 + 1.0, 1e16 - 1.0, 1e16, 1e16 + 2.0]),
            rec(4, 3, [1e-300, -1e-300, 3.5, -0.0]),
        ]
        return b"".join(body), [0]
    if case == "zeros":
        return const_rec(8, 2, 0.0) * 3, [0]
    if case == "tiny":
        return rec(2, 0, [0.25, -0.5]) + rec(2, 1, [1.0, 2.0]), [0, 24]
    if case == "unit":
        body = []
        for i in range(16):
            dim = 8
            rot = i % dim
            body.append(rec(dim, rot, [((i * 7 + j) % 13) * 0.25 - 1.5
                                       for j in range(dim)]))
        return b"".join(body), [0]
    if case == "perf":
        raw, marks = stream("unit", seed)
        return raw * 40, marks
    if case == "perf10":
        raw, marks = stream("unit", seed)
        return raw * 400, marks
    if case in ("4kb", "1mb", "4mb"):
        base = const_rec(MAXDIM, 0, 0.25)
        times = {"4kb": 8, "1mb": 2016, "4mb": 8064}[case]
        return base * times, [0]
    raise ValueError(case)


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / pairs / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 2] for i in range(0, n, 2)] or [b""]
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
