"""The runner assesses every quarter of the plan window against its profile."""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from . import test_ems_shadow_runner as shadow
from .test_ems_price_fill import TARIFF, _view_with_supplier
from .test_ems_shadow_runner import CONFIG_FIELDS, NOW
from .year_transition_helpers import TAX_TABLE, catalogue_suppliers, complete_registry

AMS = ZoneInfo("Europe/Amsterdam")


def _profile(version, valid_from, valid_to):
    return {
        "supplier_id": "s",
        "contract_id": "c",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": version,
        "source": {
            "url": "https://example.invalid/t",
            "retrieved_at": "2026-11-30",
            "doc_date": None,
        },
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": [
            {
                "kind": "purchase_markup",
                "value": 0.01,
                "unit": "eur_per_kwh",
                "incl_vat": True,
                "condition": None,
                "confirmed": True,
                "source_url": "https://example.invalid/proof",
                "source_date": "2026-11-01",
                "note": None,
            }
        ],
    }


def _timeline(*profiles, confirmed=((1, "2026-01-01"),)):
    registry = load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": list(profiles),
        }
    )
    terms = UserTerms(
        confirmations=tuple(
            ProfileConfirmation(v, date.fromisoformat(f), frozenset(), frozenset())
            for v, f in confirmed
        )
    )
    return ProfileTimeline.build(registry, terms, "s", "c", AMS)


def _snap(monkeypatch, timeline):
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: timeline)
    cfg = SimpleNamespace(
        **{
            **CONFIG_FIELDS,
            **TARIFF,
            "supplier_id": "s",
            "contract_id": "c",
        }
    )
    view = _view_with_supplier(96)
    return ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)


def test_window_in_a_year_without_profile_blocks_trading(monkeypatch):
    snap = _snap(monkeypatch, _timeline(_profile(1, "2026-01-01", "2027-01-01")))
    assert snap.tariffs_confirmed is False
    assert "no_profile_for_date" in snap.tariff_reasons


def test_unconfirmed_new_version_blocks_trading(monkeypatch):
    unconfirmed = _profile(2, "2027-01-01", None)
    unconfirmed["components"][0]["confirmed"] = False
    tl = _timeline(_profile(1, "2026-01-01", "2027-01-01"), unconfirmed)
    snap = _snap(monkeypatch, tl)
    assert snap.tariffs_confirmed is False
    assert "profile_needs_confirmation" in snap.tariff_reasons


def test_confirmed_profile_for_the_window_keeps_trading_on(monkeypatch):
    tl = _timeline(_profile(2, "2027-01-01", None), confirmed=((2, "2027-01-01"),))
    snap = _snap(monkeypatch, tl)
    new = ("profile_needs_confirmation", "no_profile_for_date")
    assert not [r for r in snap.tariff_reasons if r.startswith(new)]


def test_catalogue_confirmed_next_year_does_not_block_across_midnight(monkeypatch):
    """#3434: 22:00 on 31-12 to 02:00 on 1-1, no user confirmation of 2027.

    The 2027 profile is confirmed by the catalogue alone, so no step on either
    side of midnight is blocked.
    """
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"), _profile(2, "2027-01-01", None)
    )
    start = datetime(2026, 12, 31, 22, 0, tzinfo=AMS)
    snap, days, _view = _boundary_window(monkeypatch, tl, start, steps=16)
    assert {d.year for d in days} == {2026, 2027}
    assert len(snap.tariff_blocked_steps) == 16
    assert not any(snap.tariff_blocked_steps)
    assert "profile_needs_confirmation" not in snap.tariff_reasons


def _unconfirmed_next_year_profile():
    """A 2027 profile that lacks ``purchase_markup`` and ``fixed_monthly``."""
    profile = _profile(2, "2027-01-01", None)
    profile["components"] = []
    return profile


def _boundary_snap(monkeypatch, start=datetime(2026, 12, 30, 10, 7, tzinfo=AMS)):
    """A 192-step window from ``start`` (local) that reaches 2027.

    The default start leaves 2026-12-30 10:00 to 2026-12-31 24:00 (152 steps) in
    the confirmed year, so the confirmed prefix suffices.
    """
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"), _unconfirmed_next_year_profile()
    )
    snap, days, _view = _boundary_window(monkeypatch, tl, start)
    return snap, days


