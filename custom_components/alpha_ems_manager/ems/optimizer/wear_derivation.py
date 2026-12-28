"""Wear cost per DC kWh derived from what the battery cost (pure).

``derived = (investment - subsidy) * (1 - residual) / (cycles * capacity_kwh *
2)``, in EUR per kWh of throughput (charge and discharge each counted); defaults
11000 EUR, 10000 rated cycles, no residual. The resolution carries it on the
discharge leg as ``eur_per_dc_kwh`` (= 2 x throughput), the one carrier. There is no
efficiency or depth factor. Wear is charged once per cycle, on the discharge leg
only: the LP puts
it on the discharge columns and the grid-charge hurdle already subtracts the
share the later discharge carries, so no charge-leg or house-leg term exists.

:func:`resolve_wear_dc` is the one resolver every reader calls. Sources:

* ``derived``: the formula above times the calendar marginal factor and
  the capacity-trend raise;
* ``fallback``: :data:`FALLBACK_WEAR_EUR_PER_DC_KWH`, only when no net
  investment is known or the capacity is not positive;
* ``floor``: the stored ``battery_throughput_cost_eur_per_kwh`` (legacy
  meaning, EUR per AC kWh in both directions), converted to the DC basis, when
  it is above the derived or fallback value. The stored option is only a
  floor: ``value = max(derived, floor)``. A stored 0.0, negative, non-numeric
  or bool value is inert.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, NamedTuple

from ...const import (
    CALENDAR_LIFE_YEARS_SOURCE,
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    CONF_BATTERY_WEAR_BASIS,
    CONF_CALENDAR_LIFE_YEARS,
    CONF_MARGINAL_WEAR_FLOOR,
    DEFAULT_BATTERY_EXPECTED_LIFE_CYCLES,
    DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT,
    DEFAULT_BATTERY_WEAR_BASIS,
    DEFAULT_CALENDAR_LIFE_YEARS,
    DEFAULT_MARGINAL_WEAR_FLOOR,
    FALLBACK_WEAR_EUR_PER_DC_KWH,
    MARGINAL_FADE_SHARE_DEFAULT,
    MARGINAL_THROUGHPUT_KNEE_SHARE,
    MARGINAL_WEAR_FLOOR_SOURCE,
    MAX_BATTERY_EXPECTED_LIFE_CYCLES,
    MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
    MAX_CALENDAR_LIFE_YEARS,
    MAX_MARGINAL_WEAR_FLOOR,
    MIN_BATTERY_EXPECTED_LIFE_CYCLES,
    MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
    MIN_CALENDAR_LIFE_YEARS,
    MIN_MARGINAL_WEAR_FLOOR,
    WARRANTY_SOURCE_USER_OPTION,
    WARRANTY_STATUS_ASSUMPTION,
    WARRANTY_TERMS,
    WEAR_BASES,
    WEAR_BASIS_CURRENT,
    WEAR_BASIS_MARGINAL,
    WEAR_BASIS_THROUGHPUT_BOUND,
    WEAR_SOURCE_DERIVED,
    WEAR_SOURCE_FALLBACK,
    WEAR_SOURCE_FLOOR,
    resolve_battery_investment,
)
from ..forecast.battery_learn import CAPACITY_FRAC_RANGE
from .margins import wear_dc_from_ac_option
from .wear_model import combined_factor

#: Marginal-wear model (modelling judgement, not tuned to favour night charging):
#: the multiplier g applied to the average derived wear is justified only by the
#: learned usage ratio (history) and the configured warranty terms. The end of
#: warranty capacity is physical and informational; it never feeds the euro value.
MARGINAL_FACTOR_FLOOR = 0.4  # calendar ageing and residual value always apply
MARGINAL_FACTOR_CAP = 2.0


def marginal_wear_factor(ratio: Any) -> float:
    """Multiplier g on the average wear for a usage ratio (pure, total).

    Convex rise ``floor + (1 - floor) * r**2`` on 0..1 (exactly 1.0 at 1.0),
    linear rise above 1, capped at ``MARGINAL_FACTOR_CAP``. Non-finite,
    negative or non-numeric input returns 1.0 (the plain average).
    """
    r = _number(ratio)
    if r is None or r < 0:
        return 1.0
    if r <= 1.0:
        return MARGINAL_FACTOR_FLOOR + (1.0 - MARGINAL_FACTOR_FLOOR) * r * r
    return min(MARGINAL_FACTOR_CAP, 1.0 + (r - 1.0))


def _raw_marginal_ratio(
    cpy_est: Any, expected_life_cycles: Any, calendar_life_years: Any
) -> float | None:
    """``cpy / (cycles / years)``; None for unusable input."""
    cpy = _number(cpy_est)
    cycles = _number(expected_life_cycles)
    years = _number(calendar_life_years)
    if cpy is None or cpy < 0 or cycles is None or cycles <= 0:
        return None
    if years is None or years <= 0:
        return None
    return cpy / (cycles / years)


def calendar_marginal_factor(
    cpy_est: Any,
    expected_life_cycles: Any,
    calendar_life_years: Any,
    floor: Any,
) -> float:
    """Marginal wear factor of a calendar-limited battery (pure, total).

    ``clamp(cpy_est / (expected_life_cycles / calendar_life_years), floor, 1)``:
    below the cycles per year the calendar allows, an extra cycle costs less
    than the average. Unusable input returns 1.0 (the plain average).
    """
    ratio = _raw_marginal_ratio(cpy_est, expected_life_cycles, calendar_life_years)
    low = _number(floor)
    if ratio is None or low is None:
        return 1.0
    low = min(1.0, max(0.0, low))
    return min(1.0, max(low, ratio))


def marginal_factor_binding(
    cpy_est: Any,
    expected_life_cycles: Any,
    calendar_life_years: Any,
    floor: Any,
) -> str | None:
    """Which limit sets the marginal factor: ``floor``, ``cycles`` or ``calendar``.

    ``floor`` when the raw ratio is at or below the floor, ``cycles`` when it is
    1 or more, else ``calendar``. None for unusable input (the factor is 1.0).
    """
    ratio = _raw_marginal_ratio(cpy_est, expected_life_cycles, calendar_life_years)
    low = _number(floor)
    if ratio is None or low is None:
        return None
    low = min(1.0, max(0.0, low))
    if ratio <= low:
        return "floor"
    if ratio >= 1.0:
        return "cycles"
    return "calendar"


#: Diagnostic only: counted days from which the cycles-per-year blend equals
#: the measured value (it no longer gates the factor). Mirrors
#: ``wear_exposure.CPY_PRIOR_DAYS`` (equality pinned by a test; importing it
#: here would create an import cycle).
CALENDAR_MIN_EVIDENCE_DAYS = 14

#: Cycles per year used when the estimate is unknown (None, NaN or negative):
#: one cycle per day. Mirrors ``365 * wear_exposure.CPY_PRIOR_CYCLES_PER_DAY``
#: (equality pinned by a test; importing it here would create an import cycle).
UNKNOWN_CPY_PRIOR_CYCLES_PER_YEAR = 365.0

CAPACITY_SOURCE_SYSTEM = "system"
CAPACITY_SOURCE_OPTION = "option"


class WearResolution(NamedTuple):
    """The wear in EUR per DC kWh discharged, where it came from and its inputs."""

    eur_per_dc_kwh: float
    source: str
    inputs: dict[str, Any]

    @property
    def eur_per_kwh_throughput(self) -> float:
        """The same wear per kWh of throughput (charge and discharge each count).

        ``eur_per_dc_kwh`` is the discharge-leg carrier: one discharged kWh
        carries the charge leg and the discharge leg of its cycle, so it is
        exactly twice this value. Wear is charged once, on the discharge leg.
        """
        return self.eur_per_dc_kwh / 2.0


def derive_wear_eur_per_kwh_throughput(
    investment: float,
    subsidy: float,
    residual_percent: float,
    rated_cycles: float,
    capacity_kwh: float,
) -> float:
    """EUR per kWh of throughput (charge and discharge each counted).

    ``net x (1 - residual) / (cycles x capacity x 2)``: one cycle moves the
    capacity in and out, so the life holds ``2 x cycles x capacity`` kWh.
    """
    return (
        derive_wear_eur_per_dc_kwh(
            investment, subsidy, residual_percent, rated_cycles, capacity_kwh
        )
        / 2.0
    )


def derive_wear_eur_per_dc_kwh(
    investment: float,
    subsidy: float,
    residual_percent: float,
    warranty_cycles: float,
    capacity_kwh: float,
) -> float:
    """EUR per DC kWh discharged over the rated life of the pack.

    This is the discharge-leg carrier, twice the per-throughput value: the one
    discharged kWh carries the wear of its charge leg too.
    """
    if not warranty_cycles > 0:
        raise ValueError("warranty_cycles must be > 0")
    if not capacity_kwh > 0:
        raise ValueError("capacity_kwh must be > 0")
    if not 0 <= residual_percent <= 100:
        raise ValueError("residual_percent must lie in 0..100")
    net = max(0.0, investment - subsidy)
    return net * (1.0 - residual_percent / 100.0) / (warranty_cycles * capacity_kwh)


def _bound_or_fallback(
    net_investment: Any, residual: Any, capacity: Any, warranty_cycles: Any
) -> float | None:
    """The throughput-bound wear, or None when an input is unusable."""
    net, res = _number(net_investment), _number(residual)
    cap, cycles = _number(capacity), _number(warranty_cycles)
    if (
        net is None
        or net < 0
        or res is None
        or not 0 <= res <= 100
        or cap is None
        or cap <= 0
        or cycles is None
        or cycles <= 0
    ):
        return None
    return derive_wear_eur_per_dc_kwh(net, 0.0, res, cycles, cap)


def throughput_bound_wear_eur_per_dc_kwh(
    net_investment: Any,
    residual: Any,
    capacity: Any,
    warranty_cycles: Any = None,
) -> float:
    """Wear per DC kWh when the warranty throughput is fully used (pure, total).

    ``net x (1 - residual) / (warranty_cycles x capacity)``, the average of
    :func:`derive_wear_eur_per_dc_kwh` without subsidy; ``residual`` in percent.
    ``warranty_cycles`` defaults to the sourced guaranteed throughput. Unusable
    input returns :data:`FALLBACK_WEAR_EUR_PER_DC_KWH`, never raises.
    """
    if warranty_cycles is None:
        warranty_cycles = WARRANTY_TERMS["guaranteed_throughput_cycles"]["value"]
    bound = _bound_or_fallback(net_investment, residual, capacity, warranty_cycles)
    return FALLBACK_WEAR_EUR_PER_DC_KWH if bound is None else bound


def marginal_throughput_wear_eur_per_dc_kwh(
    expected_cycles_over_warranty: Any,
    net_investment: Any,
    residual: Any,
    capacity: Any,
    warranty_cycles: Any = None,
) -> float:
    """Marginal wear per DC kWh for the expected throughput (pure, total).

    With ``x = expected / warranty_cycles`` and ``bound`` the throughput-bound
    wear: ``x <= knee`` gives ``fade_share x bound``; between the knee and 1 a
    linear rise to ``bound``; ``x >= 1`` gives ``bound``. Non-decreasing in x.
    Unusable expected cycles (None, NaN, negative) count as 0 cycles; unusable
    cost inputs return :data:`FALLBACK_WEAR_EUR_PER_DC_KWH`. Never raises.
    """
    if warranty_cycles is None:
        warranty_cycles = WARRANTY_TERMS["guaranteed_throughput_cycles"]["value"]
    bound = _bound_or_fallback(net_investment, residual, capacity, warranty_cycles)
    if bound is None:
        return FALLBACK_WEAR_EUR_PER_DC_KWH
    expected = _number(expected_cycles_over_warranty)
    if expected is None or expected < 0:
        expected = 0.0
    x = expected / float(warranty_cycles)
    fade, knee = MARGINAL_FADE_SHARE_DEFAULT, MARGINAL_THROUGHPUT_KNEE_SHARE
    if x <= knee:
        return fade * bound
    if x >= 1.0:
        return bound
    return bound * (fade + (1.0 - fade) * (x - knee) / (1.0 - knee))


class WarrantyTerm(NamedTuple):
    """One warranty parameter with where it comes from and how sure it is."""

    value: Any
    source: str
    status: str


def warranty_terms(options: Mapping[str, Any] | None = None) -> dict[str, WarrantyTerm]:
    """The five sourced warranty parameters.

    The expected-life option never changes them: the guaranteed throughput stays
    the sourced figure, and only the residual value can be a user assumption.
    """
    terms = {
        name: WarrantyTerm(e["value"], e["source"], e["status"])
        for name, e in WARRANTY_TERMS.items()
    }
    residual = residual_option_percent(options or {})
    if residual is not None:
        terms["residual_value_percent"] = WarrantyTerm(
            residual, WARRANTY_SOURCE_USER_OPTION, WARRANTY_STATUS_ASSUMPTION
        )
    else:
        # The calculation's own default, not the static table value.
        terms["residual_value_percent"] = terms["residual_value_percent"]._replace(
            value=DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT
        )
    return terms


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _bounded(value: Any, default: float, low: float, high: float) -> float:
    number = _number(value)
    return default if number is None or not low <= number <= high else number


def residual_option_percent(opts: Mapping[str, Any]) -> float | None:
    """The residual option when set and in range, else None (the default)."""
    number = _number(opts.get(CONF_BATTERY_RESIDUAL_VALUE_PERCENT))
    if number is None:
        return None
    # Same bounds as the calculation: _bounded returns the default outside them.
    if (
        not MIN_BATTERY_RESIDUAL_VALUE_PERCENT
        <= number
        <= MAX_BATTERY_RESIDUAL_VALUE_PERCENT
    ):
        return None
    return number


def resolve_expected_life_cycles(opts: Mapping[str, Any]) -> float:
    """Technical life in cycles (the wear divisor).

    The new option when set and in bounds, else the legacy warranty-cycles key
    when in bounds, else the default.
    """
    for key in (CONF_BATTERY_EXPECTED_LIFE_CYCLES, CONF_BATTERY_WARRANTY_CYCLES):
        number = _number(opts.get(key))
        if (
            number is not None
            and MIN_BATTERY_EXPECTED_LIFE_CYCLES
            <= number
            <= MAX_BATTERY_EXPECTED_LIFE_CYCLES
        ):
            return number
    return float(DEFAULT_BATTERY_EXPECTED_LIFE_CYCLES)


def resolve_wear_basis(opts: Mapping[str, Any]) -> str:
    """The stored wear basis when valid, else ``current`` (total)."""
    value = opts.get(CONF_BATTERY_WEAR_BASIS)
    return (
        value
        if isinstance(value, str) and value in WEAR_BASES
        else (DEFAULT_BATTERY_WEAR_BASIS)
    )


def _soh_percent(nominal: float | None, learned: float | None) -> float | None:
    """100 x learned / nominal capacity; None when either is unknown."""
    nom, lrn = _number(nominal), _number(learned)
    if nom is None or lrn is None or nom <= 0 or lrn <= 0:
        return None
    return 100.0 * lrn / nom


def _option_sources(opts: Mapping[str, Any]) -> dict[str, str]:
    """``option`` or ``default`` per wear input (display only)."""

    def src(key: str, low: float | None = None, high: float | None = None) -> str:
        number = _number(opts.get(key))
        if number is None or (low is not None and number < low):
            return "default"
        return "default" if high is not None and number > high else "option"

    cycles = "default"
    for key in (CONF_BATTERY_EXPECTED_LIFE_CYCLES, CONF_BATTERY_WARRANTY_CYCLES):
        if (
            src(key, MIN_BATTERY_EXPECTED_LIFE_CYCLES, MAX_BATTERY_EXPECTED_LIFE_CYCLES)
            == "option"
        ):
            cycles = "option"
            break
    basis = opts.get(CONF_BATTERY_WEAR_BASIS)
    stored = _number(opts.get(CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH))
    return {
        "investment": src(CONF_BATTERY_INVESTMENT_EUR),
        "subsidy": src(CONF_BATTERY_SUBSIDY_EUR),
        "residual": src(
            CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
            MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
            MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
        ),
        "cycles": cycles,
        "basis": "option"
        if isinstance(basis, str) and basis in WEAR_BASES
        else "default",
        "floor": "option" if stored is not None and stored > 0 else "default",
    }


def build_wear_derivation_chain(
    inputs: Mapping[str, Any], applied: float | None
) -> dict[str, dict[str, Any]]:
    """The figures behind the applied wear, one source each (display only).

    Every field is ``{value, source, confirmed}``. Sources: ``option`` (explicit
    option), ``default`` (code default), ``learned`` (estimated from measured
    data) and ``derived`` (computed from other fields). ``confirmed`` is true
    only for ``option``; ``derived`` and ``default`` are true only when every
    input is confirmed; ``learned`` is always false.

    Identity: ``applied = max(floor, wear_basis_eur_per_dc_kwh x
    capacity_raise_factor)``; the floor wins when ``floor_binding`` is true.
    For basis ``current`` the basis value is ``average x marginal_factor``. For
    ``marginal`` and ``throughput_bound`` the calendar factor is ignored, so
    ``marginal_factor`` is None and its binding is ``not_applicable``.
    """
    src = inputs.get("input_sources")
    src = src if isinstance(src, Mapping) else {}

    def field(value: Any, source: str, confirmed: bool | None = None) -> dict[str, Any]:
        if confirmed is None:
            confirmed = source == "option"
        return {"value": value, "source": source, "confirmed": bool(confirmed)}

    def opt(name: str) -> str:
        return "option" if src.get(name) == "option" else "default"

    investment = field(inputs.get("battery_investment_eur"), opt("investment"))
    subsidy = field(inputs.get("battery_subsidy_eur"), opt("subsidy"))
    residual = field(inputs.get("residual_value_percent"), opt("residual"))
    cycles = field(inputs.get("expected_life_cycles"), opt("cycles"))
    net = field(
        inputs.get("net_investment_eur"),
        "derived",
        investment["confirmed"] and subsidy["confirmed"],
    )
    learned = _number(inputs.get("learned_capacity_kwh"))
    used = _number(inputs.get("used_capacity_kwh"))
    fraction = used / learned if learned and used is not None and learned > 0 else None
    basis = inputs.get("wear_basis")
    current = basis == WEAR_BASIS_CURRENT
    derived = inputs.get("average_eur_per_dc_kwh") is not None
    marginal = inputs.get("marginal_factor") if current and derived else None
    binding: str | None = None
    if derived:
        binding = (
            marginal_factor_binding(
                inputs.get("cpy_est_applied"),
                inputs.get("expected_life_cycles"),
                inputs.get("calendar_life_years"),
                inputs.get("marginal_wear_floor"),
            )
            if current
            else "not_applicable"
        )
    floor_dc = inputs.get("floor_eur_per_dc_kwh")
    floor_src = opt("floor")
    return {
        "battery_investment_eur": investment,
        "battery_subsidy_eur": subsidy,
        "residual_value_percent": residual,
        "net_investment_eur": net,
        "learned_capacity_kwh": field(learned, "learned", False),
        "usable_fraction": field(fraction, "derived", False),
        "used_capacity_kwh": field(used, "derived", False),
        "expected_life_cycles": cycles,
        "wear_basis": field(basis, opt("basis")),
        "average_eur_per_dc_kwh": field(
            inputs.get("average_eur_per_dc_kwh"), "derived", False
        ),
        "marginal_factor": field(marginal, "derived", False),
        "marginal_factor_binding": field(binding, "derived", False),
        "wear_basis_eur_per_dc_kwh": field(
            inputs.get("wear_basis_eur_per_dc_kwh"), "derived", False
        ),
        "capacity_raise_factor": field(
            inputs.get("capacity_raise_factor"), "learned", False
        ),
        "floor_eur_per_dc_kwh": field(floor_dc, floor_src),
        "floor_binding": field(bool(inputs.get("floor_binding")), "derived", False),
        "applied_eur_per_dc_kwh": field(applied, "derived", False),
    }


def resolve_wear_dc(
    options: Mapping[str, Any] | None,
    capacity_kwh: float | None,
    capacity_source: str,
    eta_charge: float,
    eta_discharge: float,
    capacity_raise: float | None = None,
    cpy_est: float | None = None,
    *,
    nominal_capacity_kwh: float | None = None,
    learned_capacity_kwh: float | None = None,
    usable_capacity_kwh: float | None = None,
    evidence_days: int | None = None,
) -> WearResolution:
    """The one wear value (EUR per DC kWh) for planning, missed value and returns.

    Total: it never raises for missing or unusable inputs. The derived average
    is scaled by the calendar marginal factor of ``cpy_est`` (equivalent full
    cycles per year, None: the prior of 365, see
    :func:`calendar_marginal_factor`) and the
    bounded capacity-trend raise. The stored option is only a floor:
    ``value = max(derived, floor_dc)``. The nominal and learned capacity are
    published in ``inputs`` only; the range rule stays with the caller.

    ``usable_capacity_kwh`` (the LP battery spec's usable capacity) is the
    capacity the wear is derived on; without it ``capacity_kwh`` is used.
    ``cpy_est`` is already a blend with a prior of one cycle per day, so it is
    applied as is and the rate is continuous in the counted days. An
    unknown estimate (None, NaN or negative) uses the fixed prior of 365 cycles
    per year (:data:`UNKNOWN_CPY_PRIOR_CYCLES_PER_YEAR`), never factor 1.0.
    ``evidence_days`` and :data:`CALENDAR_MIN_EVIDENCE_DAYS` are diagnostics
    only. The stress value is a diagnostic only and never reaches the planner.
    """
    opts = options or {}
    stored = _number(opts.get(CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH))
    floor_ac = stored if stored is not None and stored > 0 else None
    floor_dc: float | None = None
    if floor_ac is not None:
        eta_c = eta_charge if 0 < eta_charge <= 1 else 1.0
        eta_d = eta_discharge if 0 < eta_discharge <= 1 else 1.0
        floor_dc = wear_dc_from_ac_option(floor_ac, eta_c, eta_d)
    terms = warranty_terms(opts)
    life_cycles = resolve_expected_life_cycles(opts)
    life_years = _bounded(
        opts.get(CONF_CALENDAR_LIFE_YEARS),
        DEFAULT_CALENDAR_LIFE_YEARS,
        MIN_CALENDAR_LIFE_YEARS,
        MAX_CALENDAR_LIFE_YEARS,
    )
    factor_floor = _bounded(
        opts.get(CONF_MARGINAL_WEAR_FLOOR),
        DEFAULT_MARGINAL_WEAR_FLOOR,
        MIN_MARGINAL_WEAR_FLOOR,
        MAX_MARGINAL_WEAR_FLOOR,
    )
    days_seen = _number(evidence_days)
    cpy_raw = _number(cpy_est)
    cpy_used = (
        cpy_raw
        if cpy_raw is not None and cpy_raw >= 0
        else UNKNOWN_CPY_PRIOR_CYCLES_PER_YEAR
    )
    marginal = calendar_marginal_factor(cpy_used, life_cycles, life_years, factor_floor)
    basis = resolve_wear_basis(opts)
    warranty_years = terms["warranty_years"].value
    expected_cycles = cpy_used * float(warranty_years)
    investment, subsidy = resolve_battery_investment(
        _number(opts.get(CONF_BATTERY_INVESTMENT_EUR)),
        _number(opts.get(CONF_BATTERY_SUBSIDY_EUR)),
    )
    full_capacity = _number(capacity_kwh) or 0.0
    usable = _number(usable_capacity_kwh)
    capacity = usable if usable is not None and usable > 0 else full_capacity
    net = None if investment is None else max(0.0, investment - subsidy)
    raise_factor = combined_factor(None, capacity_raise)
    inputs: dict[str, Any] = {
        # Display only (wear_derivation_chain); no planner code reads these.
        "battery_investment_eur": investment,
        "battery_subsidy_eur": subsidy,
        "input_sources": _option_sources(opts),
        "capacity_raise_factor": (
            None if raise_factor is None or raise_factor == 1.0 else raise_factor
        ),
        "net_investment_eur": net,
        "capacity_kwh": full_capacity if full_capacity > 0 else None,
        "capacity_source": capacity_source,
        "nominal_capacity_kwh": _number(nominal_capacity_kwh),
        "learned_capacity_kwh": _number(learned_capacity_kwh),
        "used_capacity_kwh": capacity if capacity > 0 else None,
        "capacity_range_frac": list(CAPACITY_FRAC_RANGE),
        "cpy_est": _number(cpy_est),
        "cpy_est_applied": _number(cpy_used),
        "evidence_days": None if days_seen is None else int(days_seen),
        "calendar_min_evidence_days": CALENDAR_MIN_EVIDENCE_DAYS,
        "warranty_cycles_per_year": life_cycles / life_years,
        "undiscounted_eur_per_dc_kwh": None,
        "applied_eur_per_dc_kwh": None,
        "stress_eur_per_dc_kwh": None,
        "calendar_life_years": life_years,
        "calendar_life_years_source": CALENDAR_LIFE_YEARS_SOURCE,
        "marginal_wear_floor": factor_floor,
        "marginal_wear_floor_source": MARGINAL_WEAR_FLOOR_SOURCE,
        "expected_life_cycles": life_cycles,
        "marginal_factor": marginal,
        "wear_basis": basis,
        "expected_cycles_over_warranty": expected_cycles,
        "wear_basis_eur_per_dc_kwh": None,
        "average_eur_per_dc_kwh": None,
        "floor_eur_per_ac_kwh": floor_ac,
        "floor_eur_per_dc_kwh": floor_dc,
        "floor_binding": False,
        # Display only, never read by the planner. SoH is an estimate: learned
        # capacity (median of learned swings) over nominal capacity.
        "soh_percent": _soh_percent(nominal_capacity_kwh, learned_capacity_kwh),
        "wear_eur_per_dc_kwh_at_nominal_capacity": None,
        "nominal_floor_binding": False,
        # False in the fallback branch: wear is not derived there, so the
        # residual value is not used for the number (``residual_value_percent``
        # stays None while ``warranty_terms`` still lists the applied value).
        "residual_applied_in_wear": False,
        # Alias of ``floor_eur_per_ac_kwh`` for older readers (not an override).
        "override_eur_per_ac_kwh": floor_ac,
        "warranty_years": terms["warranty_years"].value,
        "warranty_terms": {
            name: {"value": t.value, "source": t.source, "status": t.status}
            for name, t in terms.items()
        },
    }
    if net is None or net <= 0 or capacity <= 0:
        value, source = FALLBACK_WEAR_EUR_PER_DC_KWH, WEAR_SOURCE_FALLBACK
    else:
        cycles = resolve_expected_life_cycles(opts)
        residual = _bounded(
            opts.get(CONF_BATTERY_RESIDUAL_VALUE_PERCENT),
            DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT,
            MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
            MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
        )
        inputs.update(
            warranty_cycles=cycles,
            residual_value_percent=residual,
            residual_applied_in_wear=True,
        )
        average = derive_wear_eur_per_dc_kwh(net, 0.0, residual, cycles, capacity)
        inputs["average_eur_per_dc_kwh"] = average
        inputs["undiscounted_eur_per_dc_kwh"] = average
        # Diagnostic only: the wear when the pack runs at the warranty pace
        # (factor 1.0). Never read by the planner.
        inputs["stress_eur_per_dc_kwh"] = average
        warranty_throughput = WARRANTY_TERMS["guaranteed_throughput_cycles"]["value"]
        if basis == WEAR_BASIS_MARGINAL:
            base = marginal_throughput_wear_eur_per_dc_kwh(
                expected_cycles, net, residual, capacity, warranty_throughput
            )
        elif basis == WEAR_BASIS_THROUGHPUT_BOUND:
            base = throughput_bound_wear_eur_per_dc_kwh(
                net, residual, capacity, warranty_throughput
            )
        else:
            base = average * marginal
        inputs["wear_basis_eur_per_dc_kwh"] = base
        value = base
        factor = combined_factor(None, capacity_raise)
        if factor is not None:
            value *= factor
        source = WEAR_SOURCE_DERIVED
        nominal = _number(nominal_capacity_kwh) or 0.0
        if nominal > 0 and full_capacity > 0:
            # Same usable window as the applied value, on the nominal pack.
            nominal *= capacity / full_capacity
        if nominal > 0:
            if basis == WEAR_BASIS_MARGINAL:
                at_nominal = marginal_throughput_wear_eur_per_dc_kwh(
                    expected_cycles, net, residual, nominal, warranty_throughput
                )
            elif basis == WEAR_BASIS_THROUGHPUT_BOUND:
                at_nominal = throughput_bound_wear_eur_per_dc_kwh(
                    net, residual, nominal, warranty_throughput
                )
            else:
                at_nominal = derive_wear_eur_per_dc_kwh(
                    net, 0.0, residual, cycles, nominal
                )
                at_nominal *= marginal
            if factor is not None:
                at_nominal *= factor
            if floor_dc is not None and floor_dc > at_nominal:
                at_nominal = floor_dc
                inputs["nominal_floor_binding"] = True
            inputs["wear_eur_per_dc_kwh_at_nominal_capacity"] = at_nominal
    if floor_dc is not None and floor_dc > value:
        inputs["floor_binding"] = True
        inputs["applied_eur_per_dc_kwh"] = floor_dc
        return WearResolution(floor_dc, WEAR_SOURCE_FLOOR, inputs)
    inputs["applied_eur_per_dc_kwh"] = value
    return WearResolution(value, source, inputs)
