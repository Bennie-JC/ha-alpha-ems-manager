"""Replay of the planner under the two real tariff regimes next to beta.113.

``python -m tools.simulation.scenarios.regime_replay --dump PATH --out DIR
--days 2026-12-26,2026-12-27 --capacity-kwh N --i-confirm-copy
[--force-regime {netting_2026,post_netting_2027,both}]``

The planner of this line is replayed with the hourly loop of
``tools/simulation/replan.py`` under ``netting_2026`` and ``post_netting_2027``
and set next to the recorded beta.113 decisions of the private dump copy.
Output: a per-hour table (action, kWh, EUR, EUR of the financial alternative)
and, per day, a financial explanation of every difference as category plus EUR
(categories sum to the total, asserted). Never contacts Home Assistant or a
network; the dump is a read-only copy.

Regimes are the production names of ``ems.tariffs.gate`` (not the harness
``flat/dynamic`` price shapes). They are forced without patching production:
the market prices are priced by ``AllInPriceService`` once on the real dates
(netting) and once on the weekday-preserving dates +7 days (2027 rules), and the
gate's public ``regime_of`` rule is asserted for both sets. ``--force-regime``
restricts only the LP replay and its outputs to one regime (default ``both``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .. import assumptions as asm
from ..assumptions import SCHEMA_VERSION, Assumptions, AssumptionsError
from ..bundle import Bundle, Row
from ..dump_reader import (
    DumpError,
    check_dump_path,
    read_actuals,
    read_decision_rows,
)
from ..privacy import PrivacyError, check_out_path, check_sim_output
from ..replan import DEFAULT_TIME_LIMIT_S, ReplanError, run_replan

import strategy_sim  # isort: skip  (``privacy`` put ``tools/`` on sys.path)

REGIME_NETTING = "netting_2026"
REGIME_POST_NETTING = "post_netting_2027"
REGIMES = (REGIME_NETTING, REGIME_POST_NETTING)
#: Weekday-preserving shift that puts 26/27-12-2026 on the 2027 rules.
DATE_SHIFT_DAYS = 7
TZ = ZoneInfo("Europe/Amsterdam")
#: Below this an hour counts as ``hold`` (kWh).
HOLD_EPS_KWH = 1e-3
SUM_TOLERANCE = 1e-6


class ScenarioError(ValueError):
    """The scenario inputs cannot be replayed."""


def _integration(name: str) -> Any:
    return strategy_sim.import_integration(name)


@dataclass(frozen=True)
class Hour:
    """One local hour: UTC start, local day and hour, four quarters of data."""

    start: datetime  # UTC
    day: date
    hour: int
    market: tuple[float, ...]  # four recorded quarter prices (all-in, 2026 rules)
    load_kwh: float
    pv_kwh: float
    recorded_kwh: float  # beta.113 planned battery AC kWh, charge positive


def _parse_stamp(text: str) -> datetime:
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=TZ) if parsed.tzinfo is None else parsed


def parse_days(text: str) -> list[date]:
    try:
        days = sorted({date.fromisoformat(p.strip()) for p in text.split(",")})
    except ValueError:
        raise ScenarioError("--days must be YYYY-MM-DD,YYYY-MM-DD") from None
    if not days:
        raise ScenarioError("--days is empty")
    for a, b in pairwise(days):
        if b - a != timedelta(days=1):
            raise ScenarioError("--days must be consecutive days")
    return days


def _profile_terms(
    registry: Any, supplier: str, contract: str, allow_unconfirmed_markup: bool
) -> tuple[list[tuple], bool]:
    """Profile term rows plus whether an unconfirmed markup was counted."""
    reg = _integration("ems.tariffs.registry")
    calc = _integration("ems.tariffs.calculator")
    rules = _integration("ems.tariffs.rules")
    vat = float(rules.DUTCH_RULES.vat.value or 0.0)
    rows = []
    assumed = False
    had_markup = False
    for p in sorted(registry.profiles, key=lambda x: x.valid_from):
        if p.supplier_id != supplier or p.contract_id != contract:
            continue
        margin = comp_sum = fee = fixed = 0.0
        markups = [c for c in p.components if c.kind == "purchase_markup"]
        if not markups and had_markup:
            raise ScenarioError(
                f"purchase_markup absent in profile {p.valid_from.isoformat()}; "
                "an earlier profile of the contract carried one"
            )
        had_markup = had_markup or bool(markups)
        for c in markups:
            if c.value is None or not (c.confirmed or allow_unconfirmed_markup):
                raise ScenarioError(
                    f"purchase_markup unconfirmed in profile "
                    f"{p.valid_from.isoformat()}; pass allow_unconfirmed_markup "
                    "to price it as an assumption"
                )
            assumed = assumed or not c.confirmed
            margin += c.value / (1.0 + vat) if c.incl_vat else c.value
        for c in p.components:
            # Production (``registry_notice.profile_terms_excl_vat``) skips an
            # unconfirmed component, so every other kind keeps that rule.
            if c.kind == "purchase_markup" or not c.confirmed or c.value is None:
                continue
            kind = reg.direction_of(c.kind)
            if kind in ("compensation", "conditional_bonus"):
                if c.unit in (calc.FRACTION_UNIT, "fraction"):
                    continue
                comp_sum += c.value
            elif kind == "cost":
                fee += c.value
            elif c.kind == "feed_in_fee_fixed_month":
                fixed += c.value
        rows.append(
            (p.valid_from, margin, comp_sum, fee, fixed, calc.markup_fraction(p))
        )
    if not rows:
        raise ScenarioError("no registry profile for the supplier and contract")
    return rows, assumed


def _options_from_rows(rows: list[tuple]) -> Any:
    fio = _integration("ems.tariffs.from_options")
    rules = _integration("ems.tariffs.rules")
    return fio.TariffOptions(
        rules_from=rules.DUTCH_RULES.netting_ends,
        automatic_rules=True,
        profile_terms=tuple(rows),
    )


def profile_options(
    registry: Any,
    supplier: str,
    contract: str,
    *,
    allow_unconfirmed_markup: bool = False,
) -> Any:
    """``TariffOptions`` with the registry profile terms (excl. VAT) per period.

    Mirrors ``registry_notice.profile_terms_excl_vat`` (which needs Home
    Assistant) for the confirmed components of every profile of the contract.
    Production lists an unconfirmed, valueless or absent ``purchase_markup`` as
    missing (``missing_mandatory_kinds``), so by default this raises
    ``ScenarioError`` instead of silently using margin 0. With
    ``allow_unconfirmed_markup`` an unconfirmed markup is counted at its stored
    value (an assumption, not a production price); a valueless or absent one
    still raises.
    """
    rows, _ = _profile_terms(registry, supplier, contract, allow_unconfirmed_markup)
    return _options_from_rows(rows)


def assert_regimes(starts_real: list[datetime], starts_shifted: list[datetime]) -> None:
    """Assert, with the gate's own rule, which regime each date set is in."""
    gate = _integration("ems.tariffs.gate")
    for starts, want in (
        (starts_real, REGIME_NETTING),
        (starts_shifted, REGIME_POST_NETTING),
    ):
        got = {gate.regime_of(s.astimezone(TZ).date()) for s in starts}
        if got != {want}:
            raise ScenarioError(f"date set is not {want}")
    if (gate.REGIME_NETTING, gate.REGIME_POST_NETTING) != REGIMES:
        raise ScenarioError("regime names drifted from ems.tariffs.gate")


