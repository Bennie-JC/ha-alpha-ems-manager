"""Pure parts of the real-HA dashboard harness. None of these start Home Assistant."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts.dashboard_e2e import (
    RELEASE_CHECK_HA_VERSION,
    boot,
    drive,
    expect,
    seed,
    token,
)
from tests.fixtures import beta58_seed as fixture

ROOT = Path(__file__).resolve().parents[1]


def test_default_version_is_the_release_check_version() -> None:
    assert boot.build_parser().parse_args([]).ha_version == RELEASE_CHECK_HA_VERSION


def test_help_exits_zero() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.dashboard_e2e.boot", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert "--ha-version" in result.stdout


def test_workdir_inside_the_repo_is_refused(capsys) -> None:
    inside = ROOT / "tmp-e2e-workdir"
    with pytest.raises(ValueError, match="inside the repository"):
        boot.resolve_workdir(inside)
    assert not inside.exists()
    assert boot.main(["--workdir", str(inside)]) == 2
    assert '"ok": false' in capsys.readouterr().out
    assert not inside.exists()


def test_paths_are_outside_the_repo(tmp_path) -> None:
    workdir = boot.resolve_workdir(tmp_path / "w")
    for path in boot.paths(workdir, "1.2.3").values():
        assert not boot.inside_repo(path)
    assert boot.paths(workdir, "1.2.3")["token"] == token.token_path(workdir)


def test_default_workdir_is_outside_the_repo() -> None:
    assert not boot.inside_repo(boot.resolve_workdir(None))


def test_seed_content_is_synthetic_only(tmp_path) -> None:
    assert seed.SOURCE_ENTITY_IDS
    assert all(i.startswith("sensor.test_") for i in seed.SOURCE_ENTITY_IDS)
    yaml = seed.configuration_yaml(8123)
    assert "server_port: 8123" in yaml
    sensors = json.loads(yaml.split("sensor: ", 1)[1].split("\n", 1)[0])
    assert sensors[0]["platform"] == seed.SIM_SOURCES_DOMAIN
    assert {r["entity_id"] for r in sensors[0]["sensors"]} == set(
        seed.SOURCE_ENTITY_IDS
    )


def test_seed_copies_the_working_tree_integration(tmp_path) -> None:
    assert seed.INTEGRATION_SOURCE == ROOT / "custom_components" / "alpha_ems_manager"
    entry_id = seed.seed_config_dir(tmp_path, 8123)
    copied = tmp_path / "custom_components" / "alpha_ems_manager"
    assert (copied / "manifest.json").read_bytes() == (
        seed.INTEGRATION_SOURCE / "manifest.json"
    ).read_bytes()
    store = json.loads((tmp_path / ".storage" / "core.config_entries").read_text())
    entries = store["data"]["entries"]
    assert entries[0]["entry_id"] == entry_id
    assert entries[0]["disabled_by"] is None
    assert entries[0]["domain"] == "alpha_ems_manager"
    assert (tmp_path / "configuration.yaml").exists()


def test_token_is_written_to_the_temp_dir_only(tmp_path) -> None:
    path = token.write_token(tmp_path, "abc")
    assert path.parent == tmp_path
    assert json.loads(path.read_text()) == {"access_token": "abc"}
    assert path.stat().st_mode & 0o777 == 0o600


def test_dashboards_reads_the_storage_list(tmp_path) -> None:
    assert boot.dashboards(tmp_path) == []
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "lovelace_dashboards").write_text(
        json.dumps({"data": {"items": [{"url_path": "alpha-ems"}]}})
    )
    assert boot.dashboards(tmp_path) == ["alpha-ems"]


def test_managed_dashboard_path_matches_the_integration() -> None:
    source = (
        ROOT / "custom_components/alpha_ems_manager/ems_runtime/dashboard_sync.py"
    ).read_text()
    assert f'DASHBOARD_URL_PATH = "{boot.DASHBOARD_URL_PATH}"' in source
    parsed = boot.build_parser().parse_args(["--expect-dashboard"])
    assert parsed.expect_dashboard == boot.DASHBOARD_URL_PATH
    assert boot.build_parser().parse_args([]).expect_dashboard is None


def test_blocked_seed_sets_only_a_supplier_and_confirmed_sets_the_tariffs() -> None:
    blocked = seed.entry_options("blocked")
    confirmed = seed.entry_options("confirmed")
    for key in seed.CONFIRMED_TARIFF_OPTIONS:
        if key not in ("supplier_id", "contract_id"):
            assert key not in blocked
        assert confirmed[key] == seed.CONFIRMED_TARIFF_OPTIONS[key]
    assert "user_terms" not in blocked
    with pytest.raises(ValueError, match="unknown scenario"):
        seed.entry_options("nope")


def test_every_scenario_seed_is_synthetic() -> None:
    for scenario in expect.SCENARIOS:
        options = seed.entry_options(scenario)
        entities = [v for k, v in options.items() if k.endswith("_entity")]
        assert entities
        assert all(e.startswith("sensor.test_") for e in entities)
        store = seed.config_entries_store("E", "F", scenario)
        assert store["data"]["entries"][0]["domain"] == seed.DOMAIN


def test_boot_accepts_the_scenario() -> None:
    args = boot.build_parser().parse_args(["--scenario", "confirmed"])
    assert args.scenario == "confirmed"
    assert boot.build_parser().parse_args([]).scenario == "blocked"


@pytest.mark.parametrize("language", ["nl", "en"])
def test_blocked_expectations_find_title_and_notice(language) -> None:
    titles = expect._load_titles()[language]
    page = (
        f"{titles['card_plan_blocked']}\n"
        f"{expect._plain(titles['plan_blocked_warning'])}\n"
    )
    assert expect.missing("blocked", language, page) == []
    assert len(expect.missing("blocked", language, "empty page")) == 2
    only_title = titles["card_plan_blocked"]
    assert len(expect.missing("blocked", language, only_title)) == 1


def test_blocked_state_is_asserted_per_scenario() -> None:
    held = [{"state": expect.BLOCKED_STATE}, {"state": "on"}]
    other = [{"state": "on"}]
    assert expect.state_problems("blocked", held) == []
    assert expect.state_problems("blocked", other)
    assert expect.state_problems("confirmed", other) == []
    assert expect.state_problems("confirmed", held)
    page = "x"
    assert expect.missing("blocked", "en", page, other)[-1].startswith("missing state")


@pytest.mark.parametrize("language", ["nl", "en"])
def test_confirmed_expectations_need_the_euro_benefit(language) -> None:
    titles = expect._load_titles()[language]
    card = titles["card_plan_decision"]
    label = titles["plan_label_benefit"]
    assert expect.missing("confirmed", language, f"{card} {label}: 1.25 EUR") == []
    assert expect.missing("confirmed", language, f"{card} {label}:") != []
    blocked_title = titles["card_plan_blocked"]
    page = f"{card} {label}: 1.25 EUR {blocked_title}"
    assert expect.missing("confirmed", language, page) != []


def test_expectation_texts_are_nl_and_en_distinct() -> None:
    nl = expect.expectations("blocked", "nl")["present"]
    en = expect.expectations("blocked", "en")["present"]
    assert nl[1] != en[1]
    with pytest.raises(ValueError, match="unknown scenario"):
        expect.expectations("nope", "en")


def test_text_walker_skips_hidden_subtrees() -> None:
    from scripts.dashboard_e2e import browser

    assert "display === 'none'" in browser.TEXT_JS
    assert "visibility === 'hidden'" in browser.TEXT_JS
    assert "shadowRoot" in browser.TEXT_JS


@pytest.mark.parametrize("language", ["nl", "en"])
def test_blocked_state_failure_is_reported_per_language(language) -> None:
    titles = expect._load_titles()[language]
    page = (
        f"{titles['card_plan_blocked']} {expect._plain(titles['plan_blocked_warning'])}"
    )
    assert expect.missing("blocked", language, page, [{"state": "on"}]) == [
        f"missing state: {expect.BLOCKED_STATE}"
    ]


def test_finish_onboarding_posts_only_the_open_steps(monkeypatch) -> None:
    calls: list = []

    def fake(url, *, data=None, headers=None):
        calls.append((url, data, headers))
        if url.endswith("/api/onboarding"):
            return [
                {"step": "user", "done": True},
                {"step": "core_config", "done": True},
                {"step": "analytics", "done": False},
                {"step": "integration", "done": False},
            ]
        return {}

    monkeypatch.setattr(token, "_request", fake)
    assert token.finish_onboarding("http://h:1", "tok") == ["analytics", "integration"]
    posted = {url.rsplit("/", 1)[1]: (data, headers) for url, data, headers in calls}
    assert "core_config" not in posted
    assert posted["analytics"][1]["Authorization"] == "Bearer tok"
    body = json.loads(posted["integration"][0])
    assert body["client_id"] == "http://h:1/"
    assert body["redirect_uri"].startswith("http://h:1/")


def _component(root: Path, name: str, reqs=(), deps=(), after=()) -> None:
    (root / name).mkdir(parents=True)
    manifest = {
        "requirements": list(reqs),
        "dependencies": list(deps),
        "after_dependencies": list(after),
    }
    (root / name / "manifest.json").write_text(json.dumps(manifest))


def test_base_component_requirements_follow_dependencies(tmp_path) -> None:
    package = tmp_path / "homeassistant"
    components = package / "components"
    (package / "helpers").mkdir(parents=True)
    (package / "helpers" / "service.py").write_text(
        "def _base_components():\n"
        "    from homeassistant.components import (  # noqa: PLC0415\n"
        "        ai_task,\n"
        "        camera,\n"
        "    )\n"
    )
    _component(components, "ai_task", deps=["conversation"])
    _component(components, "conversation", reqs=["hassil==1"], deps=["http"])
    _component(components, "camera", reqs=["PyTurboJPEG==1"], after=["stream"])
    _component(components, "stream", reqs=["av==1"])
    _component(components, "http", reqs=["aiohttp==1"])
    _component(components, "unused", reqs=["never==1"])
    assert boot.base_component_requirements(components) == [
        "PyTurboJPEG==1",
        "aiohttp==1",
        "av==1",
        "hassil==1",
    ]


def test_base_component_requirements_without_the_function_is_empty(tmp_path) -> None:
    (tmp_path / "helpers").mkdir()
    (tmp_path / "helpers" / "service.py").write_text("x = 1\n")
    assert boot.base_component_requirements(tmp_path / "components") == []


# --- plan driving (scripts/dashboard_e2e/drive.py) ---------------------------

EXPLANATION = "sensor.test_ems_decision_explanation"


def _explanation(benefit) -> dict:
    return {
        "entity_id": EXPLANATION,
        "state": "x",
        "attributes": {"action": "hold", "alternative": "hold", "benefit_eur": benefit},
    }


class _FakeHA:
    """Records the harness's REST calls; ``states`` advance per nudge."""

    def __init__(self, timeline: list[list[dict]]) -> None:
        self.timeline = timeline
        self.posts: list = []
        self.nudges = 0

    def request(self, url, *, data=None, headers=None):
        path = url.split("http://h:1", 1)[1]
        self.posts.append((path, json.loads(data)))
        if path == "/api/services/homeassistant/update_entity":
            self.nudges += 1
        return []

    def api_get(self, base_url, access, path):
        if path == "/api/states":
            return self.timeline[min(self.nudges, len(self.timeline) - 1)]
        return {"entity_id": drive.SOC_ENTITY, "attributes": {"unit": "%"}}


