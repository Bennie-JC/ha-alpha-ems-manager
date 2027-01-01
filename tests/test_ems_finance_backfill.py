"""Finance backfill from recorder statistics: synthetic data only."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    decode_row,
)
from custom_components.alpha_ems_manager.ems_finance_day_store import FinanceDayStore
from custom_components.alpha_ems_manager.ems_runtime import finance_backfill as fb
from custom_components.alpha_ems_manager.ems_runtime.finance_backfill import (
    OPT_PRICE_STATISTICS_ENTITY,
    OPT_PV_ENERGY_ENTITY,
    async_backfill_finance_days,
)

IMP, EXP, PV, CHG, DIS, PRICE = (
    "sensor.imp",
    "sensor.exp",
    "sensor.pv",
    "sensor.chg",
    "sensor.dis",
    "sensor.price",
)
OPTIONS = {
    CONF_GRID_IMPORT_ENERGY_ENTITY: IMP,
    CONF_GRID_EXPORT_ENERGY_ENTITY: EXP,
    OPT_PV_ENERGY_ENTITY: PV,
    CONF_BATTERY_CHARGE_ENERGY_ENTITY: CHG,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY: DIS,
    OPT_PRICE_STATISTICS_ENTITY: PRICE,
}
NOW = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)
FIRST = datetime(2027, 3, 1, 0, 0, tzinfo=UTC)
#: kWh per hour: import 1.0, export 0.25, pv 0.5, charge 0.25, discharge 0.5
#: -> load = 1.0 + 0.5 + 0.5 - 0.25 - 0.25 = 1.5 kWh per hour.
RATES = {IMP: 1.0, EXP: 0.25, PV: 0.5, CHG: 0.25, DIS: 0.5}


@pytest.fixture(autouse=True)
def _utc_days():
    from homeassistant.util import dt as dt_util

    before = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(UTC)
    yield
    dt_util.set_default_time_zone(before)


def _sums(per_hour, hours=10 * 24, skip=(), reset_at=None, scale=1.0):
    rows, total = [], 0.0
    for i in range(hours):
        if i in skip:
            total += per_hour * scale
            continue
        total = per_hour * scale if i == reset_at else total + per_hour * scale
        rows.append({"start": FIRST + timedelta(hours=i), "sum": total})
    return rows


def _prices(hours=10 * 24, price=0.25, skip=()):
    return [
        {"start": FIRST + timedelta(hours=i), "mean": price}
        for i in range(hours)
        if i not in skip
    ]


def _stats(**over):
    stats = {e: _sums(r) for e, r in RATES.items()}
    stats[PRICE] = _prices()
    stats.update(over)
    return stats


class _Recorder:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def async_add_executor_job(self, func, *args):
        self.calls.append(args)
        ids, types = args[1], args[4]
        return {e: v for e, v in self.rows.items() if e in ids and types}


class _Hass:
    def __init__(self, recorder=True, unit="kWh"):
        self.config = SimpleNamespace(components={"recorder"} if recorder else set())
        self._unit = unit
        self.services = None

    @property
    def states(self):
        unit = self._unit
        return SimpleNamespace(
            get=lambda e: SimpleNamespace(attributes={"unit_of_measurement": unit})
        )


async def _store(hass, rows=None):
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    for day, row in (rows or {}).items():
        assert store.put_row(day, row)
    return store


def _coord(hass, store):
    return SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(data={}, options=OPTIONS),
        finance_day_store=store,
    )


def _run(coord, rec, now=NOW):
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        return asyncio.run(async_backfill_finance_days(coord, now))


SEALED = {
    "date": "2027-03-05",
    "planned_net_cost_eur": 1.5,
    "data_source": "sealed",
    "reasons": {},
}


async def test_backfill_never_overwrites_sealed_row(hass) -> None:  # AC-1
    store = await _store(hass, {"2027-03-05": dict(SEALED)})
    before = store.get_row("2027-03-05")
    written = await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    after = store.get_row("2027-03-05")
    # the sealed row keeps its figures; only its missing kWh flows are repaired
    assert after["planned_net_cost_eur"] == before["planned_net_cost_eur"] == 1.5
    assert after["data_source"] == "sealed"
    # only days before the first sealed row get a row
    assert all(d < "2027-03-05" for d in store.days() if d != "2027-03-05")
    assert written == 3  # 03-02 .. 03-04 (03-01 lacks its predecessor hour)
    assert store.days() == ["2027-03-02", "2027-03-03", "2027-03-04", "2027-03-05"]


async def _in_loop(coord, rec, now=NOW):
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        return await async_backfill_finance_days(coord, now)


async def test_reconstructed_row_unknowns_are_none(hass) -> None:  # AC-2
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    row = store.get_row("2027-03-03") or {}
    assert row["data_source"] == "reconstructed"
    assert row["regime"] == "post_netting_2027"
    for name in (
        "planned_net_cost_eur",
        "missed_eur",
        "wear_rate_eur_per_dc_kwh",
        "stored_value_eur",
        "stored_value_rate_eur_kwh",
        "ems_extra_eur",
        "boiler_kwh",
        "ev_kwh",
    ):
        assert row[name] is None, name
        assert row["reasons"][name] == "not_derivable"
    assert row["import_kwh"] == 24.0
    assert row["load_kwh"] == 36.0
    assert row["cost_no_solar_no_battery_eur"] == pytest.approx(36.0 * 0.25)
    assert decode_row(row) is not None


async def test_gap_and_reset_give_none(hass) -> None:  # AC-3
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    stats = _stats(
        **{
            IMP: _sums(1.0, skip=(30,)),  # hour of 03-02 missing: a gap
            EXP: _sums(0.25, reset_at=54),  # counter drops in 03-03
            PRICE: _prices(skip=(80,)),  # 03-04 hour missing
        }
    )
    await _in_loop(_coord(_Hass(), store), _Recorder(stats))
    gap = store.get_row("2027-03-02") or {}
    assert gap["import_kwh"] is None
    assert gap["reasons"]["import_kwh"] == "statistics_gap"
    assert gap["load_kwh"] is None and gap["cost_no_solar_no_battery_eur"] is None
    assert gap["export_kwh"] == 6.0  # unaffected fields stay known
    reset = store.get_row("2027-03-03") or {}
    assert reset["export_kwh"] is None
    assert reset["reasons"]["export_kwh"] == "counter_reset"
    assert reset["load_kwh"] is None
    price = store.get_row("2027-03-04") or {}
    assert price["load_kwh"] == 36.0
    assert price["cost_no_solar_no_battery_eur"] is None
    assert price["reasons"]["cost_no_solar_no_battery_eur"] == "price_gap"
    # AC-5: only existing backfill codes; export revenue is empty with no reason
    # (the backfill never derives it; a follow-up, see docs/en/economics.md).
    allowed = {"no_sensor", "price_gap", "statistics_gap"}
    for day in ("2027-03-02", "2027-03-03", "2027-03-04"):
        got = store.get_row(day) or {}
        if got["cost_no_solar_no_battery_eur"] is None:
            assert got["reasons"]["cost_no_solar_no_battery_eur"] in allowed
        assert got.get("export_revenue_eur") is None
        assert "export_revenue_eur" not in got["reasons"]


async def test_missing_sensor_gives_none_not_zero(hass) -> None:  # AC-3
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    stats = _stats()
    del stats[PV]
    await _in_loop(_coord(_Hass(), store), _Recorder(stats))
    row = store.get_row("2027-03-03") or {}
    assert row["pv_kwh"] is None
    assert row["reasons"]["pv_kwh"] == "statistics_gap"
    assert row["load_kwh"] is None


async def test_wh_and_kwh_conversion(hass) -> None:  # AC-4
    kwh = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    await _in_loop(_coord(_Hass(), kwh), _Recorder(_stats()))
    wh = FinanceDayStore(hass, "W")
    await wh.async_load()
    wh.put_row("2027-03-08", {**SEALED, "date": "2027-03-08"})
    stats = {e: _sums(r, scale=1000.0) for e, r in RATES.items()}
    stats[PRICE] = _prices()
    await _in_loop(_coord(_Hass(unit="Wh"), wh), _Recorder(stats))
    for key in ("import_kwh", "pv_kwh", "load_kwh", "charge_dc_kwh"):
        assert (kwh.get_row("2027-03-03") or {})[key] == pytest.approx(
            (wh.get_row("2027-03-03") or {})[key]
        )
    assert (wh.get_row("2027-03-03") or {})["import_kwh"] == pytest.approx(24.0)


async def test_unsupported_unit_is_unknown(hass) -> None:  # AC-3
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    await _in_loop(_coord(_Hass(unit="MJ"), store), _Recorder(_stats()))
    assert store.days() == ["2027-03-08"]  # nothing derivable: no rows


async def test_no_recorder_no_marker(hass) -> None:  # AC-5
    store = await _store(hass)
    rec = _Recorder(_stats())
    written = await _in_loop(_coord(_Hass(recorder=False), store), rec)
    assert written == 0 and rec.calls == []
    assert store.days() == [] and store.backfill is None

    # a failing recorder read ends without error and without marker as well
    class _Boom:
        async def async_add_executor_job(self, *_a):
            raise RuntimeError("recorder down")

    assert await _in_loop(_coord(_Hass(), store), _Boom()) == 0
    assert store.backfill is None and store.days() == []


async def test_second_run_is_noop(hass) -> None:  # AC-6
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    coord = _coord(_Hass(), store)
    assert await _in_loop(coord, _Recorder(_stats())) > 0
    marker, days = store.backfill, store.days()
    assert marker is not None
    rec = _Recorder(_stats())
    assert await _in_loop(coord, rec) == 0
    assert rec.calls == [] and store.days() == days and store.backfill == marker


async def test_marker_extends_only_to_new_dates(hass) -> None:  # AC-6
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    store.set_backfill("2027-03-03", "2027-03-05")
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    days = store.days()
    assert "2027-03-04" not in days  # inside the covered range: untouched
    assert "2027-03-06" in days and "2027-03-07" in days
    assert "2027-03-02" not in days  # the window never slides back past the marker
    assert store.backfill == {"first": "2027-03-03", "last": "2027-03-07"}


async def test_months_rebuilt_with_reconstructed_source(hass) -> None:
    store = await _store(hass, {"2027-03-08": {**SEALED, "date": "2027-03-08"}})
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    month = store.period_records()["months"]["2027-03"]
    assert "reconstructed" in month["sources"]


async def test_backfill_marker_additive_on_v3(hass, hass_storage) -> None:  # AC-7
    key = FinanceDayStore(hass, "E")._store.key
    hass_storage[key] = {
        "version": 3,
        "minor_version": 1,
        "key": key,
        "data": {"days": {"2027-03-08": {**SEALED, "date": "2027-03-08"}}},
    }
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    assert store.backfill is None  # a document without the key: never run
    store.set_backfill("2027-02-01", "2027-03-07")
    await store.async_flush()
    assert hass_storage[key]["version"] == 3
    assert hass_storage[key]["data"]["backfill"] == {
        "first": "2027-02-01",
        "last": "2027-03-07",
    }
    again = FinanceDayStore(hass, "E")
    await again.async_load()
    assert again.backfill == {"first": "2027-02-01", "last": "2027-03-07"}
    hass_storage[key]["data"]["backfill"] = {"first": "bad"}
    broken = FinanceDayStore(hass, "E")
    await broken.async_load()
    assert broken.backfill is None and not broken.read_only


def test_candidate_days_stop_before_first_row() -> None:
    class _S:
        backfill = None

        @staticmethod
        def days():
            return ["2027-03-05"]

    out = fb.candidate_days(_S(), date(2027, 3, 10), backfill_days=3)
    assert out == [date(2027, 3, 2), date(2027, 3, 3), date(2027, 3, 4)]


async def test_setup_entry_schedules_finance_backfill(
    hass, mock_config_entry, source_entities
) -> None:  # AC-6, startup wiring through the real hook
    seen: dict = {}

    async def _fake(coord):
        # The store must already be attached when the task body runs.
        seen["coord"] = coord
        seen["store"] = getattr(coord, "finance_day_store", None)
        return 0

    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.alpha_ems_manager.async_backfill_finance_days",
        side_effect=_fake,
    ) as backfill:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    backfill.assert_called_once()
    coord = mock_config_entry.runtime_data
    assert seen["coord"] is coord
    assert seen["store"] is coord.finance_day_store is not None


def _stored(day, **over):
    return {**SEALED, "date": day, "reasons": {}, **over}


async def test_repair_fills_none_flows_only(hass) -> None:  # AC-1, AC-3
    row = _stored(
        "2027-03-05",
        import_kwh=99.0,  # existing value: never changed
        reasons={"export_kwh": "no_input"},
        ev_kwh=None,
        boiler_kwh=None,
    )
    store = await _store(hass, {"2027-03-05": row})
    before = store.get_row("2027-03-05")
    with patch(
        "homeassistant.components.recorder.get_instance",
        return_value=_Recorder(_stats()),
    ):
        assert await fb.async_repair_finance_flows(_coord(_Hass(), store), NOW) == 1
    after = store.get_row("2027-03-05")
    assert after["import_kwh"] == 99.0
    assert after["export_kwh"] == pytest.approx(6.0)
    assert after["pv_kwh"] == pytest.approx(12.0)
    assert after["load_kwh"] == pytest.approx(36.0)
    assert "export_kwh" not in after["reasons"]
    assert after["reasons"][fb.REPAIR_MARKER] == "repaired"
    for name in (
        "planned_net_cost_eur",
        "ev_kwh",
        "boiler_kwh",
        "actual_net_cost_eur",
        "cost_no_solar_no_battery_eur",
    ):
        assert after.get(name) == before.get(name)


async def test_repair_gap_stays_none_with_reason(hass) -> None:  # AC-2
    store = await _store(hass, {"2027-03-05": _stored("2027-03-05")})
    stats = _stats(**{PV: _sums(RATES[PV], skip={4 * 24 + 5})})
    with patch(
        "homeassistant.components.recorder.get_instance",
        return_value=_Recorder(stats),
    ):
        await fb.async_repair_finance_flows(_coord(_Hass(), store), NOW)
    after = store.get_row("2027-03-05")
    assert after.get("pv_kwh") is None and after.get("load_kwh") is None
    assert after["reasons"]["pv_kwh"]
    assert after["reasons"]["load_kwh"]
    assert after["import_kwh"] == pytest.approx(24.0)


async def test_repair_is_idempotent(hass) -> None:  # AC-4
    store = await _store(hass, {"2027-03-05": _stored("2027-03-05")})
    coord = _coord(_Hass(), store)
    rec = _Recorder(_stats())
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        assert await fb.async_repair_finance_flows(coord, NOW) == 1
        first = store.get_row("2027-03-05")
        calls = len(rec.calls)
        assert await fb.async_repair_finance_flows(coord, NOW) == 0
    assert store.get_row("2027-03-05") == first
    assert len(rec.calls) == calls


async def test_repair_never_raises_and_no_recorder(hass) -> None:
    store = await _store(hass, {"2027-03-05": _stored("2027-03-05")})
    assert (
        await fb.async_repair_finance_flows(_coord(_Hass(recorder=False), store)) == 0
    )
    assert "statistics_backfill" not in store.get_row("2027-03-05")["reasons"]


async def test_entry_point_runs_repair(hass) -> None:  # AC-5
    store = await _store(hass, {"2027-03-05": _stored("2027-03-05")})
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    assert store.get_row("2027-03-05")["reasons"][fb.REPAIR_MARKER] == "repaired"


# --- EV energy repair from the EV power statistics (#5035) ---

EVP = "sensor.ev_power"
EV_OPTIONS = {**OPTIONS, "ev_power_entity": EVP}
EV_DAY = "2027-03-05"
EV_DAY_START = datetime(2027, 3, 5, 0, 0, tzinfo=UTC)


def _power(day_start, kws, hours=24, skip=(), scale=1.0):
    """Hourly mean power rows: ``kws`` maps hour index to kW, others 0."""
    return [
        {"start": day_start + timedelta(hours=i), "mean": kws.get(i, 0.0) * scale}
        for i in range(hours)
        if i not in skip
    ]


def _ev_coord(store, unit="kW", options=None, recorder=True):
    return SimpleNamespace(
        hass=_Hass(recorder=recorder, unit=unit),
        entry=SimpleNamespace(
            data={}, options=EV_OPTIONS if options is None else options
        ),
        finance_day_store=store,
    )


async def _ev_run(coord, rows, now=NOW):
    rec = _Recorder({EVP: rows})
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        return await fb.async_repair_finance_ev(coord, now)


CHARGE = {8: 3.0, 9: 9.0, 10: 10.5, 11: 10.0}


async def test_ev_repair_complete_day(hass) -> None:  # AC-1
    store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None)})
    before = store.get_row(EV_DAY)
    assert await _ev_run(_ev_coord(store), _power(EV_DAY_START, CHARGE)) == 1
    after = store.get_row(EV_DAY)
    assert after["ev_kwh"] == pytest.approx(32.5)
    assert after["reasons"]["ev_statistics_backfill"] == "repaired"
    for name, value in before.items():
        if name not in ("ev_kwh", "reasons"):
            assert after.get(name) == value


async def test_ev_repair_keeps_existing_value(hass) -> None:  # AC-2
    store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=7.0)})
    assert await _ev_run(_ev_coord(store), _power(EV_DAY_START, CHARGE)) == 0
    assert store.get_row(EV_DAY)["ev_kwh"] == 7.0
    assert "ev_statistics_backfill" not in store.get_row(EV_DAY)["reasons"]


async def test_ev_repair_gap_keeps_none_with_reason(hass) -> None:  # AC-3
    store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None)})
    coord = _ev_coord(store)
    assert await _ev_run(coord, _power(EV_DAY_START, CHARGE, skip={5})) == 1
    row = store.get_row(EV_DAY)
    assert row["ev_kwh"] is None
    assert row["reasons"]["ev_kwh"] == "statistics_gap"
    assert "ev_statistics_backfill" not in row["reasons"]
    # same gap again: nothing changes; a later complete day fills it
    assert await _ev_run(coord, _power(EV_DAY_START, CHARGE, skip={5})) == 0
    assert await _ev_run(coord, _power(EV_DAY_START, CHARGE)) == 1
    row = store.get_row(EV_DAY)
    assert row["ev_kwh"] == pytest.approx(32.5)
    assert "ev_kwh" not in row["reasons"]


@pytest.mark.parametrize(
    ("day", "hours"), [("2027-03-28", 23), ("2027-10-31", 25), ("2027-03-27", 24)]
)
async def test_ev_repair_dst_day_length(hass, day, hours) -> None:  # AC-4
    from homeassistant.util import dt as dt_util

    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Amsterdam"))
    iso = date.fromisoformat(day)
    start = dt_util.as_utc(dt_util.start_of_local_day(iso))
    assert len(fb._day_hours(iso)) == hours
    store = await _store(hass, {day: _stored(day, ev_kwh=None)})
    now = datetime(2027, 12, 1, 12, 0, tzinfo=UTC)
    full = _power(start, {}, hours=hours, scale=1.0)
    for row in full:
        row["mean"] = 1.0
    coord = _ev_coord(store)
    # one hour short of the local day length is a gap
    assert await _ev_run(coord, full[:-1], now) == 1
    assert store.get_row(day)["ev_kwh"] is None
    assert await _ev_run(coord, full, now) == 1
    assert store.get_row(day)["ev_kwh"] == pytest.approx(float(hours))


async def test_ev_repair_idempotent_no_money_change(hass) -> None:  # AC-5
    store = await _store(
        hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None, actual_net_cost_eur=4.2)}
    )
    coord = _ev_coord(store)
    rows = _power(EV_DAY_START, CHARGE)
    assert await _ev_run(coord, rows) == 1
    first = store.get_row(EV_DAY)
    assert await _ev_run(coord, rows) == 0
    assert store.get_row(EV_DAY) == first
    assert first["actual_net_cost_eur"] == 4.2
    assert first["planned_net_cost_eur"] == 1.5


async def test_ev_repair_entity_unset_or_no_recorder(hass) -> None:  # AC-6
    store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None)})
    before = store.get_row(EV_DAY)
    rows = _power(EV_DAY_START, CHARGE)
    assert await _ev_run(_ev_coord(store, options=OPTIONS), rows) == 0
    assert await _ev_run(_ev_coord(store, recorder=False), rows) == 0
    assert store.get_row(EV_DAY) == before


async def test_ev_repair_sealed_by_flow_repair(hass) -> None:  # AC-7
    row = _stored(EV_DAY, ev_kwh=None, reasons={"statistics_backfill": "repaired"})
    store = await _store(hass, {EV_DAY: row})
    assert await _ev_run(_ev_coord(store), _power(EV_DAY_START, CHARGE)) == 1
    after = store.get_row(EV_DAY)
    assert after["ev_kwh"] == pytest.approx(32.5)
    assert after["reasons"]["ev_statistics_backfill"] == "repaired"
    assert after["reasons"]["statistics_backfill"] == "repaired"


async def test_ev_repair_units(hass) -> None:  # AC-8
    rows_w = _power(EV_DAY_START, CHARGE, scale=1000.0)
    store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None)})
    assert await _ev_run(_ev_coord(store, unit="W"), rows_w) == 1
    assert store.get_row(EV_DAY)["ev_kwh"] == pytest.approx(32.5)
    for unit in ("kWh", None, ""):
        store = await _store(hass, {EV_DAY: _stored(EV_DAY, ev_kwh=None)})
        before = store.get_row(EV_DAY)
        coord = _ev_coord(store, unit=unit)
        assert await _ev_run(coord, _power(EV_DAY_START, CHARGE)) == 0
        assert store.get_row(EV_DAY) == before


async def test_ev_repair_session_over_midnight(hass) -> None:  # AC-9
    day1, day2 = "2027-03-05", "2027-03-06"
    # 10 kW from 22:00 day 1 to 02:00 day 2: four hours of 10 kW.
    stats = _power(EV_DAY_START, {22: 10.0, 23: 10.0}, hours=24) + _power(
        EV_DAY_START + timedelta(days=1), {0: 10.0, 1: 10.0}
    )
    session = {"kwh": 40.0, "start": "2027-03-05T22:00", "end": "2027-03-06T02:00"}
    sessions = [dict(session)]
    store = await _store(
        hass,
        {
            day1: _stored(day1, ev_kwh=None),
            day2: _stored(day2, date=day2, ev_kwh=None),
        },
    )
    assert await _ev_run(_ev_coord(store), stats) == 2
    assert store.get_row(day1)["ev_kwh"] == pytest.approx(20.0)
    assert store.get_row(day2)["ev_kwh"] == pytest.approx(20.0)
    assert sessions == [session]  # the session record is not read or written
    # day 2 already filled: only day 1 is repaired
    store = await _store(
        hass,
        {
            day1: _stored(day1, ev_kwh=None),
            day2: _stored(day2, date=day2, ev_kwh=20.0),
        },
    )
    assert await _ev_run(_ev_coord(store), stats) == 1
    assert store.get_row(day1)["ev_kwh"] == pytest.approx(20.0)
    assert store.get_row(day2)["ev_kwh"] == 20.0


# --- ledger backfill (rows and ledger cover the same days) -------------------

LEDGER_NETS = [1.0 + 0.05 * i for i in range(15)]


def _ledger_day(i: int, net: float) -> SimpleNamespace:
    return SimpleNamespace(
        date=f"2026-12-{15 + i:02d}",
        import_saving_eur=net + 0.5,
        export_gain_eur=0.25,
        wear_eur=-0.1,
        soc_adjust_eur=-0.75 - 0.0,
        total_eur=net,
        soc_start_kwh=3.0,
        soc_end_kwh=4.0,
        stored_value_rate_eur_kwh=0.2,
        wear_rate_eur_per_dc_kwh=0.05,
    )


def _ledger_coord(store, skip=("2026-12-16",)):
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
        encode_row,
    )

    days = [_ledger_day(i, n) for i, n in enumerate(LEDGER_NETS)]
    for d in days:
        if d.date not in skip:
            store.put_row(
                d.date,
                encode_row(
                    FinanceDay(
                        date=d.date, net_result_eur=d.total_eur, data_source="sealed"
                    )
                ),
            )
    net = SimpleNamespace(sealed_days=lambda: days)
    return SimpleNamespace(
        finance_day_store=store, ems_shadow=SimpleNamespace(net_return=net)
    ), days


async def test_ledger_backfill_fills_missing_day(hass) -> None:  # AC-1, AC-3
    from custom_components.alpha_ems_manager.ems.insight.six_figures import (
        six_figures,
    )
    from custom_components.alpha_ems_manager.ems_runtime.finance_regime import (
        regime_of,
    )

    store = await _store(hass)
    coord, days = _ledger_coord(store)
    assert len(store.days()) == 14
    assert fb.backfill_ledger_rows(coord) == 1
    assert len(store.days()) == 15
    row = decode_row(store.get_row("2026-12-16"))
    assert row.data_source == "ledger_backfill"
    assert row.net_result_eur == pytest.approx(LEDGER_NETS[1])
    rows = [decode_row(r) for r in store.rows()]
    assert sum(r.net_result_eur for r in rows) == pytest.approx(
        sum(d.total_eur for d in days), abs=0.01
    )
    lifetime = six_figures(rows, regime_of)["lifetime"]
    assert lifetime is not None
    # idempotent, and a measured row is never overwritten
    assert fb.backfill_ledger_rows(coord) == 0
    assert decode_row(store.get_row("2026-12-15")).data_source == "sealed"


async def test_ledger_backfill_without_ledger_is_noop(hass) -> None:
    store = await _store(hass)
    assert fb.backfill_ledger_rows(SimpleNamespace(finance_day_store=store)) == 0
    assert fb.backfill_ledger_rows(SimpleNamespace(finance_day_store=None)) == 0


def _day_shaped_ledger():
    """Ledger shaped like the 30-12 snapshot: 15 days, 14.805 net, 16-12 extra."""
    per_day = 14.088 / 14
    days = []
    for i in range(15):
        date_iso = f"2026-12-{15 + i:02d}"
        net = 0.717 if date_iso == "2026-12-16" else per_day
        days.append(
            SimpleNamespace(
                date=date_iso,
                import_saving_eur=net + 0.1 - 0.25,
                export_gain_eur=0.25,
                wear_eur=-0.1,
                soc_adjust_eur=0.0,
                total_eur=net,
            )
        )
    return days


async def test_backfill_ledger_net_equals_six_figures_net(hass) -> None:  # AC-3
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
        encode_row,
    )
    from custom_components.alpha_ems_manager.ems.insight.six_figures import (
        six_figures,
    )
    from custom_components.alpha_ems_manager.ems_runtime.finance_regime import (
        regime_of,
    )

    days = _day_shaped_ledger()
    ledger_net = sum(d.import_saving_eur + d.export_gain_eur + d.wear_eur for d in days)
    assert ledger_net == pytest.approx(14.805, abs=1e-9)
    store = await _store(hass)
    for d in days:
        if d.date != "2026-12-16":
            row = FinanceDay(
                date=d.date,
                cash_saving_eur=d.import_saving_eur + d.export_gain_eur,
                wear_eur=-d.wear_eur,
                net_result_eur=d.total_eur,
                data_source="sealed",
            )
            store.put_row(d.date, encode_row(row))
    coord = SimpleNamespace(
        finance_day_store=store,
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(sealed_days=lambda: days)
        ),
    )

    def _six_net():
        rows = [decode_row(r) for r in store.rows()]
        block = six_figures(rows, regime_of)["lifetime"]
        return rows, sum(
            b["net_return_eur"]["value"] for b in block["by_regime"].values()
        )

    rows, before = _six_net()
    assert len(rows) == 14 and before == pytest.approx(14.088, abs=1e-6)
    assert fb.backfill_ledger_rows(coord) == 1
    rows, after = _six_net()
    assert len(rows) == 15
    assert after == pytest.approx(ledger_net, abs=0.01)
    assert after == pytest.approx(14.805, abs=0.01)


def _seal_self(coord, store_days=None):
    """A coordinator stand-in for ``async_seal_finalizable_days``."""
    return SimpleNamespace(
        finance_day_store=coord.finance_day_store,
        ems_shadow=coord.ems_shadow,
        store=SimpleNamespace(days={}, schedule_save=lambda: None),
        history=SimpleNamespace(),
        _seal_candidates=lambda today, limit: [],
    )


async def test_seal_pass_backfills_on_normal_exit(hass) -> None:  # 21e670f2
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    store = await _store(hass)
    coord, _days = _ledger_coord(store)
    me = _seal_self(coord)
    plan = SimpleNamespace(state=None)
    assert (
        await AlphaEmsCoordinator.async_seal_finalizable_days(
            me, plan, date(2026, 12, 30)
        )
        == 0
    )
    row = decode_row(store.get_row("2026-12-16"))
    assert row.data_source == "ledger_backfill"


async def test_seal_pass_backfills_on_no_plan_exit(hass) -> None:  # 21e670f2
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    store = await _store(hass)
    coord, _days = _ledger_coord(store)
    me = _seal_self(coord)
    assert (
        await AlphaEmsCoordinator.async_seal_finalizable_days(
            me, None, date(2026, 12, 30)
        )
        == 0
    )
    assert decode_row(store.get_row("2026-12-16")).data_source == "ledger_backfill"


async def test_startup_backfill_path_writes_ledger_rows(hass) -> None:
    """``async_backfill_finance_days`` (the setup task) also backfills."""
    store = await _store(hass)
    coord, _days = _ledger_coord(store)
    coord.hass = _Hass(recorder=False)
    coord.entry = SimpleNamespace(data={}, options={})
    written = await _in_loop(coord, _Recorder({}))
    assert written == 1
    assert decode_row(store.get_row("2026-12-16")).data_source == "ledger_backfill"


async def test_ledger_backfill_malformed_day_does_not_stop_later_days(hass) -> None:
    """Guard (#5269): one bad ledger day used to abort the whole backfill."""
    store = await _store(hass)
    coord, days = _ledger_coord(store, skip=("2026-12-16", "2026-12-18"))
    bad = SimpleNamespace(date="2026-12-15", total_eur=1.0)  # no cash fields
    assert store.get_row("2026-12-15") is not None
    broken = SimpleNamespace(date="2026-12-14", total_eur=1.0)
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(sealed_days=lambda: [broken, bad, *days])
    )
    assert fb.backfill_ledger_rows(coord) == 2
    for iso in ("2026-12-16", "2026-12-18"):
        assert decode_row(store.get_row(iso)).data_source == "ledger_backfill"
    assert store.get_row("2026-12-14") is None


