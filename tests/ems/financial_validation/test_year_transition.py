"""Year transition 2026/2027: per-quarter pricing, missing parts block trading.

A plan window crossing 1 January is priced per quarter. Four named cases, all
with synthetic registries and options (no real installation data):

1. the supplier profile switches per quarter at local midnight;
2. a component with ``status="missing"`` and ``value=None`` is never priced;
3. quarters with an unconfirmed profile or tax make the assessment
   unconfirmed, which ``ems_bridge`` turns into ``block_arbitrage``;
4. the energy tax is the dated value of each year, never 0.

Netting itself is covered by ``tests/ems/test_netting_transition.py``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    assess_tariffs,
    assess_tariffs_by_step,
)
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    floor_feed_in,
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    TariffOptions,
    priced_intervals_checked,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Registry,
    load_registry,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    MISSING,
    RULES_2027,
    RuleSet,
    RuleValue,
    netting_active_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    Resolution,
    UserTerms,
    unconfirmed_kinds,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline
from tests.year_transition_helpers import catalogue_suppliers, complete_registry

AMS = ZoneInfo("Europe/Amsterdam")
SUPPLIER = "synthetic_supplier"
CONTRACT = "synthetic_contract"
VAT = 0.21
ENERGY_TAX_EXCL = 0.10
MARKET = 0.05
MARGIN_2026 = 0.020
MARGIN_2027 = 0.035
SOURCE = {
    "url": "https://example.invalid/terms",
    "retrieved_at": "2026-06-01",
    "doc_date": None,
}


def _component(
    kind: str, value: float | None, *, status: str = "confirmed", unit="eur_per_kwh"
) -> dict:
    confirmed = status == "confirmed"
    comp = {
        "kind": kind,
        "value": value,
        "unit": unit,
        "incl_vat": False,
        "condition": None,
        "confirmed": confirmed,
        "status": status,
    }
    if confirmed:
        comp["source_url"] = "https://example.invalid/terms"
        comp["source_date"] = "2026-06-01"
    return comp


def _profile(valid_from: str, valid_to: str | None, version: int, comps: list) -> dict:
    return {
        "supplier_id": SUPPLIER,
        "contract_id": CONTRACT,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": version,
        "source": SOURCE,
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": comps,
    }


def _registry(comps_2027: list | None = None) -> Registry:
    comps_2026 = [_component("purchase_markup", MARGIN_2026)]
    if comps_2027 is None:
        comps_2027 = [_component("purchase_markup", MARGIN_2027)]
    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-06-01T00:00:00+00:00",
            "profiles": [
                _profile("2026-01-01", "2027-01-01", 1, comps_2026),
                _profile("2027-01-01", None, 2, comps_2027),
            ],
        }
    )


def _quarters(first_local: datetime, count: int) -> list[datetime]:
    """Aware UTC quarter starts from a local (Europe/Amsterdam) wall time."""
    start = first_local.replace(tzinfo=AMS).astimezone(UTC)
    return [start + timedelta(minutes=15 * i) for i in range(count)]


# 23:30 .. 00:15 local: two quarters in 2026, two in 2027.
WINDOW = _quarters(datetime(2026, 12, 31, 23, 30), 4)


def _local_year(start: datetime) -> int:
    return start.astimezone(AMS).year


def _import(margin: float) -> float:
    return (MARKET + margin + ENERGY_TAX_EXCL) * (1.0 + VAT)


def _options(**kw) -> TariffOptions:
    base = {"rules_from": date(2027, 1, 1)}
    base.update(kw)
    return TariffOptions(**base)


def _rules_2027_missing_tax() -> RuleSet:
    return replace(
        DUTCH_RULES,
        years=(
            DUTCH_RULES.years[0],
            replace(
                RULES_2027,
                energy_tax_eur_kwh=RuleValue(None, MISSING, "not published"),
            ),
        ),
    )


def test_case1_profile_switches_per_quarter_at_local_midnight():
    result = supplier_quarter_tariffs(
        [MARKET] * 4,
        WINDOW,
        _registry(),
        SUPPLIER,
        CONTRACT,
        AMS,
        energy_tax_excl=ENERGY_TAX_EXCL,
        vat=VAT,
    )
    assert all(t is not None for t in result)
    prices = [t.import_price for t in result]
    expected = [
        _import(MARGIN_2026 if _local_year(s) == 2026 else MARGIN_2027) for s in WINDOW
    ]
    assert prices == pytest.approx(expected)
    # The first two quarters are 2026, the last two 2027: the switch is at 00:00.
    assert [_local_year(s) for s in WINDOW] == [2026, 2026, 2027, 2027]
    assert prices[1] == pytest.approx(_import(MARGIN_2026))
    assert prices[2] == pytest.approx(_import(MARGIN_2027))
    assert prices[1] != pytest.approx(prices[2])


def test_case2_missing_component_is_flagged_and_never_priced():
    missing = _component("feed_in_markup", None, status="missing")
    registry = _registry(
        [_component("purchase_markup", MARGIN_2027), missing],
    )
    profile = profile_at(registry, SUPPLIER, CONTRACT, date(2027, 1, 1))
    comp = next(c for c in profile.components if c.kind == "feed_in_markup")
    assert comp.status == "missing"
    assert comp.value is None  # never read as 0
    assert not comp.confirmed

    result = supplier_quarter_tariffs(
        [MARKET] * 4,
        WINDOW,
        registry,
        SUPPLIER,
        CONTRACT,
        AMS,
        energy_tax_excl=ENERGY_TAX_EXCL,
        vat=VAT,
    )
    assert [t.unconfirmed_kinds for t in result] == [
        (),
        (),
        ("feed_in_markup",),
        ("feed_in_markup",),
    ]
    assessment = assess_tariffs(
        _options(),
        Resolution(profile, False, ()),
        date(2027, 1, 1),
        starts=WINDOW[2:],
        tz=AMS,
    )
    assert not assessment.confirmed
    assert "unconfirmed_supplier_profile:feed_in_markup" in assessment.reasons
    # The component itself is untouched: no value was derived from it.
    assert comp.value is None


def test_case3_unconfirmed_quarters_block_trading():
    unconfirmed_markup = _component("purchase_markup", MARGIN_2027, status="assumed")
    registry = _registry([unconfirmed_markup])
    options = _options(energy_tax_eur_kwh=0.09)
    profile_2026 = profile_at(registry, SUPPLIER, CONTRACT, date(2026, 12, 31))
    profile_2027 = profile_at(registry, SUPPLIER, CONTRACT, date(2027, 1, 1))

    ok = assess_tariffs(
        options,
        Resolution(profile_2026, False, ()),
        date(2026, 12, 31),
        starts=WINDOW[:2],
        tz=AMS,
        supplier_configured=True,
    )
    assert ok.confirmed, ok.reasons

    blocked = assess_tariffs(
        options,
        Resolution(profile_2027, True, ()),
        date(2026, 12, 31),
        starts=WINDOW,
        tz=AMS,
        supplier_configured=True,
    )
    assert not blocked.confirmed  # ems_bridge: block_arbitrage=not confirmed
    assert "unconfirmed_supplier_profile:purchase_markup" in blocked.reasons

    # No profile at all for a configured supplier blocks as well.
    no_profile = assess_tariffs(
        options,
        Resolution(None, True, ("not confirmed",)),
        date(2026, 12, 31),
        starts=WINDOW,
        tz=AMS,
        supplier_configured=True,
    )
    assert not no_profile.confirmed
    assert "unconfirmed_supplier_profile" in no_profile.reasons


def test_case3_unknown_tax_flags_quarters_and_blocks():
    rules = _rules_2027_missing_tax()
    options = _options()
    fallback = [9.0] * 4
    priced = priced_intervals_checked(
        [MARKET] * 4, WINDOW, options, AMS, fallback, fallback, rules
    )
    assert priced.unconfirmed == (False, False, True, True)
    # An unconfirmed quarter keeps its fallback, it is not priced with tax 0.
    assert priced.imports[2:] == [9.0, 9.0]
    assert priced.imports[:2] != [9.0, 9.0]

    assessment = assess_tariffs(
        options,
        Resolution(None, False, ()),
        date(2026, 12, 31),
        rule_set=rules,
        starts=WINDOW,
        tz=AMS,
    )
    assert not assessment.confirmed
    assert "missing_energy_tax" in assessment.reasons


def test_case4_energy_tax_is_the_dated_value_never_zero():
    options = _options()
    tax_2026 = tax_at(options, date(2026, 12, 31))
    tax_2027 = tax_at(options, date(2027, 1, 1))
    assert tax_2026 is not None and tax_2026 > 0.0
    assert tax_2027 is not None and tax_2027 > 0.0
    assert tax_2026 != tax_2027
    assert tax_2026 == DUTCH_RULES.years[0].energy_tax_eur_kwh.value
    assert tax_2027 == RULES_2027.energy_tax_eur_kwh.value

    # Where no tax is known the answer is None (flagged), never 0.
    rules = _rules_2027_missing_tax()
    assert tax_at(options, date(2026, 12, 31), rules) == tax_2026
    assert tax_at(options, date(2027, 1, 1), rules) is None

    # A user table with dated values wins per year and still switches at 1 Jan.
    table = _options(
        energy_tax_table=((date(2026, 1, 1), 0.11), (date(2027, 1, 1), 0.12))
    )
    assert tax_at(table, date(2026, 12, 31)) == 0.11
    assert tax_at(table, date(2027, 1, 1)) == 0.12


# --- tariff gate state (derived from the same inputs as the runner's builder) ---


def _gate(first_local: datetime, count: int, rules: RuleSet = DUTCH_RULES):
    """Mirror of the snapshot builder's gate derivation, with the real parts."""
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        MIN_CONFIRMED_STEPS,
        assess_tariffs_by_step,
        confirmed_prefix_steps,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.rule_status import (
        tariff_rule_statuses,
    )

    starts = _quarters(first_local, count)
    options = _options()
    resolution = Resolution(None, False, ())
    # A configured supplier with a confirmed profile: only the announced tax is
    # under test here, not the missing supplier (no_supplier_profile).
    from tests.ems.test_tariff_assessment import _comp, _resolution

    confirmed = _resolution(_comp("purchase_markup", True))
    assessment = assess_tariffs(
        options,
        resolution,
        date(2026, 12, 30),
        rule_set=rules,
        starts=starts,
        tz=AMS,
    )
    by_step = assess_tariffs_by_step(
        options,
        [confirmed] * count,
        starts,
        AMS,
        rule_set=rules,
        import_prices=[0.3] * count,
        export_prices=[0.1] * count,
        supplier_configured=True,
    )
    prefix = confirmed_prefix_steps(by_step.blocked)
    window_wide = bool(by_step.global_reasons) or bool(
        set(assessment.reasons) - set(by_step.reasons)
    )
    prefix_ok = not window_wide and prefix >= MIN_CONFIRMED_STEPS
    reasons = tuple(sorted({*assessment.reasons, *by_step.reasons}))
    dates = {s.astimezone(AMS).date() for s in starts}
    return build_tariff_gate(
        starts,
        AMS,
        {d: tariff_rule_statuses(rules, d) for d in dates},
        reasons,
        by_step.blocked,
        not assessment.confirmed and not prefix_ok,
        prefix if prefix_ok else None,
        (assessment.confirmed and by_step.confirmed) or prefix_ok,
        rules,
    )


