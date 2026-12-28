"""Phase 4: the thin shell that reads the state machine and, one day, writes.

Everything interesting about the AlphaESS mapping -- which helper, which
direction, which quantisation, which order -- lives in ``alphaess_device`` and is
pure. This file only fetches values and, in some future release, calls services.
Keeping the split means shadow mode and the real path share the whole mapping and
differ solely in whether this shell is reached.

**This shell does write, and has since beta.24.** This paragraph said the
opposite until beta.33 -- that :func:`async_execute` refused to run because the
release barrier was checked inside it as well as before it. The check is still
there and still refuses when the barrier is closed; what changed is that the
barrier opened, so the sentence describing the release stopped being true while
the sentence describing the guard stayed true.

What still holds, and is the reason the guard is duplicated here: a caller that
forgot to authorize cannot get through, and the entity subset test refuses a step
list naming anything outside what this release may write, whatever built it.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .alphaess_device import (
    AUTOMATION_DISPATCH_RESET_FULL,
    AUTOMATION_HOLD_MONITOR,
    BOOLEAN_EXCESS_EXPORT,
    BOOLEAN_EXECUTION_OWNER,
    BOOLEAN_PEAK_SHAVING,
    CHARGE_FAMILY,
    CONFLICTING_FAMILIES,
    DISCHARGE_FAMILY,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_ENTITIES,
    DISPATCH_MODE_LABELS,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    DISPATCH_TIMER,
    FAMILIES,
    GATED_DISPATCH_MODE_LABELS,
    OWNERSHIP_PROVABLE,
    RECOGNITION_MODE_LABEL_PATTERN,
    REQUIRED_ENTITIES,
    SENSOR_DISPATCH_ACTIVE_POWER,
    SENSOR_DISPATCH_MODE,
    SENSOR_DISPATCH_SOC,
    SENSOR_DISPATCH_START,
    SENSOR_DISPATCH_TIME,
    SENSOR_MAX_FEED_TO_GRID,
    CommandStep,
    dispatch_refusal,
    is_stop_or_cleanup_steps,
    resolve_mode_labels,
)
from .const import (
    CONF_SCHEDULE_CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP,
    CONF_SCHEDULE_ENABLED,
    CONTROL_EXECUTABLE_ACTIONS,
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_EXECUTION_AVAILABLE,
    CONTROL_REFUSE_ACTION_NOT_EXECUTABLE,
    CONTROL_REFUSE_OUTAGE_ACTIVE,
    MARKER_ABSENT,
    MARKER_OFF,
    MARKER_ON,
    MARKER_UNAVAILABLE,
    MAX_CONTROL_EVENTS_REPORTED,
)
from .discharge_cutoff_read import read_discharge_cutoff_percent  # noqa: F401
from .ems.execution.actuator import (
    Capabilities,
    Command,
    WriteResult,
    run_actuation,
)
from .ems.execution.permission import (
    Permission,
    PermissionSafety,
    decide_permission,
)
from .ems.execution.schedule_window import schedule_window_active
from .execution import instant_of
from .normalization import parse_numeric
from .own_context import OwnContextRegistry
from .write_targets import resolve_step

if TYPE_CHECKING:
    from .alphaess_recognition import RecognitionReport

_LOGGER = logging.getLogger(__name__)

#: States that mean "this entity is here but is telling you nothing".
_UNUSABLE_STATES = frozenset({STATE_UNAVAILABLE, STATE_UNKNOWN})


class ControlExecutionUnavailable(RuntimeError):
    """Raised when execution is attempted in a release that cannot execute.

    Unreachable through the pipeline, which refuses long before this point. It
    exists so that the barrier is enforced at the last possible moment as well as
    the first, and so a future caller who wires past the authorization step gets
    a loud failure instead of a quiet inverter command.
    """


class ControlActionNotPermitted(RuntimeError):
    """Raised when a step would write outside the actions this release executes.

    **The last interlock, and the only one that reads the wire rather than the
    intention.** Every check above it reasons about a ``DeviceCommand``; this one
    compares entity ids against the set beta.24 may touch, so a command that lies
    about its own action is refused anyway.

    One subset test catches a discharge, an export, a raw-dispatch write, the
    wrong helper family and an entity nobody recognises. It carries the offending
    ids, so a reader is told *what* was refused rather than merely that something
    was.
    """

    def __init__(self, reason: str, entity_ids: tuple[str, ...]) -> None:
        """Store the refusal and the steps that caused it."""
        permitted = sorted(CONTROL_EXECUTABLE_ACTIONS) or ["nothing"]
        super().__init__(
            f"{reason}: this release executes {', '.join(permitted)} and these "
            f"steps fall outside it: {', '.join(entity_ids)}"
        )
        self.reason = reason
        self.entity_ids = entity_ids


@dataclass(frozen=True, slots=True)
class DeviceCapability:
    """What of the control surface was actually found.

    Names are carried rather than counted so a *renamed* helper is visible as a
    specific absence instead of a vague shortfall -- which is the difference
    between "your package moved on" and "something is wrong".
    """

    missing: tuple[str, ...]
    unavailable: tuple[str, ...]
    failsafe_available: bool
    failsafe_state: str | None
    hold_monitor_available: bool
    excess_export_active: bool
    peak_shaving_active: bool
    #: The raw states of the two feature booleans, carried the way
    #: ``failsafe_state`` already is.
    #:
    #: Needed because neither boolean is in ``REQUIRED_ENTITIES``, so neither
    #: appears in ``missing`` or ``unavailable`` -- which meant an *unreadable*
    #: Excess Export boolean was indistinguishable from one switched off. That is
    #: the unsafe direction for the surplus-absorption question: Excess Export
    #: sends production to the grid rather than the battery, so reading it as off
    #: when it cannot be read at all would claim stored energy that is being
    #: exported.
    excess_export_state: str | None = None
    peak_shaving_state: str | None = None
    max_feed_to_grid_percent: float | None = None

    @property
    def feature_flags_present(self) -> bool:
        """Return whether both feature booleans exist on this installation.

        False means the vendor package is absent, so neither feature exists and
        neither can be suppressing anything.
        """
        return (
            self.excess_export_state is not None and self.peak_shaving_state is not None
        )

    @property
    def feature_flags_readable(self) -> bool:
        """Return whether both feature booleans could actually be read.

        A boolean that exists and reads ``unavailable`` could be hiding a feature
        that is switched on, which is a different answer from one that is absent.
        """
        return all(
            state is not None and state not in _UNUSABLE_STATES
            for state in (self.excess_export_state, self.peak_shaving_state)
        )

    @property
    def ready(self) -> bool:
        """Return whether a command could be considered at all."""
        return not self.missing and not self.unavailable and self.failsafe_available

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form.

        Both name lists are capped with a total beside them. A missing package
        means every required entity is absent at once, which is more entries than
        any list in this payload is allowed to carry.
        """
        return {
            "ready": self.ready,
            "required_entities": len(REQUIRED_ENTITIES),
            "missing": list(self.missing[:MAX_CONTROL_EVENTS_REPORTED]),
            "missing_total": len(self.missing),
            "unavailable": list(self.unavailable[:MAX_CONTROL_EVENTS_REPORTED]),
            "unavailable_total": len(self.unavailable),
            "failsafe_automation": AUTOMATION_DISPATCH_RESET_FULL,
            "failsafe_available": self.failsafe_available,
            "failsafe_state": self.failsafe_state,
            "hold_monitor_available": self.hold_monitor_available,
            "excess_export_active": self.excess_export_active,
            "peak_shaving_active": self.peak_shaving_active,
            "max_feed_to_grid_percent": self.max_feed_to_grid_percent,
            "max_feed_to_grid_note": (
                "read and reported only; it is a flash-backed grid-safety "
                "setting and the dispatch path does not honour it, which is why "
                "export is checked in software instead"
            ),
        }


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    """What the inverter is doing, as far as it can be observed.

    Enough to *verify* a command on the next refresh. Not enough to *attribute*
    one: see :data:`~.alphaess_device.OWNERSHIP_PROVABLE`.
    """

    dispatch_active: bool
    dispatch_start: float | None
    dispatch_mode: float | None
    dispatch_power_w: float | None
    dispatch_soc_percent: float | None
    dispatch_time_s: float | None
    #: Which activation booleans are on, if any.
    active_modes: tuple[str, ...]
    #: Whether the owner marker is on. Read since beta.19, and the only positive
    #: evidence that Alpha EMS armed what is running. ``None`` when the marker
    #: entity does not exist, which is not the same as "off": a missing marker
    #: means ownership cannot be established at all.
    owner_marker: bool | None = None
    #: Whether the charge family's dead-man timer is running, and when it ends.
    #:
    #: **Read since beta.24, and read for one reason: to check a claim instead of
    #: trusting it.** A run continues only because each refresh re-arms it, and
    #: whether re-activating an already-active dispatch refreshes that timer is a
    #: property of the control surface rather than of this integration. With
    #: ``finishes_at`` in hand the controller compares one refresh against the
    #: next and *knows*, rather than assuming and finding out when a charge stops
    #: early.
    #:
    #: ``None`` for either field means the timer could not be read, which is
    #: treated as "no evidence it advanced" rather than as agreement.
    charge_timer_active: bool | None = None
    charge_timer_finishes_at: datetime | None = None
    # --- the Dispatch surface, read back -------------------------------------
    #
    # **Read since beta.25, and read because ownership now depends on it.** The
    # signed power is the only place direction lives on this surface, so a
    # readback that did not carry it could not tell an owned charge from somebody
    # else's discharge.
    #
    #: Whether the Dispatch enable helper is on. ``None`` when it cannot be read,
    #: which is no evidence rather than agreement.
    dispatch_enabled: bool | None = None
    #: The selected mode, matched against the labels this integration knows.
    #: ``None`` for a label we have no name for -- which is a mode we cannot own.
    dispatch_selected_mode: int | None = None
    #: The commanded signed power, kW. Negative charges, positive discharges.
    dispatch_setpoint_kw: float | None = None
    dispatch_cutoff_percent: float | None = None
    dispatch_duration_minutes: float | None = None
    #: Whether photovoltaic production is enabled during the dispatch.
    dispatch_pv_enabled: bool | None = None
    #: Model and firmware of the inverter device, from the device registry
    #: (``model``, ``sw_version``). ``None`` when not recorded, which makes the
    #: extended dispatch gate refuse.
    inverter_model: str | None = None
    inverter_firmware: str | None = None
    #: The Dispatch dead-man, read rather than assumed.
    dispatch_timer_active: bool | None = None
    dispatch_timer_finishes_at: datetime | None = None
    #: The conflicting families currently on, by name. Read for the pre-arm gate,
    #: and never written -- standing down is the response, not switching them off.
    conflicting_active: tuple[str, ...] = ()
    #: The marker as a typed state, for diagnosis rather than for attribution.
    #: Beside :attr:`owner_marker` rather than replacing it -- ownership is still
    #: computed from the boolean, and beta.25 does not change that arithmetic.
    owner_marker_state: str = MARKER_ABSENT

    @property
    def marker_present(self) -> bool:
        """Return whether the marker entity exists to be read."""
        return self.owner_marker is not None

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form."""
        return {
            "dispatch_active": self.dispatch_active,
            "dispatch_start": self.dispatch_start,
            "dispatch_mode": self.dispatch_mode,
            "dispatch_power_w": self.dispatch_power_w,
            "dispatch_soc_percent": self.dispatch_soc_percent,
            "dispatch_time_s": self.dispatch_time_s,
            "active_modes": list(self.active_modes[:MAX_CONTROL_EVENTS_REPORTED]),
            "owner_marker": self.owner_marker,
            "owner_marker_state": self.owner_marker_state,
            "owner_marker_entity": BOOLEAN_EXECUTION_OWNER,
            "owner_marker_rule": (
                "absent means the helper does not exist, which is not off: "
                "without it ownership cannot be established at all, so the "
                "capability reports it missing and no charge may be armed"
            ),
            "charge_timer_active": self.charge_timer_active,
            "charge_timer_finishes_at": (
                None
                if self.charge_timer_finishes_at is None
                else self.charge_timer_finishes_at.isoformat()
            ),
            "charge_timer_entity": CHARGE_FAMILY.timer,
            "dispatch_enabled": self.dispatch_enabled,
            "dispatch_selected_mode": self.dispatch_selected_mode,
            "dispatch_setpoint_kw": self.dispatch_setpoint_kw,
            "dispatch_cutoff_percent": self.dispatch_cutoff_percent,
            "dispatch_duration_minutes": self.dispatch_duration_minutes,
            "dispatch_pv_enabled": self.dispatch_pv_enabled,
            "inverter_model": self.inverter_model,
            "inverter_firmware": self.inverter_firmware,
            "dispatch_timer_active": self.dispatch_timer_active,
            "dispatch_timer_finishes_at": (
                None
                if self.dispatch_timer_finishes_at is None
                else self.dispatch_timer_finishes_at.isoformat()
            ),
            "dispatch_timer_entity": DISPATCH_TIMER,
            "conflicting_active": list(self.conflicting_active),
            "dispatch_sign_rule": (
                "negative charges and positive discharges. the opposite "
                "convention from the helper families, which take a positive "
                "magnitude and carry direction in which family was written"
            ),
            "charge_timer_rule": (
                "the device dead-man, read rather than assumed. a sustaining "
                "re-arm must move finishes_at forward; if it does not, the run "
                "is ending whatever the controller believes, so it is stopped "
                "deliberately instead of silently"
            ),
            # Ownership of a *running* dispatch, from the marker alone. The
            # controller requires a matching causal record on top of this before
            # it will act, so this field is evidence rather than a verdict.
            "owned": bool(self.dispatch_active and self.owner_marker),
            "ownership_provable": OWNERSHIP_PROVABLE,
            "ownership_note": (
                "the vendor surface still records no writer, so parameters are "
                "never evidence. since beta.19 ownership rests on a marker "
                "outside that surface plus a persisted causal record, and both "
                "are required -- a dispatch running without the marker is "
                "someone else's and is never modified, reset or cancelled"
            ),
        }


@callback
def _state_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """Return an entity's state string, or ``None`` when it does not exist."""
    state = hass.states.get(entity_id)
    return None if state is None else state.state


