"""
Plotly figures for the terminal and the backtest lab.
"""
from __future__ import annotations

from typing import Iterable

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from terminal import indicators as ind
from terminal import orderflow as of

UP = "#26a69a"
DOWN = "#ef5350"
NEUTRAL = "#9aa0a6"
ACCENT = "#f5b041"
BG = "#0e1117"
GRID = "#1f2630"

# Hide weekends so daily candles sit next to each other.
_RANGEBREAKS = [dict(bounds=["sat", "mon"])]


def _style(fig: go.Figure, height: int) -> go.Figure:
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=BG,
        plot_bgcolor=BG,
        height=height,
        margin=dict(l=10, r=10, t=10, b=10),
        showlegend=False,
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
        bargap=0.15,
    )
    fig.update_xaxes(gridcolor=GRID, rangebreaks=_RANGEBREAKS, showspikes=True,
                     spikemode="across", spikethickness=1, spikecolor=NEUTRAL)
    fig.update_yaxes(gridcolor=GRID, side="right")
    return fig


CHART_STYLES = ["Candles", "Heikin Ashi", "Bars", "Line", "Area"]
OVERLAYS = ["SMA 20", "SMA 50", "SMA 200", "EMA 9", "EMA 21", "Bollinger", "VWAP", "Fib"]
# "Order flow" is a volume-at-price profile to the left of the price panel; the rest
# are stacked below it.
PANELS = ["Order flow", "Volume", "RSI", "MACD", "Cum. delta"]
_AXIS_FONT = dict(size=10, color=NEUTRAL)

_OVERLAY_COLORS = {
    "SMA 20": ACCENT, "SMA 50": "#5dade2", "SMA 200": "#e74c3c",
    "EMA 9": "#58d68d", "EMA 21": "#af7ac5", "VWAP": "#f0f3f4",
}
# Distinct colors for comparison symbols (the primary symbol keeps the up/down colors).
COMPARE_COLORS = ["#5dade2", "#f5b041", "#af7ac5", "#58d68d", "#ec7063", "#48c9b0",
                  "#f4d03f", "#eb984e"]

# Drawing tools shown in the chart toolbar (TradingView-style).
DRAW_TOOLS = ["drawline", "drawopenpath", "drawclosedpath", "drawrect", "drawcircle",
              "eraseshape"]
CHART_CONFIG = {
    "displaylogo": False,
    "displayModeBar": True,
    "scrollZoom": True,
    "modeBarButtonsToAdd": DRAW_TOOLS,
    # sendChartToCloud would upload the chart to Plotly's servers.
    "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d", "sendChartToCloud"],
}