def _market_from_recorded(
    prices: list[float], starts: list[datetime], options: Any
) -> list[float]:
    """Invert the affine 2026 import price: recorded all-in price -> market."""
    svc = _integration("ems.tariffs.all_in").AllInPriceService
    out = []
    for price, start in zip(prices, starts, strict=True):
        lo, hi = svc.quarters([0.0, 1.0], [start, start], options, TZ)
        slope = hi.import_price - lo.import_price
        out.append((price - lo.import_price) / slope)
    return out


def build_hours(dump: Path, days: list[date]) -> list[Hour]:
    first, last = days[0], days[-1]
    decisions = read_decision_rows(
        dump, first - timedelta(days=1), last + timedelta(days=1)
    )
    actuals = read_actuals(dump, first - timedelta(days=1), last + timedelta(days=1))
    if not actuals:
        raise ScenarioError("the dump has no actuals.json: load and PV are needed")
    act = {_parse_stamp(a.quarter_start).astimezone(UTC): a for a in actuals}
    quarters: dict[datetime, Any] = {}
    for row in decisions:
        stamp = _parse_stamp(row.quarter_start).astimezone(UTC)
        if stamp.astimezone(TZ).date() in days:
            quarters[stamp] = row
    hours: list[Hour] = []
    for day in days:
        for h in range(24):
            local0 = datetime(day.year, day.month, day.day, h, tzinfo=TZ)
            start = local0.astimezone(UTC)
            qs = [start + timedelta(minutes=15 * k) for k in range(4)]
            rows = [quarters.get(q) for q in qs]
            acts = [act.get(q) for q in qs]
            if any(r is None or r.price is None for r in rows) or any(
                a is None or a.load_kwh is None or a.pv_kwh is None for a in acts
            ):
                raise ScenarioError(f"{day.isoformat()} hour {h}: a quarter lacks data")
            hours.append(
                Hour(
                    start=start,
                    day=day,
                    hour=h,
                    market=tuple(r.price for r in rows),
                    load_kwh=sum(a.load_kwh for a in acts),
                    pv_kwh=sum(a.pv_kwh for a in acts),
                    recorded_kwh=sum(r.kwh or 0.0 for r in rows),
                )
            )
    return hours


