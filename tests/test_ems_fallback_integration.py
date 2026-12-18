"""AlphaESS own-mode fallback: no new admission, one repair issue per reason."""

from __future__ import annotations

import ast
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_OFF,
    CONTROL_MODE_SHADOW,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STOP_WINDOW_ENDED,
    OWNERSHIP_DEGRADED,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_OWNED,
    OWNERSHIP_UNPROVEN,
    OwnershipEvidence,
    admit,
    carry_forward,
    ownership_of,
    parse_target,
    stale_marker,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_ems_live_steering import (
    CHARGING,
    NOW,
    PKG,
    _coord,
    _outcome,
)

NO_SOLVER = _outcome([], status="no_solver")

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


def _run(coord):
    return asyncio.run(coord._async_live_targets(NOW, MagicMock()))


def _issue_coord(steering, outcome):
    coord = _coord(steering, outcome)
    coord.hass = MagicMock()
    return coord


@pytest.fixture
def issues():
    with (
        patch.object(coord_mod.ir, "async_create_issue") as create,
        patch.object(coord_mod.ir, "async_delete_issue") as delete,
    ):
        yield create, delete


def test_no_solver_admits_nothing_and_raises_one_issue(issues):
    create, _ = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    for _ in range(3):
        out = _run(coord)  # the legacy targets are offered but never returned
    assert out == () and coord.ems_live.own_mode_active
    create.assert_called_once()
    args, kwargs = create.call_args
    assert args[1:] == (coord_mod.DOMAIN, "ems_fallback_no_solver")
    assert kwargs["is_fixable"] is False
    assert kwargs["translation_key"] == "ems_fallback"
    assert kwargs["translation_placeholders"] == {"reason": "no solver"}


def test_steering_alphaess_own_admits_nothing(issues):
    create, _ = issues
    coord = _issue_coord(STEERING_ALPHAESS_OWN, None)
    assert _run(coord) == ()
    assert coord.ems_live.source == "alphaess_own"
    assert create.call_args.args[2] == "ems_fallback_steering_own"
    coord.ems_shadow.async_run.assert_not_called()


def test_other_reasons_are_raised_on_the_first_cycle():
    for reason in ("solver_failed", "inputs_missing"):
        notices = ems_runner.FallbackNotices()
        assert notices.update(True, reason, False)[0] == (reason,)


def test_lp_failure_never_returns_the_legacy_targets(issues):
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    out = _run(coord)
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.source == "alphaess_own"


def test_one_issue_over_five_cycles_deleted_after_three_lp_cycles(issues):
    create, delete = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    for _ in range(5):
        _run(coord)
    assert create.call_count == 1
    delete.assert_not_called()
    # The LP recovers: the chain needs 3 ok cycles before it steers, then the
    # notice needs 3 LP cycles of its own.
    coord.ems_shadow.async_run = AsyncMock(return_value=CHARGING)
    sources = []
    for _ in range(12):
        _run(coord)
        sources.append(coord.ems_live.source)
        if sources[-1] == "lp" and delete.call_count >= 1:
            break
    assert sources[-1] == "lp"
    # The short recovery raises no notice of its own; the LP streak clears the
    # failure notice.
    cleared = [c.args[2] for c in delete.call_args_list]
    assert cleared == ["ems_fallback_no_solver"]
    assert create.call_count == 1


@pytest.mark.parametrize("mode", [CONTROL_MODE_OFF, CONTROL_MODE_SHADOW])
def test_off_and_shadow_raise_the_issue_with_zero_adapter_writes(issues, mode):
    """The hook is independent of the control mode and never reaches the adapter."""
    create, _ = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    coord.hass = MagicMock()
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        for _ in range(3):
            assert _run(coord) == ()
    create.assert_called_once()
    execute.assert_not_called()


def test_owned_run_ends_through_existing_logic_then_marker_released_once():
    """No new rows; owned -> none at the end; one stale-marker release."""
    target = ems_runner.lp_target(ems_runner_rows(), NOW, reserve_floor_kwh=1.0)
    carried = admit(parse_target(target), NOW)
    end = carried.window_end
    selector = ems_runner.LiveSelector()
    releases = 0
    marker = True
    ended = None
    now = NOW
    for _ in range(12):
        now += timedelta(minutes=15)
        out = selector.select(STEERING_ALPHAESS_OWN, None, now)
        assert out == ()  # nothing new is admitted
        outcome = carry_forward(
            carried, out, now, row_open=now < end and carried is not None
        )
        carried = outcome.carried
        ended = ended or outcome.ended
        dispatch_active = carried is not None
        evidence = _evidence(dispatch_active=dispatch_active, marker_on=marker)
        state = ownership_of(evidence)
        owned = state == OWNERSHIP_OWNED
        # The unchanged expression of the coordinator.
        releasing = not False and not owned and stale_marker(evidence)
        if carried is not None:
            assert state == OWNERSHIP_OWNED and not releasing
        elif releasing:
            releases += 1
            marker = False
    assert ended == EXECUTION_STOP_WINDOW_ENDED
    assert releases == 1 and marker is False


