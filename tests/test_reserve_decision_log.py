"""#3257: one reserve decision log. Synthetic values only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.const import (
    MAX_CONTROL_EVENTS_REPORTED,
    RESERVE_DECISION_LOG_MAX,
)

DOC = (
    Path(__file__).resolve().parents[1] / "docs" / "ems-ng" / "RESERVE_DECISION_LOG.md"
)
T0 = datetime(2030, 1, 2, 10, 0, tzinfo=UTC)
ENTRY_KEYS = {"at", "kind", "value", "source", "benefit_eur", "reason", "quarter_start"}


class _Store:
    def __init__(self) -> None:
        self.diagnostics_counters = None
        self.saves = 0

    def schedule_save(self) -> None:
        self.saves += 1


def _shell(store: _Store | None = None):
    from collections import deque

    c = object.__new__(mod.AlphaEmsCoordinator)
    c.store = store or _Store()
    c._completed_quarters = deque()
    c._control_events = []
    c._dispatch_gap_records = []
    c._reserve_decisions = []
    c._export_refusals = {}
    c._recent_stops = deque(maxlen=10)
    c._last_stop = None
    c._restart_count = 0
    c._last_saved_counters = None
    c.backup_reserve = br.BackupReserveWriter()
    return c


def _restart(store: _Store):
    c = _shell(store)
    c._restore_diagnostics_counters()
    return c


def test_charge_not_started_survives_more_than_the_ring_of_gap_records() -> None:
    c = _shell()
    q = T0
    c._note_charge_not_started("no_soc_headroom", q, 96.0)
    for k in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        c._note_dispatch_gap({"kind": "booking_skip", "at": f"t{k}", "reason": "x"})
    assert not [r for r in c.dispatch_gap_report if r["kind"] == "charge_not_started"]
    (entry,) = [e for e in c.reserve_decision_log if e["kind"] == "charge_not_started"]
    assert entry["reason"] == "no_soc_headroom"
    assert entry["quarter_start"] == q.isoformat()
    assert entry["value"] == 96.0
    assert set(entry) == ENTRY_KEYS


def test_decisions_refusals_and_withheld_survive_the_ring_and_have_fields() -> None:
    c = _shell()
    c._note_reserve_decision(
        "financial_decision",
        value=80.0,
        source="financial_plan",
        reason="raise",
        benefit_eur=0.42,
        at="2030-01-02T10:00:00+00:00",
    )
    c._note_reserve_decision(
        "refusal",
        value=81,
        source="writer",
        reason="min_interval",
        at="2030-01-02T10:05:00+00:00",
    )
    c._note_reserve_decision(
        "release_withheld",
        value=80.0,
        source="financial_plan",
        reason="below_min_benefit",
        benefit_eur=0.01,
        at="2030-01-02T10:10:00+00:00",
    )
    for k in range(MAX_CONTROL_EVENTS_REPORTED * 3):
        c._note_dispatch_gap({"kind": "booking_skip", "at": f"t{k}", "reason": "x"})
    log = c.reserve_decision_log
    assert [e["kind"] for e in log] == [
        "financial_decision",
        "refusal",
        "release_withheld",
    ]
    assert log[0]["benefit_eur"] == 0.42
    assert log[1]["reason"] == "min_interval"
    assert log[2]["benefit_eur"] == 0.01


def test_an_unchanged_decision_is_not_repeated_but_a_changed_one_is() -> None:
    c = _shell()
    for _ in range(3):
        c._note_reserve_decision(
            "refusal", value=70, source="writer", reason="min_interval"
        )
    assert len(c.reserve_decision_log) == 1
    c._note_reserve_decision("refusal", value=70, source="writer", reason="daily_cap")
    assert len(c.reserve_decision_log) == 2


def test_the_log_is_capped_at_its_own_limit_keeping_the_newest() -> None:
    c = _shell()
    for k in range(RESERVE_DECISION_LOG_MAX + 7):
        c._note_reserve_decision(
            "refusal", value=k, source="writer", reason="r", at=f"2030-01-02T{k:04d}"
        )
    assert len(c._reserve_decisions) == RESERVE_DECISION_LOG_MAX
    assert c._reserve_decisions[-1]["value"] == RESERVE_DECISION_LOG_MAX + 6


def test_the_log_survives_a_restart() -> None:
    store = _Store()
    c = _shell(store)
    c._note_reserve_decision(
        "financial_decision",
        value=75.0,
        source="financial_plan",
        reason="raise",
        benefit_eur=1.5,
    )
    c._note_charge_not_started("no_ownership", T0, None)
    assert store.saves >= 1
    again = _restart(store)
    assert [e["kind"] for e in again.reserve_decision_log] == [
        "financial_decision",
        "charge_not_started",
    ]
    assert again.reserve_decision_log[0]["benefit_eur"] == 1.5


def test_corrupt_stored_decisions_are_dropped() -> None:
    store = _Store()
    store.diagnostics_counters = {
        "restart_count": 1,
        "reserve_decisions": ["x", {"kind": 5}, {"kind": "refusal", "bad": [1]}],
    }
    again = _restart(store)
    assert [e["kind"] for e in again._reserve_decisions] == ["refusal"]
    assert "bad" not in again._reserve_decisions[0]


def test_writes_come_from_write_log_today_with_time_value_kind_and_source() -> None:
    c = _shell()
    ledger = c.backup_reserve._real
    ledger.roll("d0")
    ledger.record(1.0, "2030-01-02T09:00:00+00:00", 30, "emergency", "written")
    ledger.record(2.0, "2030-01-02T11:00:00+00:00", 60, "financial", "written")
    c._note_reserve_decision(
        "refusal", value=61, source="writer", reason="r", at="2030-01-02T10:00:00+00:00"
    )
    log = c.reserve_decision_log
    assert [(e["at"][11:13], e["kind"]) for e in log] == [
        ("09", "write_emergency"),
        ("10", "refusal"),
        ("11", "write_financial"),
    ]
    assert log[0]["value"] == 30 and log[0]["source"] == "emergency"
    assert log[2]["value"] == 60 and log[2]["source"] == "financial_plan"
    assert all(set(e) == ENTRY_KEYS for e in log)
    # No second write log: nothing of the writes is stored with the decisions.
    assert c._reserve_decisions[0]["kind"] == "refusal"
    assert len(c._reserve_decisions) == 1
    assert len(ledger.write_log) == 2


@pytest.mark.parametrize(
    ("kind", "source"),
    [
        ("emergency", "emergency"),
        ("financial", "financial_plan"),
        ("financial_end", "financial_end"),
        ("financial_reassert", "financial_reassert"),
    ],
)
def test_write_source_by_kind(kind: str, source: str) -> None:
    ledger = br.BackupReserveWriter()._real
    ledger.record(1.0, "t", 40, kind, "written")
    assert ledger.write_log[-1]["source"] == source


def test_a_restored_raise_is_written_with_source_restore() -> None:
    writer = br.BackupReserveWriter()
    writer._write_from_restore = True
    assert writer._write_source("financial") == "restore"
    assert writer._write_source("emergency") == "emergency"
    writer._write_from_restore = False
    assert writer._write_source("financial") == "financial_plan"


def test_a_stored_entry_without_source_restores_with_a_derived_one() -> None:
    old = {"at": "t", "level": 40, "kind": "financial_end", "reason": None}
    assert br.BackupReserveWriter._restore_write_log([old])[0]["source"] == (
        "financial_end"
    )


def _handover_coordinator(benefit: float | None, shell):
    return SimpleNamespace(
        control_mode=mod.CONTROL_MODE_ACTIVE,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: False,
        _record_hold_gate_decision=lambda *a, **k: None,
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: 50.0,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=None,
        decision_explanation=SimpleNamespace(benefit_eur=benefit, action="charge"),
        _note_reserve_decision=shell._note_reserve_decision,
    )


@pytest.mark.parametrize(("benefit", "expected"), [(0.37, 0.37), (None, None)])
def test_financial_handover_logs_a_decision_with_its_benefit(
    monkeypatch, benefit, expected
) -> None:
    shell = _shell()
    coord = _handover_coordinator(benefit, shell)
    monkeypatch.setattr(
        mod, "financial_reserve_target", lambda *a, **k: (80, T0 + timedelta(hours=2))
    )
    monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: [{"x": 1}])
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    assert handover(T0)["financial_target"] == 80.0
    handover(T0 + timedelta(minutes=1))  # same target: logged once
    (entry,) = shell.reserve_decision_log
    assert entry["kind"] == "financial_decision"
    assert entry["value"] == 80.0
    assert entry["benefit_eur"] == expected


def test_a_withheld_release_is_logged_with_its_benefit(monkeypatch) -> None:
    shell = _shell()
    coord = _handover_coordinator(0.01, shell)
    coord._financial_anchor = T0
    coord._financial_last = (80, T0 + timedelta(hours=2))
    monkeypatch.setattr(mod, "financial_reserve_target", lambda *a, **k: None)
    monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: [{"x": 1}])
    monkeypatch.setattr(mod, "_financial_keep_for_charge", lambda *a, **k: {})
    monkeypatch.setattr(
        mod,
        "_financial_keep_for_low_benefit_charge",
        lambda *a, **k: (
            {"financial_target": 80.0},
            {"reason": "below_min_benefit", "benefit_eur": 0.01, "at": T0.isoformat()},
        ),
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    handover(T0)
    (entry,) = shell.reserve_decision_log
    assert entry["kind"] == "release_withheld"
    assert entry["reason"] == "below_min_benefit"
    assert entry["benefit_eur"] == 0.01


def test_a_held_back_write_is_logged_as_a_refusal() -> None:
    c = _shell()
    w = SimpleNamespace(last_decision_reason="held_back:min_interval", pending_pct=64)
    c._note_reserve_refusal(w, T0)
    c._note_reserve_refusal(
        SimpleNamespace(last_decision_reason="written", pending_pct=1), T0
    )
    (entry,) = c.reserve_decision_log
    assert entry["kind"] == "refusal"
    assert entry["reason"] == "min_interval"
    assert entry["value"] == 64


@pytest.mark.parametrize(
    "token",
    [
        "reserve_decision_log",
        "financial_decision",
        "release_withheld",
        "refusal",
        "charge_not_started",
        "write_emergency",
        "benefit_eur",
        "financial_reassert",
        "restore",
        "RESERVE_DECISION_LOG_MAX",
    ],
)
def test_the_doc_names_the_key_and_every_kind(token: str) -> None:
    assert token in DOC.read_text(encoding="utf-8")


def test_a_skipped_hold_is_logged_once_with_its_reason(monkeypatch) -> None:
    shell = _shell()
    coord = _handover_coordinator(0.005, shell)
    coord.backup_reserve = SimpleNamespace(
        release_withheld=None,
        financial_hold_available=True,
        financial_raise_allowed=lambda worthy, now_ts: True,
        financial_target_needs_write=lambda target, soc: True,
    )
    monkeypatch.setattr(
        mod, "financial_reserve_target", lambda *a, **k: (80, T0 + timedelta(hours=2))
    )
    monkeypatch.setattr(
        mod,
        "lp_series_rows",
        lambda *a, **k: [
            {"start": (T0 + timedelta(minutes=15 * k)).isoformat(), "action": "hold"}
            for k in range(4)
        ],
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    assert handover(T0) == {}
    assert handover(T0 + timedelta(minutes=1)) == {}  # same skip: logged once
    (entry,) = shell.reserve_decision_log
    assert entry["kind"] == "hold_skipped"
    assert entry["reason"] == "hold_below_min_benefit"
    assert entry["benefit_eur"] == 0.005
    assert entry["value"] == 80.0


def test_a_write_entry_shows_the_benefit_of_the_write() -> None:
    c = _shell()
    c.backup_reserve._real.roll("d0")
    c.backup_reserve._real.record(0.0, "t0", 50, "financial", "r", None, 0.01)
    c.backup_reserve._real.record(1.0, "t1", 40, "emergency", "r")
    entries = [e for e in c.reserve_decision_log if e["kind"].startswith("write_")]
    assert [e["benefit_eur"] for e in entries] == [0.01, None]


def _note_refusal(c, anchor=None, reason="min_interval") -> None:
    c._note_reserve_decision(
        "refusal", value=70, source="writer", reason=reason, anchor=anchor
    )


def test_identical_entries_without_an_anchor_log_once_and_raise_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    c = _shell()
    with caplog.at_level("ERROR"):
        _note_refusal(c)
        _note_refusal(c)
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    (entry,) = c.reserve_decision_log
    assert "anchor" not in entry
    assert set(entry) == ENTRY_KEYS


@pytest.mark.parametrize("first_anchor", ["a1", None])
def test_anchor_change_between_entries_is_recorded_not_dropped(
    first_anchor, caplog: pytest.LogCaptureFixture
) -> None:
    c = _shell()
    with caplog.at_level("ERROR"):
        _note_refusal(c, anchor=first_anchor)
        _note_refusal(c, anchor=None if first_anchor else "a1")
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    log = c.reserve_decision_log
    assert len(log) == 2
    assert ("anchor" in log[0]) == (first_anchor is not None)
    assert ("anchor" in log[1]) == (first_anchor is None)


def test_identical_entries_with_an_anchor_are_not_repeated() -> None:
    c = _shell()
    _note_refusal(c, anchor="a1")
    _note_refusal(c, anchor="a1")
    (entry,) = c.reserve_decision_log
    assert entry["anchor"] == "a1"


def test_writes_of_earlier_days_and_today_are_listed_once_in_time_order() -> None:
    c = _shell()
    ledger = c.backup_reserve._real
    ledger.roll("2030-01-01")
    ledger.record(1.0, "2030-01-01T20:00:00+00:00", 30, "emergency", "a")
    ledger.roll("2030-01-02")
    ledger.record(2.0, "2030-01-02T09:00:00+00:00", 60, "financial", "b")
    log = c.reserve_decision_log
    assert [(e["at"][:13], e["kind"], e["reason"]) for e in log] == [
        ("2030-01-01T20", "write_emergency", "a"),
        ("2030-01-02T09", "write_financial", "b"),
    ]
    assert all(set(e) == ENTRY_KEYS for e in log)
    assert log[1]["source"] == "financial_plan"
