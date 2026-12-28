"""Rebuild all market tables from the raw files.

Always a full rebuild inside one transaction: it takes seconds, and nothing can
drift out of step with the raw data.
"""

import json
import math
from datetime import datetime

import duckdb
import pandas as pd

from app.core.config import settings
from app.market.adjust import parse_subject, rights_factor

EQUITY_SERIES = ("EQ", "BE", "BZ", "SM", "ST")
PRICE_COLUMNS = [
    "symbol", "series", "date", "prev_close", "open", "high", "low", "last", "close",
    "vwap", "volume", "turnover_lacs", "trades", "deliv_qty", "deliv_pct",
]  # fmt: skip
INDEX_COLUMNS = [
    "name", "date", "open", "high", "low", "close", "change", "change_pct",
    "volume", "turnover_cr", "pe", "pb", "div_yield",
]  # fmt: skip


def _columns(names: list[str]) -> str:
    return "{" + ", ".join(f"'{n}': 'VARCHAR'" for n in names) + "}"


def _num(name: str, kind: str = "DOUBLE") -> str:
    return f"TRY_CAST(trim({name}) AS {kind}) AS {name}"


def _load_raw(con: duckdb.DuckDBPyConnection) -> None:
    raw = settings.raw_dir
    options = "header=true, auto_detect=false, delim=',', quote='\"'"
    numbers = ", ".join(
        _num(c, "BIGINT" if c in ("volume", "trades", "deliv_qty") else "DOUBLE")
        for c in PRICE_COLUMNS[3:]
    )
    con.execute(f"""
        CREATE OR REPLACE TABLE raw_prices AS
        SELECT trim(symbol) AS symbol, trim(series) AS series,
               strptime(trim(date), '%d-%b-%Y')::DATE AS date, {numbers}
        FROM read_csv('{raw}/prices/*/*.csv.gz', {options}, columns={_columns(PRICE_COLUMNS)})
        WHERE trim(series) IN {EQUITY_SERIES}
          AND NOT regexp_matches(trim(symbol), '-RE\\d*$')  -- rights entitlements, not shares
    """)
    con.execute(f"""
        CREATE OR REPLACE TABLE index_prices AS
        SELECT trim(name) AS name, strptime(trim(date), '%d-%m-%Y')::DATE AS date,
               {", ".join(_num(c) for c in INDEX_COLUMNS[2:])}
        FROM read_csv('{raw}/indices/*/*.csv.gz', {options}, columns={_columns(INDEX_COLUMNS)})
    """)


def _load_reference(con: duckdb.DuckDBPyConnection) -> None:
    lists = settings.raw_dir / "lists"

    def read(name: str) -> pd.DataFrame:
        df = pd.read_csv(lists / name, dtype=str, skipinitialspace=True)
        df.columns = [c.strip() for c in df.columns]
        return df.apply(lambda col: col.str.strip())

    equity, etf = read("equity_list.csv"), read("etf_list.csv")
    n500, n50 = read("nifty500.csv"), read("nifty50.csv")
    sector = dict(zip(n500["Symbol"], n500["Industry"]))
    stocks = pd.DataFrame(
        {
            "symbol": equity["SYMBOL"],
            "name": equity["NAME OF COMPANY"],
            "isin": equity["ISIN NUMBER"],
            "sector": equity["SYMBOL"].map(sector),
            "in_nifty500": equity["SYMBOL"].isin(n500["Symbol"]),
            "in_nifty50": equity["SYMBOL"].isin(n50["Symbol"]),
        }
    ).drop_duplicates("symbol")
    changes = read("symbol_changes.csv")
    changes = pd.DataFrame(
        {
            "old_symbol": changes["OLD SYMBOL"],
            "new_symbol": changes["NEW SYMBOL"],
            "effective": pd.to_datetime(changes["EFFECTIVE DATE"], format="%d-%b-%Y"),
        }
    ).dropna()
    etfs = pd.DataFrame({"symbol": etf["Symbol"].dropna().unique()})
    for name, frame in (("stocks", stocks), ("symbol_changes", changes), ("etfs", etfs)):
        con.register("frame", frame)
        con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM frame")
        con.unregister("frame")


def rename_map(changes: list[tuple[str, str, datetime]]) -> list[tuple]:
    """(old symbol, valid before, current symbol), following chains of renames.

    Bounded by date because NSE reuses retired symbols for other companies.
    """
    ordered = sorted(changes, key=lambda c: c[2])
    out = []
    for i, (old, new, when) in enumerate(ordered):
        for later_old, later_new, _ in ordered[i + 1 :]:
            if later_old == new:
                new = later_new
        if new != old:
            out.append((old, when, new))
    return out


