"""
Macro data from FRED (Federal Reserve Bank of St. Louis).

Set FRED_API_KEY in .streamlit/secrets.toml (free key:
https://fred.stlouisfed.org/docs/api/api_key.html). The key unlocks FRED's official API,
which is fast and reliable, plus full-catalog search. Without a key the app falls back
to FRED's public CSV download, which often doesn't respond to scripts.
"""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
import streamlit as st

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
API_URL = "https://api.stlouisfed.org/fred"
HEADERS = {"User-Agent": "quant-terminal/1.0"}
HISTORY_YEARS = 15

# Transform applied for the headline number:
#   level -> value as published, yoy -> % change vs. one year earlier,
#   diff  -> change from the prior observation (e.g. monthly payroll gains).
# (id, name, category, transform, unit shown after transform)
CATALOG: list[tuple[str, str, str, str, str]] = [
    # Growth & activity
    ("A191RL1Q225SBEA", "Real GDP growth (q/q annualized)", "Growth", "level", "%"),
    ("GDPC1", "Real GDP", "Growth", "yoy", "% y/y"),
    ("INDPRO", "Industrial production", "Growth", "yoy", "% y/y"),
    ("RSAFS", "Retail sales", "Growth", "yoy", "% y/y"),
    ("TCU", "Capacity utilization", "Growth", "level", "%"),
    ("SAHMREALTIME", "Sahm rule recession indicator", "Growth", "level", "pts"),
    # Inflation
    ("CPIAUCSL", "CPI", "Inflation", "yoy", "% y/y"),
    ("CPILFESL", "Core CPI", "Inflation", "yoy", "% y/y"),
    ("PCEPI", "PCE price index", "Inflation", "yoy", "% y/y"),
    ("PCEPILFE", "Core PCE", "Inflation", "yoy", "% y/y"),
    ("PPIFIS", "PPI final demand", "Inflation", "yoy", "% y/y"),
    ("T5YIE", "5-yr breakeven inflation", "Inflation", "level", "%"),
    ("MICH", "UMich 1-yr inflation expectations", "Inflation", "level", "%"),
    # Labor
    ("UNRATE", "Unemployment rate", "Labor", "level", "%"),
    ("PAYEMS", "Nonfarm payrolls (monthly change)", "Labor", "diff", "k"),
    ("ICSA", "Initial jobless claims", "Labor", "level", ""),
    ("CCSA", "Continuing claims", "Labor", "level", ""),
    ("CIVPART", "Labor force participation", "Labor", "level", "%"),
    ("JTSJOL", "Job openings (JOLTS)", "Labor", "level", "k"),
    ("CES0500000003", "Average hourly earnings", "Labor", "yoy", "% y/y"),
    # Rates & curve
    ("DFF", "Fed funds effective rate", "Rates", "level", "%"),
    ("DGS3MO", "3-month Treasury", "Rates", "level", "%"),
    ("DGS2", "2-yr Treasury", "Rates", "level", "%"),
    ("DGS10", "10-yr Treasury", "Rates", "level", "%"),
    ("DGS30", "30-yr Treasury", "Rates", "level", "%"),
    ("T10Y2Y", "10y-2y spread", "Rates", "level", "%"),
    ("T10Y3M", "10y-3m spread", "Rates", "level", "%"),
    ("DFII10", "10-yr real yield (TIPS)", "Rates", "level", "%"),
    ("MORTGAGE30US", "30-yr mortgage rate", "Rates", "level", "%"),
    # Money, credit & financial conditions
    ("M2SL", "M2 money supply", "Money & credit", "yoy", "% y/y"),
    ("WALCL", "Fed balance sheet", "Money & credit", "level", "$M"),
    ("BAMLH0A0HYM2", "High-yield credit spread", "Money & credit", "level", "%"),
    ("BAMLC0A0CM", "Investment-grade credit spread", "Money & credit", "level", "%"),
    ("NFCI", "Chicago Fed financial conditions", "Money & credit", "level", ""),
    ("VIXCLS", "VIX", "Money & credit", "level", ""),
    # Housing
    ("HOUST", "Housing starts", "Housing", "level", "k"),
    ("PERMIT", "Building permits", "Housing", "level", "k"),
    ("EXHOSLUSM495S", "Existing home sales", "Housing", "level", ""),
    ("CSUSHPINSA", "Case-Shiller home prices", "Housing", "yoy", "% y/y"),
    # Consumer
    ("UMCSENT", "UMich consumer sentiment", "Consumer", "level", ""),
    ("PSAVERT", "Personal saving rate", "Consumer", "level", "%"),
    ("PCEC96", "Real personal consumption", "Consumer", "yoy", "% y/y"),
    # Commodities & FX
    ("DCOILWTICO", "WTI crude oil", "Commodities & FX", "level", "$"),
    ("DTWEXBGS", "Trade-weighted dollar", "Commodities & FX", "level", ""),
    ("DEXCAUS", "USD/CAD", "Commodities & FX", "level", ""),
    ("DEXMXUS", "USD/MXN", "Commodities & FX", "level", ""),
]
CATEGORIES = list(dict.fromkeys(c for _, _, c, _, _ in CATALOG))
RECESSION_SERIES = "USREC"


def _parse_csv(text: str, series_id: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text))
    date_col = df.columns[0]  # "observation_date" (current) or "DATE" (older)
    val_col = series_id if series_id in df.columns else df.columns[1]
    s = pd.to_numeric(df[val_col], errors="coerce")  # FRED marks gaps with "."
    s.index = pd.to_datetime(df[date_col])
    s.name = series_id
    return s.dropna()


class FredUnavailable(Exception):
    """FRED couldn't be reached. str(e) is "no-key" or "unreachable"."""


