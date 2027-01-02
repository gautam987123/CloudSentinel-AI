"""
CloudSentinel-AI dashboard (Streamlit frontend), RGB fan edition.

Backend contract (unchanged):
    GET  /instances
    GET  /instances/{id}/latest
    GET  /instances/{id}/metrics?hours=N
    GET  /alerts?limit=N
    GET  /instances/{id}/forecast
    GET  /instances/{id}/cost?estimated_hours_at_risk=N
    POST /instances/{id}/diagnose

Place the RGB fan photo at:  dashboard/assets/rgb_fan.png
(or set CLOUDSENTINEL_FAN_IMAGE to another path).

How the fans work
-----------------
Every fan is a gauge. Its percentage comes from the API, and Python turns
that percentage into two CSS custom properties:

    --dur   seconds per full turn (smaller = faster)
    --c1/--c2  the RGB colours of the ring and the blade edges

CSS keyframes then spin the blades forever. Nothing here is hard coded:
when new metrics arrive the markup is rebuilt with new values.
"""

import base64
import html
import itertools
import os
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st


# ============================================================
# CONFIGURATION
# ============================================================

API_URL = os.getenv(
    "CLOUDSENTINEL_API_URL",
    "http://127.0.0.1:8000"
).rstrip("/")

FAN_IMAGE_PATH = Path(
    os.getenv(
        "CLOUDSENTINEL_FAN_IMAGE",
        Path(__file__).resolve().parent / "assets" / "rgb_fan.png"
    )
)

st.set_page_config(
    page_title="CloudSentinel AI",
    layout="wide",
    initial_sidebar_state="expanded"
)


# ============================================================
# DESIGN TOKENS
# ============================================================

CYAN = "#22d3ee"
BLUE = "#3b82f6"
PURPLE = "#8b5cf6"
GREEN = "#2ee67f"
ORANGE = "#ff9f1a"
RED = "#ff3b4e"

STATUS_COLORS = {"healthy": GREEN, "warning": ORANGE, "critical": RED}

METRIC_COLORS = {
    "cpu": CYAN,
    "memory": PURPLE,
    "disk": BLUE,
    "network_in": GREEN,
    "network_out": ORANGE,
}

# (warning, critical) thresholds; the same ones get_instance_status uses
THRESHOLDS = {"cpu": (70, 85), "memory": (80, 90), "disk": (75, 90)}

SEVERITY_COLORS = {}
for _name, _color in [("info", CYAN), ("warning", ORANGE), ("critical", RED)]:
    for _variant in (_name, _name.upper(), _name.capitalize()):
        SEVERITY_COLORS[_variant] = _color


# ------------------------------------------------------------
# Fan behaviour: percentage -> colour and rotation speed.
# Stops are (percentage, value). Values are blended between stops so the
# light and the speed glide instead of jumping at 30 / 60 / 80 %.
#
#   0-30   slow       cyan / blue
#   31-60  medium     green
#   61-80  fast       orange
#   81-100 very fast  red
# ------------------------------------------------------------

FAN_PRIMARY_STOPS = [
    (0, "#22d3ee"), (30, "#3b9dff"), (36, "#2ee67f"), (58, "#2ee67f"),
    (62, "#ff9f1a"), (74, "#ff9f1a"), (80, "#ff3b4e"), (100, "#ff2d46"),
]

FAN_SECONDARY_STOPS = [
    (0, "#3b82f6"), (30, "#8b5cf6"), (36, "#22d3ee"), (58, "#22d3ee"),
    (62, "#ffd23f"), (74, "#ff5a36"), (80, "#ff2e93"), (100, "#ff2e93"),
]

# Seconds per full turn at each percentage (lower is faster)
FAN_SPIN_STOPS = [(0, 9.0), (30, 4.6), (60, 2.2), (80, 1.0), (100, 0.42)]

IDLE_C1, IDLE_C2 = "#5b6472", "#39404b"


def _hex_to_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _blend(stops, value, is_color):
    """Linear interpolation between the two stops that surround `value`."""

    value = max(0.0, min(100.0, value))

    for (x0, v0), (x1, v1) in zip(stops, stops[1:]):

        if value <= x1:

            t = (value - x0) / (x1 - x0) if x1 > x0 else 0.0

            if is_color:
                a, b = _hex_to_rgb(v0), _hex_to_rgb(v1)
                return "#%02x%02x%02x" % tuple(
                    round(a[i] + (b[i] - a[i]) * t) for i in range(3)
                )

            return v0 + (v1 - v0) * t

    return stops[-1][1]


