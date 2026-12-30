"""The plan and decisions section of the generated dashboard (#1252)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from jinja2 import Environment

from custom_components.alpha_ems_manager import const, sensor
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    generator,
    registry_resolver,
)
from custom_components.alpha_ems_manager.dashboard.titles import TITLES
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    DecisionExplanation,
)
from custom_components.alpha_ems_manager.ems.insight.explain import REASON_KEYS
from custom_components.alpha_ems_manager.ems_plan_view import LP_SERIES_KEYS

ENTRY_ID = "synthetic_entry"
PROFILE = InstallationProfile(has_pv=True, has_battery=True)

EXPLANATION = f"sensor.reg_{const.SENSOR_NG_DECISION_EXPLANATION}"
PLAN = f"sensor.reg_{const.SENSOR_LP_PLAN_SERIES}"
REASON = f"sensor.reg_{const.SENSOR_NG_DECISION_REASON}"


class _Entry:
    def __init__(self, unique_id, entity_id):
        self.unique_id = unique_id
        self.entity_id = entity_id


def _keys():
    seen = []
    build_dashboard(PROFILE, resolve=lambda key: seen.append(key))
    return set(seen)


def _plan_section(absent=(), language="en"):
    entries = [
        _Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}")
        for k in sorted(_keys())
        if k not in absent
    ]
    config = build_dashboard(
        PROFILE, registry_resolver(entries, ENTRY_ID), language=language
    )
    views = [v for v in config["views"] if v["path"] == "plan"]
    if not views:
        return []
    return [c for section in views[0]["sections"] for c in section["cards"]]


def _all_text(obj):
    return json.dumps(obj)


def test_plan_section_has_the_six_cards():
    # The planned-versus-executed card (#4490) sits after the upcoming card.
    cards = _plan_section()
    assert [c["type"] for c in cards] == [
        "markdown",
        "markdown",
        "markdown",
        "conditional",
        "markdown",
        "entities",
    ]
    assert cards[2]["title"] == TITLES["en"]["card_plan_vs_executed"]
    assert cards[5]["entities"] == [
        f"sensor.reg_{const.SENSOR_IMPORT_PRICE}",
        f"sensor.reg_{const.SENSOR_EXPORT_PRICE}",
        f"sensor.reg_{const.SENSOR_BATTERY_PLANNED_POWER}",
    ]


def test_plan_is_the_first_view():
    entries = [_Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}") for k in sorted(_keys())]
    config = build_dashboard(PROFILE, registry_resolver(entries, ENTRY_ID))
    assert config["views"][0]["path"] == "plan"


def test_explanation_absent_drops_its_card_and_every_reference():
    cards = _plan_section(absent={const.SENSOR_NG_DECISION_EXPLANATION})
    assert len(cards) == 4
    assert EXPLANATION not in _all_text(cards)


def test_plan_series_absent_drops_the_upcoming_card():
    cards = _plan_section(absent={const.SENSOR_LP_PLAN_SERIES})
    assert PLAN not in _all_text(cards)
    assert len(cards) == 4


def test_nothing_resolved_gives_no_plan_view():
    config = build_dashboard(PROFILE, lambda _key: None)
    assert config["views"] == []


def test_only_core_cards_in_the_section():
    def walk(card):
        yield card
        if "card" in card:
            yield from walk(card["card"])

    types = {n["type"] for c in _plan_section() for n in walk(c)}
    assert types <= generator.CORE_CARD_TYPES
    assert not [t for t in types if t.startswith("custom:")]
    assert "custom:" not in _all_text(_plan_section())


def test_blocking_card_uses_the_real_reason_key_in_both_languages():
    assert generator.BLOCKED_UNCONFIRMED_TARIFFS in REASON_KEYS
    blocked = _plan_section()[3]
    assert blocked["conditions"] == [
        {
            "condition": "state",
            "entity": REASON,
            "state": generator.BLOCKED_UNCONFIRMED_TARIFFS,
        }
    ]
    for lang in ("nl", "en"):
        for key in ("card_plan_blocked", "plan_blocked_warning"):
            assert TITLES[lang][key].strip()
    assert TITLES["nl"]["plan_blocked_warning"] != TITLES["en"]["plan_blocked_warning"]
    assert set(TITLES["nl"]) == set(TITLES["en"])


def test_upcoming_template_uses_the_attributes_of_the_sensor_code():
    # Attribute names come from the sensor implementation, not from a typed list.
    coordinator = SimpleNamespace(
        lp_plan_view=lambda: None, display_plan_view=lambda: None, battery_plan=None
    )
    attributes = sensor._lp_plan_series_attributes(coordinator)
    assert generator.PLAN_QUARTERS_ATTR in attributes
    assert generator.PLAN_STEP_MINUTES_ATTR in attributes
    template = _plan_section()[1]["content"]
    assert f"'{generator.PLAN_QUARTERS_ATTR}'" in template
    import re

    used = set(re.findall(r"r\['(\w+)'\]", template))
    assert used and used <= set(LP_SERIES_KEYS)
    attrs = set(re.findall(r"state_attr\('[^']+', '(\w+)'\)", template))
    assert attrs == {
        generator.PLAN_STEP_MINUTES_ATTR,
        generator.PLAN_QUARTERS_ATTR,
        generator.PLAN_RESERVE_ATTR,
        "reserve_readback_pct",
    }
    assert "soc_pct" in used
    assert generator.PLAN_RESERVE_ATTR in attributes
    assert PLAN in template


def test_decision_template_uses_the_explanation_attributes_of_the_code():
    found = DecisionExplanation(
        action="charge",
        text_en="t",
        text_nl="t",
        benefit_eur=0.1,
        alternative="hold",
        tariffs_confirmed=True,
        reasons=(),
    )
    coordinator = SimpleNamespace(decision_explanation=found)
    attributes = sensor._ng_decision_explanation_attributes(coordinator)
    assert set(generator.EXPLANATION_ATTRS) <= set(attributes)
    template = _plan_section()[0]["content"]
    import re

    attrs = set(re.findall(r"state_attr\('" + EXPLANATION + r"', '(\w+)'\)", template))
    # The English card reads text_full_en only; the Dutch card reads text_full_nl.
    assert attrs | {"text_full_nl"} == set(generator.EXPLANATION_ATTRS)


def _render(template, entity_states):
    env = Environment()
    # A missing entity reads as in Home Assistant: no state attribute.
    missing = {"state": "unknown", "attrs": {}}
    env.globals["states"] = lambda e: entity_states.get(e, missing)["state"]
    env.globals["state_attr"] = lambda e, a: entity_states.get(e, missing)["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: v
    env.globals["now"] = lambda: 0
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    return env.from_string(template).render()


def test_upcoming_template_renders_and_skips_idle_rows():
    quarters = [
        {
            "start": 1,
            "action": "hold",
            "battery_kw": 0.0,
            "import_kw": 0.0,
            "import_price": 0.2,
            "export_price": 0.1,
        },
        {
            "start": 2,
            "action": "charge",
            "battery_kw": 2.0,
            "import_kw": 2.0,
            "import_price": 0.25,
            "export_price": 0.1,
        },
        {
            "start": 3,
            "action": "charge",
            "battery_kw": 2.0,
            "import_kw": 0.0,
            "import_price": 0.25,
            "export_price": 0.1,
        },
        {
            "start": 4,
            "action": "export",
            "battery_kw": -2.0,
            "import_kw": 0.0,
            "import_price": 0.25,
            "export_price": 0.3,
        },
    ] + [
        {
            "start": 5 + i,
            "action": "discharge",
            "battery_kw": -1.0,
            "import_kw": 0.0,
            "import_price": 0.25,
            "export_price": 0.3,
        }
        for i in range(10)
    ]
    states = {
        PLAN: {"state": "14", "attrs": {"quarters": quarters, "step_minutes": 30}}
    }
    out = _render(_plan_section()[1]["content"], states)
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert len(lines) == generator.UPCOMING_ACTIONS
    assert "t1" not in lines[0]
    assert "Charge from grid, 1.00 kWh, 0.250 EUR/kWh" in lines[0]
    assert "Charge from solar" in lines[1]
    assert "Export (battery discharge), 1.00 kWh, 0.300 EUR/kWh" in lines[2]


def _soc_states(soc, reserve, action="charge"):
    quarter = {
        "start": 32503680000,
        "action": action,
        "battery_kw": 1.0,
        "import_kw": 1.0,
        "import_price": 0.25,
        "export_price": 0.3,
        "soc_pct": soc,
    }
    attrs = {"quarters": [quarter], "step_minutes": 15, "reserve_pct": reserve}
    return {PLAN: {"state": "1", "attrs": attrs}}


@pytest.mark.parametrize("action", ["charge", "discharge", "hold"])
@pytest.mark.parametrize("soc", [55.4, None])
@pytest.mark.parametrize("reserve", [30.0, None])
def test_upcoming_shows_soc_and_reserve_only_when_numbers(action, soc, reserve):
    out = _render(_plan_section()[1]["content"], _soc_states(soc, reserve, action))
    assert "None" not in out
    assert ("expected SoC 55 %" in out) == (soc is not None and action != "hold")
    assert ("Plan floor:** 30 %" in out) == (reserve is not None)


def test_upcoming_template_without_series_shows_the_empty_text():
    states = {PLAN: {"state": "0", "attrs": {}}}
    assert "No actions planned." in _render(_plan_section()[1]["content"], states)


@pytest.mark.parametrize("benefit", [0.4567, None])
def test_decision_template_renders_with_and_without_benefit(benefit):
    states = {
        EXPLANATION: {
            "state": "Charging now",
            "attrs": {
                "action": "charge",
                "alternative": "hold",
                "benefit_eur": benefit,
            },
        },
        REASON: {"state": "ok", "attrs": {}},
        PLAN: {"state": "0", "attrs": {}},
    }
    out = _render(_plan_section()[0]["content"], states)
    assert "Charging now" in out
    assert ("0.46 EUR" in out) == (benefit is not None)


ACTION_WORDS = {
    "nl": {
        "hold": "Vasthouden",
        "charge": "Laden",
        "discharge": "Ontladen",
        "curtail": "Zonnestroom begrenzen",
        "self_consume": "Batterij dekt huisverbruik",
        "native": "Eigen modus omvormer",
        "export": "Terugleveren",
    },
    "en": {
        "hold": "Hold",
        "charge": "Charge",
        "discharge": "Discharge",
        "curtail": "Curtail solar",
        "self_consume": "Battery covers house load",
        "native": "Inverter own mode",
        "export": "Export",
    },
}


def _card_out(language, attrs, state="Short line."):
    states = {
        EXPLANATION: {"state": state, "attrs": attrs},
        REASON: {"state": "ok", "attrs": {}},
        PLAN: {"state": "0", "attrs": {}},
    }
    return _render(_plan_section(language=language)[0]["content"], states)


@pytest.mark.parametrize("language", ["nl", "en"])
@pytest.mark.parametrize("action", list(ACTION_WORDS["en"]))
def test_decision_card_shows_the_action_in_the_dashboard_language(language, action):
    out = _card_out(language, {"action": action})
    assert f"{ACTION_WORDS[language][action]}\n" in out
    assert f"**{TITLES[language]['plan_label_action']}:** {action}\n" not in out


def test_decision_card_prints_an_unknown_action_raw():
    out = _card_out("nl", {"action": "mystery"})
    assert f"**{TITLES['nl']['plan_label_action']}:** mystery\n" in out


@pytest.mark.parametrize(
    ("language", "attrs", "shown"),
    [
        (
            "nl",
            {"text_full_nl": "Volledige uitleg.", "text_full_en": "Full."},
            "Volledige uitleg.",
        ),
        ("en", {"text_full_nl": "Volledige uitleg.", "text_full_en": "Full."}, "Full."),
    ],
)
def test_decision_card_shows_the_full_explanation_when_it_differs(
    language, attrs, shown
):
    out = _card_out(language, {"action": "hold", **attrs})
    assert shown in out
    assert out.count(shown) == 1
    other = "Full." if language == "nl" else "Volledige uitleg."
    assert other not in out


@pytest.mark.parametrize("full", ["Short line.", "  Short line. ", "", None, 5])
def test_decision_card_adds_no_line_when_full_is_equal_missing_or_empty(full):
    attrs = {"action": "hold"}
    if full is not None:
        attrs["text_full_en"] = full
    out = _card_out("en", attrs)
    assert out.count("Short line.") == 1
    assert "None" not in out


def _reserve_cards():
    entries = [_Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}") for k in sorted(_keys())]
    config = build_dashboard(PROFILE, registry_resolver(entries, ENTRY_ID))
    view = next(v for v in config["views"] if v["path"] == "reserve")
    return [c for section in view["sections"] for c in section["cards"]]


@pytest.mark.parametrize(
    ("emergency", "level", "source", "expected"),
    [
        ("off", None, None, TITLES["en"]["reserve_floor_unavailable"]),
        ("on_not_raised", 0.2, "user_minimum", "user_minimum"),
        ("on_raised", 0.6, "emergency_reserve", "emergency_reserve"),
    ],
)
def test_reserve_floor_card_shows_a_value_or_a_reason(
    emergency, level, source, expected
):
    cards = _reserve_cards()
    floor = [c for c in cards if c.get("title") == TITLES["en"]["card_reserve_floor"]]
    assert floor and floor[0]["type"] == "markdown"
    assert any(c.get("title") == TITLES["en"]["card_emergency_reserve"] for c in cards)
    states = {EXPLANATION: {"state": "x", "attrs": {}}}
    if level is not None:
        states[EXPLANATION]["attrs"] = {"reserve_level": level, "level_source": source}
    out = _render(floor[0]["content"], states)
    assert expected in out
    if level is not None:
        assert str(level) in out


def test_decision_card_shows_the_decision_reason():
    out = _render(
        _plan_section()[0]["content"],
        {
            EXPLANATION: {"state": "s", "attrs": {}},
            REASON: {"state": "tariff_ok", "attrs": {}},
            PLAN: {"state": "0", "attrs": {}},
        },
    )
    assert TITLES["en"]["plan_label_decision_reason"] in out
    assert "tariff_ok" in out


def _sc(start, kw, action="self_consume", soc=None):
    return {
        "start": start,
        "action": action,
        "battery_kw": kw,
        "import_kw": 2.0 if action == "charge" else 0.0,
        "import_price": 0.25,
        "export_price": 0.1,
        "soc_pct": soc,
    }


def _upcoming_lines(quarters, step=15):
    states = {
        PLAN: {"state": "1", "attrs": {"quarters": quarters, "step_minutes": step}}
    }
    out = _render(_plan_section()[1]["content"], states)
    return out, [x for x in out.splitlines() if x.startswith("- ")]


def test_upcoming_merges_self_consume_discharge_into_one_block():
    out, lines = _upcoming_lines(
        [_sc(900, -0.41, soc=50.0), _sc(1800, -1.35, soc=40.0)]
    )
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines == [
        "- t900\u2013t2700 Battery covers house load, \u2248 0.44 kWh, "
        "expected SoC 40 %"
    ]
    assert "No actions planned." not in out


def test_upcoming_splits_self_consume_runs_at_a_hold_quarter():
    _, lines = _upcoming_lines(
        [_sc(900, -1.0), _sc(1800, 0.0, action="hold"), _sc(2700, -2.0)]
    )
    assert len(lines) == 2
    assert lines[0].startswith(
        "- t900\u2013t1800 Battery covers house load, \u2248 0.25"
    )
    assert lines[1].startswith(
        "- t2700\u2013t3600 Battery covers house load, \u2248 0.50"
    )


def test_upcoming_shows_self_consume_from_real_lp_series_rows():
    """Real ``lp_series_rows`` output feeds the card: the two cannot drift apart."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    # (charge, discharge, export) kWh: two self_consume quarters, then a hold.
    pattern = [(0.0, 0.25, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, 0.0)]
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=e,
            charge_ac_kwh=c,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, (c, d, e) in enumerate(pattern)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 3,
        pv_kwh=[0.0] * 3,
        import_price=[0.25] * 3,
        export_price=[0.05] * 3,
        soc0_kwh=3.0,
    )
    rows = lp_series_rows(view, None)
    assert [r["action"] for r in rows] == ["self_consume", "self_consume", "hold"]
    assert [r["battery_kw"] for r in rows] == [-1.0, -2.0, 0.0]

    env = Environment()
    states = {PLAN: {"state": "3", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    start = int(anchor.timestamp())
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines == [
        f"- t{start}\u2013t{start + 1800} Battery covers house load, \u2248 0.75 kWh"
    ]


def test_upcoming_shows_a_modelled_hold_from_real_lp_series_rows():
    """A hold row modelled as self_consume feeds the "covers house load" line."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(2)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.25] * 2,
        export_price=[0.05] * 2,
        soc0_kwh=3.0,
    )
    record = HoldExecutionRecord(
        quarter_start="2030-01-10T00:00:00+00:00",
        decision="model_self_consume",
        reason="not_live",
    )
    rows = lp_series_rows(view, None, hold_execution=record, max_discharge_kw=3.0)
    assert [r["action"] for r in rows] == ["self_consume", "hold"]
    assert rows[0]["battery_kw"] == -2.0

    env = Environment()
    states = {PLAN: {"state": "2", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert len(lines) == 1
    assert "Battery covers house load" in lines[0]


@pytest.mark.parametrize("reserve", [None, 20.0, 60.0])
def test_upcoming_card_follows_the_reserve_covered_row_from_real_rows(reserve):
    """#3107: a reserve-covered current quarter is hold, so it gets no block."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(2)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.25] * 2,
        export_price=[0.05] * 2,
        soc0_kwh=3.0,
    )
    record = HoldExecutionRecord(
        quarter_start="2030-01-10T00:00:00+00:00",
        decision="model_self_consume",
        reason="not_live",
    )
    limits = SimpleNamespace(
        soc_for_energy=lambda e: e * 10.0, energy_for_soc=lambda p: p / 10.0
    )
    rows = lp_series_rows(
        view,
        limits,
        hold_execution=record,
        max_discharge_kw=3.0,
        effective_reserve_percent=reserve,
    )
    covered = reserve is not None and reserve >= 30.0
    assert [r["action"] for r in rows] == (
        ["hold", "hold"] if covered else ["self_consume", "hold"]
    )
    assert rows[0]["battery_kw"] == (0.0 if covered else -2.0)

    env = Environment()
    states = {PLAN: {"state": "2", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert len(lines) == (0 if covered else 1)
    if not covered:
        assert "Battery covers house load" in lines[0]


def test_upcoming_card_with_real_rows_of_a_smoothed_and_an_overlaid_quarter():
    """#3058: a smoothed hold shows no block; the overlaid quarter does."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    pattern = [(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)]
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=c,
            export_kwh=e,
            charge_ac_kwh=c,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=c,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, (c, d, e) in enumerate(pattern)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 4,
        pv_kwh=[0.0] * 4,
        import_price=[0.25] * 4,
        export_price=[0.05] * 4,
        soc0_kwh=3.0,
    )
    record = HoldExecutionRecord(
        quarter_start="2030-01-10T00:30:00+00:00",
        decision="model_self_consume",
        reason="not_live",
    )
    rows = lp_series_rows(view, None, hold_execution=record, max_discharge_kw=3.0)
    assert [r["action"] for r in rows] == ["charge", "hold", "self_consume", "export"]
    assert rows[1]["reason"] == "battery_dwell_smoothed"
    assert rows[1]["battery_kw"] == 0.0 and rows[1]["import_kw"] == 2.0
    assert rows[2]["battery_kw"] == -2.0 and rows[2]["import_kw"] == 0.0

    env = Environment()
    states = {PLAN: {"state": "4", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert sum("Battery covers house load" in x for x in lines) == 1


@pytest.mark.parametrize("kw", [0.0, 0.5])
def test_upcoming_ignores_self_consume_without_discharge(kw):
    out, lines = _upcoming_lines([_sc(900, kw), _sc(1800, 0.0)])
    assert lines == []
    assert "No actions planned." in out


def test_upcoming_self_consume_run_ends_before_a_grid_charge_in_time_order():
    _, lines = _upcoming_lines(
        [_sc(900, -1.0), _sc(1800, -1.0), _sc(2700, 2.0, action="charge")]
    )
    assert len(lines) == 2
    assert "Battery covers house load, \u2248 0.50" in lines[0]
    assert lines[1].startswith("- t2700 Charge from grid")


def test_upcoming_self_consume_run_at_series_end_is_flushed():
    _, lines = _upcoming_lines([_sc(900, 0.0, action="hold"), _sc(1800, -1.0)])
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines == ["- t1800\u2013t2700 Battery covers house load, \u2248 0.25 kWh"]


def test_upcoming_skips_a_past_self_consume_quarter_without_starting_a_run():
    # now() is 0: a run in progress (start <= now) is shown in the now-line only.
    _, lines = _upcoming_lines([_sc(-1800, -4.0), _sc(-900, -1.0), _sc(0, -2.0)])
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines == ["- t0\u2013t900 Battery covers house load, \u2248 0.50 kWh"]
    _, lines = _upcoming_lines([_sc(-1800, -4.0), _sc(900, -2.0)])
    lines = [x.split(" | ")[0] for x in lines]
    assert lines == ["- t900\u2013t1800 Battery covers house load, \u2248 0.50 kWh"]


def test_upcoming_counts_a_self_consume_run_as_one_entry():
    quarters = [_sc(900 * i, -1.0) for i in range(8)]
    quarters.append(_sc(900 * 8, 0.0, action="hold"))
    quarters += [_sc(10_000 + i, 1.0, action="charge") for i in range(10)]
    _, lines = _upcoming_lines(quarters)
    assert len(lines) == generator.UPCOMING_ACTIONS
    assert "Battery covers house load, \u2248 2.00 kWh" in lines[0]


def test_upcoming_renders_a_margin_capped_charge_from_real_lp_series_rows():
    """AC-6: a charge planned at the margin-adjusted ceiling still renders."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=2.4,
            export_kwh=0.0,
            charge_ac_kwh=9.5 * 0.25,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=9.5 * 0.25,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0 + i,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(2)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.0] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.1] * 2,
        export_price=[0.05] * 2,
        soc0_kwh=3.0,
    )
    rows = lp_series_rows(view, None)
    assert [r["action"] for r in rows] == ["charge", "charge"]
    assert [r["battery_kw"] for r in rows] == [9.5, 9.5]
    env = Environment()
    states = {PLAN: {"state": "2", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    assert [x for x in out.splitlines() if x.startswith("- ")]


def test_upcoming_finds_the_natural_deficit_block_in_real_lp_series_rows():
    """The natural-deficit quarter is one covers-house-load block (real rows)."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
    from tests.test_lp_plan_series import ANCHOR, natural_view

    rows = lp_series_rows(natural_view(), None)
    assert [r["action"] for r in rows] == ["self_consume", "charge", "hold"]
    env = Environment()
    states = {PLAN: {"state": "3", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: ANCHOR.astimezone(UTC).isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    start = int(ANCHOR.timestamp())
    battery_kwh = abs(rows[0]["battery_kw"]) * 0.25
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    # The deficit quarter is one block; the PV-surplus charge is a separate line.
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines[0] == (
        f"- t{start}\u2013t{start + 900} Battery covers house load, "
        f"\u2248 {battery_kwh:.2f} kWh"
    )
    assert len(lines) == 2 and "Charge from solar" in lines[1]


def _fallback():
    return _plan_section()[4]


def test_fallback_card_is_gated_on_unconfirmed_tariffs_and_names_the_fields():
    card = _fallback()
    content = card["content"]
    explanation = f"sensor.reg_{const.SENSOR_NG_DECISION_EXPLANATION}"
    assert content.startswith(
        f"{{% if state_attr('{explanation}', 'tariffs_confirmed') == false %}}"
    )
    assert content.endswith("{% endif %}")
    for attr in ("tariff_status", "gate_reasons", "safe_behaviour"):
        assert f"state_attr('{explanation}', '{attr}')" in content
    assert card["title"] == TITLES["en"]["card_fallback_active"]


def test_fallback_card_titles_are_neutral():
    assert TITLES["nl"]["card_fallback_active"] == "Veilige terugvalstand"
    assert TITLES["en"]["card_fallback_active"] == "Safe fallback"


def test_fallback_card_texts_exist_in_en_and_nl():
    for key in (
        "card_fallback_active",
        "fallback_active_text",
        "fallback_label_status",
        "fallback_label_reasons",
        "fallback_label_behaviour",
        "fallback_inactive_text",
    ):
        assert TITLES["en"][key] and TITLES["nl"][key]
        assert TITLES["nl"][key] != TITLES["en"][key]


def test_fallback_card_absent_without_the_explanation_sensor():
    cards = _plan_section(absent={const.SENSOR_NG_DECISION_EXPLANATION})
    assert "gate_reasons" not in json.dumps(cards)


def _render_fallback(attrs):
    template = Environment().from_string(_fallback()["content"])
    return template.render(state_attr=lambda _entity, name: attrs.get(name)).strip()


def test_fallback_card_renders_only_while_tariffs_are_unconfirmed():
    shown = _render_fallback(
        {
            "tariffs_confirmed": False,
            "tariff_status": "missing",
            "gate_reasons": ["unconfirmed_supplier_profile", "x"],
            "safe_behaviour": "block_arbitrage",
        }
    )
    assert TITLES["en"]["fallback_active_text"] in shown
    assert "unconfirmed_supplier_profile, x" in shown
    assert "missing" in shown and "block_arbitrage" in shown
    # AC-1: confirmed tariffs render the status line, never an empty body.
    confirmed = _render_fallback({"tariffs_confirmed": True})
    assert confirmed == TITLES["en"]["fallback_inactive_text"]
    assert confirmed == "Not active: the tariffs are confirmed."


def test_fallback_card_nl_status_line_when_tariffs_confirmed():
    from custom_components.alpha_ems_manager.dashboard.generator import _fallback_card

    card = _fallback_card("sensor.x", lambda k: TITLES["nl"][k])
    out = (
        Environment()
        .from_string(card["content"])
        .render(state_attr=lambda _e, n: {"tariffs_confirmed": True}.get(n))
    )
    assert out.strip() == "Niet actief: de tarieven zijn bevestigd."
    assert card["title"] == "Veilige terugvalstand"


def test_decision_attributes_carry_the_gate_fields_json_serialisable():
    from custom_components.alpha_ems_manager.ems.tariffs.gate import TariffGateState

    gate = TariffGateState(
        window_start=None,
        window_end=None,
        regime_start="netting_2026",
        regime_end="netting_2026",
        tariff_status="missing",
        blocked_steps=4,
        reasons=("b", "a"),
        safe_behaviour="block_arbitrage",
    )
    coordinator = SimpleNamespace(ems_shadow=SimpleNamespace(tariff_gate=gate))
    attrs = sensor._ng_decision_explanation_attributes(coordinator)
    assert json.loads(json.dumps(attrs)) == {
        "tariff_status": "missing",
        "gate_reasons": ["a", "b"],
        "safe_behaviour": "block_arbitrage",
    }
    empty = SimpleNamespace(ems_shadow=SimpleNamespace(tariff_gate=None))
    assert "safe_behaviour" not in sensor._ng_decision_explanation_attributes(empty)


def test_upcoming_shows_a_sub_minimum_export_as_self_consume_from_real_rows():
    """A sub-minimum export quarter is a self-consume block, not an export line."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.02,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.5,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(2)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.25] * 2,
        export_price=[0.05] * 2,
        soc0_kwh=3.0,
    )
    rows = lp_series_rows(view, None)
    assert [r["action"] for r in rows] == ["self_consume"] * 2
    assert [r["reason"] for r in rows] == ["below_minimum_delivery"] * 2

    env = Environment()
    states = {PLAN: {"state": "2", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert len(lines) == 1
    assert "Battery covers house load" in lines[0]
    assert "Export" not in lines[0]


def test_upcoming_shows_a_floor_limited_row_from_real_lp_series_rows():
    """#3300: a limited discharge row stays one self_consume line, held rows drop."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        LpPlanView,
        lp_series_rows,
    )

    class _Limits:
        max_soc_percent = 100.0

        def soc_for_energy(self, energy_kwh):
            return 10.0 * energy_kwh

        def energy_for_soc(self, soc_percent):
            return soc_percent / 10.0

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    pattern = [0.0, 0.4, 0.4, 0.4]
    socs = (5.0, 4.6, 4.2, 3.8)  # the LP keeps discharging; the floor is 4.1 kWh
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=socs[i],
            stored_energy_value_eur_kwh=0.1,
        )
        for i, d in enumerate(pattern)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 4,
        pv_kwh=[0.0] * 4,
        import_price=[0.25] * 4,
        export_price=[0.05] * 4,
        soc0_kwh=4.2,
    )
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=HoldExecutionRecord(
            quarter_start=anchor.isoformat(),
            decision="model_self_consume",
            reason="r",
        ),
        max_discharge_kw=3.0,
        executed_floor_percent=41.0,
    )
    assert [(r["action"], r["battery_kw"]) for r in rows] == [
        ("hold", 0.0),
        ("self_consume", -0.4),
        ("hold", 0.0),
        ("hold", 0.0),
    ]
    env = Environment()
    states = {PLAN: {"state": "4", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: datetime.fromisoformat(v).timestamp()
    env.globals["now"] = lambda: anchor.isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section()[1]["content"]).render()
    start = int(anchor.timestamp()) + 900
    lines = [x for x in out.splitlines() if x.startswith("- ")]
    assert len(lines) == 1
    assert lines[0].startswith(
        f"- t{start}\u2013t{start + 900} Battery covers house load, \u2248 0.10 kWh"
    )


# --- now-line and next planned actions (#4406) ---------------------------------

NOW_LABEL = TITLES["en"]["plan_label_now"]


def _as_timestamp(value):
    """Like HA: ISO strings (real series rows) and numbers both become epoch."""
    if isinstance(value, str):
        from datetime import datetime

        return datetime.fromisoformat(value).timestamp()
    return value


def _render_cards(quarters, now, step=15):
    """Render the decision (now-line) and next-actions cards at a fixed ``now``."""
    states = {
        EXPLANATION: {"state": "s", "attrs": {}},
        REASON: {"state": "ok", "attrs": {}},
        PLAN: {"state": "1", "attrs": {"quarters": quarters, "step_minutes": step}},
    }
    env = Environment()
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = _as_timestamp
    env.globals["now"] = lambda: now
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    cards = _plan_section()
    now_out = env.from_string(cards[0]["content"]).render()
    up_out = env.from_string(cards[1]["content"]).render()
    now_line = next(x for x in now_out.splitlines() if x.startswith(f"**{NOW_LABEL}"))
    return now_line, [x for x in up_out.splitlines() if x.startswith("- ")]


def _row(start, action, kw, import_kw=0.0):
    return {
        "start": start,
        "action": action,
        "battery_kw": kw,
        "import_kw": import_kw,
        "import_price": 0.25,
        "export_price": 0.3,
        "soc_pct": 50.0,
    }


def test_now_line_shows_hold_and_the_export_only_in_the_next_actions():
    quarters = [_row(0, "hold", 0.0), _row(900, "export", -3.0)]
    now_line, lines = _render_cards(quarters, now=450)
    assert now_line == f"**{NOW_LABEL}:** {TITLES['en']['plan_action_hold']}"
    assert len(lines) == 1
    assert lines[0].startswith("- t900 Export")


def test_now_line_shows_the_current_export_with_power_and_not_in_the_list():
    quarters = [_row(0, "export", -3.0), _row(900, "hold", 0.0)]
    now_line, lines = _render_cards(quarters, now=899)
    assert now_line == f"**{NOW_LABEL}:** Export (battery discharge), 3.0 kW"
    assert lines == []


def test_now_line_is_a_dash_when_no_row_covers_now():
    quarters = [_row(0, "export", -3.0), _row(900, "hold", 0.0)]
    now_line, _ = _render_cards(quarters, now=1800)
    assert now_line == f"**{NOW_LABEL}:** -"
    now_line, _ = _render_cards([], now=0)
    assert now_line == f"**{NOW_LABEL}:** -"


def test_next_actions_exclude_the_current_quarter_and_start_at_the_next():
    quarters = [
        _row(0, "charge", 2.0, import_kw=2.0),
        _row(900, "hold", 0.0),
        _row(1800, "discharge", -2.0),
    ]
    now_line, lines = _render_cards(quarters, now=100)
    assert "Charge from grid, 2.0 kW" in now_line
    assert len(lines) == 1
    assert lines[0].startswith("- t1800 Discharge")


def test_self_consume_run_in_progress_is_only_in_the_now_line():
    quarters = [_sc(0, -1.0), _sc(900, -1.0), _sc(1800, 0.0, action="hold")]
    now_line, lines = _render_cards(quarters, now=100)
    assert "Battery covers house load, 1.0 kW" in now_line
    lines = [x.split(" | ")[0] for x in lines]  # the benefit suffix: #4529
    assert lines == ["- t900\u2013t1800 Battery covers house load, \u2248 0.25 kWh"]


def test_now_line_and_next_actions_from_real_lp_series_rows():
    """Real ``lp_series_rows`` output: hold now, export in the next quarter."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        lp_series_rows,
    )

    anchor = datetime(2030, 1, 10, 14, 15, tzinfo=UTC)
    pattern = [(0.0, 0.0, 0.0), (0.0, 0.75, 0.75)]  # hold, then export
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=e,
            charge_ac_kwh=c,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, (c, d, e) in enumerate(pattern)
    )
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.0] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.25] * 2,
        export_price=[0.3] * 2,
        soc0_kwh=3.0,
    )
    rows = lp_series_rows(view, None)
    assert rows[0]["action"] == "hold"
    start = _as_timestamp(rows[0]["start"])
    now_line, lines = _render_cards(rows, now=start + 300)
    assert now_line == f"**{NOW_LABEL}:** {TITLES['en']['plan_action_hold']}"
    assert len(lines) == 1
    assert "Export" in lines[0]
    # Past the first quarter the export is the now-line and the list is empty.
    now_line, lines = _render_cards(rows, now=start + 900 + 300)
    assert now_line.startswith(f"**{NOW_LABEL}:** Export")
    assert lines == []


