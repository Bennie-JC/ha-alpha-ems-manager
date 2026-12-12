"""Recovery plan: stable window, stagger, boiler and compressor rules, retries."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.outage.const import (
    BOILER_HYGIENE_HOLD_SECONDS,
    BOILER_RESTORE_TARGET_C,
    COMPRESSOR_DEFAULT_MIN_OFF_SECONDS,
    MAX_RESTORE_RETRIES,
    RECOVERY_STABLE_GRID_SECONDS,
    RECOVERY_STAGGER_SECONDS,
)
from custom_components.alpha_ems_manager.ems.outage.gate import CandidateAction
from custom_components.alpha_ems_manager.ems.outage.recovery import (
    ACTION_RESTORE,
    ACTION_SET_TEMPERATURE,
    GridState,
    RecoveryWindow,
    RestoreOutcome,
    RestoreTracker,
    plan_recovery,
)
from custom_components.alpha_ems_manager.ems.outage.register import (
    OutageRegister,
    RegisterEntry,
)


class MemStore:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.register_corrupt = False

    async def async_load_register(self) -> list[dict]:
        return list(self.rows)

    async def async_save_register(self, rows: list[dict]) -> None:
        self.rows = list(rows)


async def _register(*entries: RegisterEntry) -> OutageRegister:
    reg = OutageRegister(MemStore())
    for e in entries:
        await reg.add(e)
    return reg


def _e(device_id: str, kind: str = "generic", at: float = 0.0, **kw) -> RegisterEntry:
    return RegisterEntry(device_id, kind, "on", at, **kw)


STABLE = GridState(stable_since=0.0)
NOW = float(RECOVERY_STABLE_GRID_SECONDS)


async def test_nothing_before_the_stable_window() -> None:
    reg = await _register(_e("a"))
    assert plan_recovery(reg, GridState(None), NOW) == []
    assert plan_recovery(reg, STABLE, NOW - 1) == []
    assert len(plan_recovery(reg, STABLE, NOW)) == 1


def test_flicker_restarts_the_window() -> None:
    w = RecoveryWindow()
    assert w.observe(True, 0.0).stable_since == 0.0
    assert w.observe(True, 100.0).stable_since == 0.0
    assert w.observe(False, 150.0).stable_since is None
    assert w.observe(True, 200.0).stable_since == 200.0


async def test_steps_are_candidate_actions_spread_and_safety_first() -> None:
    reg = await _register(_e("a"), _e("b"), _e("z", "compressor", at=-10_000.0))
    steps = plan_recovery(reg, STABLE, NOW)
    assert [s.device_id for s in steps] == ["z", "a", "b"]
    assert all(isinstance(s.action, CandidateAction) for s in steps)
    assert all(s.action.action == ACTION_RESTORE for s in steps)
    assert [s.not_before for s in steps] == [
        NOW + i * RECOVERY_STAGGER_SECONDS for i in range(3)
    ]


async def test_boiler_restore_first_step_is_60c() -> None:
    reg = await _register(_e("a"), _e("boil", "boiler"))
    steps = [s for s in plan_recovery(reg, STABLE, NOW) if s.device_id == "boil"]
    assert steps[0].action.action == ACTION_SET_TEMPERATURE
    assert steps[0].action.value == BOILER_RESTORE_TARGET_C == 60
    assert not steps[0].confirms_restore
    assert steps[1].action.action == ACTION_RESTORE
    assert steps[1].confirms_restore
    assert steps[1].not_before == steps[0].not_before + BOILER_HYGIENE_HOLD_SECONDS
    assert plan_recovery(reg, STABLE, NOW)[0].device_id == "boil"


async def test_compressor_waits_for_its_min_off_time() -> None:
    reg = await _register(
        _e("c1", "compressor", at=NOW - 10, min_off_seconds=900),
        _e("c2", "compressor", at=NOW - 10),
        _e("c3", "compressor", at=NOW - 10_000),
    )
    due = {s.device_id: s.not_before for s in plan_recovery(reg, STABLE, NOW)}
    assert due["c1"] == NOW - 10 + 900
    assert due["c2"] == NOW - 10 + COMPRESSOR_DEFAULT_MIN_OFF_SECONDS
    assert due["c3"] == NOW + 2 * RECOVERY_STAGGER_SECONDS


async def test_confirmed_restore_removes_only_on_final_step() -> None:
    reg = await _register(_e("boil", "boiler"))
    tracker = RestoreTracker(reg)
    hygiene, restore = plan_recovery(reg, STABLE, NOW)
    assert await tracker.report(hygiene, True) is RestoreOutcome.NEXT_STEP
    assert "boil" in reg
    assert await tracker.report(restore, True) is RestoreOutcome.RESTORED
    assert "boil" not in reg


async def test_failed_restore_keeps_entry_retries_then_gives_up() -> None:
    reg = await _register(_e("a"))
    tracker = RestoreTracker(reg)
    (step,) = plan_recovery(reg, STABLE, NOW)
    for _ in range(MAX_RESTORE_RETRIES):
        assert await tracker.report(step, False) is RestoreOutcome.RETRY
    assert await tracker.report(step, False) is RestoreOutcome.GAVE_UP
    assert "a" in reg
    assert tracker.failures("a") == MAX_RESTORE_RETRIES + 1
