
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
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
HDR = 8
MAXDIM = 64
INF = float("inf")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def exact(blob):
    """第二条参照：整块随机取址，逐维和先进列表再用高精度求和。"""
    n = len(blob)
    at = 0
    dim = 0
    records = 0
    skipped = 0
    tail = 0
    nread = 0
    rotxor = 0
    acc = [0.0] * MAXDIM
    while at < n:
        if n - at < HDR:
            tail = n - at
            break
        d, rot, flags = struct.unpack_from("<HHI", blob, at)
        at += HDR
        if d == 0 or d > MAXDIM:
            raise ValueError(51001)
        if dim == 0:
            dim = d
        elif d != dim:
            raise ValueError(51001)
        if flags:
            raise ValueError(51003)
        if rot >= dim:
            raise ValueError(51002)
        nread += 1
        if n - at < dim * 8:
            tail = n - at
            skipped += 1
            break
        vals = list(struct.unpack_from("<%dd" % dim, blob, at))
        at += dim * 8
        if any(x != x or x == INF or x == -INF for x in vals):
            skipped += 1
            continue
        for j in range(dim):
            acc[j] += vals[(j + rot) % dim]
        rotxor ^= rot
        records += 1
    total_abs = math.fsum(abs(acc[j]) for j in range(dim))
    sq = math.fsum(acc[j] * acc[j] for j in range(dim))
    best = max([abs(acc[j]) for j in range(dim)] or [0.0])
    if not (math.isfinite(total_abs) and math.isfinite(sq)):
        raise ValueError(51004)
    return {"records": records, "values": records * dim, "dim": dim,
            "sum_abs": total_abs, "sq_sum": sq, "max_abs_dim": best,
            "rot_xor": rotxor, "skipped": skipped, "tail_bytes": tail}


INT_KEYS = ("records", "values", "dim", "rot_xor", "skipped", "tail_bytes")


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in INT_KEYS:
        if k not in got:
            fail("%s 缺字段 %s" % (tag, k))
        if got[k] != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got[k], exp[k]))
    for k in ("sum_abs", "sq_sum", "max_abs_dim"):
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

    got = core.align(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.align(parts), tag + "/只读参照")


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


