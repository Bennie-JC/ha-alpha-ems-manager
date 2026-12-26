"""Collect the health-check inputs, run the checks and publish the result.

The collector only reads state the coordinator already holds (the entity
registry-free ``hass.states`` of the selected source sensors and the tariff
registry state). It makes no ``read_snapshot`` call, writes nothing to the
device and starts no timer: the callers are the setup hook and the hourly
quarter-boundary tick.

Sensors carry their observed unit and the units expected for their role. Solar
power and house load also carry an expected sign (+1: both are magnitudes) and
a window of recent samples in W, so a swapped sign shows up. Battery power and
grid power depend on the installation's sign convention and get no expected
sign. The window gets one sample per ``collect_inputs`` call, i.e. one per
hourly health run, so the sign check can fire after about 5 hours of data.

Writer conflicts come from the finished control report
(``control["device"]["conflicting_active"]``); safety provisions are derived
from structure on the coordinator. Checks whose input is not collected here
(balance, solver) see no value for their key and report nothing.
"""

from __future__ import annotations

import logging
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

from homeassistant.util import dt as dt_util

from ..alphaess_device import CONFLICTING_FAMILIES
from ..const import (
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_SOC_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
)
from ..ems.health import (
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    CheckResult,
    HealthInputs,
    Registry,
    register,
    run_checks,
)
from ..ems.health.checks_inputs import (
    BALANCE_KEY,
    SENSORS_KEY,
    UNAVAILABLE_STATES,
    BalanceSnapshot,
    EnergyBalanceCheck,
    SensorsAvailableCheck,
    SensorSnapshot,
    UnitsAndSignsCheck,
)
from ..ems.health.checks_system import (
    CONFLICTS_KEY,
    REGISTRY_REASON_KEY,
    SAFETY_KEY,
    SOLVE_KEY,
    UNCERTAIN_TERMS_KEY,
    SafetyProvisionsCheck,
    SafetySnapshot,
    SolverCheck,
    SolveSnapshot,
    TariffCatalogueCheck,
    WriterConflictsCheck,
)
from ..normalization import normalize_power_w, power_units_for
from .health_notices import sync_health_issues
from .registry_notice import registry_health, registry_state

_LOGGER = logging.getLogger(__name__)

#: Selected source sensors and the plain words that name them in a repair issue.
SOURCE_ROLES: tuple[tuple[str, str], ...] = (
    (CONF_BATTERY_SOC_ENTITY, "battery charge"),
    (CONF_BATTERY_POWER_ENTITY, "battery power"),
    (CONF_HOUSE_LOAD_ENTITY, "house load"),
    (CONF_PV_POWER_ENTITY, "solar power"),
    (CONF_GRID_POWER_ENTITY, "grid power"),
)

#: Roles that are magnitudes (positive) whatever the sign convention.
POSITIVE_ROLES = frozenset({CONF_HOUSE_LOAD_ENTITY, CONF_PV_POWER_ENTITY})

#: Maximum number of samples kept per role.
SAMPLE_WINDOW = 12

_SAMPLES_ATTR = "_health_power_samples"

#: Status shown by the system status sensor, worst first.
STATUS_ORDER = (SEVERITY_PROBLEM, SEVERITY_WARNING, SEVERITY_OK)


def build_registry() -> Registry:
    """The checks this layer can feed."""
    registry: dict[str, list] = {}
    register(registry, SensorsAvailableCheck())
    register(registry, UnitsAndSignsCheck())
    register(registry, EnergyBalanceCheck())
    register(registry, TariffCatalogueCheck())
    register(registry, WriterConflictsCheck())
    register(registry, SolverCheck())
    register(registry, SafetyProvisionsCheck())
    return registry


def _options(coordinator: Any) -> dict[str, Any]:
    entry = getattr(coordinator, "entry", None)
    try:
        return {**(entry.data or {}), **(entry.options or {})}
    except Exception:
        return {}


def _sample_window(coordinator: Any) -> dict[str, deque[float]]:
    """The per-role sample buffers, created lazily on the coordinator."""
    windows = getattr(coordinator, _SAMPLES_ATTR, None)
    if not isinstance(windows, dict):
        windows = {}
        try:
            setattr(coordinator, _SAMPLES_ATTR, windows)
        except Exception:  # a coordinator that refuses new attributes: no window
            _LOGGER.debug("Health: no sample window", exc_info=True)
    return windows


