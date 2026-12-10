# 约束核对表：q25_bitfold

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 字数 0/1/2/64/1000/4096/16384 与全零、全满字流都与只读金标逐项一致 | `src/lib.rs:300` `scan`（主循环 `chunks_exact(512)` + 转置累加，尾部逐字展开） | `tests/spec.rs` `empty_and_single`、`sizes_cover_all`、`all_zero_and_all_ones`、`golden_vectors_from_seeded_columns` | `cargo test --release --offline -q` → `test result: ok. 13 passed; 0 failed` |
| C2 | 逐位置位总数等于 64 个位计数之和，掩码与计数异或精确相等 | `src/lib.rs:275` `transpose64`（转置后第 b 行 popcount 即位 b 计数）；`src/lib.rs:346-360` 汇总 digest/zero_bits/max_bit | `counts_invariants` | `cargo test --release --offline -q` → `test result: ok. 13 passed; 0 failed` |
| C3 | 同一份字流上比现状实现快 20 倍以上 | `src/lib.rs:313-332` 主循环（64 字一块转置 + popcount，避免摊平面重扫） | `speedup_over_baseline` | `cargo run --release --offline --bin bench` → `bitfold ratio=829.66x peak_extra=0 B allocs=0`（`base_ms=122.035 scan_ms=0.147 ns_per_word=1.12`） |
| C4 | 单次调用堆分配次数为 0、分配峰值 0 字节，且不随字数增长 | `src/lib.rs:300-365` 全部状态驻留栈上（`counts [u64;64]`、`block [u64;64]`），无 Vec/Box | `zero_heap_allocation`、`size_matrix` 内 `mem.allocs==0 && mem.peak==0` 断言 | bench 原始行 `bitfold ratio=829.66x peak_extra=0 B allocs=0 ...`；`cargo test --release --offline -q` → `13 passed; 0 failed` |
| C5 | 4 KB / 1 MB / 4 MB 三档单次不超过 50 毫秒，规模放大 10 倍每字耗时涨幅 ≤10% | `src/lib.rs:300` `scan` | `size_matrix`、`per_word_scaling` | `cargo test --release --offline -q -- --nocapture` → `4KB bytes=4120 words=512 rate=0.235 Gword/s`、`1MB bytes=1048600 words=131072 rate=0.717 Gword/s`、`4MB bytes=4194328 words=524288 rate=0.778 Gword/s`；`13 passed; 0 failed` |
| C6 | 六类致命畸形各返回唯一错误码且不 panic；尾部多余字节按跳过型忽略并计数 | `src/lib.rs:123-151` `header`（六类致命校验，Code 51001–51006）；`src/lib.rs:303` `skipped` 计数 | `error_codes_are_fixed_numbers`、`tail_bytes_ignored_and_replay` | `cargo test --release --offline -q` → `test result: ok. 13 passed; 0 failed` |
| C7 | 尺度 1e150 与极值位型下加权和与精确整数参照相对误差 ≤1e-12；8 线程并发一致 | `src/lib.rs:356-363` u128 整数加权和单次转 f64 再乘尺度（与参照同口径）；`scan` 无共享状态可重入 | `precision_on_extreme_scales`、`concurrent_matches_single` | `cargo test --release --offline -q` → `test result: ok. 13 passed; 0 failed` |

## 约定

- 只允许使用标准库，不引入第三方 crate，离线构建。
- 验收命令：`cd q25_bitfold && cargo test --release --offline -q`。
- 指标只认测试与 `bench` 打印的原始输出，不接受口头结论。

## 实测记录（2026-12-11，rustc 1.99.1，WSL2 x86_64，12 核）

```
$ cargo test --release --offline -q
test result: ok. 13 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.06s

$ cargo test --release --offline -q -- --nocapture
4KB bytes=4120 words=512 rate=0.235 Gword/s
1MB bytes=1048600 words=131072 rate=0.717 Gword/s
4MB bytes=4194328 words=524288 rate=0.778 Gword/s
test result: ok. 13 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.06s

$ cargo run --release --offline --bin bench
bitfold bytes=1048600 words=131072 base_ms=122.035 scan_ms=0.147 ns_per_word=1.12
bitfold ratio=829.66x peak_extra=0 B allocs=0 ones=4195596 digest=130596 and=0000000000000000 or=ffffffffffffffff weighted=6.04902279536067750e23
```

全套件连续 6 次运行均 13/13 通过。
