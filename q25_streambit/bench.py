
import time

import cases
import core


def main():
    for case in ("w8", "w16", "w32", "bits", "mark", "mix", "numeric"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.audit(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d bits=%d records=%d values=%d bitones=%d refs=%d "
              "skipped=%d tail=%d ms=%.3f sum=%.17g"
              % (case, len(raw), st["bits"], got["records"], got["values"],
                 got["bit_ones"], got["refs"], got["skipped"], got["tail_bits"],
                 dt, got["value_sum"]))
    raw, _m = cases.stream("bulk", 12)
    best = 0.0
    values = 0
    for _ in range(3):
        t0 = time.perf_counter()
        got = core.audit(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        values = got["values"]
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk bytes=%d values=%d bytes_per_s=%.0f" % (len(raw), values, best))
    print("done")


if __name__ == "__main__":
    main()
