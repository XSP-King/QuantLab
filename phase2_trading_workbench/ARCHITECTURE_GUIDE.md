# 第二阶段交易工作台：结构与运行流程详解

> 这份说明对应当前第 1–2 周代码。当前系统是**进程内存中的架构练习**：没有数据库、自动撮合器或真实券商。先理解各组件如何配合，再在后续周次补持久化和 PaperBroker。

## 先用一句话理解

策略只回答“我希望最后持有多少股”；交易引擎把“目标股数”和“当前股数”相减得到订单；风控决定订单能否提交；Broker Adapter 负责把订单送到某种交易通道；成交回报回来后，订单管理器更新订单状态，Portfolio 更新现金和持仓。

**策略不下单，风控不记账，Broker 不决定策略，Portfolio 不猜测成交。**每个模块各做一件事，再由 TradingEngine 依顺序协调。

## 一、先看真实目录

```text
phase2_trading_workbench/
├── README.md                         # 快速开始
├── ARCHITECTURE_GUIDE.md             # 本架构详解
├── WEEK_01_02_SUMMARY.md             # 本周学习总结和练习
├── pyproject.toml                    # Python 项目元数据
├── src/
│   └── trading_workbench/
│       ├── __init__.py
│       ├── models.py                 # 所有模块共享的数据对象
│       ├── interfaces.py             # 模块之间的接口约定
│       ├── adapters.py               # 内存行情源、记录型 Broker、时钟
│       ├── strategies.py             # 只输出目标股数的示例策略
│       ├── risk.py                   # 下单前的基础风控
│       ├── orders.py                 # 订单状态和幂等键
│       ├── portfolio.py              # 现金、持仓、盈亏和净值
│       ├── engine.py                 # 协调一次交易周期和成交处理
│       └── demo.py                   # 可运行的单笔交易示范
└── tests/
    └── test_workbench.py             # 架构边界与交易状态测试
```

### 这些文件怎样分组

| 层 | 文件 | 通俗解释 |
|---|---|---|
| 共同语言 | `models.py` | 定义各模块传递的“表单”：行情、目标仓位、订单、成交和账户快照。 |
| 插槽/接口 | `interfaces.py` | 定义需要提供哪些操作。替换行情源或 Broker 时，其他模块不必知道其内部实现。 |
| 做决定 | `strategies.py` | 看行情和账户快照，返回目标股数；这里不允许偷偷改现金或直接调用 Broker。 |
| 做检查 | `risk.py` | 检查标的能否交易、金额和仓位是否超限、现金/可卖股数是否够。 |
| 管订单 | `orders.py` | 创建唯一订单、识别重复请求、记录提交/部分成交/完成/撤单状态。 |
| 管账户 | `portfolio.py` | 只根据成交记录入账；负责现金、股数、平均成本、费用、已实现盈亏和净值。 |
| 适配外部 | `adapters.py` | 当前提供内存行情和只记录委托的 Broker；将来可替换为行情服务或 PaperBroker。 |
| 流程协调 | `engine.py` | 按正确顺序调用其他模块，不自己计算策略指标，也不自行伪造成交。 |
| 演示和测试 | `demo.py`、`tests/` | 给出最小运行路径，并保证边界规则没有悄悄失效。 |

## 二、各组件之间传什么

### 1. 行情 `MarketBar`

一根标的日线/行情包含 `symbol`、时间、OHLC、成交量和停牌标记。`InMemoryMarketData` 保存每个标的最新一根行情：

- 请求不存在的标的会明确报错，不会假造默认价格。
- 新行情时间不能早于已保存的行情时间。
- 这些是本周的内存练习；没有行情下载、复权或数据库功能。

### 2. 目标仓位 `TargetPosition`

目标仓位是“最终想持有的股数”，不是下单数量：

- 现在持有 0 股，目标 100 股 → 买入 100 股。
- 现在持有 100 股，目标仍是 100 股 → 不下单。
- 现在持有 100 股，目标 0 股 → 卖出 100 股。
- 现在持有 100 股，目标 40 股 → 卖出 60 股。

当前只支持非负股数，也就是长仓/空仓，不支持做空。

