"""Shadow diagnostic ``execution.post_stop_peak`` (#4678).

Mode: shadow, default off (``execution_post_stop_peak_shadow``). A bare
coordinator with a fake clock and synthetic sensor series; all data is synthetic.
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
    POST_STOP_PEAK_WINDOW_S,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.decision import (
    HOLD_NOT_EXECUTABLE,
    QuarterDecision,
)

T0 = datetime(2026, 12, 28, 3, 16, 5, tzinfo=UTC)
SIGN_CONVENTION = {"battery": "negative_is_charge", "grid": "positive_is_import"}


def make(option=True, applied_kw=-1.8, load_kw=0.4):
    c = object.__new__(AlphaEmsCoordinator)
    c.config = SimpleNamespace(
        execution_post_stop_peak_shadow=option, grid_power_sign="positive_import"
    )
    c.hass = MagicMock()
    c._live_hold_conflicts = []
    c._post_stop_pending = None
    c._post_stop_peaks = []
    c._post_stop_unsub = None
    c.series = {"battery": 0.0, "grid": 0.0}
    c._canonical_battery_power_w = lambda: (
        None if c.series["battery"] is None else -c.series["battery"]
    )
    c._read_power = lambda entity: c.series["grid"]
    c.resolved_entity = lambda name: name
    c.opened = (applied_kw, load_kw)
    return c


@pytest.fixture(autouse=True)
def timer_unsub(monkeypatch):
    unsub = MagicMock()
    monkeypatch.setattr(
        coordinator_module, "async_track_time_interval", lambda *a, **k: unsub
    )
    return unsub


def stop(c, at=T0, applied_kw=-1.8, load_kw=0.4):
    c._open_post_stop_peak(at, "plan_end", "row", applied_kw, load_kw)


def sample(c, second, battery, grid):
    c.series["battery"] = battery
    c.series["grid"] = grid
    c._note_post_stop_peak(T0 + timedelta(seconds=second))


def run_incident(c):
    for s in range(0, 40):
        if s < 3:
            sample(c, s, -2000.0, 2400.0)
        elif s < 13:
            sample(c, s, 11000.0, -10000.0)
        else:
            sample(c, s, 0.0, 300.0)


def test_incident_series_gives_peaks_energy_and_flag() -> None:
    """AC-2/AC-3: the synthetic series of the 28-12 incident."""
    c = make()
    stop(c)
    run_incident(c)
    [rec] = c.post_stop_peak
    assert rec["stop_at"] == T0.isoformat()
    assert rec["reason"] == "plan_end" and rec["scope"] == "row"
    assert rec["applied_kw_before"] == -1.8
    assert rec["window_s"] == POST_STOP_PEAK_WINDOW_S
    assert rec["max_battery_discharge_w"] == pytest.approx(11000, abs=1)
    assert rec["max_grid_export_w"] == pytest.approx(10000, abs=1)
    assert rec["t_max_discharge_s"] == pytest.approx(3, abs=1)
    assert rec["t_max_export_s"] == pytest.approx(3, abs=1)
    assert rec["discharge_wh_over_load"] == pytest.approx(29.4, rel=0.1)
    assert rec["export_wh"] == pytest.approx(27.8, rel=0.1)
    assert rec["samples"] == 30
    assert rec["sign_convention"] == SIGN_CONVENTION
    assert rec["flag"] == "post_stop_discharge_spike"
    assert c._post_stop_pending is None


def test_option_off_records_nothing() -> None:
    """AC-1: with the default the stop opens no record and no timer."""
    c = make(option=False)
    stop(c)
    run_incident(c)
    assert c.post_stop_peak == []
    assert c._post_stop_pending is None and c._post_stop_unsub is None


def test_stop_without_samples_closes_cleanly() -> None:
    """AC-5: no sample inside 30 s -> samples 0, no flag."""
    c = make()
    stop(c)
    c._note_post_stop_peak(T0 + timedelta(seconds=31))
    [rec] = c.post_stop_peak
    assert rec["samples"] == 0
    assert "flag" not in rec


@pytest.mark.parametrize("applied", [None, 0.0, 1.5])
def test_discharge_without_charging_before_has_no_flag(applied) -> None:
    """AC-5: applied_kw_before None or >= 0 and export <= 2000 -> no flag."""
    c = make()
    stop(c, applied_kw=applied)
    for s in range(0, 32):
        sample(c, s, 5000.0, 100.0)
    [rec] = c.post_stop_peak
    assert rec["max_battery_discharge_w"] == 5000
    assert "flag" not in rec


def test_big_export_flags_even_without_charging_before() -> None:
    c = make()
    stop(c, applied_kw=None)
    for s in range(0, 32):
        sample(c, s, 0.0, -3000.0)
    [rec] = c.post_stop_peak
    assert rec["flag"] == "post_stop_discharge_spike"


def test_charging_battery_is_no_discharge() -> None:
    c = make()
    stop(c)
    for s in range(0, 32):
        sample(c, s, -2000.0, 2400.0)
    [rec] = c.post_stop_peak
    assert rec["max_battery_discharge_w"] == 0
    assert rec["max_grid_export_w"] == 0
    assert "flag" not in rec


def test_missing_sensor_does_not_raise() -> None:
    """AC-4: a missing sensor or a failing reader never breaks the tick."""
    c = make()
    stop(c)
    c.series["battery"] = None
    c.series["grid"] = None
    c._note_post_stop_peak(T0 + timedelta(seconds=1))
    assert c._post_stop_pending["samples"] == 0

    def boom():
        raise RuntimeError("sensor gone")

    c._canonical_battery_power_w = boom
    c._note_post_stop_peak(T0 + timedelta(seconds=2))  # must not raise
    c._note_post_stop_peak(T0 + timedelta(seconds=40))
    assert len(c.post_stop_peak) == 1


def test_list_is_bounded() -> None:
    """AC-4: the list keeps the newest MAX_POST_STOP_PEAKS_REMEMBERED."""
    c = make()
    for i in range(MAX_POST_STOP_PEAKS_REMEMBERED + 5):
        at = T0 + timedelta(minutes=i)
        stop(c, at=at)
        c._note_post_stop_peak(at + timedelta(seconds=31))
    peaks = c.post_stop_peak
    assert len(peaks) == MAX_POST_STOP_PEAKS_REMEMBERED
    assert (
        peaks[-1]["stop_at"]
        == (T0 + timedelta(minutes=MAX_POST_STOP_PEAKS_REMEMBERED + 4)).isoformat()
    )


def test_a_second_stop_closes_the_open_record() -> None:
    c = make()
    stop(c)
    sample(c, 1, 0.0, 0.0)
    stop(c, at=T0 + timedelta(seconds=5))
    assert len(c.post_stop_peak) == 1
    assert c._post_stop_pending["stop_at"] == (T0 + timedelta(seconds=5)).isoformat()


def test_timer_cancelled_on_close(timer_unsub) -> None:
    c = make()
    stop(c)
    assert c._post_stop_unsub is timer_unsub
    c._note_post_stop_peak(T0 + timedelta(seconds=31))
    timer_unsub.assert_called_once()
    assert c._post_stop_unsub is None


def test_stop_links_the_live_hold_flip() -> None:
    """AC-6: the flip of the stop's quarter gets post_stop_peak_ref."""
    c = make()
    c._live_hold_conflicts = [
        {
            "kind": "live_hold_flip",
            "quarter_start": datetime(2026, 12, 28, 3, 15, tzinfo=UTC).isoformat(),
            "post_stop_peak_ref": None,
        },
        {
            "kind": "live_hold_flip",
            "quarter_start": "other",
            "post_stop_peak_ref": None,
        },
    ]
    stop(c)
    assert c._live_hold_conflicts[0]["post_stop_peak_ref"] == T0.isoformat()
    assert c._live_hold_conflicts[1]["post_stop_peak_ref"] is None