def _drive(monkeypatch, fake, scenario, **kw):
    monkeypatch.setattr(drive.token, "_request", fake.request)
    monkeypatch.setattr(drive.token, "api_get", fake.api_get)
    slept: list = []
    result = drive.drive("http://h:1", "tok", scenario, sleep=slept.append, **kw)
    return result, slept


def test_drive_stops_at_once_when_the_state_is_there(monkeypatch) -> None:
    fake = _FakeHA([[_explanation(0.03)]])
    result, slept = _drive(monkeypatch, fake, "confirmed")
    assert result["reached"] is True and result["nudges"] == 0
    assert slept == []
    assert fake.posts == [
        (
            "/api/services/select/select_option",
            {"entity_id": drive.CONTROL_MODE_ENTITY, "option": "trial"},
        )
    ]


def test_drive_nudges_soc_and_refreshes_until_blocked(monkeypatch) -> None:
    blocked = {"entity_id": "sensor.test_ems_decision_reason", "state": BLOCKED}
    fake = _FakeHA(
        [[_explanation(None)], [_explanation(None)], [_explanation(None), blocked]]
    )
    result, slept = _drive(monkeypatch, fake, "blocked")
    assert result["reached"] is True and result["nudges"] == 2
    assert slept == [drive.NUDGE_INTERVAL_S] * 2
    soc = [b["state"] for p, b in fake.posts if p == f"/api/states/{drive.SOC_ENTITY}"]
    assert soc == list(drive.SOC_VALUES)
    assert all(
        b["attributes"] == {"unit": "%"}
        for p, b in fake.posts
        if p == f"/api/states/{drive.SOC_ENTITY}"
    )
    refreshed = [
        b["entity_id"]
        for p, b in fake.posts
        if p == "/api/services/homeassistant/update_entity"
    ]
    assert refreshed == [EXPLANATION, EXPLANATION]


def test_drive_gives_up_after_the_timeout(monkeypatch) -> None:
    fake = _FakeHA([[_explanation(None)]])
    ticks = iter([0.0, 0.0, 100.0, 200.0, 200.0])
    result, _ = _drive(
        monkeypatch, fake, "blocked", timeout_s=150.0, clock=lambda: next(ticks)
    )
    assert result["reached"] is False
    assert result["nudges"] == 2
    assert result["seconds"] == 200.0


def test_refresh_entity_falls_back_to_an_own_sensor_before_the_first_plan() -> None:
    found = [
        {"entity_id": "sensor.other", "state": "1", "attributes": {}},
        {"entity_id": "sensor.test_ems_import_price", "state": "1", "attributes": {}},
    ]
    assert drive.refresh_entity(found) == "sensor.test_ems_import_price"


def test_drive_without_any_own_entity_raises(monkeypatch) -> None:
    fake = _FakeHA([[{"entity_id": "sensor.other", "state": "1", "attributes": {}}]])
    with pytest.raises(RuntimeError, match="no entity of the integration"):
        _drive(monkeypatch, fake, "blocked")


def test_drive_only_touches_synthetic_entities() -> None:
    assert drive.SOC_ENTITY.startswith("sensor.test_")
    assert drive.CONTROL_MODE_ENTITY.startswith("select.test_ems_")
    assert drive.CONTROL_MODE == "trial"
    assert fixture.BETA58_OPTIONS_FIXTURE["battery_soc_entity"] == drive.SOC_ENTITY


# --- scenario state (expect.py) -----------------------------------------------

BLOCKED = "blocked_unconfirmed_tariffs"


