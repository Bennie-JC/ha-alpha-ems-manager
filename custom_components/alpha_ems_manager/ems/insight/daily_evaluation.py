"""Daily hindsight evaluation record of a closed day (pure, no HA imports).

One small JSON record per local day for the evidence store section
``evaluation``: the realised cost, the hindsight optimum, the plain
self-consumption baseline, the end SoC of each variant and the LP objective,
each carrying its value label. Costs are the negated net return of
``accounting.net_return``, so they are SoC-corrected the same way for every
variant (the hindsight LP is forced to end at least at the realised end SoC and
the stored energy is valued at ``stored_value_eur_kwh``). Regret is realised
cost minus hindsight cost; a regret below ``-tolerance`` is stored as is, with
the flag ``tolerance_exceeded``, never clipped. A figure that cannot be computed
is ``not computed`` with a reason, never 0. No prices are stored.
"""

from __future__ import annotations

import math
from typing import Any

from .missed import MissedReport
from .value_labels import LABEL_DERIVED, LABEL_MODEL, not_computed

SECTION_EVALUATION = "evaluation"
#: A regret below minus this (EUR) is flagged, never clipped.
REGRET_TOLERANCE_EUR = 0.01
BOUND_UPPER = "upper_bound"
BOUND_NEAR = "near_upper_bound"
FLAG_TOLERANCE_EXCEEDED = "tolerance_exceeded"
FLAG_PARTIAL_COVERAGE = "partial_coverage"
#: Hindsight cost above baseline cost beyond tolerance. Not a bug claim: the
#: baseline may end with more stored energy (see ``hindsight_vs_baseline``).
FLAG_HINDSIGHT_WORSE_THAN_BASELINE = "hindsight_worse_than_baseline"

_FIELDS = (
    "realised_cost_eur",
    "hindsight_cost_eur",
    "baseline_cost_eur",
    "regret_eur",
    "lp_objective_eur",
)
_VARIANTS = ("realised", "hindsight", "baseline")


def _num(value: float | None, label: str, reason: str) -> dict[str, Any]:
    if value is None or not math.isfinite(value):
        return not_computed(reason)
    return {"value": round(float(value), 6), "label": label}


def not_computed_record(
    reason: str,
    steps: int | None = None,
    assumptions: dict[str, Any] | None = None,
    coverage_quarters: int | None = None,
    min_coverage_quarters: int | None = None,
) -> dict[str, Any]:
    """A record whose figures are all ``not computed`` for one ``reason``.

    ``assumptions`` is the resolved set of the day, stored even though no figure
    could be computed. ``coverage_quarters`` and ``min_coverage_quarters`` are
    written only when given (an incomplete-inputs day: covered versus needed).
    """
    extra: dict[str, Any] = {"assumptions": dict(assumptions)} if assumptions else {}
    if coverage_quarters is not None:
        extra["coverage_quarters"] = coverage_quarters
    if min_coverage_quarters is not None:
        extra["min_coverage_quarters"] = min_coverage_quarters
    return {
        **extra,
        **{name: not_computed(reason) for name in _FIELDS},
        "end_soc_kwh": {name: not_computed(reason) for name in _VARIANTS},
        "bound_label": None,
        "flags": [],
        "steps": steps,
    }


def build_record(
    report: MissedReport,
    baseline_return_eur: float | None,
    baseline_end_soc_kwh: float | None,
    steps: int,
    same_physics: bool = False,
    tolerance_eur: float = REGRET_TOLERANCE_EUR,
    assumptions: dict[str, Any] | None = None,
    coverage_quarters: int | None = None,
    day_quarters: int | None = None,
) -> dict[str, Any]:
    """The evaluation record of a day from its missed-value report.

    ``coverage_quarters`` (of ``day_quarters``) is stored when given; fewer
    covered quarters than the day has adds the ``partial_coverage`` flag.

    ``baseline_*`` are ``None`` when the baseline could not be simulated.
    ``assumptions`` is the one resolved set (efficiency, wear, sources) of the
    day; it is stored once per record and omitted when not given.

    Sign: ``report.realised_eur`` and ``report.perfect_eur`` are net returns
    (savings + export gain - wear + stored-value change). ``realised_cost_eur``,
    ``hindsight_cost_eur`` and ``baseline_cost_eur`` are their NEGATIVES, so they
    are not cash expenses. A cash figure such as ``cost_without_battery_eur`` is
    another kind of number and is not comparable to them.

    Because of that convention, a cost HIGHER than the baseline cost is a lower
    return: ``hindsight_worse_than_baseline`` is flagged when the hindsight cost
    exceeds the baseline cost by more than ``tolerance_eur`` (never when the
    baseline is missing). ``hindsight_vs_baseline`` holds hindsight minus
    baseline for the cost and for the end SoC (``None`` when either is missing).
    """
    realised = -report.realised_eur
    hindsight = -report.perfect_eur
    regret = realised - hindsight
    flags = [FLAG_TOLERANCE_EXCEEDED] if regret < -tolerance_eur else []
    no_base = "no_baseline"
    baseline = None if baseline_return_eur is None else -baseline_return_eur
    if baseline is not None and hindsight > baseline + tolerance_eur:
        flags.append(FLAG_HINDSIGHT_WORSE_THAN_BASELINE)

    def _gap(a: float | None, b: float | None) -> float | None:
        if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
            return None
        return round(float(a) - float(b), 6)

    extra: dict[str, Any] = {"assumptions": dict(assumptions)} if assumptions else {}
    if coverage_quarters is not None:
        extra["coverage_quarters"] = coverage_quarters
        if day_quarters is not None and coverage_quarters < day_quarters:
            flags.append(FLAG_PARTIAL_COVERAGE)
    return {
        **extra,
        "realised_cost_eur": _num(realised, LABEL_DERIVED, "no_realised"),
        "hindsight_cost_eur": _num(hindsight, LABEL_MODEL, "no_hindsight"),
        "baseline_cost_eur": _num(
            None if baseline_return_eur is None else -baseline_return_eur,
            LABEL_MODEL,
            no_base,
        ),
        "regret_eur": _num(regret, LABEL_MODEL, "no_hindsight"),
        "lp_objective_eur": _num(report.lp_objective_eur, LABEL_MODEL, "no_hindsight"),
        "end_soc_kwh": {
            "realised": _num(report.end_soc_actual_kwh, LABEL_DERIVED, "no_soc"),
            "hindsight": _num(report.end_soc_perfect_kwh, LABEL_MODEL, "no_soc"),
            "baseline": _num(baseline_end_soc_kwh, LABEL_MODEL, no_base),
        },
        "hindsight_vs_baseline": {
            "cost_gap_eur": _gap(hindsight, baseline),
            "end_soc_gap_kwh": _gap(report.end_soc_perfect_kwh, baseline_end_soc_kwh),
        },
        "bound_label": BOUND_UPPER if same_physics else BOUND_NEAR,
        "flags": flags,
        "steps": steps,
    }


def read_record(day_sections: dict[str, Any] | None) -> dict[str, Any] | None:
    """The stored evaluation record of a day (``get_day`` result), or ``None``."""
    record = (day_sections or {}).get(SECTION_EVALUATION)
    return record if isinstance(record, dict) else None