def _boundary_window(
    monkeypatch,
    tl,
    start,
    supplier=("s", "c"),
    steps=192,
    options=TARIFF,
    resolve_now=False,
) -> tuple[object, list[date], object]:
    """The snapshot of a ``steps`` window from ``start`` under timeline ``tl``.

    Returns the snapshot, the local date of each step and the price view.
    """
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: tl)
    now = start
    if resolve_now:
        # The window-wide assessment resolves the supplier on today's date.
        monkeypatch.setattr(
            registry_notice,
            "resolve_supplier",
            lambda cfg: tl.resolutions([now.astimezone(UTC)])[0],
        )
    cfg = SimpleNamespace(
        **{
            **CONFIG_FIELDS,
            **options,
            "supplier_id": supplier[0],
            "contract_id": supplier[1],
        }
    )
    first = now.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    end = first + timedelta(minutes=15 * steps)
    kept = {}
    day0 = now.date()
    for n in range(0, 5, 2):
        monkeypatch.setattr(shadow, "TODAY", day0 + timedelta(days=n))
        monkeypatch.setattr(shadow, "TOMORROW", day0 + timedelta(days=n + 1))
        base = shadow._view()
        for day, forecast in base.price_forecasts.items():
            ivs = tuple(i for i in forecast.intervals if first <= i.start_utc < end)
            kept[day] = dataclasses.replace(forecast, intervals=ivs)
    monkeypatch.setattr(shadow, "TODAY", day0)
    monkeypatch.setattr(shadow, "TOMORROW", day0 + timedelta(days=1))
    view = dataclasses.replace(shadow._view(), price_forecasts=kept)
    snap = ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), now, view)
    starts = [first + timedelta(minutes=15 * i) for i in range(steps)]
    return snap, [s.astimezone(AMS).date() for s in starts], view


def test_window_crossing_into_an_unconfirmed_year_blocks_only_that_year(monkeypatch):
    """Current-year steps are assessed confirmed; only next-year steps block.

    ``test_window_in_a_year_without_profile_blocks_trading`` stays valid: its
    whole window lies in a year without a profile, so every step is blocked and
    trading is off. Here the window starts in a confirmed year (2026) and only
    reaches 2027, whose profile lacks ``purchase_markup`` and ``fixed_monthly``.
    The per-step mask must hold exactly the 2027 steps.
    """
    snap, days = _boundary_snap(monkeypatch)
    blocked = snap.tariff_blocked_steps
    assert len(blocked) == len(days) == 192
    assert {d for d, b in zip(days, blocked, strict=True) if b} == {
        d for d in days if d.year == 2027
    }
    assert not any(b for d, b in zip(days, blocked, strict=True) if d.year == 2026)
    assert any(blocked) and not all(blocked)


def test_current_year_steps_stay_steerable_across_the_year_boundary(monkeypatch):
    """A sufficient confirmed prefix opens trading; only that prefix is planned.

    The window-wide assessment sees the unconfirmed 2027 profile, but every
    reason is carried by 2027 steps, so no global block is set. The 152 steps
    of 2026 form the confirmed prefix and the snapshot names that length.
    """
    snap, days = _boundary_snap(monkeypatch)
    assert snap.tariffs_confirmed is True
    assert snap.tariff_global_block is False
    assert snap.tariff_confirmed_steps == sum(d.year == 2026 for d in days) == 152
    assert any(snap.tariff_blocked_steps)


def test_short_prefix_blocks_the_whole_window(monkeypatch):
    start = datetime(2026, 12, 31, 10, 7, tzinfo=AMS)  # 56 confirmed steps
    snap, _days = _boundary_snap(monkeypatch, start)
    assert snap.tariffs_confirmed is False
    assert snap.tariff_global_block is True
    assert snap.tariff_confirmed_steps is None


