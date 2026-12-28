"""Entry point: streamlit run ui/streamlit_app.py"""

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui.api_client import ApiError, get

st.set_page_config(
    page_title="NSE Stock Assistant", page_icon=":material/monitoring:", layout="wide"
)
page = st.navigation(
    [
        st.Page(ROOT / "ui" / "chat.py", title="Chat", icon=":material/chat:", default=True),
        st.Page(ROOT / "ui" / "picks.py", title="Stock screen", icon=":material/leaderboard:"),
    ]
)
with st.sidebar:
    try:
        health = get("health")
    except ApiError as exc:
        st.error(str(exc))
    else:
        feed = health["live"]
        st.caption(f"Prices to {health['latest_session']} · {health['stocks']:,} stocks")
        st.caption(f"{health['documents']:,} filings and news items")
        if feed["feed"] == "replay":
            st.caption("Live quotes: simulated for demo")
        elif feed["connected"]:
            st.caption("Live quotes: Zerodha Kite, connected")
        else:
            st.caption("Live quotes: Kite not connected")
            if feed.get("login_url"):
                st.link_button("Connect Kite", feed["login_url"])
page.run()
