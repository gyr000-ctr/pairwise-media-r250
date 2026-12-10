
import time

import cases
import core


def main():
    for case in ("one", "adj", "gaps", "sparse", "numeric", "adjacent"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.fold(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d shards=%d values=%d span=%d holes=%d skipped=%d "
              "tail=%d blocks=%d ms=%.3f sum=%.17g sq=%.17g"
              % (case, len(raw), got["shards"], got["values"], got["span"],
                 got["holes"], got["skipped"], got["tail_bytes"], st["blocks"],
                 dt, got["value_sum"], got["sq_sum"]))
    raw, _m = cases.stream("perf", 12)
    best = 0.0
    values = 0
    for _ in range(3):
        t0 = time.perf_counter()
        got = core.fold(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        values = got["values"]
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("perf bytes=%d values=%d bytes_per_s=%.0f" % (len(raw), values, best))
    print("done")


if __name__ == "__main__":
    main()
