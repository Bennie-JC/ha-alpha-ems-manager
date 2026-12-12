"""The EMS-NG runtime hook registries and their wiring in the coordinator."""

from __future__ import annotations

import ast
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems_runtime import hooks as hooks_mod
from custom_components.alpha_ems_manager.ems_runtime.hooks import (
    EmsHooks,
    fire_finalised_quarter,
    fire_refresh,
    register_finalised_quarter,
    register_refresh,
)
from custom_components.alpha_ems_manager.quarter import QuarterResult

COORDINATOR_PATH = Path(coordinator_module.__file__)


def _coord() -> Any:
    return create_autospec(AlphaEmsCoordinator, instance=True)


def _quarter(start: datetime, coverage: float = 1.0) -> QuarterResult:
    return QuarterResult(
        start_utc=start,
        day=start.date(),
        slot=40,
        energy_kwh=0.5,
        coverage=coverage,
    )


# -- registries ---------------------------------------------------------------


def test_listeners_fire_in_registration_order() -> None:
    hooks, calls, coord = EmsHooks(), [], _coord()
    register_finalised_quarter(hooks, lambda c, q: calls.append(("a", q)))
    register_finalised_quarter(hooks, lambda c, q: calls.append(("b", q)))
    register_refresh(hooks, lambda c, v: calls.append(("r1", v)))
    register_refresh(hooks, lambda c, v: calls.append(("r2", v)))
    fire_finalised_quarter(hooks, coord, (("2026-06-01", 3),))
    fire_refresh(hooks, coord, "view")
    assert calls == [
        ("a", (("2026-06-01", 3),)),
        ("b", (("2026-06-01", 3),)),
        ("r1", "view"),
        ("r2", "view"),
    ]


def test_a_raising_listener_is_logged_and_the_rest_continue(
    caplog: pytest.LogCaptureFixture,
) -> None:
    hooks, calls = EmsHooks(), []

    def boom(*_: Any) -> None:
        raise RuntimeError("listener broke")

    register_finalised_quarter(hooks, boom)
    register_finalised_quarter(hooks, lambda c, q: calls.append("q"))
    register_refresh(hooks, boom)
    register_refresh(hooks, lambda c, v: calls.append("r"))
    with caplog.at_level(logging.WARNING, logger=hooks_mod.__name__):
        fire_finalised_quarter(hooks, _coord(), ())
        fire_refresh(hooks, _coord(), None)
    assert calls == ["q", "r"]
    assert sum("listener failed" in r.getMessage() for r in caplog.records) == 2


def test_no_listeners_and_no_registry_do_nothing() -> None:
    fire_finalised_quarter(EmsHooks(), _coord(), ())
    fire_refresh(EmsHooks(), _coord(), None)
    fire_finalised_quarter(None, _coord(), ())
    fire_refresh(None, _coord(), None)


# -- coordinator surface --------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "_ems_persist",
        "_schedule_battery_learning",
        "async_learn_battery",
        "_async_run_shadow",
        "_async_live_targets",
        "_sync_fallback_issues",
    ],
)
def test_moved_methods_still_exist_on_the_class(name: str) -> None:
    assert hasattr(AlphaEmsCoordinator, name)


def test_init_still_assigns_the_ems_attributes() -> None:
    tree = ast.parse(COORDINATOR_PATH.read_text(encoding="utf-8"))
    cls = next(
        n
        for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "AlphaEmsCoordinator"
    )
    init = next(
        n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"
    )
    assigned = {
        t.attr
        for node in ast.walk(init)
        for t in (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign)
            else []
        )
        if isinstance(t, ast.Attribute)
        and isinstance(t.value, ast.Name)
        and t.value.id == "self"
    }
    expected = {
        "ems_shadow",
        "ems_store",
        "ems_learned",
        "ems_live",
        "ems_fallback_notices",
        "learned_battery",
        "_lp_ran_this_refresh",
        "ems_hooks",
        "_external_writes",
        "weather",
    }
    assert expected <= assigned


# -- wiring -----------------------------------------------------------------------


async def test_finalised_quarter_hook_fires_once_per_batch(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    seen: list[Any] = []
    register_finalised_quarter(coordinator.ems_hooks, lambda c, q: seen.append((c, q)))
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    batch = [_quarter(start + timedelta(minutes=15 * i)) for i in range(3)]
    coordinator._ingest(batch, [])
    assert len(seen) == 1
    got_coord, pairs = seen[0]
    assert got_coord is coordinator
    assert isinstance(pairs, tuple) and len(pairs) == 3
    assert [p[0] for p in pairs] == [q.day for q in batch]
    indexes = [p[1] for p in pairs]
    assert indexes == sorted(set(indexes))  # storage order, one index each


async def test_finalised_quarter_hook_skips_rejected_and_empty_batches(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    seen: list[Any] = []
    register_finalised_quarter(coordinator.ems_hooks, lambda c, q: seen.append(q))
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    coordinator._ingest([], [])
    coordinator._ingest([_quarter(start, coverage=0.0)], [])
    assert seen == []
    # A rejected quarter next to an accepted one is not in the payload.
    ok = _quarter(start + timedelta(minutes=15))
    coordinator._ingest([_quarter(start, coverage=0.0), ok], [])
    assert len(seen) == 1 and len(seen[0]) == 1


async def test_ingest_works_without_ems_hooks(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    del coordinator.ems_hooks
    coordinator._ingest([_quarter(datetime(2026, 6, 1, 10, 0, tzinfo=UTC))], [])


async def test_a_raising_finalised_listener_does_not_break_ingest(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    calls: list[int] = []

    def boom(*_: Any) -> None:
        raise RuntimeError("x")

    register_finalised_quarter(coordinator.ems_hooks, boom)
    register_finalised_quarter(coordinator.ems_hooks, lambda c, q: calls.append(1))
    coordinator._ingest([_quarter(datetime(2026, 6, 1, 10, 0, tzinfo=UTC))], [])
    assert calls == [1]


@pytest.mark.parametrize("lp_ran", [False, True])
async def test_refresh_hook_fires_exactly_once_per_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry, lp_ran: bool
) -> None:
    coordinator = setup_integration.runtime_data
    seen: list[Any] = []
    register_refresh(coordinator.ems_hooks, lambda c, v: seen.append((c, v)))
    shadow = AsyncMock(return_value=None)

    async def live(now: Any, view: Any, before: Any = ()) -> Any:
        coordinator._lp_ran_this_refresh = lp_ran
        return coordinator.execution_targets

    with (
        patch.object(coordinator, "_async_run_shadow", shadow),
        patch.object(coordinator, "_async_live_targets", live),
    ):
        await coordinator.async_refresh()
    assert len(seen) == 1
    assert seen[0][0] is coordinator
    assert type(seen[0][1]) is coordinator_module.RefreshView
    assert shadow.await_count == (0 if lp_ran else 1)
    assert coordinator._lp_ran_this_refresh is False


async def test_refresh_works_without_ems_hooks(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    del coordinator.ems_hooks
    await coordinator.async_refresh()
    assert coordinator.last_update_success


def test_mock_self_without_hooks_is_a_no_op() -> None:
    me = MagicMock(spec=[])
    fire_finalised_quarter(getattr(me, "ems_hooks", None), me, ())
    fire_refresh(getattr(me, "ems_hooks", None), me, None)
