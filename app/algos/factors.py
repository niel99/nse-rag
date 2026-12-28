"""Universe selection and factor scores for every stock on every date."""

import threading
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.db.db import cursor
from app.market import indicators as ind

UNIVERSE_SIZE = 500
FACTORS = ("momentum", "trend", "accumulation", "low_risk", "pullback")


@dataclass
class Panel:
    """Adjusted daily data, dates down and symbols across."""

    close: pd.DataFrame
    open: pd.DataFrame
    volume: pd.DataFrame
    turnover: pd.DataFrame
    delivery: pd.DataFrame
    regular: pd.DataFrame  # True where the stock traded in the normal EQ series
    index: pd.DataFrame  # index closes by name
    sector: dict[str, str] = field(default_factory=dict)

    def until(self, day) -> "Panel":
        frames = {
            k: getattr(self, k).loc[:day]
            for k in ("close", "open", "volume", "turnover", "delivery", "regular", "index")
        }
        return Panel(**frames, sector=self.sector)


def load_panel(min_turnover_cr: float = 1.0) -> Panel:
    """Load stocks that ever had a 60-day stretch of meaningful turnover, minus funds."""
    con = cursor()
    df = con.execute(
        """
        WITH liquid AS (
            SELECT DISTINCT symbol FROM (
                SELECT symbol, avg(turnover_cr) OVER (
                    PARTITION BY symbol ORDER BY date ROWS 59 PRECEDING) AS t,
                    row_number() OVER (PARTITION BY symbol ORDER BY date) AS n
                FROM daily)
            WHERE t >= ? AND n >= 60
        )
        SELECT symbol, date, open, close, volume, turnover_cr, deliv_pct, series = 'EQ' AS regular
        FROM daily JOIN liquid USING (symbol)
        WHERE symbol NOT IN (SELECT symbol FROM etfs)
          AND NOT regexp_matches(symbol, '(BEES|ETF|CASE|IETF)$|^LIQUID')
        """,
        [min_turnover_cr],
    ).df()
    df["date"] = pd.to_datetime(df["date"])

    def wide(column: str) -> pd.DataFrame:
        return df.pivot(index="date", columns="symbol", values=column)

    index = con.execute(
        "SELECT date, name, close FROM index_prices WHERE name IN ('Nifty 50', 'Nifty 500')"
    ).df()
    index["date"] = pd.to_datetime(index["date"])
    regular = wide("regular")
    return Panel(
        close=wide("close"), open=wide("open"), volume=wide("volume"),
        turnover=wide("turnover_cr"), delivery=wide("deliv_pct"),
        regular=regular.where(regular.notna(), False).astype(bool),
        index=index.pivot(index="date", columns="name", values="close"),
        sector=dict(con.execute(
            "SELECT symbol, sector FROM stocks WHERE sector IS NOT NULL").fetchall()),
    )  # fmt: skip


_cache: tuple[object, Panel, "Scores"] | None = None
_lock = threading.Lock()


def current() -> tuple[Panel, "Scores"]:
    """Panel and scores for the loaded data, recomputed only when new prices arrive."""
    global _cache
    version = cursor().execute("SELECT max(date), count(*) FROM daily").fetchone()
    with _lock:
        if _cache is None or _cache[0] != version:
            panel = load_panel()
            _cache = (version, panel, score(panel))
        return _cache[1], _cache[2]


@dataclass
class Scores:
    universe: pd.DataFrame  # bool
    factors: dict[str, pd.DataFrame]  # percentile 0-100 within that day's universe
    metrics: dict[str, pd.DataFrame]  # the raw numbers behind them


def score(p: Panel) -> Scores:
    # Short suspensions keep the last price; long ones drop out of the universe.
    close = p.close.ffill(limit=5)
    history = p.close.notna().rolling(ind.YEAR, min_periods=1).sum()
    liquidity = p.turnover.fillna(0).rolling(60, min_periods=60).median()
    eligible = (history >= ind.YEAR * 0.9) & p.regular & p.close.notna()
    rank = liquidity.where(eligible).rank(axis=1, ascending=False, method="first")
    universe = rank <= UNIVERSE_SIZE

    vol = ind.volatility(close)
    skipped = close.shift(21)  # the latest month tends to reverse
    ret_12m = skipped / close.shift(ind.YEAR) - 1
    ret_6m = skipped / close.shift(126) - 1
    sma50, sma200 = ind.sma(close, 50), ind.sma(close, 200)
    from_high = ind.drawdown(close)
    mdd = ind.max_drawdown(close)
    rsi = ind.rsi(close)
    day_return = ind.returns(close)
    volume = p.volume.fillna(0)
    up_volume = (
        volume.where(day_return > 0, 0).rolling(20).sum() / volume.rolling(20).sum()
    ).replace([np.inf, -np.inf], np.nan)
    delivery_change = (
        p.delivery.rolling(20, min_periods=10).mean()
        - p.delivery.rolling(120, min_periods=60).mean()
    )

    def pct(frame: pd.DataFrame) -> pd.DataFrame:
        return frame.where(universe).rank(axis=1, pct=True) * 100

    uptrend = (close > sma200) & (sma50 > sma200)
    factors = {
        "momentum": (pct(ret_12m / vol) + pct(ret_6m / vol)) / 2,
        "trend": (pct(close / sma50) + pct(close / sma200) + pct(from_high)) / 3,
        "accumulation": (pct(up_volume) + pct(delivery_change)) / 2,
        "low_risk": (pct(-vol) + pct(mdd)) / 2,
        "pullback": pct((-rsi).where(uptrend)).fillna(0).where(universe),
    }
    metrics = {
        "close": close, "return_12m_skip_1m": ret_12m, "return_6m_skip_1m": ret_6m,
        "return_1m": close / skipped - 1, "volatility": vol, "sma50": sma50, "sma200": sma200,
        "from_52w_high": from_high, "max_drawdown_1y": mdd, "rsi14": rsi,
        "up_volume_share_20d": up_volume, "delivery_change_pts": delivery_change,
        "median_turnover_cr": liquidity,
    }  # fmt: skip
    return Scores(universe, factors, metrics)
