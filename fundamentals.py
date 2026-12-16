"""
Key statistics (price, EV, P/E, beta, 52-week range...) and recent SEC filings.

Stats come from Yahoo Finance via yfinance. Filings come from SEC EDGAR
(https://www.sec.gov/edgar), with Yahoo's filing list as a fallback.
"""
from __future__ import annotations

import math

import pandas as pd
import requests
import streamlit as st

from terminal import data

EDGAR_TICKERS = "https://www.sec.gov/files/company_tickers.json"
EDGAR_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
EDGAR_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
EDGAR_BROWSE = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
                "&CIK={cik}&type=&dateb=&owner=include&count=40")

# Forms worth seeing first; everything else shows under "All forms".
KEY_FORMS = {
    "10-K": "Annual report", "10-Q": "Quarterly report", "8-K": "Current report",
    "20-F": "Annual report (foreign issuer)", "6-K": "Current report (foreign issuer)",
    "40-F": "Annual report (Canadian issuer)", "S-1": "Registration statement",
    "F-1": "Registration statement (foreign)", "424B4": "Prospectus",
    "DEF 14A": "Proxy statement", "10-K/A": "Annual report (amended)",
    "10-Q/A": "Quarterly report (amended)", "8-K/A": "Current report (amended)",
    "SC 13D": "Activist stake (>5%)", "SC 13G": "Passive stake (>5%)",
    "SC 13D/A": "Activist stake (amended)", "SC 13G/A": "Passive stake (amended)",
    "4": "Insider transaction", "13F-HR": "Institutional holdings",
}
FILING_COLUMNS = ["Date", "Form", "Description", "Link"]


# ---------------------------------------------------------------------------
# Key statistics
# ---------------------------------------------------------------------------
def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _money(v: float | None) -> str:
    if v is None:
        return "—"
    for div, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(v) >= div:
            return f"${v / div:,.2f}{suffix}"
    return f"${v:,.0f}"


def _ratio(v: float | None, suffix: str = "x") -> str:
    return "—" if v is None or v <= 0 else f"{v:,.1f}{suffix}"


def key_stats(info: dict, hist: pd.DataFrame) -> list[tuple[str, str, str | None]]:
    """(label, value, footnote) for the stats row. Missing values show as "—"."""
    price = float(hist["Close"].iloc[-1]) if not hist.empty else _num(
        info.get("regularMarketPrice") or info.get("currentPrice"))

    # 52-week range: Yahoo's numbers, else computed from a year of daily bars.
    lo, hi = _num(info.get("fiftyTwoWeekLow")), _num(info.get("fiftyTwoWeekHigh"))
    if lo is None or hi is None:
        year = hist[hist.index >= hist.index[-1] - pd.DateOffset(years=1)] if not hist.empty \
            else hist
        if not year.empty:
            lo, hi = float(year["Low"].min()), float(year["High"].max())

    div = _num(info.get("dividendYield"))  # already in percent (yfinance >= 0.2.54)
    div_txt = "—" if not div else f"{div:.2f}%"

    return [
        ("Price", f"{price:,.2f}" if price is not None else "—",
         info.get("currency")),
        ("Market cap", _money(_num(info.get("marketCap"))), None),
        ("Enterprise value", _money(_num(info.get("enterpriseValue"))), None),
        ("P/E (TTM)", _ratio(_num(info.get("trailingPE"))), None),
        ("Forward P/E", _ratio(_num(info.get("forwardPE"))), None),
        ("EV/EBITDA", _ratio(_num(info.get("enterpriseToEbitda"))), None),
        ("Beta", f"{b:.2f}" if (b := _num(info.get("beta"))) is not None else "—", "5Y monthly"),
        ("52W low", f"{lo:,.2f}" if lo is not None else "—",
         f"{(price / lo - 1) * 100:+.1f}% from low" if lo and price else None),
        ("52W high", f"{hi:,.2f}" if hi is not None else "—",
         f"{(price / hi - 1) * 100:+.1f}% from high" if hi and price else None),
        ("Dividend yield", div_txt, None),
    ]


# ---------------------------------------------------------------------------
# SEC filings
# ---------------------------------------------------------------------------
def _sec_get(url: str, user_agent: str) -> requests.Response:
    r = requests.get(url, headers={"User-Agent": user_agent,
                                   "Accept-Encoding": "gzip, deflate"}, timeout=20)
    r.raise_for_status()
    return r


@st.cache_data(ttl=86400, show_spinner=False)
def _cik_map(user_agent: str) -> dict[str, int]:
    raw = _sec_get(EDGAR_TICKERS, user_agent).json()
    return {row["ticker"].upper(): int(row["cik_str"]) for row in raw.values()}


def cik_for(ticker: str, user_agent: str) -> int | None:
    try:
        return _cik_map(user_agent).get(ticker.upper().replace(".", "-"))
    except Exception:
        return None


@st.cache_data(ttl=1800, show_spinner=False)
def _edgar_filings(cik: int, user_agent: str, limit: int) -> pd.DataFrame:
    recent = _sec_get(EDGAR_SUBMISSIONS.format(cik=cik), user_agent).json()["filings"]["recent"]
    df = pd.DataFrame({
        "Date": pd.to_datetime(recent["filingDate"]),
        "Form": recent["form"],
        "acc": recent["accessionNumber"],
        "doc": recent["primaryDocument"],
        "desc": recent.get("primaryDocDescription", [""] * len(recent["form"])),
    }).head(limit)

    def link(r):
        acc = r["acc"].replace("-", "")
        doc = r["doc"] or f"{r['acc']}-index.htm"
        return EDGAR_ARCHIVE.format(cik=cik, acc=acc, doc=doc)

    df["Link"] = df.apply(link, axis=1)
    df["Description"] = [KEY_FORMS.get(f) or (d or "").strip() or f
                         for f, d in zip(df["Form"], df["desc"])]
    return df[FILING_COLUMNS]


def _yahoo_filings(ticker: str, limit: int) -> pd.DataFrame:
    rows = [{"Date": pd.to_datetime(f.get("date")), "Form": f.get("type", ""),
             "Description": f.get("title") or KEY_FORMS.get(f.get("type", ""), ""),
             "Link": f.get("edgarUrl", "")}
            for f in data.get_yahoo_filings(ticker)[:limit]]
    return pd.DataFrame(rows, columns=FILING_COLUMNS)


def recent_filings(ticker: str, user_agent: str, limit: int = 200
                   ) -> tuple[pd.DataFrame, str | None, str]:
    """(filings newest first, EDGAR company page or None, source name)."""
    cik = cik_for(ticker, user_agent)
    if cik is not None:
        try:
            return (_edgar_filings(cik, user_agent, limit), EDGAR_BROWSE.format(cik=cik),
                    "SEC EDGAR")
        except Exception:
            pass
    return _yahoo_filings(ticker, limit), None, "Yahoo Finance"
