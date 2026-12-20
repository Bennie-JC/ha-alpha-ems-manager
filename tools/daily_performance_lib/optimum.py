"""Hindsight optimum: the repo's LP over the window with measured inputs.

Pure helpers (reserve floor, battery and inverter spec, extra wear, cause
labels) are kept small and separate from :func:`compute_optimum`, which
builds the ``Problem`` and calls ``solve_plan``. Flexible loads are not
modelled: the measured house load is fixed.

Small data gaps are filled by a fixed rule (:func:`fill_gaps`) instead of
refusing the window. A missing quarter (None) in a series is filled when its
run of consecutive missing quarters is at most ``MAX_FILL_QUARTERS`` (2):
price series (import and export) carry the previous value forward; load and
PV are linearly interpolated between the neighbours. A gap at the start of the
window takes the first known value, a gap at the end the last known value. A
longer run, an all-missing series or more than ``MAX_MISSING_QUARTERS`` (8)
missing values in total keep status ``incomplete_data``. The number of filled
values is reported as the flag ``gaps_filled:<n>``. A window without gaps is
not changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from . import assumptions
from .bootstrap import import_integration
from .cost import quarter_cash
from .window import STEP_H, Window

SPEC_FIELDS = (
    "max_charge_kw",
    "max_discharge_kw",
    "min_soc_frac",
    "max_soc_frac",
    "standby_kw",
    "wear_eur_per_dc_kwh",
)
CAUSES = (
    "price_forecast_miss",
    "load_or_pv_forecast_miss",
    "reserve_or_gate_constrained",
    "soc_headroom",
    "other",
)
WEAR_RULE = (
    "extra_wear_eur = wear_eur_per_dc_kwh * max(0, optimum_dc_discharge_kwh - "
    "actual_dc_discharge_kwh)"
)
MIN_SAVING_EUR = 0.01
#: Steepness (EUR per DC kWh) of the pin that holds the end SoC at the actual one.
END_SOC_PIN_EUR_KWH = 50.0
#: Longest run of consecutive missing quarters that is filled.
MAX_FILL_QUARTERS = 2
#: More missing values than this (all four series together) keeps incomplete_data.
MAX_MISSING_QUARTERS = 8

FILL_RULE = (
    "gaps of at most 2 consecutive quarters are filled: prices carry the previous "
    "value forward, load and PV are linearly interpolated, window edges take the "
    "nearest value; a longer gap or more than 8 missing values in total gives "
    "incomplete_data; flag gaps_filled:<n> counts the filled values"
)


def fill_gaps(
    series: Sequence[float | None], max_gap: int, *, interpolate: bool
) -> tuple[list[float], int] | None:
    """Fill runs of None of at most ``max_gap`` quarters; None when impossible.

    ``interpolate`` False carries the previous value forward (prices); True
    interpolates linearly (load, PV). Edge runs take the nearest known value.
    Returns ``(filled series, number of filled values)``.
    """
    values = list(series)
    n = len(values)
    out: list[float] = []
    filled = 0
    i = 0
    while i < n:
        if values[i] is not None:
            out.append(float(values[i]))  # type: ignore[arg-type]
            i += 1
            continue
        j = i
        while j < n and values[j] is None:
            j += 1
        run = j - i
        if run > max_gap or (i == 0 and j == n):
            return None
        before = out[-1] if out else None
        after = float(values[j]) if j < n else None  # type: ignore[arg-type]
        for k in range(run):
            if before is None:
                out.append(after)  # type: ignore[arg-type]
            elif after is None or not interpolate:
                out.append(before)
            else:
                out.append(before + (after - before) * (k + 1) / (run + 1))
        filled += run
        i = j
    return out, filled


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def effective_floor_percent(
    reserve: Any, min_soc_frac: float
) -> tuple[float, list[str]]:
    """Constant floor (percent): max(write floor, protection floor, physical floor).

    Reads ``write_floor_percent`` only (never ``effective_min_soc_percent``).
    Without it the physical floor alone applies and ``reserve_unknown`` is set.
    """
    physical = min_soc_frac * 100.0
    block = reserve if isinstance(reserve, dict) else {}
    write = _num(block.get("write_floor_percent"))
    if write is None:
        return physical, ["reserve_unknown"]
    protection = _num(block.get("protection_floor_percent")) or 0.0
    return max(write, protection, physical), []


def floor_profile(floor_percent: float, steps: int) -> tuple[float, ...]:
    """The constant floor as the per-step fraction tuple ``Problem`` takes."""
    return (floor_percent / 100.0,) * steps


def resolve_battery(
    capacity_kwh: float | None,
    spec_file: dict[str, Any],
    overrides: dict[str, float | None],
) -> tuple[Any, list[str], list[str]]:
    """Build the ``BatterySpec``; returns (spec, spec_defaults_used, flags)."""
    battery = import_integration("ems.assets.battery")
    if capacity_kwh is None:
        raise ValueError("capacity missing")
    values: dict[str, float] = {}
    used: list[str] = []
    for name in SPEC_FIELDS:
        given = overrides.get(name)
        if given is None:
            given = _num(spec_file.get(name))
        if given is None:
            used.append(name)
        else:
            values[name] = given
    flags = ["wear_default_zero"] if "wear_eur_per_dc_kwh" in used else []
    return battery.BatterySpec(capacity_kwh=capacity_kwh, **values), used, flags


def build_inverter(spec_file: dict[str, Any], battery: Any) -> tuple[Any, bool]:
    """``InverterSpec`` from the spec file; AC limit falls back to charge + discharge.

    ``assumed`` is True when ``max_ac_kw`` was derived (an upper bound that does
    not bind) or ``curtail_supported`` was not given (then False).
    """
    pv = import_integration("ems.assets.pv")
    block = spec_file.get("inverter")
    block = block if isinstance(block, dict) else {}
    ac = _num(block.get("max_ac_kw"))
    curtail = block.get("curtail_supported")
    assumed = ac is None or not isinstance(curtail, bool)
    if ac is None:
        ac = battery.max_charge_kw + battery.max_discharge_kw
    extra = {}
    price = _num(block.get("curtail_min_price_eur_kwh"))
    if price is not None:
        extra["curtail_min_price_eur_kwh"] = price
    return (
        pv.InverterSpec(
            max_ac_kw=ac,
            curtail_supported=curtail if isinstance(curtail, bool) else False,
            **extra,
        ),
        assumed,
    )


def extra_wear_eur(
    wear_eur_per_dc_kwh: float, optimum_dc_kwh: float, actual_dc_kwh: float
) -> float:
    """Wear on the DC discharge the optimum has beyond the actual run."""
    return wear_eur_per_dc_kwh * max(0.0, optimum_dc_kwh - actual_dc_kwh)


def dc_discharge_kwh(battery: Any, discharge_ac_kwh: Sequence[float]) -> float:
    """DC energy behind the AC discharge, using the efficiency band of each quarter."""
    total = 0.0
    for ac in discharge_ac_kwh:
        if ac <= 0:
            continue
        kw = ac / STEP_H
        band = next((b for b in battery.bands if kw <= b.upper_kw), battery.bands[-1])
        total += ac / band.eta_discharge
    return total


def terminal_pin(
    battery: Any, end_soc_kwh: float, slope: float = END_SOC_PIN_EUR_KWH
) -> Any:
    """Concave terminal value peaking at ``end_soc_kwh``: pins the end SoC there."""
    terminal = import_integration("ems.optimizer.terminal")
    usable = battery.usable_kwh
    x = min(
        max(end_soc_kwh - battery.capacity_kwh * battery.min_soc_frac, 1e-6),
        usable - 1e-6,
    )
    return terminal.TerminalValue(usable, (x,), (slope, -slope))


def gap_percent(
    gap_eur: float | None,
    baseline_eur: float,
    optimum_eur: float,
    flags: list[str],
) -> float | None:
    """``gap`` as % of the optimum's saving; ``None`` plus a flag if that is tiny."""
    saving = baseline_eur - optimum_eur
    if gap_eur is None:
        return None
    if saving < MIN_SAVING_EUR:
        flag = "saving_below_threshold"
        if flag not in flags:
            flags.append(flag)
        return None
    return 100.0 * gap_eur / saving


