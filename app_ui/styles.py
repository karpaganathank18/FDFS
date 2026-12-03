"""Figma-derived design system for SeatFinder (Phase 1.6).

The palette, type scale, radii and spacing were extracted from the Figma frame
(file MbBX3p5UfmppCcQkU8JHdC, node 1:2) via the Figma MCP ``get_design_context``
tool. The design is a minimal monochromatic dark interface (Tailwind "zinc"
scale) with white primary actions and restrained emerald status colour, set in
Inter.

Streamlit widgets are styled by targeting the ``st-key-<key>`` class Streamlit
puts on a keyed widget's wrapper, so individual buttons (chips, timing cards,
the stepper, the white CTA) can look distinct without custom components.
"""

from __future__ import annotations

import base64

import streamlit as st

from . import icons

# --- Exact tokens from Figma ------------------------------------------------ #
BG = "#09090b"  # page background (zinc-950)
SURFACE = "#0c0c0c"  # cards / panels
SURFACE_2 = "#18181b"  # inputs / unselected chips (zinc-900)
BORDER = "#27272a"  # subtle border (zinc-800)
BORDER_STRONG = "#3f3f46"  # stronger border (zinc-700)
TEXT = "#fafafa"  # primary text
TEXT_2 = "#e4e4e7"  # secondary (zinc-200)
TEXT_3 = "#d4d4d8"  # zinc-300
MUTED = "#a1a1aa"  # zinc-400
MUTED_2 = "#71717a"  # zinc-500
GREEN = "#34d399"  # emerald-400 (success)
GREEN_BG = "#022c22"  # emerald-950
GREEN_BORDER = "rgba(16,185,129,0.5)"
WHITE = "#ffffff"
ON_WHITE = "#09090b"

_TIMINGS = {
    "morning": ("sunrise", "6 AM – 12 PM"),
    "afternoon": ("sun", "12 PM – 4 PM"),
    "evening": ("sunset", "4 PM – 8 PM"),
    "night": ("moon", "8 PM – 12 AM"),
}


def _data_uri(name: str, color: str, size: int = 16) -> str:
    svg = icons.icon(name, size=size).replace("currentColor", color)
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def _timing_css() -> str:
    """Per-key CSS for the 2x2 timing cards: left icon + injected time range."""
    rules = []
    for key, (glyph, rng) in _TIMINGS.items():
        muted_icon = _data_uri(glyph, MUTED)
        dark_icon = _data_uri(glyph, ON_WHITE)
        sel = f'div[class*="st-key-tcard_{key}"] button'
        rules.append(f"""
        {sel} {{
          background-image: url("{muted_icon}");
          background-repeat: no-repeat; background-position: 14px 14px;
          background-size: 16px 16px;
        }}
        {sel}::after {{ content: "{rng}"; }}
        {sel}[kind="primary"] {{
          background-color:{WHITE}; color:{ON_WHITE};
          background-image: url("{dark_icon}");
          background-repeat:no-repeat; background-position:14px 14px; background-size:16px 16px;
        }}
        """)
    return "\n".join(rules)


def inject() -> None:
    st.markdown(_css(), unsafe_allow_html=True)


def _css() -> str:
    return f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

/* Hide Streamlit's own top chrome so our nav sits flush and is never clipped. */
header[data-testid="stHeader"] {{ display: none; }}
[data-testid="stToolbar"] {{ display: none; }}
#MainMenu, footer {{ display: none; }}

:root {{
  --bg:{BG}; --surface:{SURFACE}; --surface-2:{SURFACE_2};
  --border:{BORDER}; --border-strong:{BORDER_STRONG};
  --text:{TEXT}; --text-2:{TEXT_2}; --text-3:{TEXT_3};
  --muted:{MUTED}; --muted-2:{MUTED_2};
  --green:{GREEN}; --green-bg:{GREEN_BG}; --green-border:{GREEN_BORDER};
}}

html, body, [class*="css"], .stApp {{
  font-family: 'Inter', system-ui, -apple-system, sans-serif;
}}
.stApp {{ background: var(--bg); }}
.block-container {{
  max-width: 1240px; padding: 0.6rem 24px 4rem; margin: 0 auto;
}}
hr {{ display: none; }}

