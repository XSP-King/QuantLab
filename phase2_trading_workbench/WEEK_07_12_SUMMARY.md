# 第二阶段第 7–12 周：策略运行器、风控、监控与工程化

本周次把前 6 周的纸面交易工作台补齐运行控制、风控、监控和部署练习。新增实现均保持本地模拟交易边界。

## 第 7 周：策略运行器

实现文件：`src/trading_workbench/runner.py`。

- 持久化策略参数、标的、频率、运行状态、最后运行时间、周期和最近信号。
- APScheduler 支持日频 15:05 和自然月末 15:05 的触发。
- 启动、暂停、恢复和停止会审计并保存状态。
- 手动 `run_now()` 可执行最新行情周期；同一个定时周期由 SQLite 唯一键阻止跨进程重复执行。
- 重新启动 API 时会重新注册日/月频任务。
- `backfill()` 明确拒绝无历史行情源的回放请求，避免把同一份最新行情假装成历史补跑。

## 第 8 周：风控

实现文件：`risk_controls.py`（持久化组合控制），`risk.py`（轻量内存增强控制）。

持久化 `RiskControlManager` 检查：

- 单标的仓位、组合总仓位和单笔委托金额。
- 每日委托数量。
- 由 SQLite 净值快照计算的最大回撤熔断。
- 由已实现盈亏快照推导的连续亏损熔断。
- 黑名单、停牌、无成交量、账户现金、卖出持仓。
- 基于 K 线开盘价近似前收价的涨跌停拦截。

限制会作为 `risk_events` 保存；熔断类拒绝会停止运行器。紧急清仓通过 `POST /risk/emergency-close` 创建 PaperBroker 卖单，必须显式传 `confirmed=true`；它不会跳过停牌或无成交量，也不会在委托时直接改持仓，Portfolio 只在后续 Fill 入账。清仓请求会先暂停当前策略，避免它立即重新买入。

涨跌停使用 K 线开盘价近似前收价，仅是教学规则，不是交易所规则。快照间隔会影响回撤和连续亏损检测精度。

## 第 9–10 周：监控界面

- FastAPI：`/overview`、`/account`、`/account-snapshots`、`/orders`、`/fills`、`/risk-events`、`/audit-events`、`/strategy-runs`、`/data-status`。
- 策略操作：`/strategy/start|pause|resume|stop|run-now`。
- 新增 Streamlit 页面：账户总览和净值曲线、策略控制、订单成交、风险与审计、数据和运行历史。
- 操作和周期决策写入审计表。
- `QUANTLAB_API_KEY` 配置后需 Bearer Token；没有 Token 时仅允许本机 loopback 请求，健康检查除外。
- 紧急清仓为明确确认的纸面委托接口，仍然不是真实交易。

## 第 11–12 周：稳定性和工程化

- `orders` 表具有 `version` 列；写入时使用 `BEGIN IMMEDIATE` 与版本条件更新，避免旧订单状态覆盖新状态。
- 订单客户端 ID、成交 ID 和策略周期使用唯一约束；SQLite 写锁等待上限 30 秒。
- `reliability.py` 提供有限次数、指数退避重试和 SQLite 在线备份；Dashboard HTTP 请求和 Uvicorn keep-alive 有超时。
- `logging_config.py` 使用 RotatingFileHandler，单文件 5 MB，保留 5 份。
- `config.py` 从环境变量加载路径、端口、API Token，不将密钥硬编码在代码中。
- `Dockerfile`、`docker-compose.yml` 默认把 API/面板端口绑定到本机，并用 volume 保存数据库与日志。

## 安装和运行

```powershell
cd phase2_trading_workbench
python -m pip install -e ".[test]"
$env:PYTHONPATH="src"
python -m trading_workbench.persistent_demo --serve
```

API 文档：`http://127.0.0.1:8000/docs`。另开终端启动面板：

```powershell
$env:QUANTLAB_API_URL="http://127.0.0.1:8000"
streamlit run src/trading_workbench/dashboard.py
```

Docker Compose 需要先设置环境变量 `QUANTLAB_API_KEY`：

```powershell
$env:QUANTLAB_API_KEY="替换成随机长密钥"
docker compose up --build
```

备份数据库：

```powershell
python -m trading_workbench.backup backup.db --database quantlab_phase2.db
```

运行测试：

```powershell
python -m unittest discover -s tests -v
```

## 仍不属于生产级实现

- PaperBroker 未完成订单、资金冻结和持仓冻结尚未跨重启恢复；恢复的只是 SQLite 中的账户、委托、成交和策略状态。
- 月频按自然月末触发，没有交易日历；手动补跑对当前最新行情执行，不进行历史数据逐日回放。
- 没有多用户/角色权限、TLS、分布式锁、高可用数据库、迁移系统、密钥轮换或全面安全审计。
- 风险限额和成交模型为教学简化实现；不要绑定公网，不要接真实券商、真实资金或真实行情下单。