def test_diagnostics_publishes_the_records() -> None:
    c = make()
    stop(c)
    run_incident(c)
    shell = SimpleNamespace(control_report=None, post_stop_peak=c.post_stop_peak)
    block = diagnostics_module._execution_block(shell)
    assert len(block["post_stop_peak"]) == 1


# --- post-start records (#4747) ---------------------------------------------

STOP_FIELDS = {
    "stop_at",
    "reason",
    "scope",
    "applied_kw_before",
    "window_s",
    "max_battery_discharge_w",
    "max_grid_export_w",
    "t_max_discharge_s",
    "t_max_export_s",
    "samples",
    "discharge_wh_over_load",
    "export_wh",
    "sign_convention",
    "margin_pct",
    "reserve_pct",
}


def start(c, at=T0, applied_kw=-0.5, load_kw=0.4):
    c._open_post_start_peak(at, applied_kw, load_kw)


def test_start_opens_a_record_with_kind_start() -> None:
    """AC-1: kind start, start_at, same fields, sampled for the window."""
    c = make()
    start(c)
    run_incident(c)
    [rec] = c.post_stop_peak
    assert rec["kind"] == "start" and rec["start_at"] == T0.isoformat()
    assert "stop_at" not in rec
    assert rec["window_s"] == POST_STOP_PEAK_WINDOW_S
    assert rec["samples"] == 30
    assert rec["max_battery_discharge_w"] == pytest.approx(11000, abs=1)
    assert STOP_FIELDS - {"stop_at"} <= set(rec)
    assert c._post_start_pending is None and c._post_stop_pending is None