def _gate_block(snap):
    """The diagnostics gate block for the gate the runner built for ``snap``."""
    from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block

    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(tariff_gate=snap.tariff_gate),
        config=SimpleNamespace(supplier_id="s", contract_id="c"),
    )
    return _tariff_gate_block(coordinator, date(2026, 12, 30))


_PROFILE_REASONS = ("profile_needs_confirmation", "unconfirmed_supplier_profile")


def test_incomplete_2027_profile_plans_only_confirmed_quarters(monkeypatch):
    snap, days = _boundary_snap(monkeypatch)
    blocked = snap.tariff_blocked_steps
    assert len(blocked) == len(days) == 192
    assert all(b for d, b in zip(days, blocked, strict=True) if d >= date(2027, 1, 1))
    assert not any(b for d, b in zip(days, blocked, strict=True) if d.year == 2026)
    assert snap.tariffs_confirmed is True
    assert snap.tariff_confirmed_steps == 152
    assert snap.tariff_gate is not None
    block = _gate_block(snap)
    assert block["planning_basis"] == "confirmed_quarters_only"
    assert block["confirmed_quarters"] == 152
    assert block["planning_basis"] != "confirmed"
    assert any(r in _PROFILE_REASONS for r in snap.tariff_reasons)


def test_incomplete_2027_profile_with_short_prefix_blocks_arbitrage(monkeypatch):
    start = datetime(2026, 12, 31, 12, 0, tzinfo=AMS)  # 48 confirmed quarters
    snap, days = _boundary_snap(monkeypatch, start)
    assert sum(d.year == 2026 for d in days) == 48
    assert snap.tariff_global_block is True
    assert snap.tariffs_confirmed is False
    assert snap.tariff_confirmed_steps is None
    assert "profile_needs_confirmation" in snap.tariff_reasons
    # The global block covers the whole window; the mask holds the 2027 steps.
    assert all(
        b
        for d, b in zip(days, snap.tariff_blocked_steps, strict=True)
        if d.year == 2027
    )
    block = _gate_block(snap)
    assert block["planning_basis"] == "none_arbitrage_blocked"
    assert block["confirmed_quarters"] is None
    assert block["planning_basis"] != "confirmed"


def test_confirmed_2027_profile_carries_no_profile_reasons(monkeypatch):
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"),
        _profile(2, "2027-01-01", None),
        confirmed=((1, "2026-01-01"), (2, "2027-01-01")),
    )
    start = datetime(2026, 12, 30, 10, 7, tzinfo=AMS)
    snap, _days, _view = _boundary_window(monkeypatch, tl, start, resolve_now=True)
    assert not [r for r in snap.tariff_reasons if r.startswith(_PROFILE_REASONS)]


_CONFIRMED_BOTH_YEARS = ((1, "2026-01-01"), (2, "2027-01-01"))
_LONG_PREFIX = datetime(2026, 12, 30, 10, 7, tzinfo=AMS)  # 152 steps in 2026
_SHORT_PREFIX = datetime(2026, 12, 31, 12, 0, tzinfo=AMS)  # 48 steps in 2026


def _confirmed_2027_window(monkeypatch, start, options=TARIFF, next_year=None):
    """A 192-step window over the 2027 switch, both profile versions confirmed.

    ``next_year`` replaces the 2027 profile. The default carries a confirmed
    ``purchase_markup`` only: ``fixed_monthly`` and ``feed_in_bonus`` are absent
    on purpose, as they never block.
    """
    tl = _timeline(
        _profile(1, "2026-01-01", "2027-01-01"),
        next_year or _profile(2, "2027-01-01", None),
        confirmed=_CONFIRMED_BOTH_YEARS,
    )
    return _boundary_window(monkeypatch, tl, start, options=options, resolve_now=True)


def _blocked_days(snap, days):
    return {d for d, b in zip(days, snap.tariff_blocked_steps, strict=True) if b}


def test_confirmed_2027_window_with_confirmed_energy_tax_is_fully_planned(
    monkeypatch,
):
    # 2026-12-30 23:00 UTC is 2026-12-31 00:00 local: the window starts on the
    # last day of 2026 and runs into 2027.
    start = datetime(2026, 12, 30, 23, 0, tzinfo=UTC).astimezone(AMS)
    snap, days, _view = _confirmed_2027_window(monkeypatch, start)
    assert {d.year for d in days} == {2026, 2027}
    assert snap.tariffs_confirmed is True
    assert not any(snap.tariff_blocked_steps)
    assert snap.tariff_global_block is False
    assert _gate_block(snap)["planning_basis"] == "confirmed"