def main():
    # 一、功能：维数上下界、单维、位移排列、混维数流 × 任意切分
    for case in ("one", "dim1", "rot", "dim64", "mixed", "numeric", "zeros", "tiny"):
        raw, _marks = cases.stream(case, 7)
        for mode, k in (("whole", 0), ("byte", 0), ("pairs", 0), ("random", 2),
                        ("random", 5), ("random", 17)):
            both(raw, cases.split(raw, mode, seed=k, k=k), "%s/%s%d" % (case, mode, k))

    # 二、连续处理：同一入口交替处理多份流，流间不残留状态
    docs = []
    for case in ("one", "rot", "dim64", "mixed", "numeric", "dim1"):
        raw, _m = cases.stream(case, 13)
        docs.append((case, raw, exact(raw)))
    for _round in range(3):
        for case, raw, exp in docs:
            verify(run(cases.split(raw, "pairs")), exp, case + "/连续轮%d" % _round)

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(run([raw[:a], raw[a:b], raw[b:]]), exp, "切点(%d,%d)" % (a, b))

    # 四、重放：同一份流反复推进，结果逐次相同
    raw, _m = cases.stream("mixed", 23)
    exp = exact(raw)
    for _ in range(30):
        verify(run([raw]), exp, "重放")

    # 五、位移不变量：同一条记录无论位移多少，绝对值之和、平方和与最大维度不变
    vals = [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0]
    base = run([cases.rec(8, 0, vals)])
    for rot in range(8):
        got = run([cases.rec(8, rot, vals)])
        if got["sum_abs"] != base["sum_abs"] or got["sq_sum"] != base["sq_sum"]:
            fail("位移 %d 后汇总变了: %r 对 %r" % (rot, got, base))
        if got["max_abs_dim"] != base["max_abs_dim"]:
            fail("位移 %d 后最大维度变了: %r" % (rot, got))
    total = run([cases.rec(8, 3, vals)])["values"]
    if total != 8:
        fail("单条记录取值个数不对: %r" % (total,))

    # 六、精度：极端尺度与次正规取值
    raw, _m = cases.stream("numeric", 9)
    exp = exact(raw)
    for mode in ("whole", "byte", "random"):
        got = run(cases.split(raw, mode, seed=3, k=4))
        verify(got, exp, "numeric/" + mode)
        verify(got, witness.align(cases.split(raw, mode, seed=3, k=4)), "numeric/" + mode)
    if abs(exp["sum_abs"]) < 1e100:
        fail("numeric 语料规模过小: %r" % (exp["sum_abs"],))

    # 七、边界：六类畸形各给唯一编号，致命型终止、跳过型继续
    good = cases.rec(4, 1, [1.0, 2.0, 3.0, 4.0])
    fatal = [
        (51001, cases.rec(0, 0, [])),
        (51001, cases.rec(65, 0, [0.0] * 65)),
        (51001, good + cases.rec(5, 0, [1.0] * 5)),
        (51002, cases.rec(4, 4, [1.0, 2.0, 3.0, 4.0])),
        (51002, cases.rec(1, 1, [1.0])),
        (51003, cases.rec(4, 0, [1.0, 2.0, 3.0, 4.0], flags=1)),
        (51004, cases.rec(4, 0, [1e200, 0.0, 0.0, 0.0])),
    ]
    for code, body in fatal:
        for parts in ([body], [body[i:i + 1] for i in range(len(body))]):
            try:
                core.align(parts)
                fail("畸形记录 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形记录错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形记录抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(run(cases.split(good + cases.rec(4, 2, [1.0] * 4), "pairs")),
           exact(good + cases.rec(4, 2, [1.0] * 4)), "坏记录之后复算")

    # 八、跳过型：含非有限取值的记录整条丢弃，尾部残记录只计残量
    body = (good
            + cases.rec(4, 0, [float("nan"), 1.0, 2.0, 3.0])
            + cases.rec(4, 3, [1.0, 2.0, 3.0, 4.0])
            + cases.rec(4, 0, [float("inf")] * 4))
    got = run([body])
    verify(got, exact(body), "跳过型")
    if got["skipped"] != 2 or got["records"] != 2:
        fail("跳过型账目不对: %r" % (got,))
    trunc = cases.rec(4, 0, [1.0, 2.0, 3.0, 4.0])[:-5]
    got = run([trunc])
    if got["tail_bytes"] != 27 or got["records"] != 0:
        fail("尾部残记录账目不对: %r" % (got,))
    if got["skipped"] != 1:
        fail("尾部残记录应计一次跳过: %r" % (got,))
    head_only = cases.rec(4, 0, [1.0] * 4)[:5]
    got = run([head_only])
    if got["tail_bytes"] != 5 or got["records"] != 0:
        fail("残头账目不对: %r" % (got,))

    # 九、资源：4 KB / 1 MB / 4 MB 三档新增内存峰值（取值全 0.25，结果可闭式核对）
    for name in ("4kb", "1mb", "4mb"):
        blob, _m = cases.stream(name, 4)
        recs = len(blob) // (HDR + MAXDIM * 8)
        core.reset_stats()
        got, peak = peak_of(lambda: core.align([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("bytes", -1) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("records", -1) != got["records"]:
            fail("%s 记录计数与自报不一致" % name)
        if got["records"] != recs or got["dim"] != MAXDIM:
            fail("%s 记录数或维数不对: %r" % (name, got))
        if got["sum_abs"] != 16.0 * recs:
            fail("%s 绝对值之和 %r 期望 %r" % (name, got["sum_abs"], 16.0 * recs))
        if got["sq_sum"] != MAXDIM * (0.25 * recs) ** 2:
            fail("%s 平方和 %r 期望 %r" % (name, got["sq_sum"],
                                           MAXDIM * (0.25 * recs) ** 2))
        if got["max_abs_dim"] != 0.25 * recs:
            fail("%s 最大维度 %r 期望 %r" % (name, got["max_abs_dim"], 0.25 * recs))

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后每取值耗时涨幅不超过 10%
    small, _m = cases.stream("perf", 12)
    big, _m = cases.stream("perf10", 12)
    g_small = exact(small)
    g_big = exact(big)
    tb, tn = best_pair(lambda: witness.align([small]), lambda: core.align([small]), 3)
    verify(core.align([small]), g_small, "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.align([small])
    core.align([big])
    t_small = float("inf")
    t_big = float("inf")
    for _ in range(5):
        t0 = time.perf_counter()
        core.align([small])
        dt = time.perf_counter() - t0
        if dt < t_small:
            t_small = dt
        t0 = time.perf_counter()
        got = core.align([big])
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
    for case in ("one", "rot", "dim64", "mixed"):
        raw, _m = cases.stream(case, 41)
        blocks.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = blocks[(k + r) % len(blocks)]
                verify(core.align(cases.split(raw, "random", seed=k + 1, k=7)),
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
        verify(core.align(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    hot_parts = cases.split(hot, "pairs")
    for _ in range(400):
        verify(core.align(hot_parts), exp, "高频调用")

    # 十二、工具链
    bench.main()
    print("OK recmix")
    sys.exit(0)


if __name__ == "__main__":
    main()