def _announced_rules() -> RuleSet:
    # Bundled 2027 values are confirmed since #3390: use a synthetic announced set.
    from tests.announced_rules import ANNOUNCED_RULES

    return ANNOUNCED_RULES


def test_gate_confirmed_2027_tax_has_no_missing_energy_tax_reason():
    # #3390 (AC-5): with the bundled confirmed 2027 values a window over the
    # year change and a confirmed supplier profile has no missing_energy_tax.
    gate = _gate(datetime(2026, 12, 31, 12, 0), 48 + 96)
    assert gate.tariff_status == "confirmed"
    assert "missing_energy_tax" not in gate.reasons
    assert gate.safe_behaviour == "none"


def test_gate_announced_tax_without_usable_prefix_blocks_arbitrage():
    # 31-12 12:00 .. 2-1 local: only 48 pre-2027 quarters.
    gate = _gate(datetime(2026, 12, 31, 12, 0), 48 + 96, _announced_rules())
    assert gate.tariff_status == "announced"
    assert gate.regime_start == "netting_2026"
    assert gate.regime_end == "post_netting_2027"
    assert "missing_energy_tax" in gate.reasons
    assert gate.safe_behaviour == "block_arbitrage"
    assert gate.confirmed_steps is None


def test_gate_announced_tax_with_a_day_of_confirmed_quarters_truncates():
    # 30-12 00:00 .. 2-1 local: >= 96 confirmed quarters before 1-1.
    gate = _gate(datetime(2026, 12, 30, 0, 0), 192 + 96, _announced_rules())
    assert gate.tariff_status == "announced"
    assert gate.safe_behaviour == "truncate_horizon"
    assert gate.blocked_steps > 0
    assert gate.confirmed_steps == 192


