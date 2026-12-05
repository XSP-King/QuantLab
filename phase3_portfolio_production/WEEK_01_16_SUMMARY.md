# 第三阶段第 1–16 周实现总结

第三阶段已在本目录实现为独立 Python 研究包。该实现面向学习、离线研究和本地/隔离环境的纸面验证，不是可以接真实券商资金的生产交易平台。

| 周次 | 交付内容 | 核心文件 |
|---|---|---|
| 1–2 | 股票池组合、等权/市值/因子权重、基准超额、换手、集中度、行业暴露、跟踪误差、回撤和波动 | `src/quantlab_phase3/portfolio.py` |
| 3–4 | 财务发布时间 point-in-time 查询、截面去极值/Z-score、行业中性化、多因子打分 | `src/quantlab_phase3/factors.py` |
| 5–6 | 等权、最小方差、风险平价、最大夏普、协方差对角收缩、个股上限、分组暴露约束、换手限制和平滑 | `src/quantlab_phase3/optimization.py` |
| 7–8 | 扩展窗口 walk-forward、Purged K-fold/embargo、Random Forest 与梯度提升、MAE/rank correlation、PSI 漂移 | `src/quantlab_phase3/ml.py`、`strategies.py` |
| 9–10 | 带 schema/event/data version 的幂等事件、迟到事件检测、事件时间重放、快照恢复、PostgreSQL 和 Redis worker adapter | `src/quantlab_phase3/events.py`、`adapters.py` |
| 11–12 | 次日开盘撮合、市价/限价、成本/冲击、停牌/涨跌停/退市、拆股/分红、部分成交、参与率、交易单位、到期委托、敏感性和压力分析 | `src/quantlab_phase3/backtest.py`、`validation.py` |
| 13–14 | FastAPI 健康/鉴权/熔断、Prometheus 指标、JSON 审计日志、PostgreSQL/Redis/worker/Prometheus/Grafana Compose、SQLite 在线备份校验 | `src/quantlab_phase3/api.py`、`operations.py`、`docker-compose.yml` |
| 15–16 | 四个策略验收 Demo、固定 seed、API/模型/优化/回测/事件/恢复/风控自动测试 | `tests/test_phase3_core.py`、`src/quantlab_phase3/cli.py` |

## 运行

```powershell
cd phase3_portfolio_production
python -m pip install -e ".[test]"
quantlab-phase3 demo --seed 17 --output reports\phase3-demo.json
python -m pytest
```

容器化教学环境：复制 `.env.example` 为 `.env` 并替换所有密钥，再运行 `docker compose up --build`。PostgreSQL/Redis 和监控面板端口不映射到主机；API、Prometheus 和 Grafana 仅绑定 loopback。本服务仍需按 README 的限制理解，不应连真实账户。

## 已知验收边界

- 压力、参数和成本分析提供可调用工具及合成数据报告；真实业务仍需由研究者准备无前视偏差的行情、财务数据、行业分类、公司行动和基准。
- 回测对退市做零回收简化，涨跌停规则由输入数据提供；成本冲击是教学公式，交易所日历、复权、税制、汇率和复杂订单生命周期仍需专门建模。
- Redis 队列采用至少一次语义，消费者必须以 event ID 保证业务幂等；演示 worker 仅记录结构化审计事件。
- 代码测试提供验收基线，但不声称核心覆盖率已经达到计划中的 90%；部署 Compose、PostgreSQL 和 Redis 需在安装 Docker 的隔离环境进一步演练。
- 生产使用前需要独立安全审查、灾备演练、RBAC/TLS、密钥管理、schema migration、数据供应商校验和人工交易审批。
