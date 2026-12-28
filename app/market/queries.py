"""Exact answers about stocks and indices from the local database."""

import math
from datetime import date, timedelta

import pandas as pd

from app.algos.factors import FACTORS, current
from app.algos.recommend import market_regime
from app.db.db import cursor, rows
from app.market import indicators as ind

SOURCE = "NSE end-of-day prices, split and bonus adjusted; dividends excluded"
PERIOD_DAYS = {"1W": 7, "1M": 30, "3M": 91, "6M": 182, "1Y": 365, "3Y": 1096, "5Y": 1826}
STOCK_ALIASES = {"SBI": "SBIN", "L&T": "LT", "AIRTEL": "BHARTIARTL", "HUL": "HINDUNILVR",
                 "KOTAK BANK": "KOTAKBANK", "M AND M": "M&M", "MAHINDRA": "M&M"}  # fmt: skip
INDEX_ALIASES = {"NIFTY": "Nifty 50", "NIFTY50": "Nifty 50", "BANK NIFTY": "Nifty Bank",
                 "BANKNIFTY": "Nifty Bank", "VIX": "India VIX", "NIFTY NEXT50": "Nifty Next 50"}  # fmt: skip


def latest_day() -> date:
    return cursor().execute("SELECT max(date) FROM daily").fetchone()[0]


def resolve(query: str, limit: int = 5) -> list[dict]:
    """Best matches for a ticker, old ticker, company name or index name."""
    q = " ".join(query.strip().split())
    upper = q.upper()
    index = INDEX_ALIASES.get(upper)
    hit = rows(
        "SELECT DISTINCT name FROM index_prices WHERE upper(name) = upper(?) "
        "AND date > (SELECT max(date) FROM index_prices) - 10",
        [index or q],
    )
    if hit:
        return [{"kind": "index", "symbol": hit[0]["name"], "name": hit[0]["name"], "match": 1.0}]
    upper = STOCK_ALIASES.get(upper, upper)
    return rows(
        """
        WITH active AS (
            SELECT symbol, max(date) AS last_traded, median(turnover_cr) AS turnover FROM daily
            WHERE date > (SELECT max(date) FROM daily) - 60 GROUP BY symbol
        ), c AS (
            SELECT s.symbol, s.name, s.sector, a.turnover, CASE
                WHEN s.symbol = $q THEN 1.0
                WHEN EXISTS (SELECT 1 FROM symbol_changes x
                             WHERE x.old_symbol = $q AND x.new_symbol = s.symbol) THEN 0.99
                WHEN regexp_replace(upper(s.name), ' (LIMITED|LTD\\.?)$', '') = $q THEN 0.98
                WHEN starts_with(upper(s.name), $q || ' ') THEN 0.93
                WHEN contains(upper(s.name), $q) THEN 0.85
                WHEN starts_with(s.symbol, $q) THEN 0.8
                ELSE greatest(jaro_winkler_similarity(upper(s.name), $q),
                              jaro_winkler_similarity(s.symbol, $q)) * 0.85 END AS match
            FROM stocks s JOIN active a USING (symbol)
        )
        SELECT 'stock' AS kind, symbol, name, sector, round(match, 2) AS match
        FROM c WHERE match >= 0.72 ORDER BY match DESC, turnover DESC NULLS LAST LIMIT $n
        """,
        {"q": upper, "n": limit},
    )


def require(query: str) -> dict:
    """One confident match, or an error listing the choices."""
    found = resolve(query)
    if not found:
        raise ValueError(f"No NSE stock or index matches {query!r}")
    # A tie on a partial name (say, several Tata companies) is the user's call, not ours.
    if found[0]["match"] < 0.9 or (
        len(found) > 1 and found[0]["match"] < 0.98 and found[1]["match"] == found[0]["match"]
    ):
        options = "; ".join(f"{f['symbol']} ({f['name']})" for f in found)
        raise ValueError(f"{query!r} is ambiguous. Possible matches: {options}")
    return found[0]


