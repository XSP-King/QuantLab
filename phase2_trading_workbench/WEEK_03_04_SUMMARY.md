# 第二阶段第 3–4 周：SQLite 与任务调度

## 学习目标

第 3–4 周把第 1–2 周的纯内存工作台升级为可持久化、可重启和可定时执行的应用：

- 行情数据保存到 SQLite
- 重启后恢复账户快照、订单、成交和行情
- 重复行情或成交保持幂等
- APScheduler 支持定时、暂停、恢复和立即补跑
- FastAPI 暴露健康检查、行情、周期、账户、订单、风控和审计接口

## 新增模块

| 模块 | 职责 |
|---|---|
| `database.py` | SQLite 建表、行情和状态序列化、审计查询 |
| `application.py` | 组合工作台、执行周期、持久化周期结果和恢复状态 |
| `scheduler.py` | APScheduler 作业注册、暂停、恢复、取消和补跑 |
| `api.py` | 后台 HTTP 接口 |
| `persistent_demo.py` | 持久化 Demo 和 API 启动入口 |

## 数据库保存内容

- `market_bars`：标的、时间、OHLC、成交量和停牌状态。
- `strategy_runs`：策略周期成功或失败记录。
- `orders`：完整订单及请求参数。
- `fills`：成交唯一记录。
- `account_snapshots`：账户净值快照。
- `scheduled_jobs`：定时任务配置。
- `risk_events`：风控拒单原因。
- `audit_events`：行情更新、周期和成交审计日志。

## 重启恢复流程

1. 从 SQLite 恢复最后账户快照。
2. 恢复所有本地订单并重建客户端幂等映射。
3. 恢复全部成交并用于幂等检查。
4. 恢复最新行情到内存 MarketData。
5. 新周期继续使用相同 `TradingEngine`，不修改业务模块接口。

恢复时不会重新计算成交对账户的影响；恢复的是已经持久化的账户快照和成交幂等记录。

## 重复和冲突校验

- 同一 `(symbol, timestamp)` 行情重复写入且内容相同，返回“未新增”。
- 同一键但 OHLC 等数据不同，拒绝覆盖。
- 成交 ID 冲突时，拒绝不同价格、数量或方向的数据。
- 客户端订单 ID 冲突继续由 `OrderManager` 拦截。

## 运行持久化 Demo

```powershell
cd phase2_trading_workbench
$env:PYTHONPATH="src"
python -m trading_workbench.persistent_demo
```

Demo 会创建或更新 `quantlab_phase2.db`，保存一条合成行情、运行策略周期并保存账户快照。

启动 API 和调度器：

```powershell
python -m trading_workbench.persistent_demo --serve
```

打开 `http://127.0.0.1:8000/docs` 查看交互式接口。

## 常用接口

- `GET /health`：服务和数据库状态。
- `POST /market-bars`：新增行情，重复相同数据幂等。
- `POST /cycles`：手动运行策略周期。
- `GET /account`：账户资金、持仓和净值。
- `GET /orders`：订单状态。
- `GET /risk-events`：风控拒单。
- `GET /audit-events`：审计日志。
- `POST /scheduled-jobs/interval`：创建周期任务。

## 任务调度语义

- 一个 Job 同时只能运行一个实例，防止重叠执行。
- 运行重启后，数据库保存配置，但进程启动时需要重新注册任务。
- `run-now` 用于补跑，不代表真实券商委托。
- 调度器只负责触发 `run_cycle`；真实补单和撮合留到第 5–6 周。

## 测试覆盖

第 3–4 周测试覆盖：

- SQLite 行情重复写入和冲突拒绝。
- 数据库重启恢复行情。
- 订单、账户快照恢复。
- 成交恢复和重复成交幂等。
- 风控拒单持久化。
- 缺失行情标的告警。

运行：

```powershell
python -m unittest discover -s tests -v
```

## 第 3–4 周边界

- SQLite 是教学持久层；生产并发和复杂事务尚未完成。
- 尚未实现 SQLAlchemy 模型和数据库迁移。
- 没有实时行情源或行情增量抓取。
- 没有完整任务补跑历史与失败重试退避。
- 没有 PaperBroker 自动撮合；API 周期仍只产生订单。
