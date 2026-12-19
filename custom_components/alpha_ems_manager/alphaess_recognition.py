"""Read-only recogniser for the standard AlphaESS Modbus setup.

Reports whether the installation looks like the standard setup. It writes nothing
and changes no gate. It imports neither ``alphaess_adapter`` nor ``coordinator``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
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
_PHASE_KEYS = ("phase_1", "phase_2", "phase_3")


def _is_protection_limit_voltage(object_id: str) -> bool:
    """True for an ``ovp``/``uvp`` protection-limit sensor (token match only)."""
    return _PROTECTION_LIMIT.search(object_id) is not None


def _phase_of(entity_id: str, device_class: str | None, *, limits: bool) -> str | None:
    """Phase key of a voltage sensor id; protection limits only when ``limits``."""
    if device_class != "voltage" or not entity_id.startswith("sensor."):
        return None
    object_id = entity_id.split(".", 1)[1].lower()
    if any(token in object_id for token in _NOT_GRID_VOLTAGE):
        return None
    if _is_protection_limit_voltage(object_id) is not limits:
        return None
    found = _PHASE_TOKEN.search(object_id)
    if found is None:
        return None
    return f"phase_{'123abc'.index(found.group(1)) % 3 + 1}"


def phase_voltage_key(entity_id: str, device_class: str | None) -> str | None:
    """Return ``phase_<n>`` when the entity is a grid phase voltage, else None.

    Pure: only voltage-class sensors whose id names a phase (and not a battery,
    PV or pack voltage) are assigned. Anything else is left out.
    """
    return _phase_of(entity_id, device_class, limits=False)


def _scan_phase_voltages(
    entries: Iterable[er.RegistryEntry],
) -> tuple[dict[str, list[str]], set[str]]:
    """Enabled grid candidates per phase key, and phases that only have limits."""
    found: dict[str, list[str]] = {}
    limited: set[str] = set()
    for entry in entries:
        if entry.disabled_by is not None:
            continue
        device_class = entry.device_class or entry.original_device_class
        key = phase_voltage_key(entry.entity_id, device_class)
        if key is not None:
            found.setdefault(key, []).append(entry.entity_id)
            continue
        limit_key = _phase_of(entry.entity_id, device_class, limits=True)
        if limit_key is not None:
            limited.add(limit_key)
    return found, limited


def _resolve_phase_ids(ids: list[str]) -> list[str]:
    """Tie-break: when several claim a phase, the one named ``grid`` wins."""
    if len(ids) > 1:
        return [i for i in ids if _GRID_TOKEN.search(i.split(".", 1)[1].lower())]
    return ids


def _scan_states(
    hass: HomeAssistant,
    anchor_entity_id: str,
    registry: er.EntityRegistry,
    anchor_platform: str | None = None,
) -> tuple[str, dict[str, list[str]], set[str]]:
    """Last resort when the registry gives the SoC entity no device or entry.

    Only sensors whose object id shares the SoC object id's prefix (the part
    before the first underscore) count. Without ``anchor_platform`` (SoC entity
    not registered) every registered entity is skipped; with it, only entities
    registered under another platform are. Unavailable states still count.
    """
    if "." not in anchor_entity_id:
        return "none", {}, set()
    prefix = anchor_entity_id.split(".", 1)[1].lower().split("_", 1)[0]
    if not prefix:
        return "none", {}, set()
    found: dict[str, list[str]] = {}
    limited: set[str] = set()
    for state in hass.states.async_all("sensor"):
        entity_id = state.entity_id
        if entity_id.split(".", 1)[1].lower().split("_", 1)[0] != prefix:
            continue
        reg = registry.async_get(entity_id)
        if reg is not None and (
            anchor_platform is None or reg.platform != anchor_platform
        ):
            continue
        device_class = state.attributes.get("device_class")
        key = phase_voltage_key(entity_id, device_class)
        if key is not None:
            found.setdefault(key, []).append(entity_id)
            continue
        limit_key = _phase_of(entity_id, device_class, limits=True)
        if limit_key is not None:
            limited.add(limit_key)
    return "states", found, limited


def _collect_phase_voltages(
    hass: HomeAssistant, anchor_entity_id: str | None
) -> tuple[str, dict[str, list[str]], set[str]]:
    """Scope searched last, candidates per phase key and limit-only phases.

    The battery entity's device is searched first; unless it yields exactly one
    grid voltage for every phase, all entities of the same platform and config
    entry (every device of that entry) are searched.
    """
    if not anchor_entity_id:
        return "none", {}, set()
    registry = er.async_get(hass)
    anchor = registry.async_get(anchor_entity_id)
    if anchor is None:
        return _scan_states(hass, anchor_entity_id, registry)
    scope = "none"
    found: dict[str, list[str]] = {}
    limited: set[str] = set()
    if anchor.device_id:
        scope = "device"
        found, limited = _scan_phase_voltages(
            er.async_entries_for_device(registry, anchor.device_id)
        )
        if all(len(_resolve_phase_ids(found.get(k, []))) == 1 for k in _PHASE_KEYS):
            return scope, found, limited
    if not anchor.device_id and not anchor.config_entry_id:
        return _scan_states(hass, anchor_entity_id, registry, anchor.platform)
    if anchor.config_entry_id:
        scope = "config_entry"
        found, limited = _scan_phase_voltages(
            e
            for e in er.async_entries_for_config_entry(registry, anchor.config_entry_id)
            if e.platform == anchor.platform
        )
    return scope, found, limited


@callback
def discover_phase_voltages(
    hass: HomeAssistant, anchor_entity_id: str | None
) -> dict[str, str]:
    """Return phase key -> entity id of the battery integration's phase voltages.

    Read only. The battery entity's device is searched first, then every device
    of its config entry; when two entities claim one phase, nothing or only the
    unambiguous phases are returned.
    """
    _scope, found, _limited = _collect_phase_voltages(hass, anchor_entity_id)
    result: dict[str, str] = {}
    for key, ids in sorted(found.items()):
        ids = _resolve_phase_ids(ids)
        if len(ids) == 1:
            result[key] = ids[0]
    return result


@callback
def summarize_phase_voltage_discovery(
    hass: HomeAssistant, anchor_entity_id: str | None
) -> dict[str, Any]:
    """Describe the last discovery without naming any entity.

    ``candidates`` and ``dropped`` are keyed ``"1"``..``"3"``; ``dropped`` is
    ``None`` for a phase that resolved, else ``ambiguous``, ``protection_limit``
    or ``none``.
    """
    scope, found, limited = _collect_phase_voltages(hass, anchor_entity_id)
    candidates: dict[str, int] = {}
    dropped: dict[str, str | None] = {}
    for key in _PHASE_KEYS:
        number = key.split("_", 1)[1]
        raw = found.get(key, [])
        ids = _resolve_phase_ids(raw)
        # Several claimants that the tie-break cannot separate stay ambiguous.
        candidates[number] = len(ids) or len(raw)
        if len(ids) == 1:
            dropped[number] = None
        elif len(raw) > 1:
            dropped[number] = "ambiguous"
        elif key in limited and not raw:
            dropped[number] = "protection_limit"
        else:
            dropped[number] = "none"
    return {"scope": scope, "candidates": candidates, "dropped": dropped}


#: The inverter work mode entity: a ``work_mode`` token in the object id.
_WORK_MODE_TOKEN = re.compile(r"(?:^|_)work_?mode(?:_|$)")
_WORK_MODE_DOMAINS = ("sensor.", "select.")


def _is_work_mode_id(entity_id: str, prefix: str) -> bool:
    if not entity_id.startswith(_WORK_MODE_DOMAINS):
        return False
    object_id = entity_id.split(".", 1)[1].lower()
    return (
        object_id.split("_", 1)[0] == prefix
        and _WORK_MODE_TOKEN.search(object_id) is not None
    )


def _work_mode_from(entries: Iterable[er.RegistryEntry], prefix: str) -> list[str]:
    return sorted(
        e.entity_id
        for e in entries
        if e.disabled_by is None and _is_work_mode_id(e.entity_id, prefix)
    )


@callback
def discover_work_mode(hass: HomeAssistant, anchor_entity_id: str | None) -> str | None:
    """Return the inverter work-mode entity next to the SoC entity, else None.

    Same scopes as the phase voltages (device, config entry, states): the object
    id shares the SoC object id's prefix and carries a ``work_mode`` token. Two
    candidates in the first scope that yields any stay ambiguous: None.
    """
    if not anchor_entity_id or "." not in anchor_entity_id:
        return None
    prefix = anchor_entity_id.split(".", 1)[1].lower().split("_", 1)[0]
    if not prefix:
        return None
    registry = er.async_get(hass)
    anchor = registry.async_get(anchor_entity_id)
    found: list[str] = []
    if anchor is not None and anchor.device_id:
        found = _work_mode_from(
            er.async_entries_for_device(registry, anchor.device_id), prefix
        )
    if not found and anchor is not None and anchor.config_entry_id:
        found = _work_mode_from(
            (
                e
                for e in er.async_entries_for_config_entry(
                    registry, anchor.config_entry_id
                )
                if e.platform == anchor.platform
            ),
            prefix,
        )
    if not found and (
        anchor is None or (not anchor.device_id and not anchor.config_entry_id)
    ):
        for state in hass.states.async_all():
            if not _is_work_mode_id(state.entity_id, prefix):
                continue
            reg = registry.async_get(state.entity_id)
            if reg is not None and (anchor is None or reg.platform != anchor.platform):
                continue
            found.append(state.entity_id)
        found.sort()
    return found[0] if len(found) == 1 else None
