"""Streamlit monitoring console for the local QuantLab API."""

from __future__ import annotations

import os
import requests
import streamlit as st


API_URL = os.getenv("QUANTLAB_API_URL", "http://127.0.0.1:8000").rstrip("/")
API_KEY = os.getenv("QUANTLAB_API_KEY", "")
HEADERS = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}


@st.cache_data(ttl=3)
def fetch(path: str):
    response = requests.get(f"{API_URL}{path}", headers=HEADERS, timeout=5)
    response.raise_for_status()
    return response.json()


def post(path: str, payload: dict | None = None):
    response = requests.post(f"{API_URL}{path}", headers=HEADERS, json=payload, timeout=10)
    response.raise_for_status()
    return response.json()


st.set_page_config(page_title="QuantLab 纸面交易", layout="wide")
st.title("QuantLab 纸面交易监控")
st.caption("本页面仅用于本地模拟交易。API 地址：")
st.code(API_URL, language=None)

try:
    health = fetch("/health")
    account = fetch("/account")
    strategy = fetch("/strategy")
    orders = fetch("/orders")
    fills = fetch("/fills?limit=100")
    risks = fetch("/risk-events?limit=100")
    data_status = fetch("/data-status")
    runs = fetch("/strategy-runs?limit=50")
    equity_history = fetch("/account-snapshots?limit=250")
except requests.RequestException as exc:
    st.error(f"无法连接交易 API：{exc}")
    st.stop()

c1, c2, c3, c4 = st.columns(4)
c1.metric("账户权益", f"{account['equity']:,.2f}")
c2.metric("可用现金", f"{account['cash']:,.2f}")
c3.metric("持仓数量", str(len(account["positions"])))
c4.metric("策略状态", strategy.get("status", "unknown"))

pages = st.tabs(["账户总览", "策略管理", "订单与成交", "风控与审计", "数据与运行"])
with pages[0]:
    st.subheader("当前持仓")
    st.json(account["positions"])
    st.subheader("净值曲线")
    if equity_history:
        st.line_chart({
            "账户权益": [item["cash"] + sum(
                position["quantity"] * position["last_price"]
                for position in item["positions"].values()
            ) for item in equity_history]
        })
    else:
        st.info("暂无净值快照。运行策略后会逐步生成。")
    st.write("服务状态", health)
    st.write("最近策略运行", runs[:10])
with pages[1]:
    st.subheader("策略状态")
    st.json(strategy)
    left, right, third, fourth = st.columns(4)
    for col, label, route in (
        (left, "启动", "/strategy/start"),
        (right, "暂停", "/strategy/pause"),
        (third, "恢复", "/strategy/resume"),
        (fourth, "停止", "/strategy/stop"),
    ):
        if col.button(label, key=f"strategy_{route.rsplit('/', 1)[-1]}"):
            try:
                st.json(post(route))
                st.cache_data.clear()
            except requests.RequestException as exc:
                st.error(f"策略操作失败：{exc}")
    if st.button("立即运行一轮", key="strategy_run_now"):
        try:
            st.json(post("/strategy/run-now"))
            st.cache_data.clear()
        except requests.RequestException as exc:
            st.error(f"手动运行失败：{exc}")
with pages[2]:
    st.subheader("委托订单")
    st.dataframe(orders, use_container_width=True)
    st.subheader("成交记录")
    st.dataframe(fills, use_container_width=True)
with pages[3]:
    st.subheader("风控事件")
    st.dataframe(risks, use_container_width=True)
    st.warning("紧急清仓会提交 PaperBroker 纸面卖单；仅显式确认后可操作，成交后才会更新持仓。")
    confirmed = st.checkbox("我确认提交全部持仓的纸面清仓委托")
    if st.button("提交纸面紧急清仓", disabled=not confirmed, key="emergency_close"):
        try:
            st.json(post("/risk/emergency-close", {"confirmed": True}))
            st.cache_data.clear()
        except requests.RequestException as exc:
            st.error(f"紧急清仓请求失败：{exc}")
    st.subheader("审计记录")
    st.dataframe(fetch("/audit-events?limit=100"), use_container_width=True)
with pages[4]:
    st.subheader("行情数据状态")
    st.json(data_status)
    st.subheader("策略运行历史")
    st.dataframe(runs, use_container_width=True)