def ems_runner_rows():
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )

    return plan_to_quarter_rows(CHARGING.plan, NOW)


def _evidence(**kw):
    base = {
        "dispatch_active": True,
        "marker_on": True,
        "record": {
            "run_id": "x",
            "dispatch_start": NOW.isoformat(),
            "written_at": NOW.isoformat(),
        },
        "dispatch_start": NOW,
        "readback_compatible": True,
    }
    base.update(kw)
    return OwnershipEvidence(**base)


@pytest.mark.parametrize(
    ("evidence", "state"),
    [
        (_evidence(marker_on=False, readback_compatible=False), OWNERSHIP_FOREIGN),
        (_evidence(record=None), OWNERSHIP_UNPROVEN),
        (_evidence(marker_on=False), OWNERSHIP_DEGRADED),
    ],
)
def test_foreign_unproven_degraded_do_not_depend_on_own_mode(evidence, state):
    """Ownership is read from device evidence only; own mode is not an input."""
    before = ownership_of(evidence)
    selector = ems_runner.LiveSelector()
    for steering in (STEERING_ALPHAESS_OWN, STEERING_EMS_LP):
        selector.select(steering, None, NOW)
        assert selector.own_mode_active
        assert ownership_of(evidence) == before == state
        assert not stale_marker(evidence)


def test_releasing_expression_and_release_branch_are_unchanged():
    src = (PKG / "coordinator.py").read_text()
    assert src.count("releasing = not resetting and not owned and marker_is_stale") == 1
    branch = "        elif releasing:\n            stage_two = plan_release_marker()\n"
    assert src.count(branch) == 1
    calls = [
        n
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call)
        and getattr(n.func, "id", None) == "plan_release_marker"
    ]
    assert len(calls) == 2


def test_runner_imports_nothing_that_can_write():
    forbidden = {"dispatch", "alphaess_adapter", "control"}
    for node in ast.walk(ast.parse((PKG / "ems_runner.py").read_text())):
        if isinstance(node, ast.ImportFrom):
            names = set((node.module or "").split(".")) | {a.name for a in node.names}
            assert not names & forbidden, ast.unparse(node)
        elif isinstance(node, ast.Import):
            for a in node.names:
                assert not set(a.name.split(".")) & forbidden


def test_issue_strings_exist_in_both_languages():
    import json

    for lang in ("en", "nl"):
        data = json.loads((PKG / "translations" / f"{lang}.json").read_text())
        block = data["issues"]["ems_fallback"]
        assert block["title"] and "{reason}" in block["description"]


def test_issue_text_has_no_entity_id():
    import json
    import re

    entity_id = re.compile(r"\b[a-z_]+\.[a-z0-9_]+_[a-z0-9_]+\b")
    for lang in ("en", "nl"):
        data = json.loads((PKG / "translations" / f"{lang}.json").read_text())
        block = data["issues"]["weather_degraded"]
        assert block["title"] and block["description"]
        assert not entity_id.search(block["title"] + block["description"])


def test_setup_deletes_every_stale_fallback_issue_before_the_first_refresh():
    import custom_components.alpha_ems_manager as pkg

    with open(pkg.__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    setup = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry"
    )
    src = ast.unparse(setup)
    delete = src.index("ir.async_delete_issue(hass, DOMAIN, f'ems_fallback_")
    assert "for reason in FallbackReason" in src
    assert delete < src.index("async_config_entry_first_refresh")


def _guard(prices_age=None, pv_age=None):
    return ems_runner.InputGuard(
        None if prices_age is None else NOW - timedelta(minutes=prices_age),
        None if pv_age is None else NOW - timedelta(minutes=pv_age),
        frozenset(),
    )


_STALE = _guard(prices_age=10**6)
#: (case, outcome, guard, expected reason); ``None`` outcome means no prices/plan.
FALLBACK_TABLE = [
    ("no_prices", None, None, "lp_missing"),
    ("solver_error", _outcome([], status="error"), None, "lp_error"),
    ("solver_timeout", _outcome([], status="timeout"), None, "lp_timeout"),
    ("infeasible", _outcome([], status="infeasible"), None, "lp_infeasible"),
    ("no_solver", NO_SOLVER, None, "no_solver"),
    ("stale_plan", CHARGING, _STALE, "stale_prices"),
    ("idle_without_plan", PlannerOutcome(None, "idle", 0.0, "x"), None, "lp_missing"),
]


