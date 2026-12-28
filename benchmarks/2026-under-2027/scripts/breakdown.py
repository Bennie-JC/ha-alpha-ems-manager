# ruff: noqa: E501  (long prose strings of the generated tables)
"""Cost breakdown, seasons, PV-forecast-error and negative-price effects (EUR).

    python benchmarks/2026-under-2027/scripts/breakdown.py analyse \
        --runs /scratch/bm/breakdown_runs --out benchmarks/2026-under-2027/results/breakdown

``--runs`` is the PRIVATE output of ``breakdown_runs.py`` (per-quarter flows, outside
git). The committed outputs hold euros, ratios and quarter counts only: no energy
totals, no profiles, no entity ids, no paths of private files.

Definitions (all 2027 tariff regime, via ``tariffs_2027.py``):

* ``import_energy_excl_vat`` = sum(import x market price); ``purchase_fee_excl_vat``,
  ``energy_tax_excl_vat`` = per import kWh from the registry regime; ``vat_on_import``
  = 21 % of those three, so the four add up to sum(import x import price).
* ``feed_in_revenue`` = sum(export x export price) (credit; no VAT, no tax).
* ``fixed_fees`` = monthly supplier fee x 12 x days / 365; ``tax_reduction`` =
  registry value x (1 + VAT) x days / 365 (as the integration, simulator.py:315).
* ``wear``: ``runner`` convention = rate x (DC charged + DC discharged) / 2 (S0-S3,
  R); ``joint`` convention = rate x DC discharged (J strategies, as production).
* total = import items - feed-in revenue + fixed fees - tax reduction + wear.
* Seasons are meteorological (winter = Jan, Feb, Dec of 2026; December is partial).
* Negative-price effect (STATIC): the same flows priced with the market price
  floored at 0 in the negative quarters; effect = actual cost - floored cost
  (negative = the negative prices lowered the cost). The strategy is NOT re-run.
* PV-forecast-error effect = S3 total - S3 with the actual PV as PV forecast
  (``S3-pvoracle``; load forecast, prices, reserve, end condition unchanged).
  Months with any KNMI-modelled PV quarter are listed separately.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pickle
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

_HERE = Path(__file__).resolve().parent
_RESULTS = _HERE.parent / "results"
for _p in (str(_HERE), str(_HERE.parents[2])):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402
import strategies as st  # noqa: E402
import tariffs_2027 as t27  # noqa: E402

TZ = ZoneInfo("Europe/Amsterdam")
QPD = 96.0
ITEMS = (
    "import_energy_excl_vat",
    "purchase_fee_excl_vat",
    "energy_tax_excl_vat",
    "vat_on_import",
    "feed_in_revenue",
    "fixed_fees",
    "tax_reduction",
    "wear",
)
SEASON_OF = {
    12: "winter",
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
}
WEAR_MODE = {
    "S0": "runner",
    "S1": "runner",
    "S2": "runner",
    "S3": "runner",
    "S3-pvoracle": "runner",
    "R": "runner",
    "J_causal": "joint",
    "J_perfect_foresight_theoretical": "joint",
}
HEADLINE = (
    "S0",
    "S1",
    "S2",
    "S3",
    "J_causal",
    "R",
    "J_perfect_foresight_theoretical",
)
OFFICIAL_FILES = {
    "S0": ("reference.json", "S0"),
    "S1": ("reference.json", "S1"),
    "S2": ("reference.json", "S2"),
    "R": ("reference.json", "R"),
    "S3": ("s3.json", "S3"),
    "J_causal": ("joint.json", "J_causal"),
    "J_perfect_foresight_theoretical": (
        "joint.json",
        "J_perfect_foresight_theoretical",
    ),
}
ENTITY_ID = re.compile(r"\b(sensor|binary_sensor|switch|number)\.[a-z0-9_]+")
SUM_TOL_EUR = 0.01


# ------------------------------------------------------------------ pure core


def price_parts(regime) -> dict:
    """Per-kWh pieces of the import price, read back from the tariff module."""
    ref = dt.datetime(2026, 6, 1, 12, tzinfo=TZ)
    q0, q1 = t27.price_quarters([0.0, 1.0], [ref, ref], regime)
    vat = regime.vat
    slope = q1.import_price - q0.import_price
    if abs(slope - (1.0 + vat)) > 1e-9:
        raise ValueError(f"import price is not market x (1 + VAT): slope {slope}")
    tax = regime.energy_tax_excl
    fee = q0.import_price / (1.0 + vat) - tax
    return {"vat": vat, "energy_tax_excl": tax, "purchase_fee_excl": fee}


def wear_eur(cal, charge, discharge, mode: str) -> float:
    dc_in = sum(charge) * cal.eff_charge
    dc_out = sum(discharge) / cal.eff_discharge
    if mode == "runner":
        return cal.wear_eur_per_dc_kwh * (dc_in + dc_out) / 2.0
    if mode == "joint":
        return cal.wear_eur_per_dc_kwh * dc_out
    raise ValueError(f"unknown wear mode {mode!r}")


def decompose(tr, market, prices, parts, fixed, cal, mode, n=None) -> dict:
    """Cost items (EUR) of the quarters of ``tr``; ``prices`` aligned with them.

    ``tr``: mapping with ``imp``, ``exp``, ``charge``, ``discharge`` (kWh per
    quarter). ``fixed``: ``tariffs_2027.FixedItems``. Raises when a quarter's import
    price does not equal (market + fee + tax) x (1 + VAT).
    """
    n = len(tr["imp"]) if n is None else n
    if not (len(market) == len(prices) == n == len(tr["exp"])):
        raise ValueError("flows, market and prices must cover the same quarters")
    vat, tax, fee = parts["vat"], parts["energy_tax_excl"], parts["purchase_fee_excl"]
    energy = fee_sum = tax_sum = vat_sum = revenue = 0.0
    for i, e, m, p in zip(tr["imp"], tr["exp"], market, prices, strict=True):
        base = m + fee + tax
        if abs(p.import_price - base * (1.0 + vat)) > 1e-9:
            raise ValueError("import price does not follow the 2027 decomposition")
        energy += i * m
        fee_sum += i * fee
        tax_sum += i * tax
        vat_sum += i * base * vat
        revenue += e * p.export_price
    days = n / QPD
    items = {
        "import_energy_excl_vat": energy,
        "purchase_fee_excl_vat": fee_sum,
        "energy_tax_excl_vat": tax_sum,
        "vat_on_import": vat_sum,
        "feed_in_revenue": revenue,
        "fixed_fees": (fixed.fixed_monthly_eur + fixed.feed_in_fixed_month_eur)
        * 12.0
        * days
        / 365.0,
        "tax_reduction": fixed.tax_reduction_eur_year * days / 365.0,
        "wear": wear_eur(cal, tr["charge"], tr["discharge"], mode),
    }
    return {**items, "total": total_of(items)}


def total_of(items: dict) -> float:
    return (
        items["import_energy_excl_vat"]
        + items["purchase_fee_excl_vat"]
        + items["energy_tax_excl_vat"]
        + items["vat_on_import"]
        - items["feed_in_revenue"]
        + items["fixed_fees"]
        - items["tax_reduction"]
        + items["wear"]
    )


def add_items(rows: list[dict]) -> dict:
    out = {k: sum(r[k] for r in rows) for k in ITEMS}
    return {**out, "total": total_of(out)}


def negative_price_effect(tr, market, prices, prices_floored) -> dict:
    """Static effect of the negative-market quarters on one strategy (EUR)."""
    neg = [i for i, m in enumerate(market) if m < 0]

    def var(ps):
        return sum(
            tr["imp"][i] * ps[i].import_price - tr["exp"][i] * ps[i].export_price
            for i in neg
        )

    actual, floored = var(prices), var(prices_floored)
    return {
        "negative_quarters": len(neg),
        "quarters_importing": sum(1 for i in neg if tr["imp"][i] > 1e-9),
        "quarters_exporting": sum(1 for i in neg if tr["exp"][i] > 1e-9),
        "variable_cost_in_negative_quarters_eur": actual,
        "variable_cost_if_market_floored_at_zero_eur": floored,
        "effect_eur": actual - floored,
    }


def slice_trace(tr, a, b) -> dict:
    return {k: tr[k][a:b] for k in ("imp", "exp", "charge", "discharge")}


def month_season(month: str) -> str:
    return SEASON_OF[int(month[5:7])]


# ------------------------------------------------------------------ analysis


def analyse(payload: dict, cal, regime=None) -> dict:
    """Everything the committed files show, from the private traces."""
    regime = regime or t27.load_regime()
    fixed = t27.fixed_items(regime)
    parts = price_parts(regime)
    starts = [dt.datetime.fromisoformat(s).astimezone(TZ) for s in payload["starts"]]
    market = payload["market"]
    prices = t27.price_quarters(market, starts, regime)
    floored = t27.price_quarters([max(m, 0.0) for m in market], starts, regime)
    months = payload["months"]
    traces = payload["traces"]
    n_all = len(market)
    out = {"strategies": {}, "months": [m["month"] for m in months]}
    month_info = [
        {
            "month": m["month"],
            "season": month_season(m["month"]),
            "quarters": m["n"],
            "modelled_quarters": m["modelled_quarters"],
            "kind": "modelled (KNMI-based PV and load)"
            if m["modelled_quarters"] == m["n"]
            else "partly modelled (KNMI-based PV and load)"
            if m["modelled_quarters"]
            else "measured",
        }
        for m in months
    ]
    out["month_info"] = month_info
    for name, tr in traces.items():
        mode = WEAR_MODE[name]
        annual = decompose(tr, market, prices, parts, fixed, cal, mode, n_all)
        by_month = {}
        for m in months:
            a, b = m["start"], m["start"] + m["n"]
            by_month[m["month"]] = decompose(
                slice_trace(tr, a, b), market[a:b], prices[a:b], parts, fixed, cal, mode
            )
        seasons = {}
        for s in ("winter", "spring", "summer", "autumn"):
            rows = [by_month[m["month"]] for m in month_info if m["season"] == s]
            if rows:
                seasons[s] = add_items(rows)
        month_sum = add_items(list(by_month.values()))
        out["strategies"][name] = {
            "wear_convention": mode,
            "annual": annual,
            "months": by_month,
            "seasons": seasons,
            "sum_of_months_total": month_sum["total"],
            "negative_prices": negative_price_effect(tr, market, prices, floored),
        }
    out["price_parts"] = {
        "vat": parts["vat"],
        "energy_tax_excl_vat_eur_kwh": parts["energy_tax_excl"],
        "purchase_fee_excl_vat_eur_kwh": parts["purchase_fee_excl"],
        "fixed_monthly_incl_vat_eur": fixed.fixed_monthly_eur,
        "tax_reduction_incl_vat_eur_year": fixed.tax_reduction_eur_year,
        "tax_reduction_excl_vat_eur_year": fixed.tax_reduction_excl_vat_eur_year,
    }
    out["negative_price_quarters_in_trace"] = sum(1 for m in market if m < 0)
    out["quarters_in_trace"] = n_all
    out["days_in_trace"] = round(n_all / QPD, 2)
    if "S3" in out["strategies"] and "S3-pvoracle" in out["strategies"]:
        out["pv_forecast_error"] = pv_error(out, month_info)
    return out


def pv_error(out: dict, month_info: list[dict]) -> dict:
    a, b = out["strategies"]["S3"], out["strategies"]["S3-pvoracle"]
    per = []
    for mi in month_info:
        m = mi["month"]
        per.append(
            {
                "month": m,
                "kind": mi["kind"],
                "s3_total_eur": a["months"][m]["total"],
                "s3_pv_oracle_total_eur": b["months"][m]["total"],
                "effect_eur": a["months"][m]["total"] - b["months"][m]["total"],
            }
        )
    modelled = [p for p in per if p["kind"] != "measured"]
    measured = [p for p in per if p["kind"] == "measured"]
    return {
        "definition": "S3 total minus S3 with the actual PV as PV forecast (EUR; "
        "positive = the PV forecast error costs money). Static comparison of two "
        "full runs, same end SoC condition; non-official variant for S3-pvoracle.",
        "months": per,
        "measured_months_effect_eur": sum(p["effect_eur"] for p in measured),
        "modelled_months_effect_eur": sum(p["effect_eur"] for p in modelled),
        "whole_trace_effect_eur": a["annual"]["total"] - b["annual"]["total"],
        "s3_pv_oracle_total_eur": b["annual"]["total"],
    }


def official_check(out: dict, results_dir: Path) -> dict:
    """Compare every headline total with the committed official result files."""
    check = {}
    for name, (fname, key) in OFFICIAL_FILES.items():
        if name not in out["strategies"]:
            continue
        data = json.loads((results_dir / fname).read_text())
        official = data["annual"]["totals"][key]["total_cost_eur"]
        mine = out["strategies"][name]["annual"]["total"]
        check[name] = {
            "official_total_eur": official,
            "breakdown_total_eur": mine,
            "diff_eur": mine - official,
            "months_sum_diff_eur": out["strategies"][name]["sum_of_months_total"]
            - mine,
        }
    return check


# ------------------------------------------------------------------ tariff table


NOT_SHOWN = "not shown"  # effect left out on purpose (it would reveal a volume)


def uncertainty_effects(imp_total, exp_total, days, parts, fixed) -> dict:
    """EUR effect on one strategy trace of each uncertain tariff item.

    Positive = the strategy gets more expensive than in the benchmark.
    ``imp_total``/``exp_total`` are the trace's energy sums (kWh, private; only
    the euro results leave this function).
    """
    fee_incl = parts["purchase_fee_excl"] * (1.0 + parts["vat"])
    published = 0.0182  # EUR/kWh, as published by Frank (basis not stated)
    year = days / 365.0
    return {
        "purchase_fee_is_excl_vat": imp_total
        * (published * (1.0 + parts["vat"]) - fee_incl),
        "purchase_fee_rounding_0.0182": imp_total * (published - fee_incl),
        "fixed_fee_7.00_instead_of_7.25": (7.00 - fixed.fixed_monthly_eur) * 12 * year,
        "feed_in_fee_rounding_0.0182": -exp_total * (published - fee_incl),
        # No feed-in cost effect: it is linear in exp_total, so a EUR figure for
        # a stated cost per kWh would reveal the yearly export (D-0488).
        "tax_reduction_without_vat": (
            fixed.tax_reduction_eur_year - fixed.tax_reduction_excl_vat_eur_year
        )
        * year,
    }


TARIFF_ROWS = (
    (
        "Energy tax, 0-2 900 kWh band (and the 2 901-10 000 band, same value)",
        "0.08802 EUR/kWh excl. VAT",
        "official",
        "Ministry of Finance, 'Belangrijkste wijzigingen belastingen 2027' v1.0, table 8: "
        "https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/"
        "069a9693-c0ec-4c94-ac6e-249532632171 ; secondary: "
        "https://www.vattenfall.nl/grootzakelijk/energiebelasting/tarieven/",
        None,
        "The primary PDF could not be read as text by the research; the value is "
        "confirmed by the registry quote and several secondary sources.",
    ),
    (
        "Tax reduction per connection",
        "519.58 EUR/year excl. VAT; benchmark credits x 1.21 = 628.69",
        "official value; VAT on it is a model choice as the integration "
        "(`ems/comparison/simulator.py:315`)",
        "Same PDF, par. 3.1.1 and table 35; secondary: https://checklijn.nl/gids/energiebelasting-2027",
        "tax_reduction_without_vat",
        "Effect shown if the reduction were credited without the VAT surcharge.",
    ),
    (
        "VAT",
        "21 %",
        "official",
        "Standard rate (registry, no URL)",
        None,
        "",
    ),
    (
        "End of net metering (saldering)",
        "1 January 2027",
        "official",
        "Rijksoverheid 'Salderingsregeling stopt in 2027'; "
        "https://www.frankenergie.nl/nl/kennisbank/zonnepanelen/terugleververgoeding",
        None,
        "Modelled: no netting, exports are paid at the feed-in price.",
    ),
    (
        "Frank purchase fee (import)",
        "0.01815 EUR/kWh incl. VAT (0.0150 excl.)",
        "ASSUMPTION: published now (0.0182, VAT basis not stated), no 2027 sheet",
        "https://www.frankenergie.nl/nl/bang-voor-dynamisch5 ; "
        "https://www.frankenergie.nl/nl/dynamisch-energiecontract/dynamisch-energiecontract-vergelijken "
        "(table 'bijgewerkt april 2026')",
        "purchase_fee_is_excl_vat",
        "Effect shown for the risk that 0.0182 is excl. VAT. The rounding "
        "0.0182 vs 0.01815 is a separate small effect (see below).",
    ),
    (
        "Frank fixed supply fee",
        "7.25 EUR/month incl. VAT",
        "ASSUMPTION: sources disagree (7.00 on one page, 7.25 on another)",
        "https://www.frankenergie.nl/nl/bang-voor-dynamisch5 ; "
        "https://selectra.nl/energie/energieleverancier/frank-energie/tarieven/dynamisch",
        "fixed_fee_7.00_instead_of_7.25",
        "Effect shown if the fee is 7.00 (negative = cheaper).",
    ),
    (
        "Frank feed-in fee",
        "max(market + 0.01815; 0.5 x market) per kWh, no VAT or energy tax",
        "published (Frank, page last edited 14-12-2026); the 50 % floor is statutory for 2027-2029",
        "https://www.frankenergie.nl/nl/kennisbank/zonnepanelen/terugleververgoeding",
        "feed_in_fee_rounding_0.0182",
        "Effect shown for the rounding 0.0182 vs 0.01815 on exports.",
    ),
    (
        "Feed-in costs (variable or fixed)",
        "0",
        "ASSUMPTION: not found officially for dynamic contracts",
        "https://www.frankenergie.nl/nl/kennisbank/zonnepanelen/terugleververgoeding ; "
        "https://selectra.nl/energie/energieleverancier/frank-energie/tarieven/dynamisch",
        NOT_SHOWN,
        "Effect not shown: it is proportional to the exported energy, so a euro "
        "figure for any stated cost per kWh would reveal the yearly export "
        "(household data). Not recomputed.",
    ),
    (
        "Frank feed-in bonus (about 15 % when Frank controls the inverter)",
        "not in the benchmark",
        "published, deliberately not modelled (conflicts with an own EMS)",
        "https://www.frankenergie.nl/nl/kennisbank/zonnepanelen/terugleververgoeding",
        None,
        "Would only add revenue.",
    ),
    (
        "Network costs (fixed and capacity tariff)",
        "not modelled",
        "not modelled: regional, equal for every strategy",
        "n/a",
        None,
        "No effect on the comparison between strategies.",
    ),
)


def render_tariffs(effects: dict[str, dict], days: float, parts: dict) -> str:
    s0, s3 = effects["S0"], effects["S3"]
    lines = [
        "# 2027 tariff table: value, status, source and effect of the uncertainty",
        "",
        "Values come from the tariff registry through `scripts/tariffs_2027.py` and "
        "from the tariff research of 27 December 2026 (a report with sources; the "
        "registry is not changed here). `official` = published for 2027; "
        "`ASSUMPTION` = not published for 2027 or sources disagree.",
        "",
        f"Effect columns: EUR on the whole trace ({days:.2f} days, about one year) if "
        "the item were different as described, for S0 (no battery) and S3 (planner "
        "beta.113). Positive = costs more than the benchmark figure. Static: the "
        "strategy flows are not re-run. S3 = 827.42 EUR and S0 = 1203.25 EUR are the "
        "official totals the effects refer to.",
        "",
        "| Item | Value in the benchmark | Status | Source | Effect S0 (EUR) | "
        "Effect S3 (EUR) | Note |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for item, value, status, source, key, note in TARIFF_ROWS:
        if key in (None, NOT_SHOWN):
            e0 = e3 = "none" if key is None else NOT_SHOWN
        else:
            e0, e3 = f"{s0[key]:+.2f}", f"{s3[key]:+.2f}"
        lines.append(
            f"| {item} | {value} | {status} | {source} | {e0} | {e3} | {note} |"
        )
    lines += [
        "",
        "Derived per-kWh pieces in the benchmark (from the registry): energy tax "
        f"{parts['energy_tax_excl']:.5f} EUR/kWh excl. VAT, purchase fee "
        f"{parts['purchase_fee_excl']:.5f} EUR/kWh excl. VAT, VAT {parts['vat']:.0%}; "
        "import price = (market + fee + tax) x 1.21.",
        "",
        "Largest single risk: the VAT basis of the purchase fee (row 5); it moves "
        "every strategy in the same direction, so the ranking of the strategies "
        "does not change.",
        "",
    ]
    return "\n".join(lines)


def render_sources(payload: dict, cc: dict) -> str:
    months = payload["months"]
    n_all = sum(m["n"] for m in months)
    n_mod = sum(m["modelled_quarters"] for m in months)
    fc, ld = cc["frank_comparison"], cc["late_december"]
    ec = ld["energy_charts_quarters_per_local_day"]
    return "\n".join(
        [
            "# Price and input sources: origin, measured or simulated, cross-check",
            "",
            "## Series",
            "",
            "| Series | Source | Measured / simulated | Cross-check or note |",
            "|---|---|---|---|",
            "| NL day-ahead market price, quarter-hour, 2026 | energy-charts.info "
            "(Fraunhofer ISE, from Bundesnetzagentur / SMARD.de, CC BY 4.0), "
            "`prices/prices_nl_2026_q.csv`, 34 656 rows | measured (published market "
            "result); no quarter is filled or simulated, no nulls | Frank Energie public "
            "GraphQL `marketPrice`, see below |",
            "| Second price source | Frank Energie public GraphQL (no login) | measured | "
            "used only for the cross-check |",
            "| Consumer import and export price (2027 regime) | computed by "
            "`scripts/tariffs_2027.py` from the registry on the 2026 market prices | "
            "simulated regime (2027 rules applied to 2026 prices) | decomposition "
            "checked per quarter in `scripts/breakdown.py` |",
            f"| PV and house load per quarter, trace start to the first measured quarter "
            f"| KNMI De Bilt hourly weather plus a fit on measured days "
            f"(`scripts/model_gap.py`) | simulated (KNMI-based): {n_mod} of {n_all} "
            "quarters | cross-validated in the gap model report; the months are listed "
            "separately in `breakdown.md` |",
            f"| PV and house load per quarter, from the first measured quarter "
            f"| Home Assistant long-term statistics (hourly), split to quarters "
            f"(`scripts/disaggregate.py`) | measured: {n_all - n_mod} of {n_all} "
            "quarters (hourly values split by a solar-weight profile) | "
            "battery counters start the same day; the hourly split is an assumption |",
            "| Boiler energy (joint strategies only) | same statistics | measured from "
            "the first boiler quarter; before that inside the base load | see "
            "`results/joint.md` |",
            "| Weather (KNMI station 260) | KNMI hourly data | measured; the file ends "
            "2 days before the trace end, so the last days are not in the fit | "
            "`weather/FETCH.md` |",
            "",
            "## Cross-check against a second public source",
            "",
            f"Frank Energie `marketPrice` (excl. VAT) against the committed CSV, "
            f"quarter by quarter, tolerance {fc['tolerance_eur_kwh']} EUR/kWh, on days "
            "that differ from the 14 days of `prices/FETCH.md`: the 15th of every month "
            "and the last 14 days of the dataset (DST days are in FETCH.md).",
            "",
            f"- Days answered: {fc['days_answered']} of {fc['days_requested']}.",
            f"- Quarters compared: {fc['quarters_compared']}.",
            f"- Quarters outside the tolerance: {fc['quarters_outside_tolerance']}.",
            f"- Largest absolute difference seen: "
            f"{fc['max_abs_difference_within_tolerance_eur_kwh']} EUR/kWh.",
            "- Together with FETCH.md the dataset is now checked on 39 days; "
            "result: no differences.",
            "- ENTSO-E was not queried (a token is required; the script never reads "
            "credentials). Frank is the second source that is reachable without "
            "credentials. Note that Frank's market price may derive from the same "
            "day-ahead auction, so this checks transcription and timing, not the "
            "auction itself.",
            "",
            "Raw result: `price_crosscheck.json` (script `scripts/price_crosscheck.py`).",
            "",
            "## The last December days",
            "",
            "- The price dataset ends 2026-12-27 23:45 local; the benchmark trace ends "
            "at the last measured quarter of 2026-12-27 (15:45 UTC, the official trace "
            "end). 361 days of prices, 360.71 days simulated.",
            "- 28-31 December are NOT in the dataset and nothing was extrapolated or "
            "filled: the results cover 1 January to 27 December only and are not scaled "
            "to a full year.",
            f"- Re-check at the time of this analysis: energy-charts lists "
            f"{ec.get('2026-12-28', 0)} quarters for 28 December and none for "
            "29-31 December. The CSV was not extended (the dataset is not changed "
            "here); rerunning `fetch_prices.py` with `--end 2026-12-28` would add that "
            "day.",
            "- Because the trace ends on a hard SoC condition (end = start), the cut "
            "does not leave an open battery position in the official totals.",
            "",
        ]
    )


# ------------------------------------------------------------------ output


def guard(obj) -> None:
    """Refuse an entity id, a private path or an energy (kWh) key in a committed file."""
    text = json.dumps(obj)
    if ENTITY_ID.search(text) or "/scratch" in text or "/inputs" in text:
        raise ValueError("private identifier or path in the output")
    keys: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                keys.append(str(k))
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    bad = [k for k in keys if "kwh" in k.lower() and not k.lower().endswith("eur_kwh")]
    if bad:
        raise ValueError(f"energy keys in the output: {bad[:3]}")


def _f(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ")


def render(result: dict, meta: dict) -> str:
    st_ = result["strategies"]
    names = [n for n in HEADLINE if n in st_]
    lines = [
        "# Cost breakdown, seasons, PV forecast error and negative prices",
        "",
        "Single trace 2026-01-01 to the official trace end "
        f"({result['days_in_trace']} days), 2027 tariff regime, hard end SoC = start "
        "(`--end-soc-frac 0.5`) where a strategy plans the battery. EUR. Totals equal "
        "the official figures of `results/combined.md` (check below). Scripts: "
        "`scripts/breakdown_runs.py` (traces, private) and `scripts/breakdown.py "
        "analyse`. Definitions in the docstring of `breakdown.py`.",
        "",
        "S1 and S2 produce the same trace here (identical figures).",
        "",
        "## Cost breakdown per strategy (EUR, whole trace)",
        "",
        "Positive = cost; feed-in revenue and tax reduction are credits (shown as "
        "positive amounts and subtracted).",
        "",
        "| Strategy | Import energy (excl VAT) | Purchase fee (excl VAT) | Energy tax "
        "(excl VAT) | VAT on import | Feed-in revenue | Fixed fees | Tax reduction "
        "(incl VAT) | Wear | Total | Official total | Diff |",
        "|---|" + "---:|" * 11,
    ]
    off = result["official_check"]
    for n in names:
        a = st_[n]["annual"]
        o = off[n]
        lines.append(
            f"| {n} | "
            + " | ".join(_f(a[k]) for k in ITEMS)
            + f" | {_f(a['total'])} | {_f(o['official_total_eur'])} | "
            f"{o['diff_eur']:+.4f} |"
        )
    lines += [
        "",
        "Wear convention: runner (S0-S3, R) or joint (J_*); see the docstring.",
        "",
        "## Per season (net cost, EUR)",
        "",
        "Meteorological seasons of the 2026 trace; winter = Jan, Feb and (partial) "
        "Dec.",
        "",
        "| Season | " + " | ".join(names) + " |",
        "|---|" + "---:|" * len(names),
    ]
    for s in ("winter", "spring", "summer", "autumn"):
        if any(s not in st_[n]["seasons"] for n in names):
            continue
        lines.append(
            f"| {s} | "
            + " | ".join(_f(st_[n]["seasons"][s]["total"]) for n in names)
            + " |"
        )
    lines += [
        "",
        "## Per month (net cost, EUR)",
        "",
        "`modelled` = the month has KNMI-modelled PV and load quarters (`partly` = some).",
        "",
        "| Month | Basis | " + " | ".join(names) + " |",
        "|---|---|" + "---:|" * len(names),
    ]
    for mi in result["month_info"]:
        basis = (
            "modelled"
            if mi["modelled_quarters"] == mi["quarters"]
            else "partly modelled"
            if mi["modelled_quarters"]
            else "measured"
        )
        lines.append(
            f"| {mi['month']} | {basis} | "
            + " | ".join(_f(st_[n]["months"][mi["month"]]["total"]) for n in names)
            + " |"
        )
    pe = result.get("pv_forecast_error")
    if pe:
        lines += [
            "",
            "## Effect of the PV forecast error (S3, EUR)",
            "",
            pe["definition"],
            "",
            "| Month | Basis | S3 | S3 with actual PV | Effect |",
            "|---|---|---:|---:|---:|",
        ]
        for p in pe["months"]:
            lines.append(
                f"| {p['month']} | {p['kind']} | {_f(p['s3_total_eur'])} | "
                f"{_f(p['s3_pv_oracle_total_eur'])} | {p['effect_eur']:+.2f} |"
            )
        lines += [
            "",
            f"- Measured months: {pe['measured_months_effect_eur']:+.2f} EUR.",
            f"- KNMI-modelled (partly) months, listed separately: "
            f"{pe['modelled_months_effect_eur']:+.2f} EUR. There the 'actual' PV is "
            "itself a model value, so this is an indication only.",
            f"- Whole trace: {pe['whole_trace_effect_eur']:+.2f} EUR "
            f"(S3-pvoracle total {_f(pe['s3_pv_oracle_total_eur'])} EUR, NOT official: "
            "a what-if with knowledge of the future PV).",
        ]
    lines += [
        "",
        "## Effect of negative prices (static, EUR)",
        "",
        f"{result['negative_price_quarters_in_trace']} of {result['quarters_in_trace']} "
        "quarters have a negative market price. Effect = cost of those quarters at the "
        "actual prices minus the cost of the same flows with the market price floored "
        "at 0 (negative = the negative prices lowered the cost). The strategies are not "
        "re-run, so a strategy that would behave differently without negative prices "
        "is not captured.",
        "",
        "| Strategy | Quarters importing | Quarters exporting | Cost in negative "
        "quarters | Same flows, floored at 0 | Effect |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for n in names:
        q = st_[n]["negative_prices"]
        lines.append(
            f"| {n} | {q['quarters_importing']} | {q['quarters_exporting']} | "
            f"{_f(q['variable_cost_in_negative_quarters_eur'])} | "
            f"{_f(q['variable_cost_if_market_floored_at_zero_eur'])} | "
            f"{q['effect_eur']:+.2f} |"
        )
    lines += [
        "",
        "## Inputs",
        "",
        f"- Calibration `config/calibration.2026.json` sha256 `{meta['calibration_sha256']}`.",
        f"- Price dataset sha256 `{meta['prices_sha256']}`.",
        f"- Bundle (private, KNMI-merged, cut at the official trace end, EV column "
        f"zeroed as the official joint run requires) sha256 `{meta['bundle_sha256']}`.",
        f"- S3 planner commit `{meta['planner_sha']}`, end SoC fraction "
        f"{meta['end_soc_frac']}.",
        "",
        "Rerun: `breakdown_runs.py --bundle <bundle> --out <private dir>` then "
        "`breakdown.py analyse --runs <private dir> --out results/breakdown`.",
        "",
    ]
    return "\n".join(lines)


def docs(args) -> int:
    """Write tariffs_2027.md and price_sources.md next to the breakdown."""
    runs, out = Path(args.runs), Path(args.out)
    with (runs / "traces.pkl").open("rb") as fh:
        payload = pickle.load(fh)  # private file written by breakdown_runs.py
    regime = t27.load_regime()
    fixed, parts = t27.fixed_items(regime), price_parts(regime)
    days = len(payload["market"]) / QPD
    effects = {
        n: uncertainty_effects(
            sum(payload["traces"][n]["imp"]),
            sum(payload["traces"][n]["exp"]),
            days,
            parts,
            fixed,
        )
        for n in ("S0", "S3")
    }
    cc = json.loads((out / "price_crosscheck.json").read_text())
    texts = {
        "tariffs_2027.md": render_tariffs(effects, days, parts),
        "price_sources.md": render_sources(payload, cc),
    }
    for name, text in texts.items():
        guard({"t": text})
        (out / name).write_text(text)
    rounded = {n: {k: round(v, 2) for k, v in e.items()} for n, e in effects.items()}
    (out / "tariff_effects.json").write_text(json.dumps(rounded, indent=2) + "\n")
    print("wrote", ", ".join(texts))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    an = sub.add_parser("analyse")
    an.add_argument("--runs", required=True)
    an.add_argument("--out", required=True)
    an.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    dc = sub.add_parser("docs")
    dc.add_argument("--runs", required=True)
    dc.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "docs":
        return docs(args)
    runs = Path(args.runs)
    with (runs / "traces.pkl").open("rb") as fh:
        payload = pickle.load(fh)  # private file written by breakdown_runs.py
    meta = json.loads((runs / "meta.json").read_text())
    cal = st.load_calibration(cs.canonical(args.calibration))  # outside git
    result = analyse(payload, cal)
    result["official_check"] = official_check(result, _RESULTS)
    result["inputs"] = {
        k: meta[k]
        for k in ("calibration_sha256", "prices_sha256", "bundle_sha256", "planner_sha")
    }
    worst = max(abs(v["diff_eur"]) for v in result["official_check"].values())
    result["max_abs_diff_to_official_eur"] = worst
    result["items_sum_check"] = {
        n: abs(
            sum(
                (-1 if k in ("feed_in_revenue", "tax_reduction") else 1)
                * s["annual"][k]
                for k in ITEMS
            )
            - s["annual"]["total"]
        )
        for n, s in result["strategies"].items()
    }
    guard(result)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "breakdown.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "breakdown.md").write_text(render(result, meta))
    print(f"max |breakdown - official| = {worst:.4f} EUR")
    return 0 if worst <= SUM_TOL_EUR else 1


if __name__ == "__main__":
    sys.exit(main())