def period_start(period: str, end: date) -> date:
    period = period.upper()
    if period == "YTD":
        return date(end.year - 1, 12, 31)
    if period not in PERIOD_DAYS:
        raise ValueError(f"period must be one of YTD, {', '.join(PERIOD_DAYS)}")
    return end - timedelta(days=PERIOD_DAYS[period])


def series(item: dict, start: date, end: date) -> pd.DataFrame:
    """Daily rows from the last session on or before start (the base for returns) to end."""
    if item["kind"] == "index":
        table, key, extra = (
            "index_prices",
            "name",
            "NULL::DOUBLE AS turnover_cr, NULL::DOUBLE AS deliv_pct",
        )
    else:
        table, key, extra = "daily", "symbol", "turnover_cr, deliv_pct"
    df = cursor().execute(
        f"""
        SELECT date, open, high, low, close, volume, {extra} FROM {table}
        WHERE {key} = $k AND date <= $end AND date >= coalesce(
            (SELECT max(date) FROM {table} WHERE {key} = $k AND date <= $start), $start)
        ORDER BY date
        """,
        {"k": item["symbol"], "start": start, "end": end},
    ).df()  # fmt: skip
    df["date"] = pd.to_datetime(df["date"])
    return df


def _r(value, digits: int = 2):
    return None if value is None or not math.isfinite(value) else round(float(value), digits)


def _window(period: str, start: date | None, end: date | None) -> tuple[date, date]:
    last = latest_day()
    end = min(end or last, last)
    start = start or period_start(period, end)
    if start >= end:
        raise ValueError(f"start {start} must be before end {end} (latest data is {last})")
    return start, end


def _summary(df: pd.DataFrame, start: date) -> dict:
    close = df["close"]
    base, final = df.iloc[0], df.iloc[-1]
    inside = df.iloc[1:]
    frame = close.to_frame("c")
    out = {
        "base_date": f"{base.date:%Y-%m-%d}",
        "base_close": _r(base.close),
        "end_date": f"{final.date:%Y-%m-%d}",
        "end_close": _r(final.close),
        "return_pct": _r((final.close / base.close - 1) * 100),
        "highest_close": _r(inside["close"].max()),
        "highest_close_date": f"{df.date[inside['close'].idxmax()]:%Y-%m-%d}",
        "lowest_close": _r(inside["close"].min()),
        "lowest_close_date": f"{df.date[inside['close'].idxmin()]:%Y-%m-%d}",
        "max_drawdown_pct": _r((close / close.cummax() - 1).min() * 100),
        "annualised_volatility_pct": _r(
            ind.returns(frame)["c"].std() * math.sqrt(ind.YEAR) * 100) if len(df) > 20 else None,
    }  # fmt: skip
    if base.date.date() > start + timedelta(days=7):
        out["note"] = f"No data before {base.date:%Y-%m-%d}, so the return covers a shorter period"
    return out