def test_missing_purchase_markup_blocks_exactly_the_2027_steps(monkeypatch):
    # The catalogue lists the markup without a value: missing, never 0.
    missing = _profile(2, "2027-01-01", None)
    missing["components"][0].update(value=None, confirmed=False, status="missing")
    snap, days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, next_year=missing
    )
    assert _blocked_days(snap, days) == {d for d in days if d.year == 2027}
    assert snap.tariffs_confirmed is True
    assert snap.tariff_global_block is False
    assert "unconfirmed_supplier_profile:purchase_markup" in snap.tariff_reasons
    assert _gate_block(snap)["planning_basis"] == "confirmed_quarters_only"

    snap, days, _view = _confirmed_2027_window(
        monkeypatch, _SHORT_PREFIX, next_year=missing
    )
    assert sum(d.year == 2026 for d in days) == 48
    assert snap.tariff_confirmed_steps is None
    assert snap.tariffs_confirmed is False
    assert "unconfirmed_supplier_profile:purchase_markup" in snap.tariff_reasons
    assert {d.year for d in _blocked_days(snap, days)} >= {2027}
    assert _gate_block(snap)["planning_basis"] == "none_arbitrage_blocked"


def test_unconfirmed_purchase_markup_blocks_the_2027_steps(monkeypatch):
    unconfirmed = _profile(2, "2027-01-01", None)
    unconfirmed["components"][0]["confirmed"] = False
    snap, days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, next_year=unconfirmed
    )
    assert "unconfirmed_supplier_profile:purchase_markup" in snap.tariff_reasons
    assert _blocked_days(snap, days) == {d for d in days if d.year == 2027}


def test_absent_fixed_monthly_does_not_block(monkeypatch):
    """A profile without a ``fixed_monthly`` component plans every quarter.

    Only the absent component is pinned here. A listed but unconfirmed
    ``fixed_monthly`` is a notice in ``assess_tariffs``, yet ``resolve`` still
    flags the profile as needing confirmation, which blocks (see the report of
    issue 3387); ``test_tariff_assessment`` pins the notice-only rule. The
    listed case is the strict xfail below.
    """
    profile = _profile(2, "2027-01-01", None)
    assert [c["kind"] for c in profile["components"]] == ["purchase_markup"]
    snap, _days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, next_year=profile
    )
    assert snap.tariffs_confirmed is True
    assert not any(snap.tariff_blocked_steps)
    assert snap.tariff_global_block is False
    assert not [r for r in snap.tariff_reasons if "unconfirmed_supplier" in r]
    assert _gate_block(snap)["planning_basis"] == "confirmed"


def test_listed_unconfirmed_fixed_monthly_does_not_block(monkeypatch):
    profile = _profile(2, "2027-01-01", None)
    profile["components"].append(
        {
            "kind": "fixed_monthly",
            "value": None,
            "unit": "eur_per_month",
            "incl_vat": True,
            "condition": None,
            "confirmed": False,
            "status": "missing",
            "note": None,
        }
    )
    snap, _days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, next_year=profile
    )
    assert snap.tariffs_confirmed is True
    assert not any(snap.tariff_blocked_steps)
    assert _gate_block(snap)["planning_basis"] == "confirmed"


def test_confirmed_2027_energy_tax_does_not_block_without_a_user_value(monkeypatch):
    # #3390 (AC-5): the bundled 2027 tax is confirmed, so a window with a
    # confirmed supplier profile and no user energy tax has no missing_energy_tax.
    unset = {**TARIFF, "energy_tax_eur_kwh": None}
    snap, _days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, options=unset
    )
    assert "missing_energy_tax" not in snap.tariff_reasons
    assert not any(snap.tariff_blocked_steps)


