"""Indicators over date-by-symbol frames. Every value at row t uses rows <= t only."""

import numpy as np
import pandas as pd

YEAR = 252


def returns(close: pd.DataFrame) -> pd.DataFrame:
    return close.pct_change(fill_method=None)


def volatility(close: pd.DataFrame, window: int = 126) -> pd.DataFrame:
    return returns(close).rolling(window, min_periods=window * 3 // 4).std() * np.sqrt(YEAR)


def sma(close: pd.DataFrame, window: int) -> pd.DataFrame:
    return close.rolling(window, min_periods=window * 9 // 10).mean()


def rsi(close: pd.DataFrame, window: int = 14) -> pd.DataFrame:
    """Wilder's RSI."""
    change = close.diff()
    smooth = {"alpha": 1 / window, "min_periods": window, "adjust": False}
    gain = change.clip(lower=0).ewm(**smooth).mean()
    loss = (-change.clip(upper=0)).ewm(**smooth).mean()
    return 100 * gain / (gain + loss)


def drawdown(close: pd.DataFrame, window: int = YEAR) -> pd.DataFrame:
    """Fall from the highest close in the window (0 to -1)."""
    return close / close.rolling(window, min_periods=1).max() - 1


def max_drawdown(close: pd.DataFrame, window: int = YEAR) -> pd.DataFrame:
    return drawdown(close, window).rolling(window, min_periods=window // 2).min()