@pytest.mark.parametrize(
    ("outcome", "guard", "reason"),
    [c[1:] for c in FALLBACK_TABLE],
    ids=[c[0] for c in FALLBACK_TABLE],
)
def test_lp_cannot_steer_hands_over_to_the_native_mode(outcome, guard, reason):
    """Every failure: native mode, a distinct reason, never the legacy targets."""
    selector = ems_runner.LiveSelector()
    out = selector.select(STEERING_EMS_LP, outcome, NOW, guard=guard)
    assert out == () and selector.own_mode_active
    assert selector.source == "alphaess_own" and selector.reason == reason


def test_every_failure_reason_is_distinct_except_the_shared_missing_plan():
    reasons = {c[0]: c[3] for c in FALLBACK_TABLE}
    assert len(set(reasons.values())) == len(reasons) - 1


def test_idle_after_a_stale_ok_plan_goes_native():
    selector = ems_runner.LiveSelector()
    selector.select(STEERING_EMS_LP, CHARGING, NOW)
    idle = PlannerOutcome(None, "idle", 0.0, "x")
    later = NOW + timedelta(minutes=ems_runner.LP_STALE_MINUTES + 1)
    out = selector.select(STEERING_EMS_LP, idle, later)
    assert out == () and selector.own_mode_active


@pytest.mark.parametrize(
    "outcome", [c[1] for c in FALLBACK_TABLE if c[2] is None], ids=lambda o: str(o)
)
def test_a_run_in_progress_ends_with_one_release_and_no_new_row(outcome):
    """The native mode hand-over adds no row and releases the marker once."""
    target = ems_runner.lp_target(ems_runner_rows(), NOW, reserve_floor_kwh=1.0)
    carried = admit(parse_target(target), NOW)
    end = carried.window_end
    selector = ems_runner.LiveSelector()
    releases, marker, now = 0, True, NOW
    for _ in range(12):
        now += timedelta(minutes=15)
        out = selector.select(STEERING_EMS_LP, outcome, now)
        assert out == ()
        step = carry_forward(carried, out, now, row_open=now < end)
        carried = step.carried
        evidence = _evidence(dispatch_active=carried is not None, marker_on=marker)
        released = ownership_of(evidence) != OWNERSHIP_OWNED and stale_marker(evidence)
        if carried is None and released:
            releases += 1
            marker = False
    assert releases == 1 and marker is False


def test_no_dp_wiring_is_left_in_the_selector_or_the_notices():
    """#638: no ``legacy`` parameter, no DP grace logic, no dp_unavailable reason."""
    import inspect

    from custom_components.alpha_ems_manager.const import NG_FALLBACK_REASON_OPTIONS

    assert "legacy" not in inspect.signature(ems_runner.LiveSelector.select).parameters
    assert "legacy" not in inspect.signature(ems_runner.LiveSelector._select).parameters
    assert (
        "dp_steering"
        not in inspect.signature(ems_runner.FallbackNotices.update).parameters
    )
    assert not hasattr(ems_runner, "DP_GRACE_CYCLES")
    assert not hasattr(ems_runner, "DP_UNAVAILABLE_REASON")
    assert "dp_unavailable" not in NG_FALLBACK_REASON_OPTIONS
    # A reason that used to be graced is now raised on the first own-mode cycle.
    assert ems_runner.FallbackNotices().update(True, "solver_failed", False)[0] == (
        "solver_failed",
    )


def _idle() -> PlannerOutcome:
    return PlannerOutcome(None, "idle", 0.0, "quarter")


def test_a_stale_lp_plan_falls_back_to_native_after_lp_stale_minutes():
    """Idle cycles reuse the last ok plan until LP_STALE_MINUTES, then native."""
    selector = ems_runner.LiveSelector()
    stale = timedelta(minutes=ems_runner.LP_STALE_MINUTES)
    selector.select(STEERING_EMS_LP, CHARGING, NOW)
    assert selector.source == "lp" and not selector.own_mode_active

    # On the boundary the stored plan still steers.
    selector.select(STEERING_EMS_LP, _idle(), NOW + stale)
    assert selector.source == "lp" and not selector.own_mode_active

    # One minute later it is stale: nothing is admitted, the native mode runs.
    out = selector.select(STEERING_EMS_LP, _idle(), NOW + stale + timedelta(minutes=1))
    assert out == () and selector.own_mode_active
    assert selector.source == "alphaess_own" and selector.reason == "lp_missing"