def test_now_line_is_absent_without_the_plan_series():
    cards = _plan_section(absent=(const.SENSOR_LP_PLAN_SERIES,))
    assert NOW_LABEL not in cards[0]["content"]
    assert "@" not in cards[0]["content"]


def _decision_out(attrs, lang="en"):
    states = {
        EXPLANATION: {"state": "Holding", "attrs": {"action": "hold", **attrs}},
        REASON: {"state": "ok", "attrs": {}},
        PLAN: {"state": "0", "attrs": {}},
    }
    return _render(_plan_section(language=lang)[0]["content"], states)


@pytest.mark.parametrize(
    ("attrs", "lang", "expected"),
    [
        (
            {"alternative": "", "benefit_eur": None, "reasons": ["no_alternative"]},
            "en",
            "**Best alternative:** not calculated (no alternative to compare with)",
        ),
        (
            {"alternative": "", "benefit_eur": None, "reasons": ["no_alternative"]},
            "nl",
            "niet berekend (geen alternatief om mee te vergelijken)",
        ),
        (
            {"alternative": "hold", "benefit_eur": None, "reasons": ["no_cost_input"]},
            "en",
            "**Benefit (estimate):** not calculated (no cost input)",
        ),
        (
            {
                "alternative": "hold",
                "benefit_eur": None,
                "held_at_reserve": True,
                "reasons": ["missing_vat"],
            },
            "en",
            "**Benefit (estimate):** not calculated (battery held at the reserve)",
        ),
        (
            {"alternative": "", "benefit_eur": None, "reasons": []},
            "en",
            "**Best alternative:** not calculated (no reason reported)",
        ),
        (
            {"alternative": "", "benefit_eur": None, "reasons": ["brand_new"]},
            "en",
            "not calculated (no reason reported (brand_new))",
        ),
        (
            {"alternative": "", "benefit_eur": None},
            "en",
            "**Benefit (estimate):** not calculated (no reason reported)",
        ),
    ],
)
def test_decision_card_shows_not_calculated_with_reason(attrs, lang, expected):
    out = _decision_out(attrs, lang)
    assert expected in out
    assert "None" not in out