@callback
def _boolean_state(hass: HomeAssistant, entity_id: str) -> bool | None:
    """Return whether a boolean helper is on, or ``None`` if unreadable."""
    state = _state_of(hass, entity_id)
    if state is None or state in _UNUSABLE_STATES:
        return None
    return state == STATE_ON


@callback
def conflicting_families_active(hass: HomeAssistant) -> tuple[str, ...]:
    """Return the names of the conflicting families that are currently on.

    **All six the vendor automation disables**, read so Alpha EMS can stand down
    rather than let ``AlphaESS Dispatch`` silently switch off a feature the user
    chose. Read only: nothing here is ever written.
    """
    return tuple(
        name
        for name, entity in CONFLICTING_FAMILIES
        if _state_of(hass, entity) == STATE_ON
    )


def _scheduled_time(hass: HomeAssistant, entity_id: Any) -> time | None:
    """Return the wall-clock time an entity holds, or ``None`` when unusable."""
    if not entity_id:
        return None
    state = _state_of(hass, str(entity_id))
    if state is None:
        return None
    return dt_util.parse_time(state)


@callback
def scheduled_conflicts_active(
    hass: HomeAssistant, options: Mapping[str, Any] | None
) -> tuple[str, ...]:
    """Return ``scheduled_charge`` / ``scheduled_discharge`` for active windows.

    Read only, and off unless ``schedule_enabled`` is set. A missing, unavailable
    or unparsable entity gives no conflict.
    """
    if not options or not options.get(CONF_SCHEDULE_ENABLED):
        return ()
    now = dt_util.now()
    found: list[str] = []
    for name, start_key, stop_key in (
        ("scheduled_charge", CONF_SCHEDULE_CHARGE_START, CONF_SCHEDULE_CHARGE_STOP),
        (
            "scheduled_discharge",
            CONF_SCHEDULE_DISCHARGE_START,
            CONF_SCHEDULE_DISCHARGE_STOP,
        ),
    ):
        start = _scheduled_time(hass, options.get(start_key))
        stop = _scheduled_time(hass, options.get(stop_key))
        if start is None or stop is None:
            continue
        if schedule_window_active(True, [(start, stop)], now):
            found.append(name)
    return tuple(found)