def test_trigger_to_native_end_to_end_with_recovery(issues):
    """LP ok, LP fails (native, one issue), LP recovers after three ok cycles."""
    create, _ = issues
    coord = _issue_coord(STEERING_EMS_LP, CHARGING)
    _run(coord)
    assert coord.ems_live.source == "lp"

    coord.ems_shadow.async_run = AsyncMock(return_value=_outcome([], status="timeout"))
    for _ in range(2):
        assert _run(coord) == ()
        assert (
            coord.ems_live.source == "alphaess_own" and coord.ems_live.own_mode_active
        )
    create.assert_called_once()
    assert create.call_args.args[2] == "ems_fallback_lp_timeout"

    coord.ems_shadow.async_run = AsyncMock(return_value=CHARGING)
    sources = []
    for _ in range(3):
        _run(coord)
        sources.append(coord.ems_live.source)
    assert sources == ["alphaess_own", "alphaess_own", "lp"]


# -- PV-only charge: window end, error and unavailability end in stop, then PV on --


def test_every_executable_intent_has_a_reset_action():
    """The reset reads one total mapping; the PV-only intent must be in it."""
    from custom_components.alpha_ems_manager.const import (
        ACTION_CHARGE,
        CONTROL_EXECUTABLE_DISPATCH_SIGNS,
        CONTROL_GATED_DISPATCH_SIGNS,
        EXECUTION_INTENT_ACTIONS,
        EXECUTION_INTENT_PV_ONLY_CHARGE,
    )
    from custom_components.alpha_ems_manager.execution import action_for_intent

    assert action_for_intent(EXECUTION_INTENT_PV_ONLY_CHARGE) == ACTION_CHARGE
    for intent in (*CONTROL_GATED_DISPATCH_SIGNS, *CONTROL_EXECUTABLE_DISPATCH_SIGNS):
        assert EXECUTION_INTENT_ACTIONS.get(intent) is not None, intent


def test_pv_only_reset_is_not_refused_and_ends_with_the_pv_switch_on():
    """Stop first, then the cleanup with PV on, for every path that resets.

    Window end, a failed write or readback, and unavailable helpers all reach the
    same ``plan_dispatch_stop`` + ``plan_dispatch_cleanup`` pair, gated by
    ``action_refusal`` on the action the record carries; that action used to be
    ``None`` for a PV-only run, which refused the whole reset.
    """
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_ENABLE,
        DISPATCH_PV_SWITCH,
        action_refusal,
        plan_dispatch_cleanup,
        plan_dispatch_stop,
    )
    from custom_components.alpha_ems_manager.const import (
        EXECUTION_INTENT_PV_ONLY_CHARGE,
    )
    from custom_components.alpha_ems_manager.execution import action_for_intent

    action = action_for_intent(EXECUTION_INTENT_PV_ONLY_CHARGE)
    stop, cleanup = plan_dispatch_stop(), plan_dispatch_cleanup(4.0)
    assert action_refusal(action, stop + cleanup) is None
    # Stop first: the enable goes off before any resting value is written.
    assert (stop + cleanup)[0].entity_id == DISPATCH_ENABLE
    assert (stop + cleanup)[0].service == "turn_off"
    pv = [s for s in cleanup if s.entity_id == DISPATCH_PV_SWITCH]
    assert len(pv) == 1 and pv[0].service == "turn_on"
    # Idempotent: the plans are pure, so a second reset sends the same steps.
    assert plan_dispatch_cleanup(4.0) == cleanup


# -- coordinator level: every trigger ends in stop, then PV on, then the marker ----