def clamp_pct(value):
    """Metric value -> float between 0 and 100 (bad input becomes 0)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0

    if number != number:  # NaN
        return 0.0

    return max(0.0, min(100.0, number))


def fan_color(pct):
    """(primary, secondary) RGB colours for a usage percentage."""
    return (
        _blend(FAN_PRIMARY_STOPS, pct, True),
        _blend(FAN_SECONDARY_STOPS, pct, True),
    )


def spin_seconds(pct):
    """Seconds per full rotation for a usage percentage."""
    return _blend(FAN_SPIN_STOPS, pct, False)


def load_band(pct):
    if pct <= 30:
        return "Slow"
    if pct <= 60:
        return "Medium"
    if pct <= 80:
        return "Fast"
    return "Very fast"


# ============================================================
# STREAMLIT VERSION COMPATIBILITY
# ============================================================

def _version_tuple():
    parts = []
    for piece in st.__version__.split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)


# Newer Streamlit replaced use_container_width with width="stretch".
STRETCH = (
    {"width": "stretch"}
    if _version_tuple() >= (1, 50)
    else {"use_container_width": True}
)


def make_columns(spec, **kwargs):
    """st.columns with vertical centring where this Streamlit supports it."""
    try:
        return st.columns(spec, vertical_alignment="center", **kwargs)
    except TypeError:
        return st.columns(spec, **kwargs)


# ============================================================
# FAN PHOTO ASSET
# ============================================================

@st.cache_resource(show_spinner=False)
def load_fan_image(path_string):
    """Return the fan photo as a data URI, or None if the file is missing."""

    path = Path(path_string)

    if not path.is_file():
        return None

    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"

    encoded = base64.b64encode(path.read_bytes()).decode("ascii")

    return f"data:{mime};base64,{encoded}"


FAN_URI = load_fan_image(str(FAN_IMAGE_PATH))
HAS_FAN = FAN_URI is not None

FAN_CSS_VALUE = f"url('{FAN_URI}')" if HAS_FAN else "none"

st.markdown(
    "<style>:root { --fan-img: " + FAN_CSS_VALUE + "; }</style>",
    unsafe_allow_html=True
)


# ============================================================
# STYLING
# ============================================================

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Barlow:wght@400;500;600&family=Rajdhani:wght@500;600;700&display=swap');

    @property --ang {
        syntax: '<angle>';
        inherits: false;
        initial-value: 0deg;
    }

    :root {
        --bg: #07080b;
        --panel: rgba(18, 20, 27, 0.72);
        --line: rgba(255, 255, 255, 0.07);
        --line-2: rgba(255, 255, 255, 0.13);
        --text: #e8eaf0;
        --muted: #8e95a3;
        --faint: #5f6674;
        --cyan: #22d3ee;
        --blue: #3b82f6;
        --purple: #8b5cf6;
        --green: #2ee67f;
        --orange: #ff9f1a;
        --red: #ff3b4e;
        --ui: 'Barlow', 'Segoe UI', system-ui, sans-serif;
        --disp: 'Rajdhani', 'Barlow', 'Segoe UI', sans-serif;
        --ease: cubic-bezier(0.22, 0.8, 0.3, 1);
        --glass: linear-gradient(180deg, rgba(25, 28, 37, 0.74), rgba(13, 15, 20, 0.78));
    }

    /* ---------- Motion ---------- */

    @keyframes slideR0 { from { opacity: 0; transform: translateX(32px); } }
    @keyframes slideR1 { from { opacity: 0; transform: translateX(32px); } }
    @keyframes slideL0 { from { opacity: 0; transform: translateX(-32px); } }
    @keyframes slideL1 { from { opacity: 0; transform: translateX(-32px); } }
    @keyframes rise    { from { opacity: 0; transform: translateY(10px); } }
    @keyframes reveal  { from { opacity: 0; transform: translateX(24px); } }
    @keyframes fadein  { from { opacity: 0; } }
    @keyframes grow    { from { transform: scaleX(0); } }
    @keyframes spin    { to { transform: rotate(360deg); } }
    @keyframes marquee { to { transform: translate3d(-50%, 0, 0); } }
    @keyframes ang     { to { --ang: 360deg; } }
    @keyframes flow    { to { background-position: 200% 0; } }
    @keyframes scan    { from { left: -30%; } to { left: 100%; } }
    @keyframes beat {
        0%, 100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--c) 55%, transparent); }
        50%      { box-shadow: 0 0 0 6px color-mix(in srgb, var(--c) 0%, transparent); }
    }

    .enter  { animation: rise 0.5s var(--ease) backwards; }
    .reveal { animation: reveal 0.45s var(--ease) backwards; }

    /* ---------- Base ---------- */

    .stApp {
        background:
            radial-gradient(900px 420px at 85% -80px, rgba(139, 92, 246, 0.10), transparent 70%),
            radial-gradient(800px 380px at 5% -60px, rgba(34, 211, 238, 0.08), transparent 70%),
            linear-gradient(180deg, #0d0f13 0, #07080b 420px);
        color: var(--text);
    }

    .stApp,
    .stApp p,
    .stApp li,
    .stApp label,
    .stApp input,
    .stApp textarea,
    .stApp button,
    div[data-testid="stMarkdownContainer"] {
        font-family: var(--ui);
    }

    .stApp p, .stApp li { font-size: 0.98rem; }

    /* Slow RGB flow along the top edge */
    .stApp::before {
        content: "";
        position: fixed;
        top: 0; left: 0; right: 0;
        height: 2px;
        background: linear-gradient(90deg, #22d3ee, #3b82f6, #8b5cf6, #2ee67f, #22d3ee);
        background-size: 200% 100%;
        animation: flow 9s linear infinite;
        opacity: 0.8;
        z-index: 999999;
        pointer-events: none;
    }

    div[data-testid="stToolbar"],
    div[data-testid="stDecoration"],
    footer { display: none !important; }

    header[data-testid="stHeader"] { background: transparent; }

    section[data-testid="stMain"] { overflow-x: hidden; }

    .block-container {
        padding: 1.6rem 2.2rem 3rem 2.2rem;
        max-width: 1600px;
    }

    /* Keep the page steady while Streamlit reruns */
    .stApp [data-stale="true"] { opacity: 1 !important; transition: none !important; }

    h1, h2, h3, h4 {
        font-family: var(--disp) !important;
        font-weight: 600 !important;
        color: #f4f6fa !important;
        letter-spacing: 0.01em;
    }

    h3 { font-size: 1.15rem !important; }
    h4 { font-size: 1.05rem !important; }

    /* ---------- Fans ---------- */

    .fan {
        position: relative;
        width: min(var(--size, 120px), 100%);
        aspect-ratio: 1 / 1;
        flex: none;
    }

    .fan::before {
        content: "";
        position: absolute;
        inset: 10%;
        border-radius: 50%;
        box-shadow: 0 0 calc(var(--size, 120px) * 0.3) color-mix(in srgb, var(--c1) 40%, transparent);
        pointer-events: none;
    }

    .fan-svg { position: relative; display: block; width: 100%; height: 100%; }

    .fan-frame { fill: #0c0e12; stroke: rgba(255, 255, 255, 0.09); stroke-width: 1.2; }
    .fan-hole  { fill: #050607; stroke: rgba(255, 255, 255, 0.12); stroke-width: 1; }
    .fan-well  { fill: #06070a; stroke: rgba(255, 255, 255, 0.05); stroke-width: 1; }
    .fan-hub   { fill: #0b0d11; stroke: var(--c1); stroke-width: 1.6; }
    .fan-hubring { stroke: rgba(255, 255, 255, 0.1); stroke-width: 1; }
    .fan-blades path { stroke: var(--c1); stroke-opacity: 0.3; stroke-width: 1; }

    .fan-blades,
    .fan-ring { transform-origin: 100px 100px; }

    .fan-blades {
        animation: spin var(--dur, 4s) linear infinite;
        animation-delay: var(--delay, 0s);
        will-change: transform;
    }

    .fan-ring {
        animation: spin 7s linear infinite;
        animation-delay: var(--rdelay, 0s);
    }

    .fan.idle .fan-blades,
    .fan.idle .fan-ring { animation: none; }

    .fan-num {
        font-family: var(--disp);
        font-weight: 700;
        font-size: 27px;
        fill: #ffffff;
    }

    /* Photo version of the hero fan */
    .pfan { position: relative; width: min(var(--size, 300px), 100%); aspect-ratio: 1 / 1; flex: none; }

    .pfan::before {
        content: "";
        position: absolute;
        inset: 8%;
        border-radius: 50%;
        box-shadow: 0 0 90px color-mix(in srgb, var(--c1) 38%, transparent);
        pointer-events: none;
    }

    .pf-ring {
        position: absolute;
        inset: 0;
        border-radius: 50%;
        background: conic-gradient(var(--c1), var(--c2), var(--c1), var(--c2), var(--c1));
        -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 8px), #000 calc(100% - 7px));
        mask: radial-gradient(farthest-side, transparent calc(100% - 8px), #000 calc(100% - 7px));
        animation: spin 7s linear infinite;
        animation-delay: var(--rdelay, 0s);
    }

    .pf-photo {
        position: absolute;
        inset: 6%;
        border-radius: 50%;
        background: var(--fan-img) center / cover no-repeat, #0d0f12;
        animation: spin var(--dur, 4s) linear infinite;
        animation-delay: var(--delay, 0s);
        will-change: transform;
    }

    .pf-hub {
        position: absolute;
        inset: 35%;
        border-radius: 50%;
        display: flex;
        align-items: center;
        justify-content: center;
        background: rgba(7, 8, 11, 0.86);
        border: 1.5px solid var(--c1);
        font-family: var(--disp);
        font-weight: 700;
        font-size: calc(var(--size, 300px) * 0.115);
        color: #fff;
    }

    /* ---------- Sidebar ---------- */

    section[data-testid="stSidebar"] {
        background: #0a0b0e;
        border-right: 1px solid var(--line);
    }

    section[data-testid="stSidebar"][aria-expanded="true"] {
        min-width: 240px;
        max-width: 240px;
    }

    .brand {
        display: flex;
        align-items: center;
        gap: 12px;
        padding: 4px 0 18px 0;
        margin-bottom: 8px;
        border-bottom: 1px solid var(--line);
    }

    .brand .fan { --size: 44px; }

    .brand-name { font-family: var(--disp); font-weight: 700; font-size: 1.2rem; color: #fff; line-height: 1.1; letter-spacing: 0.02em; }
    .brand-tag  { color: var(--muted); font-size: 0.85rem; }

    section[data-testid="stSidebar"] div[role="radiogroup"] {
        flex-direction: column;
        flex-wrap: nowrap;
        gap: 2px;
    }

    section[data-testid="stSidebar"] label[data-baseweb="radio"],
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"] {
        width: 100%;
        padding: 10px 14px;
        background: transparent;
        border: none;
        border-left: 2px solid transparent;
        border-radius: 0 8px 8px 0;
        transition: background 0.2s ease, border-color 0.2s ease, transform 0.2s var(--ease);
    }

    section[data-testid="stSidebar"] label[data-baseweb="radio"] p,
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"] p {
        font-size: 0.98rem;
        font-weight: 500;
        color: var(--muted);
        transition: color 0.2s ease;
    }

    section[data-testid="stSidebar"] label[data-baseweb="radio"]:hover,
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"]:hover {
        background: rgba(255, 255, 255, 0.035);
        transform: translateX(3px);
    }

    section[data-testid="stSidebar"] label[data-baseweb="radio"]:hover p,
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"]:hover p { color: var(--text); }

    section[data-testid="stSidebar"] label[data-baseweb="radio"]:has(input:checked),
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"][data-selected="true"] {
        background: linear-gradient(90deg, rgba(34, 211, 238, 0.12), transparent);
        border-left-color: var(--cyan);
    }

    section[data-testid="stSidebar"] label[data-baseweb="radio"]:has(input:checked) p,
    section[data-testid="stSidebar"] label[data-testid="stRadioOption"][data-selected="true"] p {
        color: #fff;
    }

    .side-foot { color: var(--faint); font-size: 0.8rem; line-height: 1.6; margin-top: 18px; }

    .side-status {
        margin-top: 18px;
        padding-top: 16px;
        border-top: 1px solid var(--line);
        display: flex;
        gap: 10px;
        align-items: flex-start;
        color: var(--muted);
        font-size: 0.9rem;
        line-height: 1.4;
    }

    .side-status b { color: var(--text); font-weight: 500; }
    .side-status .sdot { margin-top: 5px; }

    /* ---------- Top bar ---------- */

    .tb-title { font-family: var(--disp); font-size: 1.7rem; font-weight: 700; color: #fff; line-height: 1.1; letter-spacing: 0.01em; }
    .tb-sub   { color: var(--muted); font-size: 0.92rem; margin-top: 2px; }

    .updated { text-align: right; color: var(--faint); font-size: 0.85rem; margin: -6px 0 10px 0; font-family: var(--disp); font-weight: 500; letter-spacing: 0.03em; }

    /* ---------- Marquee strip ---------- */

    .ticker {
        position: relative;
        overflow: hidden;
        margin: 14px 0 22px 0;
        padding: 11px 0;
        border: 1px solid var(--line);
        border-radius: 12px;
        background: var(--glass);
        pointer-events: none;
        -webkit-mask-image: linear-gradient(90deg, transparent, #000 5%, #000 95%, transparent);
        mask-image: linear-gradient(90deg, transparent, #000 5%, #000 95%, transparent);
    }

    .tk-track {
        display: flex;
        width: max-content;
        animation: marquee var(--tk-dur, 70s) linear infinite;
        animation-delay: var(--tk-delay, 0s);
        will-change: transform;
    }

    .tk-set { display: flex; flex: none; }

    .tk {
        display: inline-flex;
        align-items: center;
        gap: 9px;
        padding: 0 26px;
        white-space: nowrap;
    }

    .tk i {
        width: 7px; height: 7px;
        border-radius: 50%;
        background: var(--c);
        box-shadow: 0 0 9px var(--c);
    }

    .tk b { font-weight: 500; color: var(--muted); font-size: 0.9rem; }
    .tk em { font-style: normal; font-family: var(--disp); font-weight: 600; font-size: 1.1rem; color: #fff; }

    /* ---------- Shared building blocks ---------- */

    .panel {
        position: relative;
        background: var(--glass);
        border: 1px solid var(--line);
        border-radius: 14px;
        padding: 18px 22px;
        backdrop-filter: blur(10px);
        transition: border-color 0.25s ease, box-shadow 0.25s ease;
    }

    .panel:hover { border-color: var(--line-2); }

    .panel-h {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        margin-bottom: 4px;
    }

    .panel-t { font-family: var(--disp); font-size: 1.12rem; font-weight: 600; color: #fff; letter-spacing: 0.01em; }
    .lbl     { color: var(--muted); font-size: 0.86rem; }
    .num     { font-family: var(--disp); font-weight: 600; font-variant-numeric: tabular-nums; }

    /* Animated gradient border (a light that travels around the edge) */
    .gb::after,
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.ai-mark)::after {
        content: "";
        position: absolute;
        inset: 0;
        border-radius: inherit;
        padding: 1px;
        background: conic-gradient(from var(--ang), transparent 0 58%, var(--c1, var(--cyan)) 78%, var(--c2, var(--purple)) 90%, transparent 100%);
        -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
        -webkit-mask-composite: xor;
        mask-composite: exclude;
        animation: ang 7s linear infinite;
        pointer-events: none;
    }

    .sdot {
        display: inline-block;
        flex: none;
        width: 8px; height: 8px;
        border-radius: 50%;
        background: var(--c);
        box-shadow: 0 0 8px color-mix(in srgb, var(--c) 70%, transparent);
    }

    .sdot.live { animation: beat 1.8s ease-out infinite; }

    .chip {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        padding: 2px 10px;
        border: 1px solid var(--line-2);
        border-radius: 999px;
        font-size: 0.82rem;
        font-weight: 500;
        color: var(--muted);
        white-space: nowrap;
    }

    .chip.healthy  { color: var(--green);  border-color: rgba(46, 230, 127, 0.35); background: rgba(46, 230, 127, 0.08); }
    .chip.warning  { color: var(--orange); border-color: rgba(255, 159, 26, 0.38); background: rgba(255, 159, 26, 0.08); }
    .chip.critical { color: var(--red);    border-color: rgba(255, 59, 78, 0.4);   background: rgba(255, 59, 78, 0.09); }

    .sec { display: flex; align-items: center; gap: 12px; margin: 26px 0 14px 0; }
    .sec-bar { width: 4px; height: 30px; border-radius: 2px; background: linear-gradient(180deg, var(--cyan), var(--purple)); flex: none; }
    .sec-text { flex: 1; min-width: 0; }
    .sec-t { font-family: var(--disp); font-size: 1.35rem; font-weight: 700; color: #fff; line-height: 1.1; letter-spacing: 0.01em; }
    .sec-s { color: var(--muted); font-size: 0.9rem; }

    /* Meter: thin bar with threshold ticks */
    .meter { margin: 12px 0; }
    .meter-top { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
    .meter-top .l { color: var(--muted); font-size: 0.9rem; }
    .meter-top .v { color: #fff; font-size: 1.05rem; }

    .track { position: relative; height: 5px; background: rgba(255, 255, 255, 0.06); border-radius: 3px; }

    .track i {
        position: absolute; left: 0; top: 0; bottom: 0;
        border-radius: 3px;
        background: var(--m);
        box-shadow: 0 0 8px color-mix(in srgb, var(--m) 55%, transparent);
        transform-origin: left;
        animation: grow 0.8s var(--ease) backwards;
    }

    .track b { position: absolute; top: -2px; bottom: -2px; width: 1px; background: rgba(255, 255, 255, 0.22); }

    /* ---------- Hero ---------- */

    .hero {
        display: grid;
        grid-template-columns: auto minmax(0, 1.3fr) minmax(0, 0.9fr);
        gap: 40px;
        align-items: center;
        padding: 28px 36px;
        margin-bottom: 20px;
        background:
            radial-gradient(540px 330px at 15% 50%, color-mix(in srgb, var(--c1) 17%, transparent), transparent 70%),
            var(--glass);
    }

    .hero-fan { display: flex; justify-content: center; min-width: 0; }

    .hero-state { font-family: var(--disp); font-size: 2.1rem; font-weight: 700; margin: 2px 0 4px 0; line-height: 1.1; letter-spacing: 0.01em; }
    .hero-sub   { color: var(--muted); font-size: 0.98rem; margin-bottom: 16px; max-width: 60ch; }

    .hbar { display: flex; gap: 3px; height: 7px; border-radius: 4px; overflow: hidden; margin: 2px 0 14px 0; }
    .hbar i { display: block; min-width: 5px; border-radius: 2px; }

    .legend { display: flex; flex-wrap: wrap; gap: 8px 22px; color: var(--muted); font-size: 0.92rem; }
    .legend .sdot { margin-right: 7px; }
    .legend b { color: #fff; font-weight: 600; font-family: var(--disp); font-size: 1.05rem; }

    .busy { display: grid; gap: 14px; margin-top: 10px; }
    .busy .r { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px; align-items: baseline; }
    .busy .n { color: #fff; font-weight: 500; font-size: 0.95rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .busy .v { color: #fff; font-size: 1.05rem; }
    .busy .track { grid-column: 1 / -1; }

    /* ---------- Gauge cards (one fan per metric) ---------- */

    .gauges {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(215px, 1fr));
        gap: 16px;
        margin-bottom: 8px;
    }

    .gauges.small { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 0; }

    .gauge {
        position: relative;
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: 4px;
        padding: 20px 16px 16px 16px;
        border-radius: 14px;
        background:
            radial-gradient(200px 140px at 50% 28%, color-mix(in srgb, var(--c1) 11%, transparent), transparent 75%),
            var(--glass);
        border: 1px solid var(--line);
        transition: transform 0.3s var(--ease), border-color 0.3s ease, box-shadow 0.3s ease;
    }

    .gauge:hover {
        transform: translateY(-4px);
        border-color: color-mix(in srgb, var(--c1) 55%, transparent);
        box-shadow: 0 16px 36px rgba(0, 0, 0, 0.5), 0 0 28px color-mix(in srgb, var(--c1) 18%, transparent);
    }

    .gauge-val {
        font-family: var(--disp);
        font-weight: 700;
        font-size: 2.3rem;
        line-height: 1;
        color: #fff;
        margin-top: 10px;
        text-shadow: 0 0 22px color-mix(in srgb, var(--c1) 55%, transparent);
    }

    .gauge-val small { font-size: 1.1rem; color: var(--muted); margin-left: 2px; font-weight: 600; }
    .gauge-name { color: var(--text); font-size: 1rem; font-weight: 500; }
    .gauge-foot { display: flex; flex-direction: column; align-items: center; gap: 6px; margin-top: 4px; text-align: center; }

    .spin-chip {
        padding: 1px 10px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 500;
        color: var(--c1);
        border: 1px solid color-mix(in srgb, var(--c1) 45%, transparent);
        background: color-mix(in srgb, var(--c1) 9%, transparent);
    }

    .gauges.small .gauge { padding: 14px 10px 12px 10px; }
    .gauges.small .gauge-val { font-size: 1.7rem; margin-top: 6px; }

    /* ---------- Instance cards ---------- */

    .icard { display: flex; flex-direction: column; gap: 16px; }
    .ic-head { display: flex; align-items: center; gap: 12px; }
    .ic-head .n { font-family: var(--disp); font-weight: 600; font-size: 1.2rem; color: #fff; line-height: 1.1; }
    .ic-head .s { color: var(--muted); font-size: 0.82rem; }
    .ic-head .chip { margin-left: auto; }
    .ic-head > div { min-width: 0; }

    .ic-fans { display: grid; grid-template-columns: repeat(auto-fit, minmax(76px, 1fr)); gap: 8px; }

    .mini { display: flex; flex-direction: column; align-items: center; gap: 2px; }
    .mini-v { font-family: var(--disp); font-weight: 700; font-size: 1.2rem; color: #fff; margin-top: 4px; line-height: 1; }
    .mini-l { color: var(--muted); font-size: 0.8rem; }

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.icard) {
        transition: transform 0.28s var(--ease), border-color 0.28s ease, box-shadow 0.28s ease;
    }

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.icard):hover {
        transform: translateY(-4px);
        border-color: rgba(34, 211, 238, 0.4) !important;
        box-shadow: 0 16px 34px rgba(0, 0, 0, 0.5), 0 0 26px rgba(34, 211, 238, 0.1);
    }

    /* ---------- Alerts panel ---------- */

    .alist .ai {
        display: grid;
        grid-template-columns: 8px 1fr auto;
        gap: 12px;
        align-items: center;
        padding: 11px 0;
        border-top: 1px solid var(--line);
    }

    .alist .ai:first-child { border-top: none; }
    .alist .t { color: #fff; font-size: 0.95rem; font-weight: 500; }
    .alist .s { color: var(--muted); font-size: 0.82rem; }
    .alist .w { color: var(--faint); font-size: 0.92rem; font-family: var(--disp); font-weight: 500; }

    /* ---------- Key-value, tables, stat rows ---------- */

    dl.kv { margin: 6px 0 0 0; }
    dl.kv div { display: flex; justify-content: space-between; padding: 8px 0; border-top: 1px solid var(--line); }
    dl.kv dt { color: var(--muted); font-size: 0.92rem; }
    dl.kv dd { margin: 0; color: #fff; font-size: 1rem; font-family: var(--disp); font-weight: 600; }

    table.stbl { width: 100%; border-collapse: collapse; margin-top: 8px; border: none; background: transparent; }
    table.stbl th, table.stbl td { border-left: none; border-right: none; border-top: none; background: transparent; }
    table.stbl th { text-align: right; color: var(--faint); font-size: 0.8rem; font-weight: 500; padding: 6px 0; border-bottom: 1px solid var(--line); }
    table.stbl th:first-child, table.stbl td:first-child { text-align: left; }
    table.stbl td { text-align: right; padding: 9px 0; border-bottom: 1px solid var(--line); font-family: var(--disp); font-weight: 600; font-size: 1rem; color: #fff; }
    table.stbl td:first-child { font-family: var(--ui); font-weight: 400; color: var(--muted); font-size: 0.9rem; }

    .identity { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2.6fr); gap: 36px; align-items: center; margin-bottom: 18px; }
    .identity .name { font-family: var(--disp); font-size: 1.7rem; font-weight: 700; color: #fff; margin: 2px 0 4px 0; line-height: 1.1; }
    .identity .meta { color: var(--muted); font-size: 0.92rem; margin-bottom: 12px; }

    .statrow { display: flex; flex-wrap: wrap; margin-bottom: 18px; padding: 0; }
    .statrow .s { flex: 1 1 140px; padding: 16px 24px; border-right: 1px solid var(--line); }
    .statrow .s:last-child { border-right: none; }
    .statrow .v { font-family: var(--disp); font-weight: 700; font-size: 2rem; color: var(--c, #fff); margin-top: 2px; line-height: 1.1; text-shadow: 0 0 18px color-mix(in srgb, var(--c, #fff) 40%, transparent); }

    /* Cost tiles */
    .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 10px; }
    .tile { padding: 14px 16px; border-radius: 12px; border: 1px solid var(--line); background: rgba(255, 255, 255, 0.025); animation: reveal 0.45s var(--ease) backwards; }
    .tile-v { font-family: var(--disp); font-weight: 700; font-size: 1.7rem; color: #fff; line-height: 1.15; word-break: break-word; }

    .gfoot { display: flex; flex-direction: column; align-items: center; gap: 6px; }

    /* ---------- AI diagnosis ---------- */

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.ai-mark) {
        position: relative;
        background:
            radial-gradient(700px 260px at 100% 0%, rgba(139, 92, 246, 0.13), transparent 70%),
            radial-gradient(600px 240px at 0% 100%, rgba(34, 211, 238, 0.09), transparent 70%),
            var(--glass);
    }

    .ai-head { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; }
    .ai-title { font-family: var(--disp); font-size: 1.6rem; font-weight: 700; color: #fff; line-height: 1.1; letter-spacing: 0.01em; }

    .ai-scan { position: relative; height: 2px; margin: 12px 0 16px 0; overflow: hidden; border-radius: 2px; background: rgba(255, 255, 255, 0.06); }
    .ai-scan::after { content: ""; position: absolute; top: 0; bottom: 0; width: 30%; background: linear-gradient(90deg, transparent, var(--cyan), var(--purple), transparent); animation: scan 3.2s ease-in-out infinite; }

    .ai-summary { padding: 16px 20px; margin: 10px 0 16px 0; border-left: 3px solid var(--cyan); border-radius: 0 10px 10px 0; background: rgba(34, 211, 238, 0.05); color: var(--text); font-size: 1.02rem; line-height: 1.6; }

    .ai-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
    .ai-card { padding: 16px 20px; border-radius: 12px; border: 1px solid var(--line); background: rgba(255, 255, 255, 0.025); animation: reveal 0.5s var(--ease) backwards; }
    .ai-card:nth-child(2) { animation-delay: 0.08s; }
    .ai-card-t { font-family: var(--disp); font-size: 1.15rem; font-weight: 700; color: #fff; margin-bottom: 8px; }

    ul.dlist { list-style: none; margin: 0; padding: 0; }
    ul.dlist li { position: relative; padding: 8px 0 8px 18px; border-top: 1px solid var(--line); color: var(--text); font-size: 0.98rem; line-height: 1.5; }
    ul.dlist li:first-child { border-top: none; }
    ul.dlist li::before { content: ""; position: absolute; left: 0; top: 17px; width: 7px; height: 7px; border-radius: 2px; background: var(--k, var(--cyan)); box-shadow: 0 0 8px var(--k, var(--cyan)); }

    /* ---------- Controls ---------- */

    div[role="radiogroup"] { gap: 6px; flex-wrap: wrap; }

    label[data-baseweb="radio"],
    label[data-testid="stRadioOption"] {
        padding: 5px 14px;
        background: transparent;
        border: 1px solid var(--line-2);
        border-radius: 999px;
        cursor: pointer;
        transition: border-color 0.2s ease, background 0.2s ease, transform 0.15s ease;
    }

    label[data-baseweb="radio"] > div:first-child,
    label[data-testid="stRadioOption"] > div > div:first-child { display: none; }

    label[data-baseweb="radio"] p,
    label[data-testid="stRadioOption"] p { font-size: 0.9rem; font-weight: 500; color: var(--muted); }

    label[data-baseweb="radio"]:hover,
    label[data-testid="stRadioOption"]:hover { border-color: rgba(34, 211, 238, 0.5); }

    label[data-baseweb="radio"]:active,
    label[data-testid="stRadioOption"]:active { transform: scale(0.97); }

    label[data-baseweb="radio"]:has(input:checked),
    label[data-testid="stRadioOption"][data-selected="true"] {
        border-color: var(--cyan);
        background: rgba(34, 211, 238, 0.1);
    }

    label[data-baseweb="radio"]:has(input:checked) p,
    label[data-testid="stRadioOption"][data-selected="true"] p { color: #fff; }

    div[data-baseweb="tab-list"] { gap: 26px; border-bottom: 1px solid var(--line); }
    button[data-baseweb="tab"] { background: transparent; padding-left: 0; padding-right: 0; }
    button[data-baseweb="tab"] p { font-size: 0.95rem; font-weight: 500; color: var(--muted); transition: color 0.2s ease; }
    button[data-baseweb="tab"]:hover p { color: var(--text); }
    button[data-baseweb="tab"][aria-selected="true"] p { color: #fff; }
    div[data-baseweb="tab-highlight"] { background: linear-gradient(90deg, var(--cyan), var(--purple)); height: 2px; transition: all 0.3s var(--ease); }
    div[data-baseweb="tab-border"] { background: transparent; }
    div[data-baseweb="tab-panel"] { animation: reveal 0.4s var(--ease); }

    div[data-testid="stExpander"] details[open] > div { animation: reveal 0.35s var(--ease); }

    .stButton > button {
        font-size: 0.9rem;
        font-weight: 500;
        color: var(--text);
        background: rgba(255, 255, 255, 0.04);
        border: 1px solid var(--line-2);
        border-radius: 10px;
        padding: 0.42rem 0.95rem;
        transition: transform 0.15s var(--ease), border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
    }

    .stButton > button p { font-size: 0.9rem; font-weight: 500; }

    .stButton > button:hover {
        color: #fff;
        background: rgba(255, 255, 255, 0.07);
        border-color: rgba(34, 211, 238, 0.55);
        transform: translateY(-1px);
        box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35), 0 0 16px rgba(34, 211, 238, 0.12);
    }

    .stButton > button:active { transform: translateY(0) scale(0.97); box-shadow: none; }

    .stButton > button[kind="primary"],
    .stButton > button[data-testid="stBaseButton-primary"] {
        color: #04121a;
        background: linear-gradient(90deg, var(--cyan), var(--blue));
        border-color: transparent;
        font-weight: 600;
    }

    .stButton > button[kind="primary"]:hover,
    .stButton > button[data-testid="stBaseButton-primary"]:hover {
        color: #04121a;
        background: linear-gradient(90deg, #5fe3f7, #5b9bff);
        box-shadow: 0 6px 22px rgba(34, 211, 238, 0.3);
    }

    div[data-baseweb="select"] > div,
    div[data-baseweb="input"] > div {
        background-color: rgba(10, 11, 15, 0.8);
        border: 1px solid var(--line-2);
        border-radius: 10px;
        transition: border-color 0.2s ease;
    }

    div[data-baseweb="select"] > div:focus-within,
    div[data-baseweb="input"] > div:focus-within { border-color: var(--cyan); }

    /* Bordered containers become glass panels */
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--glass);
        border-color: var(--line) !important;
        border-radius: 14px !important;
    }

    div[data-testid="stPlotlyChart"] { animation: fadein 0.6s ease-out backwards; }

    div[data-testid="stDataFrame"] {
        border: 1px solid var(--line);
        border-radius: 12px;
        overflow: hidden;
        animation: fadein 0.5s ease-out backwards;
    }

    div[data-testid="stAlert"] { border-radius: 10px; border: 1px solid var(--line); }
    div[data-testid="stExpander"] { border: 1px solid var(--line); border-radius: 12px; }

    hr { border-color: var(--line); }

    :focus-visible { outline: 2px solid var(--cyan); outline-offset: 2px; }

    ::-webkit-scrollbar { width: 9px; height: 9px; }
    ::-webkit-scrollbar-track { background: #07080b; }
    ::-webkit-scrollbar-thumb { background: #262b33; border-radius: 6px; }
    * { scrollbar-color: #262b33 #07080b; }

    @media (max-width: 1100px) {
        .hero, .identity { grid-template-columns: 1fr; gap: 22px; padding: 22px; }
        .block-container { padding: 1.2rem 1rem 2.5rem 1rem; }
    }

    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after { animation: none !important; transition: none !important; }
    }
    </style>
    """,
    unsafe_allow_html=True
)