@pytest.mark.parametrize(
    ("value", "number"),
    [(0.03, 0.03), (0, 0.0), (-1.5, -1.5), (None, None), ("0.03", None), (True, None)],
)
def test_benefit_eur_only_accepts_numbers(value, number) -> None:
    assert expect.benefit_eur([_explanation(value)]) == number


def test_plan_reached_per_scenario() -> None:
    blocked = {"entity_id": "sensor.r", "state": BLOCKED}
    assert expect.plan_reached("blocked", [_explanation(None), blocked])
    assert not expect.plan_reached("blocked", [_explanation(0.1)])
    assert expect.plan_reached("confirmed", [_explanation(0.1)])
    assert not expect.plan_reached("confirmed", [_explanation(None)])
    assert not expect.plan_reached("confirmed", [_explanation(0.1), blocked])
    assert expect.explanation_entity([{"entity_id": "x", "attributes": {}}]) is None
    with pytest.raises(ValueError, match="unknown scenario"):
        expect.plan_reached("nope", [])


def test_view_title_comes_from_the_title_table() -> None:
    titles = expect._load_titles()
    assert expect.view_title("view_plan", "nl") == titles["nl"]["view_plan"]
    assert expect.view_title("view_plan", "en") == titles["en"]["view_plan"]


# --- synthetic price feed and PV stub (seed.py, stub_solcast) -----------------


def test_both_scenarios_enable_the_plan_inputs() -> None:
    for scenario in expect.SCENARIOS:
        options = seed.entry_options(scenario)
        assert options["use_pv_forecast"] is True


@pytest.mark.parametrize(
    ("now", "counts"),
    [
        ("2026-12-13T19:00:00+00:00", (96, 96)),
        ("2026-03-28T12:00:00+00:00", (96, 92)),  # spring forward tomorrow
        ("2026-10-25T08:00:00+00:00", (100, 96)),  # autumn back today
    ],
)
def test_price_store_holds_complete_days_for_today_and_tomorrow(now, counts) -> None:
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems.forecast.price_plausibility import (
        price_plausibility,
    )
    from custom_components.alpha_ems_manager.ems.prices.quarters import (
        market_day_quarters,
    )

    instant = datetime.fromisoformat(now)
    document = seed.price_store_document("E1", instant)
    assert document["key"] == f"{seed.DOMAIN}.E1.prices"
    days = document["data"]["days"]
    assert len(days) == 2
    for (key, day), count in zip(sorted(days.items()), counts, strict=True):
        assert day["complete"] is True and day["quarter_count"] == count
        starts = [datetime.fromisoformat(k) for k in day["prices"]]
        assert tuple(starts) == market_day_quarters(date.fromisoformat(key))
        rows = list(zip(starts, day["prices"].values(), strict=True))
        end = starts[-1] + timedelta(minutes=15)
        assert price_plausibility(rows, now=instant, horizon=end).ok


def test_synthetic_prices_have_a_spread_and_stay_in_bounds() -> None:
    values = [seed.synthetic_price(h / 4) for h in range(96)]
    assert all(0.0 <= v <= 0.35 for v in values)
    assert max(values) - min(values) > 0.1
    assert seed.synthetic_price(19.0) == max(values)


def test_seed_registers_and_copies_the_solcast_stub(tmp_path) -> None:
    seed.seed_config_dir(tmp_path, 8123, "confirmed")
    stub = tmp_path / "custom_components" / seed.SOLCAST_DOMAIN
    assert (stub / "manifest.json").exists()
    assert (stub / "config_flow.py").exists()
    store = json.loads((tmp_path / ".storage" / "core.config_entries").read_text())
    stubs = [e for e in store["data"]["entries"] if e["domain"] == seed.SOLCAST_DOMAIN]
    assert [e["entry_id"] for e in stubs] == [
        fixture.BETA58_OPTIONS_FIXTURE["solcast_entry_id"]
    ]
    prices = [p for p in (tmp_path / ".storage").iterdir() if p.name.endswith("prices")]
    assert len(prices) == 1
    yaml = (tmp_path / "configuration.yaml").read_text()
    assert f"latitude: {seed.HOME_LATITUDE}" in yaml


def _stub():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "e2e_solcast_stub", seed.SOLCAST_STUB_SOURCE / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_solcast_stub_answers_like_the_real_actions() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.pv_forecast import _parse_rows
    from custom_components.alpha_ems_manager.solcast_source import parse_diagnostic

    stub = _stub()
    facts = parse_diagnostic(stub.diagnostic_response())
    assert {s.resource_id for s in facts.sites} == set(
        fixture.BETA58_OPTIONS_FIXTURE["selected_solcast_site_ids"]
    )
    tz = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 12, 13, tzinfo=tz)
    rows = stub.forecast_rows(start, start + timedelta(days=2), tz)
    assert len(rows) == 96
    parsed, malformed, duplicated, non_monotonic = _parse_rows(rows)
    assert (len(parsed), malformed, duplicated, non_monotonic) == (96, 0, 0, 0)
    noon = [r["pv_estimate"] for r in rows if r["period_start"].hour in (12, 13)]
    night = [r["pv_estimate"] for r in rows if r["period_start"].hour < 7]
    assert min(noon) > 0 and max(night) == 0
    assert max(r["pv_estimate"] for r in rows) <= stub.PEAK_KW


@pytest.mark.parametrize(
    "now",
    [
        "2026-12-17T11:20:00+00:00",  # 12:20 local, the red nightly's hour
        "2026-12-17T02:05:00+00:00",
        "2026-06-21T19:40:00+00:00",  # summer time
    ],
)
def test_seed_pins_now_on_the_pv_curve_whatever_the_hour(now) -> None:
    # The PV curve followed the wall clock while the prices were shifted: around
    # solar noon the LP waited for PV and the write scenario wrote nothing.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    instant = datetime.fromisoformat(now)
    store = seed.config_entries_store("E", "F", seed.WRITE_SCENARIO, now=instant)
    (stub_entry,) = [
        e for e in store["data"]["entries"] if e["domain"] == seed.SOLCAST_DOMAIN
    ]
    stub = _stub()
    shift = stub_entry["data"][stub.HOUR_SHIFT]
    assert seed.SOLCAST_HOUR_SHIFT == stub.HOUR_SHIFT
    tz = ZoneInfo(fixture.SEED_TIMEZONE)
    # "now" reads as PV_SHAPE_HOUR_AT_NOW: the afternoon, PV still on but falling.
    local = instant.astimezone(tz)
    assert (local.hour + local.minute / 60 + shift) % 24 == pytest.approx(
        seed.PV_SHAPE_HOUR_AT_NOW
    )
    (row,) = stub.forecast_rows(instant, instant + timedelta(minutes=30), tz, shift)
    assert row["pv_estimate"] == stub.synthetic_pv_kw(seed.PV_SHAPE_HOUR_AT_NOW + 0.25)
    later = stub.synthetic_pv_kw(seed.PV_SHAPE_HOUR_AT_NOW + 1)
    assert 0 < later < stub.synthetic_pv_kw(seed.PV_SHAPE_HOUR_AT_NOW)


def test_seed_shifts_prices_and_pv_from_one_instant(tmp_path) -> None:
    seed.seed_config_dir(tmp_path, 8123, seed.WRITE_SCENARIO)
    store = json.loads((tmp_path / ".storage" / "core.config_entries").read_text())
    (stub_entry,) = [
        e for e in store["data"]["entries"] if e["domain"] == seed.SOLCAST_DOMAIN
    ]
    (prices,) = [
        p for p in (tmp_path / ".storage").iterdir() if p.name.endswith("prices")
    ]
    days = json.loads(prices.read_text())["data"]["days"]
    from datetime import datetime

    fetched = datetime.fromisoformat(next(iter(days.values()))["fetched_at"])
    assert stub_entry["data"][seed.SOLCAST_HOUR_SHIFT] == pytest.approx(
        seed.shape_shift_hours(fetched, seed.PV_SHAPE_HOUR_AT_NOW)
    )