def _pv_only_coordinator(sent, *, stop_lands=True):
    """Return a coordinator that holds a PV-only record and records every send."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import (
        EXECUTION_INTENT_PV_ONLY_CHARGE,
        OWNERSHIP_OWNED,
    )

    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._discharge_cutoff_readback = lambda: 4
    # Neither a carried quarter nor a carried run: the claim record answers.
    coord._quarter = None
    coord._carried = None
    coord._plan = None
    coord._release_receipt = None
    # The stop writes only a dispatch proven ours; ownership is not under test here.
    coord._ownership_now = MagicMock(return_value=OWNERSHIP_OWNED)
    # The record as an older release wrote it: the intent, and no action.
    coord.store = SimpleNamespace(
        execution_record={"intent": EXECUTION_INTENT_PV_ONLY_CHARGE, "action": None},
        floor_hold=None,
        schedule_save=lambda: None,
    )
    results = iter([stop_lands, True] if stop_lands else [False])

    async def send(steps, *, now, verify):
        sent.append((tuple((s.entity_id, s.service) for s in steps), verify))
        return next(results, True)

    coord._async_send_locked = send
    coord._note_lifecycle = MagicMock()
    coord._abandon_execution = MagicMock()
    coord._note_release_receipt = MagicMock()
    coord._clear_execution_record = MagicMock()
    coord._lifecycle_stopped = MagicMock()
    coord._close_campaign = MagicMock()
    coord._reset_quarter_progress = MagicMock()
    return coord


@pytest.mark.parametrize(
    "reason_name",
    [
        "EXECUTION_STOP_WINDOW_ENDED",
        "EXECUTION_STOP_EXECUTION_ERROR",
        "EXECUTION_STOP_SAFETY",
    ],
)
def test_pv_only_run_stops_then_restores_pv_then_releases_the_marker(reason_name):
    """Window end, a failed write or readback, and an unavailable device or helper.

    The last two reach the stop through the error and safety reasons.
    """
    from custom_components.alpha_ems_manager import const
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_ENABLE,
        DISPATCH_PV_SWITCH,
    )

    sent = []
    coord = _pv_only_coordinator(sent)
    asyncio.run(
        coord._async_stop_dispatch(
            NOW,
            MagicMock(),
            getattr(const, reason_name),
            scope=const.STOP_SCOPE_ABORT,
        )
    )
    # Exactly two sends: the stop, then the cleanup. The cleanup runs once.
    assert len(sent) == 2
    stop, cleanup = sent[0][0], sent[1][0]
    assert stop == ((DISPATCH_ENABLE, "turn_off"),)
    assert cleanup.count((DISPATCH_PV_SWITCH, "turn_on")) == 1
    assert cleanup[-1] == (const.BOOLEAN_EXECUTION_OWNER, "turn_off")
    # No flash-backed register, and no PV-off write, in either stage.
    assert not any(e.endswith("max_feed_to_grid") for e, _ in stop + cleanup)
    assert (DISPATCH_PV_SWITCH, "turn_off") not in stop + cleanup
    coord._abandon_execution.assert_called_once()


def test_a_failed_stop_withholds_the_cleanup_and_the_retry_sends_it_once():
    """A write or readback failure keeps the evidence; the retry cleans up once."""
    from custom_components.alpha_ems_manager import const
    from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_PV_SWITCH

    sent = []
    failing = _pv_only_coordinator(sent, stop_lands=False)
    asyncio.run(
        failing._async_stop_dispatch(
            NOW,
            MagicMock(),
            const.EXECUTION_STOP_EXECUTION_ERROR,
            scope=const.STOP_SCOPE_ABORT,
        )
    )
    # Only the stop was sent: no cleanup, no teardown, evidence kept.
    assert len(sent) == 1
    assert all(e != DISPATCH_PV_SWITCH for e, _ in sent[0][0])
    failing._abandon_execution.assert_not_called()

    retry = _pv_only_coordinator(sent)
    asyncio.run(
        retry._async_stop_dispatch(
            NOW,
            MagicMock(),
            const.EXECUTION_STOP_EXECUTION_ERROR,
            scope=const.STOP_SCOPE_ABORT,
        )
    )
    pv_on = [
        1
        for steps, _ in sent[1:]
        for step in steps
        if step == (DISPATCH_PV_SWITCH, "turn_on")
    ]
    assert len(pv_on) == 1


def test_the_reset_reads_a_pv_only_record_as_a_charge_and_does_not_refuse():
    """The reset path (``_owned_run_action`` + ``action_refusal``) accepts the run."""
    from custom_components.alpha_ems_manager.alphaess_device import (
        action_refusal,
        plan_dispatch_cleanup,
        plan_dispatch_stop,
    )
    from custom_components.alpha_ems_manager.const import ACTION_CHARGE

    coord = _pv_only_coordinator([])
    action = coord._owned_run_action()
    assert action == ACTION_CHARGE
    assert (
        action_refusal(action, plan_dispatch_stop() + plan_dispatch_cleanup(4.0))
        is None
    )


def test_quarter_intent_for_still_builds_no_command_for_a_pv_only_quarter():
    """Widening the action map must not open a command route for the gated intent."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import (
        EXECUTION_INTENT_PV_ONLY_CHARGE,
    )
    from custom_components.alpha_ems_manager.execution import quarter_intent_for

    quarter = SimpleNamespace(intent=EXECUTION_INTENT_PV_ONLY_CHARGE)
    assert (
        quarter_intent_for(
            quarter,
            battery_power_kw=3.0,
            floor_soc_percent=10.0,
            ceiling_soc_percent=90.0,
            horizon_minutes=15,
            target_day=NOW.date(),
            start_index=0,
            built_at=NOW,
        )
        is None
    )