@callback
def read_dispatch_mode_options(hass: HomeAssistant) -> tuple[str, ...] | None:
    """Return the options the dispatch mode select offers, or ``None``.

    ``None`` means unreadable (no entity, no ``options`` attribute, or a malformed
    one); callers then resolve no labels, so no mode is sendable.
    """
    try:
        state = hass.states.get(DISPATCH_MODE_SELECT)
        raw = None if state is None else state.attributes.get("options")
    except Exception:
        return None
    if isinstance(raw, list | tuple) and all(isinstance(o, str) for o in raw):
        return tuple(raw)
    return None


@callback
def read_dispatch_mode_labels(hass: HomeAssistant) -> Mapping[int, str]:
    """Return the mode labels the select really offers (empty when unreadable)."""
    return resolve_mode_labels(read_dispatch_mode_options(hass))


@callback
def dispatch_mode_of(label: str | None) -> int | None:
    """Return the mode number a package label names, or ``None``.

    The labels this integration knows match exactly. Otherwise the trailing
    ``(n)`` is accepted, but only when ``n`` belongs to a known mode (the keys of
    the gated and the executable label tables), so the select's own spelling of a
    known mode is recognised. A number outside those modes is never accepted: a
    label we have no mode for is one we cannot claim to own.
    """
    if label is None:
        return None
    known_labels = {**GATED_DISPATCH_MODE_LABELS, **DISPATCH_MODE_LABELS}
    for mode, known in known_labels.items():
        if label == known:
            return mode
    match = re.match(RECOGNITION_MODE_LABEL_PATTERN, label)
    if match is not None and int(match.group(1)) in known_labels:
        return int(match.group(1))
    return None


