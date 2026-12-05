# QuantLab 三阶段学习计划

> 第一阶段：策略研究与回测平台  
> 第二阶段：交易工作台与模拟交易  
> 第三阶段：组合策略、生产化与平台稳定性

## 总体目标

1. 能用数据、指标和策略完成可复现回测。
2. 能运行账户、持仓、订单、风控和模拟交易闭环。
3. 能实现多因子组合、模型验证、事件驱动、监控和部署。

完成所有阶段后，应保持以下边界：策略平台不等于实盘收益，接入券商前必须经过沙箱、纸面交易、风控测试和合规检查。

---

# 第一阶段：研究与回测平台（6–8 周）

## 阶段目标

输入任意股票和时间区间后，系统应能：

- 加载并清洗本地或网络行情
- 计算指标和交易信号
- 模拟持仓、交易、费用和滑点
- 输出收益、回撤、夏普比率和交易日志
- 比较参数并绘制图表
- 以样本外数据验证策略

## 第 1–2 周：Pandas 与数据处理

### 学习内容

- Series、DataFrame、索引和日期处理
- read_csv、筛选、排序、合并和重采样
- pct_change、rolling、shift 和向量化计算
- 缺失值、重复值和异常值处理
- Matplotlib 基础图表

### 实践任务

- 读取课程中的 000001.XSHE 日线数据
- 清洗日期并建立时间索引
- 计算日收益率和累计收益率
- 绘制收盘价和收益曲线
- 合并并比较 3–5只股票

### 阶段产出

- [phase1_research_backtest/src/quantlab/data_loader.py](../phase1_research_backtest/src/quantlab/data_loader.py)
- [phase1_research_backtest/src/quantlab/analysis.py](../phase1_research_backtest/src/quantlab/analysis.py)
- [phase1_research_backtest/README.md](../phase1_research_backtest/README.md)（运行步骤和练习题）

## 第 3 周：交易指标与绩效指标

### 学习内容

- SMA、EMA、MACD、BOLL、RSI
- 日收益率和年化收益率
- 波动率和最大回撤
- 夏普比率、胜率和交易次数
- 交易信号与持仓状态的区别

### 实践任务

- 用 Pandas 实现均线、金叉和死叉
- 实现无未来数据依赖的持仓状态
- 分别计算含成本和不含成本净值
- 找出最大回撤发生区间

### 阶段产出

- [phase1_research_backtest/src/quantlab/indicators.py](../phase1_research_backtest/src/quantlab/indicators.py)
- [phase1_research_backtest/src/quantlab/metrics.py](../phase1_research_backtest/src/quantlab/metrics.py)
- [phase1_research_backtest/WEEK_03_SUMMARY.md](../phase1_research_backtest/WEEK_03_SUMMARY.md)

## 第 4–5 周：手写回测引擎

### 回测规则

- 初始资金：100,000 元
- 收盘后产生信号，下一交易日开盘尝试执行
- 固定数量或固定仓位比例
- 模拟手续费、印花税和滑点
- 涨跌停、停牌和资金不足时禁止成交

### 数据流

1. 加载行情
2. 计算指标
3. 生成交易信号
4. 转换为目标持仓
5. 模拟交易
6. 更新账户净值
7. 保存交易日志
8. 输出绩效报告

### 阶段产出

- [phase1_research_backtest/src/quantlab/backtest.py](../phase1_research_backtest/src/quantlab/backtest.py)
- [phase1_research_backtest/src/quantlab/week4_5_demo.py](../phase1_research_backtest/src/quantlab/week4_5_demo.py)
- [phase1_research_backtest/tests/test_backtest.py](../phase1_research_backtest/tests/test_backtest.py)
- [phase1_research_backtest/WEEK_04_05_SUMMARY.md](../phase1_research_backtest/WEEK_04_05_SUMMARY.md)

## 第 6 周：实现基础策略

优先实现：

1. 买入持有策略
2. 双均线策略
3. MACD 或布林带策略

统一报告：

- 总收益和年化收益
- 最大回撤
- 夏普比率
- 胜率和交易次数
- 最大连续亏损
- 超额收益
- 换手率

### 阶段产出

- [phase1_research_backtest/src/quantlab/strategies.py](../phase1_research_backtest/src/quantlab/strategies.py)
- [phase1_research_backtest/src/quantlab/strategy_report.py](../phase1_research_backtest/src/quantlab/strategy_report.py)
- [phase1_research_backtest/src/quantlab/week6_demo.py](../phase1_research_backtest/src/quantlab/week6_demo.py)
- [phase1_research_backtest/tests/test_strategies.py](../phase1_research_backtest/tests/test_strategies.py)
- [phase1_research_backtest/WEEK_06_SUMMARY.md](../phase1_research_backtest/WEEK_06_SUMMARY.md)