def test_gate_fully_confirmed_window_is_none_not_truncate():
    gate = _gate(datetime(2026, 12, 30, 0, 0), 96)
    assert gate.tariff_status == "confirmed"
    assert gate.regime_start == gate.regime_end == "netting_2026"
    assert gate.blocked_steps == 0
    assert gate.safe_behaviour == "none"


def test_gate_status_maps_override_and_missing():
    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.rule_status import (
        FieldStatus,
    )

    starts = _quarters(datetime(2026, 12, 30, 0, 0), 4)
    day = date(2026, 12, 30)

    def status(*states, reasons=()):
        fields = {day: tuple(FieldStatus("f", s, None, "") for s in states)}
        return build_tariff_gate(
            starts, AMS, fields, reasons, (False,) * 4, False, None, True
        ).tariff_status

    assert status("override", "confirmed") == "confirmed"
    assert status("override", "missing") == "missing"
    assert status("confirmed", "announced") == "announced"
    assert status("confirmed", reasons=("unconfirmed_supplier_profile:x",)) == (
        "missing"
    )
    assert (
        status(
            "confirmed",
            "announced",
            reasons=("unconfirmed_supplier_profile:purchase_markup",),
        )
        == "missing"
    )
    assert status("confirmed", reasons=("unconfirmed_supplier_profile",)) == "missing"


