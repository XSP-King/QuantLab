# QuantLab 第二阶段：交易工作台

第二阶段第 1–12 周的学习实现集中在本目录。它是一个**本地纸面交易教学项目**，不连接真实券商、不处理真实资金，也不适合直接部署为生产交易系统。

## 学习顺序

1. [架构与交易流程详解](ARCHITECTURE_GUIDE.md)
2. [第 1–2 周：模块边界](WEEK_01_02_SUMMARY.md)
3. [第 3–4 周：SQLite 与任务调度](WEEK_03_04_SUMMARY.md)
4. [第 5–6 周：PaperBroker 与模拟撮合](WEEK_05_06_SUMMARY.md)
5. [第 7–12 周：策略运行器、风控、监控和工程化](WEEK_07_12_SUMMARY.md)

## 安装和测试

需要 Python 3.10 或更新版本。在本目录运行：

```powershell
python -m pip install -e ".[test]"
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

## 持久化纸面交易

```powershell
$env:QUANTLAB_DATABASE = "quantlab_phase2.db"
python -m trading_workbench.persistent_demo
```

持久化 Demo 使用合成行情、SQLite、PaperBroker 和本地风控。行情到来时 PaperBroker 尝试撮合此前已接受的模拟委托；真实账户、真实券商 API 和真实行情源都不连接。

启动本地控制 API：

```powershell
python -m trading_workbench.persistent_demo --serve
```

打开 `http://127.0.0.1:8000/docs`。另开终端启动 Streamlit 监控面板：

```powershell
$env:QUANTLAB_API_URL = "http://127.0.0.1:8000"
streamlit run src/trading_workbench/dashboard.py
```

默认 API 只允许 loopback 本机访问。若显式配置 `QUANTLAB_API_KEY`，受保护接口需要在 Authorization 请求头中携带该值作为 Bearer Token。

## Docker

先在当前 shell 中设置长随机 `QUANTLAB_API_KEY`，再运行：

```powershell
docker compose up --build
```

API 和面板端口均只绑定本机。数据库与日志写入 Docker volume。不要把 `.env` 或密钥提交到仓库。

## 数据备份

```powershell
python -m trading_workbench.backup backup.db --database quantlab_phase2.db
```

或通过 `StateStore.backup(path)` 创建 SQLite 一致性备份。

## 项目能力

- 可持久化行情、订单、成交、账户快照、策略运行、风险事件和审计记录。
- PaperBroker 支持市价/限价、部分成交、撤单、滑点、费用和简化的冻结状态。
- 策略运行器支持日频/月频调度、启动/暂停/恢复/停止、手动执行和周期幂等。
- 风控支持单标的/组合权重、金额、当日委托、回撤、连续亏损、黑名单、停牌和近似涨跌停拦截。
- FastAPI 与 Streamlit 提供账户、净值、订单、成交、风险、数据质量和审计视图。
- SQLite 订单状态写入使用事务、版本比较；日志支持轮转，配置从环境变量读取。
- 显式确认的紧急清仓接口仅创建 PaperBroker 模拟卖单，不会瞬时改变持仓；成交后才入账。

## 已知边界

- PaperBroker 的未完成订单和冻结状态没有随进程重启持久化；重启后不能保证继续模拟撮合。
- 月频按自然月末 15:05 触发，没有交易所日历；手动补跑执行当前最新数据，不是历史回放。
- 涨跌停检查是用 K 线开盘价近似前收价的教学模型，不等同交易所规则。
- 回撤与连续亏损依赖保存的净值快照，精度受快照频率影响。
- 没有多用户/角色权限、TLS、分布式锁、高可用数据库、自动迁移或专业密钥轮换。
- 不要绑定公网，不要接入真实券商或真实资金。
