"""Every generated card validates against the required keys of its type."""

from __future__ import annotations

from typing import Any

import homeassistant.const as ha_const

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION
from tests.fixtures.dashboard_card_schema import (
    CARD_SCHEMA,
    CONDITION_ALLOWED_KEYS,
    CONDITION_NUMERIC_KEYS,
    CONDITION_STATE_KEYS,
    FRONTEND_VERSION,
    LAYOUT_TYPES,
    PERIOD_CALENDAR_VALUES,
)

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_boiler_plan=True,
    has_outage_management=True,
)


def _walk(node: Any):
    """Yield every dict with a ``type`` key, recursing through all containers."""
    if isinstance(node, dict):
        if "type" in node:
            yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _build(profile):
    """Build with a resolver that finds every key (as a full registry would)."""
    return build_dashboard(profile, lambda key: f"sensor.reg_{key}")


def _validate_conditions(conditions: Any) -> list[str]:
    if conditions is None:
        return []  # a missing key is reported by the required-keys check
    if not isinstance(conditions, list) or not conditions:
        return ["conditional: conditions must be a non-empty list"]
    errors: list[str] = []
    for cond in conditions:
        if not isinstance(cond, dict):
            errors.append(f"conditional: invalid condition {cond!r}")
            continue
        if cond.get("condition") in ("or", "and"):
            # Nested group (HA): only "condition" and a non-empty "conditions".
            extra = set(cond) - {"condition", "conditions"}
            errors.extend(
                f"conditional: unknown condition key {key!r}" for key in sorted(extra)
            )
            errors.extend(_validate_conditions(cond.get("conditions")))
            continue
        kind = cond.get("condition", "state")
        if kind not in ("state", "numeric_state"):
            errors.append(f"conditional: unsupported condition {cond!r}")
        if "entity" not in cond:
            errors.append("conditional: condition missing 'entity'")
        if kind == "numeric_state":
            if not CONDITION_NUMERIC_KEYS & cond.keys():
                errors.append("conditional: condition needs 'above' or 'below'")
        elif not CONDITION_STATE_KEYS & cond.keys():
            errors.append("conditional: condition needs 'state' or 'state_not'")
        for key in cond:
            if key not in CONDITION_ALLOWED_KEYS:
                errors.append(f"conditional: unknown condition key {key!r}")
    return errors