def test_decision_card_numeric_benefit_and_alternative_unchanged():
    out = _decision_out(
        {
            "alternative": "hold",
            "benefit_eur": 0.4567,
            "held_at_reserve": True,
            "reasons": ["missing_vat"],
        }
    )
    assert "**Best alternative:** hold" in out
    assert "**Benefit (estimate):** 0.46 EUR" in out
    assert "not calculated" not in out


def test_every_reason_code_in_source_has_a_card_text():
    import re
    from pathlib import Path

    from custom_components.alpha_ems_manager.dashboard.titles import (
        DECISION_REASON_CODES,
    )

    root = Path(generator.__file__).resolve().parents[1] / "ems"
    assessment = (root / "tariffs" / "assessment.py").read_text()
    benefit = (root / "insight" / "decision_benefit.py").read_text()
    codes = set(re.findall(r'reasons\.add\("([a-z_]+)"\)', assessment))
    codes |= set(re.findall(r'^[A-Z_]+_REASON = "([a-z_]+)"', benefit, re.M))
    assert len(codes) >= 12
    for code in codes:
        assert code in DECISION_REASON_CODES, code
        for lang in ("en", "nl"):
            assert f"decision_reason_{code}" in TITLES[lang], (code, lang)


def test_decision_card_shows_best_alternative_fields():
    out = _decision_out(
        {
            "alternative": "hold",
            "benefit_eur": 0.3,
            "best_alternative": "self_consume",
            "best_alternative_benefit_eur": 0.21,
            "best_alternative_reason": None,
        }
    )
    assert "**Best alternative:** self_consume" in out
    assert "**Benefit (estimate):** 0.21 EUR" in out