@callback
def dispatch_readback_compatible(
    snapshot: DeviceSnapshot, *, expected_mode: int, expected_sign: int
) -> bool:
    """Return whether the running Dispatch matches what we believe we armed.

    **Mode *and* sign, and the sign is the half a helper-family check could not
    express.** On this surface direction is a signed number rather than a choice
    of entity, so a readback agreeing on mode alone would call somebody else's
    discharge our charge.

    Fails closed on anything unreadable: no evidence is not agreement.
    """
    if snapshot.dispatch_selected_mode != expected_mode:
        return False
    setpoint = snapshot.dispatch_setpoint_kw
    if setpoint is None:
        return False
    if setpoint == 0.0:
        # Zero is a value we legitimately command -- the direction gate produces
        # it -- and it is compatible with either sign because it asserts neither.
        return True
    return (setpoint < 0.0) == (expected_sign < 0)


@callback
def marker_state(hass: HomeAssistant) -> str:
    """Return the owner marker's state as one of :data:`MARKER_STATES`.

    **Four distinguishable facts, because beta.24 had one boolean and it hid the
    fault.** ``owner_marker`` was ``None`` for a missing helper and ``False`` for
    one that is off, and every reader that mattered treated both as "not ours" --
    which is correct for attribution and useless for diagnosis. A user whose
    charge never owned anything needs to be told the helper does not exist, not
    that a marker is off.

    Never ``unverified``: that state is a property of a *write*, not of a reading,
    and only the staged arm can observe it.
    """
    state = hass.states.get(BOOLEAN_EXECUTION_OWNER)
    if state is None:
        return MARKER_ABSENT
    if state.state in _UNUSABLE_STATES:
        return MARKER_UNAVAILABLE
    return MARKER_ON if state.state == STATE_ON else MARKER_OFF


@callback
def _numeric_state(hass: HomeAssistant, entity_id: str) -> float | None:
    """Return an entity's state as a finite number, or ``None``."""
    return parse_numeric(_state_of(hass, entity_id))


@callback
def discover(hass: HomeAssistant) -> DeviceCapability:
    """Report which parts of the control surface are present and usable.

    Absence is a finding, not a failure: this integration must load and keep
    learning on an installation that has no control surface at all, so nothing
    here raises and nothing here requires the package to exist.
    """
    missing: list[str] = []
    unusable: list[str] = []
    for entity_id in REQUIRED_ENTITIES:
        state = _state_of(hass, entity_id)
        if state is None:
            missing.append(entity_id)
        elif state in _UNUSABLE_STATES:
            unusable.append(entity_id)

    failsafe = _state_of(hass, AUTOMATION_DISPATCH_RESET_FULL)
    monitor = _state_of(hass, AUTOMATION_HOLD_MONITOR)

    return DeviceCapability(
        missing=tuple(missing),
        unavailable=tuple(unusable),
        # Present *and* switched on. An automation that exists but is off will
        # not clear a dispatch after a restart, which is the one thing this
        # integration is relying on it for.
        failsafe_available=failsafe == STATE_ON,
        failsafe_state=failsafe,
        hold_monitor_available=monitor == STATE_ON,
        excess_export_active=_state_of(hass, BOOLEAN_EXCESS_EXPORT) == STATE_ON,
        peak_shaving_active=_state_of(hass, BOOLEAN_PEAK_SHAVING) == STATE_ON,
        excess_export_state=_state_of(hass, BOOLEAN_EXCESS_EXPORT),
        peak_shaving_state=_state_of(hass, BOOLEAN_PEAK_SHAVING),
        max_feed_to_grid_percent=_numeric_state(hass, SENSOR_MAX_FEED_TO_GRID),
    )