/* Typography helpers */
.sf-h1 {{ font-size: 28px; font-weight: 800; letter-spacing: -0.6px; color: var(--text); line-height: 34px; margin: 0; }}
.sf-sub {{ font-size: 14px; color: var(--muted); margin: 6px 0 0; line-height: 20px; }}
.sf-h2 {{ font-size: 20px; font-weight: 700; letter-spacing: -0.4px; color: var(--text); line-height: 28px; margin: 0; }}
.sf-h3 {{ font-size: 15px; font-weight: 600; color: var(--text); margin: 0; }}
.sf-label {{ font-size: 13px; font-weight: 500; color: var(--text-2); margin: 0 0 8px; }}
.sf-desc {{ font-size: 12px; color: var(--muted-2); margin: 2px 0 0; }}
.sf-muted {{ color: var(--muted); }}
.sf-green {{ color: var(--green); }}

/* ---- Top navigation bar ---- */
.sf-nav {{
  display:flex; align-items:center; gap:28px; height:63px;
  border-bottom:1px solid var(--border); margin:0 -24px 8px; padding:0 24px;
}}
.sf-brand {{ display:flex; align-items:center; gap:10px; font-weight:700; font-size:16px; color:var(--text); }}
.sf-brand .mark {{ width:32px; height:32px; border-radius:8px; background:var(--text);
  display:flex; align-items:center; justify-content:center; color:var(--bg); }}
.sf-navlinks {{ display:flex; align-items:center; gap:4px; }}
.sf-navlink {{ font-size:13px; color:var(--muted); padding:7px 13px; border-radius:8px; }}
.sf-navlink.active {{ color:var(--text); background:var(--surface-2); font-weight:600; }}
.sf-navlink.soon {{ color:var(--muted-2); }}
.sf-navlink.soon::after {{ content:" • soon"; font-size:10px; color:var(--muted-2); }}
.sf-iconbtn {{ width:34px; height:34px; border-radius:8px; border:1px solid var(--border);
  background:var(--surface-2); color:var(--muted); display:flex; align-items:center; justify-content:center; }}
.sf-iconbtn.soon {{ opacity:.55; }}
div[class*="st-key-nav_city"] button {{ background:var(--surface-2); border:1px solid var(--border);
  color:var(--text-2); border-radius:8px; height:34px; font-size:13px; padding:0 12px; font-weight:500; }}
div[class*="st-key-nav_city"] button:hover {{ border-color:var(--border-strong); }}
/* City picker dialog: landmark tiles */
div[class*="st-key-pop_"] button, div[class*="st-key-all_"] button, div[class*="st-key-match_"] button {{
  background:var(--surface-2); border:1px solid var(--border); color:var(--text-2); border-radius:8px; font-size:12px;
}}
div[class*="st-key-pop_"] button[kind="primary"] {{ background:var(--text); color:var(--bg); border-color:var(--text); }}

/* ---- Hero ---- */
.sf-hero {{ margin: 24px 0 8px; }}

/* ---- Explore tabs underline (segmented control restyle) ---- */
div[data-testid="stSegmentedControl"] [role="radiogroup"] {{ gap: 24px; background: transparent; border: none; }}
div[data-testid="stSegmentedControl"] button {{
  background: transparent !important; border: none !important; border-radius: 0 !important;
  color: var(--muted) !important; padding: 2px 0 8px !important; font-size: 14px !important;
  border-bottom: 2px solid transparent !important; font-weight: 500 !important;
}}
div[data-testid="stSegmentedControl"] button[aria-checked="true"],
div[data-testid="stSegmentedControl"] button[kind="primary"] {{
  color: var(--text) !important; border-bottom: 2px solid var(--text) !important; font-weight: 600 !important;
}}

/* Catalogue info chip (details shown on hover) */
.sf-info {{ display:inline-flex; align-items:center; gap:6px; color:var(--muted);
  font-size:12px; cursor:help; }}
.sf-info svg {{ flex:0 0 auto; }}

/* Carousel Prev / Next / Refresh: three equal 38px squares, 8px apart.
   Scoped to the nested toolbar columns only (a column inside a column that
   holds a car_ button) so the outer Explore-movies header is untouched. */
