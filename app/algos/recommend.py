"""Combine factor scores into a ranked, explained shortlist."""

import math

import pandas as pd

from app.algos.factors import FACTORS, Panel, Scores, current
from app.db.db import rows

# Chosen from the stated intent of each profile, not optimised on past returns.
PROFILES: dict[str, dict[str, float]] = {
    "conservative": {"low_risk": 0.45, "trend": 0.25, "momentum": 0.15,
                     "accumulation": 0.10, "pullback": 0.05},
    "balanced": {"momentum": 0.35, "trend": 0.25, "low_risk": 0.20,
                 "accumulation": 0.10, "pullback": 0.10},
    "aggressive": {"momentum": 0.50, "trend": 0.25, "accumulation": 0.15,
                   "pullback": 0.10, "low_risk": 0.0},
}  # fmt: skip

DISCLAIMER = (
    "Result of a rules-based screen on past prices, for education only. Not investment advice; "
    "consult a SEBI-registered adviser before investing."
)
NOT_CONSIDERED = "Company fundamentals (earnings, valuation, debt) are not part of this screen."


def composite(scores: Scores, profile: str) -> pd.DataFrame:
    weights = PROFILES[profile]
    total = sum(scores.factors[f] * w for f, w in weights.items() if w)
    return total.where(scores.universe)


def pick(ranked: pd.Series, sector: dict[str, str], count: int) -> list[str]:
    """Take the best scores, holding any one known sector to about 30% of the list."""
    cap, used, chosen = max(1, math.ceil(count * 0.3)), {}, []
    for symbol in ranked.dropna().sort_values(ascending=False, kind="stable").index:
        s = sector.get(symbol)
        if s and used.get(s, 0) >= cap:
            continue
        if s:
            used[s] = used.get(s, 0) + 1
        chosen.append(symbol)
        if len(chosen) == count:
            break
    return chosen


def _risks(m: dict[str, float]) -> list[str]:
    out = []
    if m["volatility"] > 0.45:
        out.append(f"High volatility: {m['volatility']:.0%} a year")
    if m["max_drawdown_1y"] < -0.30:
        out.append(f"Fell as much as {-m['max_drawdown_1y']:.0%} from a peak in the past year")
    if m["rsi14"] > 75:
        out.append(f"Short-term overbought: RSI {m['rsi14']:.0f}")
    if m["return_1m"] > 0.25:
        out.append(f"Already up {m['return_1m']:.0%} in the last month")
    if m["close"] < m["sma200"]:
        out.append("Trading below its 200-day average")
    if m["median_turnover_cr"] < 10:
        out.append(f"Thinly traded: about ₹{m['median_turnover_cr']:.0f} crore a day")
    return out


def market_regime(panel: Panel) -> dict:
    nifty = panel.index["Nifty 50"].dropna()
    average = nifty.rolling(200, min_periods=180).mean().iloc[-1]
    if pd.isna(average):
        return {"state": "unknown", "note": "Not enough index history for a 200-day average"}
    above = bool(nifty.iloc[-1] >= average)
    return {
        "state": "normal" if above else "caution",
        "nifty50": round(float(nifty.iloc[-1]), 2),
        "nifty50_200d_average": round(float(average), 2),
        "note": "Nifty 50 is above its 200-day average" if above
        else "Nifty 50 is below its 200-day average; momentum screens have been less reliable then",
    }  # fmt: skip


def recommend(
    profile: str = "balanced",
    count: int = 5,
    sector: str | None = None,
    exclude: list[str] | None = None,
) -> dict:
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {sorted(PROFILES)}")
    count = max(1, min(count, 20))
    panel, scores = current()
    day = panel.close.index[-1]
    ranked = composite(scores, profile).loc[day].dropna().drop(exclude or [], errors="ignore")
    if ranked.empty:
        raise ValueError("Not enough price history loaded to score stocks (needs about a year)")
    sectors = panel.sector
    if sector:
        known = sorted(set(sectors.values()))
        match = [s for s in known if sector.lower() in s.lower()]
        if not match:
            raise ValueError(f"Unknown sector {sector!r}. Available: {', '.join(known)}")
        ranked = ranked[[s for s in ranked.index if sectors.get(s) in match]]
        chosen = list(ranked.sort_values(ascending=False, kind="stable").index[:count])
    else:
        chosen = pick(ranked, sectors, count)
    names = {r["symbol"]: r["name"] for r in rows("SELECT symbol, name FROM stocks")}
    estimated = {
        r["symbol"] for r in rows(
            "SELECT DISTINCT symbol FROM adjustments WHERE status IN ('estimated', 'review') "
            "AND ex_date > (SELECT max(date) FROM daily) - 400")
    }  # fmt: skip
    position = ranked.rank(ascending=False, method="first").astype(int)
    picks = []
    for symbol in chosen:
        m = {k: float(f.at[day, symbol]) for k, f in scores.metrics.items()}
        risks = _risks(m)
        if symbol in estimated:
            risks.append("Past-year returns rely on an estimated demerger or rights adjustment")
        picks.append(
            {
                "symbol": symbol,
                "name": names.get(symbol, symbol),
                "sector": sectors.get(symbol, "Not classified"),
                "rank": int(position[symbol]),
                "score": round(float(ranked[symbol]), 1),
                "factor_scores": {
                    f: round(float(scores.factors[f].at[day, symbol]), 0) for f in FACTORS
                },
                "metrics": {k: round(v, 4) for k, v in m.items() if not math.isnan(v)},
                "risks": risks,
            }
        )
    return {
        "as_of": f"{day:%Y-%m-%d}",
        "source": "NSE end-of-day prices, split and bonus adjusted",
        "is_live": False,
        "profile": profile,
        "weights": PROFILES[profile],
        "stocks_scored": len(ranked),
        "horizon": "weeks to months",
        "market_regime": market_regime(panel),
        "picks": picks,
        "not_considered": NOT_CONSIDERED,
        "disclaimer": DISCLAIMER,
    }