@callback
def _inverter_identity(hass: HomeAssistant) -> tuple[str | None, str | None]:
    """Model and firmware from the registry entry of the inverter device.

    The device is the one that owns the core integration's dispatch-start sensor.
    Anything missing or unreadable gives ``None``, which the gate refuses.
    """
    try:
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        entity = er.async_get(hass).async_get(SENSOR_DISPATCH_START)
        if entity is None or not entity.device_id:
            return None, None
        device = dr.async_get(hass).async_get(entity.device_id)
        if device is None:
            return None, None
        model = str(device.model or "").strip() or None
        firmware = str(device.sw_version or "").strip() or None
        return model, firmware
    except Exception:
        return None, None


def read_snapshot(
    hass: HomeAssistant, options: Mapping[str, Any] | None = None
) -> DeviceSnapshot:
    """Read back what the inverter is currently doing.

    With ``options`` carrying the inverter time-schedule settings, an active
    window is appended to ``conflicting_active``. Without them nothing changes.
    """
    start = _numeric_state(hass, SENSOR_DISPATCH_START)
    inverter_model, inverter_firmware = _inverter_identity(hass)
    active_modes = tuple(
        family.activate
        for family in (DISCHARGE_FAMILY, CHARGE_FAMILY)
        if _state_of(hass, family.activate) == STATE_ON
    )
    # A dispatch counts as running if the register says so *or* an activation
    # boolean is on. The two can disagree for a second or two while the control
    # surface settles, and during that window the safe reading is the pessimistic
    # one.
    marker = _state_of(hass, BOOLEAN_EXECUTION_OWNER)
    dispatch_timer = hass.states.get(DISPATCH_TIMER)
    dispatch_running = (
        None if dispatch_timer is None else dispatch_timer.state == "active"
    )
    dispatch_finishes = (
        None
        if dispatch_timer is None
        else instant_of(dispatch_timer.attributes.get("finishes_at"))
    )
    timer_state = hass.states.get(CHARGE_FAMILY.timer)
    timer_active = None if timer_state is None else timer_state.state == "active"
    finishes_at = None
    if timer_state is not None:
        finishes_at = instant_of(timer_state.attributes.get("finishes_at"))
    return DeviceSnapshot(
        dispatch_active=bool(start) or bool(active_modes),
        dispatch_start=start,
        dispatch_mode=_numeric_state(hass, SENSOR_DISPATCH_MODE),
        dispatch_power_w=_numeric_state(hass, SENSOR_DISPATCH_ACTIVE_POWER),
        dispatch_soc_percent=_numeric_state(hass, SENSOR_DISPATCH_SOC),
        dispatch_time_s=_numeric_state(hass, SENSOR_DISPATCH_TIME),
        active_modes=active_modes,
        # ``None`` when the helper does not exist. Absent is not off: without the
        # marker there is no way to establish ownership, and the controller must
        # treat a running dispatch as foreign rather than assume it is free.
        owner_marker=None if marker is None else marker == STATE_ON,
        charge_timer_active=timer_active,
        charge_timer_finishes_at=finishes_at,
        owner_marker_state=marker_state(hass),
        dispatch_enabled=_boolean_state(hass, DISPATCH_ENABLE),
        dispatch_selected_mode=dispatch_mode_of(_state_of(hass, DISPATCH_MODE_SELECT)),
        dispatch_setpoint_kw=_numeric_state(hass, DISPATCH_POWER),
        dispatch_cutoff_percent=_numeric_state(hass, DISPATCH_CUTOFF_SOC),
        dispatch_duration_minutes=_numeric_state(hass, DISPATCH_DURATION),
        dispatch_pv_enabled=_boolean_state(hass, DISPATCH_PV_SWITCH),
        inverter_model=inverter_model,
        inverter_firmware=inverter_firmware,
        dispatch_timer_active=dispatch_running,
        dispatch_timer_finishes_at=dispatch_finishes,
        conflicting_active=conflicting_families_active(hass)
        + scheduled_conflicts_active(hass, options),
    )


@dataclass(frozen=True)
class GateResult:
    """Whether the extended dispatch features may be used, and why not."""

    open: bool
    reason: str


def parse_extended_allowlist(raw: str | None) -> frozenset[tuple[str, str]]:
    """Parse comma-separated ``model|firmware`` entries; malformed ones are dropped."""
    entries: set[tuple[str, str]] = set()
    for item in str(raw or "").split(","):
        model, sep, firmware = item.partition("|")
        model, firmware = model.strip().casefold(), firmware.strip().casefold()
        if sep and model and firmware:
            entries.add((model, firmware))
    return frozenset(entries)


def mode1_gate(
    recognition: RecognitionReport | None,
    snapshot: DeviceSnapshot | None,
    shadow_evidence_ok: bool = False,
    *,
    require_shadow_evidence: bool = True,
) -> GateResult:
    """Decide whether mode 1 (PV-only charge) may be used.

    Pure and fail closed: ``None`` or unreadable input means refuse, and the only
    ``open`` return is after every condition held, shadow evidence included unless
    ``require_shadow_evidence`` is False (active control mode). Reads
    neither the allowlist option nor the last PV command; writes nothing.
    """
    if recognition is None or not recognition.recognised:
        return GateResult(False, "not_recognised")
    if snapshot is None:
        return GateResult(False, "snapshot_unavailable")
    if (
        snapshot.dispatch_enabled is None
        or snapshot.dispatch_selected_mode is None
        or snapshot.dispatch_pv_enabled is None
        or snapshot.owner_marker is None
    ):
        return GateResult(False, "helper_entity_missing")
    if require_shadow_evidence and not shadow_evidence_ok:
        return GateResult(False, "shadow_evidence_missing")
    return GateResult(True, "open")


