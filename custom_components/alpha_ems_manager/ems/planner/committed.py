"""Committed-step results of the DP, the LP and a self-consumption baseline.

Pure: the caller hands in the committed slot (step 0 of the common window)
and already windowed summaries. Each source yields one ``LedgerSample``.

Units: summary battery energies are AC, ``soc_kwh`` is DC. The DC energy taken
out of the pack is ``discharge_ac / eta_discharge``; wear is charged on that.
``eta_discharge`` is the LP band value for all sources (the DP uses a legacy
efficiency, so its figure is an approximation). All sources start from the one
``soc_start_kwh``; the DP's own start energy may differ slightly.

The baseline is what an inverter in plain self-consumption mode does (no grid
charging, no battery export, no curtailment); it is an approximation, notably
when the export price is negative. It differs from the no-battery
counterfactual ``accounting.baseline_step``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ..insight.ledger import LedgerSample
from .compare import PlanSummary, soc_adjustment


@dataclass(frozen=True)
class CommittedInputs:
    """Everything about the committed slot (window step 0)."""

    slot_start: datetime  # tz-aware UTC
    dt_h: float
    load_kwh: float
    pv_kwh: float
    import_price_eur_kwh: float
    export_price_eur_kwh: float
    wear_eur_per_dc_kwh: float
    capacity_kwh: float
    soc_min_kwh: float
    soc_max_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    eta_charge: float
    eta_discharge: float
    soc_start_kwh: float  # DC energy at slot start, common to all sources
    soc_value_eur_per_kwh: float
    #: Net-metering context of the slot (see ``LedgerSample``); the defaults
    #: leave a sample uncapped.
    netting: bool = False
    feed_in_price_eur_kwh: float | None = None
    #: Flexible-load energy (boiler, airco, EV) of this slot as the LP planned
    #: it, so the baseline covers the same load as the LP step. 0 = none.
    flex_load_kwh: float = 0.0


@dataclass(frozen=True)
class SequencedSample:
    sequence: int
    sample: LedgerSample


@dataclass(frozen=True)
class _Step:
    import_kwh: float
    export_kwh: float
    charge_kwh: float
    discharge_kwh: float
    soc_end_kwh: float


def baseline_committed(inputs: CommittedInputs) -> _Step:
    """Self-consumption: battery covers the deficit, absorbs the PV surplus."""
    i = inputs
    net = i.load_kwh + i.flex_load_kwh - i.pv_kwh
    charge = discharge = imp = exp = 0.0
    if net >= 0:
        discharge = max(
            0.0,
            min(
                net,
                i.max_discharge_kw * i.dt_h,
                (i.soc_start_kwh - i.soc_min_kwh) * i.eta_discharge,
            ),
        )
        imp = net - discharge
    else:
        charge = max(
            0.0,
            min(
                -net,
                i.max_charge_kw * i.dt_h,
                (i.soc_max_kwh - i.soc_start_kwh) / i.eta_charge,
            ),
        )
        exp = -net - charge
    soc_end = i.soc_start_kwh + charge * i.eta_charge - discharge / i.eta_discharge
    return _Step(imp, exp, charge, discharge, soc_end)


def _sample(
    source: str, i: CommittedInputs, step: _Step, soc_end_baseline: float
) -> LedgerSample:
    net = (
        -(i.import_price_eur_kwh * step.import_kwh)
        + i.export_price_eur_kwh * step.export_kwh
        - i.wear_eur_per_dc_kwh * (step.discharge_kwh / i.eta_discharge)
        + soc_adjustment(step.soc_end_kwh, soc_end_baseline, i.soc_value_eur_per_kwh)
    )
    return LedgerSample(
        source=source,
        slot_start=i.slot_start,
        net_eur=net,
        import_kwh=step.import_kwh,
        export_kwh=step.export_kwh,
        charge_kwh=step.charge_kwh,
        discharge_kwh=step.discharge_kwh,
        netting=i.netting,
        export_price_eur_kwh=i.export_price_eur_kwh,
        feed_in_price_eur_kwh=i.feed_in_price_eur_kwh,
    )


def _plan_step(name: str, s: PlanSummary) -> _Step:
    if not s.soc_kwh:
        raise ValueError(f"{name} summary has no per-step soc_kwh")
    return _Step(
        s.grid_import_kwh[0],
        s.grid_export_kwh[0],
        s.battery_charge_kwh[0],
        s.battery_discharge_kwh[0],
        s.soc_kwh[0],
    )


def committed_steps(
    inputs: CommittedInputs,
    *,
    dp: PlanSummary | None,
    lp: PlanSummary | None,
    sequence: int,
) -> list[SequencedSample]:
    """Committed-step samples: always ``baseline``, plus ``dp`` and ``lp``."""
    steps = {
        name: _plan_step(name, s)
        for name, s in (("dp", dp), ("lp", lp))
        if s is not None
    }
    base = baseline_committed(inputs)
    out = [
        SequencedSample(sequence, _sample("baseline", inputs, base, base.soc_end_kwh))
    ]
    for name, step in steps.items():
        out.append(
            SequencedSample(sequence, _sample(name, inputs, step, base.soc_end_kwh))
        )
    return out


def dedupe_samples(items: Iterable[SequencedSample]) -> list[SequencedSample]:
    """One sample per (source, slot_start); the highest sequence wins."""
    best: dict[tuple[str, datetime], SequencedSample] = {}
    for it in items:
        key = (it.sample.source, it.sample.slot_start)
        cur = best.get(key)
        if cur is None or it.sequence > cur.sequence:
            best[key] = it
    return list(best.values())