def hourly_prices(
    hours: list[Hour], market: list[float], options: Any, shift_days: int
) -> tuple[list[float], list[float]]:
    """Hourly (import, export) all-in price: mean of the four quarter prices."""
    svc = _integration("ems.tariffs.all_in").AllInPriceService
    starts = [
        h.start + timedelta(minutes=15 * k, days=shift_days)
        for h in hours
        for k in range(4)
    ]
    quarters = svc.quarters(market, starts, options, TZ)
    imp = [
        sum(q.import_price for q in quarters[i : i + 4]) / 4
        for i in range(0, len(quarters), 4)
    ]
    exp = [
        sum(q.export_price for q in quarters[i : i + 4]) / 4
        for i in range(0, len(quarters), 4)
    ]
    return imp, exp


def classify(kwh: float) -> str:
    if kwh > HOLD_EPS_KWH:
        return "charge"
    if kwh < -HOLD_EPS_KWH:
        return "discharge"
    return "hold"


def settle(
    a: Assumptions,
    hour: Hour,
    kwh: float,
    soc_before: float,
    imp_price: float,
    exp_price: float,
) -> tuple[float, float, float]:
    """``(value, cash, soc_after)`` of one hour for a battery AC flow ``kwh``.

    Same settlement as ``run_replan`` (actual load and PV, export price capped
    at the import price, wear on the DC throughput); ``value`` adds the SoC
    change at ``end_soc_value_eur_kwh`` so decisions with a different end SoC
    compare fairly.
    """
    eta = a.efficiency_one_way
    floor, ceil = a.capacity_kwh * a.min_soc, a.capacity_kwh * a.max_soc
    c, d = max(kwh, 0.0), max(-kwh, 0.0)
    soc_after = min(max(soc_before + c * eta - d / eta, floor), ceil)
    net = hour.load_kwh - hour.pv_kwh + kwh
    imp, exp = max(net, 0.0), max(-net, 0.0)
    cash = exp * min(exp_price, imp_price) - imp * imp_price
    wear = a.wear_eur_per_kwh * (d / eta + c * eta)
    value = cash - wear + a.end_soc_value_eur_kwh * (soc_after - soc_before)
    return value, cash, soc_after


