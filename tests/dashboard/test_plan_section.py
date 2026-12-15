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


def _plan_section(absent=()):
    entries = [
        _Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}")
        for k in sorted(_keys())
        if k not in absent
    ]
    config = build_dashboard(PROFILE, registry_resolver(entries, ENTRY_ID))
    views = [v for v in config["views"] if v["path"] == "plan"]
    if not views:
        return []
    return [c for section in views[0]["sections"] for c in section["cards"]]


def _all_text(obj):
    return json.dumps(obj)


def test_plan_section_has_the_four_cards():
    cards = _plan_section()
    assert [c["type"] for c in cards] == [
        "markdown",
        "markdown",
        "conditional",
        "entities",
    ]
    assert cards[3]["entities"] == [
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
    assert len(cards) == 3
    assert EXPLANATION not in _all_text(cards)


def test_plan_series_absent_drops_the_upcoming_card():
    cards = _plan_section(absent={const.SENSOR_LP_PLAN_SERIES})
    assert PLAN not in _all_text(cards)
    assert len(cards) == 3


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
    blocked = _plan_section()[2]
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

    attrs = set(re.findall(r"state_attr\('[^']+', '(\w+)'\)", template))
    assert attrs == set(generator.EXPLANATION_ATTRS)


def _render(template, entity_states):
    env = Environment()
    env.globals["states"] = lambda e: entity_states[e]["state"]
    env.globals["state_attr"] = lambda e, a: entity_states[e]["attrs"].get(a)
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
    assert "Export, 1.00 kWh, 0.300 EUR/kWh" in lines[2]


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
    assert ("Reserve:** 30 %" in out) == (reserve is not None)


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
    }
    out = _render(_plan_section()[0]["content"], states)
    assert "Charging now" in out
    assert ("0.46 EUR" in out) == (benefit is not None)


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
        },
    )
    assert TITLES["en"]["plan_label_decision_reason"] in out
    assert "tariff_ok" in out
