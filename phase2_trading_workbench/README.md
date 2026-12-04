# QuantLab 第二阶段：交易工作台

本阶段第 1–4 周已实现交易架构、SQLite 持久化、重启恢复、定时任务和 FastAPI 控制接口。第 1–2 周建立纯内存模块边界；第 3–4 周在不接真实券商的前提下，把行情、订单、成交、账户快照、风控和审计保存到本地 SQLite，并支持定时周期和补跑。

## 从哪里开始

如果你觉得整体流程还不清楚，建议按以下顺序：

1. 先读[架构与流程详解](ARCHITECTURE_GUIDE.md)，从模块图和交易时序图建立整体认识。
2. 再读[第 1–2 周总结和练习](WEEK_01_02_SUMMARY.md)。
3. 阅读[第 3–4 周 SQLite 与任务调度总结](WEEK_03_04_SUMMARY.md)。
4. 运行内存 Demo，观察订单提交与成交入账的区别。
5. 运行持久化 Demo，观察重启恢复、数据库和 API。
6. 最后按详解中的阅读顺序打开源代码。

## 运行

使用 Python 3.10 或更新版本。在本目录安装依赖并运行：

```powershell
python -m pip install -e .
$env:PYTHONPATH = "src"
python -m trading_workbench.demo
python -m trading_workbench.persistent_demo
python -m unittest discover -s tests -v
```

内存 Demo 使用合成行情。`RecordingBrokerAdapter` 只接受并记录委托，不会自动成交；Demo 随后显式构造一条虚构成交，演示 Portfolio 如何入账。持久化 Demo 使用 SQLite 保存行情、订单、成交、账户快照、风控和审计。加上 `--serve` 可启动 FastAPI 和交互式文档：

```powershell
python -m trading_workbench.persistent_demo --serve
# 打开 http://127.0.0.1:8000/docs
```

这不是完整 PaperBroker，也不能连接真实账户。

## 当前状态和边界

- 策略只生成目标股数，不直接下单或改账户。
- Engine 负责协调行情、策略、风控、订单、Broker 和账户。
- 订单回执只代表 Broker 接受委托；只有收到 Fill，账户才更新。
- 第 3–4 周已通过 SQLite 保存行情、订单、成交、账户快照、任务、风险事件和审计；进程重启可恢复状态。
- APScheduler 支持周期任务、暂停、恢复和立即补跑，FastAPI 支持常用只读和控制接口。
- 当前风控为教学起点；没有完整的资金冻结、组合级限额、日内次数、熔断或交易所规则。
- 完整 PaperBroker、撮合、策略运行器和监控界面将在后续周次开发。不要将本练习接入真实券商。

详细说明请看[架构与流程详解](ARCHITECTURE_GUIDE.md)。