def test_announced_energy_tax_blocks_2027_until_the_user_confirms_it(monkeypatch):
    # The registry (not the user) holds an announced 2027 tax, as before #3390.
    bundled = load_bundled()
    announced_rules = tuple(
        dataclasses.replace(y, status="announced") if y.year == 2027 else y
        for y in bundled.statutory_rules
    )
    monkeypatch.setattr(
        registry_notice,
        "_BUNDLED",
        dataclasses.replace(bundled, statutory_rules=announced_rules),
    )
    announced = {**TARIFF, "energy_tax_eur_kwh": None}
    snap, days, _view = _confirmed_2027_window(
        monkeypatch, _LONG_PREFIX, options=announced
    )
    assert "missing_energy_tax" in snap.tariff_reasons
    assert 2027 in {d.year for d in _blocked_days(snap, days)}

    snap, _days, _view = _confirmed_2027_window(monkeypatch, _LONG_PREFIX)
    assert "missing_energy_tax" not in snap.tariff_reasons
    assert not any(snap.tariff_blocked_steps)


def test_empty_prefix_blocks_the_whole_window(monkeypatch):
    snap = _snap(monkeypatch, _timeline(_profile(1, "2026-01-01", "2027-01-01")))
    assert snap.tariffs_confirmed is False
    assert snap.tariff_confirmed_steps is None


def _bridge_snapshot(prefix, imp=None, min_soc=10.0):
    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
    from custom_components.alpha_ems_manager.ems_bridge import BridgeSnapshot

    n = 192
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    fc = ForecastSeries(t0, t0, 15, (0.2,) * n, (0.2,) * n, (0.2,) * n)
    return BridgeSnapshot(
        now=t0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=min_soc,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=81.0,
        prices_start=t0,
        import_prices=tuple(imp if imp is not None else [0.30] * n),
        export_prices=(0.10,) * n,
        load_forecast=fc,
        pv_forecast=fc,
        tariffs_confirmed=True,
        tariff_blocked_steps=tuple(i >= prefix for i in range(n)),
        tariff_confirmed_steps=prefix,
    )


def _problem(snap):
    from custom_components.alpha_ems_manager.ems_bridge import build_problem_inputs

    result = build_problem_inputs(snap)
    assert result.reason == "ok" and result.inputs is not None
    return result.inputs.problem


def test_the_plan_is_built_over_the_confirmed_prefix_only():
    problem = _problem(_bridge_snapshot(120))
    assert problem.steps == 120
    assert len(problem.import_price) == len(problem.export_price) == 120


def test_a_poisoned_blocked_price_does_not_change_the_plan():
    clean = _problem(_bridge_snapshot(120))
    imp = [0.30] * 192
    imp[120:] = [9.99] * 72
    poisoned = _problem(_bridge_snapshot(120, imp=imp))
    assert poisoned.import_price == clean.import_price
    assert poisoned.terminal == clean.terminal
    # The end-state valuation comes from the last confirmed day.
    imp = [0.30] * 192
    imp[24:120] = [0.05] * 96
    assert _problem(_bridge_snapshot(120, imp=imp)).terminal != clean.terminal


# Reserve states: the LP floor of each state, as in test_ems_bridge.
@pytest.mark.parametrize(
    "floor", [20.0, 4.0, 60.0], ids=["reserve-off", "on-not-raised", "on-raised"]
)
def test_the_reserve_floor_holds_on_every_kept_step(floor):
    problem = _problem(_bridge_snapshot(120, min_soc=floor))
    assert problem.steps == 120
    # The LP floor is the rounded write floor (ceil + 1), never the raw floor.
    assert problem.battery.min_soc_frac == pytest.approx((int(floor) + 1) / 100.0)


