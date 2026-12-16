"""
Quant Terminal — Streamlit app.

Run with:  streamlit run app.py
"""
from __future__ import annotations

import io

import pandas as pd
import streamlit as st

import config
from terminal import (backtest, charts, claude_assist, data, files, fundamentals, indicators,
                      macro, net, news)
from terminal.live_chart import live_chart
from terminal.orderflow import estimate_delta

# Trust the OS certificate store (needed behind antivirus HTTPS scanning or proxies).
net.setup()
st.set_page_config(page_title="Quant Terminal", layout="wide",
                   initial_sidebar_state="collapsed")

st.markdown("""
<style>
.block-container {padding-top: 3.2rem; padding-bottom: 0.5rem; max-width: 100%;}
.st-key-watchlist button {justify-content: flex-start; min-height: 0; padding: 0.15rem 0.5rem;}
.st-key-watchlist button > div {justify-content: flex-start;}
.st-key-watchlist .wl-head {margin: 0.6rem 0 1.2rem 0;}
.st-key-watchlist button p {font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
                            font-size: 0.84rem; white-space: nowrap;}
.wl-head {font-size: 0.72rem; letter-spacing: .08em; color: #9aa0a6; text-transform: uppercase;
          margin: 0.4rem 0 0.1rem 0;}
.st-key-strategy_code textarea {font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
                              font-size: 0.82rem;}
.px-big {font-size: 1.9rem; font-weight: 600; font-family: ui-monospace, Menlo, monospace;}
</style>
""", unsafe_allow_html=True)

INDEX_TICKERS = list(config.INDICES.values())
INTL_TICKERS = list(config.INTL_INDICES.values())
ALL_INDEX_TICKERS = INDEX_TICKERS + INTL_TICKERS
INDEX_LABEL = {v: k for k, v in {**config.INDICES, **config.INTL_INDICES}.items()}

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------
ss = st.session_state
ss.setdefault("selected", INDEX_TICKERS[0])
ss.setdefault("live", True)
ss.setdefault("strategy_code", backtest.TEMPLATES["SMA crossover (20/50)"])
ss.setdefault("claude_note", "")
ss.setdefault("claude_error", "")
ss.setdefault("bt_result", None)
ss.setdefault("bt_review", "")
# Chart toolbar
ss.setdefault("compare_on", False)
ss.setdefault("compare_syms", [])
ss.setdefault("chart_style", "Candles")
ss.setdefault("chart_overlays", ["SMA 20", "SMA 50"])
ss.setdefault("chart_panels", ["Order flow", "Volume"])
ss.setdefault("chart_levels", "")
ss.setdefault("chart_log", False)
# Macro: user-added FRED series as (id, name, category, transform, unit)
ss.setdefault("macro_custom", [])
# Files: bumping these resets the uploader / table selection after a change
ss.setdefault("upload_n", 0)
ss.setdefault("files_ver", 0)