def test_decision_card_best_alternative_none_uses_its_reason():
    out = _decision_out(
        {
            "alternative": "hold",
            "benefit_eur": 0.3,
            "best_alternative": None,
            "best_alternative_benefit_eur": None,
            "best_alternative_reason": "recovery_charge",
            "reasons": ["no_alternative"],
        }
    )
    assert "**Best alternative:** not calculated (" in out
    assert "**Benefit (estimate):** not calculated (" in out
    assert TITLES["en"]["decision_reason_recovery_charge"] in out
    assert TITLES["en"]["decision_reason_no_alternative"] not in out


def test_decision_card_unknown_best_alternative_reason_has_fallback():
    out = _decision_out({"best_alternative_reason": "brand_new"})
    assert "(" + TITLES["en"]["decision_reason_other"] + " (brand_new))" in out


def test_every_reason_code_p2246_emits_is_in_decision_reason_codes():
    import importlib

    from custom_components.alpha_ems_manager.dashboard.titles import (
        DECISION_REASON_CODES,
    )

    db = importlib.import_module(
        "custom_components.alpha_ems_manager.ems.insight.decision_benefit"
    )

    for code in (
        db.CLAMPED_REASON,
        db.NO_ALTERNATIVE_REASON,
        db.NEGATIVE_BENEFIT_REASON,
        db.RECOVERY_REASON,
        db.NO_COST_INPUT_REASON,
        db.NO_HOLD_RUN_REASON,
    ):
        assert code in DECISION_REASON_CODES, code
    assert "recovery_charge" in DECISION_REASON_CODES
    assert "no_cost_input" in DECISION_REASON_CODES