def test_the_first_action_gate_follows_the_prefix(monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    ok, _ = _boundary_snap(monkeypatch)
    short, _ = _boundary_snap(monkeypatch, datetime(2026, 12, 31, 10, 7, tzinfo=AMS))
    assert TariffAssessment(ok.tariffs_confirmed, ()).confirmed is True
    assert TariffAssessment(short.tariffs_confirmed, ()).confirmed is False


def test_builder_fills_the_gate_state_and_the_runner_keeps_it(monkeypatch):
    snap, _days = _boundary_snap(monkeypatch)
    gate = snap.tariff_gate
    assert gate is not None
    assert gate.safe_behaviour == "truncate_horizon"
    assert gate.regime_start == "netting_2026"
    assert gate.regime_end == "post_netting_2027"
    assert gate.blocked_steps == sum(snap.tariff_blocked_steps)
    assert gate.reasons == snap.tariff_reasons

    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    assert runner.tariff_gate is None  # class default before any run
    short, _ = _boundary_snap(monkeypatch, datetime(2026, 12, 31, 10, 7, tzinfo=AMS))
    assert short.tariff_gate.safe_behaviour == "block_arbitrage"


def test_no_supplier_blocks_post_netting_quarters_with_the_new_reason(monkeypatch):
    tl = _timeline(_profile(1, "2026-01-01", "2027-01-01"))
    snap, days, _view = _boundary_window(
        monkeypatch, tl, datetime(2026, 12, 30, 10, 7, tzinfo=AMS), supplier=("", "")
    )
    blocked = snap.tariff_blocked_steps
    assert {d.year for d, b in zip(days, blocked, strict=True) if b} == {2027}
    assert "no_supplier_profile" in snap.tariff_reasons
    gate = snap.tariff_gate
    assert gate.safe_behaviour == "truncate_horizon"
    assert "no_supplier_profile" in gate.reasons
    assert gate.tariff_status == "missing"


# --- restart around 31-12/1-1 with the real calculator on every supplier ------

_AUTOMATIC = {
    "tariff_rules_from": "2027-01-01",
    "energy_tax_eur_kwh": None,
    "export_tax_refund_eur_kwh": None,
    "energy_tax_table": TAX_TABLE,
}


def _bundled_timeline(supplier, contract, *, confirm_2027):
    registry = complete_registry(load_bundled())
    if not confirm_2027:
        # The catalogue does not confirm the 2027 values either (it would
        # confirm the profile on its own, without the user).
        registry = replace(
            registry,
            profiles=tuple(
                replace(
                    p,
                    components=tuple(replace(c, confirmed=False) for c in p.components),
                )
                if p.valid_from.year >= 2027
                else p
                for p in registry.profiles
            ),
        )
    mine = [
        p
        for p in registry.profiles
        if (p.supplier_id, p.contract_id) == (supplier, contract)
    ]
    kept = [p for p in mine if confirm_2027 or p.valid_from.year < 2027]
    terms = UserTerms(
        confirmations=tuple(
            ProfileConfirmation(p.version, p.valid_from, frozenset(), frozenset())
            for p in kept
        )
    )
    return ProfileTimeline.build(registry, terms, supplier, contract, AMS), registry


def _calculator_expected(registry, supplier, contract, snap_view, first, count):
    """Import price per quarter from the real calculator, tax of the quarter's year."""
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        TariffOptions,
        tax_at,
    )

    by_start = {
        iv.start_utc: iv
        for f in snap_view.price_forecasts.values()
        for iv in f.intervals
    }
    out = []
    for i in range(count):
        start = first + timedelta(minutes=15 * i)
        tax = tax_at(TariffOptions(), start.astimezone(AMS).date())
        (t,) = supplier_quarter_tariffs(
            [by_start[start].market_price_eur_kwh],
            [start],
            registry,
            supplier,
            contract,
            AMS,
            energy_tax_excl=tax,
            vat=0.21,
        )
        out.append(t)
    return out