## 第 7 周：参数优化与防偏差

重点防止：

- 参数过度拟合
- 未来函数
- 前视偏差
- 生存者偏差
- 交易成本偏差
- 验证集泄漏

练习：

- 固定训练区间和测试区间
- 搜索均线周期和交易成本
- 做参数敏感性测试
- 尝试滚动回测或 walk-forward 验证

### 阶段产出

- [phase1_research_backtest/src/quantlab/validation.py](../phase1_research_backtest/src/quantlab/validation.py)
- [phase1_research_backtest/src/quantlab/week7_demo.py](../phase1_research_backtest/src/quantlab/week7_demo.py)
- [phase1_research_backtest/tests/test_validation.py](../phase1_research_backtest/tests/test_validation.py)
- [phase1_research_backtest/WEEK_07_SUMMARY.md](../phase1_research_backtest/WEEK_07_SUMMARY.md)

## 第 8 周：项目化交付

推荐结构：

```text
QuantLab/
├── data/raw/
├── data/processed/
├── src/
│   ├── data_loader.py
│   ├── indicators.py
│   ├── strategy.py
│   ├── backtest.py
│   ├── metrics.py
│   └── report.py
├── notebooks/
├── tests/
├── docs/
└── main.py
```

核心测试：

- 数据读取和日期排序
- 均线和指标计算
- 信号不使用未来数据
- 买入、卖出和手续费
- 最大回撤
- 空持仓净值

### 阶段产出

- [phase1_research_backtest/main.py](../phase1_research_backtest/main.py)
- [phase1_research_backtest/pyproject.toml](../phase1_research_backtest/pyproject.toml)
- [phase1_research_backtest/src/quantlab/cli.py](../phase1_research_backtest/src/quantlab/cli.py)
- [phase1_research_backtest/tests/test_cli.py](../phase1_research_backtest/tests/test_cli.py)
- [phase1_research_backtest/WEEK_08_SUMMARY.md](../phase1_research_backtest/WEEK_08_SUMMARY.md)

## 第一阶段验收标准

- 数据加载和清洗可重复运行
- 至少三种策略可回测
- 回测不依赖未来数据
- 参数优化至少保留独立测试集
- 单次运行可输出交易日志和绩效报告
- 能解释回测中的低级偏差及局限

---

# 第二阶段：交易工作台与模拟交易（8–12 周）

## 阶段目标

把研究平台升级为可运行、可监控、可恢复的交易工作台：

- 行情和策略定时运行
- 保存账户、持仓、订单、成交和净值
- 模拟撮合与纸面交易
- 策略、风控和 Broker 相互解耦
- 程序重启后能恢复状态
- 提供状态监控和审计日志

## 第 1–2 周：工程架构与模块边界

推荐模块：

```text
app/
├── data/
├── strategy/
├── broker/
├── risk/
├── engine/
├── api/
└── reporting/
```

核心接口：

- MarketData：读取行情和状态
- Strategy：生成目标仓位或交易指令
- RiskManager：拦截不合法交易
- OrderManager：维护订单生命周期
- Portfolio：维护资金、持仓和净值
- BrokerAdapter：屏蔽券商接口差异
- TradingEngine：协调全部模块

策略只负责决策，不直接修改资金、持仓或券商账户。

### 阶段产出

- [phase2_trading_workbench/src/trading_workbench/models.py](../phase2_trading_workbench/src/trading_workbench/models.py)
- [phase2_trading_workbench/src/trading_workbench/interfaces.py](../phase2_trading_workbench/src/trading_workbench/interfaces.py)
- [phase2_trading_workbench/src/trading_workbench/engine.py](../phase2_trading_workbench/src/trading_workbench/engine.py)
- [phase2_trading_workbench/src/trading_workbench/portfolio.py](../phase2_trading_workbench/src/trading_workbench/portfolio.py)
- [phase2_trading_workbench/src/trading_workbench/orders.py](../phase2_trading_workbench/src/trading_workbench/orders.py)
- [phase2_trading_workbench/src/trading_workbench/risk.py](../phase2_trading_workbench/src/trading_workbench/risk.py)
- [phase2_trading_workbench/tests/test_workbench.py](../phase2_trading_workbench/tests/test_workbench.py)
- [phase2_trading_workbench/WEEK_01_02_SUMMARY.md](../phase2_trading_workbench/WEEK_01_02_SUMMARY.md)