# --- #4529: best alternative and benefit per upcoming line ---------------------


def _render_upcoming(rows, language="en"):
    from datetime import UTC, datetime

    from tests.test_lp_plan_series import ANCHOR

    env = Environment()
    states = {PLAN: {"state": "x", "attrs": {"quarters": rows, "step_minutes": 15}}}
    env.globals["states"] = lambda e: states.get(e, {"state": "unknown"})["state"]
    env.globals["state_attr"] = lambda e, a: states.get(e, {"attrs": {}})["attrs"].get(
        a
    )
    env.globals["as_timestamp"] = lambda v: (
        datetime.fromisoformat(v).timestamp() if isinstance(v, str) else v
    )
    env.globals["now"] = lambda: ANCHOR.astimezone(UTC).isoformat()
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    out = env.from_string(_plan_section(language=language)[1]["content"]).render()
    return [x for x in out.splitlines() if x.startswith("- ")]


def _alt_rows(start, specs):
    """Hand-made self_consume rows: (alternative, benefit, reason) per row."""
    return [
        {
            "start": start + 900 * i,
            "action": "self_consume",
            "battery_kw": -1.0,
            "soc_pct": 50.0,
            "best_alternative": alt,
            "best_alternative_benefit_eur": benefit,
            "benefit_reason": reason,
        }
        for i, (alt, benefit, reason) in enumerate(specs)
    ]


