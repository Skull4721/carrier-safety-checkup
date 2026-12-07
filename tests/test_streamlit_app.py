"""Smoke tests for the Streamlit UI using Streamlit's built-in AppTest runner."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("CARRIER_CHECKUP_MODE", "demo")
    monkeypatch.delenv("FMCSA_WEBKEY", raising=False)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    return at


def button(at, label_start: str):
    return next(b for b in at.button if b.label.startswith(label_start))


def page_html(at) -> str:
    return " ".join(m.value for m in at.markdown)


def test_initial_page_shows_demo_banner(app):
    assert not app.exception
    assert app.title[0].value == "Carrier Safety Checkup"
    assert any("Demo mode" in w.value for w in app.sidebar.warning)


def test_lookup_renders_report_card(app):
    app.text_input(key="dot_input").set_value("99000004")
    button(app, "Check").click()
    app.run()
    assert not app.exception
    html = page_html(app)
    assert "IRONSIDE HAULING CORP (DEMO)" in html
    assert "Red flag" in html
    assert any("DEMO DATA" in i.value for i in app.info)


def test_invalid_input_shows_error(app):
    app.text_input(key="dot_input").set_value("MC-12345")
    button(app, "Check").click()
    app.run()
    assert any("docket number" in e.value for e in app.error)


def test_sidebar_demo_button_and_outage_fallback(app):
    button(app, "99000003").click()
    app.run()
    assert "SWIFTLANE LOGISTICS LLC (DEMO)" in page_html(app)
    assert not app.warning or all("saved copy" not in w.value for w in app.warning)

    app.toggle(key="simulate_outage").set_value(True)
    button(app, "99000003").click()
    app.run()
    assert not app.exception
    assert any("saved copy" in w.value for w in app.warning)
    app.toggle(key="simulate_outage").set_value(False).run()
