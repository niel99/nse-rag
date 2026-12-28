"""Monthly-rebalanced backtest of a profile against the Nifty 500 price index."""

from functools import lru_cache

import numpy as np
import pandas as pd

from app.algos.factors import Panel, Scores, current
from app.algos.recommend import DISCLAIMER, PROFILES, composite, pick

COST_PER_SIDE = 0.0025  # taxes, charges and slippage, as a share of the value traded
RISK_FREE = 0.065
HOLDOUT_START = "2025-01-01"
BENCHMARK = "Nifty 500"


def simulate(
    panel: Panel, total: pd.DataFrame, count: int, cost: float = COST_PER_SIDE
) -> tuple[pd.Series, list[dict]]:
    """Daily portfolio value, and one record per rebalance.

    Signals use the last close of a month; trades happen at the next session's open.
    """
    days = panel.close.index
    marks = panel.close.ffill()  # a stock that stops trading is held at its last price
    opens = panel.open.fillna(marks.shift(1))
    month_end = pd.Series(days, index=days).groupby(days.to_period("M")).last()
    signals = [d for d in month_end if d != days[-1] and total.loc[d].notna().sum() >= count]
    value, shares, cash = 1.0, pd.Series(dtype=float), 1.0
    nav, log = {}, []
    for i, signal in enumerate(signals):
        start = days.get_loc(signal) + 1
        end = days.get_loc(signals[i + 1]) + 1 if i + 1 < len(signals) else len(days)
        at_open = opens.iloc[start]
        value = cash + float((shares * at_open[shares.index]).sum())
        held = shares * at_open[shares.index]
        chosen = pick(total.loc[signal], panel.sector, count)
        target = pd.Series(value / len(chosen), index=chosen)
        traded = float(target.sub(held, fill_value=0).abs().sum())
        fees = traded * cost
        target *= (value - fees) / value
        shares, cash = target / at_open[chosen], 0.0
        nav.update(((marks.iloc[start:end][chosen]) * shares).sum(axis=1).to_dict())
        log.append({"signal": signal, "traded": traded / value, "holdings": chosen})
    return pd.Series(nav).sort_index(), log


def stats(nav: pd.Series) -> dict:
    daily = nav.pct_change().dropna()
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    growth = nav.iloc[-1] / nav.iloc[0]
    annual = growth ** (1 / years) - 1
    vol = float(daily.std() * np.sqrt(252))
    return {
        "total_return": round(float(growth - 1), 4),
        "annual_return": round(float(annual), 4),
        "volatility": round(vol, 4),
        "sharpe": round(float((annual - RISK_FREE) / vol), 2),
        "max_drawdown": round(float((nav / nav.cummax() - 1).min()), 4),
    }


def _compare(nav: pd.Series, bench: pd.Series) -> dict:
    monthly = nav.resample("ME").last().pct_change().dropna()
    monthly_bench = bench.resample("ME").last().pct_change().dropna()
    return {
        "from": f"{nav.index[0]:%Y-%m-%d}",
        "to": f"{nav.index[-1]:%Y-%m-%d}",
        "strategy": stats(nav),
        "benchmark": stats(bench),
        "months_ahead_of_benchmark": f"{int((monthly > monthly_bench).sum())} of {len(monthly)}",
    }


def run(panel: Panel, scores: Scores, profile: str, count: int) -> dict:
    nav, log = simulate(panel, composite(scores, profile), count)
    if len(nav) < 60:
        raise ValueError("Not enough price history loaded for a backtest")
    bench = panel.index[BENCHMARK].reindex(nav.index).ffill()
    split = pd.Timestamp(HOLDOUT_START)
    periods = {"full": _compare(nav, bench)}
    for name, part in (
        ("before_2025", nav[nav.index < split]),
        ("since_2025", nav[nav.index >= split]),
    ):
        if len(part) >= 60:
            periods[name] = _compare(part, bench[part.index])
    weekly = pd.DataFrame({"strategy": nav, "benchmark": bench}).resample("W").last().dropna()
    weekly /= weekly.iloc[0]
    return {
        "as_of": f"{nav.index[-1]:%Y-%m-%d}",
        "source": "NSE end-of-day prices, split and bonus adjusted",
        "is_live": False,
        "profile": profile,
        "stocks_held": count,
        "benchmark": BENCHMARK,
        "periods": periods,
        "average_monthly_turnover": round(float(np.mean([x["traded"] for x in log[1:]])) / 2, 3),
        "assumptions": [
            "Rebalanced monthly to equal weights; signals at month-end close, trades at next open",
            f"Costs of {COST_PER_SIDE:.2%} of value per side; no capital gains tax",
            "Dividends excluded for both strategy and benchmark",
            "Universe chosen from liquidity known on each date, so later failures are included",
            "Stocks that stop trading are sold at their last price, which can flatter results",
        ],
        "curve": [
            {"date": f"{d:%Y-%m-%d}", "strategy": round(a, 4), "benchmark": round(b, 4)}
            for d, a, b in weekly.itertuples()
        ],
        "disclaimer": "Past performance does not predict future results. " + DISCLAIMER,
    }


@lru_cache(maxsize=32)
def _cached(version: str, profile: str, count: int) -> dict:
    return run(*current(), profile, count)


def backtest(profile: str = "balanced", count: int = 15) -> dict:
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {sorted(PROFILES)}")
    panel, _ = current()
    return _cached(str(panel.close.index[-1]), profile, max(5, min(count, 30)))
