"""Dispatch mode labels come from the select's own options (issue #2270)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_LABELS,
    DISPATCH_MODE_SELECT,
    dispatch_mode_step,
    dispatch_refusal,
    plan_dispatch_arm,
    plan_dispatch_power,
    resolve_mode_labels,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_REFUSE_DISPATCH_MODE,
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_GRID_CHARGE,
)

from .dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS

CHARGE = EXECUTION_INTENT_GRID_CHARGE
SPELLED = "SoC control (2)"  # differs from the package constant


def _arm(labels, mode=2):
    return plan_dispatch_arm(
        mode=mode,
        mode_labels=labels,
        power_kw=-2.0,
        cutoff_soc_percent=95,
        duration_minutes=20,
    )


# -- AC-1: the resolver --------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (None, {}),
        ((), {}),
        (("Alpha (1)", "Beta (2)"), {1: "Alpha (1)", 2: "Beta (2)"}),
        (("Beta (2)", "Alpha (1)"), {1: "Alpha (1)", 2: "Beta (2)"}),  # reordered
        (("Alpha (2)", "Beta (2)", "Gamma (3)"), {3: "Gamma (3)"}),  # ambiguous
        (("Alpha (2)", "Beta (2)", "Gamma (2)"), {}),  # three-way ambiguous
        (("no number", "Delta (4)"), {4: "Delta (4)"}),  # unnumbered skipped
        (("SoC control (2)",), {2: "SoC control (2)"}),  # own spelling
    ],
)
def test_resolver_maps_numbers_to_exact_option_strings(options, expected) -> None:
    assert dict(resolve_mode_labels(options)) == expected


# -- AC-2: fail closed default --------------------------------------------------


@pytest.mark.parametrize("mode", [1, 2, 6, 7])
def test_no_mode_labels_refuses_every_mode_step(mode: int) -> None:
    steps = _arm(STANDARD_MODE_LABELS, mode=mode)
    assert dispatch_refusal(CHARGE, steps) == CONTROL_REFUSE_DISPATCH_MODE
    assert (
        dispatch_refusal(CHARGE, steps, extended_open=True, mode_labels={})
        == CONTROL_REFUSE_DISPATCH_MODE
    )


# -- AC-3: the select's own spelling -------------------------------------------


def test_mode_two_is_sent_with_the_selects_own_spelling() -> None:
    labels = resolve_mode_labels(("Other (1)", SPELLED, "Third (3)"))
    steps = _arm(labels)
    assert steps[0].option == SPELLED
    assert dispatch_refusal(CHARGE, steps, mode_labels=labels) is None


def test_the_constant_spelling_is_refused_when_absent_from_the_options() -> None:
    labels = resolve_mode_labels(("Other (1)", SPELLED))
    constant = _arm(STANDARD_MODE_LABELS)
    assert constant[0].option == DISPATCH_MODE_LABELS[2]
    assert (
        dispatch_refusal(CHARGE, constant, mode_labels=labels)
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_ambiguous_mode_two_is_not_sendable() -> None:
    labels = resolve_mode_labels(("A (2)", "B (2)"))
    steps = _arm(STANDARD_MODE_LABELS)
    assert dispatch_refusal(CHARGE, steps, mode_labels=labels) == (
        CONTROL_REFUSE_DISPATCH_MODE
    )


# -- AC-5 ------------------------------------------------------------------------


@pytest.mark.parametrize("labels", [{}, {6: "Optimise Consumption (6)"}])
def test_dispatch_mode_step_raises_for_an_unresolved_mode(labels) -> None:
    with pytest.raises(KeyError):
        dispatch_mode_step(2, labels)


# -- AC-6 / S1 -------------------------------------------------------------------


def test_sign_refusal_and_executable_set_are_unchanged() -> None:
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    assert (
        dispatch_refusal(
            CHARGE, plan_dispatch_power(1.0), mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_SIGN
    )


@pytest.mark.parametrize("mode", [1, 6, 7])
def test_a_resolved_non_executable_mode_stays_refused(mode: int) -> None:
    steps = (dispatch_mode_step(mode, STANDARD_MODE_LABELS),)
    assert (
        dispatch_refusal(CHARGE, steps, mode_labels=STANDARD_MODE_LABELS)
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_another_modes_label_is_not_accepted_for_mode_two() -> None:
    """A label that resolves to mode 6 must not pass as mode 2."""
    labels = resolve_mode_labels(("Six (6)", "Two (2)"))
    steps = (dispatch_mode_step(6, labels),)
    assert dispatch_refusal(CHARGE, steps, mode_labels=labels) == (
        CONTROL_REFUSE_DISPATCH_MODE
    )


# -- AC-4: through async_execute ---------------------------------------------------


async def test_async_execute_sends_the_selects_spelling(hass: HomeAssistant) -> None:
    calls = []

    async def _record(call) -> None:
        calls.append(call.data)

    hass.services.async_register("input_select", "select_option", _record)
    hass.states.async_set(
        DISPATCH_MODE_SELECT, SPELLED, {"options": [SPELLED, "X (1)"]}
    )
    labels = resolve_mode_labels((SPELLED, "X (1)"))
    sent = await async_execute(hass, (dispatch_mode_step(2, labels),), intent=CHARGE)
    assert sent == 1
    assert [c["option"] for c in calls] == [SPELLED]


@pytest.mark.parametrize(
    "attributes",
    [None, {}, {"options": "nope"}, {"options": [1, 2]}, {"options": []}],
)
async def test_async_execute_sends_no_mode_when_the_select_is_unreadable(
    hass: HomeAssistant, attributes
) -> None:
    if attributes is None:
        hass.states.async_remove(DISPATCH_MODE_SELECT)
    else:
        hass.states.async_set(DISPATCH_MODE_SELECT, "x", attributes)
    steps = (dispatch_mode_step(2, STANDARD_MODE_LABELS),)
    with pytest.raises(ControlActionNotPermitted) as caught:
        await async_execute(hass, steps, intent=CHARGE)
    assert CONTROL_REFUSE_DISPATCH_MODE in str(caught.value)


async def test_async_execute_refuses_the_constant_spelling_when_options_differ(
    hass: HomeAssistant,
) -> None:
    hass.states.async_set(DISPATCH_MODE_SELECT, SPELLED, {"options": [SPELLED]})
    steps = (dispatch_mode_step(2, STANDARD_MODE_LABELS),)
    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, steps, intent=CHARGE)


def test_standard_options_resolve_all_eight_modes() -> None:
    assert sorted(resolve_mode_labels(STANDARD_OPTIONS)) == list(range(1, 9))