def alternative_value(
    a: Assumptions, hour: Hour, action: str, soc: float, imp: float, exp: float
) -> float:
    """EUR of the financial alternative to ``action`` in this hour.

    For a charge or discharge decision: doing nothing. For a hold decision:
    the better of a full-power charge and a full-power discharge within the
    SoC window.
    """
    if action != "hold":
        return settle(a, hour, 0.0, soc, imp, exp)[0]
    eta = a.efficiency_one_way
    floor, ceil = a.capacity_kwh * a.min_soc, a.capacity_kwh * a.max_soc
    best = float("-inf")
    up = min(a.max_charge_kw, (ceil - soc) / eta)
    down = min(a.max_discharge_kw, (soc - floor) * eta)
    for kwh in (up, -down):
        if abs(kwh) > HOLD_EPS_KWH:
            best = max(best, settle(a, hour, kwh, soc, imp, exp)[0])
    return settle(a, hour, 0.0, soc, imp, exp)[0] if best == float("-inf") else best


def trace(
    a: Assumptions,
    hours: list[Hour],
    flows: list[float],
    imp: list[float],
    exp: list[float],
    soc0: float,
) -> list[dict]:
    """Per-hour records of a decision series valued at one price series."""
    soc = soc0
    out = []
    for h, kwh, ip, xp in zip(hours, flows, imp, exp, strict=True):
        action = classify(kwh)
        value, cash, after = settle(a, h, kwh, soc, ip, xp)
        net = h.load_kwh - h.pv_kwh + kwh
        out.append(
            {
                "day": h.day.isoformat(),
                "hour": h.hour,
                "action": action,
                "kind": "export" if kwh < -HOLD_EPS_KWH and net < 0 else action,
                "kwh": kwh,
                "eur": value,
                "cash_eur": cash,
                "alt_eur": alternative_value(a, h, action, soc, ip, xp),
                "soc_before": soc,
            }
        )
        soc = after
    return out


def _round(x: float) -> float:
    return round(x, 9)


def explain(
    regime: str, replay: list[dict], rec_own: list[dict], rec_at: list[dict]
) -> list[dict]:
    """Per day: categories of the difference replay minus beta.113, summing to it.

    ``rec_own`` is beta.113 valued at the prices it ran on (netting_2026);
    ``rec_at`` is beta.113 valued at this regime's prices. total = replay -
    rec_own = price_regime (rec_at - rec_own) + one category per
    ``<recorded action>_to_<replayed action>`` (replay - rec_at).
    """
    out = []
    for day in sorted({r["day"] for r in replay}):
        idx = [i for i, r in enumerate(replay) if r["day"] == day]
        total = sum(replay[i]["eur"] - rec_own[i]["eur"] for i in idx)
        cats: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        cats["price_regime"][0] = sum(rec_at[i]["eur"] - rec_own[i]["eur"] for i in idx)
        cats["price_regime"][1] = len(idx) if regime != REGIME_NETTING else 0
        for i in idx:
            key = f"{rec_at[i]['action']}_to_{replay[i]['action']}"
            cats[key][0] += replay[i]["eur"] - rec_at[i]["eur"]
            cats[key][1] += 1
        summed = sum(v[0] for v in cats.values())
        if abs(summed - total) > SUM_TOLERANCE:
            raise ScenarioError("categories do not sum to the daily difference")
        alts = []
        for kind in ("export", "hold"):
            sel = [replay[i] for i in idx if replay[i]["kind"] == kind]
            if sel:
                dec = sum(r["eur"] for r in sel)
                alt = sum(r["alt_eur"] for r in sel)
                alts.append(
                    {
                        "kind": kind,
                        "hours": len(sel),
                        "decision_eur": _round(dec),
                        "alternative_eur": _round(alt),
                        "delta_eur": _round(dec - alt),
                    }
                )
        out.append(
            {
                "day": day,
                "regime": regime,
                "total_delta_eur": _round(total),
                "sum_categories_eur": _round(summed),
                "residual_eur": _round(total - summed),
                "categories": [
                    {"category": k, "hours": int(v[1]), "delta_eur": _round(v[0])}
                    for k, v in sorted(cats.items())
                ],
                "alternatives": alts,
            }
        )
    return out


