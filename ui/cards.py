"""Cards drawn from tool results, never from the model's words, so figures are exact."""

import re

import pandas as pd
import streamlit as st

from ui import charts
from ui.api_client import ApiError, cached, get

FACTOR_LABELS = {"momentum": "Momentum", "trend": "Trend", "accumulation": "Buying interest",
                 "low_risk": "Low risk", "pullback": "Pullback"}  # fmt: skip
TOOL_LABELS = {
    "resolve_symbol": "Looking up the company", "get_quote": "Getting the price",
    "get_history": "Reading price history", "compare_stocks": "Comparing",
    "market_overview": "Checking the market", "screen_stocks": "Screening stocks",
    "recommend_stocks": "Running the stock screen", "backtest_strategy": "Backtesting",
    "search_documents": "Searching filings and news", "run_sql": "Querying the database",
}  # fmt: skip
CITATION = re.compile(r"\[\[([\w#-]+)\]\]")


def plain(text: str) -> str:
    """Escape text from outside the app so it can't inject formatting or links."""
    return re.sub(r"([\\`*_{}\[\]()<>#$|~:])", r"\\\1", " ".join(str(text).split()))


def sources_in(tools: list[dict]) -> dict[str, dict]:
    found = {}
    for t in tools:
        if t["name"] == "search_documents" and t.get("ok"):
            for d in t["result"]["results"]:
                found.setdefault(d["doc_id"], d)
    return found


def cited_text(text: str, sources: dict[str, dict]) -> tuple[str, list[dict]]:
    """Turn [[doc_id]] marks into numbered links; drop ids no search returned."""
    order: list[str] = []

    def link(match: re.Match) -> str:
        doc_id = match[1].split("#")[0]
        if doc_id not in sources:
            return ""
        if doc_id not in order:
            order.append(doc_id)
        n, url = order.index(doc_id) + 1, sources[doc_id].get("url") or ""
        return f" [\\[{n}\\]]({url})" if url.startswith("https://") else f" \\[{n}\\]"

    # A dollar sign would otherwise start a formula in Streamlit.
    body = CITATION.sub(link, text.replace("$", "\\$"))
    body = re.sub(r"\[\[[\w#-]*$", "", body)  # a mark still being streamed
    return body, [sources[i] for i in order]


def status_badge(status: str, as_of: str) -> None:
    label, icon, color = {
        "live": ("Live", ":material/bolt:", "green"),
        "simulated": ("Simulated, not a real price", ":material/science:", "orange"),
        "end_of_day": ("End of day", ":material/schedule:", "gray"),
    }[status]
    st.badge(f"{label} · {as_of}", icon=icon, color=color)


def _pct(value) -> str:
    return "–" if value is None else f"{value:+.2f}%"


def _money(value) -> str:
    return "–" if value is None else f"₹{value:,.2f}"


def _quote_body(q: dict) -> None:
    status_badge(q["status"], q["as_of"])
    cols = st.columns(4)
    cols[0].metric(q["symbol"], _money(q["price"]), _pct(q["change_pct"]))
    for col, (label, key) in zip(
        cols[1:], (("Open", "open"), ("High", "high"), ("Low", "low")), strict=True
    ):
        col.metric(label, _money(q[key]))
    if q.get("last_real_close"):
        real = q["last_real_close"]
        st.caption(f"Last real close: {_money(real['close'])} on {real['date']}")
    elif q.get("note"):
        st.caption(plain(q["note"]))


@st.fragment(run_every=5)
def _ticking_quote(q: dict) -> None:
    try:
        q = get(f"quote/{q['symbol'].replace('&', '%26')}")
    except ApiError:
        pass  # keep showing the last quote, with its own timestamp
    _quote_body(q)


def quote(r: dict, _: dict, key: str) -> None:
    if "price" not in r:  # an index
        status_badge("end_of_day", r["as_of"])
        st.metric(r["symbol"], f"{r['end_close']:,.2f}")
    elif r["status"] == "end_of_day":
        _quote_body(r)
    else:
        _ticking_quote(r)


def history(r: dict, _: dict, key: str) -> None:
    status_badge("end_of_day", r["as_of"])
    cols = st.columns(4)
    index = r["kind"] == "index"
    cols[0].metric(
        f"{r['symbol']} close", f"{r['end_close']:,.2f}" if index else _money(r["end_close"])
    )
    cols[1].metric(f"Since {r['base_date']}", _pct(r["return_pct"]))
    cols[2].metric("Highest close", f"{r['highest_close']:,.2f}", help=r["highest_close_date"])
    cols[3].metric("Lowest close", f"{r['lowest_close']:,.2f}", help=r["lowest_close_date"])
    bars = cached("series", name=[r["symbol"]], start=r["base_date"], end=r["end_date"])
    charts.price(bars[r["symbol"]], r["symbol"], "Index level" if index else "₹, adjusted", key)
    if r.get("warning"):
        st.warning(r["warning"])
    st.caption(r["source"])


def compare(r: dict, _: dict, key: str) -> None:
    status_badge("end_of_day", r["as_of"])
    names = [x["symbol"] for x in r["results"]]
    start = min(x["base_date"] for x in r["results"])
    charts.indexed(cached("series", name=names, start=start, end=r["as_of"]), key)
    st.dataframe(
        pd.DataFrame(
            {
                "": names,
                "Return": [_pct(x["return_pct"]) for x in r["results"]],
                "Worst fall": [_pct(x["max_drawdown_pct"]) for x in r["results"]],
                "Volatility a year": [
                    f"{v:.1f}%" if (v := x["annualised_volatility_pct"]) else "–"
                    for x in r["results"]
                ],
            }
        ),
        hide_index=True,
    )
    st.caption(r["source"])


