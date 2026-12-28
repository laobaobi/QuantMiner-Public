# QuantMiner

**基于 Linux 的沪深 A 股与 ETF 数据平台，集成因子研究、组合回测与模拟投资。**

市场数据每天更新，怎样保证上个月的回测今天还能复现？QuantMiner 从数据入库开始记录版本，把**当时可见的数据、选券规则、资金预算、成交和损益**串在一起。研究者可以从一条净损益曲线追到一笔成交，再追到产生信号的价格和数据分区。

> **公开版说明**　本文介绍完整私有系统。仓库提供核心源码和可离线复现的实验，已移除真实数据、云服务器与网盘信息、访问凭据、个人因子与策略、持仓账本和私人文献。仅保留文末项目联系邮箱。公开版不连接生产环境或券商。

[系统架构](#系统架构) · [模块与技术](#模块与技术) · [Linux 部署](#linux-部署与并发) · [ETL](#数据管线) · [冷热数据](#冷热数据与版本管理) · [因子与组合](#因子与组合) · [回测与模拟](#回测与模拟) · [知识库](#知识库) · [性能验证](#性能与验证) · [运行演示](#快速运行) · [读源码](#源码导航)

| 工程问题 | QuantMiner 的处理方式 |
| --- | --- |
| 日更写入的同时，如何让回测稳定读取？ | 用不可变 Parquet 分区和版本清单隔离读写。新版本完成校验后再切换，旧实验仍能读到原来的数据 |
| 一项数据晚到，哪些研究还能运行？ | Airflow 分开检查整批采集质量与研究输入，分别判断价格类实验与净值类实验能否运行 |
| 历史分钟线越积越多，怎样降低查询和存储成本？ | DuckDB 按日期和列筛选，PyArrow 读取分区统计。冷热存储间按内容摘要复用文件，支持断点续传 |
| 回测提速以后，怎样确认结果一致？ | 同输入逐项核对信号、成交和账本。十年六因子基准的五轮对照中，耗时中位数降低 **24.6%**，峰值内存中位数降低 **23.1%**。[测量条件](#性能与验证) |

## 系统架构

完整系统采用**模块化单体加独立计算进程**。一条路径负责更新市场数据，另一条接收用户提交的实验。两条路径在计算进程汇合，研究任务只读取已经通过检查的版本。图中实线表示数据、请求或结果的传递，虚线表示调度。

```mermaid
flowchart TB
    S["行情 / 财报 / 名录 / 公告"] --> D["DaTa · CNEquity 数据管线"]
    A["Airflow 调度"] -.-> D
    D --> L["Parquet 分区与修订记录"]
    L --> V["DuckDB · 只读研究版本"]
    U["Vue 工作台 / Python SDK"] --> F["FastAPI · 校验与提交"]
    F --> Q["PostgreSQL · 任务队列"]
    Q -.-> W["Python Worker · 执行实验"]
    V --> W
    W --> R["因子计算 / 模型 / 组合构建"]
    R --> E["vn.py Alpha · 撮合与记账"]
    E --> B["历史回测与归因"]
    E --> P["模拟账户与逐日结算"]
    B --> K["实验复盘与知识库"]
    P --> K
    classDef data fill:#e6f4ff,stroke:#3982b8,color:#103a5a
    classDef compute fill:#eeeaff,stroke:#8066c2,color:#39226b
    classDef output fill:#e2f6ee,stroke:#339274,color:#154738
    class S,A,D,L,V data
    class U,F,Q,W,R,E compute
    class B,P,K output
```

| 范围 | 可用内容 | 运行条件 |
| --- | --- | --- |
| [离线实验](#快速运行) | 合成行情、数据校验、因子、两组预算、vn.py 模拟撮合与 HTML 报告 | Python 3.12 与[演示依赖](requirements.txt) |
| [公开源码](#源码导航) | DaTa 改动、研究引擎、API、前端、模型、账本和知识检索 | 可直接阅读。独立运行服务还需上游源码、数据源、额外依赖及存储配置 |
| 私有部署 | 常驻服务、Airflow DAG、远程客户端、冷归档和迁移流程 | 介绍实现方式，部署工具和个人运行环境未随仓库分发 |

## 模块与技术

[浏览器工作台](frontend/src/client.ts)使用 Vue 3 和 TypeScript 开发，Vite 负责构建，Element Plus 提供表单控件，ECharts 负责可视化。以下是侧栏中的 8 个模块。

| 工作台模块 | 主要技术 | 在系统中的用途 |
| --- | --- | --- |
| [首页总览](frontend/src/pages/Home.vue) | FastAPI、WebSocket、[ECharts](frontend/src/charts.ts) | 汇总研究截止日、市场宽度、净损益和任务进度。状态变化时通知页面刷新 |
| [市场行情](frontend/src/pages/Market.vue) | [DuckDB](quantminer/series.py)、Polars、交易日历 | 按证券和日期查行情，聚合不同周期，对比证券与行业表现 |
| [数据中心](frontend/src/pages/Data.vue) | DaTa、Airflow、Parquet、[SQL 校验](quantminer/daily_checks.sql) | 核对资产池覆盖、数据字典、采集回执、分钟线缺口和归档状态 |
| [投研中心](frontend/src/pages/Research.vue) | Python、Polars、scikit-learn、LightGBM、Optuna | 核对 Python 草稿与因子表现、维护动态标的池、训练模型、保存策略与研究观点 |
| [回测与实验](frontend/src/pages/Lab.vue) | vn.py Alpha、NumPy、SciPy | 比较选券和预算，重放成交，检查收益来源、风险、成本和样本外表现 |
| [投资管理](frontend/src/pages/Accounts.vue) | [PostgreSQL 账本](quantminer/control.sql)、账户状态机 | 从实验建立模拟账户，推进结算，跟踪现金、应收、持仓和调仓限制 |
| [知识中心](frontend/src/pages/Library.vue) | Markdown、PDF、BGE、LangGraph、MCP | 将论文、研究假设和实验关联起来，检索到原文页码与段落 |
| [系统设置](frontend/src/pages/Settings.vue) | Linux、systemd、[进程与资源监控](quantminer/monitor.py) | 区分调度故障、计算进程离线、任务排队和磁盘空间告警 |

## Linux 部署与并发

完整系统把浏览器、采集任务和计算进程分开运行。**合上笔记本后，已提交的回测和服务器上的调度仍能继续。** 本地离线示例则在启动它的计算机上运行。

| 部件 | 实际用法 |
| --- | --- |
| Linux、systemd | 由系统服务管理器常驻运行 API、计算进程和 Airflow 组件。用服务状态、进程心跳和任务日志区分服务离线、任务排队和计算失败 |
| OpenSSH、VS Code Remote SSH | 私有部署通过 SSH 转发浏览器和 Python 客户端的请求。研究代码可在远端开发，无需把整批分钟线下载到开发机 |
| Python、uv、Ruff、pytest | 隔离数据引擎与研究环境，锁定依赖，做代码检查、格式化与回归测试。公开演示另用标准库 `unittest` |
| FastAPI、Pydantic、WebSocket | 校验日期、资金、成本和实验参数。耗时任务返回任务编号，页面在状态变化时收到刷新通知 |
| PostgreSQL、Python Worker | 数据库保存任务和执行状态。Worker 是常驻取任务的进程，每次启动独立子进程完成计算，退出时释放该次任务使用的内存 |

### 多个进程怎样安全并行

[提交入口](quantminer/services.py) 用 Pydantic 校验实验参数并写入队列。[任务领取](quantminer/store.py) 在事务里检查剩余容量，再用 `FOR UPDATE SKIP LOCKED` 选择尚未被锁定的任务，同时写回执行者、尝试次数和租约。运行中以心跳续租，进程异常退出后可以识别过期任务。

[并发控制](quantminer/worker.py)读取 Linux 可用内存，并在日更窗口为采集留出资源。内存不足时减少或暂停领取新任务。

**采集侧按写入范围控制并发。** 私有部署对允许并行的历史补采按表加锁，同一张表的写入串行，不同表可以重叠执行。正式日更取得准入锁后，后来的补采等待。DaTa 仍保留数据源限速和元数据提交锁，避免两个发布同时改写目录。

## 数据管线

### 一条日线从哪里来

**ETL** 是 Extract、Transform、Load 的缩写，即抽取、转换、加载。以一个交易日的股票行情为例，一次更新包含以下工作。

| 环节 | 做什么 | 会遇到的问题 |
| --- | --- | --- |
| 抽取 · Extract | 根据证券名录、交易日和已有覆盖，只向数据源请求本批需要更新的行情 | 新股上市、证券退市、上游超时，都会影响今天应该有多少条记录 |
| 转换 · Transform | 统一证券代码、交易所、日期和字段类型。检查同一证券同一天是否重复，校验量价与交易状态 | 停牌与采集失败都可能表现为缺行情，处理方式不同 |
| 加载 · Load | 将校验后的数据整理为分区文件，登记修订并生成本批回执 | 下载结束时，仍需判断哪些数据已经发布、哪些字段还存在缺口 |
| 研究发布 | 核对研究依赖，生成可复用的数据版本 | 下一次日更不能悄悄改变已开始的实验 |

**Parquet** 是一种按列组织的文件格式。计算收盘价动量时，可以只读证券、日期和价格列。**DuckDB** 是可以直接对这些文件运行 SQL 的嵌入式分析数据库。**Polars** 则把筛选后的行列组织成数据框，完成分组、滚动窗口和排名。三者分别解决保存、查询和计算问题。

<details>
<summary>动手验证 · 用 DuckDB 直接查询一份 Parquet 文件</summary>

安装[演示依赖](#快速运行)后，在仓库根目录的 Python 环境运行。所有数据都由 `fixtures()` 生成。离开临时目录后文件自动清理。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from demo import fixtures, freeze

with TemporaryDirectory() as folder:
    path = Path(folder) / "bars.parquet"
    freeze(fixtures(), path)
    with duckdb.connect(":memory:") as db:
        row = db.execute(
            """
            SELECT symbol, count(*) AS sessions, round(arg_max(close, trade_date), 3)
            FROM read_parquet(?)
            WHERE symbol = ? AND trade_date <= DATE '2000-01-17'
            GROUP BY symbol
            """,
            [str(path), "SIM01.SH"],
        ).fetchone()
        print(row)
```

预期得到 `('SIM01.SH', 11, 12.602)`。计算 10 日动量需要这 11 个收盘价中的首尾两个价格。末尾的[成交示例](#从因子到第一笔成交)会用到这个数。

</details>

### 数据源怎样分工

[DaTa](DaTa/README.md) 沿用 CNEquity 的采集、校验和分区发布流程，在原有步骤上扩展沪深证券范围、基金名录、指数历史和权益事件。表中列出完整系统的代表性来源，每个数据集分别核对可用时间与覆盖范围。

| 数据类别 | 代表性来源 | 工程处理 |
| --- | --- | --- |
| 股票、ETF、指数行情 | 通达信协议 | [证券范围](DaTa/src/cnequity/steps/bars/bar_scope.py)控制应采清单。1 分钟、5 分钟及日线支撑[更高周期聚合](quantminer/rollup.py)，分钟窗口避开午休 |
| ETF 名录、类别和净值 | 沪深交易所、东方财富 | [基金名录](DaTa/src/cnequity/steps/etf_profiles.py)先于[净值任务](DaTa/src/cnequity/steps/fund_nav.py)完成，新上市基金可进入同批查询范围。净值日期单独核对 |
| 财务、估值、公告和权益 | 东方财富、巨潮资讯、通达信、BaoStock 等 | 区分报告期、公告日与实际可见时间，[支付日](DaTa/src/cnequity/steps/daily_payments.py)缺失时保留待核状态 |
| 退市与指数历史 | 新浪、BaoStock、交易所与指数机构 | 交叉核对[退市身份与末段行情](DaTa/src/cnequity/steps/daily_delistings.py)，分别检查[指数行情](DaTa/src/cnequity/steps/bars/index_history.py)和[成分权重](DaTa/src/cnequity/datasets/index_constituents/index_snapshots.py) |

### 为什么采集成功还要做研究检查

**Airflow** 管理任务的运行顺序、并行和重试。它用 DAG（有向无环图）表示哪些任务必须等待上游。下面是私有部署的 8 个日更任务，箭头表示依赖。为便于阅读，图中省略可从其他路径推导的依赖。离线实验无须启动 Airflow。

```mermaid
flowchart TB
    B["确定业务日期"] --> S["DaTa 同步"]
    S --> G["全局质量检查"]
    S --> R["研究输入检查"]
    S --> I["库存统计"]
    R --> C["历史分类"]
    C --> V["发布研究版本"]
    I --> V
    G --> A["整批验收"]
    V --> A
    classDef check fill:#fff3d8,stroke:#bf8e30,color:#64450d
    classDef done fill:#e2f6ee,stroke:#339274,color:#154738
    class G,R check
    class V,A done
```

例如，某只 ETF 已有当日收盘价，基金公司却尚未披露净值。只依赖合格行情的价格动量实验可能已经能跑，依赖净值的溢价率研究仍须等待。工作台分别显示**整批质量、研究版本和具体实验依赖**，避免用一个绿色状态代替三次判断。

相关实现见[每日校验 SQL](quantminer/daily_checks.sql)、[库存统计](quantminer/inventory.py)、[发布条件](quantminer/publish.py)与[数据中心](frontend/src/pages/Data.vue)。

## 冷热数据与版本管理

**热数据**是日常更新和研究频繁访问的内容。**冷数据**是为复现和长期留存而保留的版本。这里按访问用途分层。同一份旧行情如果仍被实验引用或用于计算长期因子，就仍然需要在线可读。

| 层次 | 保存什么 | 怎样读写 |
| --- | --- | --- |
| 在线数据湖 | 当前行情、历史分区、财务和事件等 | DaTa 发布 Parquet 分区。DuckDB 用 SQL 查询，PyArrow 读取分区统计信息，按日期排除无关文件 |
| 在线研究版本 | 实验用过的分区与版本清单 | 用 SHA-256 对文件内容计算摘要，相同文件只保留一份研究副本。清单记录视图定义、对象大小和截止日。校验完成后一次性切换当前版本 |
| 本地查询缓存 | Python 客户端重复请求的历史片段 | 分月复用，丢失后可再次查询。缓存无需承担备份职责 |
| 本地冷归档 | 已完整同步的研究版本和不可变 Parquet 文件 | 固定一个版本，比较摘要，只传缺少的部分，校验成功后再发布本地清单 |
| 整体迁移包 | 代码、依赖锁、实验、知识资料、控制表和可选原生数据湖 | 服务搬迁时单独导出，在隔离环境验证恢复。仅有冷归档无法还原整套工作台 |

### 上游修订行情后，旧回测如何复现

假设版本 V1 引用分区 A、B、C。后来供应商修订了 B，系统将新文件保存为 B′，重新核对后发布 V2。

```text
V1 清单 ──→ A   B   C      旧实验继续读取原来的 B
V2 清单 ──→ A   B′  C      新实验读取修订后的 B′
```

两个版本共用未变化的 A 和 C。[版本发布](quantminer/versions.py)先保存并核对对象，再检查交易日、行情、库存和市场索引。最后才原子切换当前版本指针，读者只会看到切换前或切换后的完整版本。[研究归档](quantminer/artifacts.py) 还会保留重跑所需的输入和结果信息，[引用关系](quantminer/lineage.py) 保护组合或模拟账户依赖的上游实验。

私有端的冷归档通过 SSH 分段传输，先写临时区，分段校验后再复核整份文件。中断后可复用已验证的内容。远端换版时停止混合传输。同步回执说明当时完成了哪些核验，**不会触发自动删除在线分区**。公开源码保留[存储状态和归档证据检查](quantminer/storage_review.py)，本地同步工具与实际存储配置未分发。

## 因子与组合

### 先确定当时能用哪些信息

**PIT（Point-in-Time，时点可见性）** 解决历史回测能否使用某条信息的问题。举例来说，一份报告期截至 3 月 31 日的财报若到 4 月 25 日才披露，4 月初的策略就不能读取。要求按实收时间研究时，还要再看系统何时首次观察到这条记录。这样可以防止把未来才知道的信息用于过去的决策。

[字段处理](quantminer/features.py) 会核对披露与观测时间。[历史分类](quantminer/classification.py) 按日期取可用快照。沪深 A 股、股票 ETF、债券 ETF、黄金 ETF 分池研究。今天新加入的基金不能被倒填到过去的标的池。

### 从 Python 函数到因子检验

[因子库](quantminer/factors.py) 用装饰器登记名称、类别、输入字段和公式。公开源码含 16 个内置因子以及 `ts_sum`、`ts_decay`、`ts_rank` 等公共算子。私有系统用编辑器写 Python，网页核对草稿和检验结果。[因子检查](quantminer/factor_check.py)会比较短样本和长样本的重叠区间，检查新增未来数据是否改变了过去的分数。下面是库中已注册的定义片段。

```python
@factor("momentum", "价格动量", "趋势", ["adj_close"], "P(t) / P(t−n) − 1", private=False)
def momentum(n):
    px = pl.col("adj_close")
    return px / px.shift(n) - 1
```

调用方按证券和日期排序，使用 `momentum(10).over("symbol")` 在每只证券内部取前 10 期价格。这样，上一只股票的最后一天不会参与下一只股票的计算。

| 研究步骤 | 用到的技术和判断方法 |
| --- | --- |
| [因子检验](quantminer/signals.py) | 在同一天比较不同证券。IC 衡量因子和后续收益的相关性，Rank IC 比较二者的排名。分组收益展示高分组和低分组实际相差多少 |
| [因子组合](quantminer/blend.py) | 可手动、等权或按滚动表现配权。计算历史因子表现时，只取预测期已经结束的样本 |
| [机器学习](quantminer/training.py) | 用 scikit-learn 的线性模型和树模型、LightGBM 回归或 LambdaRank 排序。按时间滚动训练，另留验证和测试区间 |
| [模型比较](quantminer/challenger.py) | Optuna 在训练与验证阶段[搜索参数](quantminer/tuning.py)。保留同区间基准，检查样本外效果、预测分布变化与模型退化 |

### 选什么、买多少、策略间怎么分资金

这三个问题分别保存决策，因此可以固定前两项，只改变第三项。

| 层次 | 示例 | 实现 |
| --- | --- | --- |
| 池内选券 | 股票、债券、黄金 ETF 各选动量最高的 1 只 | [选择与调仓](quantminer/allocation.py) |
| 证券和资产池配权 | 池内可用等权、逆波动、风险平价或最小方差。池间单独给预算 | [优化算法](quantminer/optimization.py) · [参数结构](quantminer/spec.py) |
| 策略间分配资金 | 给多因子选股和 ETF 轮动分配预算。复用兼容实验的历史决定，合并同一证券的目标后再成交 | [组合重放](quantminer/portfolio.py) · [策略预算](quantminer/budgets.py) · [分策略归因](quantminer/legs.py) |

若要检验一个主观判断，可以记录生效区间、预期超额收益和置信度，通过 Black–Litterman 模型调整原始预算，再和同区间、同成本、去掉观点的[对照实验](quantminer/research.py)比较。这样能区分判断本身带来的变化和原策略的表现。

## 回测与模拟

**回测沿历史交易日重放，模拟账户沿已发布的交易日继续记账。** 两者都使用 [Account](quantminer/execution.py)。它继承 vn.py Alpha 的 `BacktestingEngine`，把满足交易约束的委托交给 `cross_order()` 撮合。系统未启用真实券商下单。

| 环节 | 系统怎样处理 |
| --- | --- |
| 信号和执行 | 区分因子用的复权价与成交用的原始价。离线实验收盘决策，下一交易日开盘撮合。执行前检查可交易状态、价格限制、整手数量、可用资金和成交量上限 |
| 交易成本 | 按约定的佣金、最低费用、税费和滑点计算。滑点反映在成交价格内，避免再次扣减 |
| 公司行为 | [现金分红](quantminer/dividends.py)先记应收。确认来源和支付日期后，符合条件的款项才在收盘结算时转为现金。到账不会再产生一次收益 |
| 损益与归因 | [绩效报告](quantminer/performance.py)从同一份日账本计算累计净损益、基准超额、回撤、胜率和换手。[风险分析](quantminer/risk_review.py)与[观察指标](quantminer/observations.py)用于复盘 |
| 模拟结算 | [模拟账户](quantminer/paper.py)仅对开启自动结算、尚未推进到该日的账户排队。用账户、修订号和日期识别同一次请求，减少重试导致的重复入账 |

## 知识库

研究链条可以从一篇论文开始，也可以从一次不符合预期的实验回到论文。

1. **录入与版本。** 用 [CSL-JSON](quantminer/citations.py) 导入 Zotero 题录，用 pypdf 读取有文字层的 PDF。[Markdown 笔记](quantminer/notes.py)保留修订，旧引用仍指向原版本。
2. **混合检索。** [PostgreSQL 全文索引](quantminer/knowledge.py)匹配精确词语，[BGE 中文向量](quantminer/embeddings.py)检索含义相近的段落。合并两份排序后检查关键词覆盖与相关性。
3. **证据复核。** [LangGraph](quantminer/rag.py)控制检索、相关性判断和补查。证据不足时最多再尝试一次。返回结果保留文档、页码和段落，供研究者核对原文。
4. **只读协作。** [MCP 接口](quantminer/read_mcp.py)向兼容客户端提供检索与定位工具。检索流程本身不调用外部生成模型，也没有修改策略或交易的能力。

## 性能与验证

优化时先固定输入，核对结果，再比较时间和内存。下面是**完整系统的历史工程测试**，各行来自同一项测试的五轮中位数。真实输入和机器配置未分发，不能用离线小样本复现这些耗时。

| 工作负载 | 主要改动 | 优化前 → 优化后 |
| --- | --- | ---: |
| 十年区间、六因子回测 | 缩减读取列，按需计算统计量 | 60.39 秒 → 45.54 秒 |
| 同一回测的峰值内存 | 对照相同输入和计算结果 | 8,452 MiB → 6,497 MiB |
| 五千余个研究文件的完整性校验 | [限制并发数的并行读取](quantminer/integrity.py)，从 1 路到 4 路 | 12.55 秒 → 3.45 秒 |

**并发下怎样测。** 每轮同时运行两份长区间回测和 16 个读取客户端。在五轮混合请求中，5,120 次读取未记录错误，单轮 P95 的中位数为 152 毫秒。换成不同证券和日期区间以绕开结果缓存后，P95 中位数为 863 毫秒。P95 表示约 95% 的请求在该时间内完成。后一组更接近反复探索新标的时的体验。

**怎样避免用正确性换速度。** [分区裁剪](quantminer/partitions.py)只有在每个行组的元数据都能证明日期不相交时才会跳过整个文件。统计信息缺失时回到实际扫描。回测优化前后同时比较信号、成交和账本，避免仅凭最终收益相同就判定实现一致。

## 快速运行

首个实验回答一个具体问题。**保持选中的 ETF 完全相同，只换股票、债券、黄金三类资金预算，净损益会怎样变化？**

`demo.py` 生成 6 只虚构 ETF，每池 2 只。90 个模拟交易日共 540 条行情，按 10 日动量每池选 1 只，每 5 个交易日重新评估，共 16 次决策。两组账户均以 100,000 模拟元起步，佣金万分之二，每笔最低 1 模拟元，滑点万分之一。

在仓库根目录使用 **64 位 CPython 3.12**。首次安装依赖需要联网，安装后实验全程离线。按系统选择一组命令。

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

终端首行应显示 `Synthetic only | 540 rows | 90 sessions | 16 signals`。用浏览器打开 `demo.html` 查看曲线、费用和逐次选券记录。报告不会覆盖同名文件，重新运行时可换文件名，或省略 `--report demo.html`。

![同一组选券采用两种预算的累计净损益，全部使用合成行情](docs/demo.svg)

| 股票 / 债券 / 黄金预算 | 成交笔数 | 累计净损益 | 手续费 | 最大回撤 |
| --- | ---: | ---: | ---: | ---: |
| 等权 | 36 | +2,469.51 | 197.39 | −1.90% |
| 50% / 30% / 20% | 36 | +2,289.87 | 194.33 | −2.67% |

以上是合成数据的回归测试结果，日期按工作日生成，未使用交易所日历。数字用于校验程序，不能据此推断真实收益或选择投资比例。

### 从因子到第一笔成交

用 [demo.py](demo.py) 的第一期决策，可以手算到 [vn.py 模拟账本](quantminer/execution.py) 的第一行。

| 步骤 | 合成实验中发生了什么 |
| --- | --- |
| 计算动量 | `SIM01.SH` 的期初收盘价是 12.024，第 11 个交易日收盘价为 12.602。10 日动量为 `12.602 / 12.024 − 1 ≈ 4.8071%` |
| 池内选券 | 另一只股票 ETF 的动量为 −2.2989%。两组都选出 `SIM01.SH`、`SIM04.SZ` 和 `SIM06.SZ` |
| 生成目标 | 股票池预算从三分之一改到 50%。考虑价格和整手约束，第一只 ETF 的目标从 2,600 份变成 3,900 份 |
| 下一日撮合 | 开盘参考价为 12.600，加滑点并按最小报价单位处理后，成交价为 12.601 |
| 核对账本 | 等权账户第一笔金额 `2,600 × 12.601 = 32,762.60`，佣金约 6.55。成交后现金约为 67,230.85 模拟元 |

<details>
<summary>打印两组账户的第一笔成交</summary>

```python
from demo import run

_, selections, books = run()
print(selections[0])
for name, account in books.items():
    first = account.fills[0]
    print(name, first["code"], first["qty"], first["price"], round(first["fees"], 2))
```

```text
equal SIM01.SH 2600 12.601 6.55
tilted SIM01.SH 3900 12.601 9.83
```

</details>

[11 项离线测试](tests/test_demo.py)覆盖输入校验、历史因子不受未来数据影响、选券顺序、成交时序、资金对账、分红待核及报告一致性。

## 源码导航

```text
QuantMiner-Public/
├── DaTa/                  CNEquity 基线、37 个改动模块与源码组装工具
├── quantminer/
│   ├── versions.py        分区归档、清单和版本切换
│   ├── series.py          固定研究版本的只读行情查询
│   ├── services.py        网页和 Python 共用的任务入口
│   ├── store.py           PostgreSQL 队列、心跳和事务
│   ├── worker.py          执行实验并控制并发
│   ├── research.py        加载面板、评价因子、驱动回测
│   ├── portfolio.py       复用历史决策并重建多策略组合
│   ├── execution.py       交易约束和 vn.py 撮合
│   ├── paper.py           模拟账户逐日结算
│   └── rag.py             文献证据检索流程
├── frontend/src/          Vue 页面、可复用组件和图表
├── docs/                  工作流说明与合成净损益曲线
├── demo.py                离线实验入口
├── report.py              自包含 HTML 报告
├── requirements.txt       演示依赖
└── tests/test_demo.py     离线回归测试
```

- **读数据引擎**　按 [DaTa 源码组装说明](DaTa/README.md) 在独立目录还原对应的 CNEquity 基线。离线演示无需这一步。
- **读 Web 工作台**　[工作流说明](docs/PIPELINE.md) 提供前端类型检查和构建命令。编译前端不会自动创建后端数据库。公开版的[生产写入适配器](quantminer/operations.py)已禁用。
- **读研究入口**　从 [Experiment](quantminer/spec.py) 了解一次研究的完整参数，再沿 [research.run](quantminer/research.py)、[Account](quantminer/execution.py) 和[绩效报告](quantminer/performance.py)追踪输出。

## 上游项目与许可

[CNEquity](https://github.com/rootSunc/CNEquity) 是 DaTa 的上游，相关源码保留 [LICENSE](DaTa/LICENSE) 和 [NOTICE](DaTa/NOTICE)。[vn.py](https://github.com/vnpy/vnpy) 提供回测撮合引擎。[Tick Stock Panel](https://github.com/shy3130/tick-stock-panel) 为工作台的信息组织与交互提供参考。各项目的许可适用于其对应内容。

## 联系

项目交流与问题反馈可发至 <18052517923@163.com>。
