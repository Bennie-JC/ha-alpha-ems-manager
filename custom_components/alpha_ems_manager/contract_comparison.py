"""Glue between the coordinator's data and the pure contract comparison report.

Read-only: it uses what the integration already holds (the supplier choice, the
user terms, the measured quarter flows of the learning store and the in-memory
market price history). It writes nothing, fetches nothing and logs no user data.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

from .ems.comparison.report import build_report, empty_report
from .ems.comparison.sensitivity import ContractCase
from .ems.tariffs.registry import Component, Profile, Registry, profile_at
from .ems.tariffs.rules import (
    DUTCH_RULES,
    rules_from_registry,
    with_user_tax_reduction,
)
from .ems.tariffs.terms import UserTerms, is_decision_relevant, resolve
from .storage import interval_start_utc

DAYS_PER_YEAR = 365.0


def comparison_inputs(coordinator: Any) -> dict[str, Any] | None:
    """Return the quarters that have a measured import, export and market price.

    The market price comes from the in-memory price history (UTC quarter
    starts), the flows from the learning store's day records. Quarters missing
    any of the three are skipped. The flows are the household's measured grid
    flows and are the same for every contract: no per-contract re-dispatch
    runs here. Returns ``None`` when no quarter qualifies.
    """
    prices = getattr(coordinator, "price_history", None) or {}
    days = getattr(getattr(coordinator, "store", None), "days", None) or {}
    market: list[float] = []
    imports: list[float] = []
    exports: list[float] = []
    years: list[int] = []
    dates: list[date] = []
    used_days = 0
    for day, record in sorted(days.items()):
        before = len(market)
        for idx, (imp, exp) in enumerate(
            zip(record.grid_import, record.grid_export, strict=False)
        ):
            if imp is None or exp is None:
                continue
            price = prices.get(interval_start_utc(day, idx, record.tz))
            if price is None:
                continue
            market.append(price)
            imports.append(imp)
            exports.append(exp)
            years.append(day.year)
            dates.append(day)
        if len(market) > before:
            used_days += 1
    if not market:
        return None
    # Scale the sampled quarters to one year; the simulator prices a year.
    scale = DAYS_PER_YEAR * 96 / len(market)
    return {
        "market": market,
        "years": years,
        "dates": dates,
        "imports": [v * scale for v in imports],
        "exports": [v * scale for v in exports],
        "days": used_days,
    }


def _indicative_profile(
    current: Profile, terms: UserTerms
) -> tuple[Profile, tuple[str, ...], tuple[str, ...]]:
    """Own profile from an unconfirmed version: (profile, unknown, indicative).

    A confirmed component or user override is used as is. An unconfirmed
    component with a value is used only when it is not decision-relevant; a
    component without a value, or a decision-relevant one, is ``unknown``, so
    the caller never prices the own contract with it left out or at 0.
    """
    overrides = dict(terms.overrides_for(current))
    used: list[Component] = []
    unknown: set[str] = set()
    indicative: set[str] = set()
    for comp in current.components:
        if comp.kind in overrides:
            used.append(replace(comp, value=overrides[comp.kind], confirmed=True))
        elif comp.confirmed:
            used.append(comp)
        elif comp.value is None or is_decision_relevant(comp.kind):
            unknown.add(comp.kind)
        else:
            indicative.add(comp.kind)
            used.append(replace(comp, confirmed=True))
    return (
        replace(current, components=tuple(used)),
        tuple(sorted(unknown)),
        tuple(sorted(indicative)),
    )


def _unconfirmed_kinds(profile: Any) -> tuple[str, ...]:
    """Sorted kinds of the components that are not confirmed (flag only)."""
    return tuple(sorted(c.kind for c in profile.components if c.confirmed is False))


def build_comparison(
    coordinator: Any, registry: Registry, local_date: date
) -> dict[str, Any]:
    """Return the report dict, or an empty report with the reason."""
    config = coordinator.config
    supplier, contract = config.supplier_id, config.contract_id
    if not supplier or not contract:
        return empty_report(local_date, "no_supplier_selected")
    try:
        terms = UserTerms.from_dict(
            config.user_terms or {},
            registry=registry,
            supplier_id=supplier,
            contract_id=contract,
            today=local_date,
        )
    except ValueError:
        return empty_report(local_date, "terms_invalid")
    resolution = resolve(registry, terms, supplier, contract, local_date)
    own_profile = resolution.profile
    unconfirmed: tuple[str, ...] | None = None
    if own_profile is None:
        current = profile_at(registry, supplier, contract, local_date)
        if current is None:
            return empty_report(local_date, "own_profile_unavailable")
        own_profile, unknown, unconfirmed = _indicative_profile(current, terms)
        if unknown:
            out = empty_report(local_date, "supplier_profile_unconfirmed")
            out["unknown_kinds"] = list(unknown)
            return out
    try:
        inputs = comparison_inputs(coordinator)
    except (AttributeError, TypeError, ValueError):
        return empty_report(local_date, "invalid_inputs")
    if inputs is None:
        return empty_report(local_date, "no_flow_data")
    imp, exp = inputs["imports"], inputs["exports"]
    own = f"{supplier}/{contract}"
    cases = {own: ContractCase(own_profile, imp, exp)}
    competitors: dict[str, Any] = {}
    for profile in registry.profiles:
        name = f"{profile.supplier_id}/{profile.contract_id}"
        if name == own or not (
            profile.valid_from <= local_date
            and (profile.valid_to is None or local_date < profile.valid_to)
        ):
            continue
        cases[name] = ContractCase(profile, imp, exp)
        competitors[name] = profile
    out = build_report(
        cases,
        own=own,
        local_date=local_date,
        market=inputs["market"],
        years=inputs["years"],
        quarter_dates=inputs["dates"],
        confirmed_conditions=terms.conditions_for(own_profile),
        rule_set=with_user_tax_reduction(
            rules_from_registry(registry, DUTCH_RULES),
            getattr(config, "tax_reduction_eur_year", ""),
            getattr(config, "tax_reduction_from", ""),
        ),
    )
    for row in out.get("contracts", []):
        profile = competitors.get(row.get("contract"))
        if row.get("own") or profile is None:
            continue
        kinds = _unconfirmed_kinds(profile)
        row["unconfirmed_components"] = list(kinds)
        row["indicative"] = bool(kinds)
    out["basis"] = {
        "days": inputs["days"],
        "flows": "measured household grid flows, scaled to one year",
    }
    if unconfirmed is not None:
        out["own_unconfirmed"] = {
            "reason": "supplier_profile_unconfirmed",
            "kinds": list(unconfirmed),
        }
        out["basis"]["note"] = "indicative: supplier terms not confirmed"
    return out