def _seed(hass, *issue_ids):
    from homeassistant.helpers import issue_registry as ir

    for issue_id in issue_ids:
        ir.async_create_issue(
            hass,
            "alpha_ems_manager",
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="ems_fallback",
        )


def _stored(hass):
    from homeassistant.helpers import issue_registry as ir

    return {i for d, i in ir.async_get(hass).issues if d == "alpha_ems_manager"}


async def test_sweep_deletes_every_fallback_issue_and_keeps_the_others(hass):
    from custom_components.alpha_ems_manager import sweep_fallback_issues

    sweep_fallback_issues(hass)  # an empty registry is fine
    _seed(
        hass,
        "ems_fallback_dp_unavailable",
        "ems_fallback_stale_prices",
        "ems_fallback_no_solver",
        "battery_owner_x",
        "weather_degraded",
        "deprecated_sensor_y",
    )
    sweep_fallback_issues(hass)
    assert _stored(hass) == {
        "battery_owner_x",
        "weather_degraded",
        "deprecated_sensor_y",
    }


async def test_first_refresh_recreates_a_swept_non_enum_reason(hass):
    from custom_components.alpha_ems_manager import sweep_fallback_issues
    from custom_components.alpha_ems_manager.ems_runtime.shadow import (
        sync_fallback_issues,
    )

    _seed(hass, "ems_fallback_stale_prices")
    sweep_fallback_issues(hass)
    assert _stored(hass) == set()
    live = ems_runner.LiveSelector()
    live.select(STEERING_EMS_LP, CHARGING, NOW, guard=_STALE)
    assert live.reason == "stale_prices"
    coord = SimpleNamespace(
        hass=hass, ems_live=live, ems_fallback_notices=ems_runner.FallbackNotices()
    )
    sync_fallback_issues(coord, STEERING_EMS_LP)
    assert _stored(hass) == {"ems_fallback_stale_prices"}


async def test_problem_sensor_still_counts_a_raised_fallback_issue(hass):
    from custom_components.alpha_ems_manager import (
        binary_sensor,
        sweep_fallback_issues,
    )

    _seed(hass, "ems_fallback_stale_prices")
    sweep_fallback_issues(hass)
    _seed(hass, "ems_fallback_stale_prices")  # raised again by the first refresh
    sensor = binary_sensor.AlphaEmsProblemBinarySensor.__new__(
        binary_sensor.AlphaEmsProblemBinarySensor
    )
    sensor.hass = hass
    sensor.coordinator = SimpleNamespace(
        ems_live=ems_runner.LiveSelector(),
        entry=SimpleNamespace(options={}),
        coherence_state=None,
    )
    assert binary_sensor.ISSUE_REPAIR_OPEN in sensor._issues()


def test_sweep_runs_after_the_registry_prime_and_before_the_first_refresh():
    import custom_components.alpha_ems_manager as pkg

    with open(pkg.__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    setup = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry"
    )
    src = ast.unparse(setup)
    prime = src.index("await async_prime_registry(hass, entry.entry_id)")
    sweep = src.index("sweep_fallback_issues(hass)")
    assert prime < sweep < src.index("async_config_entry_first_refresh")


def _published(reason: str) -> str | None:
    live = SimpleNamespace(chosen="alphaess_own", reason=reason)
    return ems_runner.strategy_fields(live)[1]


def test_every_own_mode_reason_is_published_not_unknown_fallback():
    """Pin all ``_own_mode`` call sites and every reason they can pass."""
    import inspect

    from custom_components.alpha_ems_manager.const import NG_FALLBACK_REASON_OPTIONS
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        SIMULTANEOUS_BATTERY,
    )
    from custom_components.alpha_ems_manager.ems.planner.fallback import (
        FallbackReason,
    )

    tree = ast.parse(inspect.getsource(ems_runner))
    args = sorted(
        ast.unparse(n.args[0])
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "_own_mode"
    )
    # A new call site fails here until its reason is added below and mapped.
    assert args == sorted(
        [
            "str(choice.reason)",
            "str(FallbackReason.LP_MISSING)",
            # The first-action gate refuses with its own reason (both sites).
            "LP_GATE_PENDING",
            "LP_GATE_PENDING",
            "stale",
            "simultaneous",
            # Blocked tariffs, or the recovery-only path (#2252) when not blocked.
            "BLOCKED_UNCONFIRMED_TARIFFS if blocked "
            "else str(FallbackReason.LP_RECOVERING)",
            "'modelled_prices_only'",
            "'selector_error'",
        ]
    )
    # ``lp_ok`` is a steering state: the selector never passes it to _own_mode.
    selector = {str(r) for r in FallbackReason} - {str(FallbackReason.LP_OK)}
    reasons = selector | {
        str(FallbackReason.LP_MISSING),
        "stale_prices",
        "stale_pv_forecast",
        SIMULTANEOUS_BATTERY,
        ems_runner.BLOCKED_UNCONFIRMED_TARIFFS,
        "modelled_prices_only",
        "selector_error",
        ems_runner.LP_GATE_PENDING,
    }
    for reason in sorted(reasons):
        published = _published(reason)
        assert published in NG_FALLBACK_REASON_OPTIONS, reason
        assert published != "unknown_fallback", reason
    assert _published("blocked_unconfirmed_tariffs") == "blocked_unconfirmed_tariffs"


