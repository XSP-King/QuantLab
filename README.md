# QuantLab

QuantLab 是一个以学习和研究为目的的量化交易平台项目。

## 学习路线

完整的三阶段学习计划：[docs/LEARNING_PLAN.md](docs/LEARNING_PLAN.md)

- 第一阶段：策略研究与回测平台
- 第二阶段：交易工作台与模拟交易
- 第三阶段：组合策略、模型验证与生产化

## 当前进度

第一阶段：已完成数据、指标、策略、回测、绩效和参数验证学习内容。

第一阶段练习项目：[phase1_research_backtest](phase1_research_backtest/README.md)

- 第 1–2 周总结：[WEEK_01_02_SUMMARY.md](phase1_research_backtest/WEEK_01_02_SUMMARY.md)
- 第 3 周总结：[WEEK_03_SUMMARY.md](phase1_research_backtest/WEEK_03_SUMMARY.md)

第二阶段工程架构练习：[phase2_trading_workbench](phase2_trading_workbench/README.md)

- 第 1–2 周总结：[WEEK_01_02_SUMMARY.md](phase2_trading_workbench/WEEK_01_02_SUMMARY.md)
- 第 3–4 周总结：[WEEK_03_04_SUMMARY.md](phase2_trading_workbench/WEEK_03_04_SUMMARY.md)
- 架构与交易流程详解：[ARCHITECTURE_GUIDE.md](phase2_trading_workbench/ARCHITECTURE_GUIDE.md)
- 当前已完成第二阶段第 1–4 周：内存交易架构、SQLite 持久化、重启恢复、任务调度和 FastAPI；完整模拟撮合按后续周次推进。

## 项目原则

- 回测必须可复现
- 不使用未来数据
- 策略、风控和交易模块分离
- 样本外验证优先于参数搜索
- 当前不接真实券商，只使用本地数据和模拟交易
