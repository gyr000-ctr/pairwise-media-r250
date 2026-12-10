
import time

import cases
import core


def main():
    for case in ("one", "minbins", "maxbins", "same", "zeros", "skewed", "mixed"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.merge(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d lanes=%d skipped=%d bins=%d total=%d nonempty=%d "
              "peak=%d med=%d tail_bin=%d tail=%d ms=%.3f mean=%.17g"
              % (case, len(raw), got["lanes"], got["skipped"], got["bins"],
                 got["total"], got["nonempty"], got["peak_bin"],
                 got["median_bin"], got["tail_bin"], got["tail_bytes"], dt,
                 got["weighted_mean"]))
    raw, _m = cases.stream("perf", 12)
    best = 0.0
    lanes = 0
    for _ in range(3):
        t0 = time.perf_counter()
        got = core.merge(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        lanes = got["lanes"]
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("perf bytes=%d lanes=%d bytes_per_s=%.0f" % (len(raw), lanes, best))
    print("done")


if __name__ == "__main__":
    main()