def run_regime_replay(
    dump: Path,
    days: list[date],
    assumptions: Assumptions,
    *,
    supplier: str = "frank-energie",
    contract: str = "dynamic",
    time_limit_s: float = DEFAULT_TIME_LIMIT_S,
    regimes: tuple[str, ...] = REGIMES,
    allow_unconfirmed_markup: bool = False,
) -> dict[str, Any]:
    a = assumptions
    if not regimes or not set(regimes) <= set(REGIMES):
        raise ScenarioError("regimes must be a non-empty subset of the gate regimes")
    hours = build_hours(dump, days)
    registry = _integration("ems.tariffs.registry").load_bundled()
    rows, assumed = _profile_terms(
        registry, supplier, contract, allow_unconfirmed_markup
    )
    options = _options_from_rows(rows)
    real = [h.start for h in hours]
    shifted = [s + timedelta(days=DATE_SHIFT_DAYS) for s in real]
    assert_regimes(real, shifted)
    # The dump holds the all-in price beta.113 planned with (netting_2026 rules).
    quarter_starts = [
        h.start + timedelta(minutes=15 * k) for h in hours for k in range(4)
    ]
    recorded_prices = [p for h in hours for p in h.market]
    market = _market_from_recorded(recorded_prices, quarter_starts, options)
    prices = {
        REGIME_NETTING: hourly_prices(hours, market, options, 0),
        REGIME_POST_NETTING: hourly_prices(hours, market, options, DATE_SHIFT_DAYS),
    }
    soc0 = min(
        max(a.capacity_kwh * a.start_soc, a.capacity_kwh * a.min_soc),
        a.capacity_kwh * a.max_soc,
    )
    replays: dict[str, list[float]] = {}
    for regime in regimes:
        imp, exp = prices[regime]
        rows = tuple(
            Row(
                timestamp=h.start,
                actual_load_kwh=h.load_kwh,
                actual_pv_kwh=h.pv_kwh,
                import_price_eur_kwh=ip,
                export_price_eur_kwh=xp,
                forecast_load_kwh=h.load_kwh,
                forecast_pv_kwh=h.pv_kwh,
            )
            for h, ip, xp in zip(hours, imp, exp, strict=True)
        )
        digest = hashlib.sha256(
            json.dumps(
                [[r.timestamp.isoformat(), r.import_price_eur_kwh] for r in rows]
            ).encode()
        ).hexdigest()
        outcome = run_replan(
            Bundle(rows=rows, sha256=digest), a, time_limit_s=time_limit_s
        )
        if outcome["results"]["solve_failures"]:
            raise ScenarioError(f"the solver failed in {regime}")
        replays[regime] = [
            h["charge_ac_kwh"] - h["discharge_ac_kwh"] for h in outcome["hours"]
        ]
    recorded = [h.recorded_kwh for h in hours]
    rec_own = trace(a, hours, recorded, *prices[REGIME_NETTING], soc0)
    traces = {
        regime: trace(a, hours, replays[regime], *prices[regime], soc0)
        for regime in regimes
    }
    rec_at = {
        regime: trace(a, hours, recorded, *prices[regime], soc0) for regime in REGIMES
    }
    table = []
    for i, h in enumerate(hours):
        row: dict[str, Any] = {"day": h.day.isoformat(), "hour": h.hour}
        for regime in regimes:
            t = traces[regime][i]
            row[regime] = {
                k: t[k] if k in ("action", "kwh") else _round(t[k])
                for k in ("action", "kwh", "eur", "alt_eur")
            }
            row[regime]["kwh"] = _round(t["kwh"])
        r = rec_own[i]
        row["recorded"] = {
            "action": r["action"],
            "kwh": _round(r["kwh"]),
            "eur": _round(r["eur"]),
            "alt_eur": _round(r["alt_eur"]),
            "eur_post_netting_2027": _round(rec_at[REGIME_POST_NETTING][i]["eur"]),
        }
        table.append(row)
    explanation = [
        e
        for regime in regimes
        for e in explain(regime, traces[regime], rec_own, rec_at[regime])
    ]
    return {
        "hourly_rows": table,
        "explanation": explanation,
        "markup_basis": "unconfirmed_assumed" if assumed else "confirmed",
    }


