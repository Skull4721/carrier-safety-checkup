from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime

import httpx
import pytest

from carrier_checkup import cli
from carrier_checkup.config import Settings, build_demo_http_provider, build_provider
from carrier_checkup.dot import InvalidDotNumberError
from carrier_checkup.providers import (
    CarrierNotFoundError,
    FixtureProvider,
    FixtureStore,
    LiveFmcsaProvider,
    ProviderConfigError,
    ProviderResult,
    ProviderUnavailableError,
)
from carrier_checkup.providers.base import CarrierDataProvider
from carrier_checkup.render import render_text, to_dict
from carrier_checkup.service import CheckupService

TODAY = date(2026, 6, 1)
NOW = datetime(2026, 6, 1, 15, 30, tzinfo=UTC)


def demo_service() -> CheckupService:
    store = FixtureStore(today=lambda: TODAY)
    return CheckupService(FixtureProvider(store, now=lambda: NOW), today=lambda: TODAY)


EXPECTED_DEMO = {
    "99000001": ("A", set()),
    "99000002": ("B", set()),
    "99000003": ("C", {"very_new_registration"}),
    "99000004": ("F", {"vehicle_oos_high", "driver_oos_high", "hazmat_oos_high", "fatal_crash"}),
    "99000005": ("F", {"not_allowed_to_operate", "authority_inactive", "insurance_missing"}),
    "99000006": ("C", {"fleet_inspection_mismatch"}),
}


@pytest.mark.parametrize(("dot", "expected"), EXPECTED_DEMO.items())
def test_demo_carriers_cover_each_scenario(dot, expected):
    grade, red_flags = expected
    card = demo_service().check(dot)
    assert card.grade == grade
    assert {f.code for f in card.red_flags} == red_flags
    assert card.is_demo
    assert "(DEMO)" in card.profile.legal_name


def test_fixture_dates_are_relative_to_today():
    card = demo_service().check("99000003")
    assert (TODAY - card.profile.registered_on).days == 74


def test_fixture_provider_satisfies_protocol_and_lists_demo_numbers():
    provider = FixtureProvider()
    assert isinstance(provider, CarrierDataProvider)
    with pytest.raises(CarrierNotFoundError, match="99000001"):
        provider.fetch("1")
    described = FixtureStore().describe()
    assert len(described) == 6
    assert all(name.endswith("(DEMO)") and scenario for _, name, scenario in described)


def test_service_validates_before_calling_provider():
    class Boom:
        name = "boom"
        is_demo = False

        def fetch(self, dot):
            raise AssertionError("should not be called")

    with pytest.raises(InvalidDotNumberError):
        CheckupService(Boom()).check("MC-12345")


def test_service_maps_empty_payload_to_not_found():
    class Empty:
        name = "empty"
        is_demo = False

        def fetch(self, dot):
            return ProviderResult(
                bundle={"carrier": {"content": None}}, fetched_at=NOW, source="x", is_demo=False
            )

    with pytest.raises(CarrierNotFoundError):
        CheckupService(Empty()).check("123")


def test_demo_http_provider_runs_real_resilience_path():
    provider, transport = build_demo_http_provider(ttl_seconds=0)
    service = CheckupService(provider)
    first = service.check("99000004")
    assert first.is_demo and not first.is_stale
    assert first.profile.registered_on is not None  # census came through the transport
    transport.outage = True
    second = service.check("99000004")
    assert second.is_stale
    assert "saved copy" in second.stale_reason
    with pytest.raises(ProviderUnavailableError):
        service.check("99000001")  # never fetched, so nothing saved
    provider.close()


def test_demo_transport_handles_unknown_and_odd_paths():
    provider, transport = build_demo_http_provider(ttl_seconds=0)
    with pytest.raises(CarrierNotFoundError):
        provider.fetch("12345")
    provider.close()
    client = httpx.Client(transport=transport)
    base = "https://demo.invalid"
    assert client.get(f"{base}/qc/services/carriers/99000001/basics").status_code == 404
    assert client.get(f"{base}/other").status_code == 404
    assert client.get(f"{base}/r.json", params={"dot_number": "1"}).json() == []
    client.close()


# --- render ----------------------------------------------------------------------------


def test_text_render_contains_key_sections():
    text = render_text(demo_service().check("99000004"))
    assert "DEMO MODE" in text
    assert "GRADE: F" in text
    assert "[RED FLAG]" in text
    assert "Data as of: 2026-06-01 15:30 UTC" in text
    assert "safer.fmcsa.dot.gov" in text
    assert "Informational only" in text
    # red flags are listed before good news
    assert text.index("[RED FLAG]") < text.index("[OK]")


