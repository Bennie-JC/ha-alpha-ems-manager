"""Outage quarters: latch, evidence tag, ledger and learning exclusion."""

from __future__ import annotations

import types
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.planner.committed import SequencedSample
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_ledger_store import LedgerStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.ems_runtime.ledger import feed_weekly_ledger
from tests.ems.insight.test_evidence_sections import _trace

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


def _coord(active: bool = False) -> Any:
    c = SimpleNamespace(_outage_active=active, last_finalized_quarter=None)
    for name in ("_latch_outage_quarter", "is_outage_quarter"):
        setattr(c, name, types.MethodType(getattr(AlphaEmsCoordinator, name), c))
    return c


def test_latch_flags_quarter_active_at_any_refresh() -> None:
    c = _coord(False)
    c._latch_outage_quarter(T0 + timedelta(minutes=1))  # normal at start
    c._outage_active = True
    c._latch_outage_quarter(T0 + timedelta(minutes=7))  # begins mid-quarter
    c._outage_active = False
    c._latch_outage_quarter(T0 + timedelta(minutes=14))  # ends inside it
    assert c.is_outage_quarter(T0)
    assert not c.is_outage_quarter(T0 + timedelta(minutes=15))
    assert not c.is_outage_quarter(T0 - timedelta(minutes=15))


def test_latch_active_at_start_restored_mid_quarter_and_prunes() -> None:
    c = _coord(True)
    c._latch_outage_quarter(T0)
    c._outage_active = False
    c._latch_outage_quarter(T0 + timedelta(minutes=9))
    assert c.is_outage_quarter(T0)
    c.last_finalized_quarter = T0 + timedelta(hours=3)
    c._latch_outage_quarter(T0 + timedelta(hours=3, minutes=1))
    assert not c.is_outage_quarter(T0)


async def test_flagged_quarter_is_stored_with_outage_true(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    c = _coord(True)
    c._latch_outage_quarter(T0 + timedelta(minutes=2))
    c.evidence_store = store
    runner = ShadowRunner()
    runner._record_closed_quarter(c, _trace(), UTC)
    runner._record_closed_quarter(c, _trace(slot_start=T0 + timedelta(minutes=15)), UTC)
    rows = store.get_day("2030-01-01")["execution"]["quarters"]
    assert rows["10:00"]["outage"] is True
    assert "outage" not in rows["10:15"]  # absent reads as not-outage
    assert not rows["10:15"].get("outage", False)


async def test_feed_weekly_ledger_skips_flagged_quarter(hass: Any) -> None:
    ledger = LedgerStore(hass, "e")
    ledger.schedule_save = MagicMock()
    slots = [T0 + timedelta(minutes=15 * i) for i in range(3)]
    samples = [
        SequencedSample(i, LedgerSample("lp", s, 1.0, 2.0, 0.5, 0.25, 0.1))
        for i, s in enumerate(slots)
    ]
    c = _coord(True)
    c._latch_outage_quarter(slots[1])
    c.ledger = ledger
    c.last_finalized_quarter = slots[2]
    c.ems_shadow = SimpleNamespace(committed_samples=samples)
    feed_weekly_ledger(c, ())
    (totals,) = ledger.weeks["lp"].values()
    assert totals.steps == 2


async def test_ingest_teaches_only_unflagged_quarters(
    hass: Any, setup_integration: Any
) -> None:
    """Real ``_ingest``: a flagged quarter is stored but never taught."""
    from custom_components.alpha_ems_manager.quarter import QuarterResult

    coord = setup_integration.runtime_data
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    def _q(i: int) -> QuarterResult:
        s = start + timedelta(minutes=15 * i)
        return QuarterResult(
            start_utc=s, day=s.date(), slot=40 + i, energy_kwh=0.5, coverage=1.0
        )

    coord._outage_active = True
    coord._latch_outage_quarter(start + timedelta(minutes=3))
    coord._outage_active = False
    with (
        patch.object(coord, "_ems_teach_load") as load,
        patch("custom_components.alpha_ems_manager.coordinator.teach_pv") as pv,
        patch.object(coord, "_schedule_battery_learning") as battery,
    ):
        coord._ingest([_q(0)], [])
        assert load.call_count == 0 and pv.call_count == 0
        assert battery.call_count == 0
        assert coord.last_finalized_quarter == _q(0).start_utc  # still finalised
        coord._ingest([_q(1)], [])
        assert load.call_count == 1 and pv.call_count == 1
        assert battery.call_count == 1


def _boundary(flagged_start: datetime | None, now: datetime) -> tuple[Any, Any]:
    from custom_components.alpha_ems_manager import coordinator as mod

    coord = MagicMock(spec=mod.AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord._role_entities = {}
    coord._outage_quarters = {flagged_start} if flagged_start else set()
    with (
        patch.object(mod, "record_outdoor") as outdoor,
        patch.object(mod, "record_indoor") as indoor,
        patch.object(mod, "observed_outdoor_c", return_value=4.5),
        patch.object(mod, "observed_indoor_c", return_value=21.0),
        patch.object(mod, "entry_options", return_value={}),
    ):
        mod.AlphaEmsCoordinator._handle_quarter_boundary(coord, now)
    return outdoor, indoor


def test_boundary_skips_outdoor_and_indoor_for_a_flagged_closing_quarter() -> None:
    now = T0 + timedelta(minutes=15)  # the boundary that closes the T0 quarter
    outdoor, indoor = _boundary(T0, now)
    outdoor.assert_not_called()
    indoor.assert_not_called()


def test_boundary_records_outdoor_and_indoor_for_an_unflagged_quarter() -> None:
    now = T0 + timedelta(minutes=15)
    outdoor, indoor = _boundary(T0 - timedelta(minutes=15), now)
    outdoor.assert_called_once()
    indoor.assert_called_once()
