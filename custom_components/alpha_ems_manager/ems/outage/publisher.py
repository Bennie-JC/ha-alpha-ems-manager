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
    CONF_OUTAGE_DETECT_UPS_BYPASS,
    CONF_OUTAGE_STALENESS_S,
    CONF_OUTAGE_VOLTAGE_THRESHOLD_V,
    DEFAULTS,
)
from .detection import (
    SourceReading,
    SourceState,
    SourceVerdict,
    evaluate_phase_voltages,
    evaluate_ups_bypass,
    evaluate_work_mode,
)
from .inputs import StateLike, read_inputs
from .state import OutageState, OutageStateMachine

SOURCE_PHASES = "phase_voltages"
SOURCE_WORK_MODE = "work_mode"
SOURCE_UPS = "ups_bypass"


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


def outage_detection_configured(options: Mapping[str, Any]) -> bool:
    """Return whether any detection source is set."""
    return bool(
        _phase_map(options.get(CONF_OUTAGE_DETECT_PHASE_VOLTAGES))
        or _entity(options.get(CONF_OUTAGE_DETECT_INVERTER_WORK_MODE))
        or _entity(options.get(CONF_OUTAGE_DETECT_UPS_BYPASS))
    )


class OutagePublisher:
    """Holds the state machine and turns each update into the published dict."""

    def __init__(self, options: Mapping[str, Any]) -> None:
        self._options = options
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

        phases = _phase_map(opts.get(CONF_OUTAGE_DETECT_PHASE_VOLTAGES))
        if phases:
            readings = read_inputs(states, phases, now, staleness)
            tri[SOURCE_PHASES] = evaluate_phase_voltages(readings, threshold, staleness)
        ups = _entity(opts.get(CONF_OUTAGE_DETECT_UPS_BYPASS))
        if ups:
            reading = read_inputs(states, {"ups": ups}, now, staleness)["ups"]
            tri[SOURCE_UPS] = evaluate_ups_bypass(reading, threshold, staleness)
        mode = _entity(opts.get(CONF_OUTAGE_DETECT_INVERTER_WORK_MODE))
        if mode:
            tri[SOURCE_WORK_MODE] = evaluate_work_mode(
                _text_reading(states.get(mode), now), max_age_s=staleness
            )

        machine = self.machine
        machine.update(now.timestamp(), tri)
        since = machine.since
        return {
            "state": str(machine.state),
            "since": None if since is None else datetime.fromtimestamp(since, UTC),
            "reason": machine.reason,
            "sources": {name: str(s) for name, s in machine.sources.items()},
        }


def _text_reading(state: StateLike | None, now: datetime) -> SourceReading:
    """Reading of a text state (the work mode); unusable states are unavailable."""
    if state is None:
        return SourceReading(value=None, age_s=None, available=False)
    try:
        raw = state.state
        age_s = (now - state.last_updated).total_seconds()
    except (TypeError, AttributeError):
        return SourceReading(value=None, age_s=None, available=False)
    if not isinstance(raw, str) or raw.strip().lower() in (
        "",
        "unknown",
        "unavailable",
        "none",
    ):
        return SourceReading(value=None, age_s=age_s, available=False)
    return SourceReading(value=raw, age_s=age_s, available=True)
