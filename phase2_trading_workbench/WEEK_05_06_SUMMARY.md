# 第二阶段第 5–6 周：PaperBroker 与模拟撮合

## 学习目标

第 5–6 周实现一个不连接真实券商的模拟撮合器。策略和风控依然只看现有接口，Broker 负责把委托和行情转换成 Fill（成交）。

## 新增模块

- `paper.py`：`PaperBrokerConfig` 和 `PaperBroker`
- `test_paper_broker.py`：市价、限价、部分成交、撤单、停牌和费用测试

## 市价单和限价单

市价买入按以下近似价格成交：

```text
成交价 = 最新收盘价 × (1 + 买入滑点)
```

市价卖出按：

```text
成交价 = 最新收盘价 × (1 - 卖出滑点)
```

限价买入只有当行情最低价不高于限价时成交：

```text
bar.low <= limit_price
```

限价卖出只有当行情最高价不低于限价时成交：

```text
bar.high >= limit_price
```

成交价取限价与收盘价中符合方向的保守价格。市场跌停、停牌或成交量为零时不会撮合。

## 部分成交和撤单

`PaperBrokerConfig.partial_fill_ratio` 控制单根 K 线最多成交多少比例的剩余委托：

- `1.0`：一根 K 线可全部成交。
- `0.5`：每次最多成交剩余数量的 50%，需要后续行情继续成交。

撤单只取消未成交部分。已经成交的数量和对应持仓不会撤销。

```text
SUBMITTED
  → PARTIALLY_FILLED
  → CANCELLED

SUBMITTED
  → FILLED
```

## 资金冻结和持仓冻结

PaperBroker 提交买单时，根据参考价和最大滑点估算资金并冻结：

- 部分成交释放对应冻结资金。
- 撤单释放剩余冻结资金。
- 卖出冻结可卖持仓数量。
- 成交后释放已卖数量。

通过以下属性查询：

```python
broker.frozen_cash
broker.frozen_positions
```

这里的冻结是模拟实现，不等同于券商真实资金流水。实际账户资金和持仓仍由 `Portfolio` 在收到 Fill 后更新。

## 手续费和印花税

成交费用由配置决定：

- `commission_bps`：按成交额计算佣金。
- `fixed_commission`：每笔固定手续费。
- `stamp_duty_bps`：卖出成交印花税。
- `slippage_bps`：市价单滑点。

```text
佣金 = 成交额 × commission_bps / 10000 + fixed_commission
卖出印花税 = 成交额 × stamp_duty_bps / 10000
```

每笔 Fill 独立携带 `commission` 和 `other_fees`，避免在 Portfolio 外偷偷扣款。

## 运行方式

```powershell
cd phase2_trading_workbench
$env:PYTHONPATH="src"
python -m unittest discover -s tests -v
```

使用一个模拟 Broker：

```python
from trading_workbench.paper import PaperBroker, PaperBrokerConfig

broker = PaperBroker(PaperBrokerConfig(
    commission_bps=1.0,
    fixed_commission=0.0,
    stamp_duty_bps=0.0,
    slippage_bps=5.0,
    partial_fill_ratio=1.0,
))

fills = broker.update_bar(bar)
```

把 Fill 交给 `TradingEngine.process_fill()`，Portfolio 和 OrderManager 会自动完成幂等入账与状态更新：

```python
for fill in fills:
    engine.process_fill(fill)
```

## 测试覆盖

- 市价买入包含滑点和手续费。
- 限价买入等待最低价触及限价。
- 限价卖出等待最高价触及限价。
- 部分成交后撤单保留已成交持仓。
- 停牌和零成交量不撮合。
- 卖出印花税进入其他费用。
- 买卖冻结资金或持仓在成交和撤单时释放。

## 第 5–6 周边界

- 订单簿和委托优先队列尚未实现。
- 涨跌停、停牌只按停牌标记和零成交量做简单拦截。
- 没有撮合延迟和跨周期分笔成交排队。
- 尚未持久化 PaperBroker 未成交队列和冻结状态。
- 尚未接真实券商。
