"""Smoke and hook tests of the year-boundary harness (synthetic inputs only).

The smoke run scales the public day-ahead spread by ``conftest.PRICE_SCALE`` and
starts the battery low, so that the planner buys from the grid and the execution
layer really dispatches; with the raw December spread it only holds and
self-consumes (and the run would prove no dispatch).
"""

from __future__ import annotations

import datetime as dt
from itertools import pairwise

from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_POWER

from . import harness as h
from . import inputs

CAPACITY_KWH = 10.0


async def test_smoke_192_rounds_across_the_year_boundary(harness):
    records = await harness.run_rounds(h.ROUNDS)

    # AC-1: 192 rounds, 31-12 00:00 .. 2-1 00:00 Amsterdam, strictly increasing.
    assert len(records) == len(harness.log) == h.ROUNDS
    stamps = [r.utc for r in harness.log]
    assert all(a < b for a, b in pairwise(stamps))
    assert harness.log[0].local == h.START
    assert harness.log[-1].local == h.END - h.ROUND
    assert harness.now == h.END
    assert {r.local.date() for r in records} == {
        dt.date(2026, 12, 31),
        dt.date(2027, 1, 1),
    }
    assert dt.date(2027, 1, 1) in {r.local.date() for r in records}
    assert all(r.local.utcoffset() == dt.timedelta(hours=1) for r in records)

    # AC-2: a plan every round; a dispatch the fake applies moves SoC the right way.
    assert all(r.plan_available for r in records), [
        r.plan_reason for r in records if not r.plan_available
    ][:3]
    assert all(r.plan_action is not None for r in records)
    charging = [
        r for r in records if r.dispatch_mode == "dispatch" and r.dispatch_power_kw < 0
    ]
    assert charging, "no charge dispatch was applied by the fake inverter"
    for r in charging:
        pv_surplus = max(
            0.0,
            harness.profile["pv_kwh"][r.utc] - harness.profile["load_kwh"][r.utc],
        )
        lossless = (abs(r.dispatch_power_kw) * 0.25 + pv_surplus) / CAPACITY_KWH * 100
        gain = r.soc_after - r.soc_before
        assert 0 < gain <= lossless + 1e-9
    assert harness.inverter.charge_efficiency == harness.efficiency == 0.95

    # AC-3: SoC stays inside the bounds every round; the write log is exposed.
    assert all(harness.min_soc - 1e-9 <= r.soc_after <= 100.0 for r in records)
    writes = harness.register_writes
    assert writes == harness.inverter.write_log
    assert any(entity == DISPATCH_POWER and value < 0 for entity, value in writes)
    assert sum(len(r.writes) for r in records) == len(writes)
    assert harness.aggregates()["register_writes"] == len(writes)

    # Public inputs: the price and valuation attributes were read from sensors.
    assert any(v is not None for r in records for v in r.valuation.values())


async def test_advance_to_runs_whole_quarters(harness):
    got = await harness.advance_to(h.START + dt.timedelta(hours=1))
    assert len(got) == 4
    assert harness.now == h.START + dt.timedelta(hours=1)
    try:
        await harness.advance_to(harness.now + dt.timedelta(minutes=7))
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("a moment off the quarter grid must be refused")


async def test_restart_ha_keeps_inverter_and_store(harness):
    await harness.run_rounds(8)
    coordinator = harness.coordinator
    days_before = sorted(coordinator.store.days)
    assert days_before, "the learner history was seeded"
    before = harness.register_writes
    soc = harness.inverter.soc

    await harness.restart_ha()

    assert harness.coordinator is not coordinator  # a new coordinator was built
    assert harness.entry.state.value == "loaded"
    assert sorted(harness.coordinator.store.days) == days_before  # Store restored
    assert harness.inverter.soc == soc
    # The same fake: its history is intact, and HA shows its registers again.
    assert harness.register_writes[: len(before)] == before
    for entity_id, value in harness.inverter.registers.items():
        shown = harness.hass.states.get(entity_id).state
        assert shown in (str(value), "on" if value is True else "off")
    assert harness.restarts == [8]
    (after,) = await harness.run_rounds(1)
    assert after.plan_available


async def test_late_prices_are_withheld_then_released(harness):
    harness.tomorrow_hour = 0  # 1-1 prices are normally there from the start
    harness.late_prices(dt.date(2027, 1, 1), until_round=4)

    await harness.run_rounds(3)
    withheld = harness.coordinator.data["price_tomorrow"]
    assert not withheld.intervals or not withheld.available

    await harness.run_rounds(2)  # rounds 3 and 4: round 4 is the first with prices
    released = harness.coordinator.data["price_tomorrow"]
    assert released.available
    assert len(released.intervals) == inputs.QUARTERS
    assert {i.start_utc.astimezone(h.AMS).date() for i in released.intervals} == {
        dt.date(2027, 1, 1)
    }


async def test_private_profile_emits_aggregates_only(tmp_path, build_harness):
    first = h.START.astimezone(h.UTC)
    rows = ["timestamp_utc,load_kwh,pv_kwh"]
    for i in range(96 * 4):
        stamp = (first + h.ROUND * i).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(f"{stamp},{0.1 + (i % 7) * 0.01:.3f},0.000")
    (tmp_path / inputs.PRIVATE_FILE).write_text("\n".join(rows) + "\n")

    rig = await build_harness(env={inputs.PRIVATE_ENV: str(tmp_path)})
    await rig.run_rounds(4)

    assert rig.private is True
    report = h.report_lines(rig)
    assert set(report) == {"aggregates"}  # no per-round list
    assert report["aggregates"]["rounds"] == 4
    assert report["aggregates"]["private"] is True
    assert rig.profile["load_kwh"][first] == 0.1  # the private values drive the run


async def test_public_inputs_when_the_private_dir_is_unset(harness):
    assert harness.private is False
    assert harness.profile == inputs.synthetic_profile(1)
    await harness.run_rounds(1)
    assert "rounds" in h.report_lines(harness)


def test_load_profile_refuses_a_private_dir_inside_the_git_tree():
    import pytest

    with pytest.raises(PermissionError):
        h.load_profile({inputs.PRIVATE_ENV: str(inputs._ROOT / "tests")})