def test_gate_module_is_pure_and_empty_window_gives_none():
    import ast
    from pathlib import Path

    from custom_components.alpha_ems_manager.ems.tariffs import gate

    tree = ast.parse(Path(gate.__file__).read_text())
    mods = [
        n.module if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    ]
    assert not [m for m in mods if m and m.startswith("homeassistant")]
    assert gate.build_tariff_gate([], AMS, {}, (), (), False, None, True) is None


@pytest.mark.parametrize(
    ("headroom", "expected_netted"),
    [(10.0, 10), (100.0, 24), (0.0, 0)],
)
def test_lp_year_change_values_each_quarter_under_its_own_regime(
    headroom, expected_netted
):
    """48 quarters, midnight after 24: 2026 headroom is not carried into 2027."""
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )
    from tests.ems.lp_scenario_helpers import battery, make_problem, no_battery

    n, midnight = 48, 24
    imp, feed = 0.30, 0.05
    prices = marginal_export_prices(
        [imp] * n,
        [feed] * n,
        [i < midnight for i in range(n)],
        [1.0] * n,
        headroom,
        0.0,
    ).prices
    assert prices == pytest.approx(
        (imp,) * expected_netted + (feed,) * (n - expected_netted)
    )

    # 1 kWh PV per quarter and no load: all of it is exported, battery off.
    sol = no_battery(
        make_problem(
            [imp] * n, list(prices), [0.0] * n, [1.0] * n, battery(), soc0_kwh=4.0
        )
    )
    assert sol.status == "Optimal"
    assert list(sol.export_kwh) == pytest.approx([1.0] * n)
    values = [float(e) * p for e, p in zip(sol.export_kwh, prices, strict=True)]
    assert values == pytest.approx(list(prices))
    assert sum(values[midnight:]) == pytest.approx(feed * (n - midnight))
    assert -sol.objective == pytest.approx(sum(prices))


# --- LP across 31-12/1-1 with the real calculator on every catalogue supplier ---


def _calc_quarter(registry, supplier, contract, start, market):
    """The calculator for one quarter, with the tax and VAT of that quarter's year."""
    tax = tax_at(_options(), start.astimezone(AMS).date())
    assert tax is not None
    (result,) = supplier_quarter_tariffs(
        [market],
        [start],
        registry,
        supplier,
        contract,
        AMS,
        energy_tax_excl=tax,
        vat=VAT,
    )
    assert result is not None, f"{supplier}/{contract}: no profile on {start}"
    return result


@pytest.mark.parametrize(("supplier", "contract"), catalogue_suppliers())
def test_lp_year_change_uses_calculator_prices_of_each_quarters_year(
    bundled_registry, supplier, contract
):
    """24 quarters in 2026 and 24 in 2027, priced per quarter, one LP solve."""
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )
    from tests.ems.lp_scenario_helpers import battery, make_problem, no_battery

    starts = _quarters(datetime(2026, 12, 31, 18, 0), 48)
    years = [_local_year(s) for s in starts]
    assert years == [2026] * 24 + [2027] * 24
    market = [0.04 + 0.01 * (i % 5) for i in range(48)]
    bundled_registry = complete_registry(bundled_registry)
    expected = [
        _calc_quarter(bundled_registry, supplier, contract, s, m)
        for s, m in zip(starts, market, strict=True)
    ]
    netted = [netting_active_at(s.astimezone(AMS).date(), DUTCH_RULES) for s in starts]
    assert netted == [True] * 24 + [False] * 24

    imp = [t.import_price for t in expected]
    feed = [t.net_feed_in for t in expected]
    exp = marginal_export_prices(imp, feed, netted, [1.0] * 48, 100.0, 0.0).prices

    # Netted 2026 quarters export at the import price, 2027 at the feed-in price.
    assert list(exp[:24]) == pytest.approx(imp[:24])
    assert list(exp[24:]) == pytest.approx(feed[24:])
    # No 2026 price in a 2027 quarter: the same market price under the 2026
    # tax would price the import differently.
    for s, m, t in zip(starts[24:], market[24:], expected[24:], strict=True):
        stale = _calc_quarter(
            bundled_registry, supplier, contract, s - timedelta(days=1), m
        )
        assert t.import_price != pytest.approx(stale.import_price)

    sol = no_battery(
        make_problem(imp, list(exp), [0.0] * 48, [1.0] * 48, battery(), soc0_kwh=4.0)
    )
    assert sol.status == "Optimal"
    assert list(sol.export_kwh) == pytest.approx([1.0] * 48)
    assert -sol.objective == pytest.approx(sum(exp))


# --- Real catalogue and real statutory rules across the switch (Frank dynamic) ---