def test_a_changed_reason_replaces_the_old_notice_after_one_held_cycle():
    notices = ems_runner.FallbackNotices()
    assert notices.update(True, "solver_failed", False) == (("solver_failed",), ())
    # First cycle of the new reason: held, nothing changes yet.
    assert notices.update(True, "inputs_missing", False) == ((), ())
    # Second consecutive cycle: the old notice is deleted, the new one raised.
    assert notices.update(True, "inputs_missing", False) == (
        ("inputs_missing",),
        ("solver_failed",),
    )
    assert notices.raised == {"inputs_missing"}


def test_the_same_reason_repeated_neither_creates_nor_deletes():
    notices = ems_runner.FallbackNotices()
    notices.update(True, "solver_failed", False)
    for _ in range(4):
        assert notices.update(True, "solver_failed", False) == ((), ())


def test_alternating_reasons_show_exactly_one_notice_without_churn():
    notices = ems_runner.FallbackNotices()
    created: list[str] = []
    deleted: list[str] = []
    for cycle in range(10):
        reason = "solver_failed" if cycle % 2 == 0 else "inputs_missing"
        create, delete = notices.update(True, reason, False)
        created.extend(create)
        deleted.extend(delete)
    assert created == ["solver_failed"]
    assert deleted == []
    assert notices.raised == {"solver_failed"}


def test_a_held_reason_is_forgotten_by_an_lp_cycle():
    notices = ems_runner.FallbackNotices()
    notices.update(True, "solver_failed", False)
    notices.update(True, "inputs_missing", False)
    notices.update(False, None, True)
    # The earlier sighting no longer counts: held again, not replaced.
    assert notices.update(True, "inputs_missing", False) == ((), ())


def test_three_lp_cycles_still_clear_the_raised_notice_after_a_swap():
    notices = ems_runner.FallbackNotices()
    notices.update(True, "solver_failed", False)
    notices.update(True, "inputs_missing", False)
    notices.update(True, "inputs_missing", False)
    assert notices.update(False, None, True) == ((), ())
    assert notices.update(False, None, True) == ((), ())
    assert notices.update(False, None, True) == ((), ("inputs_missing",))
    assert notices.raised == set()


def test_lp_recovering_is_raised_only_when_the_recovery_stalls():
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    assert notices.update(True, "lp_recovering", False) == (
        ("lp_recovering",),
        (),
    )
    assert notices.update(True, "lp_recovering", False) == ((), ())


def test_a_normal_recovery_never_raises_and_a_other_reason_resets_the_count():
    notices = ems_runner.FallbackNotices()
    for _ in range(3):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    assert notices.update(False, None, True) == ((), ())
    for _ in range(9):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    assert notices.update(True, "solver_failed", False)[0] == ("solver_failed",)
    notices = ems_runner.FallbackNotices()
    for _ in range(9):
        notices.update(True, "lp_recovering", False)
    assert notices.update(True, "no_plan", False)[0] == ("no_plan",)
    for _ in range(9):
        assert notices.update(True, "lp_recovering", False)[0] == ()


def test_a_raised_recovering_notice_clears_after_lp_steering():
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES):
        notices.update(True, "lp_recovering", False)
    deleted = ()
    for _ in range(ems_runner.NOTICE_CLEAR_CYCLES):
        deleted = notices.update(False, None, True)[1]
    assert deleted == ("lp_recovering",)


def test_a_missing_plan_then_recovery_below_the_limit_never_raises():
    notices = ems_runner.FallbackNotices()
    assert notices.update(True, "lp_missing", False) == ((), ())
    for _ in range(4):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    for _ in range(ems_runner.NOTICE_CLEAR_CYCLES):
        assert notices.update(False, None, True) == ((), ())
    assert notices.raised == set()


def test_lp_missing_is_raised_exactly_on_the_stall_limit():
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_missing", False) == ((), ())
    assert notices.update(False, None, True) == ((), ())
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_missing", False) == ((), ())
    assert notices.update(True, "lp_missing", False) == (("lp_missing",), ())