def test_solcast_stub_without_a_shift_follows_the_wall_clock() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    stub = _stub()
    tz = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 12, 13, 12, 0, tzinfo=tz)
    plain = stub.forecast_rows(start, start + timedelta(hours=2), tz)
    zero = stub.forecast_rows(start, start + timedelta(hours=2), tz, 0.0)
    assert plain == zero
    shifted = stub.forecast_rows(start, start + timedelta(hours=2), tz, 24.0)
    assert [r["pv_estimate"] for r in shifted] == [r["pv_estimate"] for r in plain]


def test_solcast_stub_reads_the_shift_from_its_entry() -> None:
    # Through the stub's own setup: the registered query answers on the shifted
    # curve (16:00 local read as 14:30 + 0.25 h with a -1.5 h shift).
    import asyncio
    from datetime import datetime
    from unittest.mock import MagicMock
    from zoneinfo import ZoneInfo

    stub = _stub()
    hass = MagicMock()
    hass.config.time_zone = "Europe/Amsterdam"
    entry = MagicMock(data={stub.HOUR_SHIFT: -1.5})
    assert asyncio.run(stub.async_setup_entry(hass, entry)) is True
    handlers = {
        c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list
    }
    tz = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 12, 13, 16, 0, tzinfo=tz)
    call = MagicMock(
        data={
            "start_date_time": start.isoformat(),
            "end_date_time": (start + timedelta(minutes=30)).isoformat(),
        }
    )
    (row,) = asyncio.run(handlers["query_forecast_data"](call))["data"]
    assert row["pv_estimate"] == stub.synthetic_pv_kw(14.75) > 0


def test_confirmed_seed_chooses_a_supplier_and_blocked_an_unconfirmed_one() -> None:
    # A supplier profile is needed from the netting end on (see the seed test below).
    assert seed.entry_options("confirmed")["supplier_id"] == "frank-energie"
    blocked = seed.entry_options("blocked", today=date(2027, 1, 1))
    assert (blocked["supplier_id"], blocked["contract_id"]) == (
        "anwb-energie",
        "dynamic",
    )


def test_blocked_seed_non_blocking_kinds_match_the_integration() -> None:
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        NON_BLOCKING_KINDS,
    )

    assert seed.NON_BLOCKING_KINDS == NON_BLOCKING_KINDS


@pytest.mark.parametrize(
    "today",
    [date(2026, 6, 1), date(2026, 12, 30), date(2027, 1, 1), date(2028, 3, 5)],
)
def test_blocked_supplier_stays_unconfirmed_on_any_day(today: date) -> None:
    """Every day of the seeded window resolves to an unconfirmed trading kind.

    Checked through the integration's own resolver, so the seed's JSON reading
    cannot drift from what the runner sees. No user terms: nothing confirms it.
    """
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        unconfirmed_kinds,
    )

    options = seed.entry_options("blocked", today=today)
    registry = load_bundled()
    for offset in range(seed.BLOCKED_PROFILE_DAYS + 1):
        day = today + timedelta(days=offset)
        profile = profile_at(
            registry, options["supplier_id"], options["contract_id"], day
        )
        assert profile is not None, day
        assert unconfirmed_kinds(profile, decision_relevant=True), day


def test_blocked_supplier_without_an_unconfirmed_profile_is_refused(
    tmp_path: Path,
) -> None:
    registry = json.loads(seed.REGISTRY_FILE.read_text(encoding="utf-8"))
    for profile in registry["profiles"]:
        for component in profile["components"]:
            component["confirmed"] = True
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    with pytest.raises(ValueError, match="no catalogue profile"):
        seed.blocked_tariff_options(date(2027, 1, 1), path)


def test_config_entries_store_picks_the_blocked_supplier_for_its_day() -> None:
    now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    store = seed.config_entries_store("E", "F", "blocked", now=now)
    options = store["data"]["entries"][0]["options"]
    expected = seed.blocked_tariff_options(date(2027, 1, 1))
    assert options["supplier_id"] == expected["supplier_id"]
    assert options["contract_id"] == expected["contract_id"]


def _good_states(scenario: str) -> list[dict]:
    low, high = expect.seeded_price_range()
    mid = round((low + high) / 2, 3)
    states = [
        {"entity_id": expect.PRICE_ENTITIES[0], "state": str(mid)},
        {"entity_id": expect.PRICE_ENTITIES[1], "state": str(mid)},
        {"entity_id": expect.SOC_ENTITY, "state": "55"},
    ]
    if scenario == "confirmed":
        states.append(
            {
                "entity_id": "sensor.test_ems_decision_explanation",
                "state": "ok",
                "attributes": {"benefit_eur": 1.25},
            }
        )
    return states


@pytest.mark.parametrize("scenario", expect.SCENARIOS)
def test_value_problems_accepts_a_correct_state_list(scenario) -> None:
    assert expect.value_problems(scenario, _good_states(scenario)) == []


@pytest.mark.parametrize("bad", ["unknown", "unavailable"])
@pytest.mark.parametrize("index", [0, 2])
def test_value_problems_flags_unreadable_sensors(bad, index) -> None:
    states = _good_states("blocked")
    states[index]["state"] = bad
    assert expect.value_problems("blocked", states)


def test_value_problems_flags_price_soc_and_benefit() -> None:
    low, high = expect.seeded_price_range()
    states = _good_states("confirmed")
    states[0]["state"] = str(high + 0.01)
    assert expect.value_problems("confirmed", states)
    states = _good_states("confirmed")
    states[1]["state"] = str(low - 0.01)
    assert expect.value_problems("confirmed", states)
    states = _good_states("confirmed")
    states[2]["state"] = str(
        fixture.BETA58_OPTIONS_FIXTURE["battery_min_soc_percent"] - 1
    )
    assert expect.value_problems("confirmed", states)
    for wrong in (0.0, -2.0, 1e6, None):
        states = _good_states("confirmed")
        states[3]["attributes"]["benefit_eur"] = wrong
        assert expect.value_problems("confirmed", states)


def test_value_problems_flags_a_missing_sensor_and_unknown_scenario() -> None:
    assert expect.value_problems("blocked", [])
    with pytest.raises(ValueError, match="unknown scenario"):
        expect.value_problems("nope", [])


# -- the EMS charge write to the simulated inverter ----------------------------


def _write_states(power_writes, enable_writes=(True,)) -> list[dict]:
    return [
        {
            "entity_id": expect.SIM_POWER_ENTITY,
            "attributes": {"writes": list(power_writes)},
        },
        {
            "entity_id": expect.SIM_ENABLE_ENTITY,
            "attributes": {"writes": list(enable_writes)},
        },
    ]


