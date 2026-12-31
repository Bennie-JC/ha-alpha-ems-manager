# ruff: noqa: F811
"""Night fixture: option ``financial_hold_hysteresis`` absent vs default (#5369).

A synthetic night (a hold window over cheap quarters before a dear one) is run
through the real coordinator twice: once with the option missing from the
entry options and once with it stored as its default (True). Nothing reads the
option for behaviour yet, so both runs must give identical battery
charge/discharge/hold rows, identical ``holds_from_rows`` output and
identical backup-reserve writes.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_FINANCIAL_HOLD_HYSTERESIS,
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DEFAULT_FINANCIAL_HOLD_HYSTERESIS,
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


def _config_for(options: dict, base):
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    cfg = SourceConfig.from_entry(entry)
    assert DEFAULT_FINANCIAL_HOLD_HYSTERESIS is True
    if CONF_FINANCIAL_HOLD_HYSTERESIS not in options:
        assert cfg.financial_hold_hysteresis is True
    # Keep the fixture's own overrides, take only the option from the entry.
    return replace(base, financial_hold_hysteresis=cfg.financial_hold_hysteresis)


async def _night_run(env, options: dict) -> dict:
    coord = env.coord
    coord.config = _config_for(options, coord.config)
    # A worthy hold (plan benefit above both thresholds): no display record.
    coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    coord.holding_benefit = {"benefit_eur": 1.35, "basis": "hold_run"}
    _fresh_writer(env, financial_today=0)
    env.writes.clear()
    await _step(env, START)
    rows = [
        (r["start"], r["action"], r.get("battery_kw"), r.get("reason"))
        for r in sensor_module._lp_series(coord)
    ]
    plain = _plain_rows(env)
    holds, charges = holds_from_rows(
        plain, START, START + timedelta(hours=12), None, 1.35, 10.0
    )
    return {
        "rows": rows,
        "holds": [h.__dict__ for h in holds],
        "charges": charges,
        "writes": list(env.writes),
        "record": coord.hold_not_executed_record,
        "skips": dict(coord.backup_reserve._real.hold_skips_today),
        "gate": coord.backup_reserve.would_be_worthy_observation["worthy"],
    }


async def test_night_default_equals_option_absent(env) -> None:
    base_options = {CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True}
    absent = await _night_run(env, dict(base_options))
    default = await _night_run(
        env,
        {
            **base_options,
            CONF_FINANCIAL_HOLD_HYSTERESIS: DEFAULT_FINANCIAL_HOLD_HYSTERESIS,
        },
    )
    assert absent["writes"], "the night fixture writes the reserve"
    assert any(r[1] == "hold" for r in absent["rows"])
    assert absent["record"] is None
    assert absent["holds"]
    assert absent == default


def test_exit_threshold_is_below_the_entry_threshold() -> None:
    from custom_components.alpha_ems_manager.backup_reserve import (
        FINANCIAL_LAST_SLOT_EXIT_BENEFIT_EUR,
        FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR,
    )

    assert FINANCIAL_LAST_SLOT_EXIT_BENEFIT_EUR == 0.05
    assert FINANCIAL_LAST_SLOT_EXIT_BENEFIT_EUR < FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR


def test_absent_option_reads_true() -> None:
    cfg = SourceConfig.from_entry(MockConfigEntry(domain=DOMAIN, data={}, options={}))
    assert cfg.financial_hold_hysteresis is True


async def test_night_option_off_equals_old_rule(env) -> None:
    """Option off: decisions, plan rows and writes equal the old rule.

    The old rule is the code path with the option off; the fixture is a worthy
    night, where the rule must give the same result as the default (on).
    """
    base_options = {CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True}
    off = await _night_run(env, {**base_options, CONF_FINANCIAL_HOLD_HYSTERESIS: False})
    assert env.coord._hold_worthy_latch is None
    on = await _night_run(env, dict(base_options))
    assert off["writes"], "the night fixture writes the reserve"
    assert off == on
