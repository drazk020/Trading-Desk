"""
Data layer: pulls daily OHLCV and quotes from Yahoo Finance via yfinance.

Everything is cached with Streamlit so the app doesn't hammer the API on every
click. Swap this module out later (Polygon, Alpaca, a local DuckDB store, etc.)
without touching the rest of the app — the rest of the code only expects a
DataFrame with Open/High/Low/Close/Volume columns and a DatetimeIndex.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st
import yfinance as yf
from yfinance.data import YfData

import config
from terminal import net

OHLCV = ["Open", "High", "Low", "Close", "Volume"]


_SESSION = None


def _ticker(symbol: str) -> yf.Ticker:
    """yfinance Ticker on a shared HTTP session that trusts the OS certificate store."""
    global _SESSION
    if _SESSION is None:
        try:
            from curl_cffi import requests as curl_requests
            _SESSION = curl_requests.Session(impersonate="chrome", verify=net.ca_bundle())
        except Exception:
            _SESSION = False  # let yfinance use its default session
    return yf.Ticker(symbol, session=_SESSION) if _SESSION else yf.Ticker(symbol)


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=OHLCV)
    df = df[OHLCV].copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    df.index.name = "Date"
    return df.dropna(subset=["Close"])


@st.cache_data(ttl=300, show_spinner=False)
def get_history(ticker: str, period: str = "1y", interval: str = "1d") -> pd.DataFrame:
    """Daily OHLCV for one ticker (split/dividend-adjusted)."""
    raw = _ticker(ticker).history(period=period, interval=interval, auto_adjust=True)
    return _clean(raw)


_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"


def _live_quote(q: dict) -> dict | None:
    """One entry of Yahoo's quote response in the app's format."""
    # Use Yahoo's change, not regularMarketPreviousClose: for many non-US indices that
    # field lags a day and gives the wrong daily change.
    last, change = q.get("regularMarketPrice"), q.get("regularMarketChange")
    if not last or change is None or last == change:
        return None
    prev = last - change
    ts = pd.Timestamp(q.get("regularMarketTime") or 0, unit="s", tz="UTC")
    ohl = [q.get(f"regularMarket{k}") for k in ("Open", "DayHigh", "DayLow")]
    bar = None
    if all(ohl):  # zeros or missing: no session yet, so there's no bar to draw
        bar = dict(zip(OHLCV, [*ohl, last, q.get("regularMarketVolume") or 0]))
    return {
        "last": float(last),
        "prev": float(prev),
        "change": float(change),
        "pct": (last / prev - 1) * 100,
        "bar": bar,
        # The trading day on the exchange's own calendar, like the daily bars.
        "date": ts.tz_convert(q.get("exchangeTimezoneName") or "UTC")
                  .tz_localize(None).normalize(),
        "open": q.get("marketState") == "REGULAR",
    }


@st.cache_data(ttl=60, show_spinner=False)
def _daily_quotes(tickers: tuple[str, ...]) -> dict[str, dict]:
    """Slower fallback: quotes from daily bars, one request per ticker."""
    quotes: dict[str, dict] = {}
    for t in tickers:
        try:
            h = _clean(_ticker(t).history(period="5d", interval="1d"))
        except Exception:
            continue
        if len(h) < 2:
            continue
        last, prev = float(h["Close"].iloc[-1]), float(h["Close"].iloc[-2])
        quotes[t] = {"last": last, "prev": prev, "change": last - prev,
                     "pct": (last / prev - 1) * 100, "bar": h.iloc[-1].to_dict(),
                     "date": h.index[-1], "open": False}
    return quotes


@st.cache_data(ttl=max(config.LIVE_REFRESH_SECONDS - 1, 1), max_entries=50,
               show_spinner=False)
def get_quotes(tickers: tuple[str, ...]) -> tuple[dict[str, dict], pd.Timestamp | None]:
    """Live quotes for all tickers in one request, and when they were fetched.

    The time is None when Yahoo's live endpoint failed and the quotes come from
    daily bars instead.
    """
    tickers = tuple(dict.fromkeys(tickers))
    try:
        _ticker(tickers[0])  # make sure the shared session exists
        raw = YfData(session=_SESSION or None).get_raw_json(
            _QUOTE_URL, params={"symbols": ",".join(tickers), "formatted": "false"},
            timeout=10)
        found = {q["symbol"]: _live_quote(q) for q in raw["quoteResponse"]["result"]}
        quotes = {t: q for t, q in found.items() if q}
        if quotes:
            return quotes, pd.Timestamp.now()
    except Exception:
        pass
    return _daily_quotes(tickers), None


def with_live_bar(hist: pd.DataFrame, quote: dict | None) -> pd.DataFrame:
    """Daily history with its latest bar replaced (or extended) by the live quote."""
    if hist.empty or not quote or not quote["bar"] or quote["date"] < hist.index[-1]:
        return hist
    date, bar = quote["date"], dict(quote["bar"])
    if not bar["Volume"] and date in hist.index:  # Yahoo omits volume for some indices
        bar["Volume"] = hist.at[date, "Volume"]
    out = hist.copy()
    out.loc[date, OHLCV] = [float(bar[c]) for c in OHLCV]
    return out


@st.cache_data(ttl=3600, show_spinner=False)
def get_info(ticker: str) -> dict:
    """Yahoo's quote/profile dict for a ticker ({} if unavailable)."""
    try:
        return dict(_ticker(ticker).get_info() or {})
    except Exception:
        return {}


def get_name(ticker: str) -> str:
    """Company / index display name (falls back to the ticker)."""
    info = get_info(ticker)
    return info.get("shortName") or info.get("longName") or ticker


@st.cache_data(ttl=3600, show_spinner=False)
def get_yahoo_filings(ticker: str) -> list[dict]:
    """SEC filings as listed by Yahoo (fallback when EDGAR is unreachable)."""
    try:
        return list(_ticker(ticker).sec_filings or [])
    except Exception:
        return []