### 3. `AccountSnapshot`

这是交给策略和风控的账户**只读快照**，包括可用现金、持仓、持仓市值、账户净值等。它不是 Portfolio 本体，策略拿不到账户的写入方法，所以不能绕过订单流程改账户。

### 4. 订单请求 `OrderRequest` 与订单 `Order`

- 请求表达“准备买/卖多少股、参考价格是多少、用什么订单类型”。
- 订单表示请求进入系统后的生命周期，并拥有本地 `order_id` 和 Broker 的 `broker_order_id`。
- 本周模型定义了市价/限价类型，但当前 Engine 示例只创建市价单；限价撮合留到后续 PaperBroker 周次。

### 5. 成交 `Fill`

成交是已发生的事实，包含唯一 `fill_id`、所属订单、买卖方向、成交股数、成交价和费用。只有收到 Fill 后，Portfolio 才真正修改现金和持仓。

**订单已提交不等于已成交。**`RecordingBrokerAdapter` 只给回执，不会自己产生 Fill。

## 三、一次 `run_cycle()` 逐步发生什么

入口是 `TradingEngine.run_cycle(strategy_id, symbols)`。以下按源码实际顺序描述。

### 第 0 步：调用者发起周期

调用者给出策略 ID 和本次处理的标的，例如 `demo_strategy` 与 `["000001.XSHE"]`。Engine 拒绝空策略 ID、空标的清单、重复标的或把单个字符串误当成标的清单。

当前没有定时器。必须由 Demo 或后续的调度程序主动调用它。

### 第 1 步：取行情

Engine 调用：

```python
bars = market_data.latest_bars(symbols)
```

返回值是 `{标的代码: MarketBar}`。Engine 检查数据没有漏标的，映射 key 和 bar 内的 symbol 一致。

### 第 2 步：更新已有持仓的盯市价

Engine 把最新收盘价交给 `Portfolio.mark_to_market()`。它只更新已经持有的标的的 `last_price`，然后拿到账户快照：

```text
equity = cash + Σ(每个持仓的股数 × 最新标记价格)
```

若当前没有持仓，行情不会凭空增加持仓，也不会改现金。

### 第 3 步：策略生成目标

Engine 调用：

```python
targets = strategy.generate_targets(bars, snapshot)
```

示例 `FixedTargetStrategy({"000001.XSHE": 100})` 只返回“目标 100 股”。它没有 `submit_order()`，也没有 `Portfolio.apply_fill()`，这是策略和执行模块隔离的关键。

### 第 4 步：把目标转换成买卖差额

对每个目标，Engine 计算：

```text
delta = target_quantity - current_quantity
```

- `delta > 0`：买入 `delta` 股。
- `delta < 0`：卖出 `abs(delta)` 股。
- `delta == 0`：已经达到目标，不做任何事。

参考价取本次行情的 `close`。这只是订单风控估算价，不代表真实成交价。

### 第 5 步：构造幂等键并查重复订单

客户端订单 ID 由以下信息组合：

```text
strategy_id | 行情时间 | symbol | side | quantity
```

相同策略、相同时间、相同标的和动作重复运行时，会找到原订单，不再新建另一笔。相同 ID 若对应不同订单内容，OrderManager 会报错，而不会误当成安全重试。

OrderManager 还会检查该标的是否已有 `NEW`、`SUBMITTED` 或 `PARTIALLY_FILLED` 活跃订单。当前简化实现遇到另一笔活跃订单会返回 `active_order_exists`，不会自动改单或撤旧单。

### 第 6 步：风控批准或拒绝

新订单交给 `BasicRiskManager.evaluate()`，返回 `RiskDecision`：

- `allowed=True`：允许进入订单创建/提交阶段。
- `allowed=False`：附有明确原因，例如 `symbol_blacklisted`、`symbol_not_tradeable`、`max_order_notional_exceeded`、`insufficient_cash` 或 `max_symbol_weight_exceeded`。

本周拒绝以 `RejectedOrder` 返回在 `EngineCycleResult.rejected_orders` 里；它**还没有写进数据库或订单日志文件**。拒绝记录的持久化是后续工程的一部分。

