"""Observe-only ``post_write_peak`` diagnostics of the backup reserve writer."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

from .test_backup_reserve_writer import (  # noqa: F401
    FAKE_REGISTER,
    FakeHub,
    armed_constants,
)

KEYS = {
    "peak_kw",
    "window_start_at",
    "write_level",
    "ceiling_kw",
    "above_ceiling",
    "window_closed",
    "write_kind",
    "previous_level",
    "direction",
    "first_above_ceiling_after_s",
    "peak_export_kw",
    "samples_above_ceiling",
    "seconds_above_ceiling",
}


def _writer(hub: FakeHub) -> BackupReserveWriter:
    return BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)


async def _step(writer, t, reserve=40.0, **extra) -> None:
    await writer.async_step(
        now=t,
        day="d1",
        now_iso=f"t{int(t)}",
        option_on=True,
        hub_set=True,
        reserve_pct=reserve,
        cutoff_pct=10.0,
        outage_suspected=False,
        **extra,
    )


def test_ac1_shape_before_any_write_armed_and_unarmed() -> None:
    expected = dict.fromkeys(KEYS) | {
        "above_ceiling": False,
        "window_closed": False,
        "samples_above_ceiling": 0,
        "seconds_above_ceiling": 0.0,
    }
    assert BackupReserveWriter().snapshot()["post_write_peak"] == expected
    assert backup_reserve_block(None)["post_write_peak"] == expected


async def test_ac4_r0016_replay_and_ac2_ac9(armed_constants) -> None:  # noqa: F811
    hub = FakeHub()
    w = _writer(hub)
    await _step(w, 1000.0, battery_power_kw=0.0, ceiling_kw=10.0)
    assert hub.writes
    for i, kw in enumerate([5.4, 8.8, 10.1, 11.0, 10.5, 9.0], start=1):
        await _step(w, 1000.0 + i * 7, battery_power_kw=kw, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["peak_kw"] == 11.0
    assert p["above_ceiling"] is True
    assert p["write_level"] == 40
    assert p["ceiling_kw"] == 10.0
    assert p["window_closed"] is False
    # AC-9: wall-clock UTC ISO, independent of the monotonic base.
    assert re.fullmatch(r".*\+00:00", p["window_start_at"])
    assert datetime.fromisoformat(p["window_start_at"]).tzinfo == UTC
    assert (
        abs(
            (
                datetime.now(UTC) - datetime.fromisoformat(p["window_start_at"])
            ).total_seconds()
        )
        < 60
    )


async def test_ac2_ac6_boundary_and_close_without_later_step(armed_constants) -> None:  # noqa: F811
    hub = FakeHub()
    w = _writer(hub)
    await _step(w, 5000.0, battery_power_kw=1.0, ceiling_kw=10.0)
    await _step(w, 5010.0, battery_power_kw=3.0, ceiling_kw=10.0)
    await _step(w, 5030.0, battery_power_kw=4.0, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert (p["peak_kw"], p["window_closed"]) == (4.0, False)
    # explicit now past +60 s reports closed without a later step
    assert w.snapshot(now=5061.0)["post_write_peak"]["window_closed"] is True
    assert w.snapshot(now=5060.0)["post_write_peak"]["window_closed"] is False
    await _step(w, 5090.0, battery_power_kw=20.0, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["peak_kw"] == 4.0
    assert p["window_closed"] is True
    assert p["above_ceiling"] is False


async def test_ac2_sample_exactly_at_60s_counts(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, battery_power_kw=0.0)
    await _step(w, 160.0, battery_power_kw=6.0)
    assert w.snapshot()["post_write_peak"]["peak_kw"] == 6.0


async def test_ac3_negative_missing_and_no_ceiling(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, battery_power_kw=None, ceiling_kw=None)
    for t, kw in ((110.0, -5.0), (120.0, None), (125.0, float("nan"))):
        await _step(w, t, battery_power_kw=kw, ceiling_kw=None)
    p = w.snapshot()["post_write_peak"]
    assert p["peak_kw"] is None
    assert p["above_ceiling"] is False
    await _step(w, 130.0, battery_power_kw=12.0, ceiling_kw=None)
    p = w.snapshot()["post_write_peak"]
    assert p["peak_kw"] == 12.0 and p["ceiling_kw"] is None
    assert p["above_ceiling"] is False


async def test_ac3_equal_to_ceiling_is_not_above(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, ceiling_kw=10.0)
    await _step(w, 110.0, battery_power_kw=10.0, ceiling_kw=10.0)
    assert w.snapshot()["post_write_peak"]["above_ceiling"] is False


async def test_a_new_write_replaces_the_window(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, battery_power_kw=0.0, ceiling_kw=10.0)
    await _step(w, 110.0, battery_power_kw=11.0, ceiling_kw=10.0)
    br.MIN_WRITE_INTERVAL_S  # noqa: B018
    await _step(w, 100000.0, reserve=50.0, battery_power_kw=2.0, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["write_level"] == 50
    assert p["peak_kw"] is None
    assert p["window_closed"] is False


async def test_ac5_the_field_changes_no_write_and_no_state(armed_constants) -> None:  # noqa: F811
    async def run(with_kw: bool):
        hub = FakeHub()
        w = _writer(hub)
        seq = [
            (1000.0, 40.0, 0.0),
            (1007.0, 40.0, 11.0),
            (1100.0, 40.0, 20.0),
            (90000.0, 55.0, 3.0),
            (90010.0, 55.0, 15.0),
            (200000.0, 30.0, None),
        ]
        for t, reserve, kw in seq:
            extra = (
                {"battery_power_kw": kw, "grid_export_kw": 8.9, "ceiling_kw": 10.0}
                if with_kw
                else {}
            )
            await _step(w, t, reserve=reserve, **extra)
        return hub.writes, w.to_dict(), w.snapshot()

    writes_a, dict_a, snap_a = await run(True)
    writes_b, dict_b, snap_b = await run(False)
    assert writes_a == writes_b
    assert len(writes_a) >= 2
    assert dict_a == dict_b
    assert "post_write_peak" not in dict_a
    strip = lambda s: {k: v for k, v in s.items() if k != "post_write_peak"}  # noqa: E731
    assert strip(snap_a) == strip(snap_b)


def test_only_the_snapshot_exposes_the_field() -> None:
    from pathlib import Path

    pkg = Path(br.__file__).parent
    hits = [
        p.name
        for p in pkg.glob("*.py")
        if "post_write_peak" in p.read_text()
        and p.name not in {"backup_reserve.py", "diagnostics.py"}
    ]
    assert hits == []
    src = Path(br.__file__).read_text()
    assert "self._post_write_peak(" in src
    assert src.count("self._post_write_peak(") == 1  # only snapshot() reads it


@pytest.mark.parametrize(
    ("watts", "expected"),
    [(-4200.0, 4.2), (1500.0, 0.0), (None, None)],
)
def test_ac8_call_site_passes_ceiling_and_discharge_kw(watts, expected) -> None:
    captured: dict = {}

    class FakeWriter:
        mismatch = False

        def to_dict(self) -> dict:
            return {}

        async def async_step(self, **kwargs) -> None:
            captured.update(kwargs)

    fake = MagicMock()
    fake.config = SimpleNamespace(
        battery_max_discharge_kw=10.0,
        managed_backup_reserve=True,
        inverter_guards_reserve=True,
        probe_hub=None,
        emergency_reserve_override_percent=None,
        grid_power_sign="positive_is_import",
    )
    fake._read_power.return_value = None
    fake._canonical_battery_power_w.return_value = watts
    fake._financial_anchor = None
    fake.runtime_store.get.return_value = None
    asyncio.run(
        AlphaEmsCoordinator._async_run_backup_reserve_step(
            fake, FakeWriter(), datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
        )
    )
    assert captured["ceiling_kw"] == 10.0
    assert captured["battery_power_kw"] == expected


async def test_ac2_replay_financial_end_transient(armed_constants) -> None:  # noqa: F811
    from custom_components.alpha_ems_manager.backup_reserve import (
        FINANCIAL_MIN_HOLD_S,
    )

    hub = FakeHub()
    w = _writer(hub)
    t = 1000.0
    kw = {"financial_target": 60.0, "financial_until": t + 7200.0, "soc_pct": 80.0}
    await _step(w, t, reserve=20.0, ceiling_kw=10.0, **kw)
    assert w.snapshot()["post_write_peak"]["write_kind"] == "financial"
    t += FINANCIAL_MIN_HOLD_S + 100
    await _step(w, t, reserve=20.0, ceiling_kw=10.0, soc_pct=80.0)
    p = w.snapshot()["post_write_peak"]
    assert p["write_kind"] == "financial_end"
    # discharge 11.4 kW with 8.9 kW export, then a charge, 7 s cadence
    for i, (bat, exp) in enumerate([(11.4, 8.9), (0.0, 0.0), (0.0, 0.0)], start=1):
        await _step(
            w,
            t + 7 * i,
            reserve=20.0,
            ceiling_kw=10.0,
            soc_pct=80.0,
            battery_power_kw=bat,
            grid_export_kw=exp,
        )
    p = w.snapshot()["post_write_peak"]
    assert p["peak_kw"] == 11.4
    assert p["peak_export_kw"] == 8.9
    assert p["above_ceiling"] is True
    assert p["samples_above_ceiling"] == 1
    assert p["seconds_above_ceiling"] == 7.0


async def test_ac3_window_close_bad_export_and_reset(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, battery_power_kw=0.0, ceiling_kw=10.0)
    for t, exp in ((105.0, float("nan")), (106.0, -3.0), (107.0, float("inf"))):
        await _step(w, t, battery_power_kw=11.0, grid_export_kw=exp, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["peak_export_kw"] is None
    assert p["samples_above_ceiling"] == 3
    assert p["seconds_above_ceiling"] == 7.0  # first sample counts from the start
    await _step(w, 120.0, battery_power_kw=12.0, grid_export_kw=5.0, ceiling_kw=10.0)
    before = w.snapshot()["post_write_peak"]
    assert before["peak_export_kw"] == 5.0
    # after the window: nothing changes
    await _step(w, 200.0, battery_power_kw=15.0, grid_export_kw=9.0, ceiling_kw=10.0)
    after = w.snapshot()["post_write_peak"]
    assert after["window_closed"] is True
    for k in ("peak_export_kw", "samples_above_ceiling", "seconds_above_ceiling"):
        assert after[k] == before[k]
    # a new write resets the new fields
    await _step(w, 90000.0, reserve=55.0, ceiling_kw=10.0)
    fresh = w.snapshot()["post_write_peak"]
    assert fresh["peak_export_kw"] is None
    assert (fresh["samples_above_ceiling"], fresh["seconds_above_ceiling"]) == (0, 0.0)
    assert fresh["write_kind"] == "emergency"


@pytest.mark.parametrize(
    ("grid_w", "sign", "expected"),
    [
        (-8900.0, "positive_is_import", 8.9),
        (8900.0, "positive_is_import", 0.0),
        (8900.0, "negative_is_import", 8.9),
        (None, "positive_is_import", None),
    ],
)
def test_ac5_call_site_passes_unsigned_grid_export_kw(grid_w, sign, expected) -> None:
    captured: dict = {}

    class FakeWriter:
        mismatch = False

        def to_dict(self) -> dict:
            return {}

        async def async_step(self, **kwargs) -> None:
            captured.update(kwargs)

    fake = MagicMock()
    fake.config = SimpleNamespace(
        battery_max_discharge_kw=10.0,
        managed_backup_reserve=True,
        inverter_guards_reserve=True,
        probe_hub=None,
        emergency_reserve_override_percent=None,
        grid_power_sign=sign,
    )
    fake._canonical_battery_power_w.return_value = None
    fake._read_power.return_value = grid_w
    fake._financial_anchor = None
    fake.runtime_store.get.return_value = None
    asyncio.run(
        AlphaEmsCoordinator._async_run_backup_reserve_step(
            fake, FakeWriter(), datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
        )
    )
    assert captured["grid_export_kw"] == expected


async def test_ac6_default_config_plan_and_reserve_writes_unchanged(
    armed_constants,  # noqa: F811
) -> None:
    """Real solve_plan rows drive the writer; the new kwarg changes no write."""
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
    from tests.test_ems_bridge_boiler import _loads, _snap

    prices = tuple(0.10 if (i % 96) < 24 else 0.30 for i in range(192))
    problem = _loads(_snap(import_prices=prices))
    rows = [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh)
        for s in solve_plan(problem).steps
    ]
    assert rows == [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh)
        for s in solve_plan(problem).steps
    ]

    async def run(with_export: bool):
        hub = FakeHub()
        w = _writer(hub)
        for i, (ch, dis, _soc) in enumerate(rows[:12]):
            extra = {"battery_power_kw": dis * 4, "ceiling_kw": 5.0}
            if with_export:
                extra["grid_export_kw"] = 3.0 + ch
            await _step(w, 1000.0 + i * 900, reserve=40.0 + (i % 3) * 5, **extra)
        return hub.writes, w.to_dict()

    writes_a, dict_a = await run(True)
    writes_b, dict_b = await run(False)
    assert writes_a == writes_b and writes_a
    assert dict_a == dict_b


async def _write_pair(w, first, second, gap=2000.0):
    """Two real writes ``gap`` s apart (levels follow ``reserve_pct``)."""
    await _step(w, 1000.0, reserve=first, battery_power_kw=0.0, ceiling_kw=10.0)
    await _step(w, 1000.0 + gap, reserve=second, battery_power_kw=0.0, ceiling_kw=10.0)


async def test_direction_lowering_with_spike_timing(armed_constants) -> None:  # noqa: F811
    hub = FakeHub()
    w = _writer(hub)
    await _write_pair(w, 100.0, 40.0)
    assert [lvl for _, lvl in hub.writes] == [100, 40]
    t0 = 3000.0
    await _step(w, t0 + 2.3, reserve=40.0, battery_power_kw=10.5, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["previous_level"] == 100
    assert p["direction"] == "lowering"
    assert p["write_level"] == 40
    assert p["first_above_ceiling_after_s"] == pytest.approx(2.3, abs=0.01)
    # a later, higher sample does not move the first-above time
    await _step(w, t0 + 9.0, reserve=40.0, battery_power_kw=12.0, ceiling_kw=10.0)
    assert w.snapshot()["post_write_peak"]["first_above_ceiling_after_s"] == (
        pytest.approx(2.3, abs=0.01)
    )


async def test_direction_raising_and_no_spike(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _write_pair(w, 40.0, 99.0)
    await _step(w, 3005.0, reserve=99.0, battery_power_kw=3.0, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert (p["previous_level"], p["direction"]) == (40, "raising")
    assert p["first_above_ceiling_after_s"] is None


def test_direction_same_level() -> None:
    w = BackupReserveWriter()
    w._open_post_write_window(10.0, 40, "financial", 40)
    p = w.snapshot()["post_write_peak"]
    assert (p["previous_level"], p["direction"]) == (40, "same")


async def test_first_write_has_no_previous_level(armed_constants) -> None:  # noqa: F811
    w = _writer(FakeHub())
    await _step(w, 100.0, battery_power_kw=0.0, ceiling_kw=10.0)
    p = w.snapshot()["post_write_peak"]
    assert p["write_level"] == 40
    assert p["previous_level"] is None and p["direction"] is None
    assert p["first_above_ceiling_after_s"] is None


async def test_previous_level_is_read_before_the_ledger_updates(
    armed_constants,  # noqa: F811
    monkeypatch,
) -> None:
    """Call order pin: the previous level is taken before ``record``."""
    w = _writer(FakeHub())
    await _write_pair(w, 100.0, 40.0)
    seen = []
    orig = w._open_post_write_window

    def spy(now, level, kind, previous_level=None):
        seen.append((level, previous_level, w._real.last_level))
        return orig(now, level, kind, previous_level)

    monkeypatch.setattr(w, "_open_post_write_window", spy)
    await _step(w, 9000.0, reserve=100.0, battery_power_kw=0.0, ceiling_kw=10.0)
    assert seen == [(100, 40, 100)]  # ledger already holds 100: capture came first
    assert w.snapshot()["post_write_peak"]["direction"] == "raising"