def pv_switch_gate(
    mode1: GateResult,
    snapshot: DeviceSnapshot | None,
    last_pv_command: bool | None,
) -> GateResult:
    """Decide whether the PV switch (curtail, PV off) may be used.

    Pure and fail closed. It is the mode-1 flag plus the PV read-back condition:
    an unreadable read-back refuses, and so does a recorded ``last_pv_command``
    that differs from the read-back. With no command history the flag does not
    close on that account (requiring a recorded command before the first command
    could be sent would be a deadlock); the first-use procedure is defined
    elsewhere. Reads nothing and writes nothing.
    """
    if not mode1.open:
        return GateResult(False, "mode1_closed")
    if snapshot is None or snapshot.dispatch_pv_enabled is None:
        return GateResult(False, "pv_switch_readback_unavailable")
    if last_pv_command is not None and snapshot.dispatch_pv_enabled != last_pv_command:
        return GateResult(False, "pv_switch_readback_mismatch")
    return GateResult(True, "open")


@callback
def steps_outside_capability(steps: tuple[CommandStep, ...]) -> tuple[str, ...]:
    """Return the entity ids this release may not write, in order.

    Built from :data:`CONTROL_EXECUTABLE_ACTIONS` rather than from a hardcoded
    family, so widening the barrier later widens this with it and cannot leave a
    stale interlock behind. The owner marker is always permitted: it is not a
    direction, it is how a direction becomes attributable, and releasing it is the
    one write that is safe without a claim.
    """
    permitted = {BOOLEAN_EXECUTION_OWNER}
    for action in CONTROL_EXECUTABLE_ACTIONS:
        family = FAMILIES.get(action)
        if family is not None:
            permitted.update(family.entities)
    # **The Dispatch surface is permitted by entity and constrained by value.**
    # Direction on this surface is a signed *number*, not a choice of entity, so
    # an entity subset test cannot express charge-only here at all -- that is
    # :func:`dispatch_refusal`'s job, and it is checked beside this one rather
    # than instead of it. Gated on the mode barrier so emptying that constant
    # closes this surface too, and cannot leave a stale interlock behind.
    if CONTROL_EXECUTABLE_DISPATCH_MODES:
        permitted.update(DISPATCH_ENTITIES)
    return tuple(step.entity_id for step in steps if step.entity_id not in permitted)


# Helper entity -> the Home Assistant automation (mode ``single``) that its state
# change starts. A second change while that automation still runs is refused by
# Home Assistant with "Already running", so the guard keeps the helper held until
# the automation is idle again (#4780).
HELPER_TRIGGERED_AUTOMATIONS: dict[str, str] = {
    DISPATCH_POWER: "automation.alphaess_update_dispatch_power",
    DISPATCH_DURATION: "automation.alphaess_update_force_charging_duration_2",
}
# The automation starts within milliseconds of the state change (logbook: ~1.5 ms),
# so no idle read is trusted before this grace. Measured runs lasted at least
# 2.63 s, so the hold is bounded generously, and always released.
WRITE_SETTLE_GRACE_S = 0.3
WRITE_SETTLE_POLL_S = 0.25
WRITE_SETTLE_TIMEOUT_S = 10.0


class ControlWriteGuard:
    """Per-entity write registry for option ``serialize_control_writes``.

    Two things are held, and both count in ``skipped``:

    * ``in_flight``: an entity whose own service call is still awaited. A second
      step for it is skipped (not queued); the next tick re-plans and writes the
      then-current setpoint, so no stale value is replayed.
    * ``held``: a helper entity (see ``HELPER_TRIGGERED_AUTOMATIONS``) whose
      state change started a ``single``-mode automation that is still running.
      The write returns when the state is set, but the automation runs on, so a
      second write would be refused with "Already running". A step for a held
      entity is *queued, latest wins* in ``pending`` and sent once the automation
      is idle (bounded by ``WRITE_SETTLE_TIMEOUT_S``): the final setpoint is
      never lost.

    ``skipped`` counts every write that arrived while its entity was in flight or
    held and was therefore not sent at that moment.
    """

    def __init__(self, sleep: Callable[[float], Any] = asyncio.sleep) -> None:
        self.in_flight: set[str] = set()
        self.skipped = 0
        self.held: set[str] = set()
        self.pending: dict[str, tuple[str, str, dict[str, Any], Any]] = {}
        self.sleep = sleep
        self.tasks: set[asyncio.Task[None]] = set()


def _automation_running(hass: HomeAssistant, automation_id: str) -> bool:
    state = hass.states.get(automation_id)
    if state is None:
        return False
    try:
        return int(state.attributes.get("current") or 0) > 0
    except (TypeError, ValueError):
        return False


async def _send_write(
    hass: HomeAssistant,
    domain: str,
    service: str,
    data: dict[str, Any],
    context_registry: OwnContextRegistry | None,
) -> None:
    if context_registry is None:
        await hass.services.async_call(domain, service, data, blocking=True)
    else:
        await hass.services.async_call(
            domain,
            service,
            data,
            blocking=True,
            context=context_registry.new_context(),
        )


