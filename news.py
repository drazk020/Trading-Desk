"""
Market- and FX-moving headlines from public RSS/Atom feeds, grouped by region.

No API key needed. Edit FEEDS to add or remove sources (any RSS 2.0, RSS 1.0/RDF or
Atom feed URL works) and _TOPIC_WORDS to tune what counts as market-moving.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

import pandas as pd
import requests
import streamlit as st

HEADERS = {"User-Agent": "Mozilla/5.0 (quant-terminal news reader)"}

# Business, markets, FX and central-bank feeds. Every headline still has to pass the
# market-moving filter below unless its source is listed in ALWAYS_KEEP.
FEEDS: dict[str, dict[str, str]] = {
    "Global": {
        "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "Guardian Business": "https://www.theguardian.com/business/rss",
        "DW Business": "https://rss.dw.com/rdf/rss-en-bus",
        "CNBC World": "https://www.cnbc.com/id/100727362/device/rss/rss.html",
        "FXStreet": "https://www.fxstreet.com/rss/news",
        "Investing.com FX": "https://www.investing.com/rss/news_1.rss",
        "ECB": "https://www.ecb.europa.eu/rss/press.html",
    },
    "North America": {
        "CNBC Economy": "https://www.cnbc.com/id/20910258/device/rss/rss.html",
        "CNBC Finance": "https://www.cnbc.com/id/10000664/device/rss/rss.html",
        "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "Yahoo Finance": "https://finance.yahoo.com/news/rssindex",
        "NYT Business": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml",
        "NYT Economy": "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml",
        "CBC Business": "https://www.cbc.ca/webfeed/rss/rss-business",
        "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
    },
}

# Sources that are market-moving by definition: kept even without a keyword match.
ALWAYS_KEEP = {"Federal Reserve": "Central banks", "ECB": "Central banks",
               "FXStreet": "FX", "Investing.com FX": "FX"}

# Topic -> keyword patterns (case-insensitive, whole words). A headline is kept if its
# title or summary matches at least one topic.
_TOPIC_WORDS: dict[str, list[str]] = {
    "Central banks": [
        r"federal reserve", r"fomc", r"powell", r"ecb", r"lagarde",
        r"bank of (england|japan|canada|korea)", r"boe", r"boj", r"boc", r"pboc", r"snb",
        r"rba", r"rbnz", r"central banks?", r"rate (cut|hike|decision)s?",
        r"interest rates?", r"monetary policy", r"quantitative (easing|tightening)",
        r"policy rate", r"basis points?",
    ],
    "FX": [
        r"forex", r"fx", r"currenc(y|ies)", r"(the|us|u\.s\.) dollar", r"dollar index",
        r"greenback", r"yen", r"euro", r"sterling", r"loonie", r"peso", r"yuan",
        r"renminbi", r"swiss franc", r"dxy", r"exchange rates?", r"devaluation",
        r"currency intervention",
    ],
    "Macro data": [
        r"inflation", r"cpi", r"pce", r"ppi", r"gdp", r"payrolls?", r"jobs report",
        r"unemployment", r"jobless claims", r"retail sales", r"pmi", r"ism",
        r"recession", r"consumer prices", r"wage growth", r"housing starts",
        r"economic (data|growth|outlook)", r"economy", r"stagflation", r"soft landing",
    ],
    "Rates & bonds": [
        r"treasur(y|ies)", r"bonds?", r"yields?", r"gilts?", r"bunds?", r"jgbs?",
        r"credit rating", r"debt ceiling", r"credit spreads?",
    ],
    "Trade & fiscal": [
        r"tariffs?", r"trade (war|deal|deficit|talks)", r"sanctions?", r"export controls?",
        r"(federal|government|national) budget", r"fiscal", r"stimulus", r"government shutdown", r"deficit", r"tax (cut|hike)s?",
    ],
    "Commodities": [
        r"oil", r"crude", r"brent", r"wti", r"opec\+?", r"natural gas", r"lng", r"gold",
        r"silver", r"copper", r"commodit(y|ies)", r"wheat",
    ],
    "Equities": [
        r"stocks?", r"shares", r"equit(y|ies)", r"s&p( 500)?", r"nasdaq", r"dow",
        r"wall street", r"earnings", r"profit warning", r"guidance", r"ipo",
        r"sell-?off", r"rally", r"futures", r"nikkei", r"ftse", r"dax", r"tsx",
        r"hang seng", r"market (crash|rout|turmoil)", r"bear market", r"bull market",
    ],
}
# Words that mark a headline as likely high impact for prices.
_HIGH_IMPACT = [
    r"fomc", r"rate (cut|hike|decision)s?", r"emergency", r"cpi", r"payrolls?",
    r"jobs report", r"gdp", r"intervention", r"tariffs?", r"default", r"downgrade[sd]?",
    r"surges?", r"plunges?", r"slumps?", r"soars?", r"tumbles?", r"crash", r"rout",
    r"record (high|low)", r"opec\+?", r"surprise", r"unexpected(ly)?",
]

TOPICS = list(_TOPIC_WORDS)


def _compile(words: list[str]) -> re.Pattern:
    return re.compile(r"(?<![\w/-])(?:" + "|".join(words) + r")(?![\w/-])", re.IGNORECASE)


_TOPIC_RE = {t: _compile(w) for t, w in _TOPIC_WORDS.items()}
# Case-sensitive patterns: "Fed" (not "fed into") and currency pairs like EUR/USD.
_FED_RE = re.compile(r"\bFed\b")
_PAIR_RE = re.compile(r"\b[A-Z]{3}/[A-Z]{3}\b")
_HIGH_RE = _compile(_HIGH_IMPACT)


def classify(title: str, summary: str, source: str) -> tuple[list[str], bool]:
    """Market topics a headline touches, and whether it looks high impact."""
    text = f"{title} {summary}"
    topics = [t for t, rx in _TOPIC_RE.items() if rx.search(text)]
    if "FX" not in topics and _PAIR_RE.search(text):
        topics.append("FX")
    if "Central banks" not in topics and _FED_RE.search(text):
        topics.append("Central banks")
    if source in ALWAYS_KEEP and ALWAYS_KEEP[source] not in topics:
        topics.insert(0, ALWAYS_KEEP[source])
    # Strong signal: a high-impact word in the headline itself, alongside a market topic.
    high = bool(topics) and bool(_HIGH_RE.search(title))
    return [t for t in TOPICS if t in topics], high

_TAG = re.compile(r"<[^>]+>")
COLUMNS = ["Published", "Region", "Source", "Title", "Summary", "Link", "Topics", "High impact"]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]  # strip XML namespace


def _child_text(el: ET.Element, *names: str) -> str:
    for child in el:
        if _local(child.tag) in names:
            if _local(child.tag) == "link" and child.get("href"):  # Atom
                return child.get("href", "")
            return (child.text or "").strip()
    return ""


def _parse_date(text: str) -> pd.Timestamp | None:
    if not text:
        return None
    try:
        ts = pd.Timestamp(parsedate_to_datetime(text))  # RSS: RFC 822
    except (TypeError, ValueError):
        try:
            ts = pd.Timestamp(text)  # Atom / Dublin Core: ISO 8601
        except ValueError:
            return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def _clean(text: str, limit: int = 280) -> str:
    text = html.unescape(_TAG.sub(" ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def parse_feed(xml_text: str, source: str, region: str) -> list[dict]:
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    items = [el for el in root.iter() if _local(el.tag) in ("item", "entry")]
    out = []
    for it in items:
        title = _clean(_child_text(it, "title"), 300)
        if not title:
            continue
        out.append({
            "Published": _parse_date(_child_text(it, "pubDate", "published", "updated", "date")),
            "Region": region,
            "Source": source,
            "Title": title,
            "Summary": _clean(_child_text(it, "description", "summary", "content")),
            "Link": _child_text(it, "link", "guid"),
        })
    return out


def _fetch(args: tuple[str, str, str]) -> tuple[str, list[dict] | None]:
    region, source, url = args
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        return source, parse_feed(r.content, source, region)
    except Exception:
        return source, None


@st.cache_data(ttl=300, show_spinner=False)
def get_headlines() -> tuple[pd.DataFrame, list[str]]:
    """Market-moving headlines, newest first, plus the names of feeds that failed.

    Headlines that match no market topic are dropped. Cached 5 min.
    """
    jobs = [(region, src, url) for region, feeds in FEEDS.items() for src, url in feeds.items()]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_fetch, jobs))
    rows = []
    for _, items in results:
        for row in items or []:
            topics, high = classify(row["Title"], row["Summary"], row["Source"])
            if topics:
                rows.append({**row, "Topics": topics, "High impact": high})
    failed = [src for src, items in results if items is None]
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return df, failed
    df["Published"] = pd.to_datetime(df["Published"], utc=True)
    df = (df.sort_values("Published", ascending=False, na_position="last")
            .drop_duplicates(subset=["Title"])
            .reset_index(drop=True))
    return df, failed