def _secret(name: str, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:  # no secrets.toml at all
        return default


# ---------------------------------------------------------------------------
# Accounts & storage
# ---------------------------------------------------------------------------
AUTH_CFG = _secret("auth") or {}
AUTH_ENABLED = bool(AUTH_CFG)
# Named providers live in [auth.<name>] sections; a bare [auth] has one default provider.
AUTH_PROVIDERS = [k for k, v in AUTH_CFG.items() if hasattr(v, "keys")] or [None]
SIGNED_IN = AUTH_ENABLED and bool(st.user.get("is_logged_in", False))


def _get_library() -> files.Library | None:
    """The current user's library, or None when sign-in is required but missing."""
    if AUTH_ENABLED and not SIGNED_IN:
        return None
    uid = files.user_id(str(st.user.get("iss", "")), str(st.user.get("sub", ""))) \
        if SIGNED_IN else None
    return files.Library(files.make_store(_secret("storage"), uid))


def _open_library(quiet: bool = False) -> files.Library | None:
    try:
        return _get_library()
    except Exception as e:  # e.g. bad [storage] settings or boto3 not installed
        if not quiet:
            st.error(f"Couldn't open file storage: {e}", title="Storage error")
        return None


# ---------------------------------------------------------------------------
# Portfolio: saved per account (or locally in single-user mode)
# ---------------------------------------------------------------------------
def _load_portfolio() -> dict[str, float]:
    lib = _open_library(quiet=True)
    saved = lib.load_json("portfolio.json") if lib else None
    src = saved if isinstance(saved, dict) else config.PORTFOLIO
    out = {}
    for t, sh in src.items():
        try:
            out[str(t).strip().upper()] = float(sh)
        except (TypeError, ValueError):
            continue
    return out


def _save_portfolio(holdings: dict[str, float]) -> None:
    ss.portfolio = holdings
    ss.holdings_ver = ss.get("holdings_ver", 0) + 1  # fresh editor, no stale edits
    lib = _open_library(quiet=True)
    if lib is None:
        st.toast("Portfolio updated for this session. Sign in to save it.",
                 icon=":material/info:")
        return
    try:
        lib.save_json("portfolio.json", holdings)
    except Exception as e:
        st.toast(f"Couldn't save portfolio: {e}", icon=":material/error:")


def _add_holding(ticker: str) -> None:
    t = ticker.strip().upper()
    shares = float(ss.get("add_shares") or 0)
    if not t or shares <= 0:
        return
    _save_portfolio({**ss.portfolio, t: shares})
    st.toast(f"Added {t} ({shares:g} shares)", icon=":material/add:")


def _remove_holding(ticker: str) -> None:
    _save_portfolio({t: s for t, s in ss.portfolio.items() if t != ticker})
    st.toast(f"Removed {ticker}", icon=":material/remove:")


def _save_holdings_table(edited: pd.DataFrame) -> None:
    holdings: dict[str, float] = {}
    for row in edited.itertuples(index=False):
        t = str(row.Ticker or "").strip().upper()
        try:
            shares = float(row.Shares)
        except (TypeError, ValueError):
            continue
        if t and shares > 0:
            holdings[t] = shares
    _save_portfolio(holdings)
    st.toast("Holdings saved", icon=":material/check:")


if ss.get("portfolio") is None:
    ss.portfolio = _load_portfolio()
# Edits from the holdings table are applied here, before the watchlist widgets render.
if (pending := ss.pop("pending_holdings", None)) is not None:
    _save_holdings_table(pending)


def _pick(ticker: str) -> None:
    ss.selected = ticker


def _lookup() -> None:
    t = ss.lookup.strip().upper()
    if t:
        ss.selected = t
        ss.lookup = ""


def _label(ticker: str, quotes: dict, name: str | None = None) -> str:
    q = quotes.get(ticker)
    name = name or ticker
    if not q:
        return f"**{name}** —"
    color = "green" if q["pct"] >= 0 else "red"
    return f"**{name}** {q['last']:,.2f} :{color}[{q['pct']:+.2f}%]"


# on_change="rerun" lets Macro and News load only while their tab is open.
tab_term, tab_macro, tab_news, tab_files, tab_bt, tab_account = st.tabs(
    ["Terminal", "Macro", "News", "Files", "Backtest Lab", "Account"],
    key="main_tab", on_change="rerun")

# ===========================================================================
# TERMINAL
# ===========================================================================
def _terminal() -> None:
    """Terminal tab. Prices and the chart are fragments: in live mode they rerun on their
    own timers, so menus, text boxes and the other tabs aren't disturbed by updates."""
    if not tab_term.open:
        return
    port_tickers = list(ss.portfolio)
    sym = ss.selected
    compare_syms = [s for s in dict.fromkeys(c.strip().upper() for c in ss.compare_syms)
                    if s and s != sym] if ss.compare_on else []
    tickers = tuple(ALL_INDEX_TICKERS + port_tickers + [sym] + compare_syms)
    main, side = st.columns([5, 1.25], gap="medium")

    # ---------------- Right-hand watchlist ----------------
    with side:
        st.toggle("Live", key="live",
                  help=f"Update prices and the chart every {config.LIVE_REFRESH_SECONDS} "
                       f"seconds from Yahoo Finance. Some international exchanges are "
                       f"delayed 15-20 minutes.")
        live_timer = config.LIVE_REFRESH_SECONDS if ss.live else None

        @st.fragment(run_every=live_timer)
        def watchlist() -> None:
            if ss.selected != sym:  # a row was clicked: redraw the whole terminal
                st.rerun()
            quotes, fetched = data.get_quotes(tickers)
            if fetched is None:
                st.caption(":orange[Live prices unavailable; showing daily data]")
            else:
                st.caption(f"Updated {fetched:%H:%M:%S}")

            # Rows are buttons with fixed keys, because their labels change every update.
            with st.container(key="watchlist", gap=None):
                for title, rows in (("US indices", INDEX_TICKERS),
                                    ("International", INTL_TICKERS),
                                    ("Portfolio", port_tickers)):
                    st.markdown(f'<div class="wl-head">{title}</div>', unsafe_allow_html=True)
                    for t in rows:
                        st.button(_label(t, quotes, INDEX_LABEL.get(t)),
                                  key=f"wl_{title}_{t}", width="stretch",
                                  type="secondary" if t == sym else "tertiary",
                                  on_click=_pick, args=(t,))
                if not port_tickers:
                    st.caption("No holdings yet. Look up a ticker and add it.")

        watchlist()

        # Add / remove the symbol on the chart
        cur = ss.selected
        if cur in ss.portfolio:
            st.button(f"Remove {cur} from portfolio", icon=":material/remove:",
                      width="stretch", key="remove_holding",
                      on_click=_remove_holding, args=(cur,),
                      help=f"Holding: {ss.portfolio[cur]:g} shares")
        elif not cur.startswith("^") and cur not in INDEX_LABEL:
            with st.popover(f"Add {cur} to portfolio", icon=":material/add:",
                            width="stretch"):
                st.number_input("Shares", min_value=0.0, value=1.0, step=1.0,
                                key="add_shares", format="%g")
                st.button("Add", type="primary", width="stretch", key="add_holding",
                          on_click=_add_holding, args=(cur,))

        with st.popover("Edit holdings", icon=":material/edit:", width="stretch"):
            edited = st.data_editor(
                pd.DataFrame({"Ticker": list(ss.portfolio),
                              "Shares": list(ss.portfolio.values())}),
                num_rows="dynamic", hide_index=True,
                key=f"holdings_editor_{ss.get('holdings_ver', 0)}",
                column_config={
                    "Ticker": st.column_config.TextColumn(required=True),
                    "Shares": st.column_config.NumberColumn(min_value=0, format="%g",
                                                            required=True),
                },
            )
            st.caption("Add rows to buy, delete rows to remove.")
            if st.button("Save holdings", type="primary", width="stretch",
                         key="save_holdings"):
                ss.pending_holdings = edited
                st.rerun()
            if AUTH_ENABLED and not SIGNED_IN:
                st.caption(":orange[Sign in to keep your portfolio between visits.]")

        # Portfolio value and day P&L
        @st.fragment(run_every=live_timer)
        def portfolio_value() -> None:
            quotes, _ = data.get_quotes(tickers)
            held = [(quotes[t], sh) for t, sh in ss.portfolio.items() if t in quotes]
            value = sum(q["last"] * sh for q, sh in held)
            day_pnl = sum(q["change"] * sh for q, sh in held)
            prev_val = value - day_pnl
            st.metric("Portfolio value", f"${value:,.0f}",
                      f"{day_pnl:+,.0f} ({(day_pnl / prev_val * 100) if prev_val else 0:+.2f}%)")

        portfolio_value()

        st.text_input("Lookup ticker", key="lookup", on_change=_lookup,
                      placeholder="e.g. AMD, ^RUT, BTC-USD")
        if st.button("Refresh data", width="stretch"):
            st.cache_data.clear()
            st.rerun()

    # ---------------- Main chart area ----------------
    with main:
        ctl1, ctl2, ctl3 = st.columns([3, 2.2, 1], vertical_alignment="center")
        with ctl2:
            period = st.segmented_control("Period", config.PERIODS,
                                          default=config.DEFAULT_PERIOD,
                                          label_visibility="collapsed") or config.DEFAULT_PERIOD
        with ctl3:
            compare_on = st.toggle("Compare", key="compare_on",
                                   help="Overlay other symbols as % change from the "
                                        "start of the period")

        # ---- Chart toolbar
        tb1, tb2, tb3 = st.columns([1.3, 1, 4.5], vertical_alignment="bottom")
        with tb1:
            style = st.selectbox("Chart type", charts.CHART_STYLES, key="chart_style",
                                 label_visibility="collapsed")
        with tb2:
            with st.popover("Indicators", icon=":material/insights:", width="stretch"):
                st.pills("Overlays", charts.OVERLAYS, selection_mode="multi",
                         key="chart_overlays")
                st.pills("Panels", charts.PANELS, selection_mode="multi", key="chart_panels")
                st.text_input("Horizontal levels", key="chart_levels",
                              placeholder="e.g. 5200, 5350.5",
                              help="Prices to mark with horizontal lines, separated by "
                                   "commas or spaces")
                st.toggle("Log scale", key="chart_log", disabled=compare_on,
                          help="Not available in compare mode (the axis is % change)")
        with tb3:
            if compare_on:
                st.multiselect("Compare with", ALL_INDEX_TICKERS + port_tickers,
                               key="compare_syms",
                               persist_state="page",
                               accept_new_options=True, label_visibility="collapsed",
                               placeholder="Add symbols to compare (type any ticker)",
                               format_func=lambda t: INDEX_LABEL.get(t, t))

        with st.spinner(f"Loading {sym}…"):
            hist = data.get_history(sym, period)
            histories: dict[str, pd.DataFrame] = {}
            missing: list[str] = []
            for t in compare_syms:
                try:
                    h = data.get_history(t, period)
                except Exception:  # network/symbol errors shouldn't break the chart
                    h = pd.DataFrame()
                if h.empty:
                    missing.append(t)
                else:
                    histories[t] = h

        with ctl1:
            name = INDEX_LABEL.get(sym) or data.get_name(sym)

            @st.fragment(run_every=live_timer)
            def price_header() -> None:
                quotes, _ = data.get_quotes(tickers)
                q = quotes.get(sym)
                if q:
                    last, chg, pct = q["last"], q["change"], q["pct"]
                elif not hist.empty:
                    last = hist["Close"].iloc[-1]
                    prev = hist["Close"].iloc[-2] if len(hist) > 1 else last
                    chg, pct = last - prev, (last / prev - 1) * 100 if prev else 0
                else:
                    st.markdown(f"### {sym}")
                    return
                color = "#26a69a" if chg >= 0 else "#ef5350"
                st.markdown(
                    f"<div><span style='font-size:1.05rem;color:#9aa0a6'>{sym} · {name}</span><br>"
                    f"<span class='px-big'>{last:,.2f}</span> "
                    f"<span style='color:{color};font-family:monospace'>{chg:+,.2f} ({pct:+.2f}%)</span>"
                    f"</div>", unsafe_allow_html=True)

            price_header()

        # Indices (^GSPC), futures/FX (CL=F, EURUSD=X) and crypto have no SEC filings.
        is_company = (not sym.startswith("^") and sym not in INDEX_LABEL and "=" not in sym
                      and not sym.endswith("-USD"))
        if not hist.empty:
            # Key stats: a full year of bars so the 52-week fallback is right for any period.
            info = data.get_info(sym)
            year = data.get_history(sym, "1y") if period not in ("1y", "2y", "5y") else hist
            stats = [s for s in fundamentals.key_stats(info, year) if s[1] != "—"]
            if len(stats) > 1:
                @st.fragment(run_every=live_timer)
                def key_stats() -> None:
                    q = data.get_quotes(tickers)[0].get(sym)
                    with st.container(horizontal=True, gap="small"):
                        for label, value, note in stats:
                            if label == "Price" and q:  # keep in step with the header
                                value = f"{q['last']:,.2f}"
                            st.metric(label, value, note, delta_color="off",
                                      delta_arrow="off", border=True, width="content")

                key_stats()

        if hist.empty:
            st.warning(f"No data returned for **{sym}**. Check the ticker symbol.")
        else:
            if missing:
                st.warning(f"No data for {', '.join(missing)}; check the ticker symbol.")

            @st.fragment(run_every=live_timer)
            def price_chart() -> None:
                quotes, _ = data.get_quotes(tickers)

                def current(t: str, loaded: pd.DataFrame) -> pd.DataFrame:
                    try:  # cached; picks up finished days when the page stays open
                        h = data.get_history(t, period)
                    except Exception:
                        h = loaded
                    return data.with_live_bar(loaded if h.empty else h, quotes.get(t))

                bars = current(sym, hist)
                compare = {INDEX_LABEL.get(t, t): current(t, h)["Close"]
                           for t, h in histories.items()}
                log_scale = ss.chart_log and not compare
                fig = charts.terminal_chart(
                    bars, estimate_delta(bars), symbol=sym, style=style,
                    overlays=ss.chart_overlays, panels=ss.chart_panels,
                    compare=compare, levels=indicators.parse_levels(ss.chart_levels),
                    log_scale=log_scale,
                    # Zoom and drawings are kept until one of these changes the axes.
                    uirevision=f"{sym}|{period}|{bool(compare)}|{log_scale}|"
                               f"{'Order flow' in ss.chart_panels}",
                )
                names = ", ".join(compare)
                live_chart(fig, key="price_chart", config=charts.CHART_CONFIG,
                           alt=f"{sym} price chart, {period}"
                               + (f", compared with {names}" if compare else ""))
                st.caption(
                    (f"**{sym} vs {names}**, rebased to % change from the first bar. "
                     if compare else "")
                    + "Drawing tools (trend line, freehand, shapes, eraser) are in the chart "
                      "toolbar at the top right. Drag to pan, scroll to zoom, double-click to "
                      "reset. Order flow (left) is **estimated** buy/sell volume at each "
                      "price, from daily OHLCV (close-location delta); POC marks the "
                      "most-traded price."
                )

            price_chart()

        # ---- Recent SEC filings
        if is_company:
            with st.container(border=True):
                fh1, fh2 = st.columns([3, 2], vertical_alignment="center")
                fh1.markdown(f"**Recent filings · {sym}**")
                which = fh2.segmented_control("Forms", ["Key forms", "All forms"],
                                              default="Key forms", key="filings_scope",
                                              label_visibility="collapsed") or "Key forms"
                ua = _secret("SEC_USER_AGENT") or config.SEC_USER_AGENT
                with st.spinner("Loading filings…"):
                    filings, edgar_page, source = fundamentals.recent_filings(sym, ua)
                if which == "Key forms":
                    filings = filings[filings["Form"].isin(fundamentals.KEY_FORMS)
                                      & (filings["Form"] != "4")]
                if filings.empty:
                    st.caption("No SEC filings found. Non-US listings (for example "
                               "`.TO` tickers) file with their home regulator instead.")
                else:
                    st.dataframe(
                        filings.head(25), hide_index=True, height=min(38 + 35 * 25, 420),
                        column_config={
                            "Date": st.column_config.DateColumn(format="MMM D, YYYY"),
                            "Link": st.column_config.LinkColumn("Document",
                                                                display_text="Open"),
                        },
                        alt=f"Most recent SEC filings for {sym}",
                    )
                    st.caption(f"Source: {source}."
                               + (f" [All filings on EDGAR]({edgar_page})" if edgar_page
                                  else ""))


with tab_term:
    _terminal()

# ===========================================================================
# MACRO (FRED)
# ===========================================================================
fred_key = macro.get_api_key(st.secrets if hasattr(st, "secrets") else None)


def _add_custom(series_id: str, name: str | None = None) -> None:
    sid = series_id.strip().upper()
    known = {c[0] for c in macro.CATALOG} | {c[0] for c in ss.macro_custom}
    if sid and sid not in known:
        ss.macro_custom = ss.macro_custom + [
            (sid, name or sid, "Custom", ss.get("macro_new_tf", "level"), "")]


def _add_by_id() -> None:
    _add_custom(ss.macro_new_id)
    ss.macro_new_id = ""


if tab_macro.open:
    with tab_macro:
        catalog = macro.CATALOG + list(ss.macro_custom)
        categories = macro.CATEGORIES + (["Custom"] if ss.macro_custom else [])

        bar1, bar2, bar3 = st.columns([5, 1.2, 1], vertical_alignment="bottom")
        with bar1:
            picked = st.pills("Categories", categories, selection_mode="multi",
                              key="macro_cats", persist_state="page",
                              label_visibility="collapsed")
        with bar2:
            with st.popover("Add series", icon=":material/add:", width="stretch"):
                st.segmented_control("Show as", ["level", "yoy", "diff"], key="macro_new_tf",
                                     default="level", persist_state="page",
                                     format_func={"level": "Level", "yoy": "% y/y",
                                                  "diff": "Change"}.get)
                st.text_input("FRED series ID", key="macro_new_id", on_change=_add_by_id,
                              placeholder="e.g. GDP, DGS5, CPALTT01USM657N",
                              help="Any series ID from fred.stlouisfed.org. Press Enter to add.")
                if fred_key:
                    q = st.text_input("Search all of FRED", key="macro_search",
                                      persist_state="page", placeholder="e.g. Canada unemployment")
                    if q.strip():
                        try:
                            found = macro.search(q.strip(), fred_key)
                        except Exception as e:
                            found = None
                            st.error(f"Search failed: {e}")
                        if found is not None and not found.empty:
                            ev = st.dataframe(found, hide_index=True, on_select="rerun",
                                              selection_mode="single-row", key="macro_found",
                                              alt="FRED series matching the search")
                            if ev.selection.rows:
                                row = found.iloc[ev.selection.rows[0]]
                                st.button(f"Add {row['Series']}", type="primary",
                                          on_click=_add_custom,
                                          args=(row["Series"], row["Title"]))
                else:
                    st.caption("Add FRED_API_KEY to .streamlit/secrets.toml to search "
                               "FRED's full catalog by keyword.")
                if ss.macro_custom:
                    if st.button("Clear added series", width="stretch"):
                        ss.macro_custom = []
                        st.rerun()
        with bar3:
            if st.button("Refresh", icon=":material/refresh:", width="stretch",
                         key="macro_refresh"):
                macro.get_many.clear()
                macro.get_series.clear()

        try:
            with st.spinner("Pulling the latest data from FRED…"):
                series = macro.get_many(tuple(c[0] for c in catalog), fred_key)
        except macro.FredUnavailable as e:
            series = {}
            if str(e) == "no-key":
                st.warning(
                    "FRED's keyless download isn't responding, so the Macro tab needs a free "
                    "FRED API key.\n\n"
                    "1. Get a key (takes a minute): "
                    "https://fred.stlouisfed.org/docs/api/api_key.html\n"
                    "2. Add this line to `.streamlit/secrets.toml`:  "
                    "`FRED_API_KEY = \"your-key\"`\n"
                    "3. Restart the app.",
                    title="FRED API key needed", icon=":material/key:")
            else:
                st.error("FRED didn't respond. Check your internet connection and press "
                         "Refresh. If you just added your key, make sure it's correct.",
                         title="No macro data")
        visible = [c for c in catalog if not picked or c[2] in picked]
        table = macro.summary_table(visible, series)
        failed = table.loc[table["Latest"].isna(), "Series"].tolist()

        if not series:
            pass  # message shown above
        elif len(failed) == len(table):
            st.error("None of these series could be loaded. Press Refresh to try again.",
                     title="No macro data")
        else:
            if failed:
                st.caption(f":orange[Unavailable: {', '.join(failed)}]")
            shown = table.drop(columns=["Series"]).copy()
            for col in ("Latest", "Prior", "Change"):
                shown[col] = shown[col].round(2)
            styled = shown.style.map(
                lambda v: "" if pd.isna(v) or v == 0 else
                f"color: {charts.UP if v > 0 else charts.DOWN}", subset=["Change"])
            ev = st.dataframe(
                styled, hide_index=True, on_select="rerun", selection_mode="single-row",
                key="macro_table", height=min(38 + 35 * len(shown), 760),
                column_config={
                    "Latest": st.column_config.NumberColumn(format="localized"),
                    "Prior": st.column_config.NumberColumn(format="localized"),
                    "Change": st.column_config.NumberColumn(format="localized"),
                    "As of": st.column_config.DateColumn(format="MMM D, YYYY"),
                    "Trend": st.column_config.LineChartColumn("Trend (recent)", width="medium"),
                },
                alt="Latest reading of each macro indicator from FRED",
            )
            st.caption("Select a row to chart its history. Data refreshes hourly; "
                       "release dates vary by series. Source: FRED, Federal Reserve Bank "
                       "of St. Louis.")

            if ev.selection.rows:
                sid, name, _cat, how, unit = visible[ev.selection.rows[0]]
                s = macro.transform(series.get(sid, pd.Series(dtype=float)), how)
                if not s.empty:
                    rec = macro.get_series(macro.RECESSION_SERIES, fred_key)
                    with st.container(border=True):
                        st.markdown(f"**{name}** · `{sid}` · "
                                    f"[open on FRED](https://fred.stlouisfed.org/series/{sid})")
                        st.plotly_chart(
                            charts.macro_chart(s, name, unit, rec), width="stretch",
                            config={"displaylogo": False},
                            alt=f"History of {name}, shaded bands mark US recessions")

# ===========================================================================
# NEWS
# ===========================================================================


def _ago(ts) -> str:
    if ts is None or pd.isna(ts):
        return ""
    mins = int((pd.Timestamp.now(tz="UTC") - ts).total_seconds() // 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins}m ago"
    if mins < 60 * 24:
        return f"{mins // 60}h ago"
    return f"{mins // (60 * 24)}d ago"


NEWS_TOPIC_COLORS = {"Central banks": "violet", "FX": "blue", "Macro data": "orange",
                     "Rates & bonds": "green", "Trade & fiscal": "gray",
                     "Commodities": "orange", "Equities": "blue"}


def _md_escape(text: str) -> str:
    return text.replace("[", "\\[").replace("]", "\\]").replace("$", "\\$")


@st.fragment(run_every="5m")
def news_feed() -> None:
    """Reruns on its own every 5 minutes; headlines are cached for 5 minutes."""
    with st.spinner("Fetching headlines…"):
        df, failed = news.get_headlines()

    topics = st.pills("Topics", news.TOPICS, selection_mode="multi", key="news_topics",
                      persist_state="page", label_visibility="collapsed")
    f1, f2, f3, f4 = st.columns([3, 3, 1.3, 1], vertical_alignment="bottom")
    query = f1.text_input("Filter headlines", key="news_query", persist_state="page",
                          placeholder="Keyword, e.g. tariffs, Fed, oil",
                          icon=":material/search:")
    all_sources = [s for feeds in news.FEEDS.values() for s in feeds]
    sources = f2.multiselect("Sources", all_sources, key="news_sources", persist_state="page",
                             placeholder="All sources")
    high_only = f3.toggle("High impact only", key="news_high", persist_state="page")
    if f4.button("Refresh", icon=":material/refresh:", width="stretch", key="news_refresh"):
        news.get_headlines.clear()
        st.rerun(scope="fragment")

    if df.empty:
        st.error("Couldn't load any market news. Check your internet connection.",
                 title="No headlines")
        return
    if topics:
        df = df[df["Topics"].map(lambda ts: any(t in ts for t in topics))]
    if high_only:
        df = df[df["High impact"]]
    if query.strip():
        q = query.strip()
        df = df[df["Title"].str.contains(q, case=False, regex=False)
                | df["Summary"].str.contains(q, case=False, regex=False)]
    if sources:
        df = df[df["Source"].isin(sources)]

    cols = st.columns(2, gap="large")
    for col, region in zip(cols, news.FEEDS):
        part = df[df["Region"] == region].head(80)
        with col:
            st.subheader(f"{region} · {len(part)}")
            with st.container(height=720, border=False):
                if part.empty:
                    st.caption("No headlines match.")
                for row in part.rename(columns={"High impact": "High"}).itertuples():
                    badges = " ".join(f":{NEWS_TOPIC_COLORS.get(t, 'gray')}-badge[{t}]"
                                      for t in row.Topics)
                    if row.High:
                        badges = ":red-badge[:material/bolt: High impact] " + badges
                    st.markdown(f"**[{_md_escape(row.Title)}]({row.Link})**  \n"
                                f"{badges}  \n"
                                f":gray[{row.Source} · {_ago(row.Published)}]")
                    if row.Summary:
                        st.caption(_md_escape(row.Summary))
                    st.divider()

    note = f"Updated {pd.Timestamp.now():%H:%M}; refreshes every 5 minutes."
    if failed:
        note += f" Couldn't reach: {', '.join(failed)}."
    st.caption(note)


if tab_news.open:
    with tab_news:
        news_feed()

# ===========================================================================
# ACCOUNTS & FILES
# ===========================================================================


def _sign_in_buttons(where: str) -> None:
    for p in AUTH_PROVIDERS:
        label = f"Continue with {p.title()}" if p else "Sign in"
        if st.button(label, key=f"login_{where}_{p}", type="primary", icon=":material/login:"):
            st.login(p) if p else st.login()


def _files_changed(msg: str) -> None:
    ss.files_ver += 1  # new table key -> clears the stale row selection
    st.toast(msg, icon=":material/check:")


def _save_uploads(lib: files.Library) -> None:
    uploads = ss.get(f"uploader_{ss.upload_n}") or []
    saved = 0
    try:
        for up in uploads:
            lib.save(ss.upload_section, up.name, up.getvalue())
            saved += 1
    except files.QuotaExceeded as e:
        st.toast(f"{e}. {saved} of {len(uploads)} file(s) saved.", icon=":material/error:")
    ss.upload_n += 1  # fresh uploader widget, so it empties
    if saved:
        _files_changed(f"Saved {saved} file(s) to {ss.upload_section}")


@st.dialog("Delete file")
def _confirm_delete(lib: files.Library, key: str, name: str) -> None:
    st.markdown(f"Permanently delete **{_md_escape(name)}**? This can't be undone.")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", icon=":material/delete:", width="stretch"):
        lib.delete(key)
        _files_changed(f"Deleted {name}")
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


@st.dialog("Delete all files")
def _confirm_delete_all(lib: files.Library) -> None:
    st.markdown("This permanently deletes **every file in your library**. "
                "Type DELETE to confirm.")
    typed = st.text_input("Confirmation", key="delete_all_confirm",
                          label_visibility="collapsed", placeholder="DELETE")
    if st.button("Delete everything", type="primary", disabled=typed != "DELETE",
                 width="stretch"):
        n = lib.delete_all()
        _files_changed(f"Deleted {n} file(s)")
        st.rerun()


def _preview(lib: files.Library, row: pd.Series) -> None:
    key, name = row["Key"], row["Name"]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    hint = "Install the optional preview packages with `pip install -r requirements.txt`."
    if ext == "pdf":
        if files.pdf_supported():
            st.pdf(lib.read(key), height=800, alt=f"Preview of {name}")
        else:
            st.info(hint, title="PDF preview not installed")
    elif ext in ("xlsx", "xlsm"):
        sheets = files.excel_sheets(lib.read(key))
        if sheets is None:
            st.info(hint, title="Excel preview not installed")
        elif sheets:
            sheet = st.segmented_control("Sheet", list(sheets), default=list(sheets)[0],
                                         key=f"sheet_{key}") or list(sheets)[0]
            st.dataframe(sheets[sheet], alt=f"Sheet {sheet} of {name}", height=560)
            st.caption("First 500 rows. Formulas show their last saved values.")
    elif ext == "pptx":
        outline = files.pptx_outline(lib.read(key))
        if outline is None:
            st.info(hint, title="PowerPoint preview not installed")
        else:
            st.caption(f"{len(outline)} slides")
            for n, title, lines in outline:
                with st.expander(f"{n}. {title or 'Untitled slide'}"):
                    st.markdown("\n".join(f"- {_md_escape(t)}" for t in lines) or "_No text_")
    elif ext == "csv":
        st.dataframe(pd.read_csv(io.BytesIO(lib.read(key)), nrows=1000), height=560,
                     alt=f"Contents of {name}")
    elif ext in ("png", "jpg", "jpeg", "gif", "webp"):
        st.image(lib.read(key), alt=f"Image {name}")
    elif ext in ("txt", "md", "json", "py"):
        text = lib.read(key)[:50_000].decode("utf-8", errors="replace")
        if ext == "md":
            st.markdown(text)
        else:
            st.code(text, language={"json": "json", "py": "python"}.get(ext))
    else:
        st.caption("No preview for this file type. Download it to open.")


def _files_tab(lib: files.Library) -> None:
    table = lib.list_files()
    counts = table["Section"].value_counts()

    top1, top2, top3 = st.columns([4, 2, 1], vertical_alignment="bottom")
    with top1:
        section = st.segmented_control(
            "Section", ["All"] + files.SECTIONS, default="All", key="files_section",
            persist_state="page", label_visibility="collapsed",
            format_func=lambda s: f"{s} · {len(table) if s == 'All' else counts.get(s, 0)}",
        ) or "All"
    with top2:
        fq = st.text_input("Search files", key="files_query", persist_state="page",
                           placeholder="Search by name", icon=":material/search:",
                           label_visibility="collapsed")
    with top3:
        with st.popover("Upload", icon=":material/upload:", type="primary", width="stretch"):
            st.selectbox("Save to section", files.SECTIONS, key="upload_section",
                         index=files.SECTIONS.index(section) if section in files.SECTIONS
                         else 0)
            st.file_uploader("Files", accept_multiple_files=True,
                             key=f"uploader_{ss.upload_n}")
            st.button("Save to library", on_click=_save_uploads, args=(lib,),
                      type="primary", width="stretch")

    view = table if section == "All" else table[table["Section"] == section]
    if fq.strip():
        view = view[view["Name"].str.contains(fq.strip(), case=False, regex=False)]
    view = view.reset_index(drop=True)

    if table.empty:
        st.info("Use **Upload** to add valuations, reports, decks, models and research.",
                title="Your library is empty", icon=":material/folder_open:")
        return

    left, right = st.columns([1.6, 1], gap="large")
    with left:
        ev = st.dataframe(
            view.drop(columns=["Key", "Bytes"]), hide_index=True, on_select="rerun",
            selection_mode="single-row", key=f"files_table_{ss.files_ver}",
            height=min(38 + 35 * max(len(view), 1), 520),
            column_config={"Modified": st.column_config.DatetimeColumn(
                format="MMM D, YYYY h:mm a")},
            alt="Files in your library",
        )
        st.caption("Select a file to preview it.")

    rows = [i for i in ev.selection.rows if i < len(view)]
    sel = view.iloc[rows[0]] if rows else None
    with right:
        if sel is None:
            st.caption("No file selected.")
        else:
            key = sel["Key"]
            with st.container(border=True):
                st.markdown(f"**{_md_escape(sel['Name'])}**")
                st.caption(f"{sel['Section']} · {sel['Type']} · {sel['Size']} · "
                           f"modified {sel['Modified']:%b %d, %Y %H:%M}")
                st.download_button("Download", lib.read(key), file_name=sel["Name"],
                                   icon=":material/download:", width="stretch")
                m1, m2 = st.columns([2, 1], vertical_alignment="bottom")
                dest = m1.selectbox("Move to", [s for s in files.SECTIONS
                                                if s != sel["Section"]], key=f"move_{key}")
                if m2.button("Move", width="stretch", key="files_move"):
                    lib.move(key, dest)
                    _files_changed(f"Moved to {dest}")
                    st.rerun()
                r1, r2 = st.columns([2, 1], vertical_alignment="bottom")
                new_name = r1.text_input("Rename", value=sel["Name"], key=f"rename_{key}")
                if r2.button("Rename", width="stretch", key="files_rename"):
                    lib.rename(key, new_name)
                    _files_changed("Renamed")
                    st.rerun()
                if st.button("Delete", icon=":material/delete:", width="stretch",
                             key="files_delete"):
                    _confirm_delete(lib, key, sel["Name"])

    if sel is not None:
        st.subheader("Preview")
        _preview(lib, sel)


if tab_files.open:
    with tab_files:
        if AUTH_ENABLED and not SIGNED_IN:
            st.info("Sign in to save valuations, reports and decks to your own private "
                    "library.", title="Sign in to use Files", icon=":material/lock:")
            _sign_in_buttons("files")
        elif (library := _open_library()) is not None:
            _files_tab(library)

if tab_account.open:
    with tab_account:
        if not AUTH_ENABLED:
            st.info("Accounts aren't set up yet, so the app runs in single-user mode and "
                    "files are saved on this computer. Before you put the site online, set "
                    "up sign-in so each person gets their own private library.",
                    title="Single-user mode", icon=":material/person:")
            with st.expander("How to turn on accounts"):
                st.markdown(
                    "1. Create an OpenID Connect app with Google, Microsoft, Auth0 or Okta. "
                    "Set its redirect URL to `https://<your-site>/oauth2callback` "
                    "(`http://localhost:8501/oauth2callback` for local testing).\n"
                    "2. Add the credentials to `.streamlit/secrets.toml` "
                    "(see `secrets.toml.example`).\n"
                    "3. For a live site, also add a `[storage]` bucket. Most hosts wipe "
                    "their local disk on restart, which would delete users' files.\n"
                    "4. Run `pip install -r requirements.txt` and restart the app.")
        elif not SIGNED_IN:
            st.subheader("Sign in")
            st.caption("Your files are private to your account. We only receive your name "
                       "and email from the sign-in provider; no password is stored here.")
            _sign_in_buttons("account")

        if not AUTH_ENABLED or SIGNED_IN:
            lib = _open_library()
            with st.container(border=True):
                if SIGNED_IN:
                    a1, a2 = st.columns([4, 1], vertical_alignment="center")
                    a1.markdown(f"**{st.user.get('name') or 'Signed in'}**  \n"
                                f":gray[{st.user.get('email', '')}]")
                    if a2.button("Sign out", icon=":material/logout:", width="stretch"):
                        st.logout()
                if lib is not None:
                    used = lib.used_bytes()
                    st.markdown(f"**Storage** · {lib.store.kind}")
                    st.progress(min(used / files.QUOTA_BYTES, 1.0),
                                text=f"{files.human_size(used)} of "
                                     f"{config.FILE_QUOTA_MB:,} MB used")
                    b1, b2 = st.columns(2)
                    if b1.button("Prepare download of all files", icon=":material/archive:",
                                 width="stretch", disabled=used == 0):
                        ss.export_zip = lib.export_zip()
                    if ss.get("export_zip"):
                        b1.download_button("Download .zip", ss.export_zip,
                                           file_name="quant-terminal-files.zip",
                                           icon=":material/download:", width="stretch",
                                           on_click="ignore")
                    if b2.button("Delete all my files", icon=":material/delete_forever:",
                                 width="stretch", disabled=used == 0):
                        _confirm_delete_all(lib)
                    if isinstance(lib.store, files.LocalStore) and AUTH_ENABLED:
                        st.caption(":orange[Files are on this server's disk. Configure "
                                   "[storage] before going live so they survive restarts.]")

# ===========================================================================
# BACKTEST LAB
# ===========================================================================
api_key = claude_assist.get_api_key(st.secrets if hasattr(st, "secrets") else None)


def _load_template() -> None:
    ss.strategy_code = backtest.TEMPLATES[ss.template_choice]
    ss.claude_note = ""
    ss.claude_error = ""


def _ask_claude() -> None:
    ss.claude_error = ""
    req = ss.get("claude_request", "").strip()
    if not req:
        ss.claude_error = "Describe a strategy or a change first."
        return
    try:
        df = data.get_history(ss.bt_ticker.strip().upper(), ss.bt_period)
        current = ss.strategy_code if ss.get("refine_existing") else None
        note, code = claude_assist.write_strategy(req, ss.bt_ticker, df, current,
                                                  config.CLAUDE_MODEL, api_key)
        if not code:
            ss.claude_error = "Claude didn't return a code block. Try rephrasing."
            ss.claude_note = note
            return
        ss.strategy_code = code
        ss.claude_note = note
    except Exception as e:  # surface API/config errors in the UI
        ss.claude_error = str(e)


with tab_bt:
    left, right = st.columns([1.1, 2], gap="large")

    with left:
        st.subheader("Setup")
        c1, c2 = st.columns(2)
        c1.text_input("Ticker", value=ss.selected, key="bt_ticker")
        c2.selectbox("History", ["1y", "2y", "5y", "10y", "max"], index=2, key="bt_period")
        c3, c4 = st.columns(2)
        cost_bps = c3.number_input("Cost (bps / trade)", 0.0, 100.0, 5.0, 0.5)
        capital = c4.number_input("Starting capital ($)", 1_000.0, 10_000_000.0, 10_000.0, 1_000.0)

        st.subheader("Strategy")
        t1, t2 = st.columns([3, 1])
        t1.selectbox("Template", list(backtest.TEMPLATES), key="template_choice",
                     label_visibility="collapsed")
        t2.button("Load", on_click=_load_template, width="stretch")

        with st.container(border=True):
            st.markdown("**Ask Claude**")
            st.text_area("Describe a strategy or a change",
                         key="claude_request", height=90,
                         placeholder="e.g. Go long when price closes above the 200-day SMA and "
                                     "RSI(2) is below 10; exit after 5 days or when RSI(2) > 70.")
            st.checkbox("Modify the current code instead of starting fresh", key="refine_existing")
            st.button("Generate with Claude", on_click=_ask_claude, type="primary",
                      width="stretch", disabled=not api_key)
            if not api_key:
                st.caption("Add ANTHROPIC_API_KEY to .streamlit/secrets.toml to enable this.")
            if ss.claude_error:
                st.error(ss.claude_error)
            if ss.claude_note:
                st.info(ss.claude_note)

        st.text_area("Strategy code (editable; review before running)",
                     key="strategy_code", height=300)
        run = st.button("Run backtest", type="primary", width="stretch")

    with right:
        if run:
            ss.bt_review = ""
            ticker = ss.bt_ticker.strip().upper()
            try:
                df = data.get_history(ticker, ss.bt_period)
                fn = backtest.load_strategy(ss.strategy_code)
                res = backtest.run_backtest(df, fn, cost_bps=cost_bps, initial=capital)
                ss.bt_result = {"ticker": ticker, "df": df, "res": res,
                                "code": ss.strategy_code, "cost": cost_bps}
            except Exception as e:
                ss.bt_result = None
                st.error(f"Backtest failed: {e}")

        out = ss.bt_result
        if out is None:
            st.info("Load a template or ask Claude for a strategy, then **Run backtest**.")
        else:
            res, df = out["res"], out["df"]
            st.subheader(f"Results · {out['ticker']}  "
                         f"({df.index[0]:%b %Y} – {df.index[-1]:%b %Y})")

            keys = ["Total return", "CAGR", "Sharpe", "Max drawdown", "Exposure",
                    "Position changes"]
            cols = st.columns(len(keys))
            for col, k in zip(cols, keys):
                bench = res.benchmark_metrics.get(k)
                delta = None
                if k in ("Total return", "CAGR", "Sharpe") and bench is not None:
                    delta = f"B&H {backtest.format_metric(k, bench)}"
                col.metric(k, backtest.format_metric(k, res.metrics[k]), delta,
                           delta_color="off", delta_arrow="off")

            st.plotly_chart(charts.backtest_chart(df, res.positions, res.equity, res.benchmark),
                            width="stretch", config={"displaylogo": False})

            with st.expander("All metrics vs. buy & hold"):
                table = pd.DataFrame({
                    "Strategy": {k: backtest.format_metric(k, v) for k, v in res.metrics.items()},
                    "Buy & hold": {k: backtest.format_metric(k, v)
                                   for k, v in res.benchmark_metrics.items()},
                })
                st.dataframe(table, width="stretch")

            if st.button("Ask Claude to review these results", disabled=not api_key):
                with st.spinner("Claude is reviewing…"):
                    try:
                        ss.bt_review = claude_assist.review_backtest(
                            out["ticker"], df, out["code"], res.metrics,
                            res.benchmark_metrics, out["cost"], config.CLAUDE_MODEL, api_key)
                    except Exception as e:
                        st.error(str(e))
            if ss.bt_review:
                with st.container(border=True):
                    st.markdown(ss.bt_review)

            st.caption("Positions are applied on the bar after the signal (no look-ahead). "
                       "Costs are charged per unit of position change. Backtests are research, "
                       "not a forecast of future returns.")