def validate(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for card in _walk(config):
        ctype = card["type"]
        if ctype in LAYOUT_TYPES:
            continue
        schema = CARD_SCHEMA.get(ctype)
        if schema is None:
            errors.append(f"unknown card type {ctype!r}")
            continue
        for key in schema["required"]:
            if key not in card:
                errors.append(f"{ctype}: missing {key!r}")
        for key, allowed in schema["enums"].items():
            values = card.get(key)
            for value in values if isinstance(values, list) else [values]:
                if key in card and value not in allowed:
                    errors.append(f"{ctype}: {key}={value!r} not in {sorted(allowed)}")
        allowed_keys = schema.get("allowed_keys")
        if allowed_keys is not None:
            for key in card:
                if key not in allowed_keys:
                    errors.append(f"{ctype}: unknown key {key!r}")
        if ctype == "conditional":
            errors.extend(_validate_conditions(card.get("conditions")))
        period = card.get("period")
        if ctype in ("statistic", "statistics-graph") and "period" in card:
            ok = (
                isinstance(period, dict)
                and isinstance(period.get("calendar"), dict)
                and period["calendar"].get("period") in PERIOD_CALENDAR_VALUES
            )
            if not ok:
                errors.append(f"{ctype}: invalid period {period!r}")
    return errors


def test_full_profile_validates():
    # The generated dashboard no longer emits statistic cards (#5620); the
    # statistic period rules are covered by the synthetic cards below.
    assert validate(_build(FULL)) == []


def test_every_profile_validates():
    for flags in range(32):
        profile = InstallationProfile(
            has_pv=bool(flags & 1),
            has_battery=bool(flags & 2),
            has_ev=bool(flags & 4),
            has_heating_cooling=bool(flags & 8),
            has_boiler=bool(flags & 16),
            has_boiler_plan=bool(flags & 16),
        )
        assert validate(_build(profile)) == []


def test_statistic_without_period_fails():
    config = {
        "type": "sections",
        "sections": [
            {
                "type": "grid",
                "cards": [{"type": "statistic", "entity": "sensor.x"}],
            }
        ],
    }
    assert "statistic: missing 'period'" in validate(config)


def test_statistics_graph_without_period_fails():
    config = {
        "type": "sections",
        "sections": [
            {
                "type": "grid",
                "cards": [
                    {
                        "type": "statistics-graph",
                        "entities": ["sensor.x"],
                        "stat_types": ["mean"],
                    }
                ],
            }
        ],
    }
    assert "statistics-graph: missing 'period'" in validate(config)


def test_unknown_card_type_fails():
    config = {
        "type": "sections",
        "sections": [{"type": "grid", "cards": [{"type": "nope"}]}],
    }
    assert validate(config) == ["unknown card type 'nope'"]


def test_bad_enum_and_nested_stack_card_fail():
    config = {
        "type": "vertical-stack",
        "cards": [
            {
                "type": "statistic",
                "entity": "sensor.x",
                "period": {"calendar": {"period": "day"}},
                "stat_type": "bogus",
            }
        ],
    }
    assert any("stat_type" in e for e in validate(config))


_COND = {"condition": "state", "entity": "sensor.x", "state": "on"}
_INNER = {"type": "markdown", "content": "hi"}


def test_valid_conditional_passes():
    assert (
        validate({"type": "conditional", "conditions": [_COND], "card": _INNER}) == []
    )
    legacy = {"entity": "sensor.x", "state_not": "off"}
    assert (
        validate({"type": "conditional", "conditions": [legacy], "card": _INNER}) == []
    )


def test_conditional_without_card_fails():
    config = {"type": "conditional", "conditions": [_COND]}
    assert validate(config) == ["conditional: missing 'card'"]


def test_conditional_without_conditions_fails():
    config = {"type": "conditional", "card": _INNER}
    assert validate(config) == ["conditional: missing 'conditions'"]


def test_conditional_unknown_key_and_bad_condition_fail():
    config = {"type": "conditional", "conditions": [_COND], "card": _INNER, "x": 1}
    assert "conditional: unknown key 'x'" in validate(config)
    bad = {
        "type": "conditional",
        "conditions": [{"entity": "sensor.x"}],
        "card": _INNER,
    }
    assert any("state" in e for e in validate(bad))


def test_conditional_nested_card_is_validated():
    config = {
        "type": "conditional",
        "conditions": [_COND],
        "card": {"type": "markdown"},
    }
    assert validate(config) == ["markdown: missing 'content'"]


def test_condition_key_sets_are_consistent():
    assert CONDITION_STATE_KEYS <= CONDITION_ALLOWED_KEYS


def test_release_check_version_matches_installed_homeassistant():
    assert ha_const.__version__ == RELEASE_CHECK_HA_VERSION
    assert FRONTEND_VERSION == RELEASE_CHECK_HA_VERSION


def test_scripts_dashboard_e2e_is_importable():
    import scripts.dashboard_e2e as pkg

    assert pkg.RELEASE_CHECK_HA_VERSION


# --- Reserve lines show the inverter read-back (#5062) -----------------------

import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from jinja2 import Environment  # noqa: E402

from custom_components.alpha_ems_manager import const  # noqa: E402
from custom_components.alpha_ems_manager.dashboard.titles import TITLES  # noqa: E402

_EXPLANATION = f"sensor.reg_{const.SENSOR_NG_DECISION_EXPLANATION}"
_PLAN = f"sensor.reg_{const.SENSOR_LP_PLAN_SERIES}"
_EMERGENCY = f"sensor.reg_{const.SENSOR_EMERGENCY_RESERVE_PERCENT}"
_BATTERY = InstallationProfile(has_pv=True, has_battery=True)
_REPO = Path(__file__).resolve().parents[1]


def _render(template: str, states: dict[str, dict[str, Any]]) -> str:
    env = Environment()
    env.globals["states"] = lambda e: states[e]["state"]
    env.globals["state_attr"] = lambda e, a: states[e]["attrs"].get(a)
    env.globals["as_timestamp"] = lambda v: v
    env.globals["now"] = lambda: 0
    env.filters["timestamp_custom"] = lambda v, fmt="": f"t{int(v)}"
    return env.from_string(template).render()


def _card(config, title: str) -> str:
    return next(
        c["content"]
        for c in _walk(config)
        if c.get("type") == "markdown" and c.get("title") == title
    )


def _upcoming(language="en"):
    config = build_dashboard(
        _BATTERY, lambda key: f"sensor.reg_{key}", language=language
    )
    return _card(config, TITLES[language]["card_plan_upcoming"])


def _floor(language="en"):
    config = build_dashboard(
        _BATTERY, lambda key: f"sensor.reg_{key}", language=language
    )
    return _card(config, TITLES[language]["card_reserve_floor"])


def _plan_states(readback, reserve_pct=40.0):
    quarter = {
        "start": 32503680000,
        "action": "charge",
        "battery_kw": 1.0,
        "import_kw": 1.0,
        "import_price": 0.25,
        "export_price": 0.3,
        "soc_pct": 50.0,
    }
    return {
        _PLAN: {
            "state": "1",
            "attrs": {
                "quarters": [quarter],
                "step_minutes": 15,
                "reserve_pct": reserve_pct,
            },
        },
        _EXPLANATION: {"state": "x", "attrs": {"reserve_readback_pct": readback}},
    }


def test_ac1_reserve_line_shows_the_inverter_readback():
    out = _render(_upcoming(), _plan_states(45.0))
    assert "**Reserve (inverter):** 45 %" in out
    out_nl = _render(_upcoming("nl"), _plan_states(45.0))
    assert "**Reserve (omvormer):** 45 %" in out_nl


@pytest.mark.parametrize("readback", [None, "unknown", ""])
def test_ac2_no_reserve_line_without_a_readback(readback):
    out = _render(_upcoming(), _plan_states(readback))
    assert "Reserve (inverter)" not in out
    assert ":** 0 %" not in out
    assert "None" not in out


def test_ac4_plan_series_reserve_only_under_the_plan_floor_label():
    out = _render(_upcoming(), _plan_states(45.0, reserve_pct=40.0))
    assert "**Plan floor:** 40 %" in out
    assert "**Reserve (inverter):** 45 %" in out
    assert out.count("40 %") == 1
    out_nl = _render(_upcoming("nl"), _plan_states(None, reserve_pct=40.0))
    assert "**Planondergrens:** 40 %" in out_nl
    assert "Reserve:**" not in out and "Reserve:**" not in out_nl


def test_upcoming_card_without_explanation_entity_has_no_readback_line():
    def resolve(key):
        return (
            None if key == const.SENSOR_NG_DECISION_EXPLANATION else f"sensor.reg_{key}"
        )

    config = build_dashboard(_BATTERY, resolve)
    content = _card(config, TITLES["en"]["card_plan_upcoming"])
    assert "reserve_readback_pct" not in content
    states = _plan_states(45.0)
    del states[_EXPLANATION]
    out = _render(content, states)
    assert "Reserve (inverter)" not in out
    assert "**Plan floor:** 40 %" in out


@pytest.mark.parametrize(
    ("emergency_state", "emergency_line"),
    [
        ("unavailable", False),  # emergency reserve off
        ("40", True),  # on, not raised
        ("60", True),  # on, raised
    ],
)
@pytest.mark.parametrize("language", ["en", "nl"])
def test_ac5_floor_card_lists_readback_emergency_and_write_floor(
    emergency_state, emergency_line, language
):
    labels = TITLES[language]
    states = {
        _EXPLANATION: {
            "state": "x",
            "attrs": {
                "reserve_level": "normal",
                "level_source": "user_minimum",
                "reserve_readback_pct": 45.0,
                "write_floor_pct": 41.0,
            },
        },
        _EMERGENCY: {"state": emergency_state, "attrs": {}},
    }
    out = _render(_floor(language), states)
    assert f"**{labels['plan_label_reserve_readback']}:** 45 %" in out
    assert f"**{labels['plan_label_write_floor']}:** 41 %" in out
    label = labels["plan_label_reserve_emergency"]
    if emergency_line:
        assert f"**{label}:** {emergency_state} %" in out
    else:
        assert label not in out


def test_floor_card_hides_unknown_values_instead_of_showing_them():
    states = {
        _EXPLANATION: {
            "state": "x",
            "attrs": {"reserve_level": "normal", "level_source": "s"},
        },
        _EMERGENCY: {"state": "unknown", "attrs": {}},
    }
    out = _render(_floor(), states)
    for key in ("reserve_readback", "reserve_emergency", "write_floor"):
        assert TITLES["en"][f"plan_label_{key}"] not in out
    assert "None" not in out
    assert "**Reserve level:** Normal" in out


def test_floor_card_without_emergency_entity_has_no_emergency_line():
    def resolve(key):
        return (
            None
            if key == const.SENSOR_EMERGENCY_RESERVE_PERCENT
            else f"sensor.reg_{key}"
        )

    config = build_dashboard(_BATTERY, resolve)
    content = _card(config, TITLES["en"]["card_reserve_floor"])
    states = {
        _EXPLANATION: {
            "state": "x",
            "attrs": {"reserve_level": "normal", "reserve_readback_pct": 45.0},
        }
    }
    out = _render(content, states)
    assert "**Reserve (inverter):** 45 %" in out
    assert "Emergency reserve" not in out


def test_ac3_dispatch_soc_is_never_in_the_dashboard_or_shipped_cards():
    for profile in (FULL, _BATTERY):
        for language in ("en", "nl"):
            config = build_dashboard(
                profile, lambda key: f"sensor.reg_{key}", language=language
            )
            assert "dispatch_soc" not in repr(config)
    shipped = sorted((_REPO / "docs" / "dashboards").glob("*.y*ml"))
    assert shipped
    for path in shipped:
        assert "dispatch_soc" not in path.read_text(encoding="utf-8"), path
    tracked = subprocess.run(
        ["git", "ls-files", "*.yaml", "*.yml"],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    for name in tracked:
        if "dashboard" in name or "card" in name:
            assert "dispatch_soc" not in (_REPO / name).read_text(encoding="utf-8")