def test_stop_record_keeps_its_fields_plus_kind() -> None:
    """AC-2."""
    c = make()
    stop(c)
    run_incident(c)
    [rec] = c.post_stop_peak
    assert set(rec) == STOP_FIELDS | {"kind", "flag", *NEW_KEYS}
    assert rec["kind"] == "stop"


def test_stop_then_start_yield_two_records_and_starts_close_only_starts() -> None:
    """AC-3."""
    c = make()
    stop(c)
    start(c, at=T0 + timedelta(seconds=10))
    assert c._post_stop_pending is not None and c._post_start_pending is not None
    assert c.post_stop_peak == []
    for s in range(1, 45):
        sample(c, s, 0.0, 0.0)
    kinds = sorted(r["kind"] for r in c.post_stop_peak)
    assert kinds == ["start", "stop"]
    assert c._post_stop_pending is None and c._post_start_pending is None

    c = make()
    start(c)
    sample(c, 1, 0.0, 0.0)
    start(c, at=T0 + timedelta(seconds=5))
    assert [r["kind"] for r in c.post_stop_peak] == ["start"]
    assert c._post_start_pending["start_at"] == (T0 + timedelta(seconds=5)).isoformat()


def test_record_without_kind_reads_as_stop() -> None:
    """AC-4: coordinator property, diagnostics block and the flip link."""
    c = make()
    c._post_stop_peaks = [{"stop_at": "x", "samples": 1}]
    assert c.post_stop_peak[0]["kind"] == "stop"
    shell = SimpleNamespace(
        control_report=None, post_stop_peak=[{"stop_at": "x", "samples": 1}]
    )
    assert diagnostics_module._execution_block(shell)["post_stop_peak"][0]["kind"] == (
        "stop"
    )
    c._live_hold_conflicts = [
        {
            "kind": "live_hold_flip",
            "quarter_start": datetime(2026, 12, 28, 3, 15, tzinfo=UTC).isoformat(),
            "post_stop_peak_ref": None,
        }
    ]
    start(c)  # a start never links
    assert c._live_hold_conflicts[0]["post_stop_peak_ref"] is None
    stop(c)
    assert c._live_hold_conflicts[0]["post_stop_peak_ref"] == T0.isoformat()


