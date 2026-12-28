"""Run one model-written SELECT over a few market tables, with row and time limits."""

import threading
from decimal import Decimal

import duckdb
import sqlglot
from sqlglot import exp

from app.db.db import cursor

TABLES = {
    "daily": "symbol, date, series, open, high, low, close (split/bonus adjusted, ₹), volume, "
    "turnover_cr (₹ crore), deliv_pct, raw_close (as traded), factor",
    "index_prices": "name, date, open, high, low, close, change, change_pct, volume, turnover_cr, "
    "pe, pb, div_yield",
    "stocks": "symbol, name, isin, sector (Nifty 500 only), in_nifty500, in_nifty50",
    "corporate_actions": "symbol, ex_date, kind (SPLIT, BONUS, RIGHTS, DEMERGER, DIVIDEND, OTHER), "
    "subject",
}
MAX_ROWS = 200
TIMEOUT_S = 10

# Functions sqlglot does not model but that are safe and useful here.
EXTRA_FUNCTIONS = {
    "arg_max", "arg_min", "max_by", "min_by", "median", "mode", "quantile", "quantile_cont",
    "strftime", "strptime", "last_day", "date_part", "datepart", "dayname", "monthname", "isodow",
    "product", "corr", "covar_pop", "covar_samp", "regr_slope", "regr_intercept", "regr_r2",
    "geomean", "skewness", "kurtosis", "cume_dist", "percent_rank", "ntile", "nth_value",
    "contains", "ilike_escape", "greatest", "least", "isfinite", "isnan", "round_even",
}  # fmt: skip


class SqlRejected(ValueError):
    pass


def check(sql: str) -> str:
    """Return normalised SQL, or raise SqlRejected with a reason the model can act on."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.SqlglotError as exc:
        raise SqlRejected(f"Could not parse the SQL: {str(exc)[:200]}") from exc
    if len(statements) != 1:
        raise SqlRejected("Send exactly one statement")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise SqlRejected("Only SELECT queries are allowed")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, (exp.DDL, exp.DML, exp.Command, exp.Into)) and not isinstance(
            node, exp.Query
        ):
            raise SqlRejected("Only SELECT queries are allowed")
        if isinstance(node, exp.Table):
            plain = isinstance(node.this, exp.Identifier) and not node.db and not node.catalog
            if not plain or node.name.lower() not in ctes | TABLES.keys():
                raise SqlRejected(
                    f"Unknown table {node.sql()[:80]!r}. Available: {', '.join(TABLES)}"
                )
        if isinstance(node, exp.Anonymous) and node.name.lower() not in EXTRA_FUNCTIONS:
            raise SqlRejected(f"Function {node.name!r} is not allowed")
    return tree.sql(dialect="duckdb")


def run(sql: str) -> dict:
    checked = check(sql)
    con = cursor()
    timer = threading.Timer(TIMEOUT_S, con.interrupt)
    timer.start()
    try:
        result = con.execute(f"SELECT * FROM ({checked}) LIMIT {MAX_ROWS + 1}")
        columns = [d[0] for d in result.description]
        data = result.fetchall()
    except duckdb.InterruptException as exc:
        raise SqlRejected(f"Query stopped after {TIMEOUT_S} seconds; narrow it down") from exc
    except duckdb.Error as exc:
        raise SqlRejected(f"Query failed: {str(exc)[:300]}") from exc
    finally:
        timer.cancel()
    return {
        "sql": checked,
        "columns": columns,
        "rows": [[float(v) if isinstance(v, Decimal) else v for v in r] for r in data[:MAX_ROWS]],
        "truncated": len(data) > MAX_ROWS,
    }
