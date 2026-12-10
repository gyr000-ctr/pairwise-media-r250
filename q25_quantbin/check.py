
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
HDR = 16
MINBINS = 8
MAXBINS = 64
MAXTOTAL = 1 << 40
INF = float("inf")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def exact(blob):
    """第二条参照：整块随机取址，桶计数进列表后再用整数累加算分位与均值。"""
    n = len(blob)
    at = 0
    lanes = 0
    skipped = 0
    tail = 0
    bins = 0
    scale = 0.0
    total = 0
    nread = 0
    acc = [0] * MAXBINS
    while at < n:
        if n - at < HDR:
            tail = n - at
            break
        no, nb, flags, reserved = struct.unpack_from("<BBHI", blob, at)
        sc = struct.unpack_from("<d", blob, at + 8)[0]
        at += HDR
        if no > 31:
            raise ValueError(51001)
        if nb < MINBINS or nb > MAXBINS:
            raise ValueError(51002)
        if flags or reserved:
            raise ValueError(51003)
        if sc != sc or sc == INF or sc == -INF or sc <= 0.0:
            raise ValueError(51004)
        if nread == 0:
            bins = nb
            scale = sc
        elif nb != bins:
            raise ValueError(51002)
        elif sc != scale:
            raise ValueError(51004)
        nread += 1
        if n - at < nb * 4:
            tail = n - at
            skipped += 1
            break
        counts = list(struct.unpack_from("<%dI" % nb, blob, at))
        at += nb * 4
        s = sum(counts)
        total += s
        if total > MAXTOTAL:
            raise ValueError(51005)
        for k in range(nb):
            acc[k] += counts[k]
        if s == 0:
            skipped += 1
            continue
        lanes += 1
    if bins == 0:
        return {"lanes": 0, "skipped": skipped, "bins": 0, "total": 0,
                "nonempty": 0, "peak_bin": 0, "median_bin": 0, "tail_bin": 0,
                "weighted_mean": 0.0, "tail_bytes": tail}
    nonempty = 0
    peak = 0
    best = -1
    weighted = 0
    cum = 0
    median = 0
    tailb = 0
    seen = False
    for k in range(bins):
        c = acc[k]
        if c:
            nonempty += 1
            if c > best:
                best = c
                peak = k
        weighted += c * (1 << k)
        cum += c
        if not seen and cum * 2 >= total:
            median = k
            seen = True
        if cum * 10 >= total * 9:
            tailb = k
    if total == 0:
        median = 0
        tailb = 0
    return {"lanes": lanes, "skipped": skipped, "bins": bins, "total": total,
            "nonempty": nonempty, "peak_bin": peak, "median_bin": median,
            "tail_bin": tailb,
            "weighted_mean": scale * (weighted / total) if total else 0.0,
            "tail_bytes": tail}