def test_write_scenario_seeds_only_simulated_targets() -> None:
    from custom_components.alpha_ems_manager import alphaess_device as dev
    from custom_components.alpha_ems_manager import write_targets

    targets = seed.write_targets()
    # Every Dispatch entity the arm writes is redirected, and nothing else.
    assert set(targets) == set(dev.DISPATCH_ENTITIES)
    assert seed.SIM_OBJECT_PREFIX == write_targets.SIM_OBJECT_PREFIX
    for original, target in targets.items():
        assert target["domain"] == seed.SIM_INVERTER_DOMAIN == write_targets.SIM_DOMAIN
        assert target["service"] in write_targets.ALLOWED_SERVICES
        platform, _, object_id = target["entity_id"].partition(".")
        assert object_id.startswith(seed.SIM_OBJECT_PREFIX)
        assert platform == original.split(".", 1)[0].replace("input_", "").replace(
            "boolean", "switch"
        )
    # Seeded options: no entity option points at anything but a synthetic source.
    options = seed.entry_options(seed.WRITE_SCENARIO)
    for key, value in options.items():
        if key.endswith("_entity") and isinstance(value, str):
            assert value.startswith("sensor.test_"), key
    assert not any("alphaess" in str(v) or "easee" in str(v) for v in options.values())
    assert options["control_execution_enabled"] is True
    # The package default stays shadow; active is only ever selected by the harness.
    assert "control_mode" not in options


def test_write_scenario_leaves_the_price_service_no_source_to_call() -> None:
    """The real day-ahead fetch must not replace the seeded synthetic prices."""
    from custom_components.alpha_ems_manager.coordinator import _price_source_order
    from custom_components.alpha_ems_manager.ems_price_service import PriceService

    options = seed.entry_options(seed.WRITE_SCENARIO)
    order = _price_source_order(options["own_price_source_order"])
    # The seeded order is accepted as is (not replaced by the networked default)
    # and, without an ENTSO-E token, resolves to no source at all.
    assert order == ("entsoe",)
    assert PriceService(None, None, source_order=order).sources == ()
    # The other scenarios keep their configuration.
    for scenario in ("blocked", "confirmed"):
        assert "own_price_source_order" not in seed.entry_options(scenario)


def test_write_target_ids_resolve_to_stub_entities() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "e2e_sim_core_for_targets", seed.SIM_INVERTER_STUB_SOURCE / "core.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    for target in seed.write_targets().values():
        assert target["entity_id"] in module.ENTITY_IDS


def test_environment_markers_only_in_the_write_scenario() -> None:
    from custom_components.alpha_ems_manager import write_targets

    assert seed.E2E_MODE_ENV == write_targets.MODE_ENV
    assert seed.E2E_WRITE_TARGETS_ENV == write_targets.TARGETS_ENV
    for scenario in expect.SCENARIOS:
        assert seed.e2e_environment(scenario) == {}
    env = seed.e2e_environment(seed.WRITE_SCENARIO)
    assert env[seed.E2E_MODE_ENV] == "1"
    assert json.loads(env[seed.E2E_WRITE_TARGETS_ENV]) == seed.write_targets()


def test_boot_passes_the_markers_to_home_assistant_only(monkeypatch, tmp_path) -> None:
    captured = {}

    class _Stop(Exception):
        pass

    def fake_popen(cmd, **kwargs):
        captured["env"] = kwargs["env"]
        raise _Stop

    monkeypatch.setattr(boot, "ensure_venv", lambda *a: Path(sys.executable))
    monkeypatch.setattr(boot, "free_port", lambda: 8123)
    monkeypatch.setattr(boot.subprocess, "Popen", fake_popen)
    monkeypatch.delenv(seed.E2E_MODE_ENV, raising=False)
    args = boot.build_parser().parse_args(
        ["--workdir", str(tmp_path), "--scenario", seed.WRITE_SCENARIO]
    )
    with pytest.raises(_Stop):
        boot.run(args)
    assert captured["env"][seed.E2E_MODE_ENV] == "1"
    assert seed.E2E_MODE_ENV not in __import__("os").environ


def test_write_scenario_seeds_the_simulated_entry(tmp_path) -> None:
    store = seed.config_entries_store("E", "F", seed.WRITE_SCENARIO)
    domains = [e["domain"] for e in store["data"]["entries"]]
    assert seed.SIM_INVERTER_DOMAIN in domains
    other = seed.config_entries_store("E", "F", "confirmed")
    assert seed.SIM_INVERTER_DOMAIN not in [
        e["domain"] for e in other["data"]["entries"]
    ]


def test_drive_selects_active_only_for_the_write_scenario() -> None:
    assert drive.control_mode(seed.WRITE_SCENARIO) == "active"
    assert drive.control_mode("confirmed") == drive.control_mode("blocked") == "trial"
    assert drive.CONTROL_MODE == "trial"


def test_write_scenario_drive_sets_active_and_stops_on_the_write(monkeypatch) -> None:
    fake = _FakeHA([_write_states([]), _write_states([-2.3])])
    fake.timeline[0].append(_explanation(0.1))
    result, _ = _drive(monkeypatch, fake, seed.WRITE_SCENARIO)
    assert result["reached"] is True
    mode_calls = [b for p, b in fake.posts if p == "/api/services/select/select_option"]
    assert mode_calls == [{"entity_id": drive.CONTROL_MODE_ENTITY, "option": "active"}]


def test_write_problems_accepts_a_charge_setpoint() -> None:
    assert expect.write_problems(_write_states([-2.3])) == []
    assert expect.plan_reached(seed.WRITE_SCENARIO, _write_states([-2.3]))


@pytest.mark.parametrize(
    ("states", "needle"),
    [
        (_write_states([]), "no write recorded"),
        (_write_states([2.3]), "not a charge"),
        (_write_states([0]), "not a charge"),
        (_write_states([-9.0]), "not a charge"),
        (_write_states([True]), "not a charge"),
        (_write_states([-2.3], enable_writes=()), "never turned on"),
        ([], "no write recorded"),
    ],
)
def test_write_problems_flags_a_missing_or_wrong_write(states, needle) -> None:
    assert any(needle in p for p in expect.write_problems(states))
    if needle == "no write recorded":
        assert not expect.plan_reached(seed.WRITE_SCENARIO, states)


def _http_error(code: int):
    import urllib.error

    return urllib.error.HTTPError("http://x", code, "msg", {}, None)


@pytest.mark.parametrize(("code", "answers"), [(404, True), (500, False)])
def test_wait_ready_counts_a_404_as_up_but_not_a_500(
    monkeypatch, code: int, answers: bool
) -> None:
    """A restarted, fully onboarded HA has no onboarding views and answers 404."""

    def fake_request(url, **kwargs):
        raise _http_error(code)

    class Alive:
        returncode = None

        def poll(self):
            return None

    monkeypatch.setattr(token, "_request", fake_request)
    monkeypatch.setattr(boot.time, "sleep", lambda s: None)
    ticks = iter(range(100))
    monkeypatch.setattr(boot.time, "monotonic", lambda: next(ticks))
    if answers:
        boot.wait_ready("http://x", Alive(), 50)
    else:
        with pytest.raises(TimeoutError):
            boot.wait_ready("http://x", Alive(), 50)


def test_every_control_mode_the_harness_selects_is_a_real_select_option() -> None:
    """The select entity rejects a mode that is not an option with a 500 (beta.65)."""
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_OPTIONS

    assert drive.CONTROL_MODE in CONTROL_MODE_OPTIONS
    assert drive.WRITE_CONTROL_MODE in CONTROL_MODE_OPTIONS


def test_save_ha_logs_copies_the_log_and_prints_the_last_traceback(
    tmp_path, capsys
) -> None:
    from scripts.dashboard_e2e import run as run_module

    work, art = tmp_path / "w", tmp_path / "a"
    (work / "config").mkdir(parents=True)
    (work / "hass.out").write_text(
        "ok\nTraceback (most recent call last):\n  boom\nValueError: first\n"
        "Traceback (most recent call last):\n  bang\nKeyError: last\n"
    )
    (work / "config" / "home-assistant.log").write_text("log")
    run_module.save_ha_logs(work, art, "blocked")
    assert (art / "blocked-hass.out").is_file()
    assert (art / "blocked-home-assistant.log").read_text() == "log"
    err = capsys.readouterr().err
    assert "KeyError: last" in err and "ValueError: first" not in err


