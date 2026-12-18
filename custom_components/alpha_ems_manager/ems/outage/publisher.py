"""Run outage detection on the coordinator's own cadence and publish the result.

Reads only Home Assistant states the user configured (no device read), turns
them into tri-state verdicts, steps one state machine and returns a small
plain dict. The caller passes ``hass.states``-like data and a clock value, so
the module stays free of Home Assistant imports and testable with an injected
clock. Any failure is the caller's to catch; nothing here writes anything.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from .const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
    CONF_OUTAGE_NUMERIC_UPS_ENABLED,
    CONF_OUTAGE_STALENESS_S,
    CONF_OUTAGE_VOLTAGE_THRESHOLD_V,
    CONF_OUTAGE_WORK_MODE_BAD_VALUES,
    DEFAULT_OUTAGE_WORK_MODES,
    DEFAULTS,
)
from .detection import (
    SourceReading,
    SourceState,
    SourceVerdict,
    evaluate_phase_voltages,
    evaluate_work_mode,
)
from .inputs import StateLike, read_inputs, state_age_s
from .state import OutageState, OutageStateMachine

SOURCE_PHASES = "phase_voltages"
SOURCE_WORK_MODE = "work_mode"


class _States(Protocol):
    """``hass.states``: only ``get`` is used."""

    def get(self, entity_id: str) -> StateLike | None: ...


#: States in which the grid counts as lost for the binary sensor.
GRID_LOST_STATES = frozenset({OutageState.CONFIRMED, OutageState.PARTIAL})


def _phase_map(value: Any) -> dict[str, str]:
    """Return phase key -> entity id from a list or a mapping option."""
    if isinstance(value, str):
        return {"phase_1": value} if value.strip() else {}
    if isinstance(value, Mapping):
        return {str(k): v for k, v in value.items() if isinstance(v, str) and v}
    if isinstance(value, (list, tuple)):
        return {
            f"phase_{i}": v
            for i, v in enumerate(value, start=1)
            if isinstance(v, str) and v
        }
    return {}


def _entity(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def effective_phases(
    options: Mapping[str, Any], discovered: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Return the configured phase voltages, else the auto-discovered ones."""
    configured = _phase_map(options.get(CONF_OUTAGE_DETECT_PHASE_VOLTAGES))
    return configured or _phase_map(discovered)


def effective_work_mode(
    options: Mapping[str, Any], discovered: str | None = None
) -> tuple[str | None, str]:
    """Return the work-mode entity and its scope: manual wins over discovered."""
    manual = _entity(options.get(CONF_OUTAGE_DETECT_INVERTER_WORK_MODE))
    if manual:
        return manual, "manual"
    found = _entity(discovered)
    if found:
        return found, "discovered"
    return None, "none"


def numeric_ups_counts(options: Mapping[str, Any], has_entity: bool) -> bool:
    """Tri-state toggle: unset is on with a work-mode entity, False is off."""
    value = options.get(CONF_OUTAGE_NUMERIC_UPS_ENABLED)
    if value is False:
        return False
    return value is True or has_entity


def outage_detection_configured(
    options: Mapping[str, Any],
    discovered: Mapping[str, str] | None = None,
    discovered_work_mode: str | None = None,
) -> bool:
    """Return whether any detection source is set or auto-discovered."""
    return bool(
        effective_phases(options, discovered)
        or effective_work_mode(options, discovered_work_mode)[0]
    )


def work_mode_bad_values(options: Mapping[str, Any]) -> tuple[Any, ...]:
    """Return the configured BAD work modes, else the default list."""
    raw = options.get(CONF_OUTAGE_WORK_MODE_BAD_VALUES)
    if isinstance(raw, (list, tuple)):
        values = tuple(v for v in raw if isinstance(v, (str, int, float)))
        if values:
            return values
    return tuple(DEFAULT_OUTAGE_WORK_MODES)


def _inputs_block(readings: Mapping[str, SourceReading]) -> dict[str, Any]:
    """Age, reason and availability per input; no entity ids, no values."""
    return {
        key: {
            "age_s": None if r.age_s is None else round(r.age_s, 1),
            "reason": r.reason,
            "available": r.available,
        }
        for key, r in readings.items()
    }