def terminal_chart(df: pd.DataFrame, flow: pd.DataFrame, *, symbol: str = "",
                   style: str = "Candles", overlays: Iterable[str] = (),
                   panels: Iterable[str] = ("Order flow", "Volume"),
                   compare: dict[str, pd.Series] | None = None,
                   levels: Iterable[float] = (), log_scale: bool = False,
                   uirevision: str = "") -> go.Figure:
    """Price plus optional indicator panels on a shared x-axis.

    With ``compare`` (symbol -> Close series), every price-panel series is rebased to
    % change from the first bar, so the primary symbol and comparisons overlay directly.
    """
    overlays = set(overlays)
    chosen = set(panels)
    show_profile = "Order flow" in chosen
    panels = [p for p in PANELS if p in chosen and p != "Order flow"]
    compare = compare or {}
    pct_mode = bool(compare)

    base = float(df["Close"].iloc[0])

    def tf(y):  # price -> plotted value
        return (y / base - 1) * 100 if pct_mode else y

    n_rows = 1 + len(panels)
    price_h = 0.6 if n_rows > 1 else 1.0
    other_h = [(1 - price_h) / (n_rows - 1)] * (n_rows - 1) if n_rows > 1 else []
    # With the order-flow profile, column 1 holds it (row 1 only) and column 2 the chart.
    pc = 2 if show_profile else 1  # column of the price chart and lower panels
    lead = [None] if show_profile else []
    specs = [[{}] * pc] + [lead + [{"secondary_y": p == "Cum. delta"}] for p in panels]
    fig = make_subplots(rows=n_rows, cols=pc, shared_xaxes=True, vertical_spacing=0.025,
                        horizontal_spacing=0.006,
                        column_widths=[0.13, 0.87] if show_profile else None,
                        row_heights=[price_h] + other_h, specs=specs)

    # --- Price
    ohlc = ind.heikin_ashi(df) if style == "Heikin Ashi" else df
    name = symbol or "Price"
    if style in ("Candles", "Heikin Ashi"):
        fig.add_trace(go.Candlestick(
            x=ohlc.index, open=tf(ohlc["Open"]), high=tf(ohlc["High"]),
            low=tf(ohlc["Low"]), close=tf(ohlc["Close"]),
            increasing_line_color=UP, decreasing_line_color=DOWN,
            increasing_fillcolor=UP, decreasing_fillcolor=DOWN, name=name,
        ), row=1, col=pc)
    elif style == "Bars":
        fig.add_trace(go.Ohlc(
            x=df.index, open=tf(df["Open"]), high=tf(df["High"]), low=tf(df["Low"]),
            close=tf(df["Close"]), increasing_line_color=UP, decreasing_line_color=DOWN,
            name=name,
        ), row=1, col=pc)
    else:
        close = tf(df["Close"])
        if style == "Area":
            fig.add_trace(go.Scatter(x=df.index, y=[close.min()] * len(df), mode="lines",
                                     line=dict(width=0), hoverinfo="skip", showlegend=False),
                          row=1, col=pc)
        fig.add_trace(go.Scatter(
            x=df.index, y=close, name=name, line=dict(color="#e8eaed", width=1.6),
            fill="tonexty" if style == "Area" else None,
            fillcolor="rgba(93,173,226,0.18)",
        ), row=1, col=pc)

    # --- Overlays
    c = df["Close"]
    for label in ("SMA 20", "SMA 50", "SMA 200"):
        n = int(label.split()[1])
        if label in overlays and len(df) >= n:
            fig.add_trace(go.Scatter(x=df.index, y=tf(ind.sma(c, n)), name=label,
                                     line=dict(color=_OVERLAY_COLORS[label], width=1.2)),
                          row=1, col=pc)
    for label in ("EMA 9", "EMA 21"):
        n = int(label.split()[1])
        if label in overlays and len(df) >= n:
            fig.add_trace(go.Scatter(x=df.index, y=tf(ind.ema(c, n)), name=label,
                                     line=dict(color=_OVERLAY_COLORS[label], width=1.2)),
                          row=1, col=pc)
    if "Bollinger" in overlays and len(df) >= 20:
        bb = ind.bollinger(c)
        band = dict(color="rgba(175,122,197,0.7)", width=1)
        fig.add_trace(go.Scatter(x=df.index, y=tf(bb["upper"]), name="BB upper", line=band),
                      row=1, col=pc)
        fig.add_trace(go.Scatter(x=df.index, y=tf(bb["lower"]), name="BB lower", line=band,
                                 fill="tonexty", fillcolor="rgba(175,122,197,0.08)"),
                      row=1, col=pc)
        fig.add_trace(go.Scatter(x=df.index, y=tf(bb["mid"]), name="BB mid",
                                 line=dict(color="rgba(175,122,197,0.7)", width=1, dash="dot")),
                      row=1, col=pc)
    if "VWAP" in overlays:
        fig.add_trace(go.Scatter(x=df.index, y=tf(ind.anchored_vwap(df)), name="VWAP",
                                 line=dict(color=_OVERLAY_COLORS["VWAP"], width=1.2,
                                           dash="dash")),
                      row=1, col=pc)
    if "Fib" in overlays:
        for ratio, price in ind.fib_levels(df):
            fig.add_hline(y=tf(price), row=1, col=pc, line_width=1, line_dash="dot",
                          line_color="rgba(244,208,63,0.6)",
                          annotation_text=f"{ratio:.1%}  {price:,.2f}",
                          annotation_position="top left",
                          annotation_font=dict(size=10, color="#f4d03f"))
    for lvl in levels:
        fig.add_hline(y=tf(lvl), row=1, col=pc, line_width=1, line_color=NEUTRAL,
                      annotation_text=f"{lvl:,.2f}", annotation_position="top left",
                      annotation_font=dict(size=10, color=NEUTRAL))

    # --- Comparison symbols (rebased to % change from the first bar)
    for i, (sym, s) in enumerate(compare.items()):
        s = s.reindex(df.index).ffill()
        first = s.dropna()
        if first.empty:
            continue
        fig.add_trace(go.Scatter(x=df.index, y=(s / first.iloc[0] - 1) * 100, name=sym,
                                 line=dict(color=COMPARE_COLORS[i % len(COMPARE_COLORS)],
                                           width=1.6)),
                      row=1, col=pc)

    # --- Lower panels
    for r, panel in enumerate(panels, start=2):
        if panel == "Volume":
            vol_colors = [UP if cl >= o else DOWN for o, cl in zip(df["Open"], df["Close"])]
            fig.add_trace(go.Bar(x=df.index, y=df["Volume"], marker_color=vol_colors,
                                 name="Volume", opacity=0.8), row=r, col=pc)
            fig.update_yaxes(title_text="Volume", tickformat="~s", row=r, col=pc)
        elif panel == "RSI":
            fig.add_trace(go.Scatter(x=df.index, y=ind.rsi(c), name="RSI 14",
                                     line=dict(color="#af7ac5", width=1.3)), row=r, col=pc)
            for y, col in ((70, DOWN), (30, UP)):
                fig.add_hline(y=y, row=r, col=pc, line_width=1, line_dash="dot", line_color=col)
            fig.update_yaxes(title_text="RSI", range=[0, 100], row=r, col=pc)
        elif panel == "MACD":
            m = ind.macd(c)
            fig.add_trace(go.Bar(x=df.index, y=m["hist"], name="MACD hist", opacity=0.8,
                                 marker_color=[UP if h >= 0 else DOWN for h in m["hist"].fillna(0)]),
                          row=r, col=pc)
            fig.add_trace(go.Scatter(x=df.index, y=m["macd"], name="MACD",
                                     line=dict(color="#5dade2", width=1.3)), row=r, col=pc)
            fig.add_trace(go.Scatter(x=df.index, y=m["signal"], name="Signal",
                                     line=dict(color=ACCENT, width=1.3)), row=r, col=pc)
            fig.update_yaxes(title_text="MACD", row=r, col=pc)
        elif panel == "Cum. delta":
            # Per-bar delta as faint bars on a hidden axis; one labelled axis for the line.
            fig.add_trace(go.Bar(x=flow.index, y=flow["delta"], name="Delta (est.)",
                                 marker_color=[UP if d >= 0 else DOWN for d in flow["delta"]],
                                 opacity=0.35, hovertemplate="%{y:.3~s}"),
                          row=r, col=pc, secondary_y=True)
            fig.add_trace(go.Scatter(x=flow.index, y=flow["cum_delta"], name="Cum. delta",
                                     line=dict(color=ACCENT, width=1.6),
                                     hovertemplate="%{y:.3~s}"),
                          row=r, col=pc, secondary_y=False)
            fig.update_yaxes(title_text="Cum Δ", tickformat="~s", row=r, col=pc,
                             secondary_y=False)
            fig.update_yaxes(showticklabels=False, showgrid=False, zeroline=False,
                             title_text=None, row=r, col=pc, secondary_y=True)

    # --- Order-flow profile: estimated buy/sell volume at each price, beside the chart
    if show_profile:
        prof = of.price_profile(df, flow)
        scale = 100 / base if pct_mode else 1.0
        custom = prof[["buy", "sell", "delta"]].to_numpy()
        hover = (("%{y:.2f}%" if pct_mode else "%{y:,.2f}")
                 + "<br>Buy %{customdata[0]:.3~s}<br>Sell %{customdata[1]:.3~s}"
                 "<br>Delta %{customdata[2]:+.3~s}<extra></extra>")
        for col_name, color, label in (("sell", DOWN, "Sell vol (est.)"),
                                       ("buy", UP, "Buy vol (est.)")):
            fig.add_trace(go.Bar(
                y=tf(prof["price"]), x=prof[col_name], width=prof["width"] * scale * 0.9,
                orientation="h", marker_color=color, opacity=0.75, name=label,
                customdata=custom, hovertemplate=hover, showlegend=False,
            ), row=1, col=1)
        if not prof.empty:  # point of control: the most-traded price
            poc = float(prof.loc[prof["total"].idxmax(), "price"])
            fig.add_hline(y=tf(poc), row=1, col=pc, line_width=1, line_dash="dot",
                          line_color="rgba(232,234,237,0.45)",
                          annotation_text="POC", annotation_position="bottom left",
                          annotation_font=_AXIS_FONT)

    _style(fig, 520 + 150 * len(panels))
    fig.update_layout(barmode="stack")
    fig.update_yaxes(showspikes=True, spikemode="across", spikethickness=1,
                     spikecolor=NEUTRAL, spikesnap="cursor", tickfont=_AXIS_FONT,
                     title_font=_AXIS_FONT, title_standoff=4, nticks=6)
    fig.update_xaxes(spikesnap="cursor", tickfont=_AXIS_FONT)
    for r in range(2, n_rows + 1):
        fig.update_yaxes(nticks=4, row=r, col=pc)
    if pct_mode:
        fig.update_yaxes(title_text="% change", ticksuffix="%", zeroline=True,
                         zerolinecolor=NEUTRAL, row=1, col=pc)
    else:
        fig.update_yaxes(title_text="Price", row=1, col=pc)
        fig.update_yaxes(type="log" if log_scale else "linear", row=1)
    if show_profile:
        price_y = fig.get_subplot(1, pc).yaxis.plotly_name.replace("axis", "")
        fig.update_yaxes(matches=price_y, showticklabels=False, title_text=None,
                         row=1, col=1)
        fig.update_xaxes(autorange="reversed", rangebreaks=[], showticklabels=False,
                         showgrid=False, zeroline=False, showspikes=False, side="top",
                         title_text="Order flow (est.)", title_font=_AXIS_FONT,
                         title_standoff=2, row=1, col=1)
    legend_x = fig.get_subplot(1, pc).xaxis.domain[0]
    fig.update_layout(
        showlegend=pct_mode or bool(overlays - {"Fib"}),
        legend=dict(orientation="h", y=1.0, x=legend_x, yanchor="bottom",
                    bgcolor="rgba(0,0,0,0)", font=dict(size=11)),
        margin=dict(l=10, r=10, t=30, b=10),
        dragmode="pan",
        uirevision=uirevision,
        newshape=dict(line=dict(color="#f4d03f", width=2), fillcolor="rgba(244,208,63,0.12)"),
    )
    # Candlestick/OHLC traces add their own range slider; keep it hidden.
    fig.update_xaxes(rangeslider_visible=False)
    return fig


