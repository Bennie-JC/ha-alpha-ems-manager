"""Walk the whole options flow: every step opens, saves stably and writes nothing.

For every ``async_step_*`` of ``AlphaEmsOptionsFlow`` the walk opens the step,
serialises the form like the frontend, submits its current values unchanged and
follows chained forms until the entry is saved. It then checks, on synthetic data
only, that

* no hop reports an error and the step shows its own form first,
* the saved options are stable (see ``_drift``) and a second identical save
  changes nothing at all, and
* no service call reached an inverter: every ``hass.services.async_call`` seen
  during the walk (including the reload a save triggers) is one an unchanged
  reload makes as well.

The walk only observes. It never sets a discharge cutoff or floor.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import config_flow
from custom_components.alpha_ems_manager.config_flow import (
    ADVANCED_MENU_STEPS,
    OPTIONS_CATEGORIES,
    AlphaEmsOptionsFlow,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_CONTRACT_ID,
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_SUPPLIER_ID,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Registry,
    next_profile_after,
    profile_at,
)
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
    async_load_registry,
)
from custom_components.alpha_ems_manager.option_provenance import VALUE_ORIGIN_KEY

from .tariff_clock import pinned_2026_clock  # noqa: F401
from .test_options_form_serialisation import (
    NAVIGATION_STEPS,
    REDIRECTS,
    _apply_shape,
    _defaults,
    _open,
    _serialise,
)

pytestmark = pytest.mark.usefixtures("pinned_2026_clock")

#: Shapes of the synthetic entry the walk runs for (both exist in ``SHAPES``).
WALK_SHAPES = ("frank_none", "two_frank_unstored")

#: Every step the walk covers. The coverage guard compares this with the steps
#: the flow class really defines, so a new ``async_step_*`` fails until it is
#: added here and walked.
WALKED_STEPS = frozenset(
    {
        "advanced",
        "airco",
        "battery",
        "boiler",
        "climate_automation",
        "control",
        "control_mode",
        "control_targets",
        "economics",
        "emergency",
        "energy",
        "ev",
        "grid",
        "outage_priorities",
        "preferences",
        "room_settings",
        "solar",
        "supplier",
        "supplier_advanced",
        "supplier_terms",
        "supplier_terms_next",
    }
)

#: ``{step: reason}`` for steps the unchanged-save walk cannot cover. The room
#: steps came with #3957 (ded3ed3); each one is proven in
#: ``tests/test_config_flow_rooms.py`` instead. A new step still fails the
#: coverage guard until it is walked or listed here with a reason.
NOT_WALKED_STEPS: dict[str, str] = {
    "rooms": "a menu, not a form (test_the_rooms_menu_lists_add_edit_remove)",
    "room_add": (
        "submitting the shown form unchanged has no name and is refused; a "
        "save always adds a room (test_add_room_needs_a_name, "
        "test_add_room_stores_every_field_and_keeps_other_options)"
    ),
    "room_edit": (
        "needs a stored room, else it returns to the rooms menu "
        "(test_edit_and_remove_without_rooms_return_to_the_menu)"
    ),
    "room_edit_details": (
        "only reachable after room_edit picked a stored room "
        "(test_edit_changes_one_room_and_leaves_the_rest_identical)"
    ),
    "room_remove": (
        "needs a stored room and a save always removes one "
        "(test_remove_keeps_the_other_rooms)"
    ),
}

#: Aliases that hand over to another page; they are walked too.
ALIAS_STEPS = ("heating", "ev_vehicle")

#: Steps only reachable from the supplier page (the supplier chain).
SUPPLIER_CHAIN = frozenset({"supplier_terms", "supplier_terms_next"})

#: ``{(step, key): reason}``. A drift is listed here only after it was recorded
#: as a finding for a separate issue. Starts empty so a surprise stays visible.
ALLOWED_OPTION_DRIFT: dict[tuple[str, str], str] = {
    **{
        (step, key): (
            "F-1: the page stores this default although the submitted form "
            "carried no value for it (recorded as a finding in the PR text)"
        )
        for step in ("ev", "ev_vehicle")
        for key in (
            "ev_min_soc",
            "ev_target_soc",
            "ev_charge_efficiency",
            "ev_phases",
        )
    },
    **{
        ("emergency", key): (
            "F-1: the page stores this default although the submitted form "
            "carried no value for it (recorded as a finding in the PR text)"
        )
        for key in (
            "emergency_target_normal",
            "emergency_target_winter",
            "emergency_target_elevated",
            "emergency_target_storm",
            "emergency_target_announced",
            "emergency_winter_start_month",
            "emergency_winter_end_month",
        )
    },
    ("battery", CONF_BATTERY_MIN_SOC_PERCENT): (
        "F-2: saving the battery page stores the form default of the minimum "
        "state of charge when none was stored (finding in the PR text); the "
        "value is a planning input read from the form, not set by this test"
    ),
    **{
        (step, "user_terms"): (
            "F-4: the supplier chain stores an all-empty user_terms record "
            "although nothing was typed (finding in the PR text)"
        )
        for step in ("supplier", "supplier_terms", "supplier_terms_next")
    },
    ("control", CONF_CONTROL_EXECUTION_ENABLED): (
        "F-3: saving the control page stores execution disabled when none was "
        "stored (finding in the PR text); the stored value is the off state"
    ),
}

#: Keys that name or switch what the EMS commands on the inverter side. A save
#: of any page must leave their stored values as they were.
INVERTER_FACING_KEYS: tuple[str, ...] = (
    *config_flow._CONTROL_TARGET_KEYS,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_CONTROL_EXECUTION_ENABLED,
)

_MAX_HOPS = 6


def derive_steps(flow_cls: type) -> set[str]:
    """Every ``async_step_<name>`` of ``flow_cls`` except ``init`` and navigation."""
    prefix = "async_step_"
    names = {n[len(prefix) :] for n in dir(flow_cls) if n.startswith(prefix)}
    return names - {"init"} - set(NAVIGATION_STEPS)


def uncovered_steps(flow_cls: type) -> set[str]:
    """Steps of ``flow_cls`` that the walk does not cover nor lists as unwalkable."""
    return derive_steps(flow_cls) - WALKED_STEPS - set(NOT_WALKED_STEPS)


def _is_empty(value: Any) -> bool:
    return value is None or value == ""


def _is_cleared(value: Any) -> bool:
    return _is_empty(value) or value == []


def _drift(
    step: str,
    before: dict[str, Any],
    after: dict[str, Any],
    payload: dict[str, Any],
) -> list[str]:
    """Pass-1 rules on the user-facing keys (``VALUE_ORIGIN_KEY`` is excluded).

    ``VALUE_ORIGIN_KEY`` is bookkeeping written by ``record_user_origins``; it
    is checked by the idempotence pass instead.
    """
    problems: list[tuple[str, str]] = []
    old = {k: v for k, v in before.items() if k != VALUE_ORIGIN_KEY}
    new = {k: v for k, v in after.items() if k != VALUE_ORIGIN_KEY}
    for key, value in old.items():
        if _is_empty(value):
            # The frontend drops empty fields, so the key may vanish.
            if key in new and not _is_empty(new[key]) and new[key] != value:
                problems.append((key, f"{key} changed from empty to {new[key]!r}"))
        elif key not in new:
            problems.append((key, f"{key} was lost (was {value!r})"))
        elif new[key] != value:
            problems.append((key, f"{key} changed {value!r} -> {new[key]!r}"))
    for key, value in new.items():
        if key in old:
            continue
        if _is_cleared(value):
            # Rule (d): the step stores a cleared marker for a field the
            # frontend dropped; that is the documented way to say "empty".
            continue
        if key not in payload or payload[key] != value:
            problems.append((key, f"new key {key} = {value!r} was not submitted"))
    return [
        f"{step}: {text}"
        for key, text in problems
        if (step, key) not in ALLOWED_OPTION_DRIFT
    ]


def _registry_pair(registry: Registry, today: date) -> tuple[str, str]:
    """A registry supplier and contract with a current and an upcoming profile."""
    for profile in registry.profiles:
        pair = (profile.supplier_id, profile.contract_id)
        if profile_at(registry, *pair, today) and next_profile_after(
            registry, *pair, today
        ):
            return pair
    pytest.fail("the tariff registry has no supplier with a current and next profile")


class _Spy:
    """Records ``(domain, service)`` of every ``hass.services.async_call``."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[tuple[str, str]] = []
        registry = hass.services
        original = type(registry).async_call
        calls = self.calls

        # ServiceRegistry uses __slots__, so the instance cannot be patched; wrap
        # the class method and record only calls on this hass's registry.
        async def _call(this: Any, domain: str, service: str, *args: Any, **kw: Any):
            if this is registry:
                calls.append((domain, service))
            return await original(this, domain, service, *args, **kw)

        self._patch = patch.object(type(registry), "async_call", _call)

    def __enter__(self) -> _Spy:
        self._patch.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._patch.stop()


