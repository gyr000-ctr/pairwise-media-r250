
"""路级桶计数向量构造（按种子生成；验收侧另有未公开的畸形与极端构造）。

每路布局（小端，共 16 字节头）：路号 u8、桶数 u8、标志 u16 必须为 0、
保留 u32 必须为 0、尺度 f64；随后是 桶数 个小端 u32 计数。
桶 k 的取值是 尺度 乘以 2 的 k 次幂。同一次调用里各路桶数与尺度必须一致；
流可以被任意切块，头的边界与计数区的边界都可能落在块中间。

返回 (字节串, 每路起始偏移列表)。
"""
import random
import struct

MAXBINS = 64
MINBINS = 8
MAXTOTAL = 1 << 40


def lane(no, counts, flags=0, reserved=0, scale=1.5):
    n = len(counts)
    return (struct.pack("<BBHId", no & 0xFF, n, flags, reserved, scale)
            + struct.pack("<%dI" % n, *counts))


def walk(count, bins, seed=7, scale=1.5, high=4096):
    rnd = random.Random(seed)
    body = []
    marks = []
    at = 0
    for i in range(count):
        marks.append(at)
        counts = [rnd.randrange(high) for _ in range(bins)]
        piece = lane(i % 32, counts, scale=scale)
        body.append(piece)
        at += len(piece)
    return b"".join(body), marks


def stream(case="mixed", seed=7):
    """返回 (字节串, 每路起始偏移列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", [0]
    if case == "one":
        return walk(1, 32, seed)
    if case == "minbins":
        return walk(3, MINBINS, seed)
    if case == "maxbins":
        return walk(3, MAXBINS, seed)
    if case == "same":
        counts = [rnd.randrange(1, 1000) for _ in range(16)]
        return b"".join(lane(i, counts) for i in range(4)), [0]
    if case == "zeros":
        body = [lane(0, [0] * 12), lane(1, [5] * 12), lane(2, [0] * 12)]
        return b"".join(body), [0]
    if case == "skewed":
        bins = 24
        counts = [0] * bins
        counts[0] = 1
        counts[bins - 1] = 1000000
        return lane(5, counts) + lane(6, [0] * bins), [0]
    if case == "mixed":
        body = []
        for i in range(6):
            counts = [0] * 20
            for k in range(20):
                counts[k] = (i * 7 + k * 13) % 500
            body.append(lane(i % 4, counts))
        return b"".join(body), [0]
    if case == "numeric":
        base = [0] * MAXBINS
        base[0] = 3
        base[9] = 7000
        base[40] = 11
        base[63] = 2
        body = [lane(0, base, scale=1e150), lane(1, base, scale=1e150)]
        return b"".join(body), [0]
    if case == "tiny":
        return (lane(0, [1, 0, 0, 2, 0, 0, 0, 0])
                + lane(1, [0, 1, 0, 0, 0, 0, 0, 0])), [0, 52]
    if case == "unit":
        counts = [[1 + (i * 5 + j * 3) % 97 for j in range(32)] for i in range(8)]
        body = [lane(i, counts[i]) for i in range(8)]
        return b"".join(body), [0]
    if case == "perf":
        raw, marks = stream("unit", seed)
        return raw * 64, marks
    if case == "perf10":
        raw, marks = stream("unit", seed)
        return raw * 640, marks
    raise ValueError(case)


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / four / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "four":
        return [data[i:i + 4] for i in range(0, n, 4)] or [b""]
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