# ============================================================
# HTML HELPERS
# ============================================================

def esc(value):
    return html.escape(str(value))


def flat(markup):
    """Collapse HTML to one line so Markdown never treats it as a code block."""
    return "".join(line.strip() for line in markup.strip().splitlines())


def status_key(status):
    if "Critical" in status:
        return "critical"
    if "Warning" in status:
        return "warning"
    return "healthy"


def meter_color(kind, value):
    warn, crit = THRESHOLDS[kind]

    if value >= crit:
        return RED
    if value >= warn:
        return ORANGE
    return CYAN


def meter_html(label, value, kind):
    """Thin utilisation bar with warning/critical tick marks."""

    value = float(value)
    warn, crit = THRESHOLDS[kind]
    color = meter_color(kind, value)

    return (
        f'<div class="meter">'
        f'<div class="meter-top"><span class="l">{label}</span>'
        f'<span class="v num">{value:.1f}%</span></div>'
        f'<div class="track" style="--m:{color}">'
        f'<i style="width:{min(max(value, 0), 100):.1f}%"></i>'
        f'<b style="left:{warn}%"></b><b style="left:{crit}%"></b>'
        f'</div></div>'
    )


def chip_html(text, key="neutral"):
    return f'<span class="chip {key}">{esc(text)}</span>'