def history(
    query: str, period: str = "1Y", start: date | None = None, end: date | None = None
) -> dict:
    item = require(query)
    start, end = _window(period, start, end)
    df = series(item, start, end)
    if len(df) < 2:
        raise ValueError(f"No trading data for {item['symbol']} between {start} and {end}")
    # Averages need history from before the requested window.
    longer = series(item, end - timedelta(days=420), end)["close"].to_frame("c")
    moves = df.assign(move=df["close"].pct_change() * 100).iloc[1:]
    biggest = moves.reindex(moves["move"].abs().sort_values(ascending=False).index[:5])
    weekly = df.set_index("date")["close"].resample("W").last().dropna()
    if len(df) <= 45:
        weekly = df.set_index("date")["close"]
    step = max(1, math.ceil(len(weekly) / 60))
    points = weekly.iloc[::-1].iloc[::step].iloc[::-1]
    out = {
        "as_of": f"{df.date.iloc[-1]:%Y-%m-%d}",
        "source": SOURCE,
        "is_live": False,
        "symbol": item["symbol"],
        "name": item["name"],
        "kind": item["kind"],
        "requested": {"start": str(start), "end": str(end)},
        **_summary(df, start),
        "sma50": _r(ind.sma(longer, 50)["c"].iloc[-1]),
        "sma200": _r(ind.sma(longer, 200)["c"].iloc[-1]),
        "rsi14": _r(ind.rsi(longer)["c"].iloc[-1], 1),
        "biggest_daily_moves": [
            {"date": f"{r.date:%Y-%m-%d}", "change_pct": _r(r.move), "close": _r(r.close)}
            for r in biggest.itertuples()
        ],
        "closes": [[f"{d:%Y-%m-%d}", _r(c)] for d, c in points.items()],
    }
    if item["kind"] == "stock":
        out["average_daily_turnover_cr"] = _r(df["turnover_cr"].iloc[1:].mean())
        out["average_delivery_pct"] = _r(df["deliv_pct"].iloc[1:].mean(), 1)
        out["corporate_actions"] = rows(
            "SELECT DISTINCT ex_date::VARCHAR AS ex_date, kind, subject FROM corporate_actions "
            "WHERE symbol = ? AND ex_date BETWEEN ? AND ? AND kind <> 'OTHER' ORDER BY 1",
            [item["symbol"], start, end],
        )
        if rows("SELECT 1 FROM adjustments WHERE symbol = ? AND ex_date BETWEEN ? AND ? "
                "AND status IN ('estimated', 'review')", [item["symbol"], start, end]):  # fmt: skip
            out["warning"] = (
                "A demerger or unusual action falls in this period; the adjustment is estimated"
            )
    return out


def compare(queries: list[str], period: str = "1Y", start: date | None = None,
            end: date | None = None) -> dict:  # fmt: skip
    items = list({i["symbol"]: i for i in map(require, queries[:8])}.values())
    if len(items) < 2:
        raise ValueError("Give at least two different stocks or indices")
    start, end = _window(period, start, end)
    results = []
    for item in items:
        df = series(item, start, end)
        if len(df) < 2:
            raise ValueError(f"No trading data for {item['symbol']} between {start} and {end}")
        results.append({"symbol": item["symbol"], "name": item["name"], "kind": item["kind"],
                        **_summary(df, start)})  # fmt: skip
    results.sort(key=lambda r: -r["return_pct"])
    return {
        "as_of": max(r["end_date"] for r in results), "source": SOURCE, "is_live": False,
        "requested": {"start": str(start), "end": str(end)}, "results": results,
    }  # fmt: skip


def last_close(symbol: str) -> dict:
    found = rows(
        """
        SELECT symbol, date::VARCHAR AS date, open, high, low, close, volume, before
        FROM (SELECT *, lag(close) OVER (ORDER BY date) AS before FROM daily WHERE symbol = ?)
        ORDER BY date DESC LIMIT 1
        """,
        [symbol],
    )
    if not found:
        raise ValueError(f"No prices stored for {symbol}")
    r = found[0]
    r["previous_close"] = r.pop("before")
    if r["previous_close"]:
        r["change_pct"] = _r((r["close"] / r["previous_close"] - 1) * 100)
    return r


KEY_INDICES = ["Nifty 50", "Nifty Next 50", "Nifty 500", "Nifty Bank", "Nifty Midcap 100",
               "Nifty Smallcap 100", "India VIX"]  # fmt: skip
SECTOR_INDICES = ["Nifty Auto", "Nifty Financial Services", "Nifty FMCG", "Nifty IT", "Nifty Media",
                  "Nifty Metal", "Nifty Pharma", "Nifty PSU Bank", "Nifty Private Bank",
                  "Nifty Realty", "Nifty Energy", "Nifty Oil & Gas"]  # fmt: skip


