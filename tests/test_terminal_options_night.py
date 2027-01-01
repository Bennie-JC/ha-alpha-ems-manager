# ruff: noqa: F811
"""Night comparison for the terminal-outlook options (issue #5570).

Both options are plumbing only and default off: the same synthetic night with
both keys absent and with both stored as False gives the same plan rows,
holds, reserve writes and gate result. The options are read from a real
config entry through ``SourceConfig.from_entry``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    CONF_TERMINAL_DAYTYPE_SHADOW,
    CONF_TERMINAL_OUTLOOK_NET_LOAD,
    DEFAULT_TERMINAL_DAYTYPE_SHADOW,
    DEFAULT_TERMINAL_OUTLOOK_NET_LOAD,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    holds_from_rows,
)

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _plain_rows,
    _step,
    env,
)

pytestmark = requires_solver

BASE = {CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True}


def _cfg(options: dict) -> SourceConfig:
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    return SourceConfig.from_entry(entry)


def test_defaults_are_false_and_flags_follow_the_entry() -> None:
    assert DEFAULT_TERMINAL_OUTLOOK_NET_LOAD is False
    assert DEFAULT_TERMINAL_DAYTYPE_SHADOW is False
    absent = _cfg(dict(BASE))
    assert absent.terminal_outlook_net_load is False
    assert absent.terminal_daytype_shadow is False
    on = _cfg(
        {
            **BASE,
            CONF_TERMINAL_OUTLOOK_NET_LOAD: True,
            CONF_TERMINAL_DAYTYPE_SHADOW: True,
        }
    )
    assert on.terminal_outlook_net_load is True
    assert on.terminal_daytype_shadow is True


async def _night_run(env, options: dict) -> dict:
    coord = env.coord
    cfg = _cfg(options)
    coord.config = replace(
        coord.config,
        terminal_outlook_net_load=cfg.terminal_outlook_net_load,
        terminal_daytype_shadow=cfg.terminal_daytype_shadow,
    )
    coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    coord.holding_benefit = {"benefit_eur": 1.35, "basis": "hold_run"}
    _fresh_writer(env, financial_today=0)
    env.writes.clear()
    await _step(env, START)
    rows = [
        (r["start"], r["action"], r.get("battery_kw"), r.get("reason"))
        for r in sensor_module._lp_series(coord)
    ]
    holds, charges = holds_from_rows(
        _plain_rows(env), START, START + timedelta(hours=12), None, 1.35, 10.0
    )
    return {
        "rows": rows,
        "holds": [h.__dict__ for h in holds],
        "charges": charges,
        "writes": list(env.writes),
        "skips": dict(coord.backup_reserve._real.hold_skips_today),
    }


async def test_night_default_equals_option_absent(env) -> None:
    absent = await _night_run(env, dict(BASE))
    default = await _night_run(
        env,
        {
            **BASE,
            CONF_TERMINAL_OUTLOOK_NET_LOAD: False,
            CONF_TERMINAL_DAYTYPE_SHADOW: False,
        },
    )
    assert absent["writes"], "the night fixture writes the reserve"
    assert any(r[1] == "hold" for r in absent["rows"])
    assert absent["holds"]
    assert absent == default
