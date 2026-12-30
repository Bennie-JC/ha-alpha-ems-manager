"""H3c year-boundary proof: with no 2027 energy tax the plan does not trade on 2027.

The registry holds no 2027 energy tax (value ``None``, status ``announced``) and the
user has not set one, so the all-in price service cannot price a 2027 quarter:
``AllInPriceService.prices`` raises ``ValueError`` (``prices_for_quarters``). Same
eight rounds as H3 (23:00 on 31-12 to 00:45 on 1-1). The 2027 quarters carry a very
cheap (00:00, 00:15: market -0.20) and a very dear (00:30, 00:45: market 1.50)
price, so a trade on a fallback price would be profitable and visible.

Which paths swallow the error, and with what result (pinned below):

* ``_extend_prices`` catches it on every refresh of the run and returns ``[], []``:
  the local forecast is not appended, the supplier prices are kept.
* ``_published_prices`` catches it the same way and returns ``[], []``. The harness
  publishes no stored market quarters, so in the harness run it returns early
  before pricing; its catch path is pinned directly on the runner function.
* The LP price path (``priced_intervals_checked``) does not raise: it keeps the
  fallback price and flags the interval, and the tariff gate records
  ``missing_energy_tax`` on the snapshot and on every plan quarter.

The control run is the same harness, the same real tariff gate and the same price
shape with only the energy tax known. Both runs keep the same plan actions and
dispatch on the 2026 quarters. The variable matters: with the tax known the cheap
2027 quarters are planned as a grid charge; with it unknown they are not. A third
run with every tariff step confirmed (the harness fixture's gate) shows such a
charge is dispatched when nothing blocks it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    ECONOMIC_ACTION_EXPORT,
)
from custom_components.alpha_ems_manager.ems.tariffs import assessment
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled
from custom_components.alpha_ems_manager.ems_bridge import MAX_STEPS
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from ...test_ems_price_fill import (
    FIRST as FILL_FIRST,
)
from ...test_ems_price_fill import (
    TARIFF,
    _fill_args,
    _view_with_supplier,
    _with_market,
)
from ...test_ems_shadow_runner import CONFIG_FIELDS
from . import harness as h
from .test_h3_plan_continuity_across_midnight import FIRST, ROUNDS, _check_round
from .test_h3b_charge_discharge_across_midnight import RENEWED

SHAPE = {
    "23:30": -0.20,
    "23:45": -0.20,
    "00:00": -0.20,
    "00:15": -0.20,
    "00:30": 1.5,
    "00:45": 1.5,
}
TIMES = ["23:00", "23:15", "23:30", "23:45", "00:00", "00:15", "00:30", "00:45"]
# The 2026 rounds of the control run and of the unknown-tax run: the same plan
# action and dispatch in both (the harness's 2027 supplier profile is unconfirmed
# in both runs, so the tariff gate holds the window either way).
SAME_2026 = [
    ("23:00", "hold", "self_consumption", 0.0),
    ("23:15", "hold", "self_consumption", 0.0),
    ("23:30", "hold", "self_consumption", 0.0),
    ("23:45", "hold", "self_consumption", 0.0),
]
# The 2026 rounds with every tariff step confirmed: the cheap 23:30 and 23:45
# quarters are a grid charge that is dispatched (-4.2 kW, then -1.8 kW at the cap).
ALL_CONFIRMED_2026 = [
    ("23:00", "self_consume", "self_consumption", 0.0),
    ("23:15", "self_consume", "self_consumption", 0.0),
    ("23:30", "charge", "dispatch", -4.2),
    ("23:45", "charge", "dispatch", -1.8),
]


def _unknown_2027_tax(monkeypatch) -> None:
    """No 2027 energy tax in the registry: no value, only an announcement."""
    bundled = load_bundled()
    rules = tuple(
        dataclasses.replace(y, status="announced", energy_tax_eur_kwh=None)
        if y.year == 2027
        else y
        for y in bundled.statutory_rules
    )
    monkeypatch.setattr(
        registry_notice, "_BUNDLED", dataclasses.replace(bundled, statutory_rules=rules)
    )


def _real_gate(monkeypatch) -> None:
    """Undo the harness fixture's all-confirmed tariff gate."""
    monkeypatch.setattr(ems_runner, "assess_tariffs", assessment.assess_tariffs)
    monkeypatch.setattr(
        ems_runner, "assess_tariffs_by_step", assessment.assess_tariffs_by_step
    )