def _parse_api(payload: dict, series_id: str) -> pd.Series:
    obs = payload.get("observations", [])
    s = pd.Series(pd.to_numeric([o["value"] for o in obs], errors="coerce"),
                  index=pd.to_datetime([o["date"] for o in obs]), name=series_id)
    return s.dropna()


def _download(series_id: str, api_key: str | None = None,
              years: int = HISTORY_YEARS) -> pd.Series:
    """Observations for one FRED series (empty Series if it can't be fetched).

    Uses the official API when a key is available. The keyless CSV download is a
    fallback only: FRED often leaves scripted requests to it hanging, so it gets a short
    timeout.
    """
    start = (pd.Timestamp.today() - pd.DateOffset(years=years)).strftime("%Y-%m-%d")
    try:
        if api_key:
            r = requests.get(f"{API_URL}/series/observations", headers=HEADERS, timeout=20,
                             params={"series_id": series_id, "api_key": api_key,
                                     "file_type": "json", "observation_start": start})
            r.raise_for_status()
            return _parse_api(r.json(), series_id)
        r = requests.get(CSV_URL, params={"id": series_id, "cosd": start},
                         headers=HEADERS, timeout=(5, 10))
        r.raise_for_status()
        return _parse_csv(r.text, series_id)
    except Exception:
        return pd.Series(dtype=float, name=series_id)


@st.cache_data(ttl=3600, show_spinner=False)
def get_series(series_id: str, api_key: str | None = None) -> pd.Series:
    return _download(series_id, api_key)


@st.cache_data(ttl=3600, show_spinner=False)
def get_many(series_ids: tuple[str, ...], api_key: str | None = None) -> dict[str, pd.Series]:
    """Fetch several series in parallel. Cached for an hour as one batch.

    One series is tried first so that when FRED is unreachable the page fails fast
    instead of waiting on every request.
    """
    if not series_ids:
        return {}
    first = _download(series_ids[0], api_key)
    if first.empty:
        # Raising (instead of returning empties) keeps the failure out of the cache,
        # so the next visit or Refresh tries again.
        raise FredUnavailable("no-key" if not api_key else "unreachable")
    # FRED's API allows 120 requests a minute; 6 workers stays well inside that.
    with ThreadPoolExecutor(max_workers=6) as pool:
        rest = pool.map(lambda sid: _download(sid, api_key), series_ids[1:])
        return {series_ids[0]: first, **dict(zip(series_ids[1:], rest))}


def transform(s: pd.Series, how: str) -> pd.Series:
    if s.empty or how == "level":
        return s
    if how == "diff":
        return s.diff().dropna()
    if how == "yoy":
        # Compare each observation with the value one year earlier (works for any frequency).
        prior = s.copy()
        prior.index = prior.index + pd.DateOffset(years=1)
        aligned = pd.merge_asof(s.rename("now").to_frame(), prior.rename("then").to_frame(),
                                left_index=True, right_index=True,
                                tolerance=pd.Timedelta(days=10))
        return ((aligned["now"] / aligned["then"] - 1) * 100).dropna()
    raise ValueError(how)


def infer_freq(s: pd.Series) -> str:
    if len(s) < 3:
        return "—"
    days = s.index.to_series().diff().dt.days.median()
    if days <= 1.5:
        return "Daily"
    if days <= 8:
        return "Weekly"
    if days <= 35:
        return "Monthly"
    if days <= 100:
        return "Quarterly"
    return "Annual"


def summary_table(catalog: list[tuple[str, str, str, str, str]],
                  data: dict[str, pd.Series], spark_points: int = 36) -> pd.DataFrame:
    """One row per indicator: latest value, prior, change, date, frequency, sparkline."""
    rows = []
    for sid, name, cat, how, unit in catalog:
        s = transform(data.get(sid, pd.Series(dtype=float)), how)
        if s.empty:
            rows.append({"Category": cat, "Indicator": name, "Latest": None, "Prior": None,
                         "Change": None, "Unit": unit, "As of": None, "Freq": "—",
                         "Trend": [], "Series": sid})
            continue
        latest = float(s.iloc[-1])
        prior = float(s.iloc[-2]) if len(s) > 1 else None
        rows.append({
            "Category": cat, "Indicator": name, "Latest": latest, "Prior": prior,
            "Change": latest - prior if prior is not None else None, "Unit": unit,
            "As of": s.index[-1].date(), "Freq": infer_freq(s),
            "Trend": s.iloc[-spark_points:].round(4).tolist(), "Series": sid,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Optional: full FRED catalog search (needs a free API key)
# ---------------------------------------------------------------------------
def get_api_key(secrets) -> str | None:
    import os
    try:
        if secrets is not None and "FRED_API_KEY" in secrets:
            return secrets["FRED_API_KEY"]
    except Exception:
        pass
    return os.environ.get("FRED_API_KEY")


@st.cache_data(ttl=3600, show_spinner=False)
def search(text: str, api_key: str, limit: int = 25) -> pd.DataFrame:
    r = requests.get(f"{API_URL}/series/search", headers=HEADERS, timeout=20, params={
        "search_text": text, "api_key": api_key, "file_type": "json", "limit": limit,
        "order_by": "popularity", "sort_order": "desc",
    })
    r.raise_for_status()
    items = r.json().get("seriess", [])
    if not items:
        return pd.DataFrame(columns=["Series", "Title", "Freq", "Units", "Updated"])
    df = pd.DataFrame(items)
    return pd.DataFrame({
        "Series": df["id"], "Title": df["title"], "Freq": df["frequency_short"],
        "Units": df["units_short"], "Updated": df["last_updated"].str[:10],
    })
