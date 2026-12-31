"""Output privacy guard for the simulation harness.

``tools/strategy_sim.py`` owns the base allow-list and its helpers. They are
imported, not copied. ``check_output`` there reads a module constant, so this
module has its own walker with the same rules over ``SIM_ALLOWED_KEYS``.
``strategy_sim.ALLOWED_KEYS`` is never modified. Scenarios add keys to the one
``SIM_ALLOWED_KEYS`` set below and nowhere else.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_TOOLS = Path(__file__).resolve().parent.parent
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import strategy_sim  # noqa: E402
from strategy_sim import (  # noqa: E402
    _ENTITY_ID,
    PrivacyError,
    _is_month,
    inside_git_tree,
    sha256_file,
)

__all__ = [
    "SIM_ALLOWED_KEYS",
    "PrivacyError",
    "check_out_path",
    "check_sim_output",
    "inside_git_tree",
    "sha256_file",
]

#: The single allow-list of output keys of the simulation harness.
SIM_ALLOWED_KEYS = strategy_sim.ALLOWED_KEYS | frozenset(
    {
        "schema_version",
        "bundle",
        "bundle_sha256",
        "assumptions",
        "assumptions_sha256",
        "rows",
        "start",
        "end",
        "tariff_regime",
        "wear_eur_per_kwh",
        "efficiency_one_way",
        "reserve_rule",
        "kind",
        "reserve_frac",
        "horizon_h",
        "forecast_source",
        "seed",
        "capacity_kwh",
        "max_charge_kw",
        "max_discharge_kw",
        "min_soc",
        "max_soc",
        "start_soc",
        "warranty_cycles",
        "end_soc_value_eur_kwh",
        "price_known_until_hour",
        "results",
        "imported_kwh",
        "exported_kwh",
        "end_soc_kwh",
        "soc_corrected_net_eur",
        "hours_simulated",
        "noise_sigma",
        "solve_time_limit_s",
        "max_hours",
        "solve_failures",
        "export_basis",
        "balance_basis",
        "hourly_balance",
        "battery_kw",
        "pv_kw",
        "house_kw",
        "net_grid_kw",
        # beta113_vs_beta112 scenario
        "28d",
        "7d",
        "absence",
        "absence_days",
        "absence_flag",
        "absence_ratio",
        "actual_base_kwh",
        "addback_kwh",
        "backtest_baseline",
        "backtest_windows",
        "baseline",
        "baseline_mae_kwh_flagged",
        "baseline_mae_kwh_unflagged",
        "bias_corrected_pct",
        "bias_kwh_per_day",
        "bias_pct",
        "bias_pct_by_6h_block",
        "bias_raw_pct",
        "candidate",
        "champion_as_issued",
        "closed_days",
        "code_commit",
        "comparison",
        "daily_rows",
        "day",
        "day_type",
        "days_in",
        "days_scored",
        "days_with_temperature",
        "evidence_rows",
        "evidence_rows_note",
        "factor",
        "flagged_days",
        "horizon",
        "improvement_kwh",
        "improvement_kwh_per_day",
        "incumbent",
        "intraday_bias_corrected_pct",
        "intraday_under_corrected_pct",
        "intraday_wape_corrected_pct",
        "legacy",
        "lp_base_kwh",
        "lp_kwh",
        "mae_kwh",
        "mae_kwh_by_6h_block",
        "mae_kwh_per_day",
        "margin_mae_kwh",
        "margin_pct",
        "min_scored_quarters",
        "out_of_scope_issues",
        "quarter_metrics",
        "ratio",
        "ratio2",
        "ratio2_bias_corrected_pct",
        "ratio2_factor",
        "ratio2_shadow_kwh",
        "ratio2_under_corrected_pct",
        "ratio2_wape_corrected_pct",
        "ratio_factor",
        # Outlier-robust ratio variant of the flex shadow rows (#4969, 6d88770).
        "robust_bias_corrected_pct",
        "robust_excluded_days",
        "robust_factor",
        "robust_fallback",
        "robust_shadow_kwh",
        "robust_under_corrected_pct",
        "robust_wape_corrected_pct",
        "ratio_shadow_kwh",
        "reason",
        "scope",
        "scored_quarters",
        "shadow_days_sha256",
        "shadow_kwh",
        "shadow_modules",
        "sources",
        "status",
        "target_kwh",
        "under_corrected_pct",
        "variants",
        "wape_corrected_pct",
        "wape_raw_pct",
        "window",
        "winner",
        # beta113_vs_beta112 cost comparison on the re-plan loop
        "addback_handling",
        "cost_comparison",
        "delta_vs_baseline",
        "forecast_sources",
        "replan",
        "settlement",
        # regime_replay scenario
        "alt_eur",
        "alternative_eur",
        "alternatives",
        "action",
        "cash_eur",
        "categories",
        "category",
        "date_shift_days",
        "decision_eur",
        "delta_eur",
        "eur",
        "eur_post_netting_2027",
        # Shadow outlier rule of ``flex_shadow`` day rows: flags, and error pairs
        # in kWh.
        "change_point",
        "outlier",
        "would_adopt",
        "err_24h_with_rule_kwh",
        "err_24h_without_rule_kwh",
        "err_7d_with_rule_kwh",
        "err_7d_without_rule_kwh",
        "explanation",
        "hour",
        "hourly_rows",
        "hours",
        "kwh",
        "loop",
        "market_price_source",
        "markup_basis",
        "netting_2026",
        "period",
        "post_netting_2027",
        "profile",
        "recorded",
        "regime",
        "residual_eur",
        "resolution",
        "sum_categories_eur",
        "total_delta_eur",
    }
)


def check_sim_output(node: Any) -> None:
    """Raise ``PrivacyError`` on a key outside ``SIM_ALLOWED_KEYS`` or an entity id."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in SIM_ALLOWED_KEYS and not _is_month(key):
                raise PrivacyError("output contains a key outside the allow-list")
            check_sim_output(key)
            check_sim_output(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            check_sim_output(item)
    elif isinstance(node, str) and _ENTITY_ID.search(node):
        raise PrivacyError("output contains a string shaped like an entity id")


def check_out_path(path: Path) -> None:
    """Refuse an ``--out`` path inside a git tree."""
    if inside_git_tree(path):
        raise PrivacyError("--out must not be inside a git tree")