def test_text_render_shows_stale_banner_and_notices():
    from dataclasses import replace

    card = replace(
        demo_service().check("99000001"),
        is_stale=True,
        stale_reason="FMCSA down.",
        notices=("Census missing.",),
    )
    text = render_text(card)
    assert "STALE DATA: FMCSA down." in text
    assert "Note: Census missing." in text


def test_json_render_is_serializable_and_complete():
    data = to_dict(demo_service().check("99000005"))
    json.dumps(data)
    assert data["grade"] == "F"
    assert data["profile"]["allowed_to_operate"] is False
    assert data["profile"]["insurance_bipd_on_file_usd"] == 0
    assert data["is_demo"] is True
    assert {"code", "severity", "points"} <= set(data["findings"][0])
    assert data["disclaimer"].startswith("Informational only")


# --- CLI -------------------------------------------------------------------------------


def run_cli(*argv, provider=None, settings=None):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(list(argv), provider=provider, settings=settings, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_cli_text_output():
    code, out, _ = run_cli("99000001", provider=FixtureProvider())
    assert code == cli.EXIT_OK
    assert "GRADE: A" in out


def test_cli_json_output():
    code, out, _ = run_cli("USDOT 99000006", "--json", provider=FixtureProvider())
    assert code == 0
    assert json.loads(out)["dot_number"] == "99000006"


def test_cli_demo_flag_builds_fixture_provider():
    code, out, _ = run_cli("99000002", "--demo", settings=Settings(web_key="real"))
    assert code == 0
    assert "DEMO MODE" in out


def test_cli_list_demo():
    code, out, _ = run_cli("--list-demo")
    assert code == 0
    assert out.count("(DEMO)") == 6


@pytest.mark.parametrize(
    ("argv", "exit_code", "message"),
    [
        ((), cli.EXIT_INVALID_INPUT, "give a USDOT number"),
        (("abc",), cli.EXIT_INVALID_INPUT, "digits only"),
        (("MC-1234",), cli.EXIT_INVALID_INPUT, "docket"),
        (("5",), cli.EXIT_NOT_FOUND, "not in the demo data"),
    ],
)
def test_cli_errors(argv, exit_code, message):
    code, _, err = run_cli(*argv, provider=FixtureProvider())
    assert code == exit_code
    assert message in err


class Raising:
    name = "raising"
    is_demo = False

    def __init__(self, exc):
        self.exc = exc

    def fetch(self, dot):
        raise self.exc


@pytest.mark.parametrize(
    ("exc", "exit_code"),
    [
        (ProviderUnavailableError("down"), cli.EXIT_UNAVAILABLE),
        (ProviderConfigError("bad key"), cli.EXIT_CONFIG),
    ],
)
def test_cli_provider_errors(exc, exit_code):
    code, _, err = run_cli("123", provider=Raising(exc))
    assert code == exit_code
    assert str(exc) in err


def test_cli_live_without_key_is_config_error():
    code, _, err = run_cli("123", "--live", settings=Settings(web_key=None))
    assert code == cli.EXIT_CONFIG
    assert "FMCSA_WEBKEY" in err


# --- settings --------------------------------------------------------------------------


def test_settings_from_env_and_mode_selection(tmp_path):
    s = Settings.from_env(
        {
            "FMCSA_WEBKEY": " k ",
            "CARRIER_CHECKUP_MODE": "LIVE",
            "CARRIER_CHECKUP_CACHE": str(tmp_path / "c.db"),
            "CARRIER_CHECKUP_CACHE_TTL_HOURS": "2",
            "CARRIER_CHECKUP_MAX_STALE_DAYS": "-1",
            "CARRIER_CHECKUP_TIMEOUT_SECONDS": "abc",
        }
    )
    assert s.web_key == "k"
    assert s.mode == "live"
    assert s.cache_ttl_hours == 2
    assert s.max_stale_days == 7  # invalid -> default
    assert s.timeout_seconds == 10
    assert not s.use_demo()
    provider = build_provider(s)
    assert isinstance(provider, LiveFmcsaProvider)
    provider.close()


def test_settings_defaults_to_demo_without_key():
    s = Settings.from_env({"CARRIER_CHECKUP_MODE": "bogus"})
    assert s.mode == "auto"
    assert s.use_demo()
    assert s.cache_path.name == "cache.sqlite3"
    assert Settings(mode="demo", web_key="x").use_demo()
    assert isinstance(build_provider(s), FixtureProvider)


def test_module_entry_point_runs():
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-m", "carrier_checkup", "99000001", "--demo"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0
    assert "GRADE: A" in proc.stdout