def grid_status(
    sources: Mapping[str, str],
    readings: Mapping[str, SourceReading] | None = None,
) -> dict[str, Any]:
    """Return the grid entry (source, status, unknown, inputs) from the verdicts.

    Any BAD source makes the grid bad; all GOOD makes it good; anything else,
    including no source at all, stays unknown.
    """
    bad = [n for n, s in sources.items() if s == str(SourceState.BAD)]
    good = [n for n, s in sources.items() if s == str(SourceState.GOOD)]
    if bad:
        status, name = "bad", bad[0]
    elif sources and len(good) == len(sources):
        status, name = "good", SOURCE_PHASES if SOURCE_PHASES in sources else good[0]
    else:
        status = "unknown"
        name = SOURCE_PHASES if SOURCE_PHASES in sources else next(iter(sources), "")
    source = {SOURCE_PHASES: "phase_voltage", SOURCE_WORK_MODE: "work_mode"}.get(
        name, "none"
    )
    return {
        "source": source,
        "status": status,
        "unknown": status == "unknown",
        "inputs": _inputs_block(readings or {}),
    }


class OutagePublisher:
    """Holds the state machine and turns each update into the published dict."""

    def __init__(
        self,
        options: Mapping[str, Any],
        discovered_phases: Mapping[str, str] | None = None,
        discovered_work_mode: str | None = None,
    ) -> None:
        self._options = options
        self.discovered_work_mode: str | None = discovered_work_mode
        self.discovered_phases: Mapping[str, str] = discovered_phases or {}
        confirm = options.get(CONF_OUTAGE_CONFIRM_SECONDS)
        if not isinstance(confirm, (int, float)) or isinstance(confirm, bool):
            confirm = DEFAULTS[CONF_OUTAGE_CONFIRM_SECONDS]
        self.machine = OutageStateMachine(confirm_s=float(confirm))

    def _number(self, key: str) -> float:
        value = self._options.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return float(DEFAULTS[key])

    def update(self, states: _States, now: datetime) -> dict[str, Any] | None:
        """Step the machine once and return the published outage dict."""
        opts = self._options
        staleness = self._number(CONF_OUTAGE_STALENESS_S)
        threshold = self._number(CONF_OUTAGE_VOLTAGE_THRESHOLD_V)
        tri: dict[str, SourceState | SourceVerdict] = {}
        input_readings: dict[str, SourceReading] = {}

        phases = effective_phases(opts, self.discovered_phases)
        if phases:
            readings = read_inputs(states, phases, now, staleness)
            input_readings.update(readings)
            tri[SOURCE_PHASES] = evaluate_phase_voltages(readings, threshold, staleness)
        mode, _scope = effective_work_mode(opts, self.discovered_work_mode)
        if mode:
            mode_reading = _text_reading(states.get(mode), now, staleness)
            input_readings[SOURCE_WORK_MODE] = mode_reading
            tri[SOURCE_WORK_MODE] = evaluate_work_mode(
                mode_reading,
                work_mode_bad_values(opts),
                max_age_s=staleness,
                numeric_ups_code_enabled=numeric_ups_counts(opts, True),
            )

        machine = self.machine
        machine.update(now.timestamp(), tri)
        since = machine.since
        known = {str(SourceState.GOOD), str(SourceState.BAD)}
        return {
            "state": str(machine.state),
            "since": None if since is None else datetime.fromtimestamp(since, UTC),
            "reason": machine.reason,
            "sources": (sources := {n: str(s) for n, s in machine.sources.items()}),
            "grid": (grid := grid_status(sources, input_readings)),
            "source": grid["source"],
            # True when no source gave a usable (good or bad) reading.
            "source_unknown": not any(s in known for s in sources.values()),
        }


def _text_reading(
    state: StateLike | None, now: datetime, staleness_s: float
) -> SourceReading:
    """Reading of a text state (the work mode); unusable states are unavailable."""
    if state is None:
        return SourceReading(value=None, age_s=None, available=False, reason="missing")
    try:
        raw = state.state
        age_s = state_age_s(state, now)
    except (TypeError, AttributeError):
        return SourceReading(value=None, age_s=None, available=False, reason="missing")
    if not isinstance(raw, str) or raw.strip().lower() in (
        "",
        "unknown",
        "unavailable",
        "none",
    ):
        return SourceReading(
            value=None, age_s=age_s, available=False, reason="unavailable_state"
        )
    if age_s < 0:
        reason = "future_timestamp"
    elif age_s > staleness_s:
        reason = "stale"
    else:
        reason = "ok"
    # Availability stays as before: staleness is judged by evaluate_work_mode.
    return SourceReading(value=raw, age_s=age_s, available=True, reason=reason)
