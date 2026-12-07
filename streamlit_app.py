"""Streamlit UI for Carrier Safety Checkup.

Run locally:  streamlit run streamlit_app.py
All logic lives in the carrier_checkup package; this file only handles layout.
"""

from __future__ import annotations

import html
import os

import streamlit as st

from carrier_checkup.config import Settings, build_demo_http_provider, build_live_provider
from carrier_checkup.dot import InvalidDotNumberError
from carrier_checkup.grading import DEFAULT_RULES
from carrier_checkup.models import InspectionStats, ReportCard, Severity
from carrier_checkup.providers import FixtureStore, FixtureTransport
from carrier_checkup.providers.base import (
    CarrierNotFoundError,
    ProviderConfigError,
    ProviderUnavailableError,
)
from carrier_checkup.render import fmt_count, fmt_data_as_of, fmt_location, sorted_findings
from carrier_checkup.service import DISCLAIMER, CheckupService, safer_url

st.set_page_config(page_title="Carrier Safety Checkup", page_icon=":material/local_shipping:")


def _load_streamlit_secrets() -> None:
    """On Streamlit Community Cloud, secrets live in st.secrets. Copy known keys to env."""
    try:
        secrets = dict(st.secrets)
    except Exception:  # no secrets.toml locally is normal
        return
    for key in ("FMCSA_WEBKEY", "SOCRATA_APP_TOKEN", "CARRIER_CHECKUP_MODE"):
        if key in secrets:
            os.environ.setdefault(key, str(secrets[key]))


_load_streamlit_secrets()
SETTINGS = Settings.from_env()
DEMO = SETTINGS.use_demo()

GRADE_COLORS = {
    "A": "#1e7b4c",
    "B": "#4a7d1e",
    "C": "#9a6a00",
    "D": "#b45309",
    "F": "#b42318",
}
SEVERITY_STYLE = {
    Severity.RED_FLAG: ("Red flag", "#b42318", "#fdecea"),
    Severity.CAUTION: ("Caution", "#9a6a00", "#fff6e0"),
    Severity.INFO: ("Info", "#475467", "#f2f4f7"),
    Severity.GOOD: ("Good", "#1e7b4c", "#e8f5ee"),
}

st.markdown(
    """
<style>
.block-container {max-width: 920px; padding-top: 2rem;}
.cc-grade {display:flex; gap:1.25rem; align-items:center; padding:1rem 1.25rem;
  border-radius:12px; border:1px solid #e4e7ec; background:#fff; margin:0.5rem 0 1rem;}
.cc-letter {font-size:3.4rem; font-weight:800; color:#fff; width:5.5rem; height:5.5rem;
  border-radius:12px; display:flex; align-items:center; justify-content:center;}
.cc-name {font-size:1.3rem; font-weight:700; margin:0; color:#101828;}
.cc-sub {color:#475467; font-size:0.92rem; margin:0.15rem 0 0.4rem;}
.cc-summary {color:#101828; font-size:0.98rem; margin:0;}
.cc-finding {border-left:4px solid; padding:0.55rem 0.8rem; border-radius:6px;
  margin-bottom:0.5rem;}
.cc-finding b {color:#101828;}
.cc-finding p {margin:0.2rem 0 0; color:#344054; font-size:0.9rem;}
.cc-pill {font-size:0.72rem; font-weight:700; text-transform:uppercase; letter-spacing:.04em;
  padding:0.1rem 0.45rem; border-radius:999px; color:#fff; margin-right:0.4rem;}
.cc-pts {float:right; font-weight:700; color:#344054; font-variant-numeric:tabular-nums;}
.cc-bar-row {display:grid; grid-template-columns: 5.5rem 1fr 4rem; gap:0.6rem;
  align-items:center; font-size:0.88rem; margin:0.15rem 0;}
.cc-bar {height:0.7rem; border-radius:4px;}
.cc-track {background:#f2f4f7; border-radius:4px;}
.cc-meta {color:#475467; font-size:0.85rem;}
</style>
""",
    unsafe_allow_html=True,
)


@st.cache_resource
def get_demo_runtime() -> tuple[CheckupService, FixtureTransport]:
    # ttl 0: every lookup goes to the (simulated) network, so the outage switch shows
    # the saved-copy fallback immediately.
    provider, transport = build_demo_http_provider(ttl_seconds=0)
    return CheckupService(provider), transport