def test_save_ha_logs_never_raises_without_a_log(tmp_path) -> None:
    from scripts.dashboard_e2e import run as run_module

    run_module.save_ha_logs(tmp_path / "none", tmp_path / "a", "blocked")


def test_reanchor_learning_moves_the_planted_days_next_to_today() -> None:

    document = fixture.beta58_learning_document("E")
    today = date(2026, 12, 15)
    moved = seed.reanchor_learning(document, today)
    days = moved["data"]["days"]
    assert list(days) == [f"2026-12-{d:02d}" for d in (14, 13, 12, 11, 10, 9)]
    old = list(document["data"]["days"].values())
    assert list(days.values()) == old  # only the keys moved
    assert moved["data"]["last_finalized"].startswith("2026-12-14T21:45")
    assert max(days) < today.isoformat()  # never the in-progress day
    assert document["data"]["days"].keys() != days.keys()  # input not mutated


def test_the_seeded_learning_days_fall_inside_the_forecast_lookback() -> None:
    from datetime import datetime

    from custom_components.alpha_ems_manager.const import FORECAST_WINDOWS

    entry = "E"
    documents = seed._recent_plant_documents(entry)
    today = datetime.now(seed.MARKET_TZ).date()
    for day in documents[f"alpha_ems_manager.{entry}.learning"]["data"]["days"]:
        age = (today - date.fromisoformat(day)).days
        assert 0 < age <= max(FORECAST_WINDOWS)


@pytest.mark.parametrize("hour", [0, 6, 12, 19, 23])
def test_the_price_shape_puts_now_before_the_cheap_quarters(hour: int) -> None:
    """Whatever the hour, the first quarters are cheaper than the later peak."""
    from datetime import datetime

    instant = datetime(2026, 12, 15, hour, 7, tzinfo=seed.MARKET_TZ)
    document = seed.price_store_document("E1", instant)
    rows = sorted(
        (datetime.fromisoformat(k), v)
        for day in document["data"]["days"].values()
        for k, v in day["prices"].items()
    )
    ahead = [v for start, v in rows if start >= instant][:96]
    assert ahead[0] < max(ahead) - 0.1
    assert min(ahead[:16]) < max(ahead[16:]) - 0.1  # a peak follows within the day


@pytest.mark.parametrize(
    ("minute", "second"), [(0, 0), (3, 59), (4, 0), (4, 1), (10, 30), (14, 59)]
)
def test_write_charge_start_is_the_first_boundary_after_the_lead(
    minute: int, second: int
) -> None:
    from datetime import UTC, datetime

    instant = datetime(2026, 12, 15, 1, minute, second, tzinfo=UTC)
    start = seed.write_charge_start(instant)
    assert start.minute % 15 == 0 and start.second == start.microsecond == 0
    assert start - instant >= seed.WRITE_CHARGE_LEAD
    assert start - instant < seed.WRITE_CHARGE_LEAD + timedelta(minutes=15)


@pytest.mark.parametrize("hour", [0, 2, 6, 12, 19, 23])
@pytest.mark.parametrize("minute", [0, 7, 13])
def test_charge_ahead_puts_the_cheapest_quarters_in_a_future_window(
    hour: int, minute: int
) -> None:
    """The write charge opens after now, whatever the second of the quarter.

    A charge on the current quarter is admitted only within the product's
    lookback of the window opening, so a mid-quarter takeover never wrote.
    """
    from datetime import datetime

    from custom_components.alpha_ems_manager.const import (
        PLAN_ADMISSION_LOOKBACK_SECONDS,
    )
    from custom_components.alpha_ems_manager.ems.forecast.price_plausibility import (
        price_plausibility,
    )

    instant = datetime(2026, 12, 15, hour, minute, 20, tzinfo=seed.MARKET_TZ)
    document = seed.price_store_document("E1", instant, charge_ahead=True)
    rows = sorted(
        (datetime.fromisoformat(k), v)
        for day in document["data"]["days"].values()
        for k, v in day["prices"].items()
    )
    start = seed.write_charge_start(instant)
    assert (start - instant).total_seconds() > PLAN_ADMISSION_LOOKBACK_SECONDS
    current = [v for s, v in rows if s <= instant][-1:]
    before = current + [v for s, v in rows if instant < s < start]
    trough = [v for s, v in rows if s >= start][: seed.WRITE_TROUGH_QUARTERS]
    later = [v for s, v in rows if s >= start][seed.WRITE_TROUGH_QUARTERS :]
    assert trough == sorted(trough) and len(set(trough)) == len(trough)
    assert max(trough) < min(before + later)
    assert all(0.0 <= v <= 0.35 for _, v in rows)
    assert max(later[:96]) > max(trough) + 0.1  # the peak still follows
    end = rows[-1][0] + timedelta(minutes=15)
    assert price_plausibility(rows, now=instant, horizon=end).ok


def test_price_store_without_charge_ahead_keeps_the_plain_shape() -> None:
    from datetime import datetime

    instant = datetime(2026, 12, 15, 2, 7, tzinfo=seed.MARKET_TZ)
    plain = seed.price_store_document("E1", instant)
    assert plain == seed.price_store_document("E1", instant, charge_ahead=False)
    assert plain != seed.price_store_document("E1", instant, charge_ahead=True)


@pytest.mark.parametrize(
    ("scenario", "ahead"),
    [("blocked", False), ("confirmed", False), (seed.WRITE_SCENARIO, True)],
)
def test_boot_seeds_the_charge_trough_only_for_the_write_scenario(
    monkeypatch, tmp_path, scenario: str, ahead: bool
) -> None:
    captured = {}

    class _Stop(Exception):
        pass

    def fake_seed(config_dir, port, chosen, **kwargs):
        captured.update(kwargs, scenario=chosen)
        raise _Stop

    monkeypatch.setattr(boot, "ensure_venv", lambda *a: Path(sys.executable))
    monkeypatch.setattr(boot, "free_port", lambda: 8123)
    monkeypatch.setattr(boot.seed, "seed_config_dir", fake_seed)
    args = boot.build_parser().parse_args(
        ["--workdir", str(tmp_path), "--scenario", scenario]
    )
    with pytest.raises(_Stop):
        boot.run(args)
    assert captured == {"scenario": scenario, "charge_ahead": ahead}


def test_seed_config_dir_writes_the_trough_only_when_asked(tmp_path) -> None:
    def cheapest(config: Path) -> float:
        name = next(
            p for p in (config / ".storage").iterdir() if p.name.endswith("prices")
        )
        days = json.loads(name.read_text())["data"]["days"].values()
        return min(v for day in days for v in day["prices"].values())

    seed.seed_config_dir(tmp_path / "plain", 8123, seed.WRITE_SCENARIO)
    seed.seed_config_dir(
        tmp_path / "ahead", 8123, seed.WRITE_SCENARIO, charge_ahead=True
    )
    assert cheapest(tmp_path / "ahead") == seed.WRITE_TROUGH_EUR_KWH
    assert cheapest(tmp_path / "plain") > seed.WRITE_TROUGH_EUR_KWH


def test_write_drive_timeout_covers_the_latest_charge_window() -> None:
    latest = seed.WRITE_CHARGE_LEAD + timedelta(minutes=15)
    # The window opens at most ``latest`` after the seed; the drive then still needs
    # the refresh that admits it and the tick that arms the dispatch.
    margin = 2 * drive.NUDGE_INTERVAL_S
    assert latest.total_seconds() + margin <= drive.WRITE_DRIVE_TIMEOUT_S
    assert drive.DRIVE_TIMEOUT_S < drive.WRITE_DRIVE_TIMEOUT_S