async def _hold_until_idle(
    hass: HomeAssistant, guard: ControlWriteGuard, entity_id: str, automation_id: str
) -> None:
    """Hold ``entity_id`` until its automation is idle, then flush the latest write."""
    try:
        while True:
            waited = WRITE_SETTLE_GRACE_S
            await guard.sleep(WRITE_SETTLE_GRACE_S)
            while waited < WRITE_SETTLE_TIMEOUT_S and _automation_running(
                hass, automation_id
            ):
                await guard.sleep(WRITE_SETTLE_POLL_S)
                waited += WRITE_SETTLE_POLL_S
            pending = guard.pending.pop(entity_id, None)
            if pending is None:
                return
            try:
                await _send_write(hass, *pending)
            except Exception:  # a failed flush must free the entity
                _LOGGER.warning("Held control write to %s failed", entity_id)
                return
    finally:
        guard.pending.pop(entity_id, None)
        guard.held.discard(entity_id)


async def async_execute(
    hass: HomeAssistant,
    steps: tuple[CommandStep, ...],
    *,
    intent: str | None = None,
    context_registry: OwnContextRegistry | None = None,
    extended_open: bool = False,
    pv_switch_open: bool = False,
    outage_active: bool = False,
    write_guard: ControlWriteGuard | None = None,
) -> int:
    """Send a planned command, and return how many steps were sent.

    ``write_guard`` (option ``serialize_control_writes``, on by default; ``None``
    = no guard)
    skips and counts a step whose entity has a write still in flight, and queues
    (latest wins) and counts a step for a helper whose triggered automation is
    still running; the entity is released in a ``finally``, so a failing or
    cancelled write frees it.

    ``outage_active`` is the outage gate: while true every step set except the
    stop set and the cleanup set is refused before any service call. It does not
    depend on the executor wiring constant.

    ``extended_open`` is the result of :func:`mode1_gate`; it defaults
    to closed, and only while it is true may mode 1 (PV-only charge) be sent.
    ``pv_switch_open`` is the result of :func:`pv_switch_gate`; it defaults to
    closed, and only while it is true may the PV switch be turned off.

    **Never reached in this release.** The pipeline refuses first, and this
    refuses again: the barrier is checked here so that the only way to command an
    inverter is to change a constant in a source file, not to make a mistake in a
    call site.

    The order the steps arrive in is the order they are sent, and the planner
    guarantees the activation boolean is last -- so an interruption partway
    through leaves inert parameters rather than a half-formed command.

    **Two refusals, and the second is the one that matters in beta.24.** The first
    is the release barrier, unchanged. The second is a subset test on the entity
    ids: the only *helper* entities this release may write are the charge family and
    the owner marker. It reads no action field and trusts no caller, which is why it
    survives a defect upstream -- a helper-family discharge that somehow reaches here
    names discharge entities, and naming them is enough to be refused.

    **That sentence said "this release charges" until beta.42, and had been wrong
    since beta.27.** An admitted ``net_export`` does execute, and it does so without
    contradicting anything here: direction on the Dispatch surface is a signed
    *number*, not a choice of entity, so an entity subset test cannot express a
    direction on it at all. Dispatch is permitted by entity and constrained by
    value, in :func:`dispatch_refusal`, checked beside this one. The force-charging
    and force-discharging helper families are never written for either intent.
    """
    if not CONTROL_EXECUTION_AVAILABLE:
        raise ControlExecutionUnavailable(
            "control execution is not available in this release; the whole "
            "pipeline is built and validated, but no command may reach the "
            "inverter until ownership and continuation are resolved"
        )
    if outage_active and not is_stop_or_cleanup_steps(steps):
        raise ControlActionNotPermitted(
            CONTROL_REFUSE_OUTAGE_ACTIVE, tuple(step.entity_id for step in steps)
        )
    outside = steps_outside_capability(steps)
    if outside:
        raise ControlActionNotPermitted(CONTROL_REFUSE_ACTION_NOT_EXECUTABLE, outside)
    # **The legacy Force Charging family is never armed. #3026.** The subset test
    # above still permits its entities, because stopping an older run has to be
    # able to zero its parameters and switch it off. Arming it is another matter:
    # Dispatch mode 2 is the only live actuator. An arm always ends in a turn-on of
    # the activation boolean, so a step list that holds one is refused whole, before
    # its parameters are written either.
    if any(
        step.service == "turn_on"
        and step.entity_id in (CHARGE_FAMILY.activate, CHARGE_FAMILY.hold)
        for step in steps
    ):
        raise ControlActionNotPermitted(
            CONTROL_REFUSE_ACTION_NOT_EXECUTABLE,
            tuple(s.entity_id for s in steps if s.entity_id in CHARGE_FAMILY.entities),
        )
    # The value half of the same boundary: a positive dispatch power or a mode
    # outside the executable set, refused here whatever built the list.
    refusal = dispatch_refusal(
        intent,
        steps,
        extended_open=extended_open,
        pv_switch_open=pv_switch_open,
        mode_labels=read_dispatch_mode_labels(hass),
    )
    if refusal is not None:
        raise ControlActionNotPermitted(
            refusal, tuple(step.entity_id for step in steps)
        )

    sent = 0
    for step in steps:
        # Test-only seam, after both refusal checks: identity in production.
        domain, service, entity_id = resolve_step(
            step.domain, step.service, step.entity_id
        )
        data: dict[str, Any] = {"entity_id": entity_id}
        if step.value is not None:
            data["value"] = step.value
        if step.option is not None:
            data["option"] = step.option
        if write_guard is not None:
            if entity_id in write_guard.in_flight:
                write_guard.skipped += 1
                _LOGGER.debug("Control write to %s skipped: one in flight", entity_id)
                continue
            if entity_id in write_guard.held:
                write_guard.skipped += 1
                write_guard.pending[entity_id] = (
                    domain,
                    service,
                    data,
                    context_registry,
                )
                _LOGGER.debug("Control write to %s queued: automation busy", entity_id)
                continue
            write_guard.in_flight.add(entity_id)
        try:
            await _send_write(hass, domain, service, data, context_registry)
        finally:
            if write_guard is not None:
                write_guard.in_flight.discard(entity_id)
        automation_id = HELPER_TRIGGERED_AUTOMATIONS.get(entity_id)
        if (
            write_guard is not None
            and automation_id is not None
            and hass.states.get(automation_id) is not None
        ):
            write_guard.held.add(entity_id)
            task = hass.async_create_background_task(
                _hold_until_idle(hass, write_guard, entity_id, automation_id),
                f"alpha_ems_manager hold {entity_id}",
            )
            write_guard.tasks.add(task)
            task.add_done_callback(write_guard.tasks.discard)
        sent += 1
    _LOGGER.debug("Control command sent as %d steps", sent)
    return sent


