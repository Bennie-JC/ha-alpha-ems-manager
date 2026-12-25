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
            extra = {"battery_power_kw": kw, "ceiling_kw": 10.0} if with_kw else {}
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
    )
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