div[data-testid="stColumn"] div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-car_"]) {{
  gap:8px;
}}
div[data-testid="stColumn"] div[data-testid="stColumn"]:has(div[class*="st-key-car_"]) {{
  width:38px; min-width:38px; flex:0 0 38px;
}}
div[class*="st-key-car_"] button {{
  width:38px; height:38px; min-width:38px; padding:0; flex:0 0 auto;
  display:flex; align-items:center; justify-content:center;
  background:var(--surface-2); border:1px solid var(--border);
  color:var(--text-2); border-radius:8px; font-size:15px; line-height:1;
}}

/* ---- Movie carousel ---- */
.sf-car {{ display:none; }}
/* The carousel marker lives in the first column only. Collapsing its whole
   element container (not just the span) removes the extra vertical gap that
   used to push the first card down, so every card shares one top baseline.
   The node stays in the DOM, so the :has(.sf-car) selectors below still
   match. */
div[data-testid="stElementContainer"]:has(.sf-car) {{ display:none; }}
/* Carousel scroller: keep horizontal scroll (buttons, trackpad, keyboard) but
   hide the scrollbar. Scoped to this container only, so the page's vertical
   scrollbar and other components are untouched. padding-bottom dropped since
   no scrollbar space needs reserving. */
div[data-testid="stHorizontalBlock"]:has(.sf-car) {{
  flex-wrap: nowrap; overflow-x: auto; overflow-y: hidden; gap: 13px; padding-bottom: 0;
  scrollbar-width: none; -ms-overflow-style: none;
}}
div[data-testid="stHorizontalBlock"]:has(.sf-car) > div[data-testid="stColumn"] {{
  min-width: 200px; max-width: 200px; flex: 0 0 200px;
}}
div[data-testid="stHorizontalBlock"]:has(.sf-car)::-webkit-scrollbar {{ display: none; }}
.mv-card {{ position:relative; border-radius:12px; overflow:hidden; border:1px solid var(--border); background:var(--surface); }}
/* Selected uses a 1px ring via box-shadow (not a thicker border) so selected
   and unselected cards keep identical dimensions. */
