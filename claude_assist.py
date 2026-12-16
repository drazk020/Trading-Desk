"""
Claude integration for the Backtest Lab.

Two jobs:
  1. write_strategy()  — turn a plain-English idea (or a change request on
     existing code) into a generate_signals(df) function.
  2. review_backtest() — critique the results: overfitting risk, cost
     sensitivity, regime dependence, and what to test next.

Needs an Anthropic API key in .streamlit/secrets.toml (ANTHROPIC_API_KEY)
or in the ANTHROPIC_API_KEY environment variable.
"""
from __future__ import annotations

import os
import re

import anthropic

STRATEGY_SYSTEM = """You write trading strategy code for a vectorized Python backtester.

Contract — the code you write MUST follow this exactly:
- Define one function: def generate_signals(df) -> pd.Series
- df has a DatetimeIndex (daily bars) and columns: Open, High, Low, Close, Volume.
- Return a pd.Series aligned to df.index with the desired position for each bar:
  1 = long, 0 = flat, -1 = short. Fractions (e.g. 0.5) are allowed. Range is [-1, 1].
- The engine already shifts positions by one bar before applying returns, so a
  signal computed from bar t's close is traded on bar t+1. Do NOT shift the final
  signal yourself, and never use future data (no negative shifts, no centered windows).
- Indicator warm-up periods should produce 0 (flat), not NaN.
- Only `pd` (pandas) and `np` (numpy) are available; you may also import math.
  No other imports, no file or network access, no printing, no plotting.
- Put tunable parameters as keyword arguments with defaults.
- Keep it readable: short comments explaining the logic.

Response format:
1. Two to four sentences explaining the strategy logic and any assumptions you made.
2. A single ```python code block containing the complete function.
Nothing after the code block."""

REVIEW_SYSTEM = """You are a skeptical quantitative research reviewer helping a finance
student evaluate a backtest. Be candid and specific. Cover:
- Whether the result is meaningfully better than buy & hold on a risk-adjusted basis.
- Overfitting / data-snooping risk given the number of parameters and the sample length.
- Sensitivity to transaction costs and slippage, given the number of position changes.
- Regime dependence (would this have worked in a different market environment?).
- Any look-ahead or implementation issues you can spot in the code.
- Two or three concrete next tests (out-of-sample split, parameter sweep, other tickers,
  walk-forward, etc.).
This is for education and research; do not give personalized investment advice.
Keep it under ~350 words, using short headed sections."""


class ClaudeNotConfigured(Exception):
    pass


def get_api_key(secrets=None) -> str | None:
    if secrets is not None:
        try:
            key = secrets.get("ANTHROPIC_API_KEY")
            if key:
                return key
        except Exception:
            pass
    return os.environ.get("ANTHROPIC_API_KEY")


def _client(api_key: str | None) -> anthropic.Anthropic:
    if not api_key:
        raise ClaudeNotConfigured(
            "No Anthropic API key found. Add ANTHROPIC_API_KEY to .streamlit/secrets.toml "
            "(see secrets.toml.example) and restart the app."
        )
    return anthropic.Anthropic(api_key=api_key)


def _text(resp) -> str:
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()


def extract_code(text: str) -> tuple[str, str]:
    """Split Claude's reply into (explanation, code)."""
    m = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL)
    if not m:
        return text, ""
    return text[: m.start()].strip(), m.group(1).strip() + "\n"


def data_summary(df) -> str:
    if df is None or df.empty:
        return "No data loaded."
    return (f"{len(df)} daily bars from {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}; "
            f"close ranged {df['Close'].min():.2f}–{df['Close'].max():.2f}.")


def write_strategy(request: str, ticker: str, df, current_code: str | None,
                   model: str, api_key: str | None) -> tuple[str, str]:
    client = _client(api_key)
    parts = [f"Ticker: {ticker}", f"Data: {data_summary(df)}"]
    if current_code and current_code.strip():
        parts.append(f"Current strategy code:\n```python\n{current_code}\n```")
        parts.append(f"Change request: {request}")
    else:
        parts.append(f"Strategy idea: {request}")
    resp = client.messages.create(
        model=model,
        max_tokens=2000,
        system=STRATEGY_SYSTEM,
        messages=[{"role": "user", "content": "\n\n".join(parts)}],
    )
    return extract_code(_text(resp))


def review_backtest(ticker: str, df, code: str, metrics: dict, bench: dict,
                    cost_bps: float, model: str, api_key: str | None) -> str:
    client = _client(api_key)

    def fmt(d):
        return "\n".join(f"- {k}: {v:.4f}" if isinstance(v, float) else f"- {k}: {v}"
                         for k, v in d.items())

    prompt = (
        f"Ticker: {ticker}\nData: {data_summary(df)}\nTransaction cost: {cost_bps} bps per "
        f"unit of turnover.\n\nStrategy code:\n```python\n{code}\n```\n\n"
        f"Strategy metrics:\n{fmt(metrics)}\n\nBuy & hold metrics:\n{fmt(bench)}"
    )
    resp = client.messages.create(
        model=model,
        max_tokens=1500,
        system=REVIEW_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )
    return _text(resp)
