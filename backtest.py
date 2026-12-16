"""
Vectorized backtesting engine.

A strategy is a Python function:

    def generate_signals(df: pd.DataFrame) -> pd.Series:
        ...return a position for every bar: 1 = long, 0 = flat, -1 = short
           (fractions like 0.5 are allowed)

The engine applies each position on the NEXT bar (positions are shifted by one),
so a signal computed from bar t's close is traded at bar t+1. That removes the
most common look-ahead bias. Transaction costs are charged on every change in
position.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TRADING_DAYS = 252


# ---------------------------------------------------------------------------
# Strategy templates (loaded into the code editor in the Backtest Lab)
# ---------------------------------------------------------------------------
TEMPLATES: dict[str, str] = {
    "SMA crossover (20/50)": '''\
def generate_signals(df):
    """Long when the 20-day SMA is above the 50-day SMA, flat otherwise."""
    fast = df["Close"].rolling(20).mean()
    slow = df["Close"].rolling(50).mean()
    return (fast > slow).astype(float)
''',
    "RSI mean reversion": '''\
def generate_signals(df, period=14, buy_below=30, sell_above=70):
    """Buy when RSI drops below 30, exit when it rises above 70."""
    delta = df["Close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    rsi = rsi.fillna(100)

    pos, out = 0.0, []
    for value in rsi:
        if pos == 0 and value < buy_below:
            pos = 1.0
        elif pos == 1 and value > sell_above:
            pos = 0.0
        out.append(pos)
    return pd.Series(out, index=df.index)
''',
    "Breakout (Donchian 55/20)": '''\
def generate_signals(df, entry=55, exit_len=20):
    """Long on a new 55-day high, exit on a new 20-day low (turtle-style)."""
    hi = df["High"].rolling(entry).max().shift(1)
    lo = df["Low"].rolling(exit_len).min().shift(1)

    pos, out = 0.0, []
    for close, h, l in zip(df["Close"], hi, lo):
        if pos == 0 and close > h:
            pos = 1.0
        elif pos == 1 and close < l:
            pos = 0.0
        out.append(pos)
    return pd.Series(out, index=df.index)
''',
    "Buy & hold": '''\
def generate_signals(df):
    """Always long — the benchmark."""
    return pd.Series(1.0, index=df.index)
''',
}


# ---------------------------------------------------------------------------
# Loading user / Claude-written strategy code
# ---------------------------------------------------------------------------
ALLOWED_IMPORTS = {"numpy", "pandas", "math"}
BANNED_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "input", "breakpoint", "exit", "quit", "help",
}


class StrategyError(Exception):
    pass


def validate_strategy_code(code: str) -> None:
    """Basic guardrail: only numpy/pandas/math, no file/system access.

    This is a sanity check, NOT a security sandbox — always read code before
    running it on your machine.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise StrategyError(f"Syntax error on line {e.lineno}: {e.msg}") from e

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [(node.module or "").split(".")[0]]
        else:
            mods = []
        bad = [m for m in mods if m not in ALLOWED_IMPORTS]
        if bad:
            raise StrategyError(f"Import not allowed: {', '.join(bad)} (only numpy, pandas, math)")
        if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            raise StrategyError(f"'{node.id}' is not allowed in strategy code")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise StrategyError("Dunder attribute access is not allowed in strategy code")

    if not any(isinstance(n, ast.FunctionDef) and n.name == "generate_signals"
               for n in tree.body):
        raise StrategyError("Code must define a function named generate_signals(df)")


def load_strategy(code: str):
    validate_strategy_code(code)
    namespace: dict = {"pd": pd, "np": np}
    exec(compile(code, "<strategy>", "exec"), namespace)  # noqa: S102 — validated above
    return namespace["generate_signals"]


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
@dataclass
class BacktestResult:
    positions: pd.Series          # position held during each bar (after the 1-bar shift)
    signals: pd.Series            # raw strategy output
    returns: pd.Series            # strategy daily returns, net of costs
    equity: pd.Series
    benchmark: pd.Series          # buy & hold equity
    metrics: dict = field(default_factory=dict)
    benchmark_metrics: dict = field(default_factory=dict)


def _metrics(daily: pd.Series, equity: pd.Series, positions: pd.Series,
             initial: float) -> dict:
    n = len(daily)
    years = n / TRADING_DAYS if n else 0
    final = float(equity.iloc[-1]) if n else initial
    std = daily.std()
    dd = equity / equity.cummax() - 1
    in_mkt = daily[positions != 0]
    trades = int((positions.diff().fillna(positions) != 0).sum())
    downside = daily[daily < 0].std()
    return {
        "Total return": final / initial - 1,
        "CAGR": (final / initial) ** (1 / years) - 1 if years > 0 and final > 0 else np.nan,
        "Volatility (ann.)": std * np.sqrt(TRADING_DAYS),
        "Sharpe": daily.mean() / std * np.sqrt(TRADING_DAYS) if std > 0 else np.nan,
        "Sortino": daily.mean() / downside * np.sqrt(TRADING_DAYS) if downside > 0 else np.nan,
        "Max drawdown": dd.min() if n else 0.0,
        "Exposure": float((positions != 0).mean()) if n else 0.0,
        "Win rate (days in mkt)": float((in_mkt > 0).mean()) if len(in_mkt) else np.nan,
        "Position changes": trades,
        "Final equity": final,
    }


def run_backtest(df: pd.DataFrame, strategy_fn, cost_bps: float = 5.0,
                 initial: float = 10_000.0) -> BacktestResult:
    if df.empty or len(df) < 2:
        raise StrategyError("Not enough price data to backtest")

    raw = strategy_fn(df.copy())
    if isinstance(raw, (pd.DataFrame,)):
        raise StrategyError("generate_signals must return a Series, not a DataFrame")
    signals = pd.Series(raw, index=df.index) if not isinstance(raw, pd.Series) else raw
    signals = pd.to_numeric(signals.reindex(df.index), errors="coerce").fillna(0.0).clip(-1, 1)

    positions = signals.shift(1).fillna(0.0)          # trade on the next bar
    asset_ret = df["Close"].pct_change().fillna(0.0)
    turnover = positions.diff().abs().fillna(positions.abs())
    strat_ret = positions * asset_ret - turnover * cost_bps / 10_000

    equity = initial * (1 + strat_ret).cumprod()
    benchmark = initial * (1 + asset_ret).cumprod()
    bench_pos = pd.Series(1.0, index=df.index)

    return BacktestResult(
        positions=positions,
        signals=signals,
        returns=strat_ret,
        equity=equity,
        benchmark=benchmark,
        metrics=_metrics(strat_ret, equity, positions, initial),
        benchmark_metrics=_metrics(asset_ret, benchmark, bench_pos, initial),
    )


PCT_KEYS = {"Total return", "CAGR", "Volatility (ann.)", "Max drawdown", "Exposure",
            "Win rate (days in mkt)"}


def format_metric(key: str, value) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "—"
    if key in PCT_KEYS:
        return f"{value:.1%}"
    if key == "Final equity":
        return f"${value:,.0f}"
    if key == "Position changes":
        return f"{int(value)}"
    return f"{value:.2f}"
