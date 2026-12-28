import pytest

from app.market.sql_guard import SqlRejected, check


@pytest.mark.parametrize("sql", [
    "SELECT symbol, max(close) FROM daily GROUP BY 1",
    "WITH a AS (SELECT * FROM daily) SELECT count(*) FROM a JOIN stocks USING (symbol)",
    "SELECT * FROM daily UNION ALL SELECT * FROM daily",
    "SELECT arg_max(close, date), median(close) FROM daily;",
    "SELECT symbol FROM daily QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY date DESC) = 1",
])  # fmt: skip
def test_allowed(sql):
    assert check(sql)


@pytest.mark.parametrize("sql", [
    "DROP TABLE daily",
    "DELETE FROM daily",
    "INSERT INTO daily SELECT * FROM daily",
    "UPDATE daily SET close = 1",
    "CREATE TABLE x AS SELECT 1",
    "SELECT 1; SELECT 2",
    "SELECT * FROM documents",
    "SELECT * FROM 'data/secrets.csv'",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_text('/etc/passwd')",
    "SELECT * FROM glob('*')",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM query('SELECT 1')",
    "SELECT * FROM daily WHERE close > (SELECT count(*) FROM documents)",
    "SELECT getenv('HOME')",
    "SELECT current_setting('access_mode')",
    "COPY daily TO 'out.csv'",
    "ATTACH 'other.db'",
    "PRAGMA database_list",
    "SET memory_limit = '1GB'",
    "INSTALL httpfs",
    "not sql at all (",
    "",
])  # fmt: skip
def test_rejected(sql):
    with pytest.raises(SqlRejected):
        check(sql)