## 第 3–4 周：数据库与任务调度（已实现）

实现位置：[phase2_trading_workbench/WEEK_03_04_SUMMARY.md](../phase2_trading_workbench/WEEK_03_04_SUMMARY.md)

推荐技术：

- SQLite：开发和个人使用
- PostgreSQL：生产环境
- SQLAlchemy：数据库访问
- APScheduler：定时任务
- FastAPI：后台接口

至少保存：

- 行情和财务数据
- 策略配置和运行状态
- 信号、订单、成交和持仓
- 账户净值快照
- 风险事件和系统日志

实现：

- 增量行情更新
- 重复更新校验
- 缺失数据告警
- 数据校验
- 跨进程状态持久化
- 定时任务启动、停止和补跑

## 第 5–6 周：模拟交易和撮合

先实现 PaperBroker，不接真实券商。

支持：

- 市价单和限价单
- 未成交和部分成交
- 撤单
- 手续费和印花税
- 滑点
- 涨跌停和停牌
- 资金冻结与持仓更新
- 完整成交日志

交易闭环：

```text
行情更新
→ 策略生成目标仓位
→ 风控检查
→ 创建订单
→ 模拟撮合
→ 更新持仓和资金
→ 保存交易记录
→ 更新净值
```

重点测试重复执行、重启恢复、撤单、负现金和超仓。

## 第 7 周：策略运行器（已实现）

运行器应保存：

- 策略参数
- 运行状态
- 最后处理日期
- 最近信号
- 决策日志
- 异常和告警

支持：

- 启动、停止、暂停和恢复
- 日频或月频调仓
- 重启恢复
- 防止重复委托
- 手动补跑

## 第 8 周：风控模块（已实现）

风控至少覆盖：

- 单只股票仓位上限
- 全组合仓位上限
- 单笔交易金额
- 当日交易次数
- 最大回撤熔断
- 连续亏损熔断
- 涨跌停和停牌拦截
- 黑名单拦截
- 委托前资金和持仓校验
- 重复信号拦截

区分：

- 警告：记录告警
- 限制：拒绝交易
- 熔断：停止策略
- 平仓：执行紧急卖出

## 第 9–10 周：监控界面（已实现）

使用 FastAPI 和 Streamlit 可降低第一版复杂度。

页面：

- 总览和净值曲线
- 策略管理
- 持仓与账户
- 今日信号和订单
- 成交记录
- 风控中心
- 数据状态
- 系统日志

支持手动暂停、停止和数据补跑，但关键操作要记录审计日志。

## 第 11–12 周：稳定性与工程化（已实现）

实现总结：[第二阶段第 7–12 周](../phase2_trading_workbench/WEEK_07_12_SUMMARY.md)。

重点学习：

- 状态持久化
- 幂等键和乐观锁
- 数据库事务
- 日志轮转
- 重试和超时
- API 鉴权
- 配置与密钥分离
- Docker 部署
- 数据备份
- 单元、集成和恢复测试

幂等键示例：

```text
strategy_id + trade_date + symbol + action
```

## 第二阶段验收标准

- 数据更新后能保存到数据库
- 模拟账户可完成完整交易闭环
- 策略重复运行不会重复下单
- 程序重启可恢复未完成订单和持仓
- 风控拒绝交易可追踪原因
- 资金、持仓和日志彼此一致
- 至少有一个监控页面
- 核心交易模块和风控模块有自动测试
- 未接入真实券商即可稳定运行

---

# 第三阶段：组合策略与生产化（12–16 周）

实现总结：[第三阶段第 1–16 周](../phase3_portfolio_production/WEEK_01_16_SUMMARY.md)。

## 阶段目标

平台升级为稳定、可扩展、可验证的量化研究与交易系统：

- 多资产组合和行业暴露
- 多因子选股与组合优化
- 正确的机器学习验证
- 事件驱动架构
- 更真实的交易成本和撮合
- 生产监控、部署和灾难恢复

## 第 1–2 周：组合与资产管理（已实现）

学习：

- 股票池筛选
- 等权、市值加权和因子加权
- 横截面收益
- 基准和超额收益
- 换手率和集中度
- 行业暴露和跟踪误差
- 组合回撤与波动率

项目任务：

- 构建多只股票组合
- 与指数买入持有比较
- 分析个股权重和行业权重
- 记录调仓成本和换手率

## 第 3–4 周：因子研究（已实现）

学习因子：

