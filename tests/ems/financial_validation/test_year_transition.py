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
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.assessment import assess_tariffs
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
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
from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution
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
        "assumed"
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