FRANK = ("frank-energie", "dynamic")
# 22:30 and 22:45 UTC are 23:30 and 23:45 local on 31-12 (2026); 23:00 and
# 23:15 UTC are 00:00 and 00:15 local on 1-1 (2027).
SWITCH = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
BOUNDARY_STARTS = [SWITCH + timedelta(minutes=15 * i) for i in (-2, -1, 0, 1)]
BOUNDARY_MARKET = 0.10


def _confirm(profile, kinds):
    return ProfileConfirmation(
        profile.version,
        profile.valid_from,
        frozenset(kinds),
        frozenset(),
    )


def _boundary_terms(registry, kinds_2026, kinds_2027) -> UserTerms:
    p26 = profile_at(registry, *FRANK, date(2026, 12, 31))
    p27 = profile_at(registry, *FRANK, date(2027, 1, 1))
    return UserTerms(
        confirmations=(_confirm(p26, kinds_2026), _confirm(p27, kinds_2027))
    )


def _boundary_resolutions(registry, terms):
    timeline = ProfileTimeline.build(registry, terms, *FRANK, AMS)
    return timeline.resolutions(BOUNDARY_STARTS)


def _applied_registry(registry, resolutions) -> Registry:
    """The bundled registry with each side's profile as the terms apply it."""
    by_year = {r.profile.valid_from.year: r.profile for r in resolutions}
    return replace(
        registry,
        profiles=tuple(
            by_year.get(p.valid_from.year, p)
            if (p.supplier_id, p.contract_id) == FRANK
            else p
            for p in registry.profiles
        ),
    )


def _boundary_gate(resolutions):
    """Per-step gate with the real rules: no ``energy_tax_table`` override."""
    opts = TariffOptions(rules_from=date(2026, 1, 1))
    assert opts.energy_tax_table == ()
    return assess_tariffs_by_step(
        opts, resolutions, BOUNDARY_STARTS, AMS, supplier_configured=True
    )


def _boundary_taxes():
    tax_2026 = tax_at(TariffOptions(rules_from=date(2026, 1, 1)), date(2026, 12, 31))
    tax_2027 = tax_at(TariffOptions(rules_from=date(2026, 1, 1)), date(2027, 1, 1))
    # The values come from the statutory rules, not from this test.
    assert tax_2026 == DUTCH_RULES.years[0].energy_tax_eur_kwh.value
    assert tax_2027 == RULES_2027.energy_tax_eur_kwh.value
    assert tax_2026 != tax_2027
    return tax_2026, tax_2027


def _boundary_quarters(registry):
    return [
        _calc_quarter(registry, *FRANK, s, BOUNDARY_MARKET) for s in BOUNDARY_STARTS
    ]


def test_boundary_quarters_use_the_tax_of_their_local_year(bundled_registry):
    """AC-1: 22:45 UTC is taxed as 2026, 23:00 UTC as 2027, real rules."""
    tax_2026, tax_2027 = _boundary_taxes()
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = _boundary_resolutions(bundled_registry, terms)
    reg = _applied_registry(bundled_registry, res)
    q = _boundary_quarters(reg)
    assert [_local_year(s) for s in BOUNDARY_STARTS] == [2026, 2026, 2027, 2027]
    pm = next(
        c
        for c in profile_at(reg, *FRANK, date(2026, 12, 31)).components
        if c.kind == "purchase_markup"
    )
    # The catalogue markup is VAT-inclusive: divide it out before the VAT step.
    assert pm.incl_vat is True
    markup_excl = pm.value / (1 + VAT)
    for t, tax in zip(q, (tax_2026, tax_2026, tax_2027, tax_2027), strict=True):
        assert t.import_price == pytest.approx(
            (BOUNDARY_MARKET + markup_excl + tax) * (1 + VAT)
        )


def test_boundary_import_prices_differ_by_the_tax_change_times_vat(bundled_registry):
    """AC-2: same purchase_markup on both sides, so only the tax moves the price."""
    tax_2026, tax_2027 = _boundary_taxes()
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = _boundary_resolutions(bundled_registry, terms)
    p26, p27 = res[1].profile, res[2].profile
    assert (p26.valid_from.year, p27.valid_from.year) == (2026, 2027)
    # Precondition: nothing decision-relevant is left unconfirmed on either side.
    assert unconfirmed_kinds(p26, decision_relevant=True) == ()
    assert unconfirmed_kinds(p27, decision_relevant=True) == ()
    pm = {
        y: next(c for c in p.components if c.kind == "purchase_markup")
        for y, p in ((2026, p26), (2027, p27))
    }
    assert pm[2026].value == pm[2027].value == 0.01815
    assert pm[2026].incl_vat == pm[2027].incl_vat

    q = _boundary_quarters(_applied_registry(bundled_registry, res))
    assert q[1].import_price == pytest.approx(q[0].import_price)
    assert q[3].import_price == pytest.approx(q[2].import_price)
    delta = q[2].import_price - q[1].import_price
    assert delta == pytest.approx((tax_2027 - tax_2026) * (1 + VAT))
    # A stale 2026 tax on the 2027 quarter would give a zero difference (AC-6).
    stale = _calc_quarter(
        _applied_registry(bundled_registry, res),
        *FRANK,
        BOUNDARY_STARTS[1],
        BOUNDARY_MARKET,
    )
    assert q[2].import_price != pytest.approx(stale.import_price)


