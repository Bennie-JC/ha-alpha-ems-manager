"""Glue between the coordinator's data and the pure contract comparison report.

Read-only: it uses what the integration already holds (the supplier choice, the
user terms and, when the coordinator offers them, the quarter flows). It writes
nothing, fetches nothing and logs no user data.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .ems.comparison.report import build_report, empty_report
from .ems.comparison.sensitivity import ContractCase
from .ems.tariffs.registry import Registry
from .ems.tariffs.terms import UserTerms, resolve


def build_comparison(
    coordinator: Any, registry: Registry, local_date: date
) -> dict[str, Any]:
    """Return the report dict, or an empty report with the reason."""
    config = coordinator.config
    supplier, contract = config.supplier_id, config.contract_id
    if not supplier or not contract:
        return empty_report(local_date, "no_supplier_selected")
    provider = getattr(coordinator, "comparison_inputs", None)
    inputs = provider() if callable(provider) else None
    own = f"{supplier}/{contract}"
    if not inputs or not inputs.get("market") or own not in inputs.get("flows", {}):
        return empty_report(local_date, "no_flow_data")
    try:
        terms = UserTerms.from_dict(config.user_terms or {})
    except ValueError:
        return empty_report(local_date, "terms_invalid")
    resolution = resolve(registry, terms, supplier, contract, local_date)
    if resolution.profile is None:
        return empty_report(local_date, "own_profile_unavailable")
    flows = inputs.get("flows", {})
    cases: dict[str, ContractCase] = {}
    imp, exp = flows[own]
    cases[own] = ContractCase(resolution.profile, imp, exp)
    for profile in registry.profiles:
        name = f"{profile.supplier_id}/{profile.contract_id}"
        if name == own or not (
            profile.valid_from <= local_date
            and (profile.valid_to is None or local_date < profile.valid_to)
        ):
            continue
        imp, exp = flows.get(name, (cases[own].import_kwh, cases[own].export_kwh))
        cases[name] = ContractCase(profile, imp, exp)
    return build_report(
        cases,
        own=own,
        local_date=local_date,
        market=inputs["market"],
        years=inputs["years"],
        confirmed_conditions=terms.confirmed_conditions,
    )
