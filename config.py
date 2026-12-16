"""
Terminal configuration — edit this file to match your portfolio.
"""

# Your holdings: ticker -> number of shares.
# Shares are used to show position value and the portfolio's daily P&L.
# These are placeholders — replace them with your actual positions.
PORTFOLIO = {
    "AAPL": 10,
    "MSFT": 5,
    "NVDA": 8,
    "TSM": 12,
}

# Indices shown at the top of the right-hand watchlist (Yahoo Finance symbols).
INDICES = {
    "S&P 500": "^GSPC",
    "Nasdaq": "^IXIC",
    "Dow": "^DJI",
}

# Major international indices, shown in their own watchlist section.
INTL_INDICES = {
    "FTSE 100": "^FTSE",
    "DAX": "^GDAXI",
    "CAC 40": "^FCHI",
    "Euro Stoxx 50": "^STOXX50E",
    "Nikkei 225": "^N225",
    "Hang Seng": "^HSI",
    "Shanghai": "000001.SS",
    "KOSPI": "^KS11",
    "Nifty 50": "^NSEI",
    "ASX 200": "^AXJO",
    "TSX": "^GSPTSE",
    "Ibovespa": "^BVSP",
}

# Chart lookback choices and the default selection.
PERIODS = ["1mo", "3mo", "6mo", "1y", "2y", "5y"]
DEFAULT_PERIOD = "6mo"

# Live mode: seconds between updates of the watchlist, prices and chart. Each update is
# one small Yahoo request covering every symbol.
LIVE_REFRESH_SECONDS = 5

# Sections in the Files tab (each one is a folder under files/). Add or rename freely;
# renaming a section here doesn't move files already saved under the old name.
FILE_SECTIONS = ["Valuations", "Reports", "Decks", "Models", "Research", "Other"]
# Storage limit per account, in megabytes.
FILE_QUOTA_MB = 500

# SEC EDGAR asks automated clients to identify themselves with an app name and a contact
# email, e.g. "Quant Terminal admin@yourdomain.com". Set SEC_USER_AGENT in
# .streamlit/secrets.toml to override this default.
SEC_USER_AGENT = "QuantTerminal research-app"

# Claude model used in the Backtest Lab.
CLAUDE_MODEL = "claude-sonnet-5-5"
