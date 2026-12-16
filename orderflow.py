"""
Order flow (estimated).

True order flow — buy vs. sell aggressor volume, footprint charts, DOM — needs
tick-level trade data with bid/ask flags, which free daily feeds don't provide.

Until you plug in a tick data source, this module ESTIMATES each bar's
buy-minus-sell volume ("delta") from OHLCV using the close-location value:
  * close at the high of the bar  -> treat all volume as buying  (+Volume)
  * close at the low of the bar   -> treat all volume as selling (-Volume)
  * close mid-range               -> roughly balanced (~0)

Cumulative delta is the running sum. Divergences between price and cumulative
delta (price making new highs while cum. delta falls) are the classic signal
traders look for. Treat it as a proxy, not real tape data.

To upgrade later: write a function with the same output columns
(delta, cum_delta) built from real trade prints, and swap it in app.py.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def estimate_delta(df: pd.DataFrame) -> pd.DataFrame:
    rng = (df["High"] - df["Low"]).replace(0, np.nan)
    clv = ((df["Close"] - df["Low"]) - (df["High"] - df["Close"])) / rng
    clv = clv.fillna(0.0)
    delta = clv * df["Volume"]
    return pd.DataFrame(
        {
            "delta": delta,
            "cum_delta": delta.cumsum(),
            "buy_vol": df["Volume"] * (1 + clv) / 2,
            "sell_vol": df["Volume"] * (1 - clv) / 2,
        },
        index=df.index,
    )


def price_profile(df: pd.DataFrame, flow: pd.DataFrame, bins: int = 48) -> pd.DataFrame:
    """Estimated buy and sell volume at each price level.

    Each bar's buy/sell volume is spread evenly across the price range it traded
    (Low to High), then summed into ``bins`` equal price buckets. Returns one row
    per bucket: price (bucket mid), width, buy, sell, delta, total.
    """
    lo, hi = float(df["Low"].min()), float(df["High"].max())
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return pd.DataFrame(columns=["price", "width", "buy", "sell", "delta", "total"])
    edges = np.linspace(lo, hi, bins + 1)
    low = df["Low"].to_numpy(float)[:, None]
    high = df["High"].to_numpy(float)[:, None]
    # Overlap of each bar's range with each bucket, as a share of the bar's range.
    overlap = np.clip(np.minimum(high, edges[1:]) - np.maximum(low, edges[:-1]), 0, None)
    rng = (high - low)[:, 0]
    weights = np.divide(overlap, rng[:, None], out=np.zeros_like(overlap),
                        where=rng[:, None] > 0)
    # Bars with no range (High == Low) go entirely into their close's bucket.
    flat = rng <= 0
    if flat.any():
        idx = np.clip(np.searchsorted(edges, df["Close"].to_numpy(float)[flat]) - 1,
                      0, bins - 1)
        weights[np.flatnonzero(flat), idx] = 1.0
    buy = np.nan_to_num(flow["buy_vol"].to_numpy(float)) @ weights
    sell = np.nan_to_num(flow["sell_vol"].to_numpy(float)) @ weights
    return pd.DataFrame({
        "price": (edges[:-1] + edges[1:]) / 2,
        "width": np.diff(edges),
        "buy": buy,
        "sell": sell,
        "delta": buy - sell,
        "total": buy + sell,
    })
