"""Quarters disrupted by a restart/install/update: external_installation (#5238)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from custom_components.alpha_ems_manager.ems.insight.day_history import (
    EXTERNAL_INSTALLATION,
    FAULT_CAUSES,
    FinanceDay,
    fault_causes_from_sections,
)
from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
    recurring_faults,
)
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.reload_reason import (
    quarter_overlaps_restart,
)
from tests.ems.insight.test_evidence_sections import _trace

T0 = datetime(2030, 1, 1, 16, 15, tzinfo=UTC)
Q = timedelta(minutes=15)
ROOT = Path(__file__).resolve().parents[3] / "custom_components" / "alpha_ems_manager"


def _sections(flagged: set[str], gaps: dict[str, str | None]) -> dict[str, Any]:
    labels = ("16:00", "16:15", "16:30", "16:45", "17:00")
    return {
        "regret": {
            "split": "computed",
            "quarters": {k: {"execution": 0.5} for k in labels},
        },
        "execution": {
            "quarters": {
                k: {
                    "execution_gap": gaps.get(k),
                    **({EXTERNAL_INSTALLATION: True} if k in flagged else {}),
                }
                for k in labels
            }
        },
    }


def test_window_pins_quarter_edges() -> None:
    begin = T0 + timedelta(minutes=2)
    assert quarter_overlaps_restart(T0, begin)  # contains the restart
    assert not quarter_overlaps_restart(T0 - Q, begin)
    assert not quarter_overlaps_restart(T0 + Q, begin)
    # Restart exactly on a boundary: the quarter starting there, not the prior.
    assert quarter_overlaps_restart(T0, T0)
    assert not quarter_overlaps_restart(T0 - Q, T0)
    # Recovery window extends over later quarters, inclusive of its last quarter.
    assert quarter_overlaps_restart(T0 + Q, begin, T0 + Q + timedelta(minutes=1))
    assert not quarter_overlaps_restart(
        T0 + 2 * Q, begin, T0 + Q + timedelta(minutes=1)
    )
    assert not quarter_overlaps_restart(T0, None)


def test_ac2_separate_eur_and_not_in_other_causes() -> None:
    sections = _sections(
        {"16:15", "16:30"},
        {
            "16:00": "not_executed",
            "16:15": "hold_leak",
            "16:30": None,
            "17:00": "hold_leak",
        },
    )
    causes, reason = fault_causes_from_sections(sections)
    assert reason == ""
    assert causes == {
        EXTERNAL_INSTALLATION: 1.0,  # 16:15 (gap replaced) + 16:30 (no gap)
        "not_executed": 0.5,  # 16:00, outside the window
        "hold_leak": 0.5,  # 17:00 only
    }


def test_ac3_day_without_restart_has_no_key() -> None:
    sections = _sections(set(), {"16:00": "not_executed"})
    causes, _ = fault_causes_from_sections(sections)
    assert EXTERNAL_INSTALLATION not in causes


def test_ac5_recurring_faults_accepts_code() -> None:
    days = [
        FinanceDay(
            date=f"2030-01-0{i}",
            missed_execution_eur=1.0,
            fault_causes={EXTERNAL_INSTALLATION: 0.4},
        )
        for i in range(1, 4)
    ]
    out = recurring_faults(days)
    assert EXTERNAL_INSTALLATION in FAULT_CAUSES
    assert EXTERNAL_INSTALLATION in str(out)


def _runner_with(reason_at: datetime | None, deadline: datetime | None = None) -> Any:
    runner = ShadowRunner()
    chain = SimpleNamespace(
        recovery_started_at=None if deadline is None else reason_at,
        recovery_deadline=deadline,
    )
    runner.non_steerable_source = SimpleNamespace(chain=chain)
    return runner


async def test_ac1_quarter_history_and_execution_tagged(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    at = T0 + timedelta(minutes=3)
    coordinator = SimpleNamespace(
        evidence_store=store,
        last_reload_reason={"reason": "entry_reload", "at": at.isoformat()},
    )
    runner = _runner_with(at, T0 + Q + timedelta(minutes=5))
    for i in range(-1, 3):
        runner._record_closed_quarter(coordinator, _trace(slot_start=T0 + i * Q), UTC)
    day = store.get_day("2030-01-01")
    for section in ("quarter_history", "execution"):
        rows = day[section]["quarters"]
        assert rows["16:15"][EXTERNAL_INSTALLATION] is True
        assert rows["16:30"][EXTERNAL_INSTALLATION] is True  # recovery window
        assert EXTERNAL_INSTALLATION not in rows["16:00"]
        assert EXTERNAL_INSTALLATION not in rows["16:45"]


async def test_no_reload_reason_tags_nothing(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    coordinator = SimpleNamespace(evidence_store=store, last_reload_reason=None)
    _runner_with(None)._record_closed_quarter(coordinator, _trace(slot_start=T0), UTC)
    rows = store.get_day("2030-01-01")["quarter_history"]["quarters"]
    assert EXTERNAL_INSTALLATION not in rows["16:15"]


def test_ac4_no_control_path_reads_the_cause() -> None:
    readers = []
    for path in ROOT.rglob("*.py"):
        if re.search(r"external_installation|EXTERNAL_INSTALLATION", path.read_text()):
            readers.append(path.relative_to(ROOT).as_posix())
    allowed = {
        "ems/insight/day_history.py",
        # Maps the cause to its class for the deviation journal (insight record,
        # no control path).
        "ems/insight/deviation_journal.py",
        "ems_runner.py",
        "reload_reason.py",
    }
    assert set(readers) <= allowed, readers
    runner = (ROOT / "ems_runner.py").read_text()
    # The runner only writes the tag; it never reads it back.
    assert not re.search(
        r"\.get\(\s*EXTERNAL_INSTALLATION|\[EXTERNAL_INSTALLATION\]\s*[=!]=", runner
    )
