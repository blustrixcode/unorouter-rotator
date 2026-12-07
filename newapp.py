"""Streamlit web UI for UnoRouter Free Model Rotator (dashboard edition).

The rotation engine lives in ``rotator.py`` and is used unchanged. This module only
renders the UI: a sidebar-navigated dashboard with six pages (Overview, AI Playground,
Batch Processing, Model Pool, Analytics & Logs, Settings) styled with custom CSS.
"""

from __future__ import annotations

import csv
import html
import io
import os
import re
from collections import Counter, defaultdict
from typing import Any

from dotenv import load_dotenv
import streamlit as st

from rotator import (
    BASE_URL,
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_FREE_MODELS,
    FreeModelRotator,
    fetch_free_models,
)

load_dotenv()

SAMPLE_PARAGRAPH = (
    "Modern AI applications increasingly depend on multi-step agentic workflows such as document "
    "chunking, map-reduce summarization, tool planning, self-critique loops, and structured data "
    "extraction. While frontier API aggregators like UnoRouter generously expose free model tiers "
    "for experimentation and prototyping, each individual free endpoint enforces strict per-minute "
    "rate limits—typically allowing roughly one request every sixty seconds per user. When a naive "
    "script sends ten consecutive prompts to a single free model, the very second call collides with "
    "an HTTP 429 rate-limit error, stalling the entire pipeline for a full minute per step and turning "
    "a quick ten-step job into a ten-minute wait. However, aggregators host dozens of capable open-weight "
    "and proprietary free models behind a unified OpenAI-compatible interface. By inspecting the exact "
    "Retry-After header returned on a 429 response, a smart rotation engine can place only the "
    "throttled model into an accurate per-model cooldown and immediately fail over to the next healthy "
    "model in the pool with zero artificial delay. Across a pool of eight or more free models, "
    "consecutive requests glide smoothly from one model to the next while earlier models silently recover "
    "in the background. Even if an individual endpoint returns a transient 500 or 503 server error, the "
    "rotator quarantines it for sixty seconds and keeps moving forward without dropping user state. "
    "And in the rare scenario where every single model in the pool is simultaneously cooling down, the "
    "scheduler computes the minimum remaining cooldown across all models and sleeps only for the exact "
    "number of seconds required before resuming execution automatically."
)

BATCH_STEPS = 10

PAGES: list[tuple[str, str]] = [
    ("Overview", ":material/dashboard:"),
    ("AI Playground", ":material/chat_bubble:"),
    ("Batch Processing", ":material/bolt:"),
    ("Model Pool", ":material/hub:"),
    ("Analytics & Logs", ":material/monitoring:"),
    ("Settings", ":material/settings:"),
]

STARTER_PROMPTS = [
    "Explain round-robin rotation across rate-limited APIs in three sentences.",
    "Write a Python function that retries a request using the Retry-After header.",
    "Give me three ideas for chunking a long document before summarizing it.",
]

EVENT_TYPES = ["request", "rotation", "rate_limit", "error"]
EVENT_TONES = {"request": "azure", "rotation": "violet", "rate_limit": "amber", "error": "rose"}
EVENT_COLORS = {
    "request": "#3b82f6",
    "rotation": "#8b5cf6",
    "rate_limit": "#fbbf24",
    "error": "#f87171",
}
STEP_STATUS_LABELS = {
    "pending": "Waiting",
    "running": "Running",
    "done": "Completed",
    "failed": "Failed",
}