@st.cache_resource
def get_live_service() -> CheckupService:
    return CheckupService(build_live_provider(SETTINGS))


def get_service() -> CheckupService:
    if DEMO:
        service, transport = get_demo_runtime()
        transport.outage = bool(st.session_state.get("simulate_outage", False))
        return service
    return get_live_service()


# --- sidebar ---------------------------------------------------------------------------

with st.sidebar:
    st.subheader("Mode")
    if DEMO:
        st.warning(
            "**Demo mode.** Carriers below are fictional and use invented data in FMCSA's "
            "format. Set `FMCSA_WEBKEY` to look up real carriers."
        )
        st.caption("Try a demo USDOT number:")
        for dot, name, scenario in FixtureStore().describe():
            if st.button(f"{dot} - {name.replace(' (DEMO)', '')}", help=scenario, width="stretch"):
                st.session_state["dot_input"] = dot
                st.session_state["run_lookup"] = True
        st.divider()
        st.toggle(
            "Simulate FMCSA outage",
            key="simulate_outage",
            help="Makes the demo API return HTTP 503 so you can see retries, the saved-copy "
            "fallback and the circuit breaker.",
        )
    else:
        st.success(
            "**Live mode.** Data comes from FMCSA's QCMobile API and the Company "
            "Census File on data.transportation.gov."
        )
    st.divider()
    st.caption(DISCLAIMER)


# --- input -----------------------------------------------------------------------------

st.title("Carrier Safety Checkup")
st.write(
    "Type a USDOT number to get a plain-English safety report card for a trucking "
    "company, built from public FMCSA data."
)

with st.form("lookup"):
    cols = st.columns([4, 1])
    raw = cols[0].text_input(
        "USDOT number",
        key="dot_input",
        placeholder="e.g. 99000001" if DEMO else "e.g. 1234567",
        label_visibility="collapsed",
    )
    submitted = cols[1].form_submit_button("Check", type="primary", width="stretch")

run = submitted or st.session_state.pop("run_lookup", False)


# --- rendering helpers -----------------------------------------------------------------


def grade_block(card: ReportCard) -> None:
    p = card.profile
    color = GRADE_COLORS[card.grade]
    dba = f" (DBA {html.escape(p.dba_name)})" if p.dba_name else ""
    dockets = " | " + ", ".join(p.mc_numbers) if p.mc_numbers else ""
    st.markdown(
        f"""<div class="cc-grade">
  <div class="cc-letter" style="background:{color}">{card.grade}</div>
  <div>
    <p class="cc-name">{html.escape(p.legal_name)}{dba}</p>
    <p class="cc-sub">USDOT {html.escape(p.dot_number)}{html.escape(dockets)}
      &middot; {html.escape(fmt_location(p))} &middot; Score {card.score}/100</p>
    <p class="cc-summary">{html.escape(card.summary)}</p>
  </div>
</div>""",
        unsafe_allow_html=True,
    )


def oos_bars(label: str, stats: InspectionStats | None) -> str:
    if stats is not None and 0 < stats.inspections < DEFAULT_RULES.min_inspections_for_rate:
        n = stats.inspections
        return (
            f'<div class="cc-bar-row"><span><b>{label}</b></span>'
            f'<span class="cc-meta">Too few to judge ({n} inspection{"s" if n != 1 else ""})'
            "</span><span></span></div>"
        )
    if stats is None or stats.inspections == 0 or stats.oos_rate_pct is None:
        return (
            f'<div class="cc-bar-row"><span><b>{label}</b></span>'
            '<span class="cc-meta">No inspections</span><span></span></div>'
        )
    rate, avg = stats.oos_rate_pct, stats.national_average_pct
    scale = max(rate, avg, 1.0) * 1.15
    over = rate > avg
    color = "#b42318" if rate > avg * 1.5 else ("#b45309" if over else "#1e7b4c")
    return f"""
<div class="cc-bar-row"><span><b>{label}</b></span>
  <div class="cc-track"><div class="cc-bar" style="width:{rate / scale * 100:.1f}%;
    background:{color}"></div></div><span>{rate:.1f}%</span></div>
<div class="cc-bar-row"><span class="cc-meta">National</span>
  <div class="cc-track"><div class="cc-bar" style="width:{avg / scale * 100:.1f}%;
    background:#98a2b3"></div></div><span class="cc-meta">{avg:.1f}%</span></div>
<div class="cc-meta" style="margin:0 0 0.6rem 6.1rem">{stats.out_of_service} out of service
  in {stats.inspections} inspection{"s" if stats.inspections != 1 else ""}</div>"""


