
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
import struct
import sys
import threading
import time
import tracemalloc

import bench
import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
HDR = 13
INF = float("inf")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def _field(blob, at, width):
    """第二条参照的取位方式：按需切片取整数字段，不维护跨片状态。"""
    lo = at >> 3
    hi = (at + width + 7) >> 3
    return (int.from_bytes(blob[lo:hi], "little") >> (at & 7)) & ((1 << width) - 1)


def exact(blob):
    pos = 0
    total = len(blob) * 8
    records = values = n8 = n16 = n32 = bones = refs = skipped = 0
    mark = -1
    vals = []
    abss = []
    tail = 0
    while True:
        if total - pos < HDR:
            tail = total - pos
            break
        h = _field(blob, pos, HDR)
        pos += HDR
        kind = h & 7
        cnt = h >> 3
        if kind == 4:
            if cnt > 15 or cnt <= mark:
                raise ValueError(51003)
            mark = cnt
            records += 1
            continue
        if kind == 7:
            raise ValueError(51001)
        if kind == 6:
            if cnt >= mark:
                skipped += 1
                continue
            refs += 1
            records += 1
            continue
        if kind == 0:
            width = 8
        elif kind == 1:
            if cnt == 0 or cnt > 256:
                raise ValueError(51002)
            width = 8
        elif kind == 2:
            if cnt == 0 or cnt > 256:
                raise ValueError(51002)
            width = 16
        elif kind == 5:
            if cnt > 256:
                raise ValueError(51004)
            width = 1
        else:
            if cnt == 0 or cnt > 256:
                raise ValueError(51002)
            width = 32
        span = cnt * width
        if total - pos < span:
            tail = total - pos
            break
        if kind == 0:
            pos += span
            records += 1
            continue
        if kind == 5:
            if cnt:
                bones += bin(_field(blob, pos, cnt)).count("1")
            pos += span
            records += 1
            continue
        bad = False
        got = 0
        for k in range(cnt):
            v = _field(blob, pos, width)
            pos += width
            if width == 32:
                x = struct.unpack("<f", struct.pack("<I", v))[0]
                if x != x or x == INF or x == -INF:
                    bad = True
                    break
            else:
                x = v
            got += 1
            vals.append(x)
            abss.append(abs(x))
        if bad:
            pos += (cnt - got - 1) * width
            skipped += 1
            continue
        records += 1
        values += got
        if width == 8:
            n8 += 1
        elif width == 16:
            n16 += 1
        else:
            n32 += 1
    return {"records": records, "values": values, "n8": n8, "n16": n16,
            "n32": n32, "bit_ones": bones, "refs": refs,
            "value_sum": math.fsum(vals) if vals else 0.0,
            "abs_sum": math.fsum(abss) if abss else 0.0,
            "skipped": skipped, "tail_bits": tail}


