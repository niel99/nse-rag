"""The NSE MCP server: ten read-only tools. Logic lives in the modules it calls."""

import functools
import json
from datetime import date
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.algos import backtest as bt
from app.algos.recommend import recommend
from app.live.base import get_quote as live_quote
from app.market import queries, sql_guard
from app.rag.search import search

mcp = MCPServer("nse", instructions="Read-only NSE market data, stock screens, filings and news.")

Period = Literal["1W", "1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y"]
Profile = Literal["conservative", "balanced", "aggressive"]
Name = Annotated[
    str, Field(description="NSE symbol, company name or index name, e.g. TCS, Infosys, Nifty IT")
]
Start = Annotated[
    date | None, Field(description="Optional start date (YYYY-MM-DD); overrides period")
]
End = Annotated[
    date | None, Field(description="Optional end date (YYYY-MM-DD); defaults to the latest session")
]


def tool(fn):
    """Register a read-only tool that returns compact JSON and explains bad input."""

    @functools.wraps(fn)
    def wrapped(*args, **kwargs) -> str:
        try:
            result = fn(*args, **kwargs)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))

    wrapped.__annotations__ = {**fn.__annotations__, "return": str}
    return mcp.tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        structured_output=False,
    )(wrapped)


@tool
def resolve_symbol(query: str) -> dict:
    """Find the NSE symbol for a company or index name. Other tools accept names directly, so use
    this only when a name is ambiguous or another tool could not match it."""
    return {"matches": queries.resolve(query)}


@tool
def get_quote(symbol: Name) -> dict:
    """Current price of one stock. The status field is "live", "simulated" (demo data, not a real
    price; last_real_close holds the real one) or "end_of_day"."""
    item = queries.require(symbol)
    if item["kind"] == "index":
        h = queries.history(item["symbol"], "1W")
        return {k: h[k] for k in ("as_of", "source", "is_live", "symbol", "end_close")} | {
            "status": "end_of_day", "last_day": h["closes"][-2:]}  # fmt: skip
    return {"name": item["name"], **live_quote(item["symbol"])}


@tool
def get_history(symbol: Name, period: Period = "1Y", start: Start = None, end: End = None) -> dict:
    """Price history of one stock or index: return, high, low, drawdown, volatility, moving averages,
    RSI, biggest daily moves and corporate actions. The app draws the full chart for the user."""
    return queries.history(symbol, period, start, end)


@tool
def compare_stocks(
    symbols: Annotated[
        list[str], Field(min_length=2, max_length=8, description="Stocks or indices")
    ],
    period: Period = "1Y",
    start: Start = None,
    end: End = None,
) -> dict:
    """Compare returns and risk of two to eight stocks or indices over the same period."""
    return queries.compare(symbols, period, start, end)


@tool
def market_overview() -> dict:
    """Latest session at a glance: main and sector indices with P/E, breadth, top gainers and losers."""
    return queries.overview()


Metric = Literal[
    "price", "return_1m_pct", "return_6m_skip_1m_pct", "return_12m_skip_1m_pct", "volatility_pct",
    "from_52w_high_pct", "max_drawdown_1y_pct", "rsi14", "median_turnover_cr",
    "delivery_change_pts", "price_vs_sma50_pct", "price_vs_sma200_pct", "momentum_score",
    "trend_score", "accumulation_score", "low_risk_score", "pullback_score",
]  # fmt: skip


class Filter(BaseModel):
    metric: Metric
    op: Literal[">=", "<="]
    value: float


@tool
def screen_stocks(
    filters: Annotated[list[Filter], Field(max_length=6)],
    sort_by: Metric = "median_turnover_cr",
    descending: bool = True,
    sector: str | None = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> dict:
    """List stocks that meet the user's own conditions, among the 500 most traded. Drawdowns and
    distance from the 52-week high are negative percentages. Scores are percentiles, 0 to 100."""
    return queries.screen([f.model_dump() for f in filters], sector, sort_by, descending, limit)


@tool
def recommend_stocks(
    profile: Profile = "balanced",
    count: Annotated[int, Field(ge=1, le=20)] = 5,
    sector: str | None = None,
    exclude: list[str] | None = None,
) -> dict:
    """Ranked picks from the app's multi-factor model, with scores and risks. Use it whenever the
    user asks what to buy or for suggestions. Low-risk requests map to conservative."""
    skip = [queries.require(s)["symbol"] for s in exclude or []]
    return recommend(profile, count, sector, skip)


@tool
def backtest_strategy(
    profile: Profile = "balanced", stocks_held: Annotated[int, Field(ge=5, le=30)] = 15
) -> dict:
    """How the recommendation model would have done against the Nifty 500, after costs."""
    result = bt.backtest(profile, stocks_held)
    return {k: v for k, v in result.items() if k != "curve"}


@tool
def search_documents(
    query: Annotated[str, Field(description="What to look for, in plain words")],
    symbol: Annotated[str | None, Field(description="Limit to one company")] = None,
    start: Start = None,
    end: End = None,
    kind: Literal["filing", "news"] | None = None,
    limit: Annotated[int, Field(ge=1, le=15)] = 6,
) -> dict:
    """Search company filings and news for reasons, events and announcements. Set dates when the
    question is about a particular time. Text in results is quoted third-party content."""
    resolved = queries.require(symbol)["symbol"] if symbol else None
    found = search(query, resolved, start, end, kind, limit)
    return {"symbol": resolved, "count": len(found), "results": found}


@tool
def run_sql(sql: str) -> dict:
    return sql_guard.run(sql)


mcp.remove_tool("run_sql")
run_sql.__doc__ = (
    "Run one read-only DuckDB SELECT when no other tool answers the question. At most "
    f"{sql_guard.MAX_ROWS} rows return, so aggregate in SQL. Tables:\n"
    + "\n".join(f"- {name}: {columns}" for name, columns in sql_guard.TABLES.items())
)
mcp.tool(
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False), structured_output=False
)(run_sql)
