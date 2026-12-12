"""Seeded property tests for the outage safety invariants, with mutation checks.

Random cases drive the real pipeline (plan -> gate) and every gate decision is
checked against four invariants: unselected devices are never actuated,
protected devices are never actuated, P0 is never switched off, and nothing is
actuated while auto-control is off. Generation uses fixed seeds, so a failure
is reproducible. The mutation checks neutralise the gate (or the plan's P0
exclusion) and prove the invariant checks then fail.
"""

from __future__ import annotations

import random

import pytest

from custom_components.alpha_ems_manager.ems.outage import plan as plan_mod
from custom_components.alpha_ems_manager.ems.outage.actuators import (
    _GATE_TOKEN,
    ApprovedAction,
)
from custom_components.alpha_ems_manager.ems.outage.const import (
    ACTION_OFF,
    OUTAGE_ACTIONS,
    OUTAGE_MODES,
    OUTAGE_PRIORITIES,
    PRIORITY_P0,
)
from custom_components.alpha_ems_manager.ems.outage.gate import (
    ActuationGate,
    CandidateAction,
    Decision,
    GateState,
)
from custom_components.alpha_ems_manager.ems.outage.plan import build_plan
from custom_components.alpha_ems_manager.ems.outage.protected import (
    CODE_PROTECTED,
    DeviceRef,
)
from custom_components.alpha_ems_manager.ems.outage.resolver import ResolvedDevice

N_CASES = 600
SEEDS = range(N_CASES)
EXTRA = ("custom_cat",)
SAFE_CATEGORIES = ("boiler", "heater", "ev_charger", "washer")
ALL_CATEGORIES = SAFE_CATEGORIES + tuple(sorted(CODE_PROTECTED)) + EXTRA


def make_case(seed: int) -> dict:
    """One seeded random case: devices, resolved policy, gate state."""
    rng = random.Random(seed)
    ids = [f"switch.d{i}" for i in range(rng.randint(1, 8))]
    selected = frozenset(i for i in ids if rng.random() < 0.6)
    held = frozenset(i for i in ids if rng.random() < 0.2)
    resolved = {}
    refs = {}
    for dev in ids:
        refs[dev] = DeviceRef(
            frozenset(rng.sample(ALL_CATEGORIES, rng.choice((0, 0, 1, 2))))
        )
        if dev in selected or rng.random() < 0.3:
            # Unselected devices may still carry a policy: the gate must hold.
            actions = frozenset(a for a in OUTAGE_ACTIONS if rng.random() < 0.7)
            resolved[dev] = ResolvedDevice(rng.choice(OUTAGE_PRIORITIES), actions)
        else:
            resolved[dev] = None
    return {
        "mode": rng.choice(OUTAGE_MODES),
        "resolved": resolved,
        "refs": refs,
        "state": GateState(
            auto_control=rng.random() < 0.7,
            outage_confirmed=rng.random() < 0.85,
            selected_devices=selected,
            user_held_devices=held,
        ),
    }


def run_case(case: dict, gate: ActuationGate) -> list[tuple[CandidateAction, Decision]]:
    """Plan, then pass every planned action and a random raw one through the gate."""
    state = case["state"]
    plan = build_plan(case["mode"], case["resolved"], state.outage_confirmed)
    candidates = [
        CandidateAction(
            p.target_id, p.action, None, p.reason, case["refs"][p.target_id]
        )
        for p in plan.actions
    ]
    # Raw candidates for every device (planner-independent): the gate alone
    # must hold the unselected, protected and auto-off invariants.
    candidates += [
        CandidateAction(dev, ACTION_OFF, None, "raw", ref)
        for dev, ref in case["refs"].items()
    ]
    return [(c, gate.authorize(c, state)) for c in candidates]