def test_helper_surface_covers_every_required_entity() -> None:
    from custom_components.alpha_ems_manager import alphaess_device as dev
    from scripts.dashboard_e2e import helper_surface

    sim_sensors = {
        dev.SENSOR_DISPATCH_START,
        dev.SENSOR_DISPATCH_MODE,
        dev.SENSOR_DISPATCH_ACTIVE_POWER,
        dev.SENSOR_DISPATCH_SOC,
        dev.SENSOR_DISPATCH_TIME,
    }
    # The helpers and the stub automation come from the surface, the dispatch
    # register sensors from the sim: together they are everything the gate walks.
    missing = set(dev.REQUIRED_ENTITIES) - helper_surface.entity_ids() - sim_sensors
    assert not missing
    assert dev.AUTOMATION_DISPATCH_RESET_FULL in helper_surface.entity_ids()


def test_helper_surface_is_in_the_configuration_and_synthetic() -> None:
    from scripts.dashboard_e2e import helper_surface

    text = seed.configuration_yaml(8123)
    for domain in ("input_boolean", "input_number", "input_select", "timer"):
        assert f"\n{domain}: " in text
    assert "\nautomation: " in text
    # The surface holds no owner data: only generic helper names.
    blocks = helper_surface.yaml_blocks()
    assert "easee" not in blocks.lower()
    assert (
        tuple(
            json.loads(
                json.dumps(
                    helper_surface.helpers()["input_select"][
                        "alphaess_helper_dispatch_mode"
                    ]["options"]
                )
            )
        )
        == helper_surface.DISPATCH_MODE_OPTIONS
    )


