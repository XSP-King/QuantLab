# 第 8 周：把研究代码整理成可交付项目

## 本周目标

前几周分别完成了数据分析、指标、回测、基础策略和样本外验证。本周把这些能力整理成一个可安装、可重复运行、可测试的学习项目：

- 通过一个统一的 `quantlab` 命令进入各周练习。
- 保留独立模块和函数，便于学习、复用和测试。
- 通过 `pyproject.toml` 安装本地项目并注册命令行入口。
- 为数据输入、核心计算、执行时序和报告输出建立可重复的测试。
- 明确产物目录和回测局限，避免把研究练习误当成实盘系统。

## 项目结构

```text
phase1_research_backtest/
├── main.py                         # 无需安装时的统一入口
├── pyproject.toml                  # 项目元数据、依赖和 quantlab 命令
├── requirements.txt                # 学习项目依赖
├── src/quantlab/
│   ├── analysis.py                 # 数据分析与图表
│   ├── data_loader.py              # OHLCV 读取、校验和日期排序
│   ├── indicators.py               # 技术指标与目标持仓
│   ├── strategies.py               # 基础策略信号
│   ├── backtest.py                 # 现金账户回测与订单执行
│   ├── metrics.py                  # 收益、风险和交易统计
│   ├── strategy_report.py          # 策略对比报告
│   ├── validation.py               # 参数搜索、留出验证、walk-forward
│   └── cli.py                      # 统一命令分发
├── tests/                          # 单元与集成测试
└── outputs/                        # 本地生成的报告，不纳入代码版本
```

仓库的实际模块按职责拆分，而不是强行照搬课程计划里的占位文件名。比如绩效统计放在 `metrics.py`，样本外分析在 `validation.py`，命令行入口由 `cli.py` 统一分发。

## 安装和运行

在 `phase1_research_backtest` 目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
```

`--no-deps` 表示 editable 安装项目本身时不重复安装依赖；依赖由前一条命令显式安装。

安装后可查看统一命令：

```powershell
quantlab --help
```

四个子命令分别对应前期练习：

```powershell
quantlab analyze --help
quantlab backtest --help
quantlab compare --help
quantlab validate --help
```

也可以不安装项目，直接运行根目录入口：

```powershell
python main.py --help
python main.py analyze --symbols 000001.XSHE 000002.XSHE 000004.XSHE
python main.py validate --symbol 000001.XSHE
```

常见流程是先分析数据、运行回测或策略比较，再做参数验证。命令接收的具体参数由对应模块解析；使用 `quantlab <子命令> --help` 查看完整选项。

## 测试与第一阶段验收

运行所有测试：

```powershell
python -m unittest discover -s tests -v
```

测试覆盖以下核心行为：

- OHLCV 列和数值有效性检查、重复日期检查及日期排序。
- SMA、EMA、MACD、布林带、RSI 及预热期。
- 信号在收盘后生成、订单不会在生成信号的同根日线成交。
- 买卖方向滑点、佣金最低值、卖出印花税、现金和持仓台账。
- 净值、最大回撤和已完成交易统计。
- 参数只由训练集选择、后续测试区间独立评估、滚动验证按时间前进。
- 统一 CLI 可以实际调用数据分析并生成 CSV 和图表。

## 偏差和系统边界

项目化不会自动令回测可信。使用结果前仍要核对：

- 数据是否包含当时可交易的股票，而不只是今天仍上市的股票。
- 复权、退市、停牌、交易日历及历史证券规则是否正确。
- 参数试验次数是否记录，测试集是否曾被反复查看并用于改策略。
- 交易成本、开盘成交、涨跌停及成交量简化模型是否符合研究问题。
- 报告是否同时展示收益和风险，而不是只挑最好的一条净值曲线。

本项目是单标的、长仓、日线级教学研究工具，不包含组合约束、实时行情、券商接口、订单簿、部分成交或生产级运行监控。测试通过表示实现符合当前代码假设，不表示策略未来有效，也不构成投资建议。

## 练习

1. 运行 `quantlab --help` 和各子命令的 `--help`，梳理从入口到处理函数的调用链。
2. 运行完整测试，故意破坏一条 OHLC 数据，观察 loader 如何报告错误。
3. 把一项测试改成能复现你发现的问题，再修复实现并验证。
4. 检查 `outputs/` 是否被 Git 忽略；报告应可重建，不应和源代码混在一起。
5. 选一份历史区间，完整运行 `analyze`、`compare`、`validate`，保存命令和参数，确保结果可复现。

## 阶段完成后

完成第一阶段后，你已经有一个可复现的研究与回测练习项目，可以进一步学习交易工作台、模拟撮合、持久化账户、风控和监控。不要直接把本项目改成实盘下单程序；真实交易需要单独的架构、风险控制、券商沙箱验证和合规检查。
