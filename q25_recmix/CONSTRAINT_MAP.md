# 约束核对表：q25_recmix

> 交付组件：`core/core.py`（`align(chunks)` / `reset_stats()` / `stats()`，仅 Python 标准库）。
> 未改动 `check.py`、`cases.py`、`bench.py`、`witness.py` 任何一字节；验收以
> `cd q25_recmix && python check.py` 的原始输出为准：结尾打印 `OK recmix`、退出码 0。
> 下列“补充测量”脚本放在仓库外的 `/tmp/recmix_work/`（仅用于取峰值/比值等
> `check.py` 成功路径不打印的数值），其原始输出贴在文末；权威判据仍是 `check.py`。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 单维、多位移、最大维数与混维数流在各种切分下逐项一致 | `core/core.py:262` `align` 入口；`:139` `_drain` 顺序解析；`:93-136` `_ingest` 环形映射（`acc[j] += dv[(j+rot)%dim]` 的不回绕/回绕两段）；`:78-90` 维数确立 | `check.py:154-158` 第一节：8 个语料 × whole/byte/pairs/random(seed 2/5/17) 共 48 组，每组同时比对 `check.exact` 与 `witness.align` | `python check.py` → `OK recmix`（连续 5 次退出码均 0）；独立差分 `python3 /tmp/recmix_work/diff.py` → `DIFF runs=1205 fatals=0 fails=0`，且与 `check.exact` 九个字段逐位相同（无 non-bit-identical 提示） |
| C2 | 短流枚举全部两个切点结果一致；同一份流重放多遍结果相同 | 跨块残前缀状态机 `:163-205`（carry ≤520B，任意字节边界拼装）；流尾收尾 `:208-219`；调用内状态全部局部化 `:62-75`、`:267-268`，无跨调用残留 | `check.py:170-175` 第三节枚举 tiny(48B) 全部 `a≤b` 切点对（1225 组三片段）；`:178-181` 第四节同一 mixed 流重放 30 遍；另 `:335-339` 400 次高频 pairs 调用 | `python check.py` → `OK recmix`；压力脚本 `python3 /tmp/recmix_work/concur.py` → `hot 2000 ok; stats {'bytes': 432, 'records': 6}` |
| C3 | 与只读参照逐项相对误差 ≤1e-12，计数与位移异或精确相等 | 结果九字段 `:246-256`；收尾用 `math.fsum` 求 `sum_abs/sq_sum`、线性求 `max_abs_dim` `:229-241`，累加浮点序列与 `check.exact` 同序（`array('d')` 存取不改变 double 位） | `check.py:84-99` `verify`（整数键精确、浮点 `REL=1e-12`）；`:116-119` 同时比 `exact` 与 `witness`；`:196-204` 第六节 numeric（1e150、1e16+1、±5e-324 次正规）三切分 | check 打印行 `case=numeric ... sum_abs=2e+150 sq=1.9999999999999998e+300`；`python3 /tmp/recmix_work/extra.py` 乱序记录重放：`shuffled-record numeric nrec=3 OK`，与 Fraction 高精度参照差 ~1e-15 |
| C4 | 含 NaN/无穷记录整条丢弃、尾部残记录只计残量，之后同一入口仍可继续 | 入账前整条有限性扫描 `:109-113`（cast 路径）/`:127-130`（struct 回退），发现非有限即 `skipped+=1; return`，不触碰 acc/rotxor/records；残记录 `:208-219`（短头 tail=全部剩余字节；取值区不足 tail=头后字节数，均计 1 次 skipped）；每次 `align` 新建 `_Account` | `check.py:230-248` 第八节：2 条非有限记录丢弃后 `skipped==2 records==2`；35B 截尾 `tail_bytes==27 skipped==1`；5B 残头 `tail_bytes==5 skipped==1`；`:227-228` 坏记录后复算 | `python check.py` → `OK recmix`（第八节断言全部通过）；差分套件 60 组随机含 NaN/Inf/次正规流 ×4 切分 `fails=0` |
| C5 | 4 KB / 1 MB / 4 MB 三档单次调用新增内存峰值 ≤4 KB，已消费字节等于输入长度 | 完整记录零拷贝 `memoryview.cast('d')` `:103-107`；逐维累加器 `array('d')`（64 维仅 512B）`:84`；跨块只拼装 ≤520B `bytearray` `:201`；统计 `_STATS` `:52-59`、`:256-258` | `check.py:250-271` 第九节：`tracemalloc` 峰值 `peak>4096` 即 FAIL；`stats()["bytes"]!=len(blob)` 即 FAIL；并闭式核对 0.25 常量流三个聚合值 | `python3 /tmp/recmix_work/measure.py` 原始行：`MEM 4kb len=4160 peak=1712`、`MEM 1mb len=1048320 peak=1696`、`MEM 4mb len=4193280 peak=1696`（均 ≤4096，stats.bytes 分别等于输入长度）；额外切块压力 `MEM 4mb/random32 peak=2939`、per-record 切块 `peak=1704`、random256 `peak=2971`、生成器输入 `peak=1696/3323` |
| C6 | 吞吐 ≥ 只读参照 20 倍；规模放大 10 倍每取值耗时上升 ≤10%；8 线程并发一致 | 热路径无大缓冲、无逐记录 tuple 保留：头用 `struct.Struct("<HHI")` `:46`/`:154`，值用 cast 视图 + 两段无取模映射 `:115-120`；线性复杂度；无锁、无共享可变账目 | `check.py:273-304` 第十节 `best_pair` 同序交错计时比值与 10× 每取值涨幅；`:306-339` 第十一节 8 线程 Barrier 并发 + 并发后复算 + 400 次高频 | `python check.py` → `perf bytes=46080 values=5120 bytes_per_s=90567296` … `OK recmix`（比值/涨幅不达标会在第十节 FAIL）；`python3 /tmp/recmix_work/perf.py`：`witness best 17.891 ms | core best 0.513 ms | ratio 34.9x`、`per-value growth 2.5% (limit 10%)`、4MB `145.4 MB/s`；`python3 /tmp/recmix_work/ratio_loop.py` 8 轮比值 `33.3x…35.0x`（最小 33.3x）；`python3 /tmp/recmix_work/concur.py`：16 线程 ×20 轮 ×9 语料 ×(列表/生成器) `concurrency errors: [] count 0`，check 自带 8 线程段随 5 次 `OK recmix` 通过 |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 六类唯一编号常量 `:40-44`：51001 维数越界/不一致 `:80-86`；51002 位移≥维数 `:89-90`；51003 标志非零 `:87-88`；51004 账目非有限 `:242-244`（均 `raise ValueError(码)`，且校验顺序与 `check.exact` 一致，先于载荷完整性判断）；51005/51006 走计数不抛异常 | `check.py:206-228` 第七节 7 个致命体各测整段与逐字节切分并断言 `ValueError.args[0]==码`；`:230-248` 第八节两类跳过；差分脚本 `mal` 段对 7 个畸形体再测 whole/byte/random 三种切分 | `python check.py` → `OK recmix`（若编号不符会打印 `畸形记录错误码 …` 并 `sys.exit(1)`）；`diff.py` 末段 `MAL` 无任何输出且汇总 `fails=0`；连续 5 次 `python check.py` 退出码均为 0 |