async def _save_step(
    hass: HomeAssistant, entry: MockConfigEntry, step: str
) -> tuple[list[str], dict[str, Any]]:
    """Open ``step``, submit the shown values and follow the chain to the save.

    Returns the ``step_id`` of every shown form and the submitted payload
    (all hops merged).
    """
    first = "supplier" if step in SUPPLIER_CHAIN else step
    result = await _open(hass, entry.entry_id, first)
    seen: list[str] = []
    payload: dict[str, Any] = {}
    for _ in range(_MAX_HOPS):
        if result["type"] is FlowResultType.CREATE_ENTRY:
            await hass.async_block_till_done()
            return seen, payload
        assert result["type"] is FlowResultType.FORM, (step, result)
        assert not result.get("errors"), (step, result.get("errors"))
        seen.append(result["step_id"])
        hop = _defaults(_serialise(result))
        payload.update(hop)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], hop
        )
    pytest.fail(f"{step}: the flow did not save within {_MAX_HOPS} forms: {seen}")


def _user_keys(options: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    return {k: options.get(k) for k in keys if not _is_empty(options.get(k))}


async def _prepare(
    hass: HomeAssistant, entry: MockConfigEntry, step: str, shape: str
) -> None:
    await _apply_shape(hass, entry, shape)
    if step in SUPPLIER_CHAIN:
        supplier, contract = _registry_pair(
            await async_load_registry(hass), dt_util.now().date()
        )
        options = {
            **entry.options,
            CONF_SUPPLIER_ID: supplier,
            CONF_CONTRACT_ID: contract,
        }
        hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done()


async def _walk(
    hass: HomeAssistant, entry: MockConfigEntry, step: str, shape: str
) -> None:
    await _prepare(hass, entry, step, shape)

    # Baseline: what an unchanged reload calls on its own.
    with _Spy(hass) as baseline_spy:
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    setup_baseline = set(baseline_spy.calls)

    with _Spy(hass) as spy:
        before = dict(entry.options)
        seen1, payload1 = await _save_step(hass, entry, step)
        after1 = dict(entry.options)

        expected_first = REDIRECTS[step] if step in ALIAS_STEPS else (step,)
        if step in SUPPLIER_CHAIN:
            assert step in seen1, f"{step} was never shown as a form: {seen1}"
        else:
            assert seen1[0] in expected_first, (step, seen1)

        problems = _drift(step, before, after1, payload1)
        problems += [
            f"{step}: inverter-facing {k} changed"
            for k in INVERTER_FACING_KEYS
            if _user_keys(before, [k]) != _user_keys(after1, [k])
            and (step, k) not in ALLOWED_OPTION_DRIFT
        ]
        assert not problems, problems

        seen2, _ = await _save_step(hass, entry, step)
        after2 = dict(entry.options)
        assert seen2 == seen1
        assert after2 == after1, (
            step,
            {
                k: (after1.get(k), after2.get(k))
                for k in set(after1) | set(after2)
                if after1.get(k) != after2.get(k)
            },
        )

    extra = [c for c in spy.calls if c not in setup_baseline]
    assert not extra, f"{step}: service calls outside the reload baseline: {extra}"


@pytest.mark.parametrize("shape", WALK_SHAPES)
@pytest.mark.parametrize("step", sorted(WALKED_STEPS) + list(ALIAS_STEPS))
async def test_options_step_saves_stably_and_writes_nothing(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
    step: str,
    shape: str,
) -> None:
    await _walk(hass, setup_integration, step, shape)


def test_walk_covers_every_step_of_the_flow() -> None:
    assert uncovered_steps(AlphaEmsOptionsFlow) == set()
    assert derive_steps(AlphaEmsOptionsFlow) >= WALKED_STEPS


def test_unwalked_steps_exist_and_are_not_walked() -> None:
    # A stale entry (a removed step) or one that is also walked is a mistake.
    assert derive_steps(AlphaEmsOptionsFlow) >= set(NOT_WALKED_STEPS)
    assert not WALKED_STEPS & set(NOT_WALKED_STEPS)


def test_unwalked_steps_name_tests_that_exist() -> None:
    # Every reason points at the tests that prove the step instead.
    source = (Path(__file__).parent / "test_config_flow_rooms.py").read_text()
    for step, reason in NOT_WALKED_STEPS.items():
        names = re.findall(r"test_\w+", reason)
        assert names, step
        for name in names:
            assert f"def {name}(" in source, (step, name)


def test_coverage_guard_reports_a_new_step() -> None:
    class _Extended(AlphaEmsOptionsFlow):
        async def async_step_dummy(self, user_input: dict[str, Any] | None = None):
            raise NotImplementedError

    assert uncovered_steps(_Extended) == {"dummy"}


def test_menu_options_are_all_derived_steps() -> None:
    derived = derive_steps(AlphaEmsOptionsFlow) | set(NAVIGATION_STEPS)
    assert set(ADVANCED_MENU_STEPS) <= derived
    for _category, _profile, pages in OPTIONS_CATEGORIES:
        assert set(pages) <= derived


def test_drift_check_names_a_lost_changed_and_new_key() -> None:
    before = {"kept": 1, "lost": 2, "changed": 3, "empty": ""}
    after = {"kept": 1, "changed": 4, "new": 5, "extra": 6}
    problems = _drift("demo", before, after, {"extra": 6})
    text = " ".join(problems)
    assert "lost was lost" in text
    assert "changed changed 3 -> 4" in text
    assert "new key new" in text
    assert "kept" not in text and "extra" not in text and "empty" not in text


async def test_spy_records_service_calls_of_this_registry(hass: HomeAssistant) -> None:
    async def _noop(call: Any) -> None:
        return None

    hass.services.async_register("synthetic_domain", "ping", _noop)
    with _Spy(hass) as spy:
        await hass.services.async_call("synthetic_domain", "ping", blocking=True)
    assert spy.calls == [("synthetic_domain", "ping")]
    with _Spy(hass) as quiet:
        pass
    assert quiet.calls == []