def _apply_renames(con: duckdb.DuckDBPyConnection) -> None:
    changes = con.execute("SELECT old_symbol, new_symbol, effective FROM symbol_changes").fetchall()
    frame = pd.DataFrame(rename_map(changes), columns=["old_symbol", "before", "symbol"])
    con.register("frame", frame)
    con.execute("CREATE OR REPLACE TEMP TABLE renames AS SELECT * FROM frame")
    con.unregister("frame")
    con.execute("""
        CREATE OR REPLACE TABLE prices AS
        WITH renamed AS (
            SELECT p.* REPLACE (coalesce(r.symbol, p.symbol) AS symbol), p.symbol AS traded_as
            FROM raw_prices p
            ASOF LEFT JOIN renames r ON p.symbol = r.old_symbol AND p.date < r.before
            WHERE p.close > 0 AND p.symbol NOT IN (SELECT symbol FROM etfs)
        )
        SELECT * FROM renamed
        QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY volume DESC NULLS LAST) = 1
    """)
    con.execute("DROP TABLE raw_prices")


def _load_actions(con: duckdb.DuckDBPyConnection) -> None:
    records = {}
    for path in sorted((settings.raw_dir / "corporate_actions").glob("*.json")):
        for x in json.loads(path.read_text()):
            try:
                ex_date = datetime.strptime(x["exDate"], "%d-%b-%Y")
            except (TypeError, ValueError):
                continue
            if x["series"] in EQUITY_SERIES:
                records[(x["symbol"], ex_date, x["subject"].strip())] = x["faceVal"]
    renames = con.execute("SELECT old_symbol, before, symbol FROM renames").fetchall()
    out = []
    for (symbol, ex_date, subject), face in records.items():
        for old, before, new in sorted(renames, key=lambda r: r[1]):
            if old == symbol and ex_date < before:
                symbol = new
                break
        a = parse_subject(subject)
        out.append((symbol, ex_date, a.kind, subject, a.factor, face))
    frame = pd.DataFrame(
        out, columns=["symbol", "ex_date", "kind", "subject", "stated_factor", "face_value"]
    )
    con.register("frame", frame)
    con.execute("""
        CREATE OR REPLACE TABLE corporate_actions AS
        SELECT symbol, ex_date::DATE AS ex_date, kind, subject, stated_factor::DOUBLE AS stated_factor,
               TRY_CAST(face_value AS DOUBLE) AS face_value
        FROM frame
    """)
    con.unregister("frame")


def judge_factor(kinds: set[str], stated: float, observed: float) -> tuple[float, str]:
    """Decide the factor for one symbol and ex-date from the stated terms and the real move.

    observed is the ex-date open over the previous close.
    """
    if "DEMERGER" in kinds:
        # No terms give the value that left; the ex-date open is the market's estimate.
        return (observed, "estimated") if observed < 0.97 else (stated, "applied")
    miss, no_event = abs(math.log(observed / stated)), abs(math.log(observed))
    # Price behaved as if nothing happened: a revised date or withdrawn action.
    if miss > 0.25 and no_event < miss:
        return 1.0, "rejected"
    return stated, "applied" if miss <= 0.25 else "review"


