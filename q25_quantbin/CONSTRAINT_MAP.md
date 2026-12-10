# 约束核对表：q25_quantbin

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 桶数上下界、同向量重复路、全零路、极端倾斜与多路混排下逐项一致 | core/core.py 零拷贝主路径（nb 范围 `MINBINS..MAXBINS` 校验）、全零判 `s==0` 计 51006、32 位槽大整数累加 `acc_pack` | check.py 第一节 9 语料 × 6 切分、第五节守恒不变量 | `python check.py` → `OK quantbin`；`python bench.py` → `case=maxbins ... bins=64 ...`、`case=same ... lanes=4 ...`、`case=skewed ... nonempty=2 peak=23 ...` |
| C2 | 短流枚举全部两个切点（头、计数区中间）结果一致；同一份流重放多遍结果相同 | core/core.py carry 模式（`hold<HDR` 补头、`hold<length` 补计数区）+ 残片仅在迭代器耗尽结算 | check.py 第三节切点 (a,b) 全枚举、第四节 30 遍重放 | `python check.py` → `OK quantbin`（切点三重切片与重放均过 `verify`） |
| C3 | 与只读参照逐项相对误差 ≤1e-12，计数总和与非空桶数精确相等 | core/core.py 结尾整数加权和 `weighted += c * _POW2[k]` 与 `mean = scale * (weighted / total)`；整数字段全部精确 | check.py `both()` 同时比对 `exact()` 与 `witness.merge()`，第六节 numeric(1e150) | `python check.py` → `OK quantbin`；bench `case=... mean=...` 与参照逐项一致 |
| C4 | 全零快照按跳过型丢弃、尾部残片只计残量，之后同一入口仍可继续 | core/core.py `if s == 0: skipped += 1`（51006）；流尾 `if hold:` 计 51007 与 `tail_bytes`；无跨调用状态，merge 为纯函数 | check.py 第七节坏路后复算、第八节跳过型/残片/残头 | `python check.py` → `OK quantbin`（残片 tail=43/9、skipped=1 断言通过） |
| C5 | 4 KB / 1 MB / 4 MB 三档单次调用新增内存峰值 ≤4 KB，已消费字节等于输入长度 | core/core.py 定长 `carry=bytearray(272)`、定长大整数累加器与 `[0]*64`，无随规模分配；`_STATS` 累计 `st_bytes` | check.py 第九节三档 `peak_of` + `stats()["bytes"]` 核对 | `python check.py` → `OK quantbin`；独立实测 4 MB(4193280 B) 峰值 `peak new memory=1949 bytes (need <=4096)`，`stats {'bytes':10386432,'lanes':72128}` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每桶耗时上升 ≤10%；8 线程并发一致 | core/core.py 整路 `int.from_bytes` 一次大整数加法 + 每 128 路 `_flush` 进位，热路径无逐计数 Python 循环；`_LOCK` 仅护模块计数器 | check.py 第十节 `best_pair` 倍数与每桶耗时、第十一节 8 线程 Barrier | `python check.py` → `OK quantbin`；独立实测 `speedup 60.3x (need >=20)`、`per-bin ... growth=-3.20% (need <=10%)`、并发无错误 |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | core/core.py 51001→51002→51003→51004→(一致性 51002/51004)→51005 致命 `raise ValueError`；51006/51007 仅 `skipped+=1` 后继续 | check.py 第七节 10 组致命构造（整块+逐字节切分）、第八节跳过型 | `python check.py` → `OK quantbin`；强化测试补 NaN/负尺度/3 字节切分均报精确编号 |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。（实现仅 import `struct`、`threading`）
- 验收命令：`cd q25_quantbin && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。

## 关键测量（独立复核，未改动任何检查脚本）

命令：`python check.py`（连续 3 次均输出 `OK quantbin`）。

- 吞吐：witness 15.061 ms vs core 0.250 ms → **60.3 倍**（门槛 20）。
- 规模放大 10 倍每桶耗时：15.63 ns → 15.13 ns，**涨幅 −3.20%**（门槛 ≤10%）。
- 4 MB 输入新增内存峰值：**1949 字节**（门槛 4096）。
- 1e150 尺度 numeric 语料加权均值通过 1e-12 相对误差比对（check.py 第六节）。
- 七类错误码 51001–51007 唯一且致命/跳过语义正确；8 线程并发结果与单线程一致。
