"""Runtime adapter of the outage failsafe: latch, notice, merge, single clear caller."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager.ems.outage.failsafe import FailsafeState
from custom_components.alpha_ems_manager.ems.outage.validation_gate import (
    effective_auto_control,
)
from custom_components.alpha_ems_manager.ems_runtime.outage_failsafe import (
    async_clear_failsafe,
    async_on_failsafe_trip,
)
from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

PKG = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"


class _FakeInner:
    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.data = data

    async def async_load(self) -> Any:
        return self.data

    async def async_save(self, data: dict[str, Any]) -> None:
        self.data = data


def _store(data: dict[str, Any] | None = None) -> OutageApprovalStore:
    store = OutageApprovalStore.__new__(OutageApprovalStore)
    store._store = _FakeInner(data)
    return store


async def test_trip_persists_latch_and_raises_one_notice() -> None:
    store = _store({"simulation_approved": True, "approved_at": "t"})
    state, reason = FailsafeState().trip("exception")
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.owner_notices.ir"
    ) as ir_mock:
        assert await async_on_failsafe_trip(MagicMock(), store, state, reason)
        assert not await async_on_failsafe_trip(MagicMock(), store, state, reason)
    assert ir_mock.async_create_issue.call_count == 1
    assert ir_mock.async_create_issue.call_args.kwargs["translation_key"] == (
        "outage_failsafe"
    )
    # The approval survives the trip (merge, not rewrite).
    assert await store.async_load() == {
        "simulation_approved": True,
        "approved_at": "t",
        "shadow_forced": True,
        "shadow_days": [],
        "shadow_cycles_total": 0,
        "shadow_safety_hits": 0,
    }


async def test_untripped_state_does_nothing() -> None:
    store = _store(None)
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.owner_notices.ir"
    ) as ir_mock:
        assert not await async_on_failsafe_trip(
            MagicMock(), store, FailsafeState(), "x"
        )
    assert not ir_mock.async_create_issue.called
    assert store._store.data is None


async def test_approving_keeps_the_latch() -> None:
    store = _store({"shadow_forced": True})
    await store.async_save({"simulation_approved": True, "approved_at": "t"})
    loaded = await store.async_load()
    assert loaded["shadow_forced"] is True
    assert loaded["simulation_approved"] is True


async def test_latch_survives_reload_and_keeps_auto_control_off() -> None:
    store = _store({"simulation_approved": True, "approved_at": "t"})
    with patch("custom_components.alpha_ems_manager.ems_runtime.owner_notices.ir"):
        await async_on_failsafe_trip(
            MagicMock(), store, FailsafeState().trip("e")[0], "e"
        )
    reloaded = _store(store._store.data)
    approval = await reloaded.async_load()
    assert approval["shadow_forced"] is True
    assert not effective_auto_control(
        True,
        shadow_export_present=True,
        simulation_approved=approval["simulation_approved"],
        shadow_forced=approval["shadow_forced"],
        shadow_days=99,
    )


async def test_clear_resets_only_the_latch_and_the_notice() -> None:
    store = _store(
        {"simulation_approved": True, "approved_at": "t", "shadow_forced": True}
    )
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.owner_notices.ir"
    ) as ir_mock:
        await async_clear_failsafe(MagicMock(), store)
    assert ir_mock.async_delete_issue.call_count == 1
    loaded = await store.async_load()
    assert loaded["shadow_forced"] is False
    assert loaded["simulation_approved"] is True


def test_only_the_options_flow_calls_clear_failsafe() -> None:
    callers = []
    for path in PKG.rglob("*.py"):
        text = path.read_text()
        if re.search(r"async_clear_failsafe\(", text):
            callers.append(path.name)
    assert sorted(callers) == ["config_flow.py", "outage_failsafe.py"]
    flow = (PKG / "config_flow.py").read_text()
    assert len(re.findall(r"async_clear_failsafe\(", flow)) == 1
    assert "failsafe_latched and want_auto and want_approved" in flow


def test_nothing_clears_the_latch_elsewhere() -> None:
    allowed = {"outage_failsafe.py", "failsafe.py", "config_flow.py", "ems_store.py"}
    for path in PKG.rglob("*.py"):
        text = path.read_text()
        if path.name not in allowed:
            assert not re.search(r"""["']shadow_forced["']\s*:\s*False""", text), (
                path.name
            )
    # The store only reads the latch (a missing key reads as False); it never
    # resets it on its own.
    assert "shadow_forced=False" not in (PKG / "ems_store.py").read_text()


def test_gate_read_sites_pass_the_latch() -> None:
    for name in ("ems_runtime/outage_shadow.py", "ems_runner.py"):
        assert 'approval.get("shadow_forced") is True' in (PKG / name).read_text()


async def test_shadow_evidence_round_trips_is_capped_and_keeps_the_approval() -> None:
    store = _store({"simulation_approved": True, "approved_at": "t"})
    days = [f"2026-{m:02d}-{d:02d}" for m in (1, 2, 3, 4) for d in range(1, 29)]
    await store.async_save(
        {
            "shadow_days": [*days, "junk"],
            "shadow_cycles_total": 5,
            "shadow_safety_hits": 2,
        }
    )
    loaded = await _store(store._store.data).async_load()
    assert loaded["shadow_days"] == sorted(days)[-60:]
    assert loaded["shadow_cycles_total"] == 5
    assert loaded["shadow_safety_hits"] == 2
    assert loaded["simulation_approved"] is True


async def test_malformed_evidence_loads_as_zero() -> None:
    loaded = await _store(
        {"shadow_days": 5, "shadow_cycles_total": -1, "shadow_safety_hits": True}
    ).async_load()
    assert loaded["shadow_days"] == []
    assert loaded["shadow_cycles_total"] == 0
    assert loaded["shadow_safety_hits"] == 0