def test_boundary_stale_2026_tax_on_2027_quarters_is_caught(bundled_registry):
    """AC-6: the AC-2 relation fails when the 2027 quarters keep the 2026 tax."""
    tax_2026, tax_2027 = _boundary_taxes()
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = _boundary_resolutions(bundled_registry, terms)
    reg = _applied_registry(bundled_registry, res)
    stale = [
        supplier_quarter_tariffs(
            [BOUNDARY_MARKET],
            [s],
            reg,
            *FRANK,
            AMS,
            energy_tax_excl=tax_2026,
            vat=VAT,
        )[0]
        for s in BOUNDARY_STARTS
    ]
    delta = stale[2].import_price - stale[1].import_price
    assert delta != pytest.approx((tax_2027 - tax_2026) * (1 + VAT))
    assert delta == pytest.approx(0.0)


def test_boundary_feed_in_and_fixed_monthly_per_side(bundled_registry):
    """AC-3 and AC-4 with the confirmed-terms scenario."""
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = _boundary_resolutions(bundled_registry, terms)
    q = _boundary_quarters(_applied_registry(bundled_registry, res))
    p26, p27 = res[1].profile, res[2].profile

    fim_26 = next(c for c in p26.components if c.kind == "feed_in_markup")
    assert fim_26.confirmed and fim_26.value == 0.01815
    # 2026: market price plus the confirmed feed_in_markup (no bonus: its
    # condition is not confirmed).
    assert q[1].net_feed_in == pytest.approx(BOUNDARY_MARKET + 0.01815)
    # 2027: feed_in_markup 0.5 is a statutory floor, a fraction of the market
    # price; with no fee the net price is max(market, 0.5 * market) = market.
    # Since #3569 a confirmed 0.01815 per-kWh markup sits next to the floor.
    fim_27 = next(
        c
        for c in p27.components
        if c.kind == "feed_in_markup" and c.unit == "fraction_of_supply_tariff"
    )
    assert fim_27.confirmed and fim_27.value == 0.5
    assert q[2].net_feed_in == pytest.approx(
        floor_feed_in(BOUNDARY_MARKET + 0.01815, BOUNDARY_MARKET, 0.5)
    )
    assert q[2].net_feed_in == pytest.approx(BOUNDARY_MARKET + 0.01815)
    # Both sides now equal market + 0.01815 here; the 2027 side adds the floor.
    # At a negative market price the floor does not apply; the markup adds.
    (neg,) = supplier_quarter_tariffs(
        [-0.04],
        [BOUNDARY_STARTS[2]],
        _applied_registry(bundled_registry, res),
        *FRANK,
        AMS,
        energy_tax_excl=_boundary_taxes()[1],
        vat=VAT,
    )
    assert neg.net_feed_in == pytest.approx(floor_feed_in(-0.04 + 0.01815, -0.04, 0.5))
    assert neg.net_feed_in == pytest.approx(-0.04 + 0.01815)

    # fixed_monthly: unconfirmed in 2026 (never a confirmed 0), confirmed 7.25
    # in 2027; it never blocks the gate.
    for t in q[:2]:
        assert t.fixed_monthly_eur == 0
        assert "fixed_monthly" in t.unconfirmed_kinds
    for t in q[2:]:
        assert t.fixed_monthly_eur == pytest.approx(7.25)
        assert "fixed_monthly" not in t.unconfirmed_kinds
    gate = _boundary_gate(res)
    assert gate.blocked == (False,) * 4
    assert gate.global_reasons == ()


def test_boundary_without_user_terms_blocks_only_the_2026_side(bundled_registry):
    """AC-5: 2027 stands on the catalogue; 2026 needs both markups confirmed."""
    res = _boundary_resolutions(bundled_registry, UserTerms())
    # The 2026 side is not confirmed: it falls back to the catalogue-confirmed
    # 2027 profile for pricing, but ``pending`` is the profile of its own date.
    assert [r.pending.valid_from.year for r in res[:2]] + [
        r.profile.valid_from.year for r in res[2:]
    ] == [2026, 2026, 2027, 2027]
    assert [r.blocks_gate for r in res] == [True, True, False, False]
    assert unconfirmed_kinds(res[2].profile, decision_relevant=True) == ()
    assert unconfirmed_kinds(res[1].pending, decision_relevant=True) == (
        "feed_in_markup",
        "purchase_markup",
    )
    gate = _boundary_gate(res)
    assert gate.blocked == (True, True, False, False)
    for reasons in gate.step_reasons[:2]:
        assert {
            "unconfirmed_supplier_profile:purchase_markup",
            "unconfirmed_supplier_profile:feed_in_markup",
        } <= set(reasons)
    assert gate.step_reasons[2:] == ((), ())