- 动量和反转
- PE、PB 和股息率
- ROE、利润增速和现金流
- 历史波动和最大回撤
- 成交额、换手率和市值
- 均线和技术指标

研究规则：

- 财务数据按发布时间使用
- 去极值和标准化
- 行业或市值中性化
- 区分截面排名和绝对阈值
- 成本和滑点进入收益计算
- 明确训练区间和测试区间

## 第 5–6 周：组合优化（已实现）

实现：

- 等权重
- 最小方差
- 风险平价
- 最大夏普比率
- 市值和行业约束
- 单股上限
- 换手率约束
- 权重平滑
- 协方差收缩

组合优化不能只追求最高点估收益，应加入多场景和参数敏感性测试。

## 第 7–8 周：机器学习策略（已实现）

学习：

- 时间切分和 rolling training
- Purged K-fold 和 Embargo
- 分类、排序或概率标签
- 随机森林和梯度提升树
- 特征重要性和可解释性
- 数据漂移和模型衰减

推荐标签：

- 未来5日收益分位数
- 收益是否超过交易成本阈值
- 股票截面收益排名

机器学习目标是辅助因子排序，而不是绕过回测、风控和交易成本。

## 第 9–10 周：事件驱动架构（已实现）

事件流：

```text
行情事件
→ 因子更新
→ 策略决策
→ 风险检查
→ 生成订单
→ Broker 回报
→ 账户更新
→ 风险快照
→ 通知
```

学习：

- 消息队列
- Redis、Celery 或 RQ
- 异步任务
- 乱序事件
- 幂等事件
- 快照恢复
- 延迟监控
- 数据和事件版本

每个事件保存策略版本、数据版本、时间戳、事件ID和幂等键。

## 第 11–12 周：真实回测升级（已实现）

回测引擎支持：

- 市价单和限价单
- 涨跌停、停牌和退市
- 分红和复权
- 买卖价差
- 市场冲击
- 部分成交
- 无法成交的剩余委托
- 调仓延迟和交易单位限制
- 冻结资金和可用资金

验证方式：

- 分段回测
- Rolling walk-forward
- 随机扰动回测
- 压力场景
- 参数敏感性
- 成本敏感性

报告至少展示基准、回撤、交易次数、换手率和不同区间表现。

## 第 13–14 周：生产部署（教学环境已实现）

学习并实现：

- Docker 和 Docker Compose
- PostgreSQL 和 Redis
- Prometheus 和 Grafana
- 结构化日志
- 健康检查
- 配置和密钥管理
- 数据库备份
- 灾难恢复演练
- 策略和数据版本管理
- 紧急停止、撤单和熔断

真实部署前必须隔离模拟和实盘环境，并具备人工确认和最大损失边界。

## 第 15–16 周：验收与压力测试（已实现）

最低验收标准：

- 至少三个独立策略
- 至少一个多因子组合
- 至少一个模型策略
- 完整因子文档
- 每次调仓可复现
- 模拟交易资金一致
- 委托前风控拦截
- 完整交易审计日志
- 支持历史行情回放
- 支持断线和崩溃恢复
- 支持一键停止策略
- 支持撤销全部未成交订单
- 支持备份和恢复
- 核心接口有自动测试
- 有压力和敏感性报告

建议测试：

- 核心交易模块覆盖率不少于90%
- 模拟交易完整闭环
- 崩溃恢复和未成交订单一致性
- 网络断线和数据库异常
- 数据漂移和模型衰减
- API 鉴权和密钥管理
- 最大回撤和熔断触发

## 第三阶段推荐技术栈

- Python、Pandas、NumPy、Polars
- SQLAlchemy、PostgreSQL
- Redis、Celery/RQ
- FastAPI
- Streamlit 或 React
- scikit-learn、XGBoost、Optuna
- Docker
- Prometheus、Grafana
- pytest

---

# 每周通用节奏

每周建议安排：

- 30%：阅读、资料和概念
- 50%：编码和调试
- 10%：测试和数据复核
- 10%：复盘、文档和风险记录

每完成一个模块，至少回答：

1. 输入和输出是什么？
2. 什么情况下会失败？
3. 如何防止未来数据泄漏？
4. 如何验证资金、持仓和交易费用？
5. 如何重启或恢复？
6. 最大风险是什么？
7. 风控在哪里拦截？

# 最终提醒

量化平台的核心不是“做出最高收益曲线”，而是建立可复现、可审计、可止损、可恢复的决策系统。任何回测收益都必须被交易成本、样本外区间、参数敏感性、数据偏差和实盘风险共同检验。
