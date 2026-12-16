"""
Plotly chart that updates in place.

st.plotly_chart rebuilds the whole chart whenever its data changes, which throws away
the user's zoom and drawings on every live price update. This component keeps one chart
alive and redraws only what changed. Zoom, pan and drawings are kept for as long as
``layout.uirevision`` stays the same (for example, same symbol and period).
"""
from __future__ import annotations

import json

import plotly.graph_objects as go
import streamlit as st
from plotly.offline import get_plotlyjs_version

# Same plotly.js version as the installed Python package, so figures always match.
_PLOTLY_JS = f"https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"

_JS = """
let loading;
function loadPlotly(url) {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  loading ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = url;
    s.onload = () => resolve(window.Plotly);
    s.onerror = () => { loading = undefined; s.remove(); reject(new Error("load failed")); };
    document.head.appendChild(s);
  });
  return loading;
}

const FULLSCREEN_ICON = {
  width: 24, height: 24,
  path: "M3 3h7v2H5v5H3zM14 3h7v7h-2V5h-5zM3 14h2v5h5v2H3zM19 14h2v7h-7v-2h5z",
};
const charts = new WeakMap();

async function draw(el, chart) {
  // One redraw at a time, and never while the user is dragging or drawing.
  if (chart.drawing || chart.pointerDown || !chart.next) return;
  chart.drawing = true;
  const { spec, config, url } = chart.next;
  chart.next = null;
  try {
    const Plotly = await loadPlotly(url);
    if (chart.removed) return;
    const fig = JSON.parse(spec);
    const own = fig.layout.shapes ?? [];
    const ownCount = own.length;
    // Shapes the user drew sit after the figure's own ones; carry them over.
    const sameView = chart.revision === fig.layout.uirevision;
    const drawn = sameView ? (el.layout?.shapes ?? []).slice(chart.ownShapes) : [];
    fig.layout.shapes = [...own, ...drawn];
    if (!sameView) chart.zoomed.clear();
    const view = {};
    for (const name of chart.zoomed) {
      const range = el._fullLayout?.[name]?.range;
      if (range && fig.layout[name]) view[name + ".range"] = [...range];
    }
    fig.layout.font = { ...fig.layout.font, family: getComputedStyle(el).fontFamily };
    chart.height = fig.layout.height;
    if (document.fullscreenElement === el) fig.layout.height = window.innerHeight;
    const cfg = JSON.parse(config);
    cfg.responsive = true;
    cfg.modeBarButtonsToAdd = [...(cfg.modeBarButtonsToAdd ?? []), {
      name: "fullscreen", title: "Full screen", icon: FULLSCREEN_ICON,
      click: () => document.fullscreenElement ? document.exitFullscreen()
                                              : el.requestFullscreen(),
    }];
    if (!chart.revision) el.textContent = "";
    chart.revision = fig.layout.uirevision;
    chart.ownShapes = ownCount;
    const done = Plotly.react(el, fig.data, fig.layout, cfg);
    // Put the user's zoom back as a separate step, so that "Reset axes" still returns to
    // the full view rather than to the zoomed one.
    if (Object.keys(view).length) await Plotly.relayout(el, view);
    await done;
    if (!chart.listening) {
      chart.listening = true;
      // Remember which axes the user zoomed or panned; a double-click reset clears them.
      el.on("plotly_relayout", (change) => {
        for (const key of Object.keys(change ?? {})) {
          const m = key.match(/^([xy]axis\\d*)\\.(range|autorange)/);
          if (!m) continue;
          if (m[2] === "range") chart.zoomed.add(m[1]);
          else chart.zoomed.delete(m[1]);
        }
      });
    }
  } catch (e) {
    console.error("live chart:", e);
    if (!chart.revision) el.textContent = "Couldn't load the chart library. Check your connection, then refresh the page.";
  } finally {
    chart.drawing = false;
  }
  if (chart.next) draw(el, chart);
}

export default function ({ data, parentElement }) {
  const el = parentElement.querySelector(".live-chart");
  if (!el) return;
  let chart = charts.get(el);
  if (!chart) {
    chart = { pointerDown: false, drawing: false, zoomed: new Set() };
    charts.set(el, chart);
    const down = () => { chart.pointerDown = true; };
    const up = () => {
      if (!chart.pointerDown) return;
      chart.pointerDown = false;
      setTimeout(() => draw(el, chart), 100);  // let Plotly finish the drag first
    };
    const fullscreen = () => {
      if (chart.revision && window.Plotly) {
        const on = document.fullscreenElement === el;
        window.Plotly.relayout(el, { height: on ? window.innerHeight : chart.height });
      }
    };
    el.addEventListener("pointerdown", down, true);
    window.addEventListener("pointerup", up, true);
    window.addEventListener("pointercancel", up, true);
    el.addEventListener("fullscreenchange", fullscreen);
    chart.cleanup = () => {
      chart.removed = true;
      window.removeEventListener("pointerup", up, true);
      window.removeEventListener("pointercancel", up, true);
      if (window.Plotly) window.Plotly.purge(el);
      charts.delete(el);
    };
  }
  el.setAttribute("aria-label", data.alt);
  el.style.minHeight = data.height + "px";
  chart.next = data;
  draw(el, chart);
  return chart.cleanup;
}
"""

_COMPONENT = st.components.v2.component(
    "quant_terminal_live_chart",
    html='<div class="live-chart" role="figure"></div>',
    css=".live-chart {\n  width: 100%;\n}\n",
    js=_JS,
    isolate_styles=False,  # Plotly's own styles (toolbar, hover) live in the page head
)


def live_chart(fig: go.Figure, *, key: str, config: dict, alt: str) -> None:
    """Show ``fig``, updating the chart already on screen instead of replacing it."""
    _COMPONENT(
        key=key,
        data={"spec": fig.to_json(), "config": json.dumps(config), "url": _PLOTLY_JS,
              "height": fig.layout.height or 450, "alt": alt},
    )