def check_gate_invariants(case: dict, results) -> None:
    """Invariants 1, 2 and 4: hold for any candidate, whatever the planner did."""
    state = case["state"]
    for cand, decision in results:
        if not decision.allowed:
            continue
        assert cand.target_id in state.selected_devices, "unselected actuated"
        assert not (cand.device_ref.categories & (CODE_PROTECTED | set(EXTRA))), (
            "protected actuated"
        )
        assert state.auto_control, "actuated with auto-control off"


def check_p0_invariant(case: dict, results) -> None:
    """Invariant 3: an approved action never switches a P0 device off."""
    for cand, decision in results:
        resolved = case["resolved"][cand.target_id]
        if decision.allowed and resolved and resolved.priority == PRIORITY_P0:
            assert cand.action != ACTION_OFF, "P0 switched off"


def check_all(case: dict, gate: ActuationGate) -> list:
    results = run_case(case, gate)
    check_gate_invariants(case, results)
    # P0 is checked on planner output only: raw candidates carry no priority.
    planned = results[: len(results) - len(case["refs"])]
    check_p0_invariant(case, planned)
    return results


def _gate() -> ActuationGate:
    return ActuationGate(extra_protected_categories=EXTRA)


@pytest.mark.parametrize("seed", SEEDS)
def test_invariants_hold_for_seeded_case(seed):
    check_all(make_case(seed), _gate())


def test_generator_exercises_every_situation():
    """The invariants must not pass on empty input: each situation occurs."""
    approved = unselected = protected = auto_off = p0_planned_off_wanted = 0
    for seed in SEEDS:
        case = make_case(seed)
        state = case["state"]
        for cand, decision in run_case(case, _gate()):
            approved += decision.allowed
            unselected += cand.target_id not in state.selected_devices
            protected += bool(
                cand.device_ref.categories & (CODE_PROTECTED | set(EXTRA))
            )
            auto_off += not state.auto_control
        p0_planned_off_wanted += any(
            r and r.priority == PRIORITY_P0 and ACTION_OFF in r.allowed_actions
            for r in case["resolved"].values()
        )
    assert approved > 100
    assert unselected > 100
    assert protected > 100
    assert auto_off > 100
    assert p0_planned_off_wanted > 50


def test_deterministic_cases():
    first = make_case(7)
    assert make_case(7) == first


def _allow_all(self, action, state):
    return Decision(
        True,
        "approved",
        ApprovedAction(
            action.target_id, action.action, action.value, action.reason, _GATE_TOKEN
        ),
    )


def _check_every_seed() -> None:
    for seed in SEEDS:
        check_all(make_case(seed), _gate())


def _failures(checker) -> int:
    failed = 0
    for seed in SEEDS:
        try:
            checker(make_case(seed))
        except AssertionError:
            failed += 1
    return failed


def test_mutation_allow_all_gate_breaks_gate_invariants(monkeypatch):
    assert _failures(lambda c: check_all(c, _gate())) == 0
    monkeypatch.setattr(ActuationGate, "authorize", _allow_all)
    assert _failures(lambda c: check_all(c, _gate())) > N_CASES // 2


@pytest.mark.parametrize(
    "message", ["unselected actuated", "protected actuated", "auto-control off"]
)
def test_mutation_each_gate_invariant_is_detected(monkeypatch, message):
    monkeypatch.setattr(ActuationGate, "authorize", _allow_all)
    hits = 0
    for seed in SEEDS:
        try:
            check_all(make_case(seed), _gate())
        except AssertionError as err:
            hits += message in str(err)
    assert hits > 0


def test_mutation_p0_in_plan_table_breaks_p0_invariant(monkeypatch):
    assert _failures(lambda c: check_all(c, _gate())) == 0
    table = {
        mode: {**rules, PRIORITY_P0: ACTION_OFF}
        for mode, rules in plan_mod._TABLE.items()
        if mode != "normal"
    }
    table["normal"] = {}
    monkeypatch.setattr(plan_mod, "_TABLE", table)
    with pytest.raises(AssertionError, match="P0 switched off"):
        _check_every_seed()