def overview() -> dict:
    day = latest_day()
    levels = {
        r["name"].lower(): r for r in rows(
            "SELECT name, close, change_pct, pe, pb, div_yield FROM index_prices WHERE date = ?", [day])
    }  # fmt: skip
    moves = """
        SELECT symbol, name, sector, round(close, 2) AS close, round(change_pct, 2) AS change_pct FROM (
            SELECT d.symbol, s.name, s.sector, d.date, d.close, s.in_nifty500,
                   (d.close / lag(d.close) OVER (PARTITION BY d.symbol ORDER BY d.date) - 1) * 100
                   AS change_pct
            FROM daily d JOIN stocks s USING (symbol) WHERE d.date > ?::DATE - 15 AND d.series = 'EQ')
        WHERE date = ? AND change_pct IS NOT NULL
    """
    breadth = rows(
        f"SELECT count(*) FILTER (change_pct > 0) AS advancing, count(*) FILTER (change_pct < 0) "
        f"AS declining, count(*) FILTER (change_pct = 0) AS unchanged FROM ({moves})", [day, day]
    )[0]  # fmt: skip
    top = f"SELECT * FROM ({moves} AND in_nifty500) ORDER BY change_pct"
    panel, _ = current()
    return {
        "as_of": str(day), "source": SOURCE, "is_live": False,
        "indices": [levels[n.lower()] for n in KEY_INDICES if n.lower() in levels],
        "sector_indices": sorted(
            ({"name": r["name"], "close": r["close"], "change_pct": r["change_pct"], "pe": r["pe"]}
             for n in SECTOR_INDICES if (r := levels.get(n.lower()))),
            key=lambda r: -(r["change_pct"] or 0)),
        "breadth": breadth,
        "top_gainers_nifty500": rows(f"{top} DESC LIMIT 5", [day, day]),
        "top_losers_nifty500": rows(f"{top} LIMIT 5", [day, day]),
        "market_regime": market_regime(panel),
    }  # fmt: skip


# Name shown to the model -> (scores.metrics key, multiplier)
SCREEN_METRICS = {
    "price": ("close", 1), "return_1m_pct": ("return_1m", 100),
    "return_6m_skip_1m_pct": ("return_6m_skip_1m", 100),
    "return_12m_skip_1m_pct": ("return_12m_skip_1m", 100), "volatility_pct": ("volatility", 100),
    "from_52w_high_pct": ("from_52w_high", 100), "max_drawdown_1y_pct": ("max_drawdown_1y", 100),
    "rsi14": ("rsi14", 1), "median_turnover_cr": ("median_turnover_cr", 1),
    "delivery_change_pts": ("delivery_change_pts", 1),
}  # fmt: skip


def screen(
    filters: list[dict], sector: str | None, sort_by: str, descending: bool, limit: int
) -> dict:
    panel, scores = current()
    day = panel.close.index[-1]
    table = pd.DataFrame(
        {n: scores.metrics[k].loc[day] * m for n, (k, m) in SCREEN_METRICS.items()}
        | {f"{f}_score": scores.factors[f].loc[day] for f in FACTORS}
    )
    table["price_vs_sma50_pct"] = (table["price"] / scores.metrics["sma50"].loc[day] - 1) * 100
    table["price_vs_sma200_pct"] = (table["price"] / scores.metrics["sma200"].loc[day] - 1) * 100
    table = table[scores.universe.loc[day]]
    total = len(table)
    table["sector"] = [panel.sector.get(s, "Not classified") for s in table.index]
    if sector:
        table = table[table["sector"].str.contains(sector, case=False, regex=False)]
        if table.empty:
            known = ", ".join(sorted(set(panel.sector.values())))
            raise ValueError(f"Unknown sector {sector!r}. Available: {known}")
    for f in filters:
        if f["metric"] not in table.columns:
            raise ValueError(f"Unknown metric {f['metric']!r}")
        column = table[f["metric"]]
        table = table[column >= f["value"] if f["op"] == ">=" else column <= f["value"]]
    table = table.sort_values(sort_by, ascending=not descending)
    names = {r["symbol"]: r["name"] for r in rows("SELECT symbol, name FROM stocks")}
    shown = ["price", "sector", sort_by, *(f["metric"] for f in filters)]
    return {
        "as_of": f"{day:%Y-%m-%d}", "source": SOURCE, "is_live": False,
        "universe": f"{total} most traded stocks", "matches": len(table),
        "results": [
            {"symbol": s, "name": names.get(s, s)}
            | {c: r[c] if isinstance(r[c], str) else _r(r[c]) for c in dict.fromkeys(shown)}
            for s, r in table.head(max(1, min(limit, 50))).iterrows()
        ],
    }  # fmt: skip
