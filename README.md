# QuantMiner

**面向 A 股与 ETF 的数据工程和量化研究工作台。** 从一笔成交出发，可以追溯到当时可见的行情、选券依据、组合预算和执行成本。

本仓库提供能在本机复现的合成行情实验，以及数据接入、研究引擎和 Web 工作台的参考源码。安装依赖后，实验全程离线，无需注册数据源、连接服务器或配置交易账户。

## 同一组选券，换一种配权，会发生什么？

实验生成 6 只虚构 ETF，分成股票、债券、黄金三个池，每池两只。用过去 10 个模拟交易日的动量在各池选 1 只，每 5 个交易日重新评估。两组组合共享同一份选券记录，只改变三类资产的预算。收盘后发出的目标最早在下一交易日开盘撮合。

![两组预算下的累计净损益，使用合成行情](docs/demo.svg)

| 预算顺序为股票 / 债券 / 黄金 | 成交笔数 | 累计净损益 | 手续费 | 最大回撤 |
| --- | ---: | ---: | ---: | ---: |
| 等权 | 36 | +2,469.51 | 197.39 | −1.90% |
| 50% / 30% / 20% | 36 | +2,289.87 | 194.33 | −2.67% |

**全部数值来自程序生成的 540 条合成行情**，覆盖 90 个模拟交易日和 16 次决策。初始资金 100,000 模拟元，佣金万分之二、每笔最低 1 模拟元，滑点万分之一。净损益已计入交易成本。这个例子用来核验计算过程，不能据此推断真实收益或选择投资比例。

## 在本机复现

使用 **64 位 CPython 3.12**。先在仓库根目录创建独立环境，按操作系统选择一组命令。首次安装依赖需要联网。

**Windows · PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py --report demo.html
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

**Linux · Bash**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py --report demo.html
.venv/bin/python -m unittest discover -s tests -v
```

用浏览器打开生成的 `demo.html`，对照两条累计净损益曲线和逐次选券记录。程序拒绝覆盖同名报告。再次运行可换文件名，或省略 `--report demo.html` 只看终端摘要。

```text
Synthetic only | 540 rows | 90 sessions | 16 signals
```

## 一次研究怎样流转

```mermaid
flowchart LR
    A["6 只虚构 ETF"] --> B["DuckDB 校验"]
    B --> C["Parquet 写入与回读"]
    C --> D["Polars 按证券计算动量"]
    D --> E["各池选券"]
    E --> F["等权预算"]
    E --> G["分资产预算"]
    F --> H["vn.py 撮合与逐日记账"]
    G --> H
    H --> I["损益核对与报告"]
```

| 要验证的问题 | 代码入口 | 实验中的检查 |
| --- | --- | --- |
| 同一天、同一证券出现两行怎么办？ | [demo.py · freeze](demo.py) | 拒绝重复主键、非法价格和不完整截面，临时分区写入后逐行回读 |
| 今天的因子会用到明天的数据吗？ | [factors.py](quantminer/factors.py) | 按证券排序计算，改变后续行情后核对历史分数 |
| 选券和配权能否单独研究？ | [demo.py · select / allocate](demo.py) | 分别生成两组目标，逐期断言所选证券完全一致 |
| 账上的收益如何解释？ | [execution.py · Account](quantminer/execution.py) | 扩展 vn.py 的回测引擎，检查成交时序，逐证券损益加总与账户权益变化一致 |
| 分红何时成为可用资金？ | [dividends.py](quantminer/dividends.py) | 独立测试覆盖支付证据缺失时保留应收款的情形 |

完整的实验断言见 [tests/test_demo.py](tests/test_demo.py)。报告生成逻辑见 [report.py](report.py)。

## 继续读工程源码

- **数据接入** · [DaTa](DaTa/README.md) 在 CNEquity 的同步流程中处理证券范围、基金名录、指数历史、退市和分红支付日期。目录附基线说明和源码组装工具。
- **数据质量与版本** · [工作流说明](docs/PIPELINE.md) 解释为什么要分别判断全局数据质量和一次研究的输入可用性，以及 Airflow 与数据引擎如何分工。
- **因子与组合** · [研究任务](quantminer/research.py)、[资产配置](quantminer/allocation.py)、[绩效分析](quantminer/performance.py) 和 [模拟账本](quantminer/paper.py) 可按依赖顺序阅读。
- **工作台** · [Vue 页面](frontend/src/pages) 与 [Python API](quantminer/api.py) 展示如何把库存、研究、回测、模拟和知识库组织到一个界面。

### 可复现范围

[requirements.txt](requirements.txt) 只覆盖离线实验。工作台服务、数据采集和调度需要自行配置数据源、依赖、存储和访问控制。仓库不附带真实行情、账户、个人因子、模型权重、持仓、生产配置或调度凭据。演示不会向券商发送指令。

## 上游项目

数据接入基于 [CNEquity](https://github.com/rootSunc/CNEquity)，保留其 [许可证](DaTa/LICENSE) 和 [声明](DaTa/NOTICE)。回测依赖 [vn.py](https://github.com/vnpy/vnpy)，行情计算使用 [DuckDB](https://duckdb.org/) 与 [Polars](https://pola.rs/)。上游许可适用于各自对应的内容。

## 联系

项目交流与问题反馈可发至 <18052517923@163.com>。
