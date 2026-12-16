"""
Technical indicators and chart transforms used by the terminal chart.

All functions take a daily OHLCV DataFrame (Open/High/Low/Close/Volume, DatetimeIndex)
and return Series/DataFrames aligned to its index.
"""
from __future__ import annotations

import pandas as pd

FIB_RATIOS = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def bollinger(s: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = s.rolling(n).mean()
    sd = s.rolling(n).std()
    return pd.DataFrame({"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd})


def anchored_vwap(df: pd.DataFrame) -> pd.Series:
    """VWAP anchored at the first bar of the loaded period (typical price × volume)."""
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    vol = df["Volume"].fillna(0)
    cum_vol = vol.cumsum().replace(0, pd.NA)
    return (tp * vol).cumsum() / cum_vol


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    d = s.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = gain / loss
    return 100 - 100 / (1 + rs)


def macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(s, fast) - ema(s, slow)
    sig = ema(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def heikin_ashi(df: pd.DataFrame) -> pd.DataFrame:
    ha = pd.DataFrame(index=df.index)
    ha["Close"] = (df["Open"] + df["High"] + df["Low"] + df["Close"]) / 4
    opens = [(df["Open"].iloc[0] + df["Close"].iloc[0]) / 2]
    for c in ha["Close"].iloc[:-1]:
        opens.append((opens[-1] + c) / 2)
    ha["Open"] = opens
    ha["High"] = pd.concat([df["High"], ha["Open"], ha["Close"]], axis=1).max(axis=1)
    ha["Low"] = pd.concat([df["Low"], ha["Open"], ha["Close"]], axis=1).min(axis=1)
    ha["Volume"] = df["Volume"]
    return ha[["Open", "High", "Low", "Close", "Volume"]]


def fib_levels(df: pd.DataFrame) -> list[tuple[float, float]]:
    """Retracement levels between the period's high and low, oriented by which came last.

    Returns (ratio, price) pairs. If the high came after the low (uptrend), 0% sits at the
    high and 100% at the low; otherwise the other way round.
    """
    hi, lo = df["High"].max(), df["Low"].min()
    up = df["High"].idxmax() >= df["Low"].idxmin()
    top, bottom = (hi, lo) if up else (lo, hi)
    return [(r, top - (top - bottom) * r) for r in FIB_RATIOS]


def parse_levels(text: str) -> list[float]:
    """'4500, 4620.5 4700' -> [4500.0, 4620.5, 4700.0]; ignores junk."""
    out = []
    for tok in text.replace(",", " ").split():
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out
