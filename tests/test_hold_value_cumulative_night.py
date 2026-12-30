# ruff: noqa: F811
"""Night fixture: option ``hold_value_cumulative`` absent vs default (#5024).

A synthetic night (a hold window over cheap quarters before a dear one) is run
through the real coordinator twice: once with the option missing from the
entry options and once with it stored as its default (False). Both runs must
give identical battery charge/discharge/hold rows, identical ``holds_from_rows``
output and identical backup-reserve writes.

This fixture does NOT contain the 22:45 contradiction shape (worthy False while
the write gate lets the write through): that shape is covered by
``test_hold_value_cumulative_coordinator.py::test_contradiction_22_45_shape``
and the option-on write-gate tests in the same file.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_HOLD_VALUE_CUMULATIVE,
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DEFAULT_HOLD_VALUE_CUMULATIVE,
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
    assert DEFAULT_HOLD_VALUE_CUMULATIVE is False
    if (
        CONF_HOLD_VALUE_CUMULATIVE not in options
        or not options[CONF_HOLD_VALUE_CUMULATIVE]
    ):
        assert cfg.hold_value_cumulative is False
    # Keep the fixture's own overrides, take only the option from the entry.
    return replace(base, hold_value_cumulative=cfg.hold_value_cumulative)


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
        env, {**base_options, CONF_HOLD_VALUE_CUMULATIVE: DEFAULT_HOLD_VALUE_CUMULATIVE}
    )
    assert absent["writes"], "the night fixture writes the reserve"
    assert any(r[1] == "hold" for r in absent["rows"])
    assert absent["record"] is None
    assert absent["holds"]
    assert absent == default


async def test_night_recording_does_not_change_executed_holds(env, monkeypatch) -> None:
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
    from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
        HoldGateComparisonStore,
    )

    base_options = {CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True}
    on = {**base_options, CONF_HOLD_VALUE_CUMULATIVE: True}

    def _fresh_store():
        store = HoldGateComparisonStore.__new__(HoldGateComparisonStore)
        store._store = SimpleNamespace(async_delay_save=lambda *_a, **_k: None)
        store.days = {}
        return store

    env.coord.hold_gate_comparison_store = recorded_store = _fresh_store()
    recorded = await _night_run(env, on)
    assert recorded_store.days, "the recording ran"
    with monkeypatch.context() as m:
        m.setattr(
            AlphaEmsCoordinator, "_record_hold_gate_decision", lambda *a, **k: None
        )
        env.coord.hold_gate_comparison_store = silent_store = _fresh_store()
        silent = await _night_run(env, on)
    assert silent_store.days == {}
    assert recorded["writes"] and recorded == silent
