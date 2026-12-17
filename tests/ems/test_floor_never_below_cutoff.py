"""Guard: no minimum-SoC consumer may sit below the read-back inverter cutoff."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_mod
from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.battery import static_reserve
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONTROL_CUTOFF_MIN_PERCENT,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    physical_floor,
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.ems.reserve_model import (
    EmergencyState,
    build_reserve_snapshot,
)
from custom_components.alpha_ems_manager.ems_runtime import (
    manual_floor,
    outage_shadow,
    shadow,
)
from custom_components.alpha_ems_manager.ems_runtime.manual_floor import (
    manual_floor_percent,
)

# (reserve option on, emergency state, level target in percent)
STATES = {
    "off": (False, EmergencyState.OFF, None),
    "on_not_raised": (True, EmergencyState.ON_NOT_RAISED, None),
    "on_raised": (True, EmergencyState.ON_RAISED, 60.0),
}
CUTOFFS = [12.0, 30.0, None]
OPTIONS = [5.0, 50.0]


def _bound(cutoff: float | None) -> float:
    return float(CONTROL_CUTOFF_MIN_PERCENT) if cutoff is None else cutoff


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("cutoff", CUTOFFS)
@pytest.mark.parametrize("option", OPTIONS)
def test_no_floor_consumer_is_below_the_cutoff(monkeypatch, state, cutoff, option):
    enabled, emergency, level = STATES[state]
    options = {CONF_EMERGENCY_RESERVE_ENABLED: enabled}
    bound = _bound(cutoff)
    floors: dict[str, float | None] = {}

    floors["physical_floor"] = physical_floor(option, options, cutoff).percent
    # The bridge, the runner, the plan reserve and diagnostics share this value.
    percent = physical_floor_percent(option, options, cutoff)
    floors["physical_floor_percent"] = percent
    reserve = static_reserve(percent)
    floors["plan_configured"] = reserve.configured_min_soc_percent
    floors["plan_effective"] = reserve.effective_min_soc_percent

    snapshot = build_reserve_snapshot(
        manual_min_percent=option,
        emergency_state=emergency,
        level_target_percent=level,
        protection_floor_percent=percent if enabled else None,
        outage_confirmed=True,
    )
    floors["snapshot_physical"] = snapshot.physical.floor_percent
    floors["snapshot_outage"] = snapshot.outage.floor_percent
    if enabled:
        floors["snapshot_active"] = snapshot.active_floor_percent
        floors["snapshot_write"] = snapshot.rounded_write_floor_percent

    monkeypatch.setattr(
        manual_floor, "read_discharge_cutoff_percent", lambda hass: cutoff
    )
    coord = SimpleNamespace(
        config=SimpleNamespace(battery_min_soc_percent=option),
        entry=SimpleNamespace(data={}, options=options),
        hass=object(),
    )
    floors["manual_floor"] = manual_floor_percent(coord)

    for name, value in floors.items():
        if name.startswith("snapshot_") and not enabled:
            continue  # off: the cutoff reaches the snapshot as manual minimum
        assert value is not None, name
        assert value >= bound, (name, value, bound)


@pytest.mark.parametrize("cutoff", [12.0, 30.0])
def test_reserve_on_floor_ignores_the_manual_option(cutoff):
    on = {CONF_EMERGENCY_RESERVE_ENABLED: True}
    assert physical_floor_percent(5.0, on, cutoff) == cutoff
    assert physical_floor_percent(50.0, on, cutoff) == cutoff
    assert physical_floor(5.0, on, cutoff).confirmed is True
    assert physical_floor(5.0, on, None).confirmed is False


# --- Call sites: each consumer driven through its real entry point ----------


class _States:
    """Just enough of ``hass.states`` for the read-only cutoff reader."""

    def __init__(self, cutoff: float | None) -> None:
        self.cutoff = cutoff

    def get(self, entity_id: str):
        if self.cutoff is None or entity_id != NUMBER_DISCHARGE_CUTOFF_SOC:
            return None
        return SimpleNamespace(
            state=str(self.cutoff), attributes={"unit_of_measurement": "%"}
        )


def _hass(cutoff: float | None) -> SimpleNamespace:
    return SimpleNamespace(states=_States(cutoff))


def _at_least(value: float, option: float, cutoff: float | None) -> None:
    assert value >= max(option, _bound(cutoff))


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("cutoff", CUTOFFS)
@pytest.mark.parametrize("option", OPTIONS)
def test_bridge_and_runner_lp_floor(state, cutoff, option):
    from tests.test_ems_shadow_runner import CONFIG_FIELDS, NOW, _view

    enabled, _, _ = STATES[state]
    options = {CONF_EMERGENCY_RESERVE_ENABLED: enabled}
    entry = SimpleNamespace(data={}, options=options)
    config = SimpleNamespace(**{**CONFIG_FIELDS, "battery_min_soc_percent": option})
    coord = SimpleNamespace(config=config, entry=entry, hass=_hass(cutoff))

    via_bridge = ems_bridge.snapshot_from_coordinator(
        coord, datetime(2027, 1, 5, tzinfo=UTC)
    ).battery_min_soc_percent
    via_runner = ems_runner.snapshot_from_refresh(
        coord, NOW, _view()
    ).battery_min_soc_percent
    expected = physical_floor_percent(option, options, cutoff)
    assert via_bridge == via_runner == expected
    # The same rule on both paths: the known cutoff is the lower bound. With
    # the reserve off an unreadable cutoff leaves the raw option.
    floor = via_bridge
    # Reserve on: the manual option is ignored, only the cutoff bounds it.
    assert floor >= (option if not enabled else _bound(cutoff))
    if cutoff is not None:
        assert floor >= cutoff


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("cutoff", CUTOFFS)
@pytest.mark.parametrize("option", OPTIONS)
def test_battery_plan_call_site(monkeypatch, state, cutoff, option):
    from tests.test_coordinator_outage_state import OPTIONS as BASE
    from tests.test_coordinator_outage_state import _coordinator
    from tests.test_coordinator_outage_state import _States as S

    enabled, _, level = STATES[state]
    options = {**BASE, CONF_EMERGENCY_RESERVE_ENABLED: enabled}
    coordinator = _coordinator(options, S())
    coordinator.hass = _hass(cutoff)
    coordinator.config = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=option,
    )
    coordinator.emergency_reserve = SimpleNamespace(
        enabled=enabled, current_reserve_frac=(level or 0.0) / 100.0
    )
    coordinator._read_soc_percent = lambda: 50.0
    coordinator._canonical_battery_power_w = lambda: 0.0
    captured: dict = {}
    monkeypatch.setattr(coordinator_mod, "build_plan", lambda **kw: captured.update(kw))
    monkeypatch.setattr(
        coordinator_mod,
        "resolve_coordinator_efficiency",
        lambda c: SimpleNamespace(value_pct=90),
    )
    monkeypatch.setattr(coordinator_mod, "load_forecast_from", lambda *a, **k: None)
    coordinator._build_battery_plan(
        today=datetime(2027, 1, 1, tzinfo=UTC).date(),
        elapsed=0,
        baseline_today=None,
        tomorrow=None,
        tz_key="UTC",
    )
    configured = captured["configured_min_soc_percent"]
    _at_least(configured, option if not enabled else 0.0, cutoff)
    _at_least(captured["discharge_floor_percent"], 0.0, cutoff)
    # The plan reserve takes the value as both its configured and effective
    # minimum (battery.static_reserve).
    reserve = static_reserve(configured)
    _at_least(reserve.configured_min_soc_percent, 0.0, cutoff)
    _at_least(reserve.effective_min_soc_percent, 0.0, cutoff)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("cutoff", CUTOFFS)
def test_shadow_and_outage_shadow_call_sites(state, cutoff):
    from tests.test_ems_shadow_runner import CONFIG_FIELDS

    enabled, _, _ = STATES[state]
    option = 8.0
    capacity = 10.0
    coord = SimpleNamespace(
        config=SimpleNamespace(
            **{
                **CONFIG_FIELDS,
                "battery_min_soc_percent": option,
                "battery_capacity_kwh": capacity,
            }
        ),
        entry=SimpleNamespace(
            data={}, options={CONF_EMERGENCY_RESERVE_ENABLED: enabled}
        ),
        hass=_hass(cutoff),
        battery_plan=None,
        _read_soc_percent=lambda: 100.0,
    )
    expected = (_bound(cutoff) if enabled else max(option, _bound(cutoff))) / 100.0
    # No battery plan yet: the write floor falls back to the corrected floor.
    assert shadow._write_floor_kwh(coord) == pytest.approx(expected * capacity)
    # The outage-shadow budget starts from full: usable = (1 - floor) * capacity.
    decision = outage_shadow.evaluate(
        coord,
        datetime(2027, 1, 5, tzinfo=UTC),
        outage_shadow.OutageShadow(machine=outage_shadow.OutageStateMachine()),
    )
    assert decision.budget is not None
    assert decision.budget.battery_kwh == pytest.approx((1.0 - expected) * capacity)


# --- Source scan: the dispatch-range bound must not turn into a floor -------

PACKAGE = Path(ems_bridge.__file__).parent

#: Every file that may reference CONTROL_CUTOFF_MIN_PERCENT, with its reason.
#: It is the lower bound of the dispatch helper's range (4), never a floor.
ALLOWED_CUTOFF_MIN_REFERENCES = {
    "const.py": "definition",
    "ems/reserve_model/rounding.py": "helper-range clamp of the device cutoff",
    "ems/reserve_model/snapshot.py": "minimum of the protection floor, always "
    "combined with the read-back cutoff",
    "ems/emergency_reserve/runtime.py": "device clamp and minimum of the "
    "reserve-ON protection floor, combined with the cutoff",
    "ems/execution/capability.py": "capability range of the dispatch helper",
    "alphaess_device.py": "dispatch-range checks",
    "safety.py": "dispatch-range check",
    "coordinator.py": "dispatch-range checks (plan and reserve floor applicable)",
}


def test_only_allow_listed_files_reference_the_dispatch_range_minimum():
    found = set()
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                (isinstance(node, ast.Name) and node.id == "CONTROL_CUTOFF_MIN_PERCENT")
                or (
                    isinstance(node, ast.Attribute)
                    and node.attr == "CONTROL_CUTOFF_MIN_PERCENT"
                )
                or (
                    isinstance(node, ast.alias)
                    and node.name == "CONTROL_CUTOFF_MIN_PERCENT"
                )
            ):
                found.add(path.relative_to(PACKAGE).as_posix())
    allowed = set(ALLOWED_CUTOFF_MIN_REFERENCES)
    assert found == allowed, (
        "CONTROL_CUTOFF_MIN_PERCENT is a dispatch-range bound, not a floor; a "
        "floor must come from physical_floor_percent (max of the minimum and "
        "the read-back cutoff). Add a file to ALLOWED_CUTOFF_MIN_REFERENCES "
        f"only with a reason. Unexpected: {sorted(found - allowed)}, "
        f"gone: {sorted(allowed - found)}"
    )
