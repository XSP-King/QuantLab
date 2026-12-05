# QuantLab 第三阶段：组合研究与生产化练习

本目录实现第三阶段第 1–16 周的可运行教学版本：多资产组合分析、多因子研究、受约束优化、时间序列模型验证、幂等事件流、高级历史回测、风险熔断、监控和恢复工具。默认只使用合成/历史数据做研究和纸面回测，**不接真实券商、不发送真实订单、不构成生产级交易系统或投资建议**。

## 安装和运行

需要 Python 3.10+。在本目录 PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test,ml]"
quantlab-phase3 demo --seed 17 --output reports\phase3-demo.json
```

无需安装命令脚本也可使用 `python -m quantlab_phase3.cli demo`。再次使用相同 seed 将生成可复现的合成行情和报告。演示包含动量、均值回归、多因子和机器学习排序四个策略；输出风险平价权重、分段回测、固定种子随机扰动、成本/参数敏感性和压力场景。机器学习只用截至决策时已成熟的历史标签，不以随机切分替代时间验证。

测试：

```powershell
python -m pytest
```

启动事件 API：

```powershell
$env:QUANTLAB_API_KEY = "本机生成的长随机密钥"
python -m quantlab_phase3.cli serve
```

API 默认监听 `127.0.0.1:8010`。健康检查：`http://127.0.0.1:8010/health`；运行控制 API 文档：`http://127.0.0.1:8010/docs`。可通过 `QUANTLAB_API_HOST`、`QUANTLAB_API_PORT`、`QUANTLAB_EVENT_DB`、`QUANTLAB_DATABASE_URL` 和 `QUANTLAB_REDIS_URL` 配置。设置 API key 后，非健康检查端点要求 Bearer Token。

## 第三阶段能力

### 第 1–2 周：组合和资产管理

- 股票池、等权/市值加权/因子加权目标组合与最大单股权重约束。
- 基准/超额收益、年化收益/波动率、Sharpe、最大回撤、换手和集中度。
- 行业权重和跟踪误差；支持多只资产的时间序列收益分析。

### 第 3–4 周：因子研究

- `factors.py` 提供动量/反转、估值、质量、波动率、流动性因子的标准化和组合打分接口。
- 财务数据必须以 `published_at <= decision_time` 做 point-in-time 查询，防止把财报发布日期之前不可见的数据带入策略。
- 每个截面去极值、Z-score，可选行业中性化；研究者需明确因子方向、可用时间、样本外区间及成本。

### 第 5–6 周：组合优化

- 等权、最小方差、风险平价、最大夏普四类长仓优化；`group_by` 可将行业或市值分桶作为分组暴露约束。
- 对角收缩协方差、单资产上限、调仓换手上限、前期权重平滑。
- 约束不可行、缺失数据、非正半定协方差等输入会显式拒绝或正则化；优化并非收益保证。

### 第 7–8 周：机器学习策略

- 按时间扩展窗口 walk-forward，以及 Purged K-fold/embargo 分割；标签窗口和测试区间重叠时剔除训练样本。
- 安装 `ml` extra 后使用 Random Forest 和 HistGradientBoosting 回归进行截面排序；未装 sklearn 时提供明确的 NumPy Ridge 降级，保证轻量环境 Demo 可运行。给定随机种子，不打乱时间顺序。
- 提供 rank correlation、MAE 和特征 PSI 漂移监控。模型只辅助因子排序，必须比较交易成本后样本外收益。

### 第 9–10 周：事件驱动

- `Event` 包含 event id、幂等键、聚合 ID、发生时间和 schema version。
- SQLite / PostgreSQL 事件存储使用唯一幂等键；支持顺序重放、快照恢复。
- Redis 队列采用 processing list/显式 ACK，支持崩溃后恢复未确认消息；API 可接入队列和健康检查。
- SQLite EventStore 是轻量本地模式；PostgreSQL 和 Redis 通过 URL/Compose 提供多进程运行练习。数据版本需随事件 payload 记录。

### 第 11–12 周：真实一些的回测与验证

- 决策使用当日收盘信息，订单至少下一交易日开盘执行，避免同 bar 未来信息；策略可返回权重或 `{weight, limit_price}` 指定限价。
- 支持市价/限价可成交性检查、涨跌停锁定、停牌、退市清零、交易单位、参与率限制、部分成交和未成交订单过期。
- 成本包含佣金、最低佣金、卖出印花税、半价差、按参与率估算的冲击；可传入拆股/现金分红动作。
- 提供基准、收益/回撤、成交数、换手，以及参数敏感性、成本敏感性、压力情景工具。

### 第 13–14 周：生产部署练习

`docker compose` 可启动 API、PostgreSQL、Redis worker、Prometheus 和带预置看板的 Grafana。服务默认仅绑定本机端口。包含结构化 JSON 审计日志、健康检查、Prometheus 指标、SQLite 在线备份校验、API 密钥环境变量、每日损失/最大回撤熔断和显式人工恢复。复制 `.env.example` 为 `.env` 并替换所有密钥后执行。为避免 URL 编码问题，PostgreSQL/Redis 密码应使用足够长的随机字母数字值：

```powershell
docker compose up --build
```

- API：`http://127.0.0.1:8010/docs`
- Prometheus：`http://127.0.0.1:9090`
- Grafana：`http://127.0.0.1:3000`

使用 `SQLiteDisasterRecovery.backup()` 创建并完整性校验 SQLite 备份。PostgreSQL 部署需使用其自身备份/恢复工具；生产恢复步骤必须在隔离环境演练。

### 第 15–16 周：验收

- `strategies.py` 提供动量、均值回归、多因子、模型排序策略；Demo 对每个策略跑确定性历史模拟。
- 核心接口测试组合权重、Point-in-time 因子、优化、purged 切分、幂等与快照恢复、成本/交易限制、API 鉴权、熔断和备份。
- `python -m pytest --cov=quantlab_phase3 --cov-report=term-missing` 可生成覆盖率；目标按核心交易/风控代码单独审核，当前代码不宣称达到 90%，覆盖率也不是正确性的替代品。

## 回测数据格式

`run_backtest()` 输入 pandas DataFrame，每行一个证券/交易日，必需列：

`timestamp, symbol, open, high, low, close, volume`

可选列：`halted, delisted, upper_limit, lower_limit`。`strategy(history)` 返回 `{symbol: target_weight}` 或 `{symbol: {"weight": target_weight, "limit_price": price}}`，仅传入截至当前收盘的历史数据。企业行为表使用 `timestamp, symbol, split_ratio, cash_dividend`。结果包括权益、成交、委托状态、最终现金/持仓和关键指标。

## 风险边界和已知限制

- 退市按持仓清零处理，不模拟退市补偿/清算价；停牌、涨跌停由输入标记，不能用 K 线推断规则代替交易所日历。
- 行业中性化和协方差优化都是简化横截面实现；缺少税务、汇率、融资融券、期权、公司行动数据库、动态行业分类和真实市场冲击校准。
- 限价未触及时保留委托直到有效期届满；成交受涨跌停、成交量参与率和交易单位约束。
- Redis worker 为教学级至少一次投递；业务副作用仍须按 event_id 幂等。生产中需 outbox、重试上限、死信队列和 schema 迁移。
- API 与容器栈可供本机/隔离环境练习，不含高可用、TLS/公网防护、完整 RBAC、审计留存策略或合规认证。不要连接真实资金。
