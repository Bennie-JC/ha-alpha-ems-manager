"""Truth table of the LP suspension predicate and the runner's suspend/resume."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.outage import const as outage_const
from custom_components.alpha_ems_manager.ems.outage.lp_suspend import lp_suspended
from custom_components.alpha_ems_manager.ems_runner import (
    LiveSelector,
    ShadowRunner,
    lp_suspended_now,
)
from custom_components.alpha_ems_manager.ems_runtime.shadow import live_targets
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


@pytest.fixture(autouse=True)
def _executor_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    """Suspension assertions assume an outage executor is wired."""
    monkeypatch.setattr(outage_const, "OUTAGE_EXECUTOR_WIRED", True)


@pytest.mark.parametrize(
    ("auto", "confirmed", "recovering"),
    list(itertools.product([False, True], repeat=3)),
)
def test_truth_table(auto: bool, confirmed: bool, recovering: bool) -> None:
    expected = auto and (confirmed or recovering)
    assert (
        lp_suspended(
            auto_control_on=auto, outage_confirmed=confirmed, recovering=recovering
        )
        is expected
    )


def _coord(state: str | None, *, auto: bool = True, gate: bool = True):
    return SimpleNamespace(
        entry=SimpleNamespace(data={}, options={"outage_automatic_control": auto}),
        outage_approval={
            "simulation_approved": gate,
            "shadow_days": [f"2026-12-0{d}" for d in range(1, 8)],
        },
        outage_shadow=SimpleNamespace(summary=SimpleNamespace(cycles=3 if gate else 0)),
        data={"outage": {"state": state}} if state else {},
        ems_shadow=ShadowRunner(),
        ems_live=LiveSelector(),
        config=SimpleNamespace(),
    )


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("confirmed", True),
        ("recovering", True),
        ("normal", False),
        ("suspected", False),
        ("flickering", False),
        (None, False),
    ],
)
def test_runner_input_follows_published_state(state, expected) -> None:
    assert lp_suspended_now(_coord(state)) is expected


@pytest.mark.parametrize(
    "kwargs", [{"auto": False}, {"gate": False}], ids=["shadow", "gate-closed"]
)
def test_shadow_mode_never_suspends(kwargs) -> None:
    assert lp_suspended_now(_coord("confirmed", **kwargs)) is False


@pytest.mark.parametrize("state", ["confirmed", "recovering"])
def test_open_gate_without_executor_keeps_lp_running(monkeypatch, state) -> None:
    monkeypatch.setattr(outage_const, "OUTAGE_EXECUTOR_WIRED", False)
    assert lp_suspended_now(_coord(state)) is False
    monkeypatch.setattr(outage_const, "OUTAGE_EXECUTOR_WIRED", True)
    assert lp_suspended_now(_coord(state)) is True


async def test_live_targets_write_nothing_during_outage_and_replan_after() -> None:
    coord = _coord("confirmed")
    coord.entry.options["steering"] = "ems_lp"
    coord._lp_ran_this_refresh = False
    coord.ems_shadow.last_outcome = object()
    coord.ems_live._last_ok = (object(), None)

    assert await live_targets(coord, None, None) == ()
    assert coord._lp_ran_this_refresh is False
    assert coord.ems_shadow.suspended is True

    # Recovery done: the old plan is discarded on the edge, before any write.
    old_loop = coord.ems_shadow.loop
    coord.data = {"outage": {"state": "normal"}}
    coord.ems_shadow.sync_suspension(coord)
    assert coord.ems_shadow.suspended is False
    assert coord.ems_shadow.loop is not old_loop
    assert coord.ems_shadow.last_outcome is None
    assert coord.ems_live._last_ok is None


@pytest.mark.parametrize(("state", "writes"), [("confirmed", 0), ("normal", 1)])
async def test_async_run_writes_only_when_not_suspended(state, writes) -> None:
    runner = ShadowRunner()
    mocks = {n: AsyncMock() for n in ("_write_ev", "_write_boiler", "_write_airco")}
    for name, mock in mocks.items():
        setattr(runner, name, mock)
    runner._emergency = SimpleNamespace(
        async_prepare=AsyncMock(side_effect=lambda c, o, n, i: i),
        async_finish=AsyncMock(),
    )
    outcome = SimpleNamespace(
        status="idle",
        plan=None,
        horizon_fallback=False,
        trigger=None,
        retry_after_s=None,
    )
    coord = _coord(state)
    coord.hass = SimpleNamespace(async_add_executor_job=AsyncMock(return_value=outcome))
    snapshot = SimpleNamespace(
        price_low_confidence=(),
        year_totals=None,
        input_build_failed=(),
        netting_headroom=None,
        pv_curtail_supported=False,
    )
    built = SimpleNamespace(
        reason=ems_runner.OK,
        inputs=SimpleNamespace(problem=SimpleNamespace(steps=4, step_h=0.25)),
        netting=None,
        device_build_failed=(),
    )
    base = "custom_components.alpha_ems_manager.ems_runtime."
    with (
        patch.object(ems_runner, "snapshot_from_refresh", return_value=snapshot),
        patch.object(ems_runner, "recovery_status", return_value=None),
        patch.object(ems_runner, "input_guard", return_value=None),
        patch.object(ems_runner, "build_problem_inputs", return_value=built),
        patch.object(ShadowRunner, "_with_ev", lambda self, c, n, i: i),
        patch.object(ShadowRunner, "_share_plan_limits"),
        patch.object(ShadowRunner, "_set_insight"),
        patch.object(ShadowRunner, "_record_device_plans"),
        patch(base + "weather_notice.sync_weather_issue"),
        patch(base + "registry_notice.async_prime_registry", new=AsyncMock()),
        patch(base + "registry_notice.sync_registry_issue"),
    ):
        await runner.async_run(
            coord, datetime(2026, 12, 14, 12, tzinfo=UTC), SimpleNamespace(tz=UTC)
        )
    # The outage blocks the EV, so its (off) intent is still written to stop a
    # running charge; boiler and airco stay silent while suspended.
    # The boiler is called in both states since #3899 (3a24ebe): suspended, it
    # only gets the TTL fallback to its base setpoint (fallback_only=True, no
    # intent computed); the airco stays silent while suspended.
    expected = {
        "_write_ev": 1,
        "_write_boiler": 1,
        "_write_airco": writes,
    }
    for name, mock in mocks.items():
        assert mock.await_count == expected[name], name
    assert mocks["_write_boiler"].await_args.kwargs["fallback_only"] is (
        state == "confirmed"
    )