def _build_factors(con: duckdb.DuckDBPyConnection) -> None:
    events = con.execute("""
        WITH e AS (
            SELECT DISTINCT symbol, ex_date, kind, subject, stated_factor, face_value
            FROM corporate_actions WHERE kind IN ('SPLIT', 'BONUS', 'RIGHTS', 'DEMERGER')
        ), p AS (
            SELECT symbol, date, open, lag(close) OVER w AS before, lag(date) OVER w AS before_date
            FROM prices WINDOW w AS (PARTITION BY symbol ORDER BY date)
        )
        SELECT e.*, p.date AS first_day, p.open, p.before
        FROM e ASOF JOIN p ON e.symbol = p.symbol AND e.ex_date <= p.date
        WHERE p.before_date < e.ex_date AND p.before > 0 AND p.open > 0
        ORDER BY e.symbol, e.ex_date
    """).fetchall()
    grouped: dict[tuple, dict] = {}
    covered = set()
    for symbol, ex_date, kind, subject, stated, face, first_day, open_, before in events:
        covered.add((symbol, first_day))  # trading may resume only after the ex-date
        g = grouped.setdefault(
            (symbol, ex_date), {"kinds": set(), "stated": 1.0, "why": [], "obs": open_ / before}
        )
        if kind == "RIGHTS":
            stated = rights_factor(parse_subject(subject), before, face or 0.0)
        g["kinds"].add(kind)
        g["stated"] *= stated or 1.0
        g["why"].append(subject)
    out = []
    for (symbol, ex_date), g in grouped.items():
        factor, status = judge_factor(g["kinds"], g["stated"], g["obs"])
        out.append((symbol, ex_date, factor, g["stated"], g["obs"], status, " + ".join(g["why"])))
    # Some consolidations are missing from NSE's feed, but NSE restates PREV_CLOSE for them.
    restated = con.execute("""
        SELECT symbol, date, prev_close / before AS factor, open / before AS observed
        FROM (SELECT symbol, date, prev_close, open, lag(close) OVER w AS before,
                     lag(date) OVER w AS before_date
              FROM prices WINDOW w AS (PARTITION BY symbol ORDER BY date))
        WHERE before > 0 AND prev_close > 0 AND open > 0
          AND date - before_date <= 30
          -- Smaller gaps are falls while trading was suspended, which are real returns.
          AND (prev_close / before <= 0.67 OR prev_close / before >= 1.5)
    """).fetchall()
    for symbol, day, factor, observed in restated:
        if (symbol, day) not in covered:
            factor_used, status = judge_factor(set(), factor, observed)
            why = "Not in NSE's corporate actions feed; taken from the restated previous close"
            status = "derived" if status == "applied" else status
            out.append((symbol, day, factor_used, factor, observed, status, why))
    frame = pd.DataFrame(
        out,
        columns=["symbol", "ex_date", "factor", "stated", "observed", "status", "reason"],
    )
    con.register("frame", frame)
    con.execute("""
        CREATE OR REPLACE TABLE adjustments AS
        SELECT * REPLACE (ex_date::DATE AS ex_date) FROM frame
    """)
    con.unregister("frame")


def _build_adjusted(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE daily AS
        WITH f AS (
            SELECT p.symbol, p.date, exp(sum(ln(a.factor))) AS factor
            FROM prices p JOIN adjustments a ON a.symbol = p.symbol AND p.date < a.ex_date
            WHERE a.factor <> 1.0
            GROUP BY ALL
        )
        SELECT p.symbol, p.date, p.series,
               p.open * k AS open, p.high * k AS high, p.low * k AS low, p.close * k AS close,
               p.volume / k AS volume, p.turnover_lacs / 100 AS turnover_cr,
               p.deliv_pct, p.close AS raw_close, k AS factor
        FROM (SELECT prices.*, coalesce(f.factor, 1.0) AS k
              FROM prices LEFT JOIN f USING (symbol, date)) p
        ORDER BY p.symbol, p.date
    """)
    con.execute("""
        CREATE OR REPLACE TABLE price_review AS
        SELECT symbol, date, before, close, close / before - 1 AS move
        FROM (SELECT symbol, date, close, series, lag(close) OVER w AS before, lag(date) OVER w AS d0
              FROM daily WINDOW w AS (PARTITION BY symbol ORDER BY date))
        WHERE abs(close / before - 1) > 0.205 AND date - d0 < 15
        ORDER BY date DESC
    """)


def missing_sessions(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """(previous stored day, day) pairs where most PREV_CLOSE values don't match our last close.

    Finds special weekend sessions and failed downloads without polling every weekend.
    """
    return con.execute("""
        WITH days AS (SELECT date, lag(date) OVER (ORDER BY date) AS before
                      FROM (SELECT DISTINCT date FROM prices)),
        pairs AS (
            SELECT d.before, d.date, abs(b.prev_close - a.close) > 0.011 AS differs
            FROM days d
            JOIN prices b ON b.date = d.date AND b.series = 'EQ'
            JOIN prices a ON a.date = d.before AND a.symbol = b.symbol AND a.series = 'EQ'
        )
        SELECT before, date, avg(differs::INT) AS share FROM pairs
        GROUP BY ALL HAVING share > 0.5 ORDER BY date
    """).fetchall()


def build(con: duckdb.DuckDBPyConnection) -> dict:
    con.execute("BEGIN")
    try:
        _load_raw(con)
        _load_reference(con)
        _apply_renames(con)
        _load_actions(con)
        _build_factors(con)
        _build_adjusted(con)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    n, symbols, days, first, last = con.execute(
        "SELECT count(*), count(DISTINCT symbol), count(DISTINCT date), min(date), max(date) FROM daily"
    ).fetchone()
    status = dict(con.execute("SELECT status, count(*) FROM adjustments GROUP BY 1").fetchall())
    return {
        "rows": n, "symbols": symbols, "days": days, "from": str(first), "to": str(last),
        "adjustments": status,
        "unexplained_moves": con.execute("SELECT count(*) FROM price_review").fetchone()[0],
        "missing_sessions": [(str(a), str(b)) for a, b, _ in missing_sessions(con)],
    }  # fmt: skip