# --- LP over midnight 22:00-02:00 local with the real catalogue and rules ---

LP_STARTS = _quarters(datetime(2026, 12, 31, 22, 0), 16)
# A clear spread: cheap before the boundary, expensive after it.
LP_MARKET = [0.02] * 8 + [0.30] * 8


def _lp_blocked_gate(resolutions):
    opts = TariffOptions(rules_from=date(2026, 1, 1))
    return assess_tariffs_by_step(
        opts, resolutions, LP_STARTS, AMS, supplier_configured=True
    )


def _lp_quarters(registry, starts):
    """Calculator result per quarter, each with its own profile and tax year."""
    return [
        _calc_quarter(registry, *FRANK, s, m)
        for s, m in zip(starts, LP_MARKET, strict=True)
    ]


def _lp_prices(quarters):
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )

    imp = [t.import_price for t in quarters]
    feed = [t.net_feed_in for t in quarters]
    netted = [
        netting_active_at(s.astimezone(AMS).date(), DUTCH_RULES) for s in LP_STARTS
    ]
    exp = marginal_export_prices(imp, feed, netted, [0.0] * 16, 100.0, 0.0).prices
    return imp, list(exp)


def _assert_lp_prices(imp, exp, expected_quarters):
    exp_imp, exp_exp = _lp_prices(expected_quarters)
    assert imp == pytest.approx(exp_imp)
    assert exp == pytest.approx(exp_exp)


def _lp_solve(imp, exp):
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
    from tests.ems.lp_scenario_helpers import battery, make_problem

    bat = battery()
    problem = make_problem(imp, exp, [0.1] * 16, [0.0] * 16, bat, soc0_kwh=4.0)
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return bat, sol


def test_lp_over_midnight_priced_per_quarter_without_jump(bundled_registry):
    """AC-1/2/3: both profiles confirmed, 16 quarters, no blocked step."""
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    timeline = ProfileTimeline.build(bundled_registry, terms, *FRANK, AMS)
    res = timeline.resolutions(LP_STARTS)
    gate = _lp_blocked_gate(res)
    assert gate.blocked == (False,) * 16
    assert [_local_year(s) for s in LP_STARTS] == [2026] * 8 + [2027] * 8
    assert [s.astimezone(AMS).hour for s in LP_STARTS[::4]] == [22, 23, 0, 1]

    reg = _applied_registry(bundled_registry, res)
    quarters = _lp_quarters(reg, LP_STARTS)
    imp, exp = _lp_prices(quarters)
    # The 2027 export price differs from 2026 (tax change, 50 % floor).
    assert exp[8] != pytest.approx(exp[7])
    _assert_lp_prices(imp, exp, quarters)

    bat, sol = _lp_solve(imp, exp)
    soc = [4.0, *map(float, sol.soc_kwh[-16:])]
    assert len(soc) == 17
    # The plan reacts to the price step: it is not idle.
    assert (
        max(map(float, sol.charge_ac_kwh)) > 1e-6
        or max(map(float, sol.discharge_ac_kwh)) > 1e-6
        or max(map(float, sol.export_kwh)) > 1e-6
    )
    # Power limits are AC; the SoC moves by the DC energy (band efficiency 0.95).
    eff = bat.bands[0].eta_charge
    limit = (
        max(bat.max_charge_kw / eff, bat.max_discharge_kw / bat.bands[0].eta_discharge)
        * 0.25
    )
    assert abs(soc[9] - soc[8]) <= limit + 1e-6
    assert all(abs(b - a) <= limit + 1e-6 for a, b in pairwise(soc))


def test_lp_over_midnight_mutated_2027_tariffs_fail_the_price_assertion(
    bundled_registry,
):
    """AC-5: 2026 tariffs on the 2027 quarters are caught by the shared helper."""
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = ProfileTimeline.build(bundled_registry, terms, *FRANK, AMS).resolutions(
        LP_STARTS
    )
    quarters = _lp_quarters(_applied_registry(bundled_registry, res), LP_STARTS)
    # Same market prices, but the 2027 quarters priced as the day before.
    stale = [
        _calc_quarter(
            _applied_registry(bundled_registry, res),
            *FRANK,
            s - timedelta(days=1),
            m,
        )
        for s, m in zip(LP_STARTS[8:], LP_MARKET[8:], strict=True)
    ]
    mutated = quarters[:8] + stale
    imp, exp = _lp_prices(mutated)
    with pytest.raises(AssertionError):
        _assert_lp_prices(imp, exp, quarters)