def _shape() -> dict[dt.datetime, float]:
    out = {}
    for i in range(96):
        t = FIRST + dt.timedelta(minutes=15 * i)
        key = t.strftime("%H:%M")
        out[t.astimezone(h.UTC)] = SHAPE.get(key, 0.5) if i < ROUNDS else 0.5
    return out


class _Probe:
    """What the runner did with the all-in price service during the run.

    ``calls``: one ``(path, raised, returned)`` per call of a catching path
    (``_extend_prices`` or ``_published_prices``): whether
    ``AllInPriceService.prices`` raised ``ValueError`` inside it and what the path
    returned. ``snaps``: ``(now, tariff_reasons)`` of every ``BridgeSnapshot`` the
    runner built through ``snapshot_from_refresh``.
    """

    def __init__(self, monkeypatch) -> None:
        self.calls: list[tuple[str, bool, tuple]] = []
        self.snaps: list[tuple] = []
        self._raised = False
        real_prices = AllInPriceService.prices

        def prices(*args, **kwargs):
            try:
                return real_prices(*args, **kwargs)
            except ValueError:
                self._raised = True
                raise

        monkeypatch.setattr(AllInPriceService, "prices", staticmethod(prices))
        for name in ("_extend_prices", "_published_prices"):
            monkeypatch.setattr(ems_runner, name, self._wrap(name))
        real_snapshot = ems_runner.snapshot_from_refresh

        def snapshot(coordinator, now, *args, **kwargs):
            snap = real_snapshot(coordinator, now, *args, **kwargs)
            self.snaps.append((now, tuple(snap.tariff_reasons)))
            return snap

        monkeypatch.setattr(ems_runner, "snapshot_from_refresh", snapshot)

    def _wrap(self, name: str):
        real = getattr(ems_runner, name)

        def path(*args, **kwargs):
            self._raised = False
            out = real(*args, **kwargs)
            self.calls.append((name, self._raised, out))
            return out

        return path


async def _run(build_harness, monkeypatch, *, tax_unknown: bool, real_gate: bool):
    """Eight rounds: ([(record, first plan quarter, series attributes)], probe).

    The probe only covers the eight rounds, not the day before them.
    """
    if tax_unknown:
        _unknown_2027_tax(monkeypatch)
    if real_gate:
        _real_gate(monkeypatch)
    probe = _Probe(monkeypatch)
    rig = await build_harness(env={}, price_override=_shape())
    await rig.advance_to(FIRST)
    probe.calls.clear()
    probe.snaps.clear()
    rounds = []
    for _ in range(ROUNDS):
        (record,) = await rig.run_rounds(1)
        series = rig.hass.states.get("sensor.alpha_ems_lp_plan_series")
        rounds.append((record, series.attributes["quarters"][0], series.attributes))
    assert [r.local.strftime("%H:%M") for r, _q, _a in rounds] == TIMES
    return rounds, probe


def _sequence_2026(rounds) -> list:
    return [
        (r.local.strftime("%H:%M"), r.plan_action, r.dispatch_mode, r.dispatch_power_kw)
        for r, _q, _a in rounds
        if r.local.year == 2026
    ]


async def test_h3c_control_with_the_tax_known_plans_a_charge_on_cheap_2027(
    build_harness, monkeypatch
) -> None:
    """Control: same real gate and prices, only the 2027 energy tax known."""
    rounds, probe = await _run(
        build_harness, monkeypatch, tax_unknown=False, real_gate=True
    )
    assert _sequence_2026(rounds) == SAME_2026
    for record, quarter, _attrs in rounds:
        assert record.plan_available is True
        assert quarter["benefit_reason"] != "missing_energy_tax"
        if record.local.year == 2026:
            _check_round(record, RENEWED)
    assert all("missing_energy_tax" not in reasons for _t, reasons in probe.snaps)
    # With the tax known the price extension prices 2027 and nothing is swallowed.
    extend = [c for c in probe.calls if c[0] == "_extend_prices"]
    assert extend and not any(raised for _n, raised, _out in extend)
    assert all(out[0] for _n, _r, out in extend)
    # The variable matters: the cheap 2027 quarters are planned as a grid charge.
    by_time = {r.local.strftime("%H:%M"): (r, q) for r, q, _a in rounds}
    for when in ("00:00", "00:15"):
        record, quarter = by_time[when]
        assert record.plan_action == ACTION_CHARGE, when
        assert quarter["battery_kw"] >= 4.0, when