def classify_quarter(
    *,
    soc_percent: float | None,
    floor_percent: float,
    max_soc_percent: float,
    plan_row: dict[str, Any] | None,
    actual_import_price: float | None,
    actual_load_kw: float | None,
    actual_pv_kw: float | None,
    optimum_discharges: bool = False,
    optimum_charges: bool = False,
) -> str:
    """Deterministic cause label (a heuristic, not proof); first match wins."""
    if (
        soc_percent is not None
        and optimum_discharges
        and soc_percent <= floor_percent + 1.0
    ):
        return "reserve_or_gate_constrained"
    if (
        soc_percent is not None
        and optimum_charges
        and soc_percent >= max_soc_percent - 1.0
    ):
        return "soc_headroom"
    if plan_row is not None:
        planned = _num(plan_row.get("import_price"))
        if (
            planned is not None
            and actual_import_price is not None
            and abs(planned - actual_import_price) > 0.02
        ):
            return "price_forecast_miss"
        for key, actual in (("house_load_kw", actual_load_kw), ("pv_kw", actual_pv_kw)):
            planned_kw = _num(plan_row.get(key))
            if (
                planned_kw is not None
                and actual is not None
                and abs(planned_kw - actual) > 0.5
            ):
                return "load_or_pv_forecast_miss"
    return "other"