def selected_regimes(force_regime: str) -> tuple[str, ...]:
    return REGIMES if force_regime == "both" else (force_regime,)


def build_assumptions(
    a: Assumptions,
    days: list[date],
    supplier: str,
    contract: str,
    regimes: tuple[str, ...] = REGIMES,
) -> dict[str, Any]:
    record = a.to_dict()
    record.update(
        {
            "kind": "regime_replay",
            "tariff_regime": list(regimes),
            "date_shift_days": DATE_SHIFT_DAYS,
            "period": {"start": days[0].isoformat(), "end": days[-1].isoformat()},
            "resolution": "hourly_mean_of_four_quarter_prices",
            "market_price_source": "recorded_all_in_price_inverted_to_market",
            "profile": f"{supplier}/{contract}",
            "loop": "tools/simulation/replan (hourly, as on main)",
        }
    )
    return record


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.simulation.scenarios.regime_replay"
    )
    p.add_argument("--dump", type=Path, required=True)
    p.add_argument("--i-confirm-copy", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--days", default="2026-12-26,2026-12-27")
    p.add_argument("--supplier", default="frank-energie")
    p.add_argument("--contract", default="dynamic")
    p.add_argument(
        "--force-regime",
        choices=[*REGIMES, "both"],
        default="both",
        help="regime(s) that get an LP replay (default: both)",
    )
    p.add_argument(
        "--allow-unconfirmed-markup",
        action="store_true",
        help="price an unconfirmed purchase_markup as an assumption "
        "(results.markup_basis = unconfirmed_assumed)",
    )
    p.add_argument("--time-limit-s", type=float, default=DEFAULT_TIME_LIMIT_S)
    asm.add_arguments(p)
    p.set_defaults(forecast_source="perfect")
    return p


def main(argv: list[str] | None = None) -> int:
    ns = parser().parse_args(argv)
    try:
        check_out_path(ns.out)  # before any read or write
        dump = check_dump_path(ns.dump, ns.i_confirm_copy)
        days = parse_days(ns.days)
        regimes = selected_regimes(ns.force_regime)
        a = asm.from_args(ns)
        assumptions = build_assumptions(a, days, ns.supplier, ns.contract, regimes)
        check_sim_output(assumptions)
        results = run_regime_replay(
            dump,
            days,
            a,
            supplier=ns.supplier,
            contract=ns.contract,
            time_limit_s=ns.time_limit_s,
            regimes=regimes,
            allow_unconfirmed_markup=ns.allow_unconfirmed_markup,
        )
        text = json.dumps(assumptions, indent=2, sort_keys=True) + "\n"
        payload = {
            "schema_version": SCHEMA_VERSION,
            "kind": "regime_replay",
            "seed": a.seed,
            "assumptions_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "results": results,
        }
        check_sim_output(payload)
        ns.out.mkdir(parents=True, exist_ok=True)
        (ns.out / "assumptions.json").write_text(text, encoding="utf-8")
        (ns.out / "results.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except (
        AssumptionsError,
        DumpError,
        PrivacyError,
        ReplanError,
        ScenarioError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