def test_lp_over_midnight_without_user_terms_blocks_only_the_2026_steps(
    bundled_registry,
):
    """AC-4: no user terms. Registry state, as pinned by the boundary test above.

    Frank 2026 purchase_markup and feed_in_markup are unconfirmed, so the 2026
    steps are blocked. The 2027 profile is catalogue-confirmed (D-0436: never
    downgraded), so its steps are not blocked. The proposal expected the 2027
    side blocked too; that premise no longer holds on this branch.
    """
    res = ProfileTimeline.build(bundled_registry, UserTerms(), *FRANK, AMS).resolutions(
        LP_STARTS
    )
    gate = _lp_blocked_gate(res)
    assert gate.blocked == (True,) * 8 + (False,) * 8
    for reasons in gate.step_reasons[:8]:
        assert {
            "unconfirmed_supplier_profile:purchase_markup",
            "unconfirmed_supplier_profile:feed_in_markup",
        } <= set(reasons)
    assert gate.step_reasons[8:] == ((),) * 8


# --- device load over the netting end (31-12 to 1-1) ---

DEVICE_STEPS = 24
# Surplus PV: two quarters before and four after midnight local (steps 8+ are 2027).
DEVICE_PV_STEPS = (2, 3, 12, 13, 14, 15)
DEVICE_DRAW_STEP = 20


def test_boiler_load_over_midnight_is_priced_on_feed_in_from_2027(bundled_registry):
    """A boiler heats from PV surplus after 1-1 only: no netting means feed-in.

    Real registry (D-0436 state) and the real bridge call site. Before the
    year change the surplus sells at the import price (netting), so the boiler
    gains nothing from it. From 2027 the surplus sells at the low feed-in
    price, so heating from it beats buying: the plan moves the boiler there.
    """
    from custom_components.alpha_ems_manager import ems_bridge as bridge
    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
    from custom_components.alpha_ems_manager.ems.optimizer.model import (
        build_and_solve,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals

    n = DEVICE_STEPS
    starts = _quarters(datetime(2026, 12, 31, 22, 0), n)
    terms = _boundary_terms(
        bundled_registry, {"purchase_markup", "feed_in_markup"}, {"purchase_markup"}
    )
    res = ProfileTimeline.build(bundled_registry, terms, *FRANK, AMS).resolutions(
        starts
    )
    registry = _applied_registry(bundled_registry, res)
    market = [0.10] * n
    quarters = [
        _calc_quarter(registry, *FRANK, s, m)
        for s, m in zip(starts, market, strict=True)
    ]
    imports = tuple(q.import_price for q in quarters)
    feed_in = tuple(q.net_feed_in for q in quarters)
    flags = tuple(
        netting_active_at(s.astimezone(AMS).date(), DUTCH_RULES) for s in starts
    )
    assert flags == (True,) * 8 + (False,) * (n - 8)
    # Feed-in is far below the import price, so netting vs not netting matters.
    assert all(f < i - 0.05 for f, i in zip(feed_in[8:], imports[8:], strict=True))

    pv = [0.6 if k in DEVICE_PV_STEPS else 0.0 for k in range(n)]
    draw = [1.5 if k == DEVICE_DRAW_STEP else 0.0 for k in range(n)]

    def series(values):
        p = tuple(values)
        return ForecastSeries(starts[0], starts[0], 15, p, p, p)

    boiler = bridge.BoilerInputs(
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=46.0,
        loss_per_step=0.002,
        t_amb_c=(18.0,) * n,
        draw_kwh_th=tuple(draw),
        legionella_min_c=60.0,
        legionella_by_step=None,
    )
    snap = bridge.BridgeSnapshot(
        now=starts[0],
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=starts[0],
        import_prices=imports,
        export_prices=feed_in,
        market_prices=tuple(market),
        load_forecast=series([0.1] * n),
        pv_forecast=series(pv),
        netting_quarters=flags,
        feed_in_prices=feed_in,
        year_totals=YearTotals(5000.0, 0.0, "statistics", False),
        horizon_steps=n,
        boiler=boiler,
    )
    built = bridge.build_problem_inputs(snap)
    assert built.reason == "ok" and built.inputs is not None
    problem = built.inputs.problem
    assert problem.steps == n and len(problem.loads) == 1  # a device load, not only PV

    # (a) 2026 quarters net at the import price; 2027 quarters are on feed-in.
    assert list(problem.export_price[:8]) == pytest.approx(list(imports[:8]), abs=1e-3)
    assert list(problem.export_price[8:]) == pytest.approx(list(feed_in[8:]))
    assert all(
        e < i - 0.05
        for e, i in zip(problem.export_price[8:], problem.import_price[8:], strict=True)
    )

    # (b) The boiler heats from the 2027 PV surplus, not at the 2026 quarters.
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    kw = [float(x) for x in raw.load_values["boiler_buffer"][:n]]
    total = sum(kw)
    assert total > 0.5
    surplus_2027 = sum(kw[k] for k in DEVICE_PV_STEPS if k >= 8)
    assert surplus_2027 >= 0.9 * total
    assert sum(kw[:8]) < 0.05 * total