同一周期有多个买单时，Engine 会为已通过检查的前序订单建立一个临时估算快照，避免每一笔都把相同的现金重复使用。这只是下单前估算，不是资金冻结，也还没有把费用和真实成交价纳入预留金额。

### 第 7 步：创建订单并提交给 Broker

Engine 调用 `OrderManager.create()`，状态从 `NEW` 开始，再调用 `BrokerAdapter.submit_order()`。成功后拿到回执，并将状态更新为 `SUBMITTED`。

两个 ID 的含义：

- `order_id`：本地订单管理器里的 ID。
- `broker_order_id`：交易适配器返回的外部订单 ID。

记录型 Broker 为同一 `client_order_id` 返回同一回执，避免 Broker 层因重试重复创建委托。

### 第 8 步：周期返回

Engine 返回 `EngineCycleResult`，里面包含：

- `submitted_orders`：已提交/已存在的订单。
- `rejected_orders`：本周期被风控或活跃订单规则拒绝的请求。
- `timestamp` 和 `strategy_id`。

到这里，如果 Broker 没有成交回报，账户现金和股数**不变**。这是正确的：提交订单不是成交。

## 四、成交回报怎样更新订单和账户

成交有两种入口：

1. `engine.process_fill(fill)`：调用者已经拿到 Fill，直接交给 Engine。
2. `engine.sync_fills(order_id)`：Engine 用订单保存的 Broker ID 向 Broker 查询 Fill，再逐条处理。

每条成交按此顺序处理：

1. `OrderManager.validate_fill()`：订单必须处于已提交/部分成交状态；成交标的、方向匹配订单；累计数量不能超过委托数量；重复 `fill_id` 被识别。
2. `Portfolio.validate_fill()`：买入现金够不够、卖出持仓够不够、卖出费用会不会造成负现金。
3. `Portfolio.apply_fill()`：按成交更新现金、持仓均价、已实现盈亏和费用。相同 Fill 再次进入时不重复记账。
4. `OrderManager.record_fill()`：累计已成交数量和平均成交价；数量未满则 `PARTIALLY_FILLED`，达到委托数量则 `FILLED`。

Engine 先对两边做校验，再应用到账户和订单。这里的锁只覆盖当前 Python 进程；这不是数据库事务，进程崩溃或跨进程并发的一致性将在之后的持久化阶段处理。

## 五、订单状态图

当前状态定义：

- `NEW`：本地创建，还未提交。
- `SUBMITTED`：Broker 接受了委托，不代表已成交。
- `PARTIALLY_FILLED`：有部分成交，仍有剩余委托。
- `FILLED`：累计成交数量达到委托数量。
- `CANCELLED`：撤单请求被适配器接受。若此前部分成交，已成交部分仍保留在账户。
- `REJECTED`：OrderManager 可以把一个尚未提交的本地订单标记为拒绝；Engine 的风控拒绝目前返回 `RejectedOrder`，不创建 Order。

当前支持的主要路径：

```text
NEW ──提交成功──> SUBMITTED ──部分成交──> PARTIALLY_FILLED ──完成──> FILLED
                       │                         │
                       └──────撤单接受───────────┴──────────────> CANCELLED
```

如果 Broker 撤单失败，Engine 保留原状态；不能因为调用过撤单就假装已撤销。

## 六、用 Demo 的数字走一遍

Demo 里的合成行情和规则：

- 现金：100,000 元。
- 目标：买入 `000001.XSHE` 100 股。
- 收盘参考价：10.10 元。
- 基础风险：单笔上限 25,000 元、单标的权重上限 50%。
- 演示成交佣金：5 元。

流程：

1. 策略返回目标 100 股；当前是 0 股，所以 Engine 产生买入 100 股请求。
2. 估算金额为 `100 × 10.10 = 1,010` 元，小于单笔上限 25,000 元。
3. 预计标的权重约为 `1,010 / 100,000 = 1.01%`，低于 50%；现金足够，风控允许。
4. OrderManager 创建 `NEW` 订单，记录型 Broker 返回回执，状态变为 `SUBMITTED`。
5. 记录型 Broker 不会自动成交；Demo 明确构造一条虚构 Fill：100 股 × 10.10 元，佣金 5 元。
6. Portfolio 扣款 `1,010 + 5 = 1,015` 元，现金变为 98,985 元；持仓市值为 1,010 元。
7. 账户净值为 `98,985 + 1,010 = 99,995` 元。相对初始资金少的 5 元就是佣金。