@pytest.mark.parametrize(("supplier", "contract"), catalogue_suppliers())
def test_restart_after_midnight_prices_2027_quarters_with_the_2027_profile(
    monkeypatch, supplier, contract
):
    from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
        FirstActionGate,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    from .test_ems_live_steering import CHARGING

    before = datetime(2026, 12, 31, 23, 50, tzinfo=AMS)
    after = datetime(2027, 1, 1, 0, 5, tzinfo=AMS)
    steps = 96

    def snapshot(start, confirm_2027):
        tl, registry = _bundled_timeline(supplier, contract, confirm_2027=confirm_2027)
        snap, days, view = _boundary_window(
            monkeypatch, tl, start, (supplier, contract), steps, _AUTOMATIC, True
        )
        first = start.replace(
            minute=start.minute // 15 * 15, second=0, microsecond=0
        ).astimezone(UTC)
        return snap, days, view, first, registry

    # The snapshot built just before midnight (the one the stored plan came from).
    snap0, days0, view0, first0, registry0 = snapshot(before, True)
    assert snap0.tariffs_confirmed is True
    assert {d.year for d in days0} == {2026, 2027}
    expected0 = _calculator_expected(
        registry0, supplier, contract, view0, first0, len(snap0.import_prices)
    )
    assert list(snap0.import_prices) == pytest.approx(
        [t.import_price for t in expected0]
    )
    # Netting holds for the 2026 quarters only, so a 2027 quarter is never netted.
    local0 = [
        (first0 + timedelta(minutes=15 * i)).astimezone(AMS).date()
        for i in range(len(snap0.import_prices))
    ]
    assert (
        list(snap0.netting_quarters)
        == [d.year == 2026 for d in local0][: len(snap0.netting_quarters)]
    )
    assert any(snap0.netting_quarters) and {d.year for d in local0} == {2026, 2027}

    # Restart just after midnight: a new selector with a valid marker.
    snap, days, view, first, registry = snapshot(after, True)
    assert {d.year for d in days} == {2027}
    expected = _calculator_expected(registry, supplier, contract, view, first, steps)
    assert len(snap.import_prices) == steps
    assert list(snap.import_prices) == pytest.approx([t.import_price for t in expected])
    assert not any(snap.netting_quarters)  # netting is off in 2027
    # Export in 2027 is the feed-in price of the 2027 profile, never netted.
    assert list(snap.export_prices) == pytest.approx([t.net_feed_in for t in expected])

    selector = ems_runner.LiveSelector()
    selector.arm_restart(True)
    selector.select(
        "ems_lp",
        CHARGING,
        after,
        tariffs=TariffAssessment(snap.tariffs_confirmed, snap.tariff_reasons),
    )
    assert isinstance(selector.gate, FirstActionGate)
    assert selector.gate.tariff_confirmed is True


@pytest.mark.parametrize(("supplier", "contract"), catalogue_suppliers())
def test_restart_after_midnight_gate_blocks_on_an_unconfirmed_2027_profile(
    monkeypatch, supplier, contract
):
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    from .test_ems_live_steering import CHARGING

    after = datetime(2027, 1, 1, 0, 5, tzinfo=AMS)
    tl, _registry = _bundled_timeline(supplier, contract, confirm_2027=False)
    snap, days, _view = _boundary_window(
        monkeypatch, tl, after, (supplier, contract), 96, _AUTOMATIC, True
    )
    assert {d.year for d in days} == {2027}
    assert snap.tariffs_confirmed is False
    assert snap.tariff_blocked_steps and all(snap.tariff_blocked_steps)
    assert "profile_needs_confirmation" in snap.tariff_reasons

    selector = ems_runner.LiveSelector()
    selector.arm_restart(True)
    out = selector.select(
        "ems_lp",
        CHARGING,
        after,
        tariffs=TariffAssessment(snap.tariffs_confirmed, snap.tariff_reasons),
    )
    assert out == ()
    assert selector.gate is not None and selector.gate.tariff_confirmed is False
    assert selector.gate.passed is False and selector.gate_pending


# --- Generic gate and fallback matrix over the bundled registry (#2654) ---
#
# One case per (profile, kind present in it). The blocking versus notice split
# comes from ``terms.is_decision_relevant``, never from a hand list, and the
# profiles are the real bundled ones, so a new supplier or contract is covered
# without editing the test. No case solves an LP: the recovery assertion stops
# at the prepared problem (the solve itself is the #2649 chain).


def _profile_kind_cases():
    cases = []
    for p in load_bundled().profiles:
        for kind in sorted({c.kind for c in p.components}):
            cases.append(
                pytest.param(
                    p, kind, id=f"{p.supplier_id}/{p.contract_id}/{p.valid_from}/{kind}"
                )
            )
    return cases