def test_upcoming_lines_show_alternative_and_benefit_from_real_rows():
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
    from tests.test_lp_plan_series import _benefit_view, _Limits

    rows = lp_series_rows(_benefit_view(), _Limits())
    lines = _render_upcoming(rows)
    # charge (0), export (3, 4) and the self_consume quarter (7); hold is skipped
    assert len(lines) == 4
    for line, k in zip(lines, (0, 3, 4, 7), strict=True):
        r = rows[k]
        if r["best_alternative_benefit_eur"] is None:
            assert " | not calculated (" in line
        else:
            assert line.endswith(
                f" | {r['best_alternative']}: "
                f"{r['best_alternative_benefit_eur']:.2f} EUR"
            )


def test_upcoming_lines_without_benefit_show_translated_reason_from_real_rows():
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
    from tests.test_lp_plan_series import _benefit_view, _Limits

    unconfirmed = replace(
        _benefit_view(), tariff_assessment=TariffAssessment(False, ("missing_vat",))
    )
    lines = _render_upcoming(lp_series_rows(unconfirmed, _Limits()))
    assert lines and all(" | not calculated (VAT missing)" in x for x in lines)
    lines = _render_upcoming(lp_series_rows(unconfirmed, _Limits()), language="nl")
    assert all(" | niet berekend (btw ontbreekt)" in x for x in lines)

    no_wear = replace(_benefit_view(), wear_eur_per_ac_kwh=None)
    lines = _render_upcoming(lp_series_rows(no_wear, _Limits()))
    assert lines and all(" | not calculated (no cost input)" in x for x in lines)

    unknown = replace(
        _benefit_view(), tariff_assessment=TariffAssessment(False, ("brand_new",))
    )
    lines = _render_upcoming(lp_series_rows(unknown, _Limits()))
    assert all("not calculated (no reason reported (brand_new))" in x for x in lines)