.mv-card.selected {{ border-color:var(--text); box-shadow:0 0 0 1px var(--text); }}
.mv-poster {{ width:100% !important; aspect-ratio:2/3; height:auto; object-fit:cover !important;
  object-position:center; display:block; background:#111; border-radius:0; }}
.mv-badge {{ position:absolute; top:10px; right:10px; width:26px; height:26px; border-radius:50%;
  background:var(--text); color:var(--bg); display:flex; align-items:center; justify-content:center; }}
.mv-tag {{ position:absolute; left:10px; bottom:10px; font-size:10px; font-weight:600; padding:3px 8px;
  border-radius:4px; backdrop-filter:blur(4px); }}
.mv-tag.open {{ background:#142E21; color:#4ADE80; border:1px solid rgba(74,222,128,0.3); }}
.mv-tag.advance {{ background:#30250F; color:#FBBF24; border:1px solid rgba(251,191,36,0.3); }}
.mv-tag.upcoming {{ background:rgba(39,39,42,0.75); color:var(--text-2); border:1px solid var(--border-strong); }}
.mv-tag.unknown {{ background:rgba(39,39,42,0.6); color:var(--muted); border:1px solid var(--border); }}
/* Reserve exactly two lines for every title so a one- or two-line title never
   shifts the Select button below it off the shared bottom baseline. */
.mv-title {{ font-size:13px; font-weight:600; color:var(--text); margin-top:8px; line-height:18px;
  height:36px; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
  overflow:hidden; text-overflow:ellipsis; }}
/* Compact selection control under each poster (replaces old gold button) */
div[class*="st-key-mv_"] button {{
  width:100%; background:transparent; border:1px solid var(--border); color:var(--muted);
  border-radius:8px; padding:4px 0; font-size:12px; font-weight:500; margin-top:6px;
}}
div[class*="st-key-mv_"] button[kind="primary"] {{ background:var(--text); color:var(--bg); border-color:var(--text); }}

/* ---- Panels / cards ---- */
.sf-panel, .sf-card {{ background:var(--surface); border:1px solid var(--border-strong); border-radius:16px; }}
.sf-panel {{ padding:25px; }}
/* Native bordered container (used for the unified preferences panel) */
div[data-testid="stVerticalBlockBorderWrapper"] {{
  background:var(--surface); border:1px solid var(--border-strong) !important;
  border-radius:16px; padding:24px;
}}
.sf-coltitle {{ margin-bottom:14px; }}
.sf-notice {{ display:flex; align-items:center; gap:8px; color:var(--muted); font-size:12px; margin:14px 0 0; }}
.sf-notice .ic {{ color:var(--green); display:inline-flex; }}

/* ---- Add theatre (dashed trigger button) ---- */
div[class*="st-key-open_add"] button {{
  width:100%; background:transparent; border:1px dashed var(--border-strong); color:var(--text-2);
  border-radius:8px; padding:10px 0; font-size:13px; font-weight:500; margin-bottom:10px;
}}
div[class*="st-key-open_add"] button:hover {{ border-color:var(--text-2); color:var(--text); }}
/* Reorder / remove buttons on theatre rows: wide, easy tap targets. */
div[class*="st-key-up_"] button, div[class*="st-key-dn_"] button, div[class*="st-key-rm_"] button {{
  min-width:40px; width:100%; padding:0; height:40px; background:var(--surface-2);
  border:1px solid var(--border); color:var(--text-2); border-radius:8px;
  font-size:16px; line-height:1; display:flex; align-items:center; justify-content:center;
}}
div[class*="st-key-up_"] button:hover, div[class*="st-key-dn_"] button:hover {{
  border-color:var(--border-strong); color:var(--text);
}}
div[class*="st-key-rm_"] button:hover {{ border-color:#7f1d1d; color:#f87171; }}
div[class*="st-key-up_"] button:disabled, div[class*="st-key-dn_"] button:disabled {{ opacity:.4; }}

/* Multiselect tags (selected chips inside the input box).
   Streamlit's primaryColor (#fafafa) makes BaseWeb render white chip
   backgrounds. We keep that and force dark text so it stays readable. */
[data-testid="stMultiSelect"] div[data-baseweb="select"] > div {{
  background:var(--surface-2); border:1px solid var(--border); color:var(--text);
}}
[data-testid="stMultiSelect"] [data-baseweb="tag"] {{
  background:#fafafa !important;
  color:#09090b !important;
  border:1px solid #d4d4d8 !important;
}}
[data-testid="stMultiSelect"] [data-baseweb="tag"] span,
[data-testid="stMultiSelect"] [data-baseweb="tag"] * {{
  color:#09090b !important;
}}
/* Dropdown option list: dark surface, light text — no white-on-white. */
[data-baseweb="popover"] [role="listbox"],
[data-baseweb="popover"] ul,
[data-baseweb="menu"],
[data-baseweb="menu"] ul {{
  background:#18181b !important;
}}
[data-baseweb="menu"] li,
[data-baseweb="menu"] li *,
li[role="option"],
[role="option"] {{
  background:#18181b !important;
  color:#e4e4e7 !important;
}}
[data-baseweb="menu"] li:hover,
li[role="option"]:hover,
[role="option"]:hover,
[role="option"][aria-selected="true"] {{
  background:#27272a !important;
  color:#fafafa !important;
}}
/* Centered Add-theatre dialog: readable dark text everywhere */
div[role="dialog"] {{ color:#e4e4e7; }}
div[role="dialog"] h1, div[role="dialog"] h2,
div[role="dialog"] h3, div[role="dialog"] p,
div[role="dialog"] label, div[role="dialog"] span,
[data-testid="stDialog"] [data-testid="stVerticalBlock"] {{
  color:#e4e4e7;
}}
/* Input fields inside the dialog */
div[role="dialog"] input {{
  background:#18181b !important;
  color:#fafafa !important;
  border:1px solid #3f3f46 !important;
}}

/* ---- Theatre priority rows ---- */
.sf-trow {{ display:flex; align-items:center; gap:10px; height:40px; padding:0 13px;
  border:1px solid var(--border); border-radius:8px; background:var(--surface-2); margin-bottom:8px; }}
.sf-trow .num {{ color:var(--muted); font-size:12px; width:12px; }}
.sf-trow .name {{ color:var(--text); font-size:13px; font-weight:500; flex:1; min-width:0;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.sf-trow .first {{ font-size:10px; color:var(--green); background:var(--green-bg);
  border:1px solid var(--green-border); border-radius:4px; padding:2px 7px; }}

/* ---- Language chips + timing cards + small buttons share the button base ---- */
.stButton > button {{
  background:var(--surface-2); border:1px solid var(--border); color:var(--text-2);
  border-radius:8px; font-weight:500; font-size:13px; transition:border-color .12s, background .12s;
}}
.stButton > button:hover {{ border-color:var(--border-strong); color:var(--text); }}
.stButton > button[kind="primary"] {{ background:var(--text); color:var(--bg); border-color:var(--text); font-weight:600; }}
.stButton > button[kind="primary"]:hover {{ background:var(--text-2); }}

/* Language chips */
div[class*="st-key-chip_"] button {{ border-radius:8px; padding:6px 14px; }}
div[class*="st-key-chip_"] button[kind="primary"]::before {{ content:"\\2713  "; }}

/* Timing cards (2x2): tall, left aligned, icon + 2nd line injected via CSS */
div[class*="st-key-tcard_"] button {{
  height:59px; width:100%; text-align:left; padding:0 14px 0 38px; border-radius:8px;
  font-size:14px; font-weight:500; line-height:16px; position:relative;
}}
div[class*="st-key-tcard_"] button p {{ margin:0; }}
div[class*="st-key-tcard_"] button::after {{
  display:block; font-size:12px; font-weight:400; color:var(--muted); margin-top:3px;
}}
div[class*="st-key-tcard_"] button[kind="primary"]::after {{ color:var(--muted-2); }}
{_timing_css()}

/* Adjacent-seat stepper */
.sf-stepper {{ display:flex; align-items:center; border:1px solid var(--border); border-radius:8px; overflow:hidden; background:var(--surface-2); }}
div[class*="st-key-seat_minus"] button, div[class*="st-key-seat_plus"] button {{
  background:transparent; border:none; color:var(--text); border-radius:0; min-width:30px; font-size:16px; font-weight:600;
}}
.sf-seatcount {{ min-width:30px; text-align:center; color:var(--text); font-weight:700; font-size:14px; }}

/* Show-date input */
div[class*="st-key-pref_date"] input {{ background:var(--surface-2); border:1px solid var(--border);
  color:var(--text); border-radius:8px; height:38px; }}

/* Text input (search) */
div[data-testid="stTextInput"] input {{ background:var(--surface-2); border:1px solid var(--border);
  color:var(--text); border-radius:8px; }}

/* Advanced + activity expanders */
details[data-testid="stExpander"], div[data-testid="stExpander"] {{
  background:var(--surface); border:1px solid var(--border); border-radius:10px;
}}
div[data-testid="stExpander"] summary {{ font-size:13px; color:var(--text-2); }}

/* ---- Primary white search CTA ---- */
div[class*="st-key-sf_find"] button, div[class*="st-key-sf_again"] button {{
  width:100%; background:var(--text); color:var(--bg); border:1px solid var(--text);
  border-radius:12px; height:44px; font-weight:700; font-size:14px;
}}
div[class*="st-key-sf_find"] button:disabled {{ background:var(--surface-2); color:var(--muted-2); border-color:var(--border); }}

/* ---- Results ---- */
.sf-res-head {{ display:flex; align-items:center; justify-content:space-between; margin:8px 0 12px; }}
.sf-dot {{ width:6px; height:6px; border-radius:50%; background:var(--green); display:inline-block; margin-right:8px; }}
.sf-summary {{ display:flex; align-items:center; gap:12px; background:var(--surface); border:1px solid var(--border);
  border-radius:10px; padding:11px 17px; font-size:13px; color:var(--muted); }}
.sf-summary img {{ width:24px; height:32px; object-fit:cover; border-radius:3px; border:1px solid var(--border); }}
.sf-summary b {{ color:var(--text); font-weight:600; }}

.sf-best {{ padding:25px; }}
.sf-best .flag {{ display:flex; align-items:center; gap:8px; color:var(--green); font-weight:600; font-size:12px; }}
.sf-prio-tag {{ border:1px solid var(--border); border-radius:4px; padding:5px 11px; color:var(--muted); font-size:11px; }}
.sf-best .theatre {{ font-size:20px; font-weight:700; color:var(--text); letter-spacing:-0.5px; line-height:28px; margin:0; }}
.sf-time {{ font-size:24px; font-weight:800; color:var(--text); letter-spacing:-0.6px; line-height:32px; }}
.sf-lang-tag {{ background:var(--green-bg); border:1px solid rgba(16,185,129,0.3); color:var(--green);
  border-radius:4px; padding:3px 9px; font-size:11px; font-weight:600; }}
.sf-lang-tag.unknown {{ background:rgba(39,39,42,0.6); border-color:var(--border); color:var(--muted); }}
.sf-metric-l {{ font-size:11px; color:var(--muted-2); }}
.sf-metric-v {{ font-size:12px; font-weight:600; color:var(--text-2); }}
.sf-metric-v.green {{ color:var(--green); }}
.sf-poster-thumb {{ width:80px; height:112px; object-fit:cover; border-radius:8px; border:1px solid var(--border-strong); }}

/* Seat strip */
.sf-seatrow {{ display:flex; gap:8px; }}
.sf-seat {{ flex:1; text-align:center; border-radius:8px; padding:9px 0; font-size:12px; font-weight:600; }}
.sf-seat.white {{ background:#fff; color:#09090b; border:1px solid #fff; font-weight:700; }}
.sf-seat.green {{ background:rgba(2,44,34,0.72); color:var(--green); border:1px solid var(--green-border); }}

/* Booking CTA (inside best-match card) as a link */
a.sf-booking {{ display:flex; align-items:center; justify-content:center; gap:8px; width:100%;
  background:#fff; color:#09090b !important; border-radius:12px; padding:12px 0; font-weight:700; font-size:14px;
  text-decoration:none; }}
.sf-disclaimer {{ text-align:center; color:var(--muted-2); font-size:11px; margin-top:8px; }}

/* Alternative rows */
.sf-alt {{ display:flex; align-items:center; justify-content:space-between;
  border:1px solid var(--border); border-radius:10px; padding:16px 17px; margin-top:10px; background:var(--surface); }}
.sf-alt .info {{ display:flex; align-items:center; gap:8px; font-size:13px; color:var(--muted); }}
.sf-alt .info b {{ color:var(--text); font-weight:600; }}
a.sf-viewshow {{ display:inline-flex; align-items:center; gap:6px; border:1px solid var(--border-strong);
  border-radius:8px; padding:7px 13px; color:var(--text-2) !important; font-size:12px; text-decoration:none; }}

/* Status pill colours reused in notices */
.sf-pill {{ font-size:11px; font-weight:600; padding:2px 8px; border-radius:4px; }}

/* ---- Navigation buttons (Explore / My Alerts / Activity) ---- */
div[class*="st-key-nav_explore"] button, div[class*="st-key-nav_alerts"] button,
div[class*="st-key-nav_activity"] button {{
  background:transparent; border:none; box-shadow:none; color:var(--muted);
  font-size:13px; font-weight:500; padding:7px 13px; border-radius:8px; height:34px;
}}
div[class*="st-key-nav_explore"] button:hover, div[class*="st-key-nav_alerts"] button:hover,
div[class*="st-key-nav_activity"] button:hover {{ color:var(--text); background:var(--surface-2); }}
div[class*="st-key-nav_explore"] button[kind="primary"],
div[class*="st-key-nav_alerts"] button[kind="primary"],
div[class*="st-key-nav_activity"] button[kind="primary"] {{
  background:var(--surface-2); color:var(--text); font-weight:600; border:none;
}}
/* Icon-only header buttons (bell / settings): SVG drawn as a CSS background. */
div[class*="st-key-nav_bell"] button, div[class*="st-key-nav_settings"] button {{
  width:38px; min-width:38px; height:34px; padding:0; color:transparent;
  background-color:var(--surface-2); border:1px solid var(--border); border-radius:8px;
  background-repeat:no-repeat; background-position:center; background-size:16px 16px;
}}
div[class*="st-key-nav_bell"] button {{ background-image:url("{_data_uri("bell", MUTED)}"); }}
div[class*="st-key-nav_settings"] button {{ background-image:url("{_data_uri("settings", MUTED)}"); }}
div[class*="st-key-nav_bell"] button:hover, div[class*="st-key-nav_settings"] button:hover {{
  border-color:var(--border-strong);
}}

/* ---- Alerts / Activity pages ---- */
.sf-page-head {{ margin:18px 0 6px; }}
.sf-stats {{ display:flex; gap:12px; flex-wrap:wrap; margin:12px 0 18px; }}
.sf-stat {{ flex:1; min-width:150px; background:var(--surface); border:1px solid var(--border);
  border-radius:12px; padding:14px 16px; }}
.sf-stat .v {{ font-size:24px; font-weight:800; color:var(--text); letter-spacing:-0.5px; }}
.sf-stat .l {{ font-size:12px; color:var(--muted); margin-top:2px; }}

.sf-worker {{ display:flex; align-items:center; gap:8px; font-size:12px; border-radius:10px;
  padding:9px 14px; margin:6px 0 14px; border:1px solid var(--border); }}
.sf-worker.on {{ background:var(--green-bg); border-color:var(--green-border); color:var(--green); }}
.sf-worker.off {{ background:#2a1416; border-color:#7f1d1d; color:#f87171; }}
.sf-worker .pulse {{ width:7px; height:7px; border-radius:50%; background:currentColor; }}

.sf-acard-head {{ display:flex; gap:14px; align-items:flex-start; }}
.sf-acard-head img {{ width:56px; height:80px; object-fit:cover; border-radius:8px;
  border:1px solid var(--border-strong); background:#111; }}
.sf-acard-name {{ font-size:16px; font-weight:700; color:var(--text); letter-spacing:-0.3px; }}
.sf-acard-sub {{ font-size:12px; color:var(--muted); margin-top:2px; }}
.sf-meta {{ display:flex; flex-wrap:wrap; gap:6px 18px; margin-top:12px; }}
.sf-meta .cell {{ min-width:120px; }}
.sf-meta .k {{ font-size:11px; color:var(--muted-2); }}
.sf-meta .val {{ font-size:12px; color:var(--text-2); font-weight:500; }}

.sf-astatus {{ font-size:11px; font-weight:600; padding:4px 10px; border-radius:20px;
  border:1px solid var(--border-strong); color:var(--text-2); white-space:nowrap; }}
.sf-astatus.match {{ background:var(--green-bg); border-color:var(--green-border); color:var(--green); }}
.sf-astatus.paused {{ color:var(--muted); }}
.sf-astatus.expired {{ color:var(--muted-2); }}
.sf-astatus.error {{ background:#2a1416; border-color:#7f1d1d; color:#f87171; }}
.sf-astatus.checking {{ background:#30250F; border-color:rgba(251,191,36,0.3); color:#FBBF24; }}

.sf-evt {{ display:flex; gap:10px; align-items:baseline; padding:9px 2px;
  border-bottom:1px solid var(--border); }}
.sf-evt .when {{ font-size:11px; color:var(--muted-2); min-width:132px; }}
.sf-evt .msg {{ font-size:13px; color:var(--text-2); flex:1; }}
.sf-evt .dot {{ width:7px; height:7px; border-radius:50%; margin-top:5px; }}
.sf-evt .dot.match {{ background:var(--green); }}
.sf-evt .dot.notification {{ background:#60a5fa; }}
.sf-evt .dot.error {{ background:#f87171; }}
.sf-evt .dot.activity {{ background:var(--muted-2); }}

/* ====================================================================== */
/* Phase 2.3 polish: shared components, compact status, responsive rules  */
/* ====================================================================== */

/* Compact status dot (monitoring indicator, pills) */
.sf-sdot {{ width:8px; height:8px; border-radius:50%; background:var(--muted-2);
  display:inline-block; flex:0 0 auto; }}
.sf-sdot.match {{ background:var(--green); }}
.sf-sdot.checking, .sf-sdot.paused {{ background:#FBBF24; }}
.sf-sdot.error {{ background:#f87171; }}
.sf-sdot.expired {{ background:var(--muted-2); }}

/* Compact monitoring indicator (replaces the big banner) */
.sf-monitor {{ display:flex; align-items:center; gap:9px; font-size:13px;
  color:var(--text-2); padding:2px 0; margin:2px 0 16px; flex-wrap:wrap; }}
.sf-monitor .label {{ font-weight:600; color:var(--text); }}
.sf-monitor .sub {{ color:var(--muted-2); font-size:12px; }}
.sf-monitor.off .label {{ color:#f87171; }}

/* Empty states */
.sf-empty {{ border:1px dashed var(--border-strong); border-radius:16px;
  padding:40px 24px; text-align:center; background:var(--surface); margin:8px 0 16px; }}
.sf-empty-ic {{ color:var(--muted); display:flex; justify-content:center; margin-bottom:12px; }}
.sf-empty-t {{ font-size:16px; font-weight:700; color:var(--text); }}
.sf-empty-b {{ font-size:13px; color:var(--muted); margin:6px auto 0; max-width:440px; line-height:19px; }}

/* Compact inline notices (small, not full-width banners) */
.sf-inline-notice {{ font-size:12px; color:var(--muted); border:1px solid var(--border);
  border-radius:8px; padding:8px 12px; margin:4px 0; background:var(--surface); }}
.sf-inline-notice.match {{ color:var(--green); border-color:var(--green-border); background:var(--green-bg); }}
.sf-inline-notice.error {{ color:#f87171; border-color:#7f1d1d; background:#2a1416; }}
.sf-inline-notice.checking {{ color:#FBBF24; border-color:rgba(251,191,36,0.3); background:#30250F; }}

/* Alert match highlight */
.sf-match {{ border:1px solid var(--green-border); background:var(--green-bg);
  border-radius:12px; padding:14px 16px; margin-top:12px; }}
.sf-match .mhead {{ display:flex; align-items:center; gap:8px; color:var(--green);
  font-weight:700; font-size:13px; }}
.sf-match .mrow {{ display:flex; flex-wrap:wrap; gap:6px 16px; margin-top:8px;
  font-size:13px; color:var(--text-2); }}
.sf-match .mrow b {{ color:var(--text); font-weight:600; }}
a.sf-book {{ display:inline-flex; align-items:center; justify-content:center; gap:8px;
  margin-top:12px; background:#fff; color:#09090b !important; border-radius:10px;
  padding:10px 18px; font-weight:700; font-size:13px; text-decoration:none; }}
.sf-match .note {{ color:var(--muted-2); font-size:11px; margin-top:8px; }}

/* Compact theatre-result rows (Latest results) */
.sf-tresult {{ display:flex; align-items:center; gap:10px; padding:7px 0;
  border-bottom:1px solid var(--border); font-size:13px; }}
.sf-tresult:last-child {{ border-bottom:none; }}
.sf-tresult .prio {{ color:var(--muted-2); font-size:11px; min-width:20px; }}
.sf-tresult .name {{ color:var(--text-2); flex:1; min-width:0; white-space:nowrap;
  overflow:hidden; text-overflow:ellipsis; }}
.sf-tresult .oc {{ font-size:12px; white-space:nowrap; }}
.sf-tresult .oc.match {{ color:var(--green); }}
.sf-tresult .oc.warn {{ color:#FBBF24; }}
.sf-tresult .oc.err {{ color:#f87171; }}
.sf-tresult .oc.muted {{ color:var(--muted); }}

/* Activity date group heading */
.sf-day {{ font-size:12px; font-weight:600; color:var(--muted); margin:16px 0 2px;
  letter-spacing:.2px; }}

/* Notification settings: connection / credential rows */
.sf-conn {{ display:flex; align-items:center; gap:8px; font-size:13px; color:var(--text-2); margin:3px 0; }}
.sf-conn.good {{ color:var(--green); }}
.sf-conn.bad {{ color:#f87171; }}
.sf-conn .sf-sdot {{ margin:0; }}

/* Keyboard focus visibility (accessibility) */
.stButton > button:focus-visible,
a.sf-book:focus-visible, a.sf-booking:focus-visible, a.sf-viewshow:focus-visible {{
  outline:2px solid var(--green); outline-offset:2px;
}}

/* ---- Responsive refinements (carousel keeps its own horizontal scroll) ---- */
@media (max-width: 1024px) {{
  .block-container {{ padding-left:18px; padding-right:18px; }}
}}
@media (max-width: 768px) {{
  .sf-nav {{ gap:14px; }}
  .sf-h1 {{ font-size:24px; line-height:30px; }}
  .sf-stat {{ min-width:calc(50% - 6px); }}
  .sf-meta .cell {{ min-width:calc(50% - 9px); }}
}}
@media (max-width: 480px) {{
  .sf-stat {{ min-width:100%; }}
  .sf-acard-head img {{ width:48px; height:68px; }}
  .sf-meta .cell {{ min-width:100%; }}
  .sf-evt .when {{ min-width:96px; }}
}}
</style>
"""