def test_start_flag_small_row_large_discharge_only() -> None:
    """AC-5: 09:00Z-shaped series flags; a big own row does not."""
    c = make()
    start(c, applied_kw=-0.5)
    for s in range(0, 32):
        sample(c, s, 9000.0 if 2 < s < 8 else 0.0, -8000.0 if 2 < s < 8 else 0.0)
    assert c.post_stop_peak[0]["flag"] == "post_start_discharge_spike"

    c = make()
    start(c, applied_kw=-5.0)
    for s in range(0, 32):
        sample(c, s, 9000.0, 0.0)
    assert "flag" not in c.post_stop_peak[0]


def test_start_option_off_opens_nothing() -> None:
    """AC-6 (record side): option off -> no record, no timer."""
    c = make(option=False)
    start(c)
    assert getattr(c, "_post_start_pending", None) is None
    assert c._post_stop_unsub is None and c.post_stop_peak == []


def test_docs_name_executed_versus_absorbed_export() -> None:
    """AC-7."""
    from pathlib import Path

    root = Path(__file__).parent.parent / "docs"
    assert "Executed versus absorbed export" in (
        root / "en" / "diagnostics.md"
    ).read_text(encoding="utf-8")
    assert "Uitgevoerde versus geabsorbeerde export" in (
        root / "nl" / "diagnostics.md"
    ).read_text(encoding="utf-8")


def test_stop_and_start_records_carry_the_margin_fields() -> None:
    """#4884 AC-2: margin and reserve taken at the start of the record."""
    c = make()
    c._read_soc_percent = lambda: 52.5
    c._bind_backup_reserve_writer = lambda: SimpleNamespace(
        fresh_readback_pct=lambda: 50.0
    )
    stop(c)
    start(c)
    c._read_soc_percent = lambda: 10.0  # later changes do not leak in
    run_incident(c)
    recs = {r["kind"]: r for r in c.post_stop_peak}
    for kind in ("stop", "start"):
        assert recs[kind]["margin_pct"] == 2.5
        assert recs[kind]["reserve_pct"] == 50.0


def test_stop_record_margin_is_none_when_inputs_are_unknown_or_broken() -> None:
    """#4884 AC-7: unknown or failing inputs keep the record, margin None."""
    c = make()  # no SoC reader or writer at all: reads raise
    stop(c)
    c._read_soc_percent = lambda: "n/a"
    c._bind_backup_reserve_writer = lambda: SimpleNamespace(
        fresh_readback_pct=lambda: 50.0
    )
    start(c)
    run_incident(c)
    assert len(c.post_stop_peak) == 2
    for rec in c.post_stop_peak:
        assert rec["margin_pct"] is None
    assert {r["kind"]: r["reserve_pct"] for r in c.post_stop_peak} == {
        "stop": None,
        "start": 50.0,
    }


NEW_KEYS = (
    "stop_kind",
    "battery_w_at_stop",
    "grid_w_at_stop",
    "seconds_stop_to_peak",
    "seconds_stop_to_cleanup",
    "cleanup_kind",
    "battery_covers_load",
)


def _decision(action, hold_reason=None, start=None):
    return QuarterDecision(
        start=start or coordinator_module.containing_quarter_start(T0),
        action=action,
        power_kw=0.0,
        reason=None,
        purchase_class=None,
        floor_kwh=0.0,
        plan_id="p",
        hold_reason=hold_reason,
    )


def _live(c, decisions, source=None):
    c.ems_live = SimpleNamespace(
        source=coordinator_module.SOURCE_LP if source is None else source,
        quarter_decisions=decisions,
    )