INT_KEYS = ("lanes", "skipped", "bins", "total", "nonempty", "peak_bin",
            "median_bin", "tail_bin", "tail_bytes")


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in INT_KEYS:
        if k not in got:
            fail("%s 缺字段 %s" % (tag, k))
        if got[k] != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got[k], exp[k]))
    try:
        x = float(got.get("weighted_mean"))
    except (TypeError, ValueError):
        fail("%s weighted_mean 不是数值" % tag)
    e = exp["weighted_mean"]
    if abs(x - e) > REL * max(abs(e), 1e-300):
        fail("%s weighted_mean=%r 期望 %r" % (tag, x, e))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.merge(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.merge(parts), tag + "/只读参照")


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
    # 一、功能：桶数上下界、同向量重复、全零路、极端倾斜、混合 × 任意切分
    for case in ("one", "minbins", "maxbins", "same", "zeros", "skewed",
                 "mixed", "numeric", "tiny"):
        raw, _marks = cases.stream(case, 7)
        for mode, k in (("whole", 0), ("byte", 0), ("four", 0), ("random", 2),
                        ("random", 5), ("random", 19)):
            both(raw, cases.split(raw, mode, seed=k, k=k), "%s/%s%d" % (case, mode, k))

    # 二、连续处理：同一入口交替处理多路流，批间不残留状态
    docs = []
    for case in ("one", "same", "mixed", "skewed", "zeros", "maxbins"):
        raw, _m = cases.stream(case, 13)
        docs.append((case, raw, exact(raw)))
    for _round in range(3):
        for case, raw, exp in docs:
            verify(run(cases.split(raw, "four")), exp, case + "/连续轮%d" % _round)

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

    # 五、守恒不变量：非空桶数不超过桶数，分位单调，同向量重复按倍数放大
    for case in ("one", "mixed", "skewed", "maxbins", "same"):
        raw, _m = cases.stream(case, 31)
        got = run([raw])
        if got["nonempty"] > got["bins"]:
            fail("%s 非空桶数超过桶数: %r" % (case, got))
        if got["total"] and not (got["median_bin"] <= got["tail_bin"]):
            fail("%s 五成分位桶号大于九成分位桶号: %r" % (case, got))
    units = run([cases.lane(9, [1] * 16) * 4])
    if units["total"] != 4 * 16:
        fail("同一向量重复四路后计数总和不对: %r" % (units,))
    if units["lanes"] != 4:
        fail("同一向量重复四路后计入路数不对: %r" % (units,))

    # 六、精度：1e150 尺度下加权均值与高精度参照一致
    raw, _m = cases.stream("numeric", 9)
    exp = exact(raw)
    verify(run(cases.split(raw, "byte")), exp, "numeric/byte")
    verify(run(cases.split(raw, "whole")), exp, "numeric/whole")
    if not (exp["weighted_mean"] > 1e140):
        fail("numeric 语料规模过小: %r" % (exp["weighted_mean"],))

    # 七、边界：七类畸形各给唯一编号，致命型终止、跳过型继续
    good = cases.lane(0, [1] * 12)
    fatal = [
        (51001, cases.lane(32, [1] * 12)),
        (51002, cases.lane(0, [1] * 7)),
        (51002, cases.lane(0, [1] * 65)),
        (51002, good + cases.lane(1, [1] * 13)),
        (51003, cases.lane(0, [1] * 12, flags=1)),
        (51003, cases.lane(0, [1] * 12, reserved=2)),
        (51004, cases.lane(0, [1] * 12, scale=0.0)),
        (51004, cases.lane(0, [1] * 12, scale=float("inf"))),
        (51004, good + cases.lane(1, [1] * 12, scale=2.5)),
        (51005, b"".join(cases.lane(i, [0xFFFFFFFF] * 12) for i in range(24))),
    ]
    for code, body in fatal:
        for parts in ([body], [body[i:i + 1] for i in range(len(body))]):
            try:
                core.merge(parts)
                fail("畸形路 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形路错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形路抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(run(cases.split(good + cases.lane(3, [2] * 12), "four")),
           exact(good + cases.lane(3, [2] * 12)), "坏路之后复算")

    # 八、跳过型：全零路丢弃不入账，尾部残片只计残量
    body = good + cases.lane(1, [0] * 12) + cases.lane(2, [5] * 12)
    got = run([body])
    verify(got, exact(body), "跳过型")
    if got["skipped"] != 1 or got["lanes"] != 2:
        fail("跳过型账目不对: %r" % (got,))
    trunc = cases.lane(0, [1] * 12)[:-5]
    got = run([trunc])
    if got["tail_bytes"] != 43 or got["lanes"] != 0:
        fail("尾部残片账目不对: %r" % (got,))
    if got["skipped"] != 1:
        fail("尾部残片应计一次跳过: %r" % (got,))
    head_only = cases.lane(0, [1] * 12)[:9]
    got = run([head_only])
    if got["tail_bytes"] != 9 or got["lanes"] != 0:
        fail("残头账目不对: %r" % (got,))

    # 九、资源：4 KB / 1 MB / 4 MB 三档新增内存峰值（整块可复制，账目按倍数核对）
    unit, _m = cases.stream("unit", 4)
    u = run([unit])
    for name, times in (("4KB", 4), ("1MB", 910), ("4MB", 3640)):
        blob = unit * times
        core.reset_stats()
        got, peak = peak_of(lambda: core.merge([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("bytes", -1) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("lanes", -1) != got["lanes"] + got["skipped"]:
            fail("%s 路计数与自报不一致" % name)
        if got["total"] != u["total"] * times:
            fail("%s 计数总和 %r 期望 %d" % (name, got["total"], u["total"] * times))
        if got["lanes"] != u["lanes"] * times:
            fail("%s 计入路数 %r 期望 %d" % (name, got["lanes"], u["lanes"] * times))
        for k in ("bins", "nonempty", "peak_bin", "median_bin", "tail_bin"):
            if got[k] != u[k]:
                fail("%s %s=%r 期望 %r" % (name, k, got[k], u[k]))
        if abs(got["weighted_mean"] - u["weighted_mean"]) > REL * abs(u["weighted_mean"]):
            fail("%s 加权均值 %r 期望 %r" % (name, got["weighted_mean"],
                                            u["weighted_mean"]))

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后每桶耗时涨幅不超过 10%
    small, _m = cases.stream("perf", 12)
    big, _m = cases.stream("perf10", 12)
    g_small = exact(small)
    g_big = exact(big)
    tb, tn = best_pair(lambda: witness.merge([small]), lambda: core.merge([small]), 3)
    verify(core.merge([small]), g_small, "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.merge([small])
    core.merge([big])
    t_small = float("inf")
    t_big = float("inf")
    for _ in range(5):
        t0 = time.perf_counter()
        core.merge([small])
        dt = time.perf_counter() - t0
        if dt < t_small:
            t_small = dt
        t0 = time.perf_counter()
        got = core.merge([big])
        dt = time.perf_counter() - t0
        if dt < t_big:
            t_big = dt
    verify(got, g_big, "规模档")
    per_s = t_small / max(g_small["lanes"] * max(g_small["bins"], 1), 1)
    per_b = t_big / max(g_big["lanes"] * max(g_big["bins"], 1), 1)
    if per_b > (1.0 + DROP) * per_s:
        fail("规模放大 10 倍后每桶耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (per_s * 1e9, per_b * 1e9, DROP * 100))

    # 十一、稳定性：八线程并发结果与单线程一致，连续高频调用不退化
    blocks = []
    for case in ("one", "mixed", "skewed", "maxbins"):
        raw, _m = cases.stream(case, 41)
        blocks.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = blocks[(k + r) % len(blocks)]
                verify(core.merge(cases.split(raw, "random", seed=k + 1, k=7)),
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
        verify(core.merge(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    hot_parts = cases.split(hot, "four")
    for _ in range(400):
        verify(core.merge(hot_parts), exp, "高频调用")

    # 十二、工具链
    bench.main()
    print("OK quantbin")
    sys.exit(0)


if __name__ == "__main__":
    main()