def test_the_stall_count_is_shared_between_missing_and_recovering():
    notices = ems_runner.FallbackNotices()
    assert notices.update(True, "lp_missing", False) == ((), ())
    assert notices.update(True, "lp_recovering", False) == ((), ())
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 3):
        assert notices.update(True, "lp_missing", False) == ((), ())
    assert notices.update(True, "lp_missing", False) == (("lp_missing",), ())


def test_another_reason_resets_the_missing_count_and_raises_at_once():
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        notices.update(True, "lp_missing", False)
    assert notices.update(True, "solver_failed", False)[0] == ("solver_failed",)
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_missing", False)[0] == ()


def _own_mode_coord(mode, floor_plan):
    """A fallen-back coordinator, with the attributes the floor enforcement reads."""
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    assert _run(coord) == () and coord.ems_live.own_mode_active
    coord.control_mode = mode
    coord.config = SimpleNamespace(control_execution_enabled=True, dry_run=False)
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=None, schedule_save=lambda: None
    )
    coord._carried = None
    coord._quarter = None
    coord._floor_hold = None
    coord.data = {"battery_plan": floor_plan}
    coord._ownership_now = lambda snapshot, now: OWNERSHIP_OWNED
    return coord


@pytest.mark.parametrize("floor", [11, 31], ids=["on-not-raised", "on-raised"])
@pytest.mark.parametrize("mode", [CONTROL_MODE_OFF, CONTROL_MODE_SHADOW])
def test_own_mode_floor_enforcement_is_silent_in_off_and_shadow(issues, mode, floor):
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    reserve = BatteryReserve(
        configured_min_soc_percent=floor - 1,
        effective_min_soc_percent=floor - 1,
        source="configured",
    )
    coord = _own_mode_coord(mode, SimpleNamespace(reserve=reserve))
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        result = asyncio.run(coord._async_enforce_floor_hold(NOW, None))
    assert result == "not_live"
    execute.assert_not_called()
    assert coord._floor_hold is None


@pytest.mark.parametrize("floor", [11, 31], ids=["on-not-raised", "on-raised"])
def test_own_mode_writes_the_floor_hold_when_control_is_active(issues, floor):
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_floor_hold,
    )
    from custom_components.alpha_ems_manager.battery import BatteryReserve
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE

    reserve = BatteryReserve(
        configured_min_soc_percent=floor - 1,
        effective_min_soc_percent=floor - 1,
        source="configured",
    )
    coord = _own_mode_coord(CONTROL_MODE_ACTIVE, SimpleNamespace(reserve=reserve))
    coord._discharge_cutoff_readback = lambda: 4
    coord._read_soc_percent = lambda: float(floor)  # at the floor: the hold applies
    sent = []

    async def send(steps, *, now, verify):
        sent.append(steps)
        return True

    coord._async_send_locked = send
    snapshot = SimpleNamespace(dispatch_active=False, dispatch_duration_minutes=None)
    result = asyncio.run(coord._async_enforce_floor_hold(NOW, snapshot))
    assert result == "written"
    # beta.77.1: no prior duration, so the first current dead-man (3 min, 180 s).
    assert sent == [plan_dispatch_floor_hold(floor, 3.0)]
    # Idempotent: the standing hold is not sent again.
    assert asyncio.run(coord._async_enforce_floor_hold(NOW, snapshot)) == "held"
    assert len(sent) == 1


def test_recovery_timeout_and_gate_pending_are_published_with_their_own_option():
    assert _published("recovery_timeout") == "recovery_timed_out"
    assert _published("lp_gate_pending") == "gate_pending"
    assert _published("lp_recovering") == "recovering"


def test_recovery_timeout_raises_its_notice_at_once():
    notices = ems_runner.FallbackNotices()
    assert notices.update(True, "recovery_timeout", False) == (
        ("recovery_timeout",),
        (),
    )


def test_gate_pending_cycles_neither_count_towards_the_stall_nor_raise():
    """The gate resolves itself or ends at the recovery deadline (timeout)."""
    notices = ems_runner.FallbackNotices()
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES * 3):
        assert notices.update(True, "lp_gate_pending", False) == ((), ())
    assert notices.raised == set()
    # Gate cycles reset the count: a stall needs a full run of its own again.
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    assert notices.update(True, "lp_gate_pending", False) == ((), ())
    for _ in range(ems_runner.RECOVERY_STALL_CYCLES - 1):
        assert notices.update(True, "lp_recovering", False) == ((), ())
    assert notices.update(True, "lp_recovering", False) == (("lp_recovering",), ())
