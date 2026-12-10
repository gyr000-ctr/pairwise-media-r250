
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
HDR = 12
MAXPOS = 2097152
MAXCNT = 65536
MAXSH = 256
INF = float("inf")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def exact(blob):
    """第二条参照：直接在整块字节上随机取址，分片表按到达顺序登记。"""
    n = len(blob)
    at = 0
    nacc = 0
    nsh = 0
    values = 0
    skipped = 0
    tail = 0
    lo = -1
    hi = -1
    spans = []
    vals = []
    abss = []
    sqs = []
    maxsh = 0.0
    while at < n:
        if n - at < HDR:
            tail = n - at
            break
        start, cnt, flags = struct.unpack_from("<III", blob, at)
        at += HDR
        nsh += 1
        if nsh > MAXSH:
            raise ValueError(51001)
        if flags:
            raise ValueError(51004)
        if cnt == 0 or cnt > MAXCNT:
            raise ValueError(51002)
        if start + cnt > MAXPOS:
            raise ValueError(51003)
        end = start + cnt
        for s, e in spans:
            if start < e and s < end:
                raise ValueError(51005)
        if n - at < cnt * 8:
            tail = n - at
            skipped += 1
            break
        got = []
        bad = False
        for k in range(cnt):
            x = struct.unpack_from("<d", blob, at)[0]
            at += 8
            if x != x or x == INF or x == -INF:
                bad = True
                at += (cnt - k - 1) * 8
                break
            got.append(x)
        if bad:
            skipped += 1
            continue
        nacc += 1
        spans.append((start, end))
        values += cnt
        if lo < 0 or start < lo:
            lo = start
        if end > hi:
            hi = end
        vals.extend(got)
        for x in got:
            abss.append(abs(x))
            sqs.append(x * x)
        sh = math.fsum(got)
        if abs(sh) > maxsh:
            maxsh = abs(sh)
    span = 0 if lo < 0 else hi - lo
    return {"shards": nacc, "values": values, "span": span, "holes": span - values,
            "value_sum": math.fsum(vals), "abs_sum": math.fsum(abss),
            "sq_sum": math.fsum(sqs), "max_abs_shard": maxsh,
            "skipped": skipped, "tail_bytes": tail}