def _sensor_snapshots(coordinator: Any) -> tuple[SensorSnapshot, ...]:
    options = _options(coordinator)
    windows = _sample_window(coordinator)
    out: list[SensorSnapshot] = []
    for conf, role in SOURCE_ROLES:
        entity_id = options.get(conf)
        if not isinstance(entity_id, str) or not entity_id:
            continue
        state = coordinator.hass.states.get(entity_id)
        unit = None if state is None else state.attributes.get("unit_of_measurement")
        if not isinstance(unit, str):
            unit = None
        expected = ("%",) if conf == CONF_BATTERY_SOC_ENTITY else power_units_for(unit)
        samples: tuple[float, ...] = ()
        if conf in POSITIVE_ROLES:
            buffer = windows.setdefault(conf, deque(maxlen=SAMPLE_WINDOW))
            if state is not None and state.state not in UNAVAILABLE_STATES:
                value = normalize_power_w(state.state, unit)
                if value is not None:
                    buffer.append(value)
            samples = tuple(buffer)
        out.append(
            SensorSnapshot(
                role=role,
                unit=unit,
                expected_units=expected,
                expected_sign=1 if conf in POSITIVE_ROLES else None,
                samples=samples,
                state=None if state is None else state.state,
                last_updated=None if state is None else state.last_updated,
                last_reported=getattr(state, "last_reported", None),
            )
        )
    return tuple(out)


def safety_snapshot(coordinator: Any) -> SafetySnapshot:
    """Which safety provisions exist in this installation (not whether active).

    - ``write_gates``: the execution gate option is readable on ``config``.
    - ``protected_entities``: ``CONFLICTING_FAMILIES`` is non-empty.
    - ``outage_detection``: ``outage_approval`` is a mapping.
    - ``reserve``: the ``emergency_reserve`` attribute exists; ``None`` (feature
      off) still counts as present.
    """
    config = getattr(coordinator, "config", None)
    return SafetySnapshot(
        write_gates=hasattr(config, "control_execution_enabled"),
        protected_entities=bool(CONFLICTING_FAMILIES),
        outage_detection=isinstance(
            getattr(coordinator, "outage_approval", None), Mapping
        ),
        reserve=hasattr(coordinator, "emergency_reserve"),
    )


def solve_snapshot(coordinator: Any, now: datetime) -> SolveSnapshot | None:
    """The last real planner run; ``None`` when idle, off or never run."""
    shadow = getattr(coordinator, "ems_shadow", None)
    outcome = getattr(shadow, "last_outcome", None)
    solved_at = getattr(shadow, "last_solved_at", None)
    if outcome is None or solved_at is None:
        return None
    if outcome.status in ("idle", "no_solver"):
        return None
    if outcome.horizon_fallback:
        reason: str | None = "horizon_fallback"
    else:
        reason = None if outcome.status == "ok" else outcome.status
    return SolveSnapshot(
        age_s=(now - solved_at).total_seconds(),
        duration_s=outcome.solve_ms / 1000.0,
        fallback_reason=reason,
    )


def balance_snapshot(store: Any, today: date) -> BalanceSnapshot | None:
    """The latest closed day as a balance input; ``None`` when unusable.

    Only the household total and the EV flow are recorded per quarter, so only
    an EV counted twice can show. Today's partial day is never used.
    """
    days = getattr(store, "days", None)
    if not days:
        return None
    closed = [d for d in days if d < today]
    if not closed:
        return None
    record = days[max(closed)]
    n = record.interval_count
    total = tuple(record.measured)
    if len(total) != n or all(v is None for v in total):
        return None
    components: dict[str, tuple[float | None, ...]] = {}
    ev = tuple(record.ev)
    if len(ev) == n and any(record.ev_expected):
        components["ev"] = ev
    return BalanceSnapshot(total=total, components=components)


