import numpy as np
import pandas as pd
import pytest

from app.algos.backtest import simulate, stats
from app.algos.factors import Panel, score
from app.algos.recommend import PROFILES, composite, pick
from app.market import indicators as ind


@pytest.fixture(scope="module")
def panel() -> Panel:
    rng = np.random.default_rng(7)
    days = pd.bdate_range("2022-01-03", periods=620)
    names = [f"S{i:02d}" for i in range(30)]
    steps = rng.normal(0.0004, 0.018, (len(days), len(names)))
    close = pd.DataFrame(100 * np.exp(steps.cumsum(axis=0)), days, names)
    close.iloc[400:, 3] = np.nan  # delisted
    open_ = close.shift(1).fillna(100) * (1 + rng.normal(0, 0.003, close.shape))
    volume = pd.DataFrame(rng.uniform(1e5, 1e6, close.shape), days, names).where(close.notna())
    delivery = pd.DataFrame(rng.uniform(20, 80, close.shape), days, names).where(close.notna())
    index = pd.DataFrame({"Nifty 50": close.mean(axis=1), "Nifty 500": close.mean(axis=1)})
    return Panel(close, open_.where(close.notna()), volume, volume * close / 1e7, delivery,
                 close.notna(), index, {n: "A" if i < 15 else "B" for i, n in enumerate(names)})  # fmt: skip


def test_rsi_extremes_and_known_value():
    up = pd.DataFrame({"x": np.arange(1.0, 40)})
    assert ind.rsi(up)["x"].iloc[-1] == 100
    assert ind.rsi(-up + 100)["x"].iloc[-1] == 0
    seesaw = pd.DataFrame({"x": [100 + (i % 2) for i in range(400)]}, dtype=float)
    assert ind.rsi(seesaw)["x"].iloc[-1] == pytest.approx(50, abs=2)


def test_drawdown():
    c = pd.DataFrame({"x": [100.0, 120, 60, 90]})
    assert list(ind.drawdown(c)["x"]) == pytest.approx([0, 0, -0.5, -0.25])


def test_future_data_never_changes_past_scores(panel):
    day = panel.close.index[450]
    full, cut = score(panel), score(panel.until(day))
    for profile in PROFILES:
        a = composite(full, profile).loc[day]
        b = composite(cut, profile).loc[day]
        assert a.notna().sum() > 20
        pd.testing.assert_series_equal(a, b)


def test_delisted_stock_leaves_universe_but_was_in_it(panel):
    universe = score(panel).universe["S03"]
    assert universe.iloc[399] and not universe.iloc[400:].any()


def test_sector_cap():
    ranked = pd.Series({f"T{i}": 100 - i for i in range(10)} | {"BANK": 1.0})
    sector = {f"T{i}": "Tech" for i in range(10)} | {"BANK": "Banks"}
    assert pick(ranked, sector, 5) == ["T0", "T1", "BANK"]


def test_simulation_trades_at_next_open_and_charges_costs():
    days = pd.bdate_range("2024-01-29", "2024-03-04")
    close = pd.DataFrame({"A": 100.0, "B": 50.0}, index=days)
    first_trade = days[days > "2024-01-31"][0]
    close.loc[first_trade:, "A"] = 110.0
    opens = close.copy()
    opens.loc[first_trade, "A"] = 105.0
    f = pd.DataFrame(1.0, days, close.columns)
    p = Panel(close, opens, f, f, f, f.astype(bool), f, {})
    total = pd.DataFrame({"A": 2.0, "B": 1.0}, index=days)
    nav, log = simulate(p, total, count=1, cost=0.01)
    assert nav.index[0] == first_trade
    # Bought at the 105 open, not the earlier 100 close, less 1% cost.
    assert nav.iloc[0] == pytest.approx(0.99 * 110 / 105)
    assert log[0]["holdings"] == ["A"] and log[1]["traded"] == pytest.approx(0)
    assert nav.iloc[-1] == pytest.approx(nav.iloc[0])


def test_stats():
    days = pd.date_range("2023-01-01", "2024-01-01", freq="D")
    s = stats(pd.Series(np.linspace(1, 1.2, len(days)), days))
    assert s["annual_return"] == pytest.approx(0.2, abs=0.001)
    assert s["max_drawdown"] == 0