def fmt_time(value, fmt="%d %b %H:%M"):
    stamp = pd.to_datetime(value, errors="coerce", utc=True)
    return "" if pd.isna(stamp) else stamp.strftime(fmt)


def alert_sort_key(alert):
    stamp = pd.to_datetime(alert.get("timestamp"), errors="coerce", utc=True)
    return stamp if not pd.isna(stamp) else pd.Timestamp("1970-01-01", tz="UTC")


def _num(value):
    """Number or None (used for optional network fields)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return None if number != number else number


def compact(value):
    """12,345 -> 12.3k (network values have no unit in the API)."""
    value = float(value)

    for limit, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(value) >= limit:
            return f"{value / limit:.1f}{suffix}"

    return f"{value:.0f}"


def section_head(title, subtitle="", right=""):
    sub = f'<div class="sec-s">{esc(subtitle)}</div>' if subtitle else ""

    return flat(
        f'<div class="sec enter"><span class="sec-bar"></span>'
        f'<div class="sec-text"><div class="sec-t">{esc(title)}</div>{sub}</div>'
        f'{right}</div>'
    )


def page_updated_line():
    st.markdown(
        f'<div class="updated">Updated {datetime.now().strftime("%H:%M:%S")}</div>',
        unsafe_allow_html=True
    )


# ------------------------------------------------------------
# Fan builders
# ------------------------------------------------------------

_uid = itertools.count(1)

# One blade, pointing up from a hub centred on (100, 100). Nine copies, 40 deg apart.
_BLADE_PATH = "M92 74C92 52 98 34 118 18C133 32 128 56 108 74Z"

_BLADES = "".join(
    f'<path d="{_BLADE_PATH}" transform="rotate({index * 40} 100 100)"/>'
    for index in range(9)
)

_HOLES = "".join(
    f'<circle cx="{x}" cy="{y}" r="4" class="fan-hole"/>'
    for x, y in ((15, 15), (185, 15), (15, 185), (185, 185))
)


def fan_svg(pct, hub_text=False):
    """Gaming-fan artwork: frame, RGB ring, nine blades, hub (optionally with the %)."""

    uid = next(_uid)

    # A soft colour disc fades in above 50 % to suggest motion blur
    blur = max(0.0, (pct - 50.0) / 50.0) * 0.2

    label = (
        f'<text x="100" y="110" text-anchor="middle" class="fan-num">{pct:.0f}%</text>'
        if hub_text else ""
    )

    return (
        f'<svg class="fan-svg" viewBox="0 0 200 200" aria-hidden="true">'
        f'<defs>'
        f'<linearGradient id="csb{uid}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="#323845"/><stop offset="1" stop-color="#0f1217"/></linearGradient>'
        f'<linearGradient id="csr{uid}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" style="stop-color:var(--c1)"/>'
        f'<stop offset="0.5" style="stop-color:var(--c2)"/>'
        f'<stop offset="1" style="stop-color:var(--c1)"/></linearGradient>'
        f'</defs>'
        f'<rect x="2" y="2" width="196" height="196" rx="28" class="fan-frame"/>'
        f'{_HOLES}'
        f'<g class="fan-ring"><circle cx="100" cy="100" r="91" fill="none" '
        f'stroke="url(#csr{uid})" stroke-width="6"/></g>'
        f'<circle cx="100" cy="100" r="86" class="fan-well"/>'
        f'<g class="fan-blades" fill="url(#csb{uid})">{_BLADES}</g>'
        f'<circle cx="100" cy="100" r="84" fill="url(#csr{uid})" fill-opacity="{blur:.3f}"/>'
        f'<circle cx="100" cy="100" r="30" class="fan-hub"/>'
        f'<circle cx="100" cy="100" r="25" fill="none" class="fan-hubring"/>'
        f'{label}</svg>'
    )


def fan_vars(pct, size, idle=False):
    """Inline CSS custom properties that drive one fan."""

    now = time.time()

    if idle:
        c1, c2, duration = IDLE_C1, IDLE_C2, 4.0
    else:
        c1, c2 = fan_color(pct)
        duration = spin_seconds(pct)

    # A negative delay based on the wall clock keeps the blade angle
    # continuous when Streamlit rebuilds the markup during a live refresh.
    return (
        f"--c1:{c1};--c2:{c2};--dur:{duration:.3f}s;"
        f"--delay:{-(now % duration):.3f}s;--rdelay:{-(now % 7.0):.3f}s;"
        f"--size:{size}px"
    )


def fan_html(pct, size=120, hub_text=False, idle=False):
    pct = clamp_pct(pct)

    return (
        f'<div class="fan{" idle" if idle else ""}" style="{fan_vars(pct, size, idle)}">'
        f'{fan_svg(pct, hub_text)}</div>'
    )


def hero_fan_html(pct, size=300):
    """Your photo, spinning, inside an RGB ring. Falls back to the drawn fan."""

    pct = clamp_pct(pct)

    if not HAS_FAN:
        return fan_html(pct, size, hub_text=True)

    return (
        f'<div class="pfan" style="{fan_vars(pct, size)}">'
        f'<div class="pf-ring"></div><div class="pf-photo"></div>'
        f'<div class="pf-hub">{pct:.0f}%</div></div>'
    )


def gauge_card(label, pct, size=128, foot=""):
    """A fan with its percentage and spin band. pct=None shows an idle fan."""

    idle = pct is None
    value = 0.0 if idle else clamp_pct(pct)

    shown = "n/a" if idle else f'{value:.1f}<small>%</small>'
    band = "No data" if idle else f"{load_band(value)} spin"

    return flat(
        f'<div class="gauge enter" style="{fan_vars(value, size, idle)}">'
        f'{fan_html(value, size, idle=idle)}'
        f'<div class="gauge-val">{shown}</div>'
        f'<div class="gauge-name">{esc(label)}</div>'
        f'<div class="gauge-foot"><span class="spin-chip">{band}</span>{foot}</div>'
        f'</div>'
    )


def mini_fan_html(label, pct):
    pct = clamp_pct(pct)

    return (
        f'<div class="mini">{fan_html(pct, 76)}'
        f'<div class="mini-v">{pct:.0f}%</div>'
        f'<div class="mini-l">{esc(label)}</div></div>'
    )


# ------------------------------------------------------------
# Marquee strip
# ------------------------------------------------------------

TICKER_SECONDS = 70.0


def ticker_html(rows, alerts, online):
    """One continuous strip built from the live fleet snapshot."""

    items = []

    if rows is None:
        items.append((RED, "API", "unreachable"))

    elif not rows:
        items.append((ORANGE, "Instances", "none reporting"))

    else:
        count = len(rows)

        for label, column in (
            ("CPU load", "CPU (%)"),
            ("Memory load", "Memory (%)"),
            ("Disk load", "Disk (%)"),
        ):
            average = sum(row[column] for row in rows) / count
            items.append((fan_color(average)[0], label, f"{average:.1f}%"))

        counts = {"healthy": 0, "warning": 0, "critical": 0}

        for row in rows:
            counts[status_key(row["Status"])] += 1

        items.append((CYAN, "Instances", str(count)))
        items.append((GREEN, "Healthy", str(counts["healthy"])))
        items.append((ORANGE, "Warning", str(counts["warning"])))
        items.append((RED, "Critical", str(counts["critical"])))

    if alerts is not None:

        items.append((
            RED if any(
                str(a.get("severity", "")).lower() == "critical" for a in alerts
            ) else CYAN,
            "Alerts recorded",
            str(len(alerts))
        ))

        if alerts:
            newest = sorted(alerts, key=alert_sort_key, reverse=True)[0]
            severity = str(newest.get("severity", "")).lower()

            items.append((
                SEVERITY_COLORS.get(severity, CYAN),
                "Latest alert",
                f'{newest.get("metric", "")} on {newest.get("instance_id", "")}, {severity}'
            ))

    items.append((GREEN if online else RED, "API", "connected" if online else "unreachable"))

    one = "".join(
        f'<span class="tk" style="--c:{color}"><i></i><b>{esc(label)}</b><em>{esc(value)}</em></span>'
        for color, label, value in items
    )

    # Each half is repeated so it is wider than any screen; the track then
    # slides exactly half its width, which makes the loop seamless.
    half = f'<div class="tk-set">{one * 2}</div>'

    delay = -(time.time() % TICKER_SECONDS)

    return flat(
        f'<div class="ticker" aria-hidden="true">'
        f'<div class="tk-track" style="--tk-dur:{TICKER_SECONDS:.0f}s;--tk-delay:{delay:.3f}s">'
        f'{half}{half}</div></div>'
    )


# ------------------------------------------------------------
# Charts
# ------------------------------------------------------------

def style_fig(fig):
    """Apply the dark theme to any Plotly figure."""

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=[CYAN, PURPLE, BLUE, GREEN, ORANGE, RED],
        font=dict(family="Barlow, sans-serif", color="#9aa1ad", size=13),
        title_font=dict(family="Rajdhani, sans-serif", size=17, color="#f2f4f8"),
        margin=dict(l=8, r=8, t=48, b=8),
        legend=dict(bgcolor="rgba(0,0,0,0)"),
        transition=dict(duration=400, easing="cubic-in-out"),
        hoverlabel=dict(
            bgcolor="#0e1015",
            bordercolor="#2a2f37",
            font=dict(family="Rajdhani, sans-serif", color="#ffffff"),
        ),
    )

    fig.update_xaxes(gridcolor="rgba(255,255,255,0.05)", zeroline=False, linecolor="#1e2228")
    fig.update_yaxes(gridcolor="rgba(255,255,255,0.05)", zeroline=False, linecolor="#1e2228")

    return fig


def hex_to_rgba(hex_color, alpha):
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


# ============================================================
# API HELPERS (same endpoints and parameters as before)
# ============================================================

def api_get(endpoint, params=None):
    try:
        response = requests.get(
            f"{API_URL}{endpoint}",
            params=params,
            timeout=10
        )
        response.raise_for_status()
        return response.json()

    except requests.RequestException as error:
        st.error(f"API request failed: {error}")
        return None


def api_post(endpoint):
    try:
        response = requests.post(
            f"{API_URL}{endpoint}",
            timeout=60
        )
        response.raise_for_status()
        return response.json()

    except requests.HTTPError:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text

        st.error(f"API error ({response.status_code}): {detail}")
        return None

    except requests.RequestException as error:
        st.error(f"API request failed: {error}")
        return None


def get_instances():
    return api_get("/instances")


@st.cache_data(ttl=5, show_spinner=False)
def api_online(api_url):
    """Cheap connectivity check for the status indicators."""
    try:
        requests.get(f"{api_url}/instances", timeout=3).raise_for_status()
        return True
    except requests.RequestException:
        return False


@st.cache_data(ttl=4, show_spinner=False)
def fetch_alerts(api_url, limit):
    """Alert list for summaries (cached briefly so navigation stays quick)."""
    try:
        response = requests.get(
            f"{api_url}/alerts",
            params={"limit": limit},
            timeout=10
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None

@st.cache_data(ttl=5, show_spinner=False)
def fetch_container_status(api_url):
    """Fetch Phase 10 container and HTTP service health."""
    try:
        response = requests.get(
            f"{api_url}/container/status",
            timeout=5
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None


@st.cache_data(ttl=5, show_spinner=False)
def fetch_container_remediations(api_url, limit=10):
    """Fetch recent Phase 10 AI remediation history."""
    try:
        response = requests.get(
            f"{api_url}/container/remediations",
            params={"limit": limit},
            timeout=5
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None
def get_instance_status(cpu, memory, disk):

    if (
        cpu >= 85
        or memory >= 90
        or disk >= 90
    ):
        return "Critical"

    if (
        cpu >= 70
        or memory >= 80
        or disk >= 75
    ):
        return "Warning"

    return "Healthy"


@st.cache_data(ttl=4, show_spinner=False)
def fleet_snapshot(api_url):
    """Latest reading for every instance (cached 4s so filters feel instant)."""

    try:
        response = requests.get(f"{api_url}/instances", timeout=10)
        response.raise_for_status()
        instances = response.json()
    except requests.RequestException as error:
        return None, str(error)

    rows = []

    for instance in instances:

        instance_id = instance["instance_id"]

        try:
            response = requests.get(
                f"{api_url}/instances/{instance_id}/latest",
                timeout=10
            )
            response.raise_for_status()
            latest = response.json()
        except requests.RequestException:
            continue

        cpu = float(latest["cpu"])
        memory = float(latest["memory"])
        disk = float(latest["disk"])

        rows.append({
            "Instance ID": instance_id,
            "Name": instance["name"],
            "Type": instance["instance_type"],
            "CPU (%)": round(cpu, 2),
            "Memory (%)": round(memory, 2),
            "Disk (%)": round(disk, 2),
            "Network In": _num(latest.get("network_in")),
            "Network Out": _num(latest.get("network_out")),
            "Status": get_instance_status(cpu, memory, disk)
        })

    return rows, None


@st.cache_data(ttl=60, show_spinner=False)
def network_peak(api_url, instance_id):
    """Highest (in + out) seen in the last 24 hours, or None without network data."""

    try:
        response = requests.get(
            f"{api_url}/instances/{instance_id}/metrics",
            params={"hours": 24},
            timeout=10
        )
        response.raise_for_status()
        history = response.json()
    except requests.RequestException:
        return None

    totals = []

    for item in history:
        net_in = _num(item.get("network_in"))
        net_out = _num(item.get("network_out"))

        if net_in is None and net_out is None:
            continue

        totals.append((net_in or 0.0) + (net_out or 0.0))

    return max(totals) if totals else None


def network_pct(api_url, instance_id, net_in, net_out):
    """Network has no natural 100 %, so it is scaled against the 24h peak."""

    if net_in is None and net_out is None:
        return None

    peak = network_peak(api_url, instance_id)

    if not peak or peak <= 0:
        return None

    return min(100.0, ((net_in or 0.0) + (net_out or 0.0)) / peak * 100.0)


# ============================================================
# NAVIGATION STATE
# ============================================================

PAGES = ["Overview", "Instance Details", "Alerts", "Insights"]

PAGE_LABELS = {
    "Overview": "Overview",
    "Instance Details": "Instance details",
    "Alerts": "Alerts",
    "Insights": "Insights and AI",
}

if "page" not in st.session_state:
    st.session_state["page"] = "Overview"

# Fragment-triggered page jumps are consumed by the fragment itself;
# on a normal full run clear any leftover flag.
st.session_state.pop("_jump", None)


def goto_page(page_name, instance_id=None):
    """Button callback: switch page (optionally preselecting an instance)."""
    st.session_state["page"] = page_name

    if instance_id is not None:
        st.session_state["detail_instance"] = instance_id

    st.session_state["_jump"] = True


def rerun_app():
    try:
        st.rerun(scope="app")
    except TypeError:
        st.rerun()


def consume_jump():
    """Called at the top of every live fragment."""
    if st.session_state.pop("_jump", False):
        rerun_app()


# ============================================================
# SIDEBAR
# ============================================================

alert_snapshot = fetch_alerts(API_URL, 1000)

critical_total = sum(
    str(alert.get("severity", "")).lower() == "critical"
    for alert in (alert_snapshot or [])
)


def nav_label(name):
    label = PAGE_LABELS[name]

    if name == "Alerts" and critical_total:
        return f"{label}  ({critical_total})"

    return label


with st.sidebar:

    # Brand mark: a decorative fan (fixed colours and speed, not telemetry)
    st.markdown(
        flat(
            f"""
            <div class="brand">
                <div class="fan" style="--c1:{CYAN};--c2:{PURPLE};--dur:6s;--delay:0s;--rdelay:0s">{fan_svg(0)}</div>
                <div>
                    <div class="brand-name">CloudSentinel</div>
                    <div class="brand-tag">Infrastructure monitoring</div>
                </div>
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    page = st.radio(
        "Page",
        PAGES,
        key="page",
        format_func=nav_label,
        label_visibility="collapsed"
    )

    online = api_online(API_URL)

    st.markdown(
        flat(
            f"""
            <div class="side-status">
                <span class="sdot {'live' if online else ''}" style="--c:{GREEN if online else RED}"></span>
                <div><b>{'API connected' if online else 'API unreachable'}</b><br>
                {esc(API_URL.replace("http://", "").replace("https://", ""))}</div>
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    foot = "CloudSentinel AI | Phase 9<br>FastAPI, SQLite, Streamlit and Gemini AI"

    if not HAS_FAN:
        foot += "<br>Fan photo not found. Add dashboard/assets/rgb_fan.png"

    st.markdown(
        f'<div class="side-foot">{foot}</div>',
        unsafe_allow_html=True
    )


# ============================================================
# PAGE TRANSITION (slides in horizontally when the page changes)
# ============================================================

if "_nav_n" not in st.session_state:
    st.session_state["_nav_n"] = 0
    st.session_state["_nav_dir"] = "R"
    st.session_state["_last_page"] = None

last_page = st.session_state["_last_page"]

if last_page != page:
    st.session_state["_nav_n"] += 1
    st.session_state["_last_page"] = page
    st.session_state["_nav_dir"] = (
        "R"
        if last_page is None or PAGES.index(page) >= PAGES.index(last_page)
        else "L"
    )

# Switching between two identical keyframe names makes the browser
# restart the animation, and only when the page actually changes.
slide_name = f"slide{st.session_state['_nav_dir']}{st.session_state['_nav_n'] % 2}"

live_requested = bool(st.session_state.get("live", False))

# During live refresh, entrance animations would replay every few seconds.
# Only entrance effects are switched off here; the fans keep spinning.
quiet_css = (
    ".enter,.reveal,.tile,.ai-card,.track i,div[data-testid='stPlotlyChart'],"
    "div[data-testid='stVerticalBlockBorderWrapper']{animation:none !important;}"
    if live_requested else ""
)

st.markdown(
    f"""
    <style>
    div[data-testid="stMainBlockContainer"],
    .block-container {{
        animation: {slide_name} 0.45s cubic-bezier(0.22, 0.8, 0.3, 1) backwards;
    }}
    {quiet_css}
    </style>
    """,
    unsafe_allow_html=True
)


# ============================================================
# TOP BAR
# ============================================================

PAGE_SUBTITLES = {
    "Overview": "Fleet load, live instances and recent alerts",
    "Instance Details": "Metrics and history for one instance",
    "Alerts": "Detected anomalies and threshold breaches",
    "Insights": "Forecasting, cost impact and AI diagnosis",
}

title_col, status_col, live_col, refresh_col = make_columns([4.4, 2, 1.3, 1.1])

with title_col:
    st.markdown(
        flat(
            f'<div class="tb-title">{PAGE_LABELS[page]}</div>'
            f'<div class="tb-sub">{PAGE_SUBTITLES[page]}</div>'
        ),
        unsafe_allow_html=True
    )

with status_col:
    st.markdown(
        flat(
            f'<div style="display:flex;justify-content:flex-end">'
            f'{chip_html("API " + ("connected" if online else "unreachable"), "healthy" if online else "critical")}'
            f'</div>'
        ),
        unsafe_allow_html=True
    )

with live_col:
    toggle = getattr(st, "toggle", st.checkbox)
    live_mode = toggle(
        "Live",
        key="live",
        help="Refresh every page except Insights every 5 seconds."
    )

with refresh_col:
    if st.button("Refresh", **STRETCH):
        fleet_snapshot.clear()
        fetch_alerts.clear()
        api_online.clear()
        network_peak.clear()
        st.rerun()


def live_runner(body):
    """Run a page body as a self-refreshing fragment when Live is on."""

    if hasattr(st, "fragment"):
        return st.fragment(run_every=5 if live_mode else None)(body)

    return body


def ticker_body():
    """Marquee strip. Slides continuously and never captures the mouse."""

    rows, _error = fleet_snapshot(API_URL)

    st.markdown(
        ticker_html(rows, fetch_alerts(API_URL, 1000), api_online(API_URL)),
        unsafe_allow_html=True
    )


live_runner(ticker_body)()


# ============================================================
# PAGE 1: OVERVIEW
# ============================================================

def instance_card_html(row, net):
    key = status_key(row["Status"])
    color = STATUS_COLORS[key]

    fans = "".join(
        mini_fan_html(label, row[column])
        for label, column in (
            ("CPU", "CPU (%)"),
            ("Memory", "Memory (%)"),
            ("Disk", "Disk (%)"),
        )
    )

    if net is not None:
        fans += mini_fan_html("Network", net)

    return flat(
        f"""
        <div class="icard">
            <div class="ic-head">
                <span class="sdot {'live' if key == 'critical' else ''}" style="--c:{color}"></span>
                <div>
                    <div class="n">{esc(row["Name"])}</div>
                    <div class="s">{esc(row["Instance ID"])}  {esc(row["Type"])}</div>
                </div>
                {chip_html(key.capitalize(), key)}
            </div>
            <div class="ic-fans">{fans}</div>
        </div>
        """
    )


def overview_body():

    consume_jump()

    rows, error = fleet_snapshot(API_URL)

    page_updated_line()

    if rows is None:
        st.error(f"API request failed: {error}")
        return

    if not rows:
        st.warning("No instance data available.")
        return

    df = pd.DataFrame(rows)

    total = len(df)
    healthy = sum("Healthy" in s for s in df["Status"])
    warnings = sum("Warning" in s for s in df["Status"])
    critical = sum("Critical" in s for s in df["Status"])

    avg_cpu = float(df["CPU (%)"].mean())
    avg_memory = float(df["Memory (%)"].mean())
    avg_disk = float(df["Disk (%)"].mean())

    # Network load per instance (scaled to its own 24h peak), then the fleet mean
    net_by_id = {}

    for row in rows:
        net_by_id[row["Instance ID"]] = network_pct(
            API_URL, row["Instance ID"], row["Network In"], row["Network Out"]
        )

    valid_net = [v for v in net_by_id.values() if v is not None]
    avg_net = sum(valid_net) / len(valid_net) if valid_net else None

    # ------------------ Hero ------------------

    averages = {"CPU": avg_cpu, "Memory": avg_memory, "Disk": avg_disk}
    driver = max(averages, key=averages.get)
    load = averages[driver]

    if critical:
        state, state_color = "Attention required", RED
        summary = f"{critical} critical and {warnings} warning out of {total} instances."
    elif warnings:
        state, state_color = "Some instances need review", ORANGE
        summary = f"{warnings} warning out of {total} instances."
    else:
        state, state_color = "All instances healthy", GREEN
        summary = f"All {total} instances are within thresholds."

    bar = "".join(
        f'<i style="flex:{count};background:{color}"></i>'
        for count, color in ((healthy, GREEN), (warnings, ORANGE), (critical, RED))
        if count > 0
    )

    legend = "".join(
        f'<span><span class="sdot" style="--c:{color}"></span>{label} <b>{count}</b></span>'
        for label, count, color in (
            ("Healthy", healthy, GREEN),
            ("Warning", warnings, ORANGE),
            ("Critical", critical, RED),
        )
    )

    busiest = df.sort_values("CPU (%)", ascending=False).head(3)

    busy = "".join(
        f'<div class="r"><span class="n">{esc(item["Name"])}</span>'
        f'<span class="v num">{item["CPU (%)"]:.1f}%</span>'
        f'<div class="track" style="--m:{fan_color(item["CPU (%)"])[0]}">'
        f'<i style="width:{min(item["CPU (%)"], 100):.1f}%"></i></div></div>'
        for _, item in busiest.iterrows()
    )

    st.markdown(
        flat(
            f"""
            <div class="panel hero gb enter" style="{fan_vars(load, 300)}">
                <div class="hero-fan">{hero_fan_html(load, 300)}</div>
                <div>
                    <div class="lbl">Fleet load</div>
                    <div class="hero-state" style="color:{state_color}">{state}</div>
                    <div class="hero-sub">{summary} The hero fan follows average {driver.lower()} usage, the highest of the three.</div>
                    <div class="hbar">{bar}</div>
                    <div class="legend">{legend}</div>
                </div>
                <div>
                    <div class="lbl">Highest CPU</div>
                    <div class="busy">{busy}</div>
                </div>
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    # ------------------ Fan gauges ------------------

    net_foot = ""

    if avg_net is not None:
        net_foot = '<span class="lbl">Scaled to each instance\'s 24h peak</span>'

    st.markdown(
        flat(
            f"""
            <div class="gauges">
                {gauge_card("CPU usage", avg_cpu, 128, '<span class="lbl">Fleet average</span>')}
                {gauge_card("Memory usage", avg_memory, 128, '<span class="lbl">Fleet average</span>')}
                {gauge_card("Disk usage", avg_disk, 128, '<span class="lbl">Fleet average</span>')}
                {gauge_card("Network usage", avg_net, 128, net_foot) if avg_net is not None else ""}
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    # ------------------ Live infrastructure ------------------

    counts = {
        "All": total,
        "Healthy": healthy,
        "Warning": warnings,
        "Critical": critical
    }

    st.markdown(
        section_head(
            "Live infrastructure",
            "Each fan shows one metric of one instance. Open an instance for history."
        ),
        unsafe_allow_html=True
    )

    fleet_col, side_col = st.columns([2.6, 1], gap="large")

    with fleet_col:

        filter_col, sort_col = make_columns([3, 1.3])

        with filter_col:
            status_filter = st.radio(
                "Filter",
                list(counts),
                key="fleet_filter",
                horizontal=True,
                format_func=lambda name: f"{name}  {counts[name]}",
                label_visibility="collapsed"
            )

        with sort_col:
            sort_by = st.selectbox(
                "Sort",
                ["Severity", "CPU", "Memory", "Disk", "Name"],
                key="fleet_sort",
                format_func=lambda name: f"Sort by {name.lower()}",
                label_visibility="collapsed"
            )

        view = df.copy()

        if status_filter != "All":
            view = view[view["Status"].str.contains(status_filter)]

        severity_rank = {"critical": 0, "warning": 1, "healthy": 2}
        view["_rank"] = view["Status"].map(lambda s: severity_rank[status_key(s)])

        if sort_by == "Severity":
            view = view.sort_values(["_rank", "CPU (%)"], ascending=[True, False])
        elif sort_by == "CPU":
            view = view.sort_values("CPU (%)", ascending=False)
        elif sort_by == "Memory":
            view = view.sort_values("Memory (%)", ascending=False)
        elif sort_by == "Disk":
            view = view.sort_values("Disk (%)", ascending=False)
        else:
            view = view.sort_values("Name")

        records = view.to_dict("records")

        if not records:
            st.info("No instances match this filter.")

        for start in range(0, len(records), 2):

            card_cols = st.columns(2, gap="medium")

            for card_col, row in zip(card_cols, records[start:start + 2]):

                with card_col:

                    with st.container(border=True):

                        st.markdown(
                            instance_card_html(row, net_by_id.get(row["Instance ID"])),
                            unsafe_allow_html=True
                        )

                        st.button(
                            "Open",
                            key=f"inspect_{row['Instance ID']}",
                            on_click=goto_page,
                            args=("Instance Details", row["Instance ID"]),
                            **STRETCH
                        )

    # ------------------ Alerts panel ------------------

    with side_col:

        alerts = fetch_alerts(API_URL, 1000)

        items = ""
        header_count = ""
        glow = f"--c1:{CYAN};--c2:{PURPLE}"

        if alerts:

            if any(str(a.get("severity", "")).lower() == "critical" for a in alerts):
                glow = f"--c1:{RED};--c2:#ff2e93"
            elif any(str(a.get("severity", "")).lower() == "warning" for a in alerts):
                glow = f"--c1:{ORANGE};--c2:#ffd23f"

            latest_alerts = sorted(alerts, key=alert_sort_key, reverse=True)[:6]

            for alert in latest_alerts:

                severity = str(alert.get("severity", "")).lower()
                color = SEVERITY_COLORS.get(severity, CYAN)
                reason = str(alert.get("reason", "") or "")

                if len(reason) > 52:
                    reason = reason[:49] + "..."

                items += (
                    f'<div class="ai">'
                    f'<span class="sdot" style="--c:{color}"></span>'
                    f'<div><div class="t">{esc(alert.get("metric", ""))} on '
                    f'{esc(alert.get("instance_id", ""))}</div>'
                    f'<div class="s">{esc(severity.capitalize())}'
                    f'{" | " + esc(reason) if reason else ""}</div></div>'
                    f'<span class="w">{fmt_time(alert.get("timestamp"), "%H:%M")}</span>'
                    f'</div>'
                )

            header_count = chip_html(f"{len(alerts)} recorded")

        elif alerts is None:
            items = '<div class="lbl" style="padding:12px 0">Alerts are unavailable.</div>'

        else:
            items = '<div class="lbl" style="padding:12px 0">No alerts recorded.</div>'

        st.markdown(
            flat(
                f"""
                <div class="panel gb enter" style="{glow}">
                    <div class="panel-h"><span class="panel-t">Recent alerts</span>{header_count}</div>
                    <div class="alist">{items}</div>
                </div>
                """
            ),
            unsafe_allow_html=True
        )

        st.write("")

        st.button(
            "View all alerts",
            key="view_all_alerts",
            on_click=goto_page,
            args=("Alerts",),
            **STRETCH
        )

    # ------------------ Chart and table ------------------

    st.write("")

    chart_tab, table_tab = st.tabs(["Resource utilization", "Data table"])

    with chart_tab:

        chart_df = df.melt(
            id_vars=["Instance ID"],
            value_vars=["CPU (%)", "Memory (%)", "Disk (%)"],
            var_name="Resource",
            value_name="Usage"
        )

        fig = px.bar(
            chart_df,
            x="Instance ID",
            y="Usage",
            color="Resource",
            barmode="group",
            title="Resource usage across instances",
            color_discrete_map={
                "CPU (%)": METRIC_COLORS["cpu"],
                "Memory (%)": METRIC_COLORS["memory"],
                "Disk (%)": METRIC_COLORS["disk"]
            }
        )

        fig.update_traces(marker_line_width=0)

        fig.update_layout(
            yaxis_title="Usage (%)",
            xaxis_title="Instance",
            yaxis_range=[0, 100],
            height=360
        )

        style_fig(fig)

        st.plotly_chart(fig, theme=None, **STRETCH)

    with table_tab:
        st.dataframe(df, hide_index=True, **STRETCH)
            # Phase 10: Container self-healing
    container_recovery_body()
# ============================================================
# PHASE 10: CONTAINER SELF-HEALING
# ============================================================

def container_recovery_body():

    status = fetch_container_status(API_URL)
    remediations = fetch_container_remediations(API_URL, 10)

    st.markdown(
        section_head(
            "Self-Healing Infrastructure",
            "Local container monitoring and AI-powered automatic recovery."
        ),
        unsafe_allow_html=True
    )

    if status is None:
        st.warning("Container status is unavailable. Check the backend.")
    else:

        container_state = str(
            status.get("container_status", "UNKNOWN")
        ).upper()

        http_state = str(
            status.get("http_status", "UNKNOWN")
        ).upper()

        container_color = (
            "healthy" if container_state == "RUNNING" else "critical"
        )

        http_color = (
            "healthy" if http_state == "HEALTHY" else "critical"
        )

        col1, col2 = st.columns(2, gap="medium")

        with col1:
            st.markdown(
                f"""
                <div class="panel enter">
                    <div class="lbl">CONTAINER STATUS</div>
                    <div class="hero-state">{esc(container_state)}</div>
                    <div class="meta">cs-server-01</div>
                    {chip_html(container_state, container_color)}
                </div>
                """,
                unsafe_allow_html=True
            )

        with col2:
            st.markdown(
                f"""
                <div class="panel enter">
                    <div class="lbl">HTTP SERVICE</div>
                    <div class="hero-state">{esc(http_state)}</div>
                    <div class="meta">HTTP port 8080</div>
                    {chip_html(http_state, http_color)}
                </div>
                """,
                unsafe_allow_html=True
            )

    st.write("")

    st.markdown(
        section_head(
            "AI Remediation History",
            "Recent automatic recovery actions and their verification results."
        ),
        unsafe_allow_html=True
    )

    if remediations is None:
        st.warning("Remediation history is unavailable.")
        return

    if not remediations:
        st.info("No remediation records found.")
        return

    history_df = pd.DataFrame(remediations)

    display_columns = [
        "id",
        "instance_id",
        "action",
        "severity",
        "status",
        "message",
        "timestamp"
    ]

    display_columns = [
        column for column in display_columns
        if column in history_df.columns
    ]

    st.dataframe(
        history_df[display_columns],
        hide_index=True,
        **STRETCH
    )

# ============================================================
# PAGE 2: INSTANCE DETAILS
# ============================================================

def details_body():

    consume_jump()

    instances = get_instances()

    if not instances:
        st.warning("Unable to retrieve instances.")
        return

    instance_ids = [
        instance["instance_id"]
        for instance in instances
    ]

    lookup = {
        instance["instance_id"]: instance
        for instance in instances
    }

    if st.session_state.get("detail_instance") not in instance_ids:
        st.session_state["detail_instance"] = instance_ids[0]

    pick_col, range_col, _gap = make_columns([1.3, 2.4, 2])

    with pick_col:
        selected_instance = st.selectbox(
            "Instance",
            instance_ids,
            key="detail_instance",
            label_visibility="collapsed"
        )

    with range_col:
        time_range = st.radio(
            "Time range",
            [1, 6, 12, 24],
            key="detail_hours",
            horizontal=True,
            format_func=lambda x: f"Last {x}h",
            label_visibility="collapsed"
        )

    page_updated_line()

    metrics = api_get(
        f"/instances/{selected_instance}/metrics",
        params={"hours": time_range}
    )

    alerts = api_get(
        "/alerts",
        params={"limit": 1000}
    )

    if not metrics:
        st.warning(
            "No historical metrics available for this time range."
        )
        return

    df = pd.DataFrame(metrics)

    df["timestamp"] = pd.to_datetime(
        df["timestamp"],
        errors="coerce",
        utc=True
    )

    df = df.dropna(subset=["timestamp"]).sort_values("timestamp")

    latest = api_get(
        f"/instances/{selected_instance}/latest"
    )

    chart_metrics = {
        "cpu": "CPU usage (%)",
        "memory": "Memory usage (%)",
        "disk": "Disk usage (%)",
        "network_in": "Network in",
        "network_out": "Network out"
    }

    instance_alerts = []

    if alerts:
        instance_alerts = [
            alert for alert in alerts
            if alert["instance_id"] == selected_instance
        ]

    critical_alerts = sum(
        str(a["severity"]).lower() == "critical"
        for a in instance_alerts
    )

    # ------------------ Identity and live fans ------------------

    info = lookup.get(selected_instance, {})

    if latest:

        cpu = float(latest["cpu"])
        memory = float(latest["memory"])
        disk = float(latest["disk"])

        key = status_key(get_instance_status(cpu, memory, disk))

        net_in = _num(latest.get("network_in"))
        net_out = _num(latest.get("network_out"))

        if net_in is None and net_out is None and not df.empty:
            if "network_in" in df.columns:
                net_in = _num(df["network_in"].iloc[-1])
            if "network_out" in df.columns:
                net_out = _num(df["network_out"].iloc[-1])

        net = network_pct(API_URL, selected_instance, net_in, net_out)

        fans = (
            gauge_card("CPU usage", cpu, 112)
            + gauge_card("Memory usage", memory, 112)
            + gauge_card("Disk usage", disk, 112)
        )

        if net is not None:
            fans += gauge_card(
                "Network usage",
                net,
                112,
                f'<span class="lbl">In {compact(net_in or 0)}, out {compact(net_out or 0)}</span>'
            )

        readings = f'<div class="gauges small">{fans}</div>'

        status_chip = chip_html(key.capitalize(), key)

    else:
        readings = '<div class="lbl">Latest readings are unavailable.</div>'
        status_chip = ""

    alert_chip = chip_html(
        f"{len(instance_alerts)} alerts"
        + (f", {critical_alerts} critical" if critical_alerts else ""),
        "critical" if critical_alerts else "neutral"
    )

    st.markdown(
        flat(
            f"""
            <div class="panel identity enter">
                <div>
                    <div class="lbl">Selected instance</div>
                    <div class="name">{esc(info.get("name", selected_instance))}</div>
                    <div class="meta">{esc(selected_instance)}  {esc(info.get("instance_type", ""))}</div>
                    <div style="display:flex;gap:8px;flex-wrap:wrap">{status_chip}{alert_chip}</div>
                </div>
                <div>{readings}</div>
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    chart_col, side_col = st.columns([2.4, 1], gap="large")

    # ------------------ One tab per metric ------------------

    available = [
        metric for metric in chart_metrics
        if metric in df.columns
    ]

    with chart_col:

        tabs = st.tabs([chart_metrics[m] for m in available])

        for tab, metric in zip(tabs, available):

            with tab:

                chart_title = chart_metrics[metric]

                fig = px.line(
                    df,
                    x="timestamp",
                    y=metric,
                    title=chart_title,
                    markers=True
                )

                line_color = METRIC_COLORS.get(metric, CYAN)

                fig.update_traces(
                    line=dict(color=line_color, width=2.2),
                    marker=dict(color=line_color, size=4),
                    fill="tozeroy",
                    fillcolor=hex_to_rgba(line_color, 0.08)
                )

                relevant_alerts = [
                    alert for alert in instance_alerts
                    if alert["metric"] == metric
                ]

                # Place alert markers at the nearest
                # historical metric reading.
                if relevant_alerts:

                    alert_x = []
                    alert_y = []
                    alert_severity = []

                    for alert in relevant_alerts:

                        alert_time = pd.to_datetime(
                            alert["timestamp"],
                            errors="coerce",
                            utc=True
                        )

                        if pd.isna(alert_time):
                            continue

                        nearest_index = (
                            df["timestamp"] - alert_time
                        ).abs().idxmin()

                        alert_x.append(
                            df.loc[nearest_index, "timestamp"]
                        )

                        alert_y.append(
                            df.loc[nearest_index, metric]
                        )

                        alert_severity.append(
                            alert["severity"]
                        )

                    if alert_x:

                        fig.add_trace(
                            go.Scatter(
                                x=alert_x,
                                y=alert_y,
                                mode="markers",
                                name="Alerts",
                                marker=dict(
                                    color=RED,
                                    size=11,
                                    symbol="x",
                                    line=dict(color="#ffffff", width=1)
                                ),
                                text=alert_severity,
                                hovertemplate=(
                                    "Alert: %{text}<br>"
                                    "Time: %{x}<br>"
                                    "Value: %{y}<extra></extra>"
                                )
                            )
                        )

                fig.update_layout(
                    xaxis_title="Time",
                    yaxis_title=chart_title,
                    hovermode="x unified",
                    height=400
                )

                style_fig(fig)

                st.plotly_chart(fig, theme=None, **STRETCH)

    # ------------------ Range statistics and instance alerts ------------------

    with side_col:

        body = ""

        for metric in available:

            series = pd.to_numeric(df[metric], errors="coerce").dropna()

            if series.empty:
                continue

            suffix = "%" if metric in ("cpu", "memory", "disk") else ""
            decimals = 1 if suffix else 0

            body += (
                f'<tr><td>{chart_metrics[metric].replace(" usage (%)", "")}</td>'
                f'<td>{series.iloc[-1]:,.{decimals}f}{suffix}</td>'
                f'<td>{series.mean():,.{decimals}f}{suffix}</td>'
                f'<td>{series.max():,.{decimals}f}{suffix}</td></tr>'
            )

        st.markdown(
            flat(
                f"""
                <div class="panel enter">
                    <div class="panel-h"><span class="panel-t">Range statistics</span>{chip_html(f"{len(df)} readings")}</div>
                    <table class="stbl">
                        <thead><tr><th>Metric</th><th>Now</th><th>Avg</th><th>Peak</th></tr></thead>
                        <tbody>{body}</tbody>
                    </table>
                </div>
                """
            ),
            unsafe_allow_html=True
        )

        st.write("")

        items = ""

        for alert in sorted(instance_alerts, key=alert_sort_key, reverse=True)[:6]:

            severity = str(alert.get("severity", "")).lower()
            color = SEVERITY_COLORS.get(severity, CYAN)

            items += (
                f'<div class="ai">'
                f'<span class="sdot" style="--c:{color}"></span>'
                f'<div><div class="t">{esc(alert.get("metric", ""))}</div>'
                f'<div class="s">{esc(severity.capitalize())}</div></div>'
                f'<span class="w">{fmt_time(alert.get("timestamp"))}</span></div>'
            )

        if not items:
            items = '<div class="lbl" style="padding:12px 0">No alerts for this instance.</div>'

        st.markdown(
            flat(
                f"""
                <div class="panel enter">
                    <div class="panel-h"><span class="panel-t">Instance alerts</span></div>
                    <div class="alist">{items}</div>
                </div>
                """
            ),
            unsafe_allow_html=True
        )


# ============================================================
# PAGE 3: ALERTS
# ============================================================

def alerts_body():

    consume_jump()

    limit_col, severity_col, metric_col = st.columns([1, 2, 2])

    with limit_col:
        limit = st.selectbox(
            "Recent alerts",
            [10, 25, 50, 100, 500, 1000],
            index=3,
            format_func=lambda n: f"Latest {n}"
        )

    alerts = api_get(
        "/alerts",
        params={"limit": limit}
    )

    page_updated_line()

    if alerts is None:
        st.warning("Unable to retrieve alerts.")
        return

    if not alerts:
        st.success("No alerts found.")
        return

    all_severities = sorted(
        {str(alert["severity"]) for alert in alerts}
    )

    all_metrics = sorted(
        {str(alert["metric"]) for alert in alerts if "metric" in alert}
    )

    with severity_col:
        chosen = st.multiselect(
            "Severity",
            all_severities,
            default=all_severities
        )

    with metric_col:
        chosen_metrics = st.multiselect(
            "Metric",
            all_metrics,
            default=all_metrics
        )

    alerts = [
        alert for alert in alerts
        if str(alert["severity"]) in chosen
        and str(alert.get("metric", "")) in chosen_metrics
    ]

    if not alerts:
        st.info("No alerts match the selected filters.")
        return

    df = pd.DataFrame(alerts)

    critical_count = sum(
        str(alert["severity"]).lower() == "critical"
        for alert in alerts
    )

    warning_count = sum(
        str(alert["severity"]).lower() == "warning"
        for alert in alerts
    )

    other_count = len(alerts) - critical_count - warning_count

    affected = (
        df["instance_id"].nunique()
        if "instance_id" in df.columns else 0
    )

    glow = f"--c1:{RED};--c2:#ff2e93" if critical_count else f"--c1:{CYAN};--c2:{PURPLE}"

    st.markdown(
        flat(
            f"""
            <div class="panel statrow gb enter" style="{glow}">
                <div class="s"><div class="lbl">Showing</div><div class="v">{len(alerts)}</div></div>
                <div class="s" style="--c:{RED}"><div class="lbl">Critical</div><div class="v">{critical_count}</div></div>
                <div class="s" style="--c:{ORANGE}"><div class="lbl">Warning</div><div class="v">{warning_count}</div></div>
                <div class="s" style="--c:{CYAN}"><div class="lbl">Other</div><div class="v">{other_count}</div></div>
                <div class="s"><div class="lbl">Instances affected</div><div class="v">{affected}</div></div>
            </div>
            """
        ),
        unsafe_allow_html=True
    )

    table_col, chart_col = st.columns([1.7, 1], gap="large")

    # ------------------ Alert table ------------------

    with table_col:

        display_columns = [
            column for column in [
                "id",
                "instance_id",
                "timestamp",
                "metric",
                "severity",
                "reason",
                "score"
            ]
            if column in df.columns
        ]

        table = df[display_columns]

        try:
            def severity_style(value):
                color = SEVERITY_COLORS.get(str(value), None)
                return f"color: {color}; font-weight: 600" if color else ""

            styler = table.style
            apply_cells = getattr(styler, "map", None) or styler.applymap
            shown = apply_cells(severity_style, subset=["severity"])
        except Exception:
            shown = table

        st.dataframe(shown, hide_index=True, height=520, **STRETCH)

    # ------------------ Breakdown charts ------------------

    with chart_col:

        severity_tab, instance_tab, timeline_tab = st.tabs(
            ["By severity", "By instance", "Timeline"]
        )

        with severity_tab:

            severity_counts = (
                df["severity"]
                .value_counts()
                .reset_index()
            )

            severity_counts.columns = [
                "Severity",
                "Count"
            ]

            fig = px.pie(
                severity_counts,
                names="Severity",
                values="Count",
                title="Alert distribution",
                color="Severity",
                color_discrete_map=SEVERITY_COLORS,
                hole=0.62
            )

            fig.update_traces(
                marker=dict(line=dict(color="#07080b", width=3)),
                textfont=dict(family="Rajdhani, sans-serif", size=14, color="#ffffff")
            )

            fig.update_layout(height=400)

            style_fig(fig)

            st.plotly_chart(fig, theme=None, **STRETCH)

        with instance_tab:

            if "instance_id" in df.columns:

                per_instance = (
                    df.groupby(["instance_id", "severity"])
                    .size()
                    .reset_index(name="Count")
                )

                fig = px.bar(
                    per_instance,
                    x="instance_id",
                    y="Count",
                    color="severity",
                    title="Alerts per instance",
                    color_discrete_map=SEVERITY_COLORS
                )

                fig.update_layout(
                    xaxis_title="Instance",
                    barmode="stack",
                    height=400
                )

                style_fig(fig)

                st.plotly_chart(fig, theme=None, **STRETCH)

        with timeline_tab:

            if "timestamp" in df.columns and "instance_id" in df.columns:

                timeline = df.copy()

                timeline["timestamp"] = pd.to_datetime(
                    timeline["timestamp"],
                    errors="coerce",
                    utc=True
                )

                timeline = timeline.dropna(subset=["timestamp"])

                fig = px.scatter(
                    timeline,
                    x="timestamp",
                    y="instance_id",
                    color="severity",
                    title="Alerts over time",
                    color_discrete_map=SEVERITY_COLORS,
                    hover_data=[c for c in ("metric", "reason") if c in timeline.columns]
                )

                fig.update_traces(marker=dict(size=10, symbol="diamond"))

                fig.update_layout(
                    xaxis_title="Time",
                    yaxis_title="Instance",
                    height=400
                )

                style_fig(fig)

                st.plotly_chart(fig, theme=None, **STRETCH)


# ============================================================
# PAGE 4: INSIGHTS AND AI DIAGNOSIS
# ============================================================

def cost_tile_value(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return esc(value)


def bullet_list(items, color, empty_text):
    if not items:
        return f'<ul class="dlist"><li style="--k:#5f6674">{esc(empty_text)}</li></ul>'

    return (
        f'<ul class="dlist" style="--k:{color}">'
        + "".join(f"<li>{esc(item)}</li>" for item in items)
        + "</ul>"
    )


def insights_body():

    instances = get_instances()

    if not instances:
        st.warning("Unable to retrieve instances.")
        return

    instance_ids = [
        instance["instance_id"]
        for instance in instances
    ]

    pick_col, _gap = make_columns([1.3, 4.4])

    with pick_col:
        selected_instance = st.selectbox(
            "Instance to analyze",
            instance_ids,
            key="insights_instance",
            label_visibility="collapsed"
        )

    left, right = st.columns(2, gap="large")

    # --------------------------------------------------------
    # RESOURCE FORECASTING
    # --------------------------------------------------------

    with left:

        with st.container(border=True):

            st.markdown(
                '<div class="panel-t">Capacity forecast</div>'
                '<div class="lbl" style="margin:2px 0 10px 0">'
                'Projected memory and disk pressure from recent growth.</div>',
                unsafe_allow_html=True
            )

            if st.button("Generate forecast", type="primary"):

                forecast = api_get(
                    f"/instances/{selected_instance}/forecast"
                )

                if forecast:

                    st.session_state["forecast_result"] = forecast

            forecast = st.session_state.get("forecast_result")

            if (
                forecast
                and forecast.get("instance_id") == selected_instance
            ):

                cards = ""

                for name in ("memory", "disk"):

                    data = forecast[name]
                    usage = float(data["current_usage"])
                    status = data["forecast"]

                    if status == "capacity reached":
                        chip = chip_html("Capacity reached", "critical")
                    elif status == "critical utilization":
                        chip = chip_html("Critical utilization", "critical")
                    elif status == "warning utilization":
                        chip = chip_html("Warning utilization", "warning")
                    else:
                        chip = chip_html("No risk detected", "healthy")

                    foot = (
                        f'<div class="gfoot">{chip}'
                        f'<span class="lbl num">Growth {data["growth_rate_per_hour"]:.2f}% per hour</span></div>'
                    )

                    cards += gauge_card(name.capitalize(), usage, 120, foot)

                st.markdown(
                    f'<div class="gauges small reveal">{cards}</div>',
                    unsafe_allow_html=True
                )

            else:
                st.info("Click Generate forecast to analyze resource trends.")

    # --------------------------------------------------------
    # COST ANALYSIS
    # --------------------------------------------------------

    with right:

        with st.container(border=True):

            st.markdown(
                '<div class="panel-t">Cost impact</div>'
                '<div class="lbl" style="margin:2px 0 10px 0">'
                'Estimate the cost of leaving this instance at risk.</div>',
                unsafe_allow_html=True
            )

            hours_col, button_col = st.columns([1.4, 1])

            with hours_col:
                estimated_hours = st.number_input(
                    "Estimated hours at risk",
                    min_value=0.0,
                    value=0.0,
                    step=1.0
                )

            with button_col:
                st.write("")
                st.write("")
                calculate = st.button("Calculate cost", type="primary", **STRETCH)

            if calculate:

                cost = api_get(
                    f"/instances/{selected_instance}/cost",
                    params={
                        "estimated_hours_at_risk": estimated_hours
                    }
                )

                if cost is not None:
                    st.session_state["cost_result"] = cost
                    st.session_state["cost_instance"] = selected_instance

            cost = st.session_state.get("cost_result")

            if (
                cost is not None
                and st.session_state.get("cost_instance") == selected_instance
            ):

                if isinstance(cost, dict):

                    tiles = "".join(
                        f'<div class="tile"><div class="lbl">{esc(str(k).replace("_", " ").capitalize())}</div>'
                        f'<div class="tile-v">{cost_tile_value(v)}</div></div>'
                        for k, v in cost.items()
                        if isinstance(v, (str, int, float, bool))
                    )

                    if tiles:
                        st.markdown(
                            f'<div class="tiles">{tiles}</div>',
                            unsafe_allow_html=True
                        )

                with st.expander("Full cost response"):
                    st.json(cost)

            else:
                st.info("Enter the hours at risk and calculate the cost.")

    # --------------------------------------------------------
    # AI DIAGNOSIS (its own full-width section)
    # --------------------------------------------------------

    st.write("")

    with st.container(border=True):

        st.markdown(
            flat(
                f"""
                <div class="ai-mark"></div>
                <div class="ai-head">
                    <div>
                        <div class="ai-title">AI diagnosis</div>
                        <div class="lbl">Gemini reads this instance's recent metrics, alerts, forecasts and cost evidence.</div>
                    </div>
                    {chip_html(selected_instance)}
                </div>
                <div class="ai-scan"></div>
                """
            ),
            unsafe_allow_html=True
        )

        if st.button("Explain this instance", type="primary"):

            with st.spinner(
                "Analyzing infrastructure evidence with AI..."
            ):

                diagnosis = api_post(
                    f"/instances/{selected_instance}/diagnose"
                )

                if diagnosis is not None:

                    st.session_state["diagnosis_result"] = diagnosis

                    st.session_state["diagnosis_instance"] = (
                        selected_instance
                    )

        diagnosis_response = st.session_state.get("diagnosis_result")

        if (
            diagnosis_response is not None
            and st.session_state.get("diagnosis_instance") == selected_instance
        ):
            # The backend wraps Gemini's output inside "diagnosis".
            diagnosis = diagnosis_response.get("diagnosis", {})

            urgency = str(diagnosis.get("urgency", "Not specified"))

            urgency_key = {
                "critical": "critical",
                "high": "critical",
                "medium": "warning",
                "low": "healthy"
            }.get(urgency.lower(), "neutral")

            causes = diagnosis.get("likely_causes", [])
            actions = diagnosis.get("recommended_actions", [])

            st.markdown(
                flat(
                    f"""
                    <div style="display:flex;align-items:center;gap:10px;margin:14px 0 4px 0">
                        <span class="lbl">Urgency</span>{chip_html(urgency.upper(), urgency_key)}
                        <span class="lbl">for {esc(selected_instance)}</span>
                    </div>
                    <div class="ai-summary reveal">{esc(diagnosis.get("summary", "No summary returned."))}</div>
                    <div class="ai-grid">
                        <div class="ai-card">
                            <div class="ai-card-t">Likely causes</div>
                            {bullet_list(causes, ORANGE, "No causes provided.")}
                        </div>
                        <div class="ai-card">
                            <div class="ai-card-t">Recommended actions</div>
                            {bullet_list(actions, GREEN, "No recommendations provided.")}
                        </div>
                    </div>
                    """
                ),
                unsafe_allow_html=True
            )

            with st.expander("View complete AI response"):
                st.json(diagnosis_response)

        else:
            st.info("Run the diagnosis to get a summary, likely causes and recommended actions.")


# ============================================================
# ROUTER
# ============================================================

if page == "Overview":
    live_runner(overview_body)()

elif page == "Instance Details":
    live_runner(details_body)()

elif page == "Alerts":
    live_runner(alerts_body)()

elif page == "Insights":
    insights_body()