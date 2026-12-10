
import time

import cases
import core


def main():
    for case in ("one", "dim1", "rot", "dim64", "mixed", "numeric", "zeros"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.align(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d records=%d values=%d dim=%d rot_xor=%d skipped=%d "
              "tail=%d ms=%.3f sum_abs=%.17g sq=%.17g"
              % (case, len(raw), got["records"], got["values"], got["dim"],
                 got["rot_xor"], got["skipped"], got["tail_bytes"], dt,
                 got["sum_abs"], got["sq_sum"]))
    raw, _m = cases.stream("perf", 12)
    best = 0.0
    values = 0
    for _ in range(3):
        t0 = time.perf_counter()
        got = core.align(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        values = got["values"]
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("perf bytes=%d values=%d bytes_per_s=%.0f" % (len(raw), values, best))
    print("done")


if __name__ == "__main__":
    main()