def finding_html(f) -> str:
    label, color, bg = SEVERITY_STYLE[f.severity]
    pts = f"{f.points:+d} pts" if f.points else "0 pts"
    return f"""<div class="cc-finding" style="border-color:{color}; background:{bg}">
  <span class="cc-pts">{pts}</span>
  <span class="cc-pill" style="background:{color}">{label}</span><b>{html.escape(f.title)}</b>
  <p>{html.escape(f.detail)}</p></div>"""


def show_report(card: ReportCard) -> None:
    if card.is_demo:
        st.info("DEMO DATA: this is a fictional carrier, not a real FMCSA record.")
    if card.is_stale:
        st.warning(f"**Showing a saved copy.** {card.stale_reason}")
    grade_block(card)

    p = card.profile
    m = st.columns(4)
    m[0].metric("Power units", fmt_count(p.power_units))
    m[1].metric("Drivers", fmt_count(p.drivers))
    m[2].metric(
        "Crashes (24 mo)",
        p.crashes.total,
        help=f"{p.crashes.fatal} fatal, {p.crashes.injury} injury, {p.crashes.towaway} tow-away",
    )
    m[3].metric("Safety rating", p.safety_rating or "Not rated")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Why this grade")
        st.caption(
            "Every carrier starts at 100 points. Each line shows what it added or took away."
        )
        st.markdown("".join(finding_html(f) for f in sorted_findings(card)), unsafe_allow_html=True)
    with right:
        st.subheader("Out-of-service rates")
        st.caption(
            "Share of roadside inspections in the last 24 months that ended with the "
            "truck or driver ordered off the road."
        )
        st.markdown(
            oos_bars("Vehicle", p.vehicle)
            + oos_bars("Driver", p.driver)
            + (oos_bars("Hazmat", p.hazmat) if p.hazmat and p.hazmat.inspections else ""),
            unsafe_allow_html=True,
        )
        st.subheader("Company details")
        allowed = {True: "Yes", False: "No", None: "Not reported"}[p.allowed_to_operate]
        rows = {
            "Allowed to operate": allowed,
            "Entity type": p.entity_type or "Not reported",
            "Operation": p.operation or "Not reported",
            "Registered": f"{p.registered_on:%b %d, %Y}" if p.registered_on else "Not available",
            "Liability insurance": (
                f"${p.insurance.bipd_on_file_thousands * 1000:,} on file"
                if p.insurance.bipd_on_file_thousands
                else "None on file"
            ),
        }
        st.markdown("\n".join(f"- **{k}:** {html.escape(str(v))}" for k, v in rows.items()))

    for notice in card.notices:
        st.caption(f"Note: {notice}")
    st.markdown(
        f'<p class="cc-meta">Data as of {fmt_data_as_of(card)} &middot; Source: '
        f"{html.escape(card.source)}<br>National averages: "
        f"{html.escape(p.national_averages_source)}<br>"
        f'<a href="{safer_url(p.dot_number)}" target="_blank">Verify on FMCSA SAFER</a></p>',
        unsafe_allow_html=True,
    )


# --- run -------------------------------------------------------------------------------

if run:
    try:
        with st.spinner("Checking FMCSA records..."):
            report = get_service().check(raw)
    except InvalidDotNumberError as exc:
        st.error(str(exc))
    except CarrierNotFoundError as exc:
        st.error(str(exc))
    except ProviderConfigError as exc:
        st.error(f"Configuration problem: {exc}")
    except ProviderUnavailableError as exc:
        st.error(f"FMCSA data is unavailable right now. {exc}")
    else:
        show_report(report)
elif DEMO:
    st.caption("Pick a demo carrier in the sidebar, or type 99000001 to 99000006.")

st.divider()
st.caption(DISCLAIMER)