@dataclass(frozen=True)
class PvCurtailIntent:
    """Cap PV production at ``limit_w`` watts."""

    limit_w: float


def pv_curtail_permission(
    mode: str,
    permit_pv_curtail: bool,
    owner: str,
    safety: PermissionSafety,
    gate: GateResult,
) -> Permission:
    """May the PV limit be written now?

    Same precedence as every other write (mode, permit, owner, safety), with the
    extended-dispatch gate as the capability: a closed gate is
    ``capability_not_available``. Curtailing stops PV from charging the battery,
    so below the effective reserve floor it is refused as well.
    """
    return decide_permission(
        mode,
        permit_pv_curtail,
        replace(safety, capability_available=gate.open),
        owner,
    )


class PvCurtailActuator:
    """``DeviceActuator`` for the PV production limit (curtail).

    Pure of Home Assistant: the caller supplies how to read and write the limit
    in watts. The limit before the first curtail write is remembered and put back
    by :meth:`restore`, which is also the fallback after a failed verify.
    """

    def __init__(
        self,
        read_limit: Callable[[], float | None],
        write_limit: Callable[[float], None],
        min_w: float = 0.0,
        max_w: float | None = None,
    ) -> None:
        self._read = read_limit
        self._write = write_limit
        self._caps = Capabilities(min_w, max_w)
        self._previous: float | None = None

    def capabilities(self) -> Capabilities:
        return self._caps

    def read_state(self) -> float | None:
        return self._read()

    def plan_commands(self, intent: PvCurtailIntent) -> Sequence[Command]:
        return [Command("pv_limit_w", float(intent.limit_w))]

    def apply(self, commands: Sequence[Command]) -> None:
        if self._previous is None:
            self._previous = self._read()
        for command in commands:
            self._write(command.value)

    def verify(self, commands: Sequence[Command], state: float | None) -> list[float]:
        # An unreadable limit cannot confirm anything: fail the read-back.
        return [] if state is None else [state for _ in commands]

    def restore(self) -> None:
        """Put the limit back to what it was before curtailing (no-op if none)."""
        if self._previous is None:
            return
        self._write(self._previous)
        self._previous = None

    def fallback(self) -> None:
        self.restore()


def battery_permission(
    mode: str,
    permit_battery: bool,
    owner: str,
    safety: PermissionSafety,
) -> Permission:
    """May the battery be written now? Mode, permit, owner, safety in that order.

    ``safety.reserve_floor_kwh`` is the effective floor (the raised one wins).
    ``trial`` and ``off`` never allow a write; a foreign or manual owner never
    does either.
    """
    return decide_permission(mode, permit_battery, safety, owner)


class AlphaEssActuator:
    """``DeviceActuator`` around the existing AlphaESS write path.

    Pure of Home Assistant: ``send`` hands the planned steps to
    :func:`async_execute` (the single service call site, which keeps both
    refusals: the capability subset and :func:`dispatch_refusal`), and ``read``
    returns the observed value per entity id. Nothing here widens what may be
    written: ``charge`` and an admitted ``net_export`` discharge only.
    """

    def __init__(
        self,
        steps: Sequence[CommandStep],
        send: Callable[[tuple[CommandStep, ...]], None],
        read: Callable[[], dict[str, float] | None],
        reset: Callable[[], None] | None = None,
    ) -> None:
        self._steps = tuple(steps)
        self._send = send
        self._read = read
        self._reset = reset

    def capabilities(self) -> Capabilities:
        # The hard limits live in the refusal checks of async_execute.
        return Capabilities()

    def read_state(self) -> dict[str, float] | None:
        return self._read()

    def plan_commands(self, intent: Any) -> Sequence[Command]:
        return [
            Command(step.entity_id, float(step.value))
            for step in self._steps
            if step.value is not None
        ]

    def apply(self, commands: Sequence[Command]) -> None:
        self._send(self._steps)

    def verify(
        self, commands: Sequence[Command], state: dict[str, float] | None
    ) -> list[float]:
        # An unreadable or incomplete read-back cannot confirm anything.
        if state is None or any(c.target not in state for c in commands):
            return []
        return [state[c.target] for c in commands]

    def fallback(self) -> None:
        """Reset, only when the caller proved ownership and supplied ``reset``."""
        if self._reset is not None:
            self._reset()


def actuate_battery(
    actuator: AlphaEssActuator,
    permission: Permission,
    report: Callable[[WriteResult], None],
    *,
    clock: Callable[[float], Any],
) -> WriteResult:
    """Run one battery actuation and report its ``WriteResult`` to the ledger."""
    result = run_actuation(actuator, None, permission, clock=clock)
    report(result)
    return result
