# 约束核对表：q25_streambit

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 1、2、4 字节宽度与位字段记录混排、填充记录、标记与引用记录在任意切分下逐项一致 | `core/core.py:144-219`（头解析与类型分派）、`221-290`（填充跳过/位字段）、`292-410`（8/16/32 数值与引用） | `check.py` 一节 `both(...)`：one/w8/w16/w32/bits/mark/pad/mix/zeros/numeric × whole/byte/pairs/random | `python check.py` → 末尾 `OK streambit`（功能节无 FAIL 即逐项相等） |
| C2 | 短流枚举全部两个切点（记录头、载荷、取值中间）结果一致；同一份流重放多遍结果相同 | 跨片状态全在局部标量 `acc/nb/ci/phase/remain`（`core/core.py:74-105`），无流间残留 | `check.py` 三节 `tiny` 全切点枚举、四节 40 遍重放与 `[raw,raw]` 连播 | `python check.py` → `OK streambit` |
| C3 | 与只读参照逐项相对误差 ≤1e-12，计数与位数精确相等 | 整数路径记录内整数求和 `core/core.py:385`；f32 路径 Neumaier 补偿 `332-351` | `check.py` 五节 numeric 精度（同时对 `exact` 与 `witness` 两条参照）、`verify()` 容差 1e-12 | `python check.py` → `OK streambit`；`bench.py` 打印 `sum=1.0000000151474663e+30` |
| C4 | 跳过型坏记录丢弃后前后记录照常计入，流尾残位静默丢弃，之后同一入口仍可继续 | NaN/无穷 `core/core.py:318-331`、坏引用 `166-174`；残位 `412-419`；无实例字段，天然可复用 | `check.py` 七节跳过型、八节尾部截断、六节末“坏流之后复算” | `python check.py` → `OK streambit`；独立复算 `skipped=2 refs=1 records=4` |
| C5 | 4 KB / 1 MB / 4 MB 三档单次调用新增内存峰值 ≤4 KB，已消费位数等于输入总位数 | 无任何逐值/逐片容器，累加器有界（`core/core.py:74-90`），`_STATS` 写回 `421-422` | `check.py` 九节 `peak_of` 三档与 `stats()` 位数核对 | `4KB: peak=824 B`、`1MB: peak=928 B`、`4MB: peak=880 B`，`bits_match=True`（均 ≤4096） |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每取值耗时上升 ≤10%；8 线程并发一致 | 整字补位 `core/core.py:121-131` 与各阶段内层自补位循环；整数快路径 `357-389` | `check.py` 十节性能/规模、十一节 8 线程 Barrier 并发 | 实测 `witness 7.871 ms core 0.335 ms ratio 23.50x`；每值耗时 `55.31 ns→55.77 ns`，涨幅 `0.83%`；并发节通过 → `OK streambit` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 错误码常量 `core/core.py:36-41`；致命 raise `159/165/179/183/187/200`；跳过 `169/318-331` | `check.py` 六节六类畸形（含单字节切分）、七节跳过型 | 独立复算 51001/51002/51003/51004 全部抛 `ValueError(对应码)`，51005/51006 计入 skipped 后继续，输出 `ALL ERROR/EDGE CHECKS PASS` |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。
- 验收命令：`cd q25_streambit && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
