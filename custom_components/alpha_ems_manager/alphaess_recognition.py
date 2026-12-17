"""Read-only recogniser for the standard AlphaESS Modbus setup.

Reports whether the installation looks like the standard setup. It writes nothing
and changes no gate. It imports neither ``alphaess_adapter`` nor ``coordinator``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .alphaess_device import (
    DISPATCH_ENTITIES,
    DISPATCH_MODE_SELECT,
    RECOGNITION_ALLOWED_MODE_NUMBERS,
    RECOGNITION_MODE_LABEL_PATTERN,
    RECOGNITION_REQUIRED_MODE_NUMBERS,
    RECOGNITION_VERSION_SENSORS,
)


@dataclass(frozen=True)
class CheckResult:
    """One named check of the recogniser."""

    name: str
    ok: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass(frozen=True)
class RecognitionReport:
    """All checks, always, and the verdict (every check ok)."""

    checks: tuple[CheckResult, ...]
    recognised: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "recognised": self.recognised,
            "checks": [check.as_dict() for check in self.checks],
        }


@dataclass(frozen=True)
class RecognitionInputs:
    """Plain values the recogniser judges. ``None`` means unreadable."""

    model: str | None
    firmware: str | None
    #: Version sensor entity id -> state text (``None`` when unreadable).
    version_sensors: Mapping[str, str | None]
    #: The ``options`` attribute of the dispatch-mode select, ``None`` if unreadable.
    select_options: tuple[str, ...] | None
    #: Helper entity id -> whether it exists.
    helpers_present: Mapping[str, bool]


def _check_helpers(inputs: RecognitionInputs) -> CheckResult:
    missing = [e for e in DISPATCH_ENTITIES if not inputs.helpers_present.get(e)]
    if missing:
        # Counts only: diagnostics must carry no entity id (privacy scan).
        return CheckResult(
            "helpers_present",
            False,
            f"{len(missing)} of {len(DISPATCH_ENTITIES)} helpers missing",
        )
    return CheckResult("helpers_present", True, "all dispatch helpers present")


def _check_options(inputs: RecognitionInputs) -> CheckResult:
    options = inputs.select_options
    if options is None:
        return CheckResult("select_options", False, "options unreadable")
    numbers: list[int] = []
    for label in options:
        match = re.match(RECOGNITION_MODE_LABEL_PATTERN, label)
        if match is None:
            return CheckResult("select_options", False, "unnumbered label present")
        numbers.append(int(match.group(1)))
    if len(set(numbers)) != len(numbers):
        return CheckResult("select_options", False, "duplicate mode number")
    unknown = sorted(set(numbers) - RECOGNITION_ALLOWED_MODE_NUMBERS)
    if unknown:
        return CheckResult("select_options", False, f"unknown modes {unknown}")
    missing = sorted(RECOGNITION_REQUIRED_MODE_NUMBERS - set(numbers))
    if missing:
        return CheckResult("select_options", False, f"EMS modes missing {missing}")
    return CheckResult("select_options", True, f"numbered modes {sorted(numbers)}")


def _check_versions(inputs: RecognitionInputs) -> list[CheckResult]:
    results = []
    for index, (entity_id, pattern) in enumerate(RECOGNITION_VERSION_SENSORS, 1):
        name = f"version_sensor_{index}"
        value = inputs.version_sensors.get(entity_id)
        if value is None:
            detail = "unknown or unreadable"
        elif re.match(pattern, value.strip(), re.IGNORECASE) is None:
            detail = "label does not match"
        else:
            detail = "label matches"
        # Informational: the sensor names were never verified, so never failing.
        results.append(CheckResult(name, True, f"{detail} (informational)"))
    return results


def recognise(inputs: RecognitionInputs) -> RecognitionReport:
    """Pure verdict. Registry identity and version sensors never fail."""
    checks = [
        _check_helpers(inputs),
        _check_options(inputs),
        *_check_versions(inputs),
        CheckResult(
            "registry_identity",
            True,
            f"model={inputs.model!r} firmware={inputs.firmware!r} (informational)",
        ),
    ]
    return RecognitionReport(tuple(checks), all(c.ok for c in checks))


def _state_text(hass: HomeAssistant, entity_id: str) -> str | None:
    try:
        state = hass.states.get(entity_id)
    except Exception:
        return None
    if state is None or state.state in ("unavailable", "unknown", ""):
        return None
    return str(state.state)


@callback
def read_recognition_inputs(hass: HomeAssistant, snapshot: Any) -> RecognitionInputs:
    """Collect the inputs. Read only; the snapshot is the caller's, not re-read.

    The select options come from the state attribute ``options``: the snapshot
    carries none.
    """
    options: tuple[str, ...] | None = None
    try:
        state = hass.states.get(DISPATCH_MODE_SELECT)
        raw = None if state is None else state.attributes.get("options")
        if isinstance(raw, list | tuple) and all(isinstance(o, str) for o in raw):
            options = tuple(raw)
    except Exception:
        options = None
    present = {}
    for entity_id in DISPATCH_ENTITIES:
        try:
            present[entity_id] = hass.states.get(entity_id) is not None
        except Exception:
            present[entity_id] = False
    return RecognitionInputs(
        model=getattr(snapshot, "inverter_model", None),
        firmware=getattr(snapshot, "inverter_firmware", None),
        version_sensors={
            entity_id: _state_text(hass, entity_id)
            for entity_id, _ in RECOGNITION_VERSION_SENSORS
        },
        select_options=options,
        helpers_present=present,
    )


#: A grid phase voltage: ``phase_1``/``phase_a``/``l1``/``r`` style tokens in the
#: entity object id. Battery, PV and pack voltages never match.
_PHASE_TOKEN = re.compile(r"(?:^|_)(?:phase_?|l)([123abc])(?:_|$)")
_NOT_GRID_VOLTAGE = ("batt", "bms", "pack", "pv", "solar", "dc_")
#: Over/under-voltage protection set-points (``*_ovp_l1``, ``*_uvp``): they carry
#: a phase token but are limits, not the measured grid voltage.
_PROTECTION_LIMIT = re.compile(r"(?:^|_)(?:ovp|uvp)(?:_?l?[123abc])?(?:_|$)")
_GRID_TOKEN = re.compile(r"(?:^|_)grid(?:_|$)")


def _is_protection_limit_voltage(object_id: str) -> bool:
    """True for an ``ovp``/``uvp`` protection-limit sensor (token match only)."""
    return _PROTECTION_LIMIT.search(object_id) is not None


def phase_voltage_key(entity_id: str, device_class: str | None) -> str | None:
    """Return ``phase_<n>`` when the entity is a grid phase voltage, else None.

    Pure: only voltage-class sensors whose id names a phase (and not a battery,
    PV or pack voltage) are assigned. Anything else is left out.
    """
    if device_class != "voltage" or not entity_id.startswith("sensor."):
        return None
    object_id = entity_id.split(".", 1)[1].lower()
    if any(token in object_id for token in _NOT_GRID_VOLTAGE):
        return None
    if _is_protection_limit_voltage(object_id):
        return None
    found = _PHASE_TOKEN.search(object_id)
    if found is None:
        return None
    return f"phase_{'123abc'.index(found.group(1)) % 3 + 1}"


@callback
def discover_phase_voltages(
    hass: HomeAssistant, anchor_entity_id: str | None
) -> dict[str, str]:
    """Return phase key -> entity id of the inverter device's phase voltages.

    Read only. The device is the one of ``anchor_entity_id`` (the battery
    entity); without it, or when two entities claim one phase, nothing or only
    the unambiguous phases are returned.
    """
    if not anchor_entity_id:
        return {}
    registry = er.async_get(hass)
    anchor = registry.async_get(anchor_entity_id)
    if anchor is None or not anchor.device_id:
        return {}
    found: dict[str, list[str]] = {}
    for entry in er.async_entries_for_device(registry, anchor.device_id):
        key = phase_voltage_key(
            entry.entity_id, entry.device_class or entry.original_device_class
        )
        if key is not None and entry.disabled_by is None:
            found.setdefault(key, []).append(entry.entity_id)
    result: dict[str, str] = {}
    for key, ids in sorted(found.items()):
        if len(ids) > 1:
            # Tie-break: the single candidate named ``grid`` wins.
            ids = [i for i in ids if _GRID_TOKEN.search(i.split(".", 1)[1].lower())]
        if len(ids) == 1:
            result[key] = ids[0]
    return result
