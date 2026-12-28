import streamlit as st

from ui import cards
from ui.api_client import ApiError, cached

PROFILES = {
    "conservative": "Favours steady stocks with small falls",
    "balanced": "Mixes momentum, trend and risk",
    "aggressive": "Chases momentum and accepts big swings",
}

st.title("Stock screen")
st.caption("The same rules-based ranking the chat uses. No AI is involved on this page.")

try:
    left, middle, right = st.columns(3)
    profile = left.selectbox("Risk profile", PROFILES, index=1, format_func=str.title)
    sector = middle.selectbox(
        "Sector", [None, *cached("sectors")], format_func=lambda s: s or "All"
    )
    count = right.slider("Stocks to show", 3, 20, 10)
    st.caption(PROFILES[profile])
    with st.container(border=True):
        cards.picks(cached("picks", profile=profile, sector=sector, count=count), {}, "picks")
    st.subheader("How this profile would have done")
    st.caption("15 stocks across all sectors, rebalanced monthly, after costs")
    with st.container(border=True):
        cards.backtest(cached("backtest", profile=profile, stocks_held=15), {}, "backtest")
except ApiError as exc:
    st.error(str(exc))