INT_KEYS = ("records", "values", "n8", "n16", "n32", "bit_ones", "refs",
            "skipped", "tail_bits")


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in INT_KEYS:
        if k not in got:
            fail("%s 缺字段 %s" % (tag, k))
        if got[k] != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got[k], exp[k]))
    for k in ("value_sum", "abs_sum"):
        try:
            x = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        e = exp[k]
        if abs(x - e) > REL * max(abs(e), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, x, e))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.audit(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.audit(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def best_pair(a, b, reps=3):
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            a()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta, tb
    finally:
        gc.enable()


def shot(builder):
    bw = cases.BitWriter()
    builder(bw)
    return bw.done()


def main():
    # 一、功能：各类记录形态 × 任意切分
    for case in ("one", "w8", "w16", "w32", "bits", "mark", "pad", "mix",
                 "zeros", "numeric"):
        raw, _marks = cases.stream(case, 7)
        exp = exact(raw)
        for mode, k in (("whole", 0), ("byte", 0), ("pairs", 0), ("random", 2),
                        ("random", 5), ("random", 17)):
            both(raw, cases.split(raw, mode, seed=k, k=k), "%s/%s%d" % (case, mode, k))

    # 二、连续处理：同一入口交替处理多份流，各自的结果不受前一份影响
    docs = []
    for case in ("w8", "w32", "mix", "bits", "numeric", "one"):
        raw, _m = cases.stream(case, 13)
        docs.append((case, raw, exact(raw)))
    for _round in range(3):
        for case, raw, exp in docs:
            verify(run(cases.split(raw, "byte")), exp, case + "/连续轮%d" % _round)

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(run([raw[:a], raw[a:b], raw[b:]]), exp, "切点(%d,%d)" % (a, b))

    # 四、重放：同一份流反复推进，结果逐次相同
    raw, _m = cases.stream("mix", 23)
    exp = exact(raw)
    for _ in range(40):
        verify(run([raw]), exp, "重放")
    verify(run([raw, raw]), exact(raw + raw), "连播两遍")

    # 五、精度：极端尺度与零值混排
    raw, _m = cases.stream("numeric", 9)
    exp = exact(raw)
    for mode in ("whole", "byte", "random"):
        got = run(cases.split(raw, mode, seed=3, k=4))
        verify(got, exp, "numeric/" + mode)
        verify(got, witness.audit(cases.split(raw, mode, seed=3, k=4)), "numeric/" + mode)
    if exp["value_sum"] == 0.0 and exp["abs_sum"] == 0.0:
        fail("numeric 语料退化为全零")

    # 六、边界：六类畸形各给唯一编号，致命型终止、跳过型继续
    fatal = [
        (51001, lambda bw: cases.head(bw, 7, 1)),
        (51002, lambda bw: cases.head(bw, 1, 0)),
        (51002, lambda bw: cases.head(bw, 2, 0)),
        (51002, lambda bw: cases.head(bw, 3, 0)),
        (51003, lambda bw: (cases.head(bw, 4, 5), cases.head(bw, 4, 5))),
        (51003, lambda bw: (cases.head(bw, 4, 9), cases.head(bw, 4, 3))),
        (51003, lambda bw: cases.head(bw, 4, 16)),
        (51004, lambda bw: cases.head(bw, 5, 257)),
    ]
    for code, builder in fatal:
        chunk = shot(builder)
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.audit(parts)
                fail("畸形流 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形流错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形流抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    good, _m = cases.stream("w8", 5)
    verify(run(cases.split(good, "byte")), exact(good), "坏流之后复算")

    # 七、跳过型：坏记录丢弃，前后的记录照常计入
    bw = cases.BitWriter()
    cases.w8_rec(bw, [1, 2, 3])
    cases.w32_rec(bw, [float("nan"), 1.0])
    cases.mark_rec(bw, 3)
    cases.ref_rec(bw, 0)
    cases.ref_rec(bw, 3)
    cases.w16_rec(bw, [7, 8])
    payload = bw.done()
    got = run([payload])
    verify(got, exact(payload), "跳过型")
    if got["skipped"] != 2:
        fail("跳过型记数不对: %r" % (got,))
    if got["refs"] != 1:
        fail("合法引用记录数不对: %r" % (got,))
    inf_rec = shot(lambda bw: cases.w32_rec(bw, [float("inf")]))
    got = run([inf_rec])
    if got["skipped"] != 1 or got["records"] != 0:
        fail("无穷取值记录未被整条丢弃: %r" % (got,))

    # 八、尾部截断：任意前缀只丢弃残位
    raw, _m = cases.stream("mix", 21)
    for cut in (0, 1, 2, 3, 5, 9, 13, 17, 21, len(raw) - 1, len(raw)):
        verify(run([raw[:cut]]), exact(raw[:cut]), "截断%d" % cut)

    # 九、资源：4 KB / 1 MB / 4 MB 三档新增内存峰值
    unit, _m = cases.stream("unit", 4)
    u = exact(unit)
    for name, times in (("4KB", 2), ("1MB", 524), ("4MB", 2097)):
        blob = unit * times
        core.reset_stats()
        got, peak = peak_of(lambda: core.audit([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("bits", -1) != len(blob) * 8:
            fail("%s 已消费位数 %r != %d" % (name, st.get("bits"), len(blob) * 8))
        if st.get("records", -1) != got["records"]:
            fail("%s 记录计数与自报不一致" % name)
        for k in ("records", "values", "n8", "n16", "n32", "bit_ones"):
            if got[k] != u[k] * times:
                fail("%s %s=%r 期望 %d" % (name, k, got[k], u[k] * times))
        if got["tail_bits"] != u["tail_bits"]:
            fail("%s 尾残位数 %r 期望 %d" % (name, got["tail_bits"], u["tail_bits"]))
        if abs(got["value_sum"] - u["value_sum"] * times) > 1e-9:
            fail("%s 取值之和 %r 与整块参照不成比例" % (name, got["value_sum"]))
        if abs(got["abs_sum"] - u["abs_sum"] * times) > 1e-9:
            fail("%s 绝对值之和 %r 与整块参照不成比例" % (name, got["abs_sum"]))

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后每取值耗时涨幅不超过 10%
    small = unit * 4
    big = unit * 40
    g_small = exact(small)
    g_big = exact(big)
    tb, tn = best_pair(lambda: witness.audit([small]), lambda: core.audit([small]), 3)
    verify(core.audit([small]), g_small, "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.audit([small])
    core.audit([big])
    t_small = float("inf")
    t_big = float("inf")
    for _ in range(5):
        t0 = time.perf_counter()
        core.audit([small])
        dt = time.perf_counter() - t0
        if dt < t_small:
            t_small = dt
        t0 = time.perf_counter()
        got = core.audit([big])
        dt = time.perf_counter() - t0
        if dt < t_big:
            t_big = dt
    verify(got, g_big, "规模档")
    per_s = t_small / max(g_small["values"], 1)
    per_b = t_big / max(g_big["values"], 1)
    if per_b > (1.0 + DROP) * per_s:
        fail("规模放大 10 倍后每取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (per_s * 1e9, per_b * 1e9, DROP * 100))

    # 十一、稳定性：八线程并发结果与单线程一致，连续高频调用不退化
    blocks = []
    for case in ("w8", "w16", "w32", "mix"):
        raw, _m = cases.stream(case, 41)
        blocks.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = blocks[(k + r) % len(blocks)]
                verify(core.audit(cases.split(raw, "random", seed=k + 1, k=7)),
                       exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for raw, exp in blocks:
        verify(core.audit(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    hot_parts = cases.split(hot, "pairs")
    for _ in range(300):
        verify(core.audit(hot_parts), exp, "高频调用")

    # 十二、工具链
    bench.main()
    print("OK streambit")
    sys.exit(0)


if __name__ == "__main__":
    main()
