"""Shadow ``kind: mid`` peak records (#4758).

Mode: shadow, default off (``execution_post_stop_peak_shadow``). Synthetic
second-by-second series; no household data.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.const import (
    MAX_POST_STOP_PEAKS_REMEMBERED,
    MID_PEAK_QUIET_S,
    POST_STOP_PEAK_WINDOW_S,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.mid_peak_shadow import (
    MarginTally,
    MidPeakTracker,
    margin_bin,
    margin_pct,
)

T0 = datetime(2026, 12, 28, 9, 41, 4, tzinfo=UTC)
CEIL = 8000.0


def run(tracker, series, *, last_write=None, soc=99.4, reserve=99.0, blocked=False):
    """series: (battery_discharge_w, export_w) per second; returns the events."""
    events = []
    for s, (dis, exp) in enumerate(series):
        socv = soc(s) if callable(soc) else soc
        events += tracker.step(
            T0 + timedelta(seconds=s),
            dis,
            exp,
            0.0,
            socv,
            reserve,
            CEIL,
            last_write,
            blocked=blocked,
        )
    return events


SPIKE = [(10000.0, 8500.0)] * 3 + [(0.0, 0.0)] * 5  # ~3 s spike, then quiet
QUIET = [(0.0, 0.0)] * 15


def closed(events):
    return [r for n, r in events if n == "close"]


def test_spike_gives_one_record_without_own_write() -> None:
    ev = run(MidPeakTracker(), SPIKE + QUIET)
    recs = closed(ev)
    assert len(recs) == 1 and [n for n, _ in ev] == ["open", "close"]
    rec = recs[0]
    assert rec["kind"] == "mid" and rec["flag"] == "mid_discharge_spike"
    assert rec["last_own_write_kind"] == "none"
    assert rec["seconds_since_last_own_write"] is None
    assert rec["max_battery_discharge_w"] == 10000.0
    assert rec["max_grid_export_w"] == 8500.0
    assert rec["export_wh"] > 0


def test_below_ceiling_opens_nothing() -> None:
    assert run(MidPeakTracker(), [(CEIL, 9000.0)] * 20) == []


def test_closes_after_quiet_time_not_before() -> None:
    t = MidPeakTracker(quiet_s=MID_PEAK_QUIET_S)
    ev = run(t, SPIKE + [(0.0, 0.0)] * 5)  # < 10 s quiet after the spike
    assert closed(ev) == [] and t.is_open
    ev = run(MidPeakTracker(), SPIKE + QUIET)
    assert len(closed(ev)) == 1


def test_window_cap_closes_a_long_peak() -> None:
    ev = run(MidPeakTracker(window_s=POST_STOP_PEAK_WINDOW_S), [(10000.0, 0.0)] * 40)
    rec = closed(ev)[0]
    assert rec["duration_s"] == POST_STOP_PEAK_WINDOW_S


def test_soc_crossing_the_reserve() -> None:
    soc = lambda s: 99.6 - 0.2 * s  # noqa: E731
    rec = closed(run(MidPeakTracker(), SPIKE + QUIET, soc=soc))[0]
    assert rec["soc_before"] == 99.6
    assert rec["soc_after"] < 99.0 and rec["soc_crossed_reserve"] is True
    assert rec["reserve_readback_pct"] == 99.0


def test_soc_staying_above_reserve_is_not_crossed() -> None:
    soc = lambda s: 99.6 - 0.01 * s  # noqa: E731
    rec = closed(run(MidPeakTracker(), SPIKE + QUIET, soc=soc))[0]
    assert rec["soc_crossed_reserve"] is False


def test_names_the_latest_own_write() -> None:
    lw = (T0 - timedelta(seconds=2.3), "reserve_raise")
    rec = closed(run(MidPeakTracker(), SPIKE + QUIET, last_write=lw))[0]
    assert rec["last_own_write_kind"] == "reserve_raise"
    assert rec["seconds_since_last_own_write"] == 2.3


def test_blocked_by_a_pending_record_then_new_peak_opens() -> None:
    t = MidPeakTracker()
    assert run(t, SPIKE, blocked=True) == []
    ev = run(t, SPIKE + QUIET, blocked=False)
    assert len(closed(ev)) == 1


def test_bad_inputs_do_not_raise() -> None:
    t = MidPeakTracker()
    assert t.step(T0, None, None, None, None, None, None, None) == []
    assert t.step(T0, float("nan"), 1.0, 0.0, None, None, CEIL, None) == []
    ev = run(t, [(10000.0, None)] * 3 + [(None, None)] * 3 + QUIET)
    assert len(closed(ev)) == 1


# --- coordinator wiring ------------------------------------------------------


def make(option=True, applied=None):
    c = object.__new__(AlphaEmsCoordinator)
    c.config = SimpleNamespace(
        execution_post_stop_peak_shadow=option,
        grid_power_sign="positive_import",
        battery_max_discharge_kw=8.0,
    )
    c.hass = MagicMock()
    c._post_stop_pending = c._post_start_pending = c._stop_hold_gap_pending = None
    c._live_hold_conflicts = []
    c._post_stop_peaks = []
    c._post_stop_unsub = None
    c._mid_peak = MidPeakTracker()
    c._mid_peak_day_acc = {}
    c._applied_setpoint_kw = applied
    c._last_control_write = None
    c.series = {"battery": 0.0, "grid": 0.0}
    c._canonical_battery_power_w = lambda: -c.series["battery"]
    c._read_power = lambda entity: c.series["grid"]
    c.resolved_entity = lambda name: name
    c._read_soc_percent = lambda: 99.4
    c._bind_backup_reserve_writer = lambda: SimpleNamespace(
        fresh_readback_pct=lambda: 99.0, _real=SimpleNamespace(write_log=[])
    )
    c.current_prices = lambda now: (0.3, 0.1)
    return c


@pytest.fixture
def timer(monkeypatch):
    unsub = MagicMock()
    track = MagicMock(return_value=unsub)
    monkeypatch.setattr(coordinator_module, "async_track_time_interval", track)
    return track, unsub


def tick(c, second, battery, grid):
    c.series.update(battery=battery, grid=grid)
    c._note_post_stop_peak(T0 + timedelta(seconds=second))


def drive(c, start=0):
    for s in range(40):
        battery, grid = (10000.0, -8500.0) if s < 3 else (0.0, 0.0)
        tick(c, start + s, battery, grid)


def test_option_off_creates_nothing_and_arms_nothing(timer) -> None:
    track, _ = timer
    c = make(option=False)
    c._arm_mid_sampler()
    drive(c)
    assert c._post_stop_peaks == [] and track.call_count == 0


def test_option_on_records_a_mid_peak_with_kind_through_property_and_block(
    timer,
) -> None:
    c = make()
    drive(c)
    [rec] = c.post_stop_peak
    assert rec["kind"] == "mid" and rec["flag"] == "mid_discharge_spike"
    assert "_price" not in rec
    shell = SimpleNamespace(
        control_report=None,
        post_stop_peak=c.post_stop_peak,
        mid_peak_day=c.mid_peak_day,
    )
    block = diagnostics_module._execution_block(shell)
    assert block["post_stop_peak"][0]["kind"] == "mid"
    assert set(block["mid_peak_day"]) >= {"count", "export_kwh", "eur"}


def test_mid_peak_day_counts_euros_and_resets_at_midnight(timer, monkeypatch) -> None:
    c = make()
    drive(c)
    now = {"v": T0}
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: now["v"])
    day = c.mid_peak_day
    assert day["count"] == 1 and day["export_kwh"] > 0
    assert day["eur"] == pytest.approx(day["export_kwh"] * 0.1, abs=1e-3)
    now["v"] = T0 + timedelta(days=1)
    assert c.mid_peak_day["count"] == 0 and c.mid_peak_day["eur"] == 0.0


def test_no_mid_record_while_a_stop_record_is_pending(timer) -> None:
    c = make(applied=-1.8)
    c._open_post_stop_peak(T0, "plan_end", "row", -1.8, 0.4)
    c._applied_setpoint_kw = 0.0
    for s in range(31):
        tick(c, s, 10000.0 if s < 3 else 0.0, 0.0)
    assert [r["kind"] for r in c.post_stop_peak] == ["stop"]
    drive(c, start=40)
    assert [r["kind"] for r in c.post_stop_peak] == ["stop", "mid"]


def test_no_mid_record_while_a_dispatch_is_active(timer) -> None:
    c = make(applied=-1.8)
    drive(c)
    assert c._post_stop_peaks == []


def test_list_stays_bounded(timer) -> None:
    c = make()
    for i in range(MAX_POST_STOP_PEAKS_REMEMBERED + 5):
        drive(c, start=i * 100)
    assert len(c._post_stop_peaks) == MAX_POST_STOP_PEAKS_REMEMBERED


def test_helper_exception_never_breaks_the_tick(timer) -> None:
    c = make()
    c._read_soc_percent = MagicMock(side_effect=RuntimeError("boom"))
    drive(c)  # no raise
    # #4884 AC-7: a failing SoC read keeps the record, with an unknown margin
    [rec] = c._post_stop_peaks
    assert rec["margin_pct"] is None and rec["soc_before"] is None


def test_sampler_arm_and_cancel_lifecycle(timer) -> None:
    track, unsub = timer
    c = make(option=True)
    c._arm_mid_sampler()
    c._arm_mid_sampler()
    assert track.call_count == 1
    c._maybe_cancel_post_stop_timer()  # idle, option on: no-op
    assert unsub.call_count == 0
    c._applied_setpoint_kw = -2.0  # a dispatch becomes active
    c._maybe_cancel_post_stop_timer()
    assert unsub.call_count == 1 and c._post_stop_unsub is None
    c._applied_setpoint_kw = None
    c._arm_mid_sampler()
    c.config = SimpleNamespace(
        **{**vars(c.config), "execution_post_stop_peak_shadow": False}
    )
    c._maybe_cancel_post_stop_timer()
    assert unsub.call_count == 2


def test_arm_skipped_with_a_dispatch_active(timer) -> None:
    track, _ = timer
    c = make(applied=-2.0)
    c._arm_mid_sampler()
    assert track.call_count == 0


def test_last_own_write_classification() -> None:
    c = make()
    log = [
        {"at": "2026-12-28T09:15:09+00:00", "level": 20, "kind": "financial"},
        {"at": "2026-12-28T09:30:05+00:00", "level": 10, "kind": "financial"},
    ]
    c._bind_backup_reserve_writer = lambda: SimpleNamespace(
        _real=SimpleNamespace(write_log=log)
    )
    when, kind = c._last_own_write()
    assert kind == "reserve_lower" and when.minute == 30
    c._last_control_write = datetime(2026, 12, 28, 9, 35, tzinfo=UTC)
    c._applied_setpoint_kw = -1.0
    assert c._last_own_write()[1] == "dispatch_start"
    c._applied_setpoint_kw = None
    assert c._last_own_write()[1] == "dispatch_stop"


# --- margin fields and bins (#4884) ------------------------------------------


@pytest.mark.parametrize(
    ("margin", "key"),
    [(0.4, "lt1"), (0.99, "lt1"), (1.0, "1to5"), (3, "1to5"), (5, "ge5"), (50, "ge5")],
)
def test_margin_bin_edges(margin, key) -> None:
    assert margin_bin(margin) == key


def test_margin_helpers_handle_unknown_values() -> None:
    assert margin_bin(None) is None and margin_bin("x") is None
    assert margin_pct(None, 5.0) is None and margin_pct(50.0, None) is None
    assert margin_pct("n/a", 5.0) is None and margin_pct(float("nan"), 5.0) is None
    assert margin_pct(99.4, 99.0) == 0.4


def test_mid_record_carries_margin_and_reserve() -> None:
    rec = closed(run(MidPeakTracker(), SPIKE + QUIET, soc=99.456, reserve=99.0))[0]
    assert rec["margin_pct"] == 0.46 and rec["reserve_pct"] == 99.0
    assert rec["reserve_readback_pct"] == 99.0  # existing key unchanged


@pytest.mark.parametrize(("soc", "reserve"), [(None, 99.0), (99.4, None), ("x", 99.0)])
def test_mid_record_margin_none_when_an_input_is_unknown(soc, reserve) -> None:
    [rec] = closed(run(MidPeakTracker(), SPIKE + QUIET, soc=soc, reserve=reserve))
    assert rec["margin_pct"] is None


def test_margin_tally_bins_seconds_and_peaks_and_resets_on_a_new_day() -> None:
    t = MarginTally()
    for s, m in enumerate([0.4, 0.4, 3.0, 50.0, 50.0, None]):
        t.tick(T0 + timedelta(seconds=s), "d1", m)
    t.peak("d1", 0.4)
    t.peak("d1", None)
    snap = t.snapshot("d1")
    assert set(snap) == {"lt1", "1to5", "ge5"}
    assert snap["lt1"] == {"seconds": 1.0, "peaks": 1}
    assert snap["1to5"] == {"seconds": 1.0, "peaks": 0}
    assert snap["ge5"] == {"seconds": 2.0, "peaks": 0}
    assert t.snapshot("d2")["lt1"] == {"seconds": 0.0, "peaks": 0}
    t.tick(T0 + timedelta(seconds=9), "d2", 0.1)
    t.tick(T0 + timedelta(seconds=10), "d2", 0.1)
    assert t.snapshot("d2")["lt1"]["seconds"] == 1.0
    assert t.snapshot("d1")["lt1"]["seconds"] == 0.0  # old day is gone


def test_margin_tally_ignores_long_gaps_and_pauses() -> None:
    t = MarginTally()
    t.tick(T0, "d", 0.4)
    t.tick(T0 + timedelta(seconds=60), "d", 0.4)
    t.pause()
    t.tick(T0 + timedelta(seconds=61), "d", 0.4)
    assert t.snapshot("d")["lt1"]["seconds"] == 0.0


def test_coordinator_publishes_margin_bins_and_skips_own_dispatch(
    timer, monkeypatch
) -> None:
    c = make()
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: T0)
    drive(c)  # soc 99.4, reserve 99.0: margin 0.4 -> bin lt1
    day = c.mid_peak_day
    assert day["min_margin_pct"] == 0.4
    bins = day["margin_bins"]
    assert bins["lt1"]["peaks"] == 1 and bins["lt1"]["seconds"] >= 30
    assert bins["1to5"] == {"seconds": 0.0, "peaks": 0}
    before = bins["lt1"]["seconds"]
    c._applied_setpoint_kw = -1.0  # own dispatch active: no sample counts
    for s in range(40, 50):
        tick(c, s, 0.0, 0.0)
    assert c.mid_peak_day["margin_bins"]["lt1"]["seconds"] == before


def test_coordinator_survives_a_broken_soc_reader(timer, monkeypatch) -> None:
    c = make()
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: T0)

    def boom():
        raise RuntimeError("no soc")

    c._read_soc_percent = boom
    drive(c)
    [rec] = c.post_stop_peak
    assert rec["margin_pct"] is None and rec["reserve_pct"] == 99.0
    assert c.mid_peak_day["margin_bins"]["lt1"]["seconds"] == 0.0