@pytest.mark.parametrize(
    ("reason", "kind"),
    [
        ("deadman_not_refreshed", "deadman_expiry"),
        ("quarter_decision_hold", "quarter_decision"),
        ("plan_end", "own_enable_off"),
        (None, "own_enable_off"),
    ],
)
def test_stop_kind_from_reason(reason, kind) -> None:
    """AC-1."""
    c = make()
    c._open_post_stop_peak(T0, reason, "row", -1.8, 0.4)
    assert c._post_stop_pending["stop_kind"] == kind
    assert coordinator_module._post_stop_kind(reason) == kind


def test_start_record_has_none_of_the_new_keys() -> None:
    """AC-1: a start record is unchanged."""
    c = make()
    c._open_post_start_peak(T0, -1.8, 0.4)
    rec = c._post_start_pending
    assert all(k not in rec for k in NEW_KEYS)


def test_stop_time_powers_are_signed_in_record_convention() -> None:
    """AC-2: charge 2300 W is -2300, import 2400 W is +2400, export negative."""
    c = make()
    c.series.update(battery=-2300.0, grid=2400.0)
    stop(c)
    rec = c._post_stop_pending
    assert rec["battery_w_at_stop"] == -2300.0
    assert rec["grid_w_at_stop"] == 2400.0
    c2 = make()
    c2.series.update(battery=800.0, grid=-1500.0)
    stop(c2)
    assert c2._post_stop_pending["battery_w_at_stop"] == 800.0
    assert c2._post_stop_pending["grid_w_at_stop"] == -1500.0


def test_stop_time_powers_none_when_readings_missing_or_raise() -> None:
    """AC-2: a missing or failing reading gives None and nothing raises."""
    c = make()
    c.series.update(battery=None, grid=None)
    stop(c)
    rec = c._post_stop_pending
    assert rec["battery_w_at_stop"] is None and rec["grid_w_at_stop"] is None
    c2 = make()

    def boom():
        raise RuntimeError("x")

    c2._canonical_battery_power_w = boom
    c2._read_power = lambda entity: boom()
    stop(c2)
    assert c2._post_stop_pending["battery_w_at_stop"] is None
    assert c2._post_stop_pending["grid_w_at_stop"] is None
    assert c2._post_stop_pending["stop_kind"] == "own_enable_off"


def test_seconds_stop_to_peak_aliases_t_max_discharge() -> None:
    """AC-3: alias set at close; the old fields keep their values."""
    c = make()
    stop(c)
    run_incident(c)
    [rec] = c.post_stop_peak
    assert rec["seconds_stop_to_peak"] == rec["t_max_discharge_s"]
    assert rec["seconds_stop_to_peak"] == pytest.approx(3, abs=1)
    assert rec["flag"] == "post_stop_discharge_spike"
    assert rec["max_battery_discharge_w"] == pytest.approx(11000, abs=1)
    assert rec["discharge_wh_over_load"] == pytest.approx(29.4, rel=0.1)
    assert rec["export_wh"] == pytest.approx(27.8, rel=0.1)


def test_seconds_stop_to_peak_none_when_never_set() -> None:
    c = make()
    stop(c)
    c._close_post_stop_peak(T0 + timedelta(seconds=40), kind="stop")
    assert c.post_stop_peak[0]["seconds_stop_to_peak"] is None


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        (_decision("self_consume"), True),
        (_decision("hold"), True),
        (_decision("self_consume", HOLD_NOT_EXECUTABLE), True),
        (_decision("charge"), False),
        (_decision("discharge"), False),
        (_decision("export"), False),
    ],
)
def test_battery_covers_load_by_action(decision, expected) -> None:
    """AC-5."""
    c = make()
    _live(c, (decision,))
    stop(c)
    assert c._post_stop_pending["battery_covers_load"] is expected