async def test_h3c_all_confirmed_baseline_dispatches_the_cheap_quarters(
    build_harness, monkeypatch
) -> None:
    """With every tariff step confirmed, such a charge is also dispatched."""
    rounds, _probe = await _run(
        build_harness, monkeypatch, tax_unknown=False, real_gate=False
    )
    assert _sequence_2026(rounds) == ALL_CONFIRMED_2026
    by_time = {r.local.strftime("%H:%M"): r for r, _q, _a in rounds}
    for when in ("00:00", "00:15"):
        assert by_time[when].plan_action == ACTION_CHARGE, when
        assert by_time[when].dispatch_mode == "dispatch", when
        assert by_time[when].dispatch_power_kw < -1.0, when


async def test_h3c_no_profit_trading_on_2027_when_the_energy_tax_is_unknown(
    build_harness, monkeypatch
) -> None:
    rounds, probe = await _run(
        build_harness, monkeypatch, tax_unknown=False, real_gate=True
    )

    # The 2026 quarters keep the plan actions and dispatch of the control run.
    assert _sequence_2026(rounds) == SAME_2026
    for record, quarter, _attrs in rounds:
        where = record.local.strftime("%d-%m %H:%M")
        assert record.plan_available is True, where
        assert record.plan_reason is None, where
        # The reason is recorded on the plan quarter, not swallowed.
        assert quarter["benefit_reason"] == "missing_energy_tax", where
        # No sale for profit, on either side of midnight.
        assert record.plan_action != ECONOMIC_ACTION_EXPORT, where
        assert quarter["export_kw"] == 0.0, where
        if record.local.year == 2026:
            _check_round(record, RENEWED)
            continue
        # No grid charge for profit on a 2027 quarter, not even on the very cheap
        # one, and nothing is commanded: the dispatch matches the plan.
        assert record.plan_action != ACTION_CHARGE, where
        assert quarter["battery_kw"] <= 0.0, where
        _check_round(record, RENEWED)
    # ... and on the snapshot of every refresh of the run.
    assert probe.snaps
    assert all("missing_energy_tax" in reasons for _t, reasons in probe.snaps)
    # _extend_prices swallows the ValueError on every refresh and adds nothing.
    extend = [c for c in probe.calls if c[0] == "_extend_prices"]
    assert extend
    assert all(raised for _n, raised, _out in extend)
    assert all(out == ([], []) for _n, _r, out in extend)
    # _published_prices is called too, but the harness stores no market quarters:
    # it returns before pricing (its catch path is pinned below).
    published = [c for c in probe.calls if c[0] == "_published_prices"]
    assert published
    assert all(not raised and out == ([], []) for _n, raised, out in published)


def _cfg(tax_known: bool) -> SimpleNamespace:
    tariff = TARIFF if tax_known else {**TARIFF, "energy_tax_eur_kwh": None}
    return SimpleNamespace(**{**CONFIG_FIELDS, **tariff})


def test_h3c_published_prices_swallows_the_unknown_tax_and_adds_nothing(
    monkeypatch, caplog
) -> None:
    """``_published_prices`` on 2027 quarters: priced when the tax is known,
    ``[], []`` with a logged ``ValueError`` when it is not."""
    _unknown_2027_tax(monkeypatch)
    n, k = 20, 9
    view = _with_market(_view_with_supplier(n), n, k)
    by_start = {
        iv.start_utc: iv for f in view.price_forecasts.values() for iv in f.intervals
    }
    known = ems_runner._published_prices(
        _cfg(True), view, FILL_FIRST, by_start, n, MAX_STEPS
    )
    assert len(known[0]) == len(known[1]) == k
    with caplog.at_level(logging.WARNING):
        unknown = ems_runner._published_prices(
            _cfg(False), view, FILL_FIRST, by_start, n, MAX_STEPS
        )
    assert unknown == ([], [])
    assert "published-price conversion failed (ValueError" in caplog.text


def test_h3c_extend_prices_swallows_the_unknown_tax_and_adds_nothing(
    monkeypatch, caplog
) -> None:
    """``_extend_prices`` on 2027 quarters: extended when the tax is known,
    ``[], []`` with a logged ``ValueError`` when it is not."""
    _unknown_2027_tax(monkeypatch)
    view = _view_with_supplier(20)
    cfg_known, *rest = _fill_args(view, 20)
    known = ems_runner._extend_prices(cfg_known, *rest, MAX_STEPS)
    assert len(known[0]) == MAX_STEPS - 20
    with caplog.at_level(logging.WARNING):
        unknown = ems_runner._extend_prices(_cfg(False), *rest, MAX_STEPS)
    assert unknown == ([], [])
    assert "price extension failed, keeping supplier prices (ValueError" in (
        caplog.text
    )
