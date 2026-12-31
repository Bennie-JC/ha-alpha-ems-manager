"""The 'Energy expectation' card: content, attribute names and dashes (#4522)."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest
from jinja2 import Environment

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.dashboard.titles import TITLES

TOTALS = "sensor.net_import"
COST = "sensor.energy_cost"
SENSOR_PY = Path(const.__file__).with_name("sensor.py")
PROFILE = InstallationProfile(has_pv=True, has_battery=True)


def _resolve(key: str) -> str | None:
    return {
        const.SENSOR_EXPECTED_NET_IMPORT: TOTALS,
        const.SENSOR_EXPECTED_ENERGY_COST: COST,
    }.get(key, f"sensor.{key}")


def _card(language: str = "en") -> dict[str, Any]:
    config = build_dashboard(PROFILE, _resolve, language)
    view = next(v for v in config["views"] if v.get("path") == "expectations")
    cards = view.get("cards") or [
        c for s in view["sections"] for c in s.get("cards", [])
    ]
    return next(
        c
        for c in cards
        if c.get("title") == TITLES[language]["card_energy_expectation"]
    )


def _render(content: str, attrs: dict[tuple[str, str], Any], state: Any = None) -> str:
    env = Environment()
    return env.from_string(content).render(
        state_attr=lambda entity, name: attrs.get((entity, name)),
        states=lambda entity: state if state is not None else "unavailable",
    )


@pytest.mark.parametrize("language", ["en", "nl"])
def test_card_title_in_both_languages(language: str) -> None:
    card = _card(language)
    assert card["type"] == "markdown"
    assert card["title"] == TITLES[language]["card_energy_expectation"]
    assert TITLES["nl"]["card_energy_expectation"] == "Energieverwachting"
    assert TITLES["en"]["card_energy_expectation"] == "Energy expectation"


def test_card_has_seven_quantities_three_periods_and_footer() -> None:
    content = _card()["content"]
    rows = [
        ln for ln in content.splitlines() if ln.startswith("| ") and "---" not in ln
    ]
    assert len(rows) == 1 + 7  # header + 7 quantities
    for p in ("rest_of_today", "tomorrow", "horizon"):
        assert TITLES["en"][f"energy_col_{p}"] in rows[0]
    for q in ("pv", "house", "charge", "discharge", "import", "export", "cost"):
        assert any(TITLES["en"][f"energy_row_{q}"] in r for r in rows)
    for attr in ("horizon_start", "horizon_end", "prices_estimated_from"):
        assert f"state_attr('{TOTALS}', '{attr}')" in content


def test_card_renders_values() -> None:
    quantities = ("pv", "house", "charge", "discharge", "import", "export")
    pt = {
        p: {q: 1.25 + i for i, q in enumerate(quantities)}
        for p in ("rest_of_today", "tomorrow", "horizon")
    }
    attrs = {
        (TOTALS, "plan_totals"): pt,
        (TOTALS, "horizon_start"): "2026-12-27T10:00:00+01:00",
        (TOTALS, "horizon_end"): "2026-12-29T10:00:00+01:00",
        (TOTALS, "prices_estimated_from"): "2026-12-28T00:00:00+01:00",
        (COST, "tomorrow_eur"): 2.34,
        (COST, "horizon_eur"): 5.67,
    }
    out = _render(_card()["content"], attrs, state="1.5")
    assert "| PV (kWh) | 1.2 | 1.2 | 1.2 |" in out
    assert "| Net export (kWh) | 6.2 | 6.2 | 6.2 |" in out
    assert "| Cost (EUR) | 1.5 | 2.3 | 5.7 |" in out
    assert "2026-12-29T10:00:00+01:00" in out
    assert "2026-12-28T00:00:00+01:00" in out


def test_unavailable_sensors_render_dashes() -> None:
    out = _render(_card()["content"], {})
    rows = [ln for ln in out.splitlines() if ln.startswith("| ") and "---" not in ln]
    assert len(rows) == 8
    for row in rows[1:]:
        assert row.endswith("| - | - | - |"), row
    assert "-" in out.splitlines()[-1]
    assert "None" not in out


def _description_attributes() -> set[str]:
    """Attribute names the plan-totals and energy-cost attribute builders set."""
    tree = ast.parse(SENSOR_PY.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in (
            "_plan_totals_attributes",
            "_energy_cost_attributes",
        ):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Dict):
                    names.update(
                        k.value
                        for k in sub.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    )
    return names


def test_template_attributes_are_exposed_by_the_sensors() -> None:
    content = _card()["content"]
    used = re.findall(r"state_attr\('([^']+)', '([^']+)'\)", content)
    assert used
    exposed = _description_attributes()
    # Both sensors are mapped to their attribute builder in sensor.py.
    source = SENSOR_PY.read_text()
    assert "SENSOR_EXPECTED_NET_IMPORT: _plan_totals_attributes" in source
    assert "SENSOR_EXPECTED_ENERGY_COST: _energy_cost_attributes" in source
    for entity, attr in used:
        assert entity in (TOTALS, COST)
        assert attr in exposed, attr
    assert {a for e, a in used if e == TOTALS} >= {
        "plan_totals",
        "horizon_start",
        "horizon_end",
        "prices_estimated_from",
    }
    assert {a for e, a in used if e == COST} == {"tomorrow_eur", "horizon_eur"}


def test_card_total_never_sums_the_ev_or_airco_history_lines() -> None:
    """AC-4: the EV/airco history sensors are separate lines, not part of a total.

    The card reads only the totals and cost sensors; giving the per-role history
    sensors large values must not move any rendered total, and summing them
    into the house line would change the output.
    """
    content = _card()["content"]
    history = {
        f"sensor.{key}": "7.0"
        for key in (
            const.SENSOR_EXPECTED_EV_TODAY,
            const.SENSOR_EXPECTED_EV_TOMORROW,
            const.SENSOR_EXPECTED_AIRCO_TODAY,
            const.SENSOR_EXPECTED_AIRCO_TOMORROW,
        )
    }
    for entity in history:
        assert entity not in content
    quantities = ("pv", "house", "charge", "discharge", "import", "export")
    pt = {
        p: {q: 1.25 + i for i, q in enumerate(quantities)}
        for p in ("rest_of_today", "tomorrow", "horizon")
    }
    attrs = {(TOTALS, "plan_totals"): pt, (COST, "tomorrow_eur"): 1.0}

    def render(extra: dict[str, str]) -> str:
        return (
            Environment()
            .from_string(content)
            .render(
                state_attr=lambda entity, name: attrs.get((entity, name)),
                states=lambda entity: extra.get(entity, "1.5"),
            )
        )

    plain = render({})
    assert render(history) == plain
    assert "| House (kWh) | 2.2 | 2.2 | 2.2 |" in plain