def test_battery_covers_load_unknown_cases() -> None:
    """AC-5: non-LP source, missing decisions, no decision at the stop time."""
    d = _decision("self_consume")
    for live in (
        SimpleNamespace(source="other", quarter_decisions=(d,)),
        SimpleNamespace(source=coordinator_module.SOURCE_LP, quarter_decisions=None),
        SimpleNamespace(source=coordinator_module.SOURCE_LP, quarter_decisions=[d]),
        SimpleNamespace(
            source=coordinator_module.SOURCE_LP,
            quarter_decisions=(_decision("charge", start=T0 + timedelta(hours=2)),),
        ),
    ):
        c = make()
        c.ems_live = live
        stop(c)
        assert c._post_stop_pending["battery_covers_load"] is None
    c = make()  # no ems_live at all
    stop(c)
    assert c._post_stop_pending["battery_covers_load"] is None


def test_option_off_creates_no_record_and_no_stamp() -> None:
    """AC-8."""
    c = make(option=False)
    stop(c)
    c._stamp_post_stop_cleanup(T0, T0 + timedelta(seconds=60), "full")
    assert c._post_stop_pending is None and c.post_stop_peak == []


def test_stamp_on_pending_record() -> None:
    """AC-4: a cleanup while the record is open stamps the pending record."""
    c = make()
    stop(c)
    c._stamp_post_stop_cleanup(T0, T0 + timedelta(seconds=12.34), "full")
    assert c._post_stop_pending["seconds_stop_to_cleanup"] == 12.3
    assert c._post_stop_pending["cleanup_kind"] == "full"
    run_incident(c)
    [rec] = c.post_stop_peak  # survives the close
    assert rec["seconds_stop_to_cleanup"] == 12.3 and rec["cleanup_kind"] == "full"


def test_stamp_on_closed_record_and_none_without_cleanup() -> None:
    """AC-4: a late cleanup stamps the closed record; none leaves None."""
    c = make()
    stop(c)
    run_incident(c)
    [rec] = c.post_stop_peak
    assert rec["seconds_stop_to_cleanup"] is None and rec["cleanup_kind"] is None
    c._stamp_post_stop_cleanup(T0, T0 + timedelta(seconds=60), "reduced")
    [rec] = c.post_stop_peak
    assert rec["seconds_stop_to_cleanup"] == 60.0
    assert rec["cleanup_kind"] == "reduced"


def test_stamp_matches_stop_at_and_first_stamp_wins() -> None:
    """AC-4: an earlier stop's cleanup never stamps a later stop's record."""
    c = make()
    stop(c)
    t1 = T0 + timedelta(seconds=45)
    stop(c, at=t1)  # closes the first record, opens the second
    c._stamp_post_stop_cleanup(T0, T0 + timedelta(seconds=50), "full")
    first, second = c.post_stop_peak[0], c._post_stop_pending
    assert first["seconds_stop_to_cleanup"] == 50.0
    assert second["seconds_stop_to_cleanup"] is None
    c._stamp_post_stop_cleanup(T0, T0 + timedelta(seconds=90), "reduced")
    assert c.post_stop_peak[0]["seconds_stop_to_cleanup"] == 50.0
    assert c.post_stop_peak[0]["cleanup_kind"] == "full"
    c._stamp_post_stop_cleanup(t1, t1 + timedelta(seconds=5), "full")
    assert c._post_stop_pending["seconds_stop_to_cleanup"] == 5.0


def test_stamp_never_raises() -> None:
    c = make()
    c._post_stop_peaks = [None]
    c._stamp_post_stop_cleanup(T0, T0, "full")


def test_new_keys_pass_through_diagnostics() -> None:
    """The diagnostics block publishes the new keys."""
    c = make()
    c.series.update(battery=-2300.0, grid=2400.0)
    stop(c)
    run_incident(c)
    shell = SimpleNamespace(control_report=None, post_stop_peak=c.post_stop_peak)
    [item] = diagnostics_module._execution_block(shell)["post_stop_peak"]
    assert all(k in item for k in NEW_KEYS)
    assert item["battery_w_at_stop"] == -2300.0