def macro_chart(s: pd.Series, title: str, unit: str = "",
                recessions: pd.Series | None = None, height: int = 420) -> go.Figure:
    """One FRED series as a line, with NBER recessions shaded."""
    fig = go.Figure(go.Scatter(x=s.index, y=s, name=title, mode="lines",
                               line=dict(color=ACCENT, width=1.6)))
    if recessions is not None and not recessions.empty and not s.empty:
        rec = recessions[recessions.index >= s.index[0]]
        # Group consecutive recession months into shaded bands.
        starts = rec.index[(rec > 0) & (rec.shift(1, fill_value=0) == 0)]
        for start in starts:
            after = rec[rec.index > start]
            end = after[after == 0].index.min()
            fig.add_vrect(x0=start, x1=end if pd.notna(end) else s.index[-1],
                          fillcolor="rgba(154,160,166,0.15)", line_width=0, layer="below")
    if (s < 0).any() and (s > 0).any():
        fig.add_hline(y=0, line_width=1, line_color=NEUTRAL)
    _style(fig, height)
    fig.update_xaxes(rangebreaks=[], rangeselector=dict(
        bgcolor=GRID, activecolor="#2c3440", font=dict(color="#e8eaed"),
        buttons=[dict(count=1, label="1Y", step="year", stepmode="backward"),
                 dict(count=5, label="5Y", step="year", stepmode="backward"),
                 dict(count=10, label="10Y", step="year", stepmode="backward"),
                 dict(step="all", label="All")]))
    fig.update_yaxes(title_text=unit or None,
                     ticksuffix="%" if unit.startswith("%") else None)
    fig.update_layout(margin=dict(l=10, r=10, t=40, b=10), hovermode="x")
    return fig