def top_missed(
    actual_cash: Sequence[float],
    optimum_cash: Sequence[float],
    window: Window,
    labels: Sequence[str],
    count: int = 3,
) -> list[dict[str, Any]]:
    """Quarters with the largest positive (actual - optimum) cash cost, descending."""
    diffs = [
        (a - o, i)
        for i, (a, o) in enumerate(zip(actual_cash, optimum_cash, strict=True))
    ]
    ranked = sorted((d for d in diffs if d[0] > 1e-9), key=lambda d: (-d[0], d[1]))[
        :count
    ]
    return [
        {
            "quarter_start": window.quarters[i].isoformat().replace("+00:00", "Z"),
            "missed_eur": round(d, 6),
            "cause": labels[i],
        }
        for d, i in ranked
    ]


def _fail(status: str, flags: list[str] | None = None) -> dict[str, Any]:
    return {"optimum_eur": None, "optimum_status": status, "_flags": flags or []}


def compute_optimum(
    *,
    window: Window,
    import_price: Sequence[float | None],
    export_price: Sequence[float | None],
    load_kwh: Sequence[float | None],
    pv_kwh: Sequence[float | None],
    capacity_kwh: float | None,
    spec_file: dict[str, Any],
    overrides: dict[str, float | None],
    reserve: Any,
    start_soc_percent: float | None,
    end_soc_percent: float | None,
    terminal_value: float | None,
    no_export: bool,
    no_grid_charge: bool,
    actual_dc_discharge_kwh: float | None,
    actual_cash: Sequence[float],
    soc_percent: Sequence[float | None],
    actual_load_kw: Sequence[float | None],
    plan_rows: dict[float, dict[str, Any]],
    time_limit_s: float | None = None,
    round_trip_percent: float | None = None,
) -> dict[str, Any]:
    """Run the LP; returns the output fields (``_flags`` holds quality flags).

    ``round_trip_percent`` replaces the etas of every spec band (see
    :func:`assumptions.apply_round_trip`); None keeps the spec bands.
    """
    solver = import_integration("ems.optimizer.solver")
    if not solver.highspy_available():
        return _fail("unavailable")
    if capacity_kwh is None:
        return _fail("no_capacity")
    try:
        battery, used, flags = resolve_battery(capacity_kwh, spec_file, overrides)
        if round_trip_percent is not None:
            battery = assumptions.apply_round_trip(battery, round_trip_percent)
            if "bands" in spec_file:
                flags.append("spec_bands_overridden")
        inverter, assumed = build_inverter(spec_file, battery)
    except ValueError as err:
        return _fail(f"invalid_spec: {err}")
    if assumed:
        flags.append("inverter_assumed")
    if start_soc_percent is None:
        return _fail("no_soc", flags)
    series = (import_price, export_price, load_kwh, pv_kwh)
    if any(v is None for s in series for v in s):
        filled_series = []
        total = 0
        for idx, s_ in enumerate(series):
            res = fill_gaps(s_, MAX_FILL_QUARTERS, interpolate=idx >= 2)
            if res is None:
                return _fail("incomplete_data", flags)
            filled_series.append(res[0])
            total += res[1]
        if total > MAX_MISSING_QUARTERS:
            return _fail("incomplete_data", flags)
        import_price, export_price, load_kwh, pv_kwh = filled_series
        flags.append(f"gaps_filled:{total}")

    model = import_integration("ems.optimizer.model")
    result = import_integration("ems.optimizer.result")
    terminal_mod = import_integration("ems.optimizer.terminal")
    floor_pct, floor_flags = effective_floor_percent(reserve, battery.min_soc_frac)
    flags.extend(floor_flags)
    soc_lo = battery.capacity_kwh * battery.min_soc_frac
    soc_hi = battery.capacity_kwh * battery.max_soc_frac
    soc0 = min(max(start_soc_percent / 100.0 * battery.capacity_kwh, soc_lo), soc_hi)
    imports = [float(v) for v in import_price]  # type: ignore[arg-type]
    exports, _ = model.clamp_exports(imports, [float(v) for v in export_price])  # type: ignore[arg-type]
    terminal = None
    end_target = None
    if terminal_value is not None:
        terminal = terminal_mod.TerminalValue.constant(
            battery.usable_kwh, terminal_value
        )
    elif end_soc_percent is not None:
        end_target = min(
            max(end_soc_percent / 100.0 * battery.capacity_kwh, soc_lo), soc_hi
        )
        terminal = terminal_pin(battery, end_target)
    problem = model.Problem(
        steps=window.n,
        step_h=STEP_H,
        import_price=imports,
        export_price=exports,
        load_kwh=[float(v) for v in load_kwh],  # type: ignore[arg-type]
        pv_kwh=[float(v) for v in pv_kwh],  # type: ignore[arg-type]
        battery=battery,
        inverter=inverter,
        soc0_kwh=soc0,
        max_export_kw=0.0 if no_export else None,
        terminal=terminal,
        allow_grid_charging=not no_grid_charge,
        emergency_floor_frac=floor_profile(floor_pct, window.n),
    )
    try:
        plan = result.solve_plan(problem, time_limit_s=time_limit_s)
    except Exception as err:  # the solver raises on infeasible or failed solves
        return _fail(f"solver_error: {type(err).__name__}", flags)

    steps = plan.steps
    opt_cash = quarter_cash(
        [s.import_kwh for s in steps], [s.export_kwh for s in steps], imports, exports
    )
    opt_dc = dc_discharge_kwh(battery, [s.discharge_ac_kwh for s in steps])
    wear = extra_wear_eur(
        battery.wear_eur_per_dc_kwh, opt_dc, actual_dc_discharge_kwh or 0.0
    )
    labels = []
    for i, step in enumerate(steps):
        row = plan_rows.get(window.quarters[i].timestamp())
        labels.append(
            classify_quarter(
                soc_percent=soc_percent[i],
                floor_percent=floor_pct,
                max_soc_percent=battery.max_soc_frac * 100.0,
                plan_row=row,
                actual_import_price=imports[i],
                actual_load_kw=actual_load_kw[i],
                actual_pv_kw=None if pv_kwh[i] is None else float(pv_kwh[i]) / STEP_H,  # type: ignore[arg-type]
                optimum_discharges=step.discharge_ac_kwh > 1e-6,
                optimum_charges=step.charge_ac_kwh > 1e-6,
            )
        )
    cash = sum(opt_cash)
    return {
        "optimum_eur": cash + wear,
        "optimum_status": "ok",
        "optimum_cash_eur": cash,
        "extra_wear_eur": wear,
        "wear_rule": WEAR_RULE,
        "assumptions": {
            "round_trip_percent": assumptions.band_round_trip_percent(battery),
            "wear_eur_per_dc_kwh": battery.wear_eur_per_dc_kwh,
        },
        "optimum_dc_discharge_kwh": opt_dc,
        "start_soc_kwh": soc0,
        "optimum_end_soc_kwh": plan.end_soc_kwh,
        "optimum_min_soc_percent": min(s.soc_kwh for s in steps)
        / battery.capacity_kwh
        * 100.0,
        "end_soc_target_kwh": end_target,
        "reserve_profile": "constant",
        "floor_percent": floor_pct,
        "spec_defaults_used": used,
        "_flags": flags,
        "_opt_cash": opt_cash,
        "_opt_import": [s.import_kwh for s in steps],
        "_opt_export": [s.export_kwh for s in steps],
        "_opt_dc": opt_dc,
        "_labels": labels,
    }