INT_KEYS = ("shards", "values", "span", "holes", "skipped", "tail_bytes")


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in INT_KEYS:
        if k not in got:
            fail("%s 缺字段 %s" % (tag, k))
        if got[k] != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got[k], exp[k]))
    for k in ("value_sum", "abs_sum", "sq_sum", "max_abs_shard"):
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

    got = core.fold(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.fold(parts), tag + "/只读参照")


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
    # 一、功能：区间形态 × 任意切分
    for case in ("one", "adj", "gaps", "sparse", "numeric", "zeros", "adjacent"):
        raw, _marks = cases.stream(case, 7)
        for mode, k in (("whole", 0), ("byte", 0), ("pairs", 0), ("value", 0),
                        ("random", 2), ("random", 7), ("random", 31)):
            both(raw, cases.split(raw, mode, seed=k, k=k), "%s/%s%d" % (case, mode, k))

    # 二、连续处理：同一入口交替处理不同批，批间不残留状态
    docs = []
    for case in ("adj", "gaps", "numeric", "sparse", "zeros", "one"):
        raw, _m = cases.stream(case, 13)
        docs.append((case, raw, exact(raw)))
    for _round in range(3):
        for case, raw, exp in docs:
            verify(run(cases.split(raw, "value")), exp, case + "/连续轮%d" % _round)

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(run([raw[:a], raw[a:b], raw[b:]]), exp, "切点(%d,%d)" % (a, b))

    # 四、重放：同一份流反复推进，结果逐次相同
    raw, _m = cases.stream("adjacent", 23)
    exp = exact(raw)
    for _ in range(30):
        verify(run([raw]), exp, "重放")

    # 五、精度：极端尺度与近抵消
    raw, _m = cases.stream("numeric", 9)
    exp = exact(raw)
    for mode in ("whole", "byte", "value", "random"):
        got = run(cases.split(raw, mode, seed=3, k=4))
        verify(got, exp, "numeric/" + mode)
        verify(got, witness.fold(cases.split(raw, mode, seed=3, k=4)), "numeric/" + mode)
    if not exp["values"]:
        fail("numeric 语料为空")

    # 六、边界：七类畸形各给唯一编号，致命型终止、跳过型继续
    ok = cases.shard(0, [1.0, 2.0])
    fatal = [
        (51001, [cases.shard(i * 4, [1.0]) for i in range(MAXSH + 1)]),
        (51002, cases.shard(0, [])),
        (51002, cases.shard(0, [1.0] * (MAXCNT + 1))),
        (51003, cases.shard(MAXPOS - 1, [1.0, 2.0])),
        (51004, cases.shard(0, [1.0], flags=1)),
        (51005, cases.shard(0, [1.0, 2.0]) + cases.shard(1, [3.0, 4.0])),
        (51005, cases.shard(0, [1.0, 2.0]) + cases.shard(1, [3.0, 4.0, 5.0])),
    ]
    for code, body in fatal:
        if isinstance(body, list):
            body = b"".join(body)
        for parts in ([body], [body[i:i + 1] for i in range(len(body))]):
            try:
                core.fold(parts)
                fail("畸形分片 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形分片错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形分片抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(run(cases.split(ok + cases.shard(9, [5.0]), "value")),
           exact(ok + cases.shard(9, [5.0])), "坏片之后复算")

    # 七、跳过型：坏取值整片丢弃，相邻分片照常计入；尾部残片只计残量
    skip = (cases.shard(0, [1.0, 2.0])
            + cases.shard(2, [float("nan"), 4.0])
            + cases.shard(5, [8.0])
            + cases.shard(6, [float("inf")]))
    got = run([skip])
    verify(got, exact(skip), "跳过型")
    if got["skipped"] != 2 or got["shards"] != 2 or got["values"] != 3:
        fail("跳过型账目不对: %r" % (got,))
    trunc = cases.shard(0, [1.0, 2.0, 3.0])[:-3]
    got = run([trunc])
    if got["tail_bytes"] != 5:
        fail("尾部残片残量 %r 期望 5" % (got["tail_bytes"],))
    if got["shards"] != 0:
        fail("残片不应计入分片数: %r" % (got,))
    head_only = cases.shard(0, [1.0])[:7]
    got = run([head_only])
    if got["tail_bytes"] != 7 or got["shards"] != 0:
        fail("残头账目不对: %r" % (got,))

    # 八、区间不变量：空洞等于跨度减覆盖，邻接区间空洞为零
    for case in ("adj", "gaps", "adjacent", "sparse"):
        raw, _m = cases.stream(case, 31)
        got = run([raw])
        if got["holes"] != got["span"] - got["values"]:
            fail("%s 空洞不等于跨度减覆盖: %r" % (case, got))
    got = run([cases.stream("adj", 5)[0]])
    if got["holes"] != 0:
        fail("邻接区间空洞不为零: %r" % (got,))

    # 九、资源：4 KB / 1 MB / 4 MB 三档新增内存峰值（取值全为 0.5，结果可闭式核对）
    for name, unit, times in (("4KB", "4kb", 1), ("1MB", "1mb", 1), ("4MB", "4mb", 1)):
        blob, _m = cases.stream(unit, 4)
        core.reset_stats()
        got, peak = peak_of(lambda: core.fold([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("bytes", -1) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("shards", -1) != got["shards"]:
            fail("%s 分片计数与自报不一致" % name)
        if got["holes"] != 0:
            fail("%s 邻接区间空洞不为零" % name)
        if got["value_sum"] != 0.5 * got["values"]:
            fail("%s 取值之和 %r 与 0.5 倍取值个数不符" % (name, got["value_sum"]))
        if got["sq_sum"] != 0.25 * got["values"]:
            fail("%s 平方和 %r 与闭式值不符" % (name, got["sq_sum"]))
        if abs(got["max_abs_shard"] - 0.5 * (got["values"] // max(got["shards"], 1))) > 1e-9:
            fail("%s 单分片合计最大值 %r 与闭式值不符" % (name, got["max_abs_shard"]))
        if times != 1:
            fail("规模档配置错误")

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后每取值耗时涨幅不超过 10%
    small, _m = cases.stream("perf", 12)
    big, _m = cases.stream("perf10", 12)
    g_small = exact(small)
    g_big = exact(big)
    tb, tn = best_pair(lambda: witness.fold([small]), lambda: core.fold([small]), 3)
    verify(core.fold([small]), g_small, "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.fold([small])
    core.fold([big])
    t_small = float("inf")
    t_big = float("inf")
    for _ in range(9):
        t0 = time.perf_counter()
        core.fold([small])
        dt = time.perf_counter() - t0
        if dt < t_small:
            t_small = dt
        t0 = time.perf_counter()
        got = core.fold([big])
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
    for case in ("adj", "gaps", "sparse", "adjacent"):
        raw, _m = cases.stream(case, 41)
        blocks.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = blocks[(k + r) % len(blocks)]
                verify(core.fold(cases.split(raw, "random", seed=k + 1, k=7)),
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
        verify(core.fold(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    hot_parts = cases.split(hot, "pairs")
    for _ in range(400):
        verify(core.fold(hot_parts), exp, "高频调用")

    # 十二、工具链
    bench.main()
    print("OK batchred")
    sys.exit(0)


if __name__ == "__main__":
    main()