def picks(r: dict, _: dict, key: str) -> None:
    status_badge("end_of_day", r["as_of"])
    st.markdown(f"**{r['profile'].title()} screen** · {r['stocks_scored']} stocks scored")
    if r["market_regime"]["state"] == "caution":
        st.warning(r["market_regime"]["note"], icon=":material/warning:")
    table = pd.DataFrame(
        [
            {"Stock": p["symbol"], "Score": p["score"]}
            | {FACTOR_LABELS[f]: v for f, v in p["factor_scores"].items()}
            | {"Price": _money(p["metrics"].get("close")), "Company": p["name"],
               "Sector": p["sector"]}
            for p in r["picks"]
        ]
    )  # fmt: skip
    meter = {
        label: st.column_config.ProgressColumn(
            label, min_value=0, max_value=100, format="%d", width=105
        )
        for label in FACTOR_LABELS.values()
    }
    st.dataframe(
        table,
        hide_index=True,
        key=key,
        column_config=meter
        | {
            "Score": st.column_config.NumberColumn(format="%.1f"),
        },
    )
    risky = [p for p in r["picks"] if p["risks"]]
    if risky:
        with st.expander("Risks to know about"):
            for p in risky:
                st.markdown(f"**{plain(p['symbol'])}**: {plain('; '.join(p['risks']))}")
    st.caption(
        f"Factor scores are percentiles from 0 to 100. {r['not_considered']} {r['disclaimer']}"
    )


def backtest(r: dict, _: dict, key: str) -> None:
    full = cached("backtest", profile=r["profile"], stocks_held=r["stocks_held"])
    labels = {"full": "Whole period", "before_2025": "Before 2025", "since_2025": "Since 2025"}
    charts.backtest(full["curve"], r["benchmark"], key)
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Period": labels[name],
                    "Screen, a year": f"{p['strategy']['annual_return']:+.1%}",
                    f"{r['benchmark']}, a year": f"{p['benchmark']['annual_return']:+.1%}",
                    "Screen, worst fall": f"{p['strategy']['max_drawdown']:.1%}",
                    f"{r['benchmark']}, worst fall": f"{p['benchmark']['max_drawdown']:.1%}",
                    "Months ahead": p["months_ahead_of_benchmark"],
                }
                for name, p in r["periods"].items()
            ]
        ),
        hide_index=True,
    )
    with st.expander("How this was simulated"):
        st.markdown("\n".join(f"- {a}" for a in r["assumptions"]))
    st.caption(r["disclaimer"])


def overview(r: dict, _: dict, key: str) -> None:
    status_badge("end_of_day", r["as_of"])
    main = r["indices"][:4]
    for col, x in zip(st.columns(len(main)), main, strict=True):
        col.metric(x["name"], f"{x['close']:,.0f}", _pct(x["change_pct"]))
    b = r["breadth"]
    st.caption(f"{b['advancing']:,} stocks rose, {b['declining']:,} fell")
    left, right = st.columns(2)
    for col, title, field in (
        (left, "Top gainers", "top_gainers_nifty500"),
        (right, "Top losers", "top_losers_nifty500"),
    ):
        col.markdown(f"**{title}** (Nifty 500)")
        col.dataframe(
            pd.DataFrame(
                [{"Stock": x["symbol"], "Close": _money(x["close"]), "Change": _pct(x["change_pct"])}
                 for x in r[field]]
            ),
            hide_index=True,
            key=f"{key}-{field}",
        )  # fmt: skip


def screen(r: dict, _: dict, key: str) -> None:
    status_badge("end_of_day", r["as_of"])
    st.markdown(f"**{r['matches']} matches** among the {r['universe']}")
    if r["results"]:
        frame = pd.DataFrame(r["results"])
        frame.columns = [c.replace("_", " ").capitalize() for c in frame.columns]
        st.dataframe(frame, hide_index=True, key=key)


def sql(r: dict, _: dict, key: str) -> None:
    with st.expander(f"Database query ({len(r['rows'])} rows)"):
        st.code(r["sql"], language="sql")
        st.dataframe(pd.DataFrame(r["rows"], columns=r["columns"]), hide_index=True, key=key)
        if r["truncated"]:
            st.caption("Only the first 200 rows are shown.")


CARDS = {
    "get_quote": quote, "get_history": history, "compare_stocks": compare, "recommend_stocks": picks,
    "backtest_strategy": backtest, "market_overview": overview, "screen_stocks": screen,
    "run_sql": sql,
}  # fmt: skip


def render(tool: dict, key: str) -> None:
    card = CARDS.get(tool["name"])
    if card and tool.get("ok"):
        with st.container(border=True):
            try:
                card(tool["result"], tool["input"], key)
            except ApiError as exc:
                st.caption(f"Could not load this card: {exc}")


def sources(cited: list[dict]) -> None:
    if not cited:
        return
    with st.expander(f"Sources ({len(cited)})", expanded=True):
        for n, d in enumerate(cited, 1):
            title = plain(d["title"])
            url = d.get("url") or ""
            name = f"[{title}]({url})" if url.startswith("https://") else title
            st.markdown(f"{n}. {name} · {plain(d['source'])} · {d['published_at'][:10]}")
