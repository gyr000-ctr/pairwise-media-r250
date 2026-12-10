
"""位级记录流构造（按种子生成；验收侧另有未公开的畸形与极端构造）。

位流约定：字节低位在前；一个字段也是低位在前（先读到的位是该字段的第 0 位）。

记录头 13 位：低 3 位是记录类型，高 10 位是记录个数。
  类型 0 填充记录：其后是 个数 个 8 位填充字节，不计数
  类型 1 数据记录：其后是 个数 个 8 位取值
  类型 2 数据记录：其后是 个数 个 16 位取值
  类型 3 数据记录：其后是 个数 个 32 位取值，位模式按单精度浮点解释
  类型 4 标记记录：个数 是段序号，取 0 到 15，必须严格递增
  类型 5 位字段记录：其后是 个数 个 1 位字段，只统计其中为 1 的个数
  类型 6 引用记录：个数 是要引用的段序号，必须小于当前标记序号
  类型 7 未定义

返回 (字节串, 记录起始位偏移列表)。
"""
import random
import struct

KIND_PAD = 0
KIND_W8 = 1
KIND_W16 = 2
KIND_W32 = 3
KIND_MARK = 4
KIND_BITS = 5
KIND_REF = 6


class BitWriter:
    """低位在前的位写入器。"""

    __slots__ = ("acc", "n", "out")

    def __init__(self):
        self.acc = 0
        self.n = 0
        self.out = bytearray()

    def put(self, value, width):
        """按低位在前写入 width 位。"""
        self.acc |= (int(value) & ((1 << width) - 1)) << self.n
        self.n += width
        while self.n >= 8:
            self.out.append(self.acc & 0xFF)
            self.acc >>= 8
            self.n -= 8

    def at(self):
        """当前位偏移。"""
        return len(self.out) * 8 + self.n

    def done(self):
        out = bytes(self.out)
        if self.n:
            out += bytes([self.acc & 0xFF])
        return out


def head(bw, kind, count):
    bw.put(kind, 3)
    bw.put(count, 10)


def pad_rec(bw, cnt):
    head(bw, KIND_PAD, cnt)
    for _ in range(cnt):
        bw.put(0xA5, 8)


def w8_rec(bw, vals):
    head(bw, KIND_W8, len(vals))
    for v in vals:
        bw.put(v, 8)


def w16_rec(bw, vals):
    head(bw, KIND_W16, len(vals))
    for v in vals:
        bw.put(v, 16)


def w32_rec(bw, vals):
    head(bw, KIND_W32, len(vals))
    for v in vals:
        bw.put(struct.unpack("<I", struct.pack("<f", v))[0], 32)


def mark_rec(bw, seg):
    head(bw, KIND_MARK, seg)


def bits_rec(bw, total, value):
    head(bw, KIND_BITS, total)
    bw.put(value, total)


def ref_rec(bw, seg):
    head(bw, KIND_REF, seg)


def stream(case="mix", seed=7):
    """返回 (字节串, 记录起始位偏移列表)。"""
    rnd = random.Random(seed)
    bw = BitWriter()
    marks = []
    if case == "empty":
        return b"", [0]
    if case == "one":
        marks.append(bw.at())
        w8_rec(bw, [200])
    elif case == "w8":
        for i in range(1, 32):
            marks.append(bw.at())
            w8_rec(bw, [rnd.randrange(256) for _ in range(i)])
    elif case == "w16":
        for i in range(1, 25):
            marks.append(bw.at())
            w16_rec(bw, [rnd.randrange(65536) for _ in range(i)])
    elif case == "w32":
        for i in range(1, 21):
            marks.append(bw.at())
            w32_rec(bw, [rnd.gauss(0.0, 1.0) for _ in range(i)])
    elif case == "bits":
        for total in (1, 2, 3, 5, 7, 8, 9, 17, 31, 33, 64):
            marks.append(bw.at())
            bits_rec(bw, total, rnd.randrange(1 << total))
    elif case == "mark":
        for s in range(6):
            marks.append(bw.at())
            mark_rec(bw, s)
            marks.append(bw.at())
            w8_rec(bw, [rnd.randrange(256) for _ in range(1 + s)])
            marks.append(bw.at())
            ref_rec(bw, s)
    elif case == "pad":
        for i in range(6):
            marks.append(bw.at())
            pad_rec(bw, 1 + i)
            marks.append(bw.at())
            w16_rec(bw, [rnd.randrange(65536) for _ in range(2 + i)])
    elif case == "mix":
        for s in range(4):
            marks.append(bw.at())
            mark_rec(bw, s)
            for i in range(4):
                marks.append(bw.at())
                pick = (i + s) % 5
                if pick == 0:
                    w8_rec(bw, [rnd.randrange(256) for _ in range(1 + i)])
                elif pick == 1:
                    w16_rec(bw, [rnd.randrange(65536) for _ in range(1 + i)])
                elif pick == 2:
                    w32_rec(bw, [rnd.gauss(0.0, 1.0) for _ in range(1 + i)])
                elif pick == 3:
                    bits_rec(bw, 5 + i, rnd.randrange(1 << (5 + i)))
                else:
                    ref_rec(bw, s)
                    w8_rec(bw, [rnd.randrange(256)])
    elif case == "numeric":
        marks.append(bw.at())
        mark_rec(bw, 0)
        marks.append(bw.at())
        w32_rec(bw, [1e30, -1e30, 5e-324, -5e-324, 1e-40, 3.5, -0.0, 1e20])
        marks.append(bw.at())
        w16_rec(bw, [0, 1, 65535, 32768])
        marks.append(bw.at())
        w8_rec(bw, [0, 255, 128, 1])
        marks.append(bw.at())
        w32_rec(bw, [1e-30, -1e-30, 1e30, 2.0])
        marks.append(bw.at())
        w8_rec(bw, [0] * 40)
    elif case == "zeros":
        marks.append(bw.at())
        w8_rec(bw, [0] * 40)
        marks.append(bw.at())
        w32_rec(bw, [0.0] * 9)
    elif case == "tiny":
        marks.append(bw.at())
        w8_rec(bw, [1, 2, 3])
        marks.append(bw.at())
        bits_rec(bw, 3, 5)
    elif case == "unit":
        # 8 条记录共 15976 位，正好落在字节边界与记录边界上，可整块复制放大
        for i in range(8):
            marks.append(bw.at())
            if i % 2:
                w16_rec(bw, [(i * 7 + j) & 0xFFFF for j in range(124)])
            else:
                w8_rec(bw, [(i * 13 + j) & 0xFF for j in range(248)])
    elif case == "bulk":
        raw, mk = stream("unit", seed)
        return raw * 4, mk
    else:
        raise ValueError(case)
    data = bw.done()
    return data, marks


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