def _writer_conflicts(coordinator: Any) -> tuple[str, ...] | None:
    """Foreign writers from this refresh's control report; ``None`` if unknown."""
    report = coordinator.control_report
    if not isinstance(report, Mapping):
        return None
    device = report.get("device")
    if not isinstance(device, Mapping) or "conflicting_active" not in device:
        return None
    active = device["conflicting_active"]
    if isinstance(active, str) or not isinstance(active, Iterable):
        return None
    return tuple(str(x) for x in active)


def collect_inputs(coordinator: Any) -> HealthInputs:
    """Plain check inputs from coordinator state.

    Each call appends one sample per solar power and house load sensor to the
    coordinator's window. ``run_health`` is the only caller, so this is one
    sample per health run; do not call this from anywhere else.
    """
    now = dt_util.utcnow()
    values: dict[str, object] = {SENSORS_KEY: _sensor_snapshots(coordinator)}
    try:
        report = registry_health(coordinator.config, dt_util.as_local(now).date())
        values[UNCERTAIN_TERMS_KEY] = tuple(report["uncertain"])
        values[REGISTRY_REASON_KEY] = registry_state().reason
    except Exception:  # an unreadable registry must not stop the other checks
        _LOGGER.debug("Health: tariff inputs unavailable", exc_info=True)
    try:
        conflicts = _writer_conflicts(coordinator)
        if conflicts is not None:
            values[CONFLICTS_KEY] = conflicts
    except Exception:  # an odd report shape must not stop the other checks
        _LOGGER.debug("Health: writer conflicts unavailable", exc_info=True)
    try:
        solve = solve_snapshot(coordinator, now)
        if solve is not None:
            values[SOLVE_KEY] = solve
    except Exception:  # an odd planner state must not stop the other checks
        _LOGGER.debug("Health: solver state unavailable", exc_info=True)
    try:
        balance = balance_snapshot(
            getattr(coordinator, "store", None), dt_util.as_local(now).date()
        )
        if balance is not None:
            values[BALANCE_KEY] = balance
    except Exception:  # an odd store must not stop the other checks
        _LOGGER.debug("Health: energy balance unavailable", exc_info=True)
    try:
        values[SAFETY_KEY] = safety_snapshot(coordinator)
    except Exception:
        _LOGGER.debug("Health: safety provisions unavailable", exc_info=True)
    return HealthInputs(now=now, values=values)


def worst_severity(results: Iterable[CheckResult]) -> str:
    """The worst severity of ``results``; ``ok`` when there is none."""
    found = {r.severity for r in results}
    return next((s for s in STATUS_ORDER if s in found), SEVERITY_OK)


def _plain(value: object) -> str | int | float | bool:
    """A JSON scalar: str/int/float/bool stay, anything else becomes ``str``."""
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def summarize(results: Iterable[CheckResult] | None) -> dict[str, Any] | None:
    """Status, counts and failing checks with reason and params.

    ``None`` before the first run. Each failing item carries ``group``,
    ``check``, ``severity``, ``reason`` (the check's message key) and
    ``params`` (plain scalars).
    """
    if results is None:
        return None
    listed = list(results)
    counts = Counter(r.severity for r in listed)
    failing = sorted(
        {
            (
                r.group,
                r.check_id,
                r.severity,
                r.fix_key,
                tuple(sorted((str(k), _plain(v)) for k, v in r.params.items())),
            )
            for r in listed
            if r.severity != SEVERITY_OK
        }
    )
    return {
        "status": worst_severity(listed),
        "ok": counts.get(SEVERITY_OK, 0),
        "warning": counts.get(SEVERITY_WARNING, 0),
        "problem": counts.get(SEVERITY_PROBLEM, 0),
        "failing": [
            {
                "group": g,
                "check": c,
                "severity": s,
                "reason": reason,
                "params": dict(params),
            }
            for g, c, s, reason, params in failing
        ],
    }


def run_health(coordinator: Any) -> None:
    """Run the checks, raise or clear the repair issues and update the sensor.

    Never raises: a failure here must not break setup or the quarter tick.
    """
    try:
        results = tuple(run_checks(collect_inputs(coordinator), build_registry()))
        coordinator.health_results = results
        sync_health_issues(coordinator.hass, coordinator.entry.entry_id, results)
        coordinator.async_update_listeners()
    except Exception:
        _LOGGER.warning("Health check run failed", exc_info=True)