def _with_kind_unconfirmed(profile, kind):
    """Real profile, every component confirmed except those of ``kind``."""
    comps = tuple(
        dataclasses.replace(c, confirmed=False, status="unconfirmed")
        if c.kind == kind
        else dataclasses.replace(c, confirmed=True)
        for c in profile.components
    )
    return dataclasses.replace(profile, components=comps)


def _assess(profile):
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        TariffOptions,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    return assess_tariffs(
        TariffOptions(energy_tax_eur_kwh=0.1),
        Resolution(profile, False, ()),
        profile.valid_from,
        supplier_configured=True,
    )


def _gate_snapshot(assessment):
    """The 192-step bridge snapshot with the assessment's verdict, low SoC."""
    snap = _bridge_snapshot(192, min_soc=15.0)
    return dataclasses.replace(
        snap,
        soc_kwh=0.5,
        tariffs_confirmed=assessment.confirmed,
        tariff_reasons=assessment.reasons,
        tariff_blocked_steps=(),
    )


def _bridge_inputs(snap):
    from custom_components.alpha_ems_manager.ems_bridge import build_problem_inputs

    result = build_problem_inputs(snap)
    assert result.reason == "ok" and result.inputs is not None
    return result.inputs


def _safe_behaviour(snap):
    from custom_components.alpha_ems_manager.ems.tariffs.gate import build_tariff_gate

    starts = [snap.prices_start + timedelta(minutes=15 * i) for i in range(192)]
    gate = build_tariff_gate(
        starts,
        AMS,
        {},
        snap.tariff_reasons,
        [False] * 192,
        False,
        None,
        snap.tariffs_confirmed,
    )
    return gate.safe_behaviour


def test_the_bundled_registry_yields_cases_for_every_pair():
    pairs = {(p.supplier_id, p.contract_id) for p in load_bundled().profiles}
    seen = {
        (c.values[0].supplier_id, c.values[0].contract_id)
        for c in _profile_kind_cases()
    }
    assert len(pairs) >= 3 and seen == pairs


@pytest.mark.parametrize(("profile", "kind"), _profile_kind_cases())
def test_unconfirmed_kind_gates_by_decision_relevance(profile, kind):
    from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        is_decision_relevant,
    )
    from tests import test_lp_recovery_charge as lp_recovery

    from .test_ems_unconfirmed_market_plan import _prepare

    baseline = _assess(_with_kind_unconfirmed(profile, "__none__"))
    assert not [r for r in baseline.reasons if r.startswith("unconfirmed_supplier")]
    assert baseline.notices == ()

    assessment = _assess(_with_kind_unconfirmed(profile, kind))
    reason = f"unconfirmed_supplier_profile:{kind}"
    snap = _gate_snapshot(assessment)
    inputs = _bridge_inputs(snap)

    if not is_decision_relevant(kind):
        # Notice only: nothing changes against the all-confirmed profile.
        assert assessment.confirmed is baseline.confirmed
        assert assessment.reasons == baseline.reasons
        assert reason in assessment.notices and reason not in assessment.reasons
        assert inputs.problem.block_arbitrage is (not baseline.confirmed)
        assert (_safe_behaviour(snap) == "none") is baseline.confirmed
        return

    assert assessment.confirmed is False
    assert reason in assessment.reasons and assessment.notices == ()
    assert inputs.problem.block_arbitrage is True
    assert _safe_behaviour(snap) == "block_arbitrage"
    # Reserve recovery stays allowed: the prepared problem still holds the
    # grid charge that lifts the battery to the reserve floor.
    options = lp_recovery._options("on_raised")
    options[rt.CONF_EMERGENCY_TARGET_WINTER] = lp_recovery._NORMAL["on_raised"]
    problem = _prepare(options, inputs).problem
    # The level target is a floor: the expected load can only raise the reserve.
    reserve = problem.emergency_floor_frac[0]
    assert reserve >= lp_recovery._NORMAL["on_raised"]
    shortfall = reserve * 10.0 - 0.5
    assert problem.block_arbitrage is True
    assert problem.recovery_grid_charge_kwh == pytest.approx(shortfall)
