# QuantLab 第二阶段：交易工作台

本阶段第 1–2 周实现一个**纯内存、无真实券商、无数据库**的交易架构练习。目标是理解模块职责、交易数据如何流动，以及为什么“策略信号”与“实际成交”必须分开。

## 从哪里开始

如果你觉得整体流程还不清楚，建议按以下顺序：

1. 先读[架构与流程详解](ARCHITECTURE_GUIDE.md)，从模块图和交易时序图建立整体认识。
2. 再读[第 1–2 周总结和练习](WEEK_01_02_SUMMARY.md)。
3. 运行 Demo，观察订单提交与成交入账的区别。
4. 最后按详解中的阅读顺序打开源代码。

## 运行

使用 Python 3.10 或更新版本，无需安装第三方包。在本目录运行：

```powershell
$env:PYTHONPATH = "src"
python -m trading_workbench.demo
python -m unittest discover -s tests -v
```

Demo 使用合成行情。`RecordingBrokerAdapter` 只接受并记录委托，不会自动成交；Demo 随后显式构造一条虚构成交，演示 Portfolio 如何入账。这不是 PaperBroker，也不能连接真实账户。

## 当前状态和边界

- 策略只生成目标股数，不直接下单或改账户。
- Engine 负责协调行情、策略、风控、订单、Broker 和账户。
- 订单回执只代表 Broker 接受委托；只有收到 Fill，账户才更新。
- 本周只在内存运行，重启会丢失状态；没有行情数据库、自动撮合、任务调度或 API。
- 当前风控为教学起点；没有完整的资金冻结、组合级限额、日内次数、熔断或交易所规则。

数据库和恢复、完整 PaperBroker、策略运行器和监控将在后续周次开发。不要将本练习接入真实券商。

详细说明请看[架构与流程详解](ARCHITECTURE_GUIDE.md)。