def test_dispatch_mode_options_equal_the_sims() -> None:
    import importlib.util

    from scripts.dashboard_e2e import helper_surface

    path = seed.SIM_INVERTER_STUB_SOURCE / "core.py"
    spec = importlib.util.spec_from_file_location("e2e_sim_core_pin", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert helper_surface.DISPATCH_MODE_OPTIONS == module.DISPATCH_MODE_OPTIONS


def test_source_sensors_are_a_stub_with_a_value_from_the_start() -> None:
    assert (seed.SIM_SOURCES_STUB_SOURCE / "sensor.py").is_file()
    row = seed._source_row(fixture.SOURCE_STATES[0])
    assert row["state"] == fixture.SOURCE_STATES[0][1]


def test_write_scenario_waits_for_a_charge_not_for_any_write() -> None:
    hold = [
        {
            "entity_id": expect.SIM_POWER_ENTITY,
            "state": "0.0",
            "attributes": {"writes": [0.0]},
        }
    ]
    assert expect.plan_reached(seed.WRITE_SCENARIO, hold) is False
    charge = [
        {
            "entity_id": expect.SIM_POWER_ENTITY,
            "state": "-4.5",
            "attributes": {"writes": [0.0, -4.5]},
        },
        {
            "entity_id": expect.SIM_ENABLE_ENTITY,
            "state": "on",
            "attributes": {"writes": [True]},
        },
    ]
    assert expect.plan_reached(seed.WRITE_SCENARIO, charge) is True


def test_a_floor_hold_zero_may_precede_the_charge_but_never_replace_it() -> None:
    assert expect.write_problems(_write_states([0.0, -4.5])) == []
    assert any("not a charge" in p for p in expect.write_problems(_write_states([0.0])))
    assert any(
        "not a charge" in p for p in expect.write_problems(_write_states([0.0, 3.0]))
    )


def test_entity_prefix_follows_the_seeded_entry_name() -> None:
    name = seed.entry_options(seed.WRITE_SCENARIO)["name"]
    assert f"{name.lower().replace(' ', '_')}_" == seed.ENTITY_PREFIX


def _components(tmp_path, onboarding: str):
    comp = tmp_path / "components"
    for name, requirements, deps in (
        ("google_translate", ["gtts==1"], []),
        ("tts", ["mutagen==2"], []),
        ("met", ["pymet==3"], []),
        ("unrelated", ["nope==9"], []),
    ):
        (comp / name).mkdir(parents=True)
        (comp / name / "manifest.json").write_text(
            json.dumps({"requirements": requirements, "dependencies": deps})
        )
    (comp / "google_translate" / "config_flow.py").write_text(
        "from homeassistant.components.tts import CONF_LANG\n"
    )
    (comp / "onboarding").mkdir()
    (comp / "onboarding" / "views.py").write_text(onboarding)
    return comp


def test_onboarding_requirements_include_imported_components_of_the_defaults(
    tmp_path,
) -> None:
    """The 500 of the core-update run: ``tts`` needs ``mutagen`` before the flow."""
    comp = _components(
        tmp_path,
        'onboard_integrations = [\n    "google_translate",\n    "met",\n]\n',
    )
    assert boot.onboarding_component_requirements(comp) == [
        "gtts==1",
        "mutagen==2",
        "pymet==3",
    ]


def test_onboarding_requirements_are_empty_without_the_list(tmp_path) -> None:
    comp = _components(tmp_path, "nothing here")
    assert boot.onboarding_component_requirements(comp) == []


@pytest.mark.parametrize(
    ("version", "pin"),
    [
        ("3.4.0", "pycares<5"),
        ("3.2.0", "pycares<5"),
        ("3.5.0", None),
        ("3.6.1", None),
        (None, None),
        ("weird", None),
    ],
)
def test_old_aiodns_gets_the_pycares_pin(version, pin) -> None:
    """aiodns before 3.5 breaks with pycares 5, so a fresh 2025 venv needs the pin."""
    assert boot.pycares_constraint(version) == pin


# == charge_write_mid_quarter: a takeover later than the admission lookback ====


def test_mid_quarter_scenario_is_a_write_scenario_run_after_charge_write() -> None:
    assert seed.WRITE_SCENARIOS == (seed.WRITE_SCENARIO, seed.MID_QUARTER_SCENARIO)
    assert seed.MID_QUARTER_SCENARIO == "charge_write_mid_quarter"
    assert expect.WRITE_SCENARIOS == seed.WRITE_SCENARIOS
    assert drive.control_mode(seed.MID_QUARTER_SCENARIO) == "active"
    assert seed.e2e_environment(seed.MID_QUARTER_SCENARIO) == seed.e2e_environment(
        seed.WRITE_SCENARIO
    )
    store = seed.config_entries_store("E", "F", seed.MID_QUARTER_SCENARIO)
    domains = {e["domain"] for e in store["data"]["entries"]}
    assert seed.SIM_INVERTER_DOMAIN in domains
    assert seed.entry_options(seed.MID_QUARTER_SCENARIO) == seed.entry_options(
        seed.WRITE_SCENARIO
    )
    assert (
        boot.build_parser()
        .parse_args(["--scenario", seed.MID_QUARTER_SCENARIO])
        .scenario
        == seed.MID_QUARTER_SCENARIO
    )


def test_mid_quarter_scenario_waits_for_the_same_charge_as_charge_write() -> None:
    assert expect.plan_reached(seed.MID_QUARTER_SCENARIO, _write_states([-2.3]))
    assert not expect.plan_reached(seed.MID_QUARTER_SCENARIO, _write_states([0]))
    assert not expect.plan_reached(seed.MID_QUARTER_SCENARIO, [])


@pytest.mark.parametrize("elapsed", [0, 60, 149, 150, 300, 480, 481, 700, 899])
def test_mid_quarter_wait_lands_the_seed_inside_the_window(elapsed: int) -> None:
    from datetime import UTC, datetime

    start = datetime(2026, 12, 15, 1, 30, tzinfo=UTC)
    now = start + timedelta(seconds=elapsed)
    wait = seed.mid_quarter_wait_seconds(now)
    assert wait >= 0
    seeded = now + timedelta(seconds=wait)
    into = (seeded - seed.quarter_start_of(seeded)).total_seconds()
    assert seed.MID_QUARTER_MIN_ELAPSED_S <= into <= seed.MID_QUARTER_MAX_ELAPSED_S
    if seed.MID_QUARTER_MIN_ELAPSED_S <= elapsed <= seed.MID_QUARTER_MAX_ELAPSED_S:
        assert wait == 0


def test_the_mid_quarter_window_leaves_room_for_boot_inside_the_quarter() -> None:
    from custom_components.alpha_ems_manager.const import (
        PLAN_ADMISSION_LOOKBACK_SECONDS,
    )

    assert seed.MID_QUARTER_MIN_ELAPSED_S > PLAN_ADMISSION_LOOKBACK_SECONDS
    # Boot plus the recovery solves take at most four minutes.
    assert seed.MID_QUARTER_MAX_ELAPSED_S + 240 < 900


def test_mid_quarter_trough_starts_on_the_current_quarter() -> None:
    from datetime import UTC, datetime

    instant = datetime(2026, 12, 15, 1, 37, 20, tzinfo=UTC)
    document = seed.price_store_document("E1", instant, mid_quarter=True)
    rows = sorted(
        (datetime.fromisoformat(k), v)
        for day in document["data"]["days"].values()
        for k, v in day["prices"].items()
    )
    start = seed.quarter_start_of(instant)
    assert start == datetime(2026, 12, 15, 1, 30, tzinfo=UTC)
    trough = [v for s, v in rows if s >= start][: seed.WRITE_TROUGH_QUARTERS]
    assert trough[0] == seed.WRITE_TROUGH_EUR_KWH
    assert trough == sorted(trough) and len(set(trough)) == len(trough)
    before = [v for s, v in rows if s < start]
    assert min(before) > trough[-1]
    # Without the flag the plain shape is unchanged.
    assert seed.price_store_document("E1", instant) == seed.price_store_document(
        "E1", instant, mid_quarter=False
    )


def test_boot_waits_then_seeds_the_mid_quarter_scenario(monkeypatch, tmp_path) -> None:
    order: list = []

    class _Stop(Exception):
        pass

    def fake_seed(config_dir, port, chosen, **kwargs):
        order.append(("seed", chosen, kwargs))
        raise _Stop

    monkeypatch.setattr(boot, "ensure_venv", lambda *a: Path(sys.executable))
    monkeypatch.setattr(boot, "free_port", lambda: 8123)
    monkeypatch.setattr(boot.seed, "seed_config_dir", fake_seed)
    monkeypatch.setattr(boot.seed, "mid_quarter_wait_seconds", lambda now: 42.0)
    monkeypatch.setattr(boot.time, "sleep", lambda s: order.append(("sleep", s)))
    args = boot.build_parser().parse_args(
        ["--workdir", str(tmp_path), "--scenario", seed.MID_QUARTER_SCENARIO]
    )
    with pytest.raises(_Stop):
        boot.run(args)
    assert order == [
        ("sleep", 42.0),
        ("seed", seed.MID_QUARTER_SCENARIO, {"charge_ahead": False}),
    ]


def test_seed_config_dir_puts_the_trough_on_the_current_quarter(tmp_path) -> None:
    from datetime import datetime

    seed.seed_config_dir(tmp_path, 8123, seed.MID_QUARTER_SCENARIO)
    name = next(
        p for p in (tmp_path / ".storage").iterdir() if p.name.endswith("prices")
    )
    prices = {
        datetime.fromisoformat(k): v
        for day in json.loads(name.read_text())["data"]["days"].values()
        for k, v in day["prices"].items()
    }
    cheapest = min(prices, key=lambda k: prices[k])
    assert prices[cheapest] == seed.WRITE_TROUGH_EUR_KWH
    assert cheapest <= datetime.now(cheapest.tzinfo) < cheapest + timedelta(minutes=15)


def test_seed_options_follow_the_reserve_guard_choice():
    assert seed.RESERVE_GUARDS == ("inverter", "ems_fallback")
    base = seed.entry_options("confirmed")
    assert seed.entry_options("confirmed", reserve_guard="inverter") == base
    fallback = seed.entry_options("confirmed", reserve_guard="ems_fallback")
    assert fallback["inverter_guards_reserve"] is False
    assert "inverter_guards_reserve" not in base
    with pytest.raises(ValueError, match="unknown reserve guard"):
        seed.entry_options("confirmed", reserve_guard="nope")


def _gated(*reasons: str) -> dict:
    found = _explanation(None)
    found["attributes"]["gate_reasons"] = list(reasons)
    return found


def test_drive_fails_fast_when_the_tariff_gate_never_lets_go(monkeypatch) -> None:
    fake = _FakeHA([[_gated("no_supplier_profile")]])
    result, slept = _drive(monkeypatch, fake, "confirmed")
    assert result["reached"] is False
    assert result["gate_reasons"] == ["no_supplier_profile"]
    assert result["nudges"] == drive.STUCK_NUDGES
    assert slept == [drive.NUDGE_INTERVAL_S] * drive.STUCK_NUDGES


def test_drive_keeps_going_when_the_gate_reasons_change_or_clear(monkeypatch) -> None:
    fake = _FakeHA(
        [
            [_gated("a")],
            [_gated("b")],
            [_gated("a")],
            [_gated()],
            [_gated("a")],
            [_explanation(0.03)],
        ]
    )
    result, _ = _drive(monkeypatch, fake, "confirmed")
    assert result["reached"] is True and result["nudges"] == 5


def test_drive_blocked_scenario_never_gives_up_on_gate_reasons(monkeypatch) -> None:
    blocked = {"entity_id": "sensor.test_ems_decision_reason", "state": BLOCKED}
    fake = _FakeHA([[_gated("no_supplier_profile")]] * 6 + [[blocked]])
    result, _ = _drive(monkeypatch, fake, "blocked")
    assert result["reached"] is True and result["nudges"] == 6


def test_confirmed_seed_names_a_supplier_and_confirms_its_2026_profile() -> None:
    """After the netting end a quarter without a supplier profile is blocked
    (``no_supplier_profile``): the seed must carry one, or "confirmed" is
    unreachable from 31 December on."""
    from scripts.dashboard_e2e import seed

    options = seed.entry_options("confirmed")
    assert options["supplier_id"] and options["contract_id"]
    (confirmation,) = options["user_terms"]["confirmations"]
    registry = json.loads(seed.REGISTRY_FILE.read_text(encoding="utf-8"))
    profile = next(
        p
        for p in registry["profiles"]
        if (p["supplier_id"], p["contract_id"], p["valid_from"])
        == (seed.CONFIRMED_SUPPLIER_ID, seed.CONFIRMED_CONTRACT_ID, "2026-01-01")
    )
    assert confirmation["version"] == profile["version"]
    assert set(confirmation["components"]) == {
        c["kind"] for c in profile["components"] if not c["confirmed"]
    }
    assert "user_terms" not in seed.entry_options("blocked")
    # ``blocked`` names its own unconfirmed supplier (see the blocked seed tests).
    assert seed.entry_options("blocked")["supplier_id"]
