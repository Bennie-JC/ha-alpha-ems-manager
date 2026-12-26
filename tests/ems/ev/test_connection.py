"""Tests for the pure connection tracker."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from custom_components.alpha_ems_manager.ems.ev.connection import (
    DISAGREEMENT_FLAG_S,
    ConnectionTracker,
    ConnectionVerdict,
    ConnectionWindow,
    SourceAgreement,
    connection_verdict,
)

T0 = datetime(2000, 1, 1, 0, 0, tzinfo=timezone(timedelta(hours=1)))


def t(n: int) -> datetime:
    return T0 + timedelta(minutes=n)


def feed(tr, seq):
    for n, v in seq:
        tr.observe(t(n), v)
    return tr


def test_false_true_false_emits_exact_window():
    tr = feed(ConnectionTracker(), [(0, False), (5, True), (9, True), (20, False)])
    assert tr.windows == [ConnectionWindow(t(5), t(20), False)]
    assert tr.open_window() is None


def test_start_connected_has_unknown_plug_in():
    tr = feed(ConnectionTracker(), [(3, True)])
    assert tr.open_window() == ConnectionWindow(None, None, False)
    feed(tr, [(10, False)])
    assert tr.windows == [ConnectionWindow(None, t(10), False)]
    assert tr.open_window() is None


def test_none_does_not_open_or_close():
    tr = feed(ConnectionTracker(), [(0, None), (1, False), (2, None)])
    assert tr.windows == [] and tr.open_window() is None
    feed(tr, [(3, True)])
    assert tr.open_window() == ConnectionWindow(t(3), None, True)  # gap before plug-in
    feed(tr, [(4, None)])
    assert tr.open_window().unplug is None
    assert tr.windows == []


def test_none_inside_window_marks_incomplete_and_is_kept():
    tr = feed(ConnectionTracker(), [(0, False), (1, True), (2, None)])
    assert tr.open_window() == ConnectionWindow(t(1), None, True)
    feed(tr, [(3, True), (4, False)])
    assert tr.windows == [ConnectionWindow(t(1), t(4), True)]


def test_clean_window_after_incomplete_one_is_complete():
    tr = feed(ConnectionTracker(), [(0, False), (1, True), (2, None), (3, False)])
    feed(tr, [(4, False), (5, True), (6, False)])
    assert tr.windows[1] == ConnectionWindow(t(5), t(6), False)


def test_out_of_order_is_ignored():
    tr = feed(ConnectionTracker(), [(0, False), (10, True)])
    assert tr.observe(t(5), False) is None
    assert tr.open_window() == ConnectionWindow(t(10), None, False)
    assert tr.windows == []


def test_snapshot_roundtrip_open_window():
    tr = feed(ConnectionTracker(), [(0, False), (1, True), (2, None)])
    snap = tr.snapshot()
    assert isinstance(snap, dict)
    back = ConnectionTracker.from_snapshot(snap)
    assert back.open_window() == ConnectionWindow(t(1), None, True)
    feed(back, [(1, False)])  # older than last (2): ignored
    assert back.open_window() is not None
    feed(back, [(7, False)])
    assert back.windows == [ConnectionWindow(t(1), t(7), True)]


def test_snapshot_roundtrip_unknown_start_and_closed():
    back = ConnectionTracker.from_snapshot(
        feed(ConnectionTracker(), [(3, True)]).snapshot()
    )
    assert back.open_window() == ConnectionWindow(None, None, False)
    closed = ConnectionTracker.from_snapshot(
        feed(ConnectionTracker(), [(0, False)]).snapshot()
    )
    feed(closed, [(2, True)])
    assert closed.open_window() == ConnectionWindow(t(2), None, False)


def test_bad_snapshot_gives_fresh_tracker():
    assert ConnectionTracker.from_snapshot(None).open_window() is None
    assert ConnectionTracker.from_snapshot({"last": "junk"}).snapshot()["last"] is None


def test_source_agreement_counts_continuous_disagreement():
    sa = SourceAgreement()
    assert sa.observe(T0, True, False) == 0.0
    assert sa.observe(T0 + timedelta(seconds=77), True, False) == 77.0


def test_source_agreement_resets_on_agreement_or_unknown():
    sa = SourceAgreement()
    sa.observe(T0, True, False)
    assert sa.observe(T0 + timedelta(seconds=30), True, True) == 0.0
    sa.observe(T0 + timedelta(seconds=40), True, False)
    assert sa.observe(T0 + timedelta(seconds=60), True, None) == 0.0
    assert sa.observe(T0 + timedelta(seconds=70), None, False) == 0.0
    # A new disagreement counts from its own first cycle.
    sa.observe(T0 + timedelta(seconds=80), False, True)
    assert sa.observe(T0 + timedelta(seconds=90), False, True) == 10.0


import pytest  # noqa: E402


@pytest.mark.parametrize(
    ("charger", "plug", "expected"),
    [
        (True, True, ConnectionVerdict(True, "ev_state_entity", False)),
        (False, False, ConnectionVerdict(False, "ev_state_entity", False)),
        (True, None, ConnectionVerdict(True, "ev_state_entity", False)),
        (False, None, ConnectionVerdict(False, "ev_state_entity", False)),
        # AC-1: awaiting_start (connected) against the car plug off.
        (True, False, ConnectionVerdict(True, "ev_state_entity", True)),
        (False, True, ConnectionVerdict(False, "ev_state_entity", True)),
        (None, True, ConnectionVerdict(True, "ev_plug_entity", False)),
        (None, False, ConnectionVerdict(False, "ev_plug_entity", False)),
        # AC-2: both unknown.
        (None, None, ConnectionVerdict(None, None, False)),
    ],
)
def test_connection_verdict_truth_table(charger, plug, expected):
    source = None if charger is None else "ev_state_entity"
    assert connection_verdict(charger, source, plug) == expected


def test_disagreement_flag_needs_more_than_the_constant_and_clears():
    sa = SourceAgreement()
    sa.observe(T0, True, False)
    at_limit = sa.observe(T0 + timedelta(seconds=DISAGREEMENT_FLAG_S), True, False)
    assert not at_limit > DISAGREEMENT_FLAG_S
    assert sa.observe(T0 + timedelta(seconds=DISAGREEMENT_FLAG_S + 1), True, False) > (
        DISAGREEMENT_FLAG_S
    )
    assert sa.observe(T0 + timedelta(seconds=DISAGREEMENT_FLAG_S + 2), True, True) == 0