def test_upcoming_self_consume_run_shows_the_summed_benefit():
    from tests.test_lp_plan_series import ANCHOR

    start = int(ANCHOR.timestamp()) + 900
    rows = _alt_rows(start, [("hold", 0.10, None), ("hold", 0.25, None)])
    rows = [dict(r, start=_iso(r["start"])) for r in rows]
    lines = _render_upcoming(rows)
    assert len(lines) == 1
    assert "Battery covers house load" in lines[0]
    assert lines[0].endswith(" | hold: 0.35 EUR")


def _iso(ts):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC).isoformat()


def test_upcoming_self_consume_run_with_a_none_is_not_calculated():
    from tests.test_lp_plan_series import ANCHOR

    start = int(ANCHOR.timestamp()) + 900
    rows = _alt_rows(
        start,
        [("hold", 0.10, None), (None, None, "missing_vat"), ("hold", 0.25, None)],
    )
    rows = [dict(r, start=_iso(r["start"])) for r in rows]
    lines = _render_upcoming(rows)
    assert len(lines) == 1
    assert lines[0].endswith(" | not calculated (VAT missing)")
    assert "0.35" not in lines[0] and "0.10" not in lines[0]


def test_upcoming_run_with_a_none_first_row_and_mixed_alternatives():
    from tests.test_lp_plan_series import ANCHOR

    start = int(ANCHOR.timestamp()) + 900
    first_none = _alt_rows(start, [(None, None, "no_cost_input"), ("hold", 0.2, None)])
    lines = _render_upcoming([dict(r, start=_iso(r["start"])) for r in first_none])
    assert lines[0].endswith(" | not calculated (no cost input)")
    mixed = _alt_rows(start, [("hold", 0.1, None), ("export", 0.2, None)])
    lines = _render_upcoming([dict(r, start=_iso(r["start"])) for r in mixed])
    assert lines[0].endswith(" | -: 0.30 EUR")