def backtest_chart(df: pd.DataFrame, positions: pd.Series, equity: pd.Series,
                   benchmark: pd.Series, height: int = 720) -> go.Figure:
    """Price with entries/exits, equity vs. buy & hold, and drawdown."""
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04,
                        row_heights=[0.42, 0.36, 0.22])

    fig.add_trace(go.Scatter(x=df.index, y=df["Close"], name="Close",
                             line=dict(color=NEUTRAL, width=1.3)), row=1, col=1)

    change = positions.diff().fillna(positions)
    longs = change[(change > 0)].index
    exits = change[(change < 0)].index
    fig.add_trace(go.Scatter(x=longs, y=df.loc[longs, "Close"], mode="markers", name="Buy",
                             marker=dict(symbol="triangle-up", size=10, color=UP)), row=1, col=1)
    fig.add_trace(go.Scatter(x=exits, y=df.loc[exits, "Close"], mode="markers", name="Sell",
                             marker=dict(symbol="triangle-down", size=10, color=DOWN)), row=1, col=1)

    fig.add_trace(go.Scatter(x=equity.index, y=equity, name="Strategy",
                             line=dict(color=ACCENT, width=1.8)), row=2, col=1)
    fig.add_trace(go.Scatter(x=benchmark.index, y=benchmark, name="Buy & hold",
                             line=dict(color=NEUTRAL, width=1.2, dash="dot")), row=2, col=1)

    dd = equity / equity.cummax() - 1
    fig.add_trace(go.Scatter(x=dd.index, y=dd, name="Drawdown", fill="tozeroy",
                             line=dict(color=DOWN, width=1)), row=3, col=1)

    _style(fig, height)
    fig.update_layout(showlegend=True, legend=dict(orientation="h", y=1.02, x=0))
    fig.update_yaxes(title_text="Price", row=1, col=1)
    fig.update_yaxes(title_text="Equity ($)", row=2, col=1)
    fig.update_yaxes(title_text="Drawdown", tickformat=".0%", row=3, col=1)
    return fig
