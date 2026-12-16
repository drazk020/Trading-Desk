# Quant Terminal

A personal trading terminal and strategy research lab built with Python and Streamlit.

- **Terminal tab:** candlestick chart for any stock or index, with volume and order-flow panels stacked underneath. A watchlist on the right shows the S&P 500, Nasdaq, Dow and your portfolio, plus portfolio value and daily P&L. Click any row to chart it.
- **Backtest Lab tab:** load a strategy template, or describe one in plain English and have Claude write it. Run the backtest against buy & hold, then ask Claude to critique the results.

## Setup

1. Install Python 3.11+ (Anaconda is easiest) and VS Code.
2. Open this folder in VS Code, then in the terminal:
   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\activate     Mac/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Add your Anthropic API key (needed only for the Claude features):
   - Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`
   - Paste your key from console.anthropic.com → API Keys
   - `secrets.toml` is in `.gitignore`, so it won't be pushed to GitHub.
4. Edit `config.py` with your real holdings (ticker → shares).
5. Run it:
   ```bash
   streamlit run app.py
   ```
   It opens at http://localhost:8501.

## Project layout

```
app.py                    Streamlit UI (layout, tabs, watchlist, lab)
config.py                 Portfolio, indices, periods, Claude model
terminal/
  data.py                 Market data (yfinance, cached)
  charts.py               Plotly figures (terminal + backtest)
  live_chart.py           Chart component that updates in place (keeps zoom and drawings)
  orderflow.py            Order-flow estimate (delta / cumulative delta)
  backtest.py             Vectorized backtest engine, metrics, templates
  claude_assist.py        Claude: write strategies, review results
.streamlit/config.toml    Dark theme
```

## Writing strategies

Every strategy is one function:

```python
def generate_signals(df):          # df: Open, High, Low, Close, Volume (daily)
    ...
    return positions               # pd.Series: 1 long, 0 flat, -1 short
```

The engine applies each position on the **next** bar, which prevents look-ahead bias, and charges costs on every position change. Strategy code can use only `pd`, `np` and `math`. Claude-written code goes through the same check and appears in the editor before it runs. That check is a guardrail, not a sandbox, so always read the code first.

## Known limits / next upgrades

- **Order flow is estimated** from daily OHLCV using close-location delta. Real buy/sell aggressor flow needs tick data from a paid provider. Swap in a new function that returns the same `delta` / `cum_delta` columns.
- **Live prices** come from Yahoo Finance and refresh every few seconds (`LIVE_REFRESH_SECONDS` in `config.py`). US prices are near real time; some international exchanges are delayed 15-20 minutes. The endpoint is unofficial, so it can change or rate-limit; the app then falls back to daily data.
- **Daily bars only.** yfinance intraday history is limited. Add a paid API to data.py for intraday.
- Ideas for later: walk-forward / out-of-sample splits, parameter sweeps, multi-asset portfolio backtests, a local DuckDB price store, and FRED macro panels from your MacroTracker.