## 复现命令（权威验收）

```bash
cd q25_recmix
python check.py     # 功能+精度+资源+边界+性能+稳定性；期望结尾 “OK recmix”，退出码 0
python bench.py    # 只打印各语料指标与 perf 吞吐
```

最近一次原始输出（`/tmp/recmix_work/evidence/check_final.txt`、`bench_final.txt`）：

```text
$ cd q25_recmix && python check.py
case=one bytes=40 records=1 values=4 dim=4 rot_xor=0 skipped=0 tail=0 ms=0.004 sum_abs=4.375 sq=7.578125
case=dim1 bytes=128 records=8 values=8 dim=1 rot_xor=0 skipped=0 tail=0 ms=0.006 sum_abs=28 sq=784
case=rot bytes=360 records=5 values=40 dim=8 rot_xor=0 skipped=0 tail=0 ms=0.009 sum_abs=1275 sq=224145
case=dim64 bytes=1560 records=3 values=192 dim=64 rot_xor=46 skipped=0 tail=0 ms=0.032 sum_abs=99.461296995916285 sq=246.41707947435685
case=mixed bytes=432 records=6 values=48 dim=8 rot_xor=7 skipped=0 tail=0 ms=0.015 sum_abs=27.26708171173717 sq=105.15474091733628
case=numeric bytes=120 records=3 values=12 dim=4 rot_xor=2 skipped=0 tail=0 ms=0.006 sum_abs=2e+150 sq=1.9999999999999998e+300
case=zeros bytes=216 records=3 values=24 dim=8 rot_xor=2 skipped=0 tail=0 ms=0.005 sum_abs=0 sq=0
perf bytes=46080 values=5120 bytes_per_s=90567296
done
OK recmix
exit=0
```

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。（实现仅用 `math`、`struct`、`sys`、`array`。）
- 验收命令：`cd q25_recmix && python check.py`（桩必须失败、参考实现必须通过；本组件已通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 注：在本机用 `python3 -I check.py`（隔离模式隐含 `-P`）会因脚本目录不在 `sys.path` 而 `import bench` 失败；按 README 用普通 `python check.py` 运行即可。
