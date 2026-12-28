# DaTa · CNEquity 的源码改动

DaTa 在 [CNEquity](https://github.com/rootSunc/CNEquity) 的原有步骤上增加检查和增量维护。这个目录只带 37 个新增或改过的 Python 模块。没有复制历史行情、上游演示数据库、提供商配置或本地处理记录。

|要看什么|从这里开始|
|---|---|
|一次完整同步在哪些条件下触发扩展步骤|[run_cmds.py](src/cnequity/cli/run_cmds.py)|
|如何限定分钟线、日线的证券范围|[bar_scope.py](src/cnequity/steps/bars/bar_scope.py)|
|基金名录怎样传给净值任务|[etf_profiles.py](src/cnequity/steps/etf_profiles.py) 和 [fund_nav.py](src/cnequity/steps/fund_nav.py)|
|如何避免把缺行情误判成退市|[daily_delistings.py](src/cnequity/steps/daily_delistings.py)|
|现金分红和支付日如何分开核验|[daily_payments.py](src/cnequity/steps/daily_payments.py)|
|怎么处理指数历史起点|[index_history.py](src/cnequity/steps/bars/index_history.py)|

## 在独立目录还原源码

**运行仓库根目录的演示不用执行下面步骤。** 这里给需要读完整数据引擎的开发者。使用可信的 CNEquity 0.29.0 Git 工作区，基线提交为 `dd3b73ea537511fcc1d41f547dab89b7a4f7b40b`。命令在 QuantMiner 公开仓库的根目录逐行执行。克隆阶段需要访问上游。已有上游副本时可跳过克隆，替换路径。

```sh
git clone --no-checkout https://github.com/rootSunc/CNEquity.git ../cne-source
git -C ../cne-source archive --format=zip --output=../cne-upstream.zip dd3b73ea537511fcc1d41f547dab89b7a4f7b40b src LICENSE NOTICE pyproject.toml README.pypi.md MANIFEST.in
python DaTa/assemble.py ../cne-upstream.zip ../cne-with-quantminer
```

[组装脚本](assemble.py) 检查 Git 归档的提交号及改动前的逐文件摘要，目标必须为仓库外的新目录。它不下载市场数据、不运行安装程序，也不会覆盖原仓库。上述命令仅准备源码。数据源访问、包安装、授权及配置需要另行安排。若上游不再提供该提交，需要匹配的可信归档，请勿对不同版本强制套用。

公开版清除了特定证券的本地证据及生产确认记录。涉及历史退市的查询需要重新建设证据基线。不要用样例替代交易日历、上市区间或到账记录。

保留 CNEquity 的 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。改动的模块顶部均列有修改标识。