def test_upcoming_lines_tolerate_rows_without_the_benefit_keys():
    from tests.test_lp_plan_series import ANCHOR

    start = int(ANCHOR.timestamp()) + 900
    row = {
        "start": _iso(start),
        "action": "charge",
        "battery_kw": 1.0,
        "import_kw": 1.0,
        "import_price": 0.2,
        "soc_pct": 40.0,
    }
    lines = _render_upcoming([row])
    assert lines[0].endswith(" | not calculated (no reason reported)")


def test_upcoming_template_reason_texts_cover_every_code_in_both_languages():
    for language in ("en", "nl"):
        content = _plan_section(language=language)[1]["content"]
        assert "@" not in content
        for code in generator.DECISION_REASON_CODES:
            assert f"'{code}': '{TITLES[language]['decision_reason_' + code]}'" in (
                content
            )


# --- Dutch display values for recovery mode, reserve level, level source (#5048)

LEVEL_SOURCES = ("fresh", "last_good", "fallback")


def _safety_card(title_key, language):
    entries = [_Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}") for k in sorted(_keys())]
    config = build_dashboard(
        PROFILE, registry_resolver(entries, ENTRY_ID), language=language
    )
    view = next(v for v in config["views"] if v["path"] == "reserve")
    cards = [c for s in view["sections"] for c in s["cards"]]
    return next(c for c in cards if c.get("title") == TITLES[language][title_key])


def _value_out(card_key, language, attrs):
    reserve = f"sensor.reg_{const.SENSOR_EMERGENCY_RESERVE_PERCENT}"
    states = {
        EXPLANATION: {"state": "x", "attrs": attrs},
        reserve: {"state": "0.3", "attrs": {}},
        REASON: {"state": "ok", "attrs": {}},
        PLAN: {"state": "0", "attrs": {}},
    }
    if card_key == "decision":
        content = _plan_section(language=language)[0]["content"]
    else:
        content = _safety_card(card_key, language)["content"]
    return _render(content, states)


@pytest.mark.parametrize("card", ["card_recovery", "card_reserve_floor", "decision"])
@pytest.mark.parametrize("language", ["nl", "en"])
@pytest.mark.parametrize("code", generator._VALUE_CODES)
def test_value_cards_show_localised_level_and_source(card, language, code):
    # AC-1, AC-2, AC-4: every known code is shown as its localised title.
    out = _value_out(card, language, {"reserve_level": code, "level_source": code})
    assert out.count(TITLES[language][f"value_{code}"]) >= 2
    assert f": {code}\n" not in out + "\n"


def test_recovery_card_shows_dutch_mode_level_and_source():
    out = _value_out(
        "card_recovery",
        "nl",
        {"recovery_mode": "elevated_risk", "reserve_level": "winter"},
    )
    assert "Verhoogd risico" in out
    assert "Winter" in out
    normal = _value_out("card_recovery", "nl", {"reserve_level": "normal"})
    assert "Normaal" in normal
    fresh = _value_out("card_recovery", "nl", {"level_source": "fresh"})
    assert "Actueel" in fresh


@pytest.mark.parametrize("card", ["card_recovery", "card_reserve_floor", "decision"])
def test_value_cards_pass_unknown_values_through(card):
    # AC-3
    out = _value_out(card, "en", {"reserve_level": "foo", "level_source": "bar"})
    assert "foo" in out
    assert "bar" in out


@pytest.mark.parametrize("card", ["card_recovery", "decision"])
def test_value_cards_render_none_as_dash(card):
    # AC-3
    out = _value_out(card, "en", {})
    for label in ("plan_label_recovery_mode", "plan_label_reserve_level"):
        assert f"**{TITLES['en'][label]}:** -" in out
    assert f"**{TITLES['en']['plan_label_level_source']}:** -" in out


def test_value_codes_cover_every_source_value_and_have_titles():
    # AC-5
    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        RiskLevel,
    )
    from custom_components.alpha_ems_manager.ems.reserve_model.recovery_mode import (
        RecoveryMode,
    )

    expected = (
        {m.value for m in RecoveryMode}
        | {lvl.name.lower() for lvl in RiskLevel}
        | set(LEVEL_SOURCES)
    )
    assert expected <= set(generator._VALUE_CODES)
    for code in generator._VALUE_CODES:
        for lang in ("nl", "en"):
            assert TITLES[lang].get(f"value_{code}"), (code, lang)


def test_value_display_does_not_change_the_card_state_inputs():
    # AC-6: display only; the template reads attributes and never writes them.
    attrs = {"reserve_level": "winter", "level_source": "fresh"}
    before = dict(attrs)
    _value_out("card_recovery", "nl", attrs)
    assert attrs == before