async def test_ledger_backfill_never_overwrites_sealed_row(hass) -> None:  # AC-4
    store = await _store(hass)
    coord, days = _ledger_coord(store)
    before = store.get_row("2026-12-15")
    days[0].total_eur = 99.0
    fb.backfill_ledger_rows(coord)
    assert store.get_row("2026-12-15") == before
    assert decode_row(before).data_source == "sealed"


async def test_refresh_backfills_ledger_day_when_seal_pass_raises(
    hass, mock_config_entry
) -> None:  # 21e670f2: real call site in _async_update_data
    """A raise in the seal pass must not skip the ledger backfill (#5269)."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={},
        version=mock_config_entry.version,
        entry_id="seal-raise-entry",
    )
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry.runtime_data
    day = "2026-12-16"
    assert coord.finance_day_store.get_row(day) is None
    ledger = (_ledger_day(1, 0.72),)  # 2026-12-16
    assert ledger[0].date == day
    boom = RuntimeError("seal pass failed")
    with (
        patch.object(coord.ems_shadow.net_return, "sealed_days", lambda: ledger),
        patch.object(coord, "async_seal_finalizable_days", side_effect=boom),
        pytest.raises(RuntimeError, match="seal pass failed"),
    ):
        await coord._async_update_data()
    row = decode_row(coord.finance_day_store.get_row(day))
    assert row.data_source == "ledger_backfill"
    assert row.net_result_eur == pytest.approx(0.72)


def _gap_rows():
    return {
        "2027-03-04": {**SEALED, "date": "2027-03-04"},
        "2027-03-08": {**SEALED, "date": "2027-03-08"},
    }


async def test_interior_gap_rebuilt_and_labelled_reconstructed(hass) -> None:
    store = await _store(hass, _gap_rows())
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    for iso in ("2027-03-05", "2027-03-06", "2027-03-07"):
        row = store.get_row(iso)
        assert row is not None and row["data_source"] == "reconstructed"
        assert row["planned_net_cost_eur"] is None  # never derivable, never guessed
    assert store.get_row("2027-03-04")["data_source"] == "sealed"
    assert store.get_row("2027-03-08")["data_source"] == "sealed"
    # the marker still covers only the window before the first stored row
    assert store.backfill["last"] == "2027-03-03"


def _stats_without(first_hour, last_hour):
    skip = range(first_hour, last_hour)
    stats = {e: _sums(r, skip=skip) for e, r in RATES.items()}
    stats[PRICE] = _prices(skip=skip)
    return stats


async def test_interior_gap_without_data_stays_missing_no_retry_same_day(
    hass,
) -> None:
    store = await _store(hass, _gap_rows())
    coord = _coord(_Hass(), store)
    # no statistics for 03-06 (hours 120..143); 03-07 lacks its predecessor hour
    stats = _stats_without(5 * 24, 6 * 24)
    await _in_loop(coord, _Recorder(stats))
    assert store.get_row("2027-03-05") is not None
    assert store.get_row("2027-03-06") is None  # no value invented
    assert store.get_row("2027-03-07") is None
    rec = _Recorder(stats)
    assert await _in_loop(coord, rec) == 0
    assert rec.calls == []  # not retried on the same local day
    # the next local day tries again and can now build the days from stored data
    rec = _Recorder(_stats())
    written = await _in_loop(coord, rec, NOW + timedelta(days=1))
    assert rec.calls and written == 2
    assert store.get_row("2027-03-06")["data_source"] == "reconstructed"


async def test_interior_backfill_never_overwrites_stored_row(hass) -> None:
    rows = {**_gap_rows(), "2027-03-06": {**SEALED, "date": "2027-03-06"}}
    store = await _store(hass, rows)
    await _in_loop(_coord(_Hass(), store), _Recorder(_stats()))
    kept = store.get_row("2027-03-06")
    assert kept["data_source"] == "sealed" and kept["planned_net_cost_eur"] == 1.5
    assert store.get_row("2027-03-05")["data_source"] == "reconstructed"


def test_candidate_days_interior_gaps_within_window_only() -> None:
    class _S:
        backfill = {"first": "2027-03-01", "last": "2027-03-04"}  # noqa: RUF012

        @staticmethod
        def days():
            return ["2027-03-05", "2027-03-07", "2027-03-09"]

    today = date(2027, 3, 10)
    assert fb.candidate_days(_S(), today, backfill_days=10) == [
        date(2027, 3, 6),
        date(2027, 3, 8),
    ]
    # outside the window (older than backfill_days) a gap is not a candidate
    assert fb.candidate_days(_S(), today, backfill_days=3) == [date(2027, 3, 8)]
    tried = {"2027-03-06": "2027-03-10"}
    assert fb.candidate_days(_S(), today, 10, tried) == [date(2027, 3, 8)]