运行可看到类似结果：

```text
SUBMITTED order-00000001 buy 100 000001.XSHE; broker_id=broker-00000001
cash=98985.00, market_value=1010.00, equity=99995.00, ...
```

这条示例刻意把“提交”与“成交”分开：Engine 提交后账户没有变化，直到 Demo 注入 Fill 后才记账。

## 七、文件调用关系怎么读

推荐按这条顺序阅读源码：

1. `models.py`：先认识每个函数传递的对象。
2. `interfaces.py`：看各模块要实现哪些方法。
3. `strategies.py`：看策略怎样返回 `TargetPosition`。
4. `risk.py`：看订单通过/拒绝的理由。
5. `orders.py`：看订单 ID、幂等和状态转换。
6. `portfolio.py`：看成交是如何变成现金和持仓的。
7. `engine.py`：把前面各块串起来；重点读 `run_cycle()`、`process_fill()`。
8. `adapters.py`：看本周的内存实现如何满足接口。
9. `demo.py`：从实际运行入口观察完整调用。

运行：

```powershell
cd phase2_trading_workbench
$env:PYTHONPATH = "src"
python -m trading_workbench.demo
python -m unittest discover -s tests -v
```

## 八、当前完成到哪里、尚未完成什么

### 当前已经能演示

- 组件之间以类型化对象/协议沟通，而不是互相访问内部变量。
- 一个调用周期里，行情、策略、风险、订单提交按职责执行。
- 成交回报驱动账户记账；重复成交 ID 不重复加减现金/持仓。
- 订单幂等、部分成交、撤单、拒单原因、负现金和超卖等边界有测试。

### 后续周次再实现

- SQLite/SQLAlchemy：持久化行情、订单、成交、账户快照和运行状态；重启恢复。
- APScheduler/任务运行器：定时触发、暂停、补跑和故障处理。
- PaperBroker：从行情撮合市价/限价单，模拟部分成交、费用、滑点和涨跌停。
- 更完整的账户级风控、熔断、审计和监控界面。
- 生产级事务、跨进程幂等、超时/重试策略和真实交易合规审查。

不要把当前内存 Demo 连接到真实券商。它展示的是**边界和流程**，不是可直接投入实盘的交易平台。

## 九、图示与读图说明

下面两张图是本项目的核心：第一张说明模块怎么分工、彼此依赖；第二张按时间顺序说明一个策略周期如何走到成交记账。

### 图 1：模块架构图

![交易工作台模块架构图：展示模块职责、调用方向和共享数据对象](images/architecture.svg)

读图时注意箭头表示“调用/传递的数据”，不是模块内部实现：

1. **TradingEngine 在中间**，负责排序和协调，不拥有策略本身。
2. **Strategy 与 Broker 没有直连箭头**：策略只能说目标，不可直接下单。
3. **Portfolio 只接成交和行情价格**：策略信号或订单回执本身不会改变账户。
4. **RiskManager 只返回结论**：通过则继续，拒绝则把原因返回给调用者。
5. `models.py` 是共享语言；`interfaces.py` 是插槽约定。日后替换实现，只要满足同一接口，Engine 不需要重写。

### 图 2：一次交易周期时序图

![一次交易周期流程图：从触发周期、生成目标和提交订单，到成交回报后更新账户](images/trading_cycle.svg)

这张时序图的分界点是 **Broker 回执** 和 **Fill 成交回报**：

- 回执只说明订单被 Broker 接受，订单从 `NEW` 变成 `SUBMITTED`。
- Fill 才代表实际成交；Fill 校验成功后，Portfolio 才扣/加现金和更新持仓。
- 若风控拒绝，请求在 `EngineCycleResult.rejected_orders` 中返回，不会进入 Broker。
- 图中调用方负责触发周期和提供/查询成交。当前没有后台调度器，后续周次才加入。
