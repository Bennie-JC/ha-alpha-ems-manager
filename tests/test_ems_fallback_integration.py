"""AlphaESS own-mode fallback: no new admission, one repair issue per reason."""

from __future__ import annotations

import ast
import asyncio
from datetime import timedelta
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

from .test_ems_live_steering import (
    CHARGING,
    LEGACY,
    NOW,
    PKG,
    _coord,
    _outcome,
)

#: The retired option value, spelled out for these tests.
STEERING_LEGACY_DP = "legacy_dp"

NO_SOLVER = _outcome([], status="no_solver")


def _run(coord, legacy=LEGACY):
    return asyncio.run(coord._async_live_targets(legacy, NOW, MagicMock()))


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


def test_no_solver_and_no_dp_admits_nothing_and_raises_one_issue(issues):
    create, _ = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    for _ in range(ems_runner.DP_GRACE_CYCLES):
        out = _run(coord, ())
    assert out == () and coord.ems_live.own_mode_active
    create.assert_called_once()
    args, kwargs = create.call_args
    assert args[1:] == (coord_mod.DOMAIN, "ems_fallback_dp_unavailable")
    assert kwargs["is_fixable"] is False
    assert kwargs["translation_key"] == "ems_fallback"
    assert kwargs["translation_placeholders"] == {"reason": "dp unavailable"}


def test_steering_alphaess_own_admits_nothing(issues):
    create, _ = issues
    coord = _issue_coord(STEERING_ALPHAESS_OWN, None)
    assert _run(coord) == ()
    assert coord.ems_live.source == "alphaess_own"
    assert create.call_args.args[2] == "ems_fallback_steering_own"
    coord.ems_shadow.async_run.assert_not_called()


def test_legacy_dp_without_dp_publishes_nothing(issues):
    create, _ = issues
    coord = _issue_coord(STEERING_LEGACY_DP, None)
    for _ in range(ems_runner.DP_GRACE_CYCLES - 1):
        assert _run(coord, ()) == () and coord.ems_live.own_mode_active
    create.assert_not_called()
    assert _run(coord, ()) == ()
    create.assert_called_once()
    assert create.call_args.args[2] == "ems_fallback_dp_unavailable"


def test_dp_unavailable_streak_is_broken_by_a_healthy_cycle():
    notices = ems_runner.FallbackNotices()
    grace = ems_runner.DP_GRACE_CYCLES
    for _ in range(grace - 1):
        assert notices.update(True, "dp_unavailable", False)[0] == ()
    assert notices.update(False, "steering_legacy", False, True)[0] == ()
    for _ in range(grace - 1):
        assert notices.update(True, "dp_unavailable", False)[0] == ()
    assert notices.update(True, "dp_unavailable", False)[0] == ("dp_unavailable",)
    assert notices.update(True, "dp_unavailable", False)[0] == ()


def test_other_reasons_are_raised_on_the_first_cycle():
    for reason in ("solver_failed", "inputs_missing"):
        notices = ems_runner.FallbackNotices()
        assert notices.update(True, reason, False)[0] == (reason,)


def test_legacy_dp_issue_clears_after_healthy_dp_cycles(issues):
    create, delete = issues
    coord = _issue_coord(STEERING_LEGACY_DP, None)
    for _ in range(ems_runner.DP_GRACE_CYCLES):
        _run(coord, ())
    create.assert_called_once()
    for _ in range(ems_runner.NOTICE_CLEAR_CYCLES - 1):
        _run(coord, LEGACY)
    delete.assert_not_called()
    _run(coord, LEGACY)
    delete.assert_called_once()
    assert delete.call_args.args[2] == "ems_fallback_dp_unavailable"


def test_missing_solver_alone_with_dp_available_is_not_own_mode(issues):
    create, delete = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    out = _run(coord, LEGACY)
    assert out == LEGACY and not coord.ems_live.own_mode_active
    assert coord.ems_live.source == "dp"
    create.assert_not_called()
    delete.assert_not_called()


def test_one_issue_over_five_cycles_deleted_after_three_lp_cycles(issues):
    create, delete = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    for _ in range(ems_runner.DP_GRACE_CYCLES + 2):
        _run(coord, ())
    assert create.call_count == 1
    delete.assert_not_called()
    # The LP recovers: the chain needs 3 ok cycles before it steers, then the
    # notice needs 3 LP cycles of its own.
    coord.ems_shadow.async_run = AsyncMock(return_value=CHARGING)
    sources = []
    for _ in range(8):
        _run(coord, LEGACY)
        sources.append(coord.ems_live.source)
        if delete.called:
            break
    # The DP steering while the LP recovers counts as healthy too.
    assert sources[-1] in ("dp", "lp") and delete.called
    delete.assert_called_once()
    assert delete.call_args.args[1:] == (
        coord_mod.DOMAIN,
        "ems_fallback_dp_unavailable",
    )


@pytest.mark.parametrize("mode", [CONTROL_MODE_OFF, CONTROL_MODE_SHADOW])
def test_off_and_shadow_raise_the_issue_with_zero_adapter_writes(issues, mode):
    """The hook is independent of the control mode and never reaches the adapter."""
    create, _ = issues
    coord = _issue_coord(STEERING_EMS_LP, NO_SOLVER)
    coord.hass = MagicMock()
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        for _ in range(ems_runner.DP_GRACE_CYCLES):
            assert _run(coord, ()) == ()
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
        out = selector.select(STEERING_ALPHAESS_OWN, None, LEGACY, now)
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
    for steering in (STEERING_ALPHAESS_OWN, STEERING_LEGACY_DP):
        selector.select(steering, None, (), NOW)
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