st.set_page_config(
    page_title="UnoRouter Free Model Rotator",
    page_icon=":material/sync:",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Styling
# ---------------------------------------------------------------------------

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
:root{
--bg:#09090f;--panel:#10101a;--raised:#171724;--raised-2:#1e1e2f;
--line:rgba(255,255,255,.07);--line-strong:rgba(255,255,255,.14);
--text:#ececf5;--muted:#9494ad;--faint:#666680;
--violet:#8b5cf6;--indigo:#6366f1;--azure:#3b82f6;
--mint:#34d399;--amber:#fbbf24;--rose:#f87171;
--grad:linear-gradient(135deg,#8b5cf6 0%,#6366f1 50%,#3b82f6 100%);
--radius:14px;
--mono:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
.stApp,.stApp p,.stApp label,.stApp input,.stApp textarea,.stApp button,.stApp li{
font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
}
.stApp{
color-scheme:dark;color:var(--text);
background:
radial-gradient(900px 480px at 88% -8%,rgba(99,102,241,.16),transparent 62%),
radial-gradient(760px 420px at -6% 4%,rgba(139,92,246,.12),transparent 58%),
var(--bg);
}
[data-testid="stElementContainer"]:has(style){display:none;}
header[data-testid="stHeader"]{background:transparent;}
footer{visibility:hidden;}
[data-testid="stHeaderActionElements"]{display:none;}
.block-container{max-width:1280px;padding:2.4rem 2.4rem 6rem;}
.stApp h1{font-weight:650;font-size:1.85rem;letter-spacing:-.025em;line-height:1.15;padding:0 0 .2rem;color:var(--text);}
.stApp h2,.stApp h3{letter-spacing:-.015em;font-weight:600;color:var(--text);}
.stApp p,.stApp li{color:var(--text);}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] p{color:var(--muted);font-size:.9rem;}
[data-testid="stWidgetLabel"] p{color:var(--muted);font-weight:500;font-size:.85rem;}

section[data-testid="stSidebar"]{background:#0c0c14;border-right:1px solid var(--line);}
section[data-testid="stSidebar"] .stButton button,section[data-testid="stSidebar"] [data-testid="stButton"] button{
justify-content:flex-start;gap:.35rem;width:100%;min-height:2.4rem;padding:.5rem .8rem;
border:1px solid transparent;border-radius:10px;background:transparent;color:var(--muted);
font-weight:500;box-shadow:none;transition:background .15s,color .15s;
}
section[data-testid="stSidebar"] [data-testid="stButton"] button:hover{background:rgba(255,255,255,.05);color:var(--text);border-color:transparent;}
section[data-testid="stSidebar"] [data-testid="stButton"] button[data-testid="stBaseButton-primary"],
section[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"]{
background:linear-gradient(90deg,rgba(139,92,246,.24),rgba(59,130,246,.10));color:#fff;
border:1px solid rgba(139,92,246,.35);box-shadow:inset 3px 0 0 var(--violet);
}
section[data-testid="stSidebar"] .st-key-reset_sidebar button{
justify-content:center;border:1px solid var(--line-strong);color:var(--text);background:var(--raised);
}
section[data-testid="stSidebar"] .st-key-reset_sidebar button:hover{border-color:rgba(139,92,246,.6);background:var(--raised-2);}

[data-testid="stButton"] button,[data-testid="stDownloadButton"] button{
border-radius:10px;border:1px solid var(--line-strong);background:var(--raised);color:var(--text);
font-weight:500;transition:border-color .15s,background .15s,filter .15s;
}
[data-testid="stButton"] button:hover,[data-testid="stDownloadButton"] button:hover{border-color:rgba(139,92,246,.6);background:var(--raised-2);color:#fff;}
[data-testid="stButton"] button:disabled,[data-testid="stDownloadButton"] button:disabled{opacity:.45;}
[data-testid="stButton"] button[data-testid="stBaseButton-primary"],[data-testid="stButton"] button[kind="primary"]{
background:var(--grad);border:none;color:#fff;box-shadow:0 8px 26px -10px rgba(99,102,241,.8);
}
[data-testid="stButton"] button[data-testid="stBaseButton-primary"]:hover,[data-testid="stButton"] button[kind="primary"]:hover{filter:brightness(1.1);color:#fff;}
:focus-visible{outline:2px solid var(--violet)!important;outline-offset:2px;}

[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,
[data-baseweb="base-input"],[data-baseweb="textarea"],[data-baseweb="select"]>div{
background:var(--raised)!important;color:var(--text)!important;border-color:var(--line-strong)!important;border-radius:10px!important;
}
[data-baseweb="base-input"]:focus-within,[data-baseweb="textarea"]:focus-within{
border-color:var(--violet)!important;box-shadow:0 0 0 3px rgba(139,92,246,.18)!important;
}
[data-testid="stTextArea"] textarea{font-family:var(--mono);font-size:.84rem;line-height:1.55;}
[data-testid="stExpander"] details{border:1px solid var(--line)!important;border-radius:12px;background:var(--panel);}

[data-testid="stVerticalBlockBorderWrapper"]{
background:linear-gradient(180deg,rgba(255,255,255,.03),rgba(255,255,255,.01)),var(--panel);
border:1px solid var(--line)!important;border-radius:var(--radius)!important;
}
.panel-box{
padding:1rem 1.15rem;border-radius:var(--radius);border:1px solid var(--line);
background:linear-gradient(180deg,rgba(255,255,255,.03),rgba(255,255,255,.01)),var(--panel);
}
.panel-title{font-weight:600;font-size:1rem;letter-spacing:-.01em;margin:.1rem 0 .15rem;color:var(--text);}
.panel-sub{color:var(--muted);font-size:.82rem;margin-bottom:.9rem;line-height:1.45;}
.empty{padding:1.6rem 1rem;text-align:center;color:var(--muted);font-size:.86rem;line-height:1.5;}
.empty b{display:block;color:var(--text);font-size:.98rem;font-weight:600;margin-bottom:.25rem;}
.notice{padding:.7rem 1rem;border-radius:12px;font-size:.86rem;color:#fcd34d;background:rgba(251,191,36,.08);border:1px solid rgba(251,191,36,.28);}

.brand{display:flex;align-items:center;gap:.7rem;padding:.35rem .35rem 1.2rem;}
.brand-mark{width:34px;height:34px;border-radius:10px;background:var(--grad);display:grid;place-items:center;box-shadow:0 8px 22px -8px rgba(99,102,241,.85);flex:none;}
.brand-name{font-weight:650;letter-spacing:-.02em;font-size:.98rem;line-height:1.15;color:var(--text);}
.brand-sub{color:var(--faint);font-size:.74rem;}
.side-card{margin:1.2rem 0 .7rem;padding:.8rem .95rem;border-radius:12px;background:var(--raised);border:1px solid var(--line);font-size:.8rem;}
.side-row{display:flex;justify-content:space-between;align-items:center;padding:.22rem 0;color:var(--muted);}
.side-row b{color:var(--text);font-weight:600;font-variant-numeric:tabular-nums;}

.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:1rem;margin:.5rem 0 1.4rem;}
.metric-card{
position:relative;overflow:hidden;padding:1.1rem 1.25rem 1.1rem;border-radius:var(--radius);border:1px solid var(--line);
background:linear-gradient(180deg,rgba(255,255,255,.035),rgba(255,255,255,.012)),var(--panel);
}
.metric-card::before{content:"";position:absolute;inset:0 0 auto 0;height:2px;background:var(--tone,var(--violet));opacity:.9;}
.tone-violet{--tone:#8b5cf6;}.tone-azure{--tone:#3b82f6;}.tone-amber{--tone:#fbbf24;}.tone-mint{--tone:#34d399;}.tone-rose{--tone:#f87171;}
.metric-label{color:var(--muted);font-size:.83rem;font-weight:500;}
.metric-value{font-size:2.15rem;font-weight:650;letter-spacing:-.03em;line-height:1.1;margin:.35rem 0 .25rem;font-variant-numeric:tabular-nums;color:var(--text);}
.metric-hint{color:var(--faint);font-size:.78rem;}

.pool-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:.8rem;}
.pool-grid.compact{grid-template-columns:repeat(auto-fill,minmax(215px,1fr));}
.model-card{padding:.9rem 1rem;border-radius:12px;background:var(--raised);border:1px solid var(--line);}
.model-card.cooling{border-color:rgba(251,191,36,.35);background:linear-gradient(180deg,rgba(251,191,36,.07),transparent 75%),var(--raised);}
.model-head{display:flex;align-items:center;gap:.55rem;margin-bottom:.2rem;}
.model-name{font-family:var(--mono);font-size:.82rem;font-weight:500;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.model-state{font-size:.78rem;color:var(--muted);margin:0 0 .6rem 1.1rem;}
.dot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--mint);box-shadow:0 0 0 3px rgba(52,211,153,.16);}
.dot.warn{background:var(--amber);box-shadow:0 0 0 3px rgba(251,191,36,.18);animation:pulse 1.6s ease-in-out infinite;}
@keyframes pulse{50%{opacity:.4;}}
.meter{height:5px;border-radius:99px;background:rgba(255,255,255,.07);overflow:hidden;}
.meter>span{display:block;height:100%;border-radius:99px;background:var(--mint);}
.model-card.cooling .meter>span{background:linear-gradient(90deg,#fbbf24,#f97316);}
.model-foot{display:flex;justify-content:space-between;gap:.5rem;margin-top:.55rem;font-size:.76rem;color:var(--muted);font-variant-numeric:tabular-nums;}
.model-foot b{color:var(--text);font-weight:600;}

.chip{display:inline-flex;align-items:center;gap:.3rem;padding:.12rem .55rem;border-radius:99px;font-size:.74rem;font-weight:500;
background:rgba(255,255,255,.06);color:var(--muted);border:1px solid var(--line);max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.chip.violet{background:rgba(139,92,246,.14);color:#c4b5fd;border-color:rgba(139,92,246,.3);}
.chip.azure{background:rgba(59,130,246,.14);color:#93c5fd;border-color:rgba(59,130,246,.3);}
.chip.mint{background:rgba(52,211,153,.12);color:#6ee7b7;border-color:rgba(52,211,153,.28);}
.chip.amber{background:rgba(251,191,36,.12);color:#fcd34d;border-color:rgba(251,191,36,.3);}
.chip.rose{background:rgba(248,113,113,.12);color:#fca5a5;border-color:rgba(248,113,113,.3);}
.chip.mono{font-family:var(--mono);font-size:.72rem;}

.feed-row{display:grid;grid-template-columns:96px 92px 1fr;gap:.7rem;align-items:baseline;padding:.6rem 0;border-bottom:1px solid var(--line);font-size:.82rem;}
.feed-row:last-child{border-bottom:none;}
.feed-time{font-family:var(--mono);color:var(--faint);font-size:.75rem;}
.feed-main{min-width:0;}
.feed-model{color:var(--text);font-family:var(--mono);font-size:.78rem;}
.feed-detail{display:block;margin-top:.12rem;color:var(--muted);overflow-wrap:anywhere;}

.table-wrap{max-height:460px;overflow:auto;border:1px solid var(--line);border-radius:12px;}
.data-table{width:100%;border-collapse:collapse;font-size:.83rem;}
.data-table th{position:sticky;top:0;z-index:1;background:#15151f;color:var(--muted);font-weight:500;text-align:left;padding:.6rem .85rem;border-bottom:1px solid var(--line-strong);white-space:nowrap;}
.data-table td{padding:.55rem .85rem;border-bottom:1px solid var(--line);vertical-align:top;color:var(--text);}
.data-table tr:last-child td{border-bottom:none;}
.data-table tr:hover td{background:rgba(255,255,255,.025);}
.data-table td.mono{font-family:var(--mono);font-size:.78rem;white-space:nowrap;}
.data-table td.muted{color:var(--muted);}
.data-table td.num{text-align:right;font-variant-numeric:tabular-nums;}

.bars{display:flex;flex-direction:column;gap:.75rem;}
.bar-row{display:grid;grid-template-columns:minmax(110px,38%) 1fr 40px;gap:.75rem;align-items:center;font-size:.8rem;}
.bar-label{font-family:var(--mono);font-size:.76rem;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.bar-track{height:8px;background:rgba(255,255,255,.06);border-radius:99px;overflow:hidden;}
.bar-fill{height:100%;border-radius:99px;background:var(--grad);}
.bar-val{text-align:right;font-weight:600;font-variant-numeric:tabular-nums;color:var(--text);}

.progress{margin:.1rem 0 .3rem;}
.progress-top{display:flex;justify-content:space-between;gap:1rem;font-size:.82rem;color:var(--muted);margin-bottom:.45rem;}
.progress-track{height:8px;border-radius:99px;background:rgba(255,255,255,.07);overflow:hidden;}
.progress-fill{height:100%;border-radius:99px;background:var(--grad);transition:width .3s ease;}
.progress.error .progress-fill{background:var(--rose);}

.timeline{display:flex;flex-direction:column;}
.tl-item{display:grid;grid-template-columns:20px 1fr;gap:.9rem;}
.tl-rail{position:relative;display:flex;justify-content:center;}
.tl-rail::after{content:"";position:absolute;top:24px;bottom:-4px;width:2px;background:var(--line);}
.tl-item:last-child .tl-rail::after{display:none;}
.tl-item.done .tl-rail::after{background:rgba(52,211,153,.35);}
.tl-node{width:14px;height:14px;border-radius:50%;margin-top:5px;border:2px solid var(--faint);background:var(--bg);position:relative;z-index:1;}
.tl-item.done .tl-node{border-color:var(--mint);background:var(--mint);}
.tl-item.running .tl-node{border-color:var(--violet);background:var(--violet);box-shadow:0 0 0 5px rgba(139,92,246,.22);animation:pulse 1.4s ease-in-out infinite;}
.tl-item.failed .tl-node{border-color:var(--rose);background:var(--rose);}
.tl-body{padding-bottom:1.2rem;min-width:0;}
.tl-head{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;}
.tl-title{font-weight:600;font-size:.92rem;color:var(--text);}
.tl-item.pending .tl-title{color:var(--muted);}
.tl-status{margin-left:auto;font-size:.76rem;color:var(--faint);}
.tl-item.done .tl-status{color:#6ee7b7;}.tl-item.running .tl-status{color:#c4b5fd;}.tl-item.failed .tl-status{color:#fca5a5;}
.tl-text{margin-top:.4rem;color:var(--text);font-size:.9rem;line-height:1.6;overflow-wrap:anywhere;}
.tl-item.failed .tl-text{color:#fca5a5;}
.tl-sub{margin-top:.25rem;color:var(--faint);font-size:.78rem;line-height:1.5;overflow-wrap:anywhere;}

.summary-card{padding:1.2rem 1.35rem;margin:0 0 1rem;border-radius:var(--radius);border:1px solid rgba(139,92,246,.35);
background:linear-gradient(135deg,rgba(139,92,246,.14),rgba(59,130,246,.08)),var(--panel);}
.summary-title{font-weight:600;margin-bottom:.5rem;color:var(--text);}
.summary-text{line-height:1.7;color:var(--text);overflow-wrap:anywhere;}
.summary-foot{margin-top:.85rem;display:flex;gap:.5rem;flex-wrap:wrap;}

.kv{display:grid;grid-template-columns:auto 1fr;gap:.65rem 1.2rem;font-size:.85rem;align-items:center;}
.kv dt{color:var(--muted);margin:0;}
.kv dd{margin:0;text-align:right;color:var(--text);font-weight:500;overflow-wrap:anywhere;}
.mini-list{display:flex;flex-direction:column;gap:.5rem;margin-top:.9rem;padding-top:.9rem;border-top:1px solid var(--line);}
.mini-row{display:flex;align-items:center;gap:.55rem;font-size:.78rem;color:var(--muted);}
.mini-row .name{flex:1;min-width:0;font-family:var(--mono);color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.mini-row .t{font-variant-numeric:tabular-nums;color:var(--amber);}

[data-testid="stChatMessage"]{
width:fit-content;max-width:90%;padding:.85rem 1.1rem;margin-bottom:.7rem;gap:.8rem;
background:var(--raised);border:1px solid var(--line);border-radius:16px 16px 16px 4px;
}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]){
margin-left:auto;flex-direction:row-reverse;border-radius:16px 16px 4px 16px;
background:linear-gradient(135deg,rgba(139,92,246,.30),rgba(59,130,246,.22));border-color:rgba(139,92,246,.4);
}
[data-testid="stChatMessageAvatarUser"]{background:var(--grad)!important;color:#fff;}
[data-testid="stChatMessageAvatarAssistant"]{background:#23233a!important;color:#c4b5fd;}
[data-testid="stChatMessage"] p{line-height:1.65;}
.route-meta{display:flex;flex-wrap:wrap;gap:.4rem;margin-top:.55rem;}
[data-testid="stChatInput"]>div{background:var(--raised)!important;border:1px solid var(--line-strong)!important;border-radius:14px!important;}
[data-testid="stChatInput"] textarea{color:var(--text)!important;background:transparent!important;}
[data-testid="stBottom"]>div{background:linear-gradient(0deg,var(--bg) 65%,transparent)!important;}

@media (prefers-reduced-motion:reduce){.dot.warn,.tl-item.running .tl-node{animation:none;}.progress-fill{transition:none;}}
@media (max-width:900px){
.block-container{padding:1.4rem 1rem 5rem;}
.feed-row{grid-template-columns:1fr;gap:.25rem;}
.bar-row{grid-template-columns:1fr 40px;}
.bar-row .bar-track{grid-column:1 / -1;order:3;}
.metric-value{font-size:1.8rem;}
[data-testid="stChatMessage"]{max-width:100%;}
}
"""


def _inject_css() -> None:
    minified = "\n".join(line for line in CSS.splitlines() if line.strip())
    st.markdown(f"<style>{minified}</style>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------


def _esc(value: Any) -> str:
    """Escape text for HTML, keeping line breaks as <br> so single-line HTML stays valid."""
    return html.escape(str(value), quote=True).replace("\r\n", "\n").replace("\n", "<br>")


def _h(markup: str) -> str:
    """Collapse generated HTML to one line so Markdown never treats it as a code block."""
    return re.sub(r"\s*\n\s*", "", markup.strip())


def _html(markup: str, slot: Any = None) -> None:
    target = st if slot is None else slot
    target.markdown(_h(markup), unsafe_allow_html=True)


def _panel_title(title: str, sub: str | None = None) -> None:
    sub_html = f'<div class="panel-sub">{_esc(sub)}</div>' if sub else ""
    _html(f'<div class="panel-title">{_esc(title)}</div>{sub_html}')


def _empty_html(title: str, text: str) -> str:
    return f'<div class="empty"><b>{_esc(title)}</b>{_esc(text)}</div>'


def _chip(text: Any, tone: str = "", mono: bool = False) -> str:
    classes = " ".join(part for part in ("chip", tone, "mono" if mono else "") if part)
    return f'<span class="{classes}">{_esc(text)}</span>'


def _fmt_cooldown(seconds: int) -> str:
    if seconds >= 60:
        return f"{seconds // 60}:{seconds % 60:02d}"
    return f"{seconds}s"


def _cards_html(cards: list[tuple[str, Any, str, str]]) -> str:
    items = "".join(
        f'<div class="metric-card tone-{tone}"><div class="metric-label">{_esc(label)}</div>'
        f'<div class="metric-value">{_esc(value)}</div><div class="metric-hint">{_esc(hint)}</div></div>'
        for label, value, tone, hint in cards
    )
    return f'<div class="metric-grid">{items}</div>'


def _metrics_html(rotator: FreeModelRotator) -> str:
    stats = rotator.get_stats()
    requests = stats["requests_sent"]
    rate_limited = stats["rate_limit_hits"]
    share = f"{rate_limited / requests:.0%}" if requests else "0%"
    return _cards_html(
        [
            ("Total requests", requests, "violet", "Every attempt, including retries"),
            ("429 hits", rate_limited, "amber", f"{share} of requests were rate limited"),
            ("Rotations survived", stats["rotations"], "azure", "Failovers with no waiting"),
            (
                "Distinct models used",
                stats["distinct_models_used"],
                "mint",
                f"of {len(rotator.models)} models in the pool",
            ),
        ]
    )


def _render_metrics(slot: Any, rotator: FreeModelRotator) -> None:
    _html(_metrics_html(rotator), slot)


def _model_counters(events: list[dict[str, Any]]) -> dict[str, Counter]:
    counters: dict[str, Counter] = defaultdict(Counter)
    for entry in events:
        counters[str(entry.get("model", ""))][str(entry.get("event", ""))] += 1
    return counters


def _event_badge(event: str) -> str:
    return _chip(event.replace("_", " "), EVENT_TONES.get(event, ""))


def _feed_html(events: list[dict[str, Any]], limit: int) -> str:
    if not events:
        return _empty_html(
            "No rotation events yet",
            "Send a chat message or run the batch summarization to see requests, rate limits and failovers.",
        )
    rows = "".join(
        f'<div class="feed-row"><span class="feed-time">{_esc(e.get("timestamp", ""))}</span>'
        f'<span>{_event_badge(str(e.get("event", "")))}</span>'
        f'<div class="feed-main"><span class="feed-model">{_esc(e.get("model", ""))}</span>'
        f'<span class="feed-detail">{_esc(e.get("detail", ""))}</span></div></div>'
        for e in reversed(events[-limit:])
    )
    return f'<div class="feed">{rows}</div>'


def _render_event_feed(slot: Any, rotator: FreeModelRotator, limit: int = 10) -> None:
    _html(_feed_html(rotator.event_log, limit), slot)


def _events_table_html(events: list[dict[str, Any]]) -> str:
    rows = "".join(
        f'<tr><td class="mono muted">{_esc(e.get("timestamp", ""))}</td>'
        f'<td class="mono">{_esc(e.get("model", ""))}</td>'
        f'<td>{_event_badge(str(e.get("event", "")))}</td>'
        f'<td class="muted">{_esc(e.get("detail", ""))}</td></tr>'
        for e in reversed(events)
    )
    return (
        '<div class="table-wrap"><table class="data-table"><thead><tr>'
        "<th>Timestamp</th><th>Model</th><th>Event</th><th>Detail</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _events_csv(events: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=["timestamp", "model", "event", "detail"], extrasaction="ignore"
    )
    writer.writeheader()
    writer.writerows(events)
    return buffer.getvalue()


def _bars_html(rows: list[tuple[str, int, str | None]]) -> str:
    peak = max((value for _, value, _ in rows), default=0) or 1
    items = []
    for label, value, color in rows:
        fill = f"background:{color};" if color else ""
        items.append(
            f'<div class="bar-row"><span class="bar-label" title="{_esc(label)}">{_esc(label)}</span>'
            f'<div class="bar-track"><div class="bar-fill" style="{fill}width:{value / peak * 100:.1f}%"></div></div>'
            f'<span class="bar-val">{value}</span></div>'
        )
    return f'<div class="bars">{"".join(items)}</div>'


def _progress_html(fraction: float, label: str, state: str = "active") -> str:
    pct = max(0.0, min(1.0, fraction)) * 100
    cls = "progress error" if state == "error" else "progress"
    return (
        f'<div class="{cls}"><div class="progress-top"><span>{_esc(label)}</span><span>{pct:.0f}%</span></div>'
        f'<div class="progress-track"><div class="progress-fill" style="width:{pct:.1f}%"></div></div></div>'
    )


# ---------------------------------------------------------------------------
# Model pool rendering (live cooldown timers)
# ---------------------------------------------------------------------------


def _pool_card_html(status: dict[str, Any], counts: Counter, detailed: bool) -> str:
    remaining = int(status["Cooldown (s)"])
    cooling = remaining > 0
    if cooling:
        pct = min(100.0, remaining / max(DEFAULT_COOLDOWN_SECONDS, remaining) * 100)
        state_text = "Cooling down"
        foot_left = f"<b>{_fmt_cooldown(remaining)}</b> left"
    else:
        pct = 100.0
        state_text = "Available"
        foot_left = "Ready for requests"
    foot_right = ""
    if detailed:
        foot_right = (
            f"<span><b>{counts['request']}</b> req · <b>{counts['rate_limit']}</b> 429 · "
            f"<b>{counts['error']}</b> err</span>"
        )
    return (
        f'<div class="model-card{" cooling" if cooling else ""}">'
        f'<div class="model-head"><span class="dot{" warn" if cooling else ""}"></span>'
        f'<span class="model-name" title="{_esc(status["Model"])}">{_esc(status["Model"])}</span></div>'
        f'<div class="model-state">{state_text}</div>'
        f'<div class="meter"><span style="width:{pct:.1f}%"></span></div>'
        f'<div class="model-foot"><span>{foot_left}</span>{foot_right}</div></div>'
    )


def _pool_grid_html(
    statuses: list[dict[str, Any]], events: list[dict[str, Any]], detailed: bool
) -> str:
    counters = _model_counters(events)
    cards = "".join(_pool_card_html(s, counters[s["Model"]], detailed) for s in statuses)
    return f'<div class="pool-grid{"" if detailed else " compact"}">{cards}</div>'


def _pool_fragment(detailed: bool, live: bool) -> None:
    rotator: FreeModelRotator = st.session_state.rotator
    statuses = rotator.get_model_statuses()
    _html(_pool_grid_html(statuses, rotator.event_log, detailed))
    if live and not any(s["Cooldown (s)"] > 0 for s in statuses):
        # Every cooldown has expired: stop the 1-second refresh with one full rerun.
        st.rerun()


def _render_live_pool(rotator: FreeModelRotator, detailed: bool = False) -> None:
    """Render the pool grid; it ticks every second only while a model is cooling down."""
    cooling = any(s["Cooldown (s)"] > 0 for s in rotator.get_model_statuses())
    runner = st.fragment(run_every=1 if cooling else None)(_pool_fragment)
    runner(detailed, cooling)


# ---------------------------------------------------------------------------
# Business-logic helpers (unchanged behavior)
# ---------------------------------------------------------------------------


def _parse_models(text: str) -> list[str]:
    """Parse newline- or comma-separated model names into a clean list."""
    models: list[str] = []
    seen: set[str] = set()
    for line in text.replace(",", "\n").splitlines():
        name = line.strip()
        if name and name not in seen:
            models.append(name)
            seen.add(name)
    return models


def _split_into_chunks(text: str, num_chunks: int = 10) -> list[str]:
    """Split input text into up to `num_chunks` balanced word chunks."""
    words = text.split()
    if not words:
        return []
    count = min(num_chunks, len(words))
    base_size, remainder = divmod(len(words), count)
    chunks: list[str] = []
    idx = 0
    for i in range(count):
        size = base_size + (1 if i < remainder else 0)
        chunks.append(" ".join(words[idx : idx + size]))
        idx += size
    return chunks


def _build_rotator(api_key: str, models: list[str]) -> FreeModelRotator:
    return FreeModelRotator(api_key=api_key, models=models)


def _init_session_state() -> None:
    env_key = os.getenv("UNOROUTER_API_KEY", "")
    if env_key.strip().lower() == "sk-...":
        env_key = ""
    st.session_state.setdefault("api_key_input", env_key)
    st.session_state.setdefault("models_text", "\n".join(DEFAULT_FREE_MODELS))
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("batch_sample_text", SAMPLE_PARAGRAPH)
    st.session_state.setdefault("batch_results", None)
    st.session_state.setdefault("batch_timeline", None)
    st.session_state.setdefault("current_page", PAGES[0][0])
    if st.session_state.current_page not in {name for name, _ in PAGES}:
        st.session_state.current_page = PAGES[0][0]

    models = _parse_models(st.session_state.models_text) or list(DEFAULT_FREE_MODELS)
    current_config = (st.session_state.api_key_input.strip(), tuple(models))
    if (
        "rotator" not in st.session_state
        or st.session_state.get("rotator_config") != current_config
    ):
        st.session_state.rotator = _build_rotator(
            api_key=current_config[0],
            models=models,
        )
        st.session_state.rotator_config = current_config


# ---------------------------------------------------------------------------
# Callbacks
#
# Widgets that exist on only one page keep their value in separate, persistent
# session-state keys (api_key_input, models_text, batch_sample_text). Streamlit drops
# widget state when a widget is not rendered, so navigation would otherwise wipe it.
# ---------------------------------------------------------------------------


def _goto(page: str) -> None:
    st.session_state.current_page = page


def _sync_api_key() -> None:
    st.session_state.api_key_input = st.session_state.get("w_api_key", "")


def _sync_models() -> None:
    st.session_state.models_text = st.session_state.get("w_models_text", "")


def _sync_batch_text() -> None:
    st.session_state.batch_sample_text = st.session_state.get("w_batch_text", "")


def _sync_live_models() -> None:
    try:
        live_models = fetch_free_models(st.session_state.api_key_input)
    except Exception as exc:
        st.toast(f"Could not sync models: {exc}", icon=":material/error:")
        return
    text = "\n".join(live_models)
    st.session_state.models_text = text
    st.session_state.w_models_text = text
    api_key = st.session_state.api_key_input.strip()
    st.session_state.rotator = _build_rotator(api_key=api_key, models=live_models)
    st.session_state.rotator_config = (api_key, tuple(live_models))
    st.toast(f"Loaded {len(live_models)} live :free models.")


def _restore_default_models() -> None:
    text = "\n".join(DEFAULT_FREE_MODELS)
    st.session_state.models_text = text
    st.session_state.w_models_text = text


def _restore_sample_text() -> None:
    st.session_state.batch_sample_text = SAMPLE_PARAGRAPH
    st.session_state.w_batch_text = SAMPLE_PARAGRAPH


def _clear_chat() -> None:
    st.session_state.messages = []


def _queue_prompt(prompt: str) -> None:
    st.session_state.pending_prompt = prompt


def _reset_rotator() -> None:
    models = _parse_models(st.session_state.models_text)
    if not models:
        st.toast("Please provide at least one model name before resetting.", icon=":material/error:")
        return
    api_key = st.session_state.api_key_input.strip()
    st.session_state.rotator = _build_rotator(api_key=api_key, models=models)
    st.session_state.rotator_config = (api_key, tuple(models))
    st.session_state.batch_results = None
    st.session_state.batch_timeline = None
    st.toast("Rotator state and cooldowns reset.")


# ---------------------------------------------------------------------------
# Shell: sidebar + page header
# ---------------------------------------------------------------------------

BRAND_HTML = """
<div class="brand"><div class="brand-mark">
<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>
<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>
</svg></div><div><div class="brand-name">UnoRouter</div><div class="brand-sub">Free model rotator</div></div></div>
"""


def _render_sidebar() -> None:
    rotator: FreeModelRotator = st.session_state.rotator
    statuses = rotator.get_model_statuses()
    ready = sum(1 for s in statuses if s["Cooldown (s)"] <= 0)
    key_chip = _chip("Set", "mint") if rotator.api_key else _chip("Missing", "amber")

    with st.sidebar:
        _html(BRAND_HTML)
        for index, (name, icon) in enumerate(PAGES):
            st.button(
                name,
                icon=icon,
                key=f"nav_{index}",
                type="primary" if name == st.session_state.current_page else "secondary",
                width="stretch",
                on_click=_goto,
                args=(name,),
            )
        _html(
            f"""
            <div class="side-card">
            <div class="side-row"><span>API key</span>{key_chip}</div>
            <div class="side-row"><span>Models ready</span><b>{ready} / {len(statuses)}</b></div>
            </div>
            """
        )
        st.button(
            "Reset rotator",
            icon=":material/restart_alt:",
            key="reset_sidebar",
            width="stretch",
            on_click=_reset_rotator,
        )


def _page_header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)


def _api_key_notice(scope: str, rotator: FreeModelRotator) -> None:
    if rotator.api_key:
        return
    left, right = st.columns([5, 1], vertical_alignment="center")
    _html(
        '<div class="notice">No API key yet. Add your UnoRouter API key in Settings before sending requests.</div>',
        left,
    )
    right.button(
        "Open settings",
        key=f"notice_{scope}",
        on_click=_goto,
        args=("Settings",),
        width="stretch",
    )


# ---------------------------------------------------------------------------
# Page: Overview
# ---------------------------------------------------------------------------


def _page_overview(rotator: FreeModelRotator) -> None:
    _page_header(
        "UnoRouter Free Model Rotator",
        "Automatic round-robin rotation with Retry-After cooldown tracking across UnoRouter :free models.",
    )
    _api_key_notice("overview", rotator)
    _html(_metrics_html(rotator))

    actions = st.columns(3)
    actions[0].button(
        "Open playground",
        icon=":material/chat_bubble:",
        key="overview_playground",
        type="primary",
        on_click=_goto,
        args=("AI Playground",),
        width="stretch",
    )
    actions[1].button(
        "Run batch summarization",
        icon=":material/bolt:",
        key="overview_batch",
        on_click=_goto,
        args=("Batch Processing",),
        width="stretch",
    )
    actions[2].button(
        "Manage model pool",
        icon=":material/hub:",
        key="overview_pool",
        on_click=_goto,
        args=("Model Pool",),
        width="stretch",
    )

    st.write("")
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            _panel_title("Model pool", "Live availability with cooldown timers for every model.")
            _render_live_pool(rotator, detailed=False)
    with right:
        with st.container(border=True):
            _panel_title("Recent activity", "The latest requests, rate limits and failovers.")
            _html(_feed_html(rotator.event_log, 8))


# ---------------------------------------------------------------------------
# Page: AI Playground
# ---------------------------------------------------------------------------


def _route_chip_html(model: str, rotations: int) -> str:
    return (
        f'<div class="route-meta">{_chip(model, "violet", mono=True)}'
        f'{_chip(f"rotations: {rotations}")}</div>'
    )


def _render_message(msg: dict[str, Any]) -> None:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        if msg["role"] == "assistant":
            _html(_route_chip_html(msg["model_used"], msg["rotations"]))


def _route_panel_html(rotator: FreeModelRotator) -> str:
    messages = st.session_state.messages
    last = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    statuses = rotator.get_model_statuses()
    ready = sum(1 for s in statuses if s["Cooldown (s)"] <= 0)
    last_model = _chip(last["model_used"], "violet", mono=True) if last else "None yet"
    last_rotations = last["rotations"] if last else "None yet"

    mini_rows = ""
    for status in statuses:
        remaining = int(status["Cooldown (s)"])
        cooling = remaining > 0
        timer = f'<span class="t">{_fmt_cooldown(remaining)}</span>' if cooling else ""
        mini_rows += (
            f'<div class="mini-row"><span class="dot{" warn" if cooling else ""}"></span>'
            f'<span class="name">{_esc(status["Model"])}</span>{timer}</div>'
        )
    return (
        '<div class="panel-box"><div class="panel-title">Routing</div>'
        '<div class="panel-sub">Where the last reply came from and which models are ready.</div>'
        f"<dl class=\"kv\"><dt>Last model</dt><dd>{last_model}</dd>"
        f"<dt>Rotations (last reply)</dt><dd>{_esc(last_rotations)}</dd>"
        f"<dt>Messages</dt><dd>{len(messages)}</dd>"
        f"<dt>Models ready</dt><dd>{ready} / {len(statuses)}</dd></dl>"
        f'<div class="mini-list">{mini_rows}</div></div>'
    )


def _page_playground(rotator: FreeModelRotator) -> None:
    _page_header(
        "AI Playground",
        "Each consecutive message rotates across available free models. Watch the model chip under every reply.",
    )
    _api_key_notice("playground", rotator)

    chat_col, side_col = st.columns([2.6, 1], gap="large")
    with chat_col:
        chat_container = st.container(height=520, border=True)
        with chat_container:
            empty_slot = st.empty()
            if not st.session_state.messages:
                with empty_slot.container():
                    _html(
                        _empty_html(
                            "Start a conversation",
                            "Send a message below. Every reply is routed to the next available free model.",
                        )
                    )
                    for index, text in enumerate(STARTER_PROMPTS):
                        st.button(
                            text,
                            key=f"starter_{index}",
                            on_click=_queue_prompt,
                            args=(text,),
                            width="stretch",
                        )
            for msg in st.session_state.messages:
                _render_message(msg)

    with side_col:
        side_slot = st.empty()
        st.button(
            "Clear chat",
            icon=":material/delete:",
            key="clear_chat",
            on_click=_clear_chat,
            width="stretch",
            disabled=not st.session_state.messages,
        )
    _html(_route_panel_html(rotator), side_slot)

    queued = st.session_state.pop("pending_prompt", None)
    typed = st.chat_input("Send a message to rotate across free models...")
    prompt = typed or queued
    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "content": prompt})
    empty_slot.empty()
    with chat_container:
        with st.chat_message("user"):
            st.write(prompt)

        api_messages = [
            {"role": m["role"], "content": m["content"]} for m in st.session_state.messages
        ]
        with st.chat_message("assistant"):
            try:
                with st.spinner("Routing request to next available free model..."):
                    result = rotator.chat(api_messages)
                st.write(result["content"])
                _html(_route_chip_html(result["model_used"], result["rotations_this_call"]))
                st.session_state.messages.append(
                    {
                        "role": "assistant",
                        "content": result["content"],
                        "model_used": result["model_used"],
                        "rotations": result["rotations_this_call"],
                    }
                )
            except Exception as exc:
                if st.session_state.messages and st.session_state.messages[-1]["role"] == "user":
                    st.session_state.messages.pop()
                st.error(f"Request failed: {exc}")
    _html(_route_panel_html(rotator), side_slot)


# ---------------------------------------------------------------------------
# Page: Batch Processing
# ---------------------------------------------------------------------------


def _preview(text: str, limit: int = 150) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _new_timeline(chunks: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {
            "label": f"Step {idx}/{len(chunks)}",
            "status": "pending",
            "model": None,
            "rotations": None,
            "text": None,
            "preview": f"Input: {_preview(chunk)}",
        }
        for idx, chunk in enumerate(chunks, start=1)
    ]
    items.append(
        {
            "label": "Final synthesis",
            "status": "pending",
            "model": None,
            "rotations": None,
            "text": None,
            "preview": "Combines every step summary into one executive summary.",
        }
    )
    return items


def _timeline_html(items: list[dict[str, Any]]) -> str:
    rows = []
    for item in items:
        status = item["status"]
        chips = ""
        if item.get("model"):
            chips += _chip(item["model"], "violet", mono=True)
        if item.get("rotations") is not None:
            chips += _chip(f'rotations: {item["rotations"]}')
        text = f'<div class="tl-text">{_esc(item["text"])}</div>' if item.get("text") else ""
        sub = f'<div class="tl-sub">{_esc(item["preview"])}</div>' if item.get("preview") else ""
        rows.append(
            f'<div class="tl-item {status}"><div class="tl-rail"><span class="tl-node"></span></div>'
            f'<div class="tl-body"><div class="tl-head"><span class="tl-title">{_esc(item["label"])}</span>'
            f'{chips}<span class="tl-status">{STEP_STATUS_LABELS[status]}</span></div>{text}{sub}</div></div>'
        )
    return f'<div class="timeline">{"".join(rows)}</div>'


def _timeline_or_empty_html(items: list[dict[str, Any]] | None) -> str:
    if not items:
        return _empty_html(
            "No batch has run yet",
            "Run the summarization to see each step, the model that served it, and any failovers.",
        )
    return _timeline_html(items)


def _idle_progress_html(items: list[dict[str, Any]] | None) -> str:
    if not items:
        return _progress_html(0.0, "Ready to run")
    done = sum(1 for item in items if item["status"] == "done")
    failed = next((i for i, item in enumerate(items, 1) if item["status"] == "failed"), None)
    if failed is not None:
        return _progress_html(done / len(items), f"Stopped at {items[failed - 1]['label']}", "error")
    if done == len(items):
        return _progress_html(1.0, f"{BATCH_STEPS}-step summarization complete")
    return _progress_html(done / len(items), f"Completed {done}/{len(items)} steps")


def _summary_html(results: dict[str, Any]) -> str:
    return (
        '<div class="summary-card"><div class="summary-title">Final combined summary</div>'
        f'<div class="summary-text">{_esc(results["combined"])}</div>'
        f'<div class="summary-foot">{_chip(results["model"], "violet", mono=True)}'
        f'{_chip(f"rotations: {results["rotations"]}")}</div></div>'
    )


def _run_batch(
    rotator: FreeModelRotator,
    sample_text: str,
    metrics_slot: Any,
    progress_slot: Any,
    status_slot: Any,
    timeline_slot: Any,
    feed_slot: Any,
) -> None:
    chunks = _split_into_chunks(sample_text, num_chunks=BATCH_STEPS)
    if not chunks:
        status_slot.error("Please enter some text before running the batch demo.")
        return

    total = len(chunks)
    timeline = _new_timeline(chunks)
    st.session_state.batch_timeline = timeline
    st.session_state.batch_results = None
    chunk_summaries: list[dict[str, Any]] = []

    def refresh(fraction: float, label: str, state: str = "active") -> None:
        _html(_progress_html(fraction, label, state), progress_slot)
        _html(_timeline_html(timeline), timeline_slot)
        _render_metrics(metrics_slot, rotator)
        _render_event_feed(feed_slot, rotator)

    refresh(0.0, f"Starting {total}-step summarization...")

    for idx, chunk in enumerate(chunks, start=1):
        item = timeline[idx - 1]
        item["status"] = "running"
        refresh((idx - 1) / (total + 1), f"Running step {idx}/{total}")
        try:
            res = rotator.chat(
                [
                    {
                        "role": "system",
                        "content": "Summarize the given excerpt in one crisp sentence.",
                    },
                    {
                        "role": "user",
                        "content": f"Chunk {idx}/{total}:\n{chunk}",
                    },
                ]
            )
        except Exception as exc:
            item["status"] = "failed"
            item["text"] = f"Step {idx} failed: {exc}"
            refresh(idx / (total + 1), "Batch summarization stopped on error", "error")
            status_slot.error(f"Step {idx} failed: {exc}")
            return
        item.update(
            status="done",
            model=res["model_used"],
            rotations=res["rotations_this_call"],
            text=res["content"],
        )
        chunk_summaries.append(
            {
                "step": idx,
                "model": res["model_used"],
                "rotations": res["rotations_this_call"],
                "summary": res["content"],
            }
        )
        refresh(idx / (total + 1), f"Completed {idx}/{total} chunks")

    combined_input = "\n".join(
        f"- Step {entry['step']}: {entry['summary']}" for entry in chunk_summaries
    )
    final_item = timeline[-1]
    final_item["status"] = "running"
    refresh(total / (total + 1), "Synthesizing the final summary...")
    try:
        final_res = rotator.chat(
            [
                {
                    "role": "system",
                    "content": (
                        "Synthesize the following bullet summaries into one cohesive "
                        "2-3 sentence executive summary."
                    ),
                },
                {"role": "user", "content": combined_input},
            ]
        )
    except Exception as exc:
        final_item["status"] = "failed"
        final_item["text"] = f"Final synthesis failed: {exc}"
        refresh(total / (total + 1), "Final synthesis failed", "error")
        status_slot.error(f"Final synthesis failed: {exc}")
        return

    final_item.update(
        status="done",
        model=final_res["model_used"],
        rotations=final_res["rotations_this_call"],
        text=final_res["content"],
    )
    st.session_state.batch_results = {
        "combined": final_res["content"],
        "model": final_res["model_used"],
        "rotations": final_res["rotations_this_call"],
        "steps": chunk_summaries,
    }
    refresh(1.0, f"{BATCH_STEPS}-step summarization complete!")


def _page_batch(rotator: FreeModelRotator) -> None:
    _page_header(
        "Batch Processing",
        "Split a long text into 10 sequential summarization steps and watch each one fail over across the pool.",
    )
    _api_key_notice("batch", rotator)
    metrics_slot = st.empty()
    _render_metrics(metrics_slot, rotator)

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            _panel_title(
                "Source text",
                "Split into up to 10 balanced chunks, each summarized in one sentence.",
            )
            st.text_area(
                "Source text to split into 10 sequential summarization steps",
                value=st.session_state.batch_sample_text,
                key="w_batch_text",
                height=240,
                on_change=_sync_batch_text,
                label_visibility="collapsed",
            )
            word_count = len(st.session_state.batch_sample_text.split())
            button_cols = st.columns([2, 1.3, 2])
            run_batch = button_cols[0].button(
                "Run 10-step summarization",
                type="primary",
                icon=":material/bolt:",
                key="run_batch",
                width="stretch",
            )
            button_cols[1].button(
                "Use sample",
                icon=":material/undo:",
                key="restore_sample",
                on_click=_restore_sample_text,
                width="stretch",
            )
            button_cols[2].caption(f"{word_count:,} words")
    with right:
        with st.container(border=True):
            _panel_title("Run progress", "Progress covers the 10 summaries plus the final synthesis.")
            progress_slot = st.empty()
            _html(_idle_progress_html(st.session_state.batch_timeline), progress_slot)
            status_slot = st.empty()

    summary_slot = st.empty()
    with st.container(border=True):
        _panel_title(
            "Execution timeline",
            "Each step shows the model that served it and how many failovers it needed.",
        )
        timeline_slot = st.empty()
        _html(_timeline_or_empty_html(st.session_state.batch_timeline), timeline_slot)
    with st.container(border=True):
        _panel_title("Live rotation log", "Newest events first.")
        feed_slot = st.empty()
        _render_event_feed(feed_slot, rotator)

    if run_batch:
        _run_batch(
            rotator,
            st.session_state.batch_sample_text,
            metrics_slot,
            progress_slot,
            status_slot,
            timeline_slot,
            feed_slot,
        )

    if st.session_state.batch_results:
        _html(_summary_html(st.session_state.batch_results), summary_slot)


# ---------------------------------------------------------------------------
# Page: Model Pool
# ---------------------------------------------------------------------------


def _pool_table_html(statuses: list[dict[str, Any]], events: list[dict[str, Any]]) -> str:
    counters = _model_counters(events)
    rows = ""
    for status in statuses:
        remaining = int(status["Cooldown (s)"])
        counts = counters[status["Model"]]
        badge = _chip("Cooling down", "amber") if remaining > 0 else _chip("Available", "mint")
        rows += (
            f'<tr><td class="mono">{_esc(status["Model"])}</td><td>{badge}</td>'
            f'<td class="num">{remaining}s</td><td class="num">{counts["request"]}</td>'
            f'<td class="num">{counts["rate_limit"]}</td><td class="num">{counts["error"]}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table class="data-table"><thead><tr>'
        "<th>Model</th><th>State</th><th>Cooldown remaining</th>"
        "<th>Requests</th><th>429 hits</th><th>Errors</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _page_pool(rotator: FreeModelRotator) -> None:
    _page_header(
        "Model Pool",
        "Live per-model status showing whether each model is ready or cooling down "
        "from an HTTP 429 Retry-After or 5xx error.",
    )
    statuses = rotator.get_model_statuses()
    cooling = sum(1 for s in statuses if s["Cooldown (s)"] > 0)
    _html(
        _cards_html(
            [
                ("Available", len(statuses) - cooling, "mint", "Models ready for the next request"),
                ("Cooling down", cooling, "amber", "Waiting out a 429 or server error"),
                ("Pool size", len(statuses), "violet", "Models in rotation order"),
                (
                    "Default cooldown",
                    f"{int(DEFAULT_COOLDOWN_SECONDS)}s",
                    "azure",
                    "Used when no Retry-After header arrives",
                ),
            ]
        )
    )

    action_cols = st.columns([1, 1, 4])
    action_cols[0].button("Refresh", icon=":material/refresh:", key="pool_refresh", width="stretch")
    action_cols[1].button(
        "Edit pool",
        icon=":material/tune:",
        key="pool_edit",
        on_click=_goto,
        args=("Settings",),
        width="stretch",
    )

    st.write("")
    with st.container(border=True):
        _panel_title("Live pool", "Cooldown meters count down in real time while any model is cooling.")
        _render_live_pool(rotator, detailed=True)

    with st.expander("Table view"):
        _html(_pool_table_html(statuses, rotator.event_log))


# ---------------------------------------------------------------------------
# Page: Analytics & Logs
# ---------------------------------------------------------------------------


def _page_analytics(rotator: FreeModelRotator) -> None:
    _page_header(
        "Analytics & Logs",
        "Request volume, rate-limit pressure and every rotation event from this session.",
    )
    events = rotator.event_log
    _html(_metrics_html(rotator))

    counters = _model_counters(events)
    type_totals: Counter = Counter(str(e.get("event", "")) for e in events)
    left, right = st.columns(2, gap="large")
    with left:
        with st.container(border=True):
            _panel_title("Requests by model", "How the load was spread across the pool.")
            _html(
                _bars_html([(m, counters[m]["request"], None) for m in rotator.models]),
            )
    with right:
        with st.container(border=True):
            _panel_title("Events by type", "What happened across all requests.")
            _html(
                _bars_html(
                    [(t.replace("_", " "), type_totals[t], EVENT_COLORS[t]) for t in EVENT_TYPES]
                )
            )

    st.write("")
    with st.container(border=True):
        _panel_title("Event log", "Every request, rate limit, error and failover, newest first.")
        model_options = ["All models", *rotator.models]
        if st.session_state.get("log_model") not in model_options:
            st.session_state.log_model = "All models"
        filter_cols = st.columns([2, 2, 1], vertical_alignment="bottom")
        selected_types = filter_cols[0].multiselect(
            "Event types",
            EVENT_TYPES,
            default=EVENT_TYPES,
            key="log_event_types",
            format_func=lambda value: value.replace("_", " "),
        )
        selected_model = filter_cols[1].selectbox("Model", model_options, key="log_model")
        filtered = [
            e
            for e in events
            if e.get("event") in selected_types
            and (selected_model == "All models" or e.get("model") == selected_model)
        ]
        filter_cols[2].download_button(
            "Export CSV",
            data=_events_csv(filtered),
            file_name="unorouter-events.csv",
            mime="text/csv",
            icon=":material/download:",
            key="export_events",
            disabled=not filtered,
            width="stretch",
        )

        if not events:
            _html(
                _empty_html(
                    "No rotation events yet",
                    "Send a chat message or run the batch summarization to start the log.",
                )
            )
        elif not filtered:
            _html(_empty_html("No events match these filters", "Widen the event types or pick all models."))
        else:
            shown = filtered[-500:]
            st.caption(
                f"Showing {len(shown)} of {len(events)} events"
                + (" (latest 500 of the filtered set)" if len(filtered) > len(shown) else "")
            )
            _html(_events_table_html(shown))


# ---------------------------------------------------------------------------
# Page: Settings
# ---------------------------------------------------------------------------


def _page_settings(rotator: FreeModelRotator) -> None:
    _page_header(
        "Settings",
        "Configure your API key and the free model pool. Changes apply to the running rotator.",
    )
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            _panel_title(
                "UnoRouter API key",
                "Defaults to UNOROUTER_API_KEY from .env. Kept only in this session.",
            )
            st.text_input(
                "UnoRouter API key",
                value=st.session_state.api_key_input,
                type="password",
                key="w_api_key",
                on_change=_sync_api_key,
                placeholder="Paste your UnoRouter API key",
                label_visibility="collapsed",
            )
        with st.container(border=True):
            _panel_title(
                "Free model pool",
                "One model ID per line (commas work too). Edit or add UnoRouter model IDs ending in :free.",
            )
            st.text_area(
                "Free model pool (one per line)",
                value=st.session_state.models_text,
                key="w_models_text",
                height=240,
                on_change=_sync_models,
                label_visibility="collapsed",
            )
            parsed_models = _parse_models(st.session_state.models_text)
            st.caption(f"Active models in pool: {len(parsed_models)}")
            if not parsed_models:
                _html(
                    '<div class="notice">The pool is empty, so the default models are in use. '
                    "Add at least one model ID to use your own list.</div>"
                )
            button_cols = st.columns(3)
            button_cols[0].button(
                "Reset rotator",
                icon=":material/restart_alt:",
                type="primary",
                key="reset_settings",
                on_click=_reset_rotator,
                width="stretch",
            )
            button_cols[1].button(
                "Sync live :free",
                icon=":material/sync:",
                key="sync_live_models",
                on_click=_sync_live_models,
                width="stretch",
            )
            button_cols[2].button(
                "Restore default",
                icon=":material/undo:",
                key="restore_models",
                on_click=_restore_default_models,
                width="stretch",
            )
    with right:
        key_state = _chip("Set", "mint") if rotator.api_key else _chip("Missing", "amber")
        _html(
            f"""
            <div class="panel-box"><div class="panel-title">Rotation engine</div>
            <div class="panel-sub">Read-only details of the running rotator.</div>
            <dl class="kv">
            <dt>Endpoint</dt><dd>{_esc(BASE_URL)}</dd>
            <dt>API key</dt><dd>{key_state}</dd>
            <dt>Models in pool</dt><dd>{len(rotator.models)}</dd>
            <dt>Default cooldown</dt><dd>{int(DEFAULT_COOLDOWN_SECONDS)}s</dd>
            <dt>Strategy</dt><dd>Round-robin with Retry-After</dd>
            </dl></div>
            """
        )
        st.write("")
        with st.container(border=True):
            _panel_title("Chat session", f"{len(st.session_state.messages)} messages in this session.")
            st.button(
                "Clear chat history",
                icon=":material/delete:",
                key="clear_chat_settings",
                on_click=_clear_chat,
                disabled=not st.session_state.messages,
                width="stretch",
            )


# ---------------------------------------------------------------------------
# App entrypoint
# ---------------------------------------------------------------------------

PAGE_RENDERERS = {
    "Overview": _page_overview,
    "AI Playground": _page_playground,
    "Batch Processing": _page_batch,
    "Model Pool": _page_pool,
    "Analytics & Logs": _page_analytics,
    "Settings": _page_settings,
}

_inject_css()
_init_session_state()
_render_sidebar()

PAGE_RENDERERS[st.session_state.current_page](st.session_state.rotator)
