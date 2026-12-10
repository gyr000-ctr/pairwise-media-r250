# 约束核对表：q25_batchred

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

实现入口：`core/core.py` 的 `fold(shards)`（`core/__init__.py` 经 `from .core import *` 导出），
仅使用 Python 标准库（`struct`、`math.fsum`）。验收命令：`cd q25_batchred && python check.py`，
最终输出 `OK batchred`、退出码 0（2026-12-11 复跑，原始输出见文末“运行证据”）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 邻接、带空洞、稀疏、单分片与全零区间在各种分片粒度下逐项一致 | 流式游标 `_Reader`（`core/core.py:73-138`，任意切块/跨边界拼装，不缓存整段）；批解码 `_scan_shard`（`core/core.py:195-265`）；区间表与跨度/空洞 `fold`（`core/core.py:294-329, 356-371, 377-388`）；整数键逐项相等判定 `check.py:106-116` | `check.py:178-183` 第一节：7 个语料 × whole/byte/pairs/value/random(2/7/31) 共 49 组，每组同时比对 `exact` 与 `witness`；另加独立模糊 157167 项检查（见证据 E4） | `python check.py` 输出 `case=adj bytes=316 shards=3 values=35 span=35 holes=0 …`、`case=gaps … span=109 holes=93`、`case=sparse bytes=1368 shards=32 values=123 span=3618 holes=3495`、`case=zeros` 经第一节 `zeros` 全模式比对通过；末尾 `OK batchred`，退出码 0 |
| C2 | 短流枚举全部两个切点（分片头、取值中间）结果一致；同一份流重放多遍结果相同 | 累加只依赖字节流顺序（`_Reader` 按拉取顺序消费；`_PartialSum` 与切块无关，`core/core.py:141-192`）；每次调用状态全部为局部变量，模块级仅 `_STATS` 计数器（`core/core.py:22-33, 373-375`） | `check.py:194-200` 第三节对 `tiny`（38 字节）枚举全部 `a≤b` 三切点；`check.py:202-206` 第四节 `adjacent` 整流传 30 遍；`check.py:186-192` 第二节 3 轮交替批 | 第三节/第四节无任何 `FAIL`（否则 `check.py` 以 `FAIL 切点…`/`FAIL 重放` 退出）；最终 `OK batchred`。独立复算：模糊套件对 12 条 ≤90 字节流枚举全部三切点（约 5 万次调用）与 40 条流的 6 种切分整数键全等，`fuzz checks=157167 failures=0`（E4） |
| C3 | 与只读参照逐项相对误差 ≤1e-12，跨度与空洞精确相等 | 有符号和用 Shewchuk 非重叠部分和（`_PartialSum`，`core/core.py:141-192`）；尺度集中批走 C 级 `math.fsum`、尺度悬殊批逐值精确累加（`core/core.py:51-54, 246-252`）；分片事务边界与部分和无损合并（`core/core.py:331-354, 268-271`）；容差判定 `check.py:17, 117-124`（`REL=1e-12`，地板 `1e-300`） | `check.py:208-216` 第五节 numeric（1e16±1、1e150、±5e-324、1e-300）× whole/byte/value/random，分别比对 `exact` 与 `witness`；`check.py:141-144` `both()` 对所有功能组双参照比对 | 原始行：`case=numeric bytes=160 shards=4 values=14 span=14 holes=0 skipped=0 tail=0 blocks=1 ms=0.012 sum=30000000000000004 sq=3.9999999999999996e+300`，与 `check.exact`/`witness.fold` 同值（复算见 E3）；`span/holes` 为整数精确相等 |
| C4 | 含 NaN 或无穷的分片整片丢弃、尾部残片只计残量，之后同一入口仍可继续 | 非有限判定 `x!=x or x==±inf`（`core/core.py:231, 259`）；坏片跳过剩余载荷并 `return True`，片内累加器不提交（`core/core.py:242-244, 341-344`）；流尾细粒度残量：跨边界拼装不足一个单元时 `_ShortTail(已凑字节数)`（`core/core.py:63-70, 109-122, 256, 334-339`），载荷残片 `skipped+=1`、残头不计 skipped（与 `check.py:259-262` 期望一致）；无调用间状态 | `check.py:244-262` 第七节（NaN/Inf 账目 `skipped==2,shards==2,values==3`；`[:-3]` 期望 `tail_bytes==5`；`[:7]` 期望 `tail_bytes==7`）；`check.py:241-242` 致命畸形后复算；`check.py:186-192` 连续轮次 | `python check.py` 全节通过并打印 `OK batchred`（第七节任一断言失败会 `FAIL 尾部残片残量…期望 5` 等并退出 1）。独立探针：`shard(0,[1,2,3])[:-3] → tail_bytes=5, shards=0`；`shard(0,[1])[:7] → tail_bytes=7`；混合坏片 `(skipped,shards,values)=(2,2,3)`（E4 含 8 类坏值×4 切分与 37 种截断×3 切分） |
| C5 | 4 KB / 1 MB / 4 MB 三档单次调用新增内存峰值 ≤4 KB，已消费字节等于输入长度 | 不缓存整段流：`_Reader` 只持有当前片段引用与 ≤12 字节拼装缓冲（`core/core.py:73-138`）；区间表为固定 `bytearray(6*256)=1536` 字节的 3 字节打包表（`core/core.py:49-50, 294-297`）；批元组 ≤32 个 float（约 0.6–1 KB，`core/core.py:49, 220-223`）；`tracemalloc` 峰值断言 `check.py:147-153, 275-283` | `check.py:274-295` 第九节三档（`cases.stream("4kb"/"1mb"/"4mb",4)`），断言 `peak<=4096`、`stats["bytes"]==len(blob)`、`stats["shards"]==got["shards"]` 及闭式数值 | `python check.py` 退出 0（峰值超 4096 会打印 `FAIL 4MB 单次调用新增内存峰值…`）。同机制独立测量（`tracemalloc.start/reset_peak`）原始行：`4kb bytes=4144 peak=3410 … stats_bytes=4144 shards=4`、`1mb bytes=1049344 peak=3329 … stats_bytes=1049344 shards=64`、`4mb bytes=4197376 peak=3329 … stats_bytes=4197376 shards=256`（E2） |
| C6 | 吞吐 ≥ 只读参照 20 倍；规模放大 10 倍每取值耗时涨幅 ≤10%；8 线程并发一致 | 热路径 C 层批量 `struct.unpack_from`（`core/core.py:56-58, 220-223`）+ 尺度集中批 `math.fsum`（`core/core.py:246-248`）；O(取值数) 单遍、O(256) 区间表；全部状态局部、模块计数器仅在返回前写一次（`core/core.py:373-375`） | `check.py:297-328` 第十节 `best_pair` 3 次交替取最小比 `ratio=tb/tn>=20` 与 perf→perf10 每取值耗时 `per_b<=1.1*per_s`；`check.py:330-363` 第十一节 8 线程 Barrier×2 轮 random 切分比对 + 400 次高频调用 | 最终 `python check.py` 通过第十/十一节并打印 `OK batchred`；`python bench.py` 原始行 `perf bytes=40984 values=5120 bytes_per_s=105527661`（check 内嵌 bench 当次为 `bytes_per_s=113192658`）。用 `check.best_pair(...,3)` 同口径复算：`witness_min=14.3212ms core_min=0.3831ms ratio=37.38x`；9 次最优口径 `small=71.8ns/val big=72.7ns/val growth=1.28%`；8 线程模糊并发 48 轮零不一致（E1/E4） |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止；七类各有唯一编号 | 编号常量 `core/core.py:36-43`；致命判定顺序与两参照一致：51001 分片数（`311-313`）→51004 标志（`314-315`）→51002 个数（`316-317`）→51003 位置（`318-320`）→51005 重叠（`322-329`），均 `raise ValueError(51xxx)`；51006/51007 为跳过账目（`231/259/341-344/334-339`） | `check.py:218-242` 第六节 7 组致命构造（含 257 片、cnt=0/65537、越界、flags=1、两种重叠），每组 `[body]` 与逐字节切分都断言 `ValueError.args[0]==code`；`check.py:244-262` 第七节两类跳过；`check.py:127-138` 防片段重复消费 | `python check.py` 全节通过、`OK batchred`（错误码不符会打印 `FAIL 畸形分片错误码…期望…`）。独立模糊：51001..51005 各多构造变体×whole/byte/random 切分共数十组全部精确抛码；边界 256 片、cnt=65536、end=2097152、邻接端点均正常计入；`fuzz checks=157167 failures=0`（E4） |

## 约定

- 只允许使用 Python 标准库；实现仅 `import struct` 与 `from math import fsum`（`core/core.py:19-20`），无第三方依赖。
- 验收命令：`cd q25_batchred && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 未改动 `check.py`、`cases.py`、`bench.py`、`witness.py` 及 `core/__init__.py`；唯一功能改动文件为 `core/core.py`（由 `NotImplementedError` 桩替换为完整实现）。

## 运行证据（2026-12-11，环境 Python 3.12.16，Linux WSL2）

E1. 权威验收（命令：`cd /home/gyr/feedback/uid80308/q25_batchred && python check.py`，退出码 0）原始尾部：

```
case=one bytes=52 shards=1 values=5 span=5 holes=0 skipped=0 tail=0 blocks=1 ms=0.007 sum=-1.6936739990171719 sq=4.6605211891794935
case=adj bytes=316 shards=3 values=35 span=35 holes=0 skipped=0 tail=0 blocks=1 ms=0.027 sum=-1.836632296807819 sq=32.451440078992036
case=gaps bytes=176 shards=4 values=16 span=109 holes=93 skipped=0 tail=0 blocks=1 ms=0.020 sum=0.62849454712893582 sq=13.375551004337666
case=sparse bytes=1368 shards=32 values=123 span=3618 holes=3495 skipped=0 tail=0 blocks=1 ms=0.125 sum=31.349933861832934 sq=127.67958965854217
case=numeric bytes=160 shards=4 values=14 span=14 holes=0 skipped=0 tail=0 blocks=1 ms=0.012 sum=30000000000000004 sq=3.9999999999999996e+300
case=adjacent bytes=7968 shards=24 values=960 span=960 holes=0 skipped=0 tail=0 blocks=1 ms=0.133 sum=459540 sq=299201552.5
perf bytes=40984 values=5120 bytes_per_s=113192658
done
OK batchred
```

E2. 内存峰值（与 `check.py:147-153` 相同的 `tracemalloc.start/reset_peak/get_traced_memory` 口径，
命令 `python3 -I /tmp/bred_work/memprobe.py`）原始行：

```
4kb  bytes=    4144 peak= 3410 cur=  477 stats_bytes=4144 shards=4 blocks=1
1mb  bytes= 1049344 peak= 3329 cur=  304 stats_bytes=1049344 shards=64 blocks=1
4mb  bytes= 4197376 peak= 3329 cur=  304 stats_bytes=4197376 shards=256 blocks=1
maxcnt65536 bytes=524300 peak=3205 cur=304 sum=8192.0
bigtail peak=3889 cur=304 tail=0 skipped=1 shards=255
```

三档规定语料峰值 3410/3329/3329 均 ≤ 4096；`check.py` 第九节同口径断言通过。

E3. 性能倍数与规模放大（复用 `check.best_pair` 的 3 次交替最优口径，命令内联 `python3 -I -c ...`）：

```
check-style best_pair(3): witness_min=14.3212ms core_min=0.3831ms ratio=37.38x (gate>=20)
ratio: witness=14.565ms core=0.398ms -> 36.6x (gate20)
scaling: small=71.8ns/val big=72.7ns/val growth=1.28% (gate<=10%)
```

`python bench.py` 原始行：`perf bytes=40984 values=5120 bytes_per_s=105527661`，末尾 `done`。

E4. 独立差分/边界/并发模糊（脚本 `/tmp/bred_work/fuzz.py`，直接导入仓库 `cases/witness/core/check`，
对 157167 个断言点逐一比对 `check.exact` 与只读 `witness.fold`，覆盖随机合法区间、
gauss/均匀/二进分数/1e16·1e150·次正规/近抵消六种数值 regime、乱序分片、whole/byte/pairs/value/random
切分、短流全切点、七类错误多变体、细粒度尾残量、8 线程并发与 500 次高频调用）：

```
==== fuzz checks=157167 failures=0 ====
ALL FUZZ PASSED
```

该模糊曾捕获并已修复两个真实问题：(a) 坏片前已读出的取值曾泄漏进全局合计——
现改为“分片事务 + 片内累加器提交”（`core/core.py:331-354`）；(b) 尺度悬殊批的
“整批 fsum 后再合并”会吞掉低位——现对跨度 >2^64 的批逐值走 Shewchuk
（`core/core.py:246-252`）。修复后 harsh 流 `it2` 的 `value_sum` 与两参照同为
`4.9999999999999999e+100`。
