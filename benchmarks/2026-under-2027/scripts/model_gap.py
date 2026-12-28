"""Model house load and PV for the period without measured data.

The home has no measured statistics before the first row of the measured
bundle (the battery was commissioned around 2026-03-12). The benchmark
simulates the battery itself, so the modelled period only needs ``house_load``
and ``pv`` per quarter. Method (details in the README):

* house load per local day = ``a + b * HDD`` (heating degree days, base 18 C,
  from the KNMI hourly temperature), spread over the hours with a profile per
  (workday/weekend, local hour);
* PV per hour = ``k * global radiation`` (KNMI ``Q``, J/cm2), through the origin;
* the parameters are fitted on the measured full local days with a higher
  weight for the cold days (Nov, Dec, March after the 12th);
* leave-one-month-out cross-validation gives the real error per month;
* every modelled quarter has ``simulated=1`` in the merged bundle.

Commands (private bundle and out-dir outside git)::

    python model_gap.py fetch --out /scratch/knmi/knmi_260.csv
    python model_gap.py run --bundle OUT/bundle_15min.csv \
        --weather /scratch/knmi/knmi_260.csv --out /scratch/model \
        [--modelled include|exclude]

Standard library only. Output: ``bundle_model_15min.csv`` and
``model_report.json`` (aggregates only, checked against the privacy allow-list).
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from build_bundle import COLUMNS, DEFAULT_TZ, temp_at  # noqa: E402
from disaggregate import (  # noqa: E402
    DEFAULT_LAT,
    DEFAULT_LON,
    QUARTER,
    flat_weights,
    solar_weights,
    split_hour,
)

from tools.simulation.privacy import (  # noqa: E402
    PrivacyError,
    check_out_path,
    check_sim_output,
    inside_git_tree,
    sha256_file,
)

SCHEMA_VERSION = 1
HOUR = timedelta(hours=1)
HDD_BASE_C = 18.0
COLD_WEIGHT = 3.0
KNMI_URL = "https://www.daggegevens.knmi.nl/klimatologie/uurgegevens"
KNMI_STATION = 260  # De Bilt
# 2026-01-01 00:00 local (Europe/Amsterdam), so January is a complete local month.
DEFAULT_GAP_START = "2025-12-31T23:00:00Z"
MERGED_COLUMNS = (*COLUMNS, "simulated")
WEATHER_HEADER = ("timestamp_utc", "temp_c", "radiation_jcm2")


class ModelError(ValueError):
    """The model cannot be fitted or the merge would be unsafe."""


# ---------------------------------------------------------------- KNMI


def parse_knmi(text: str) -> dict[datetime, tuple[float, float]]:
    """KNMI ``uurgegevens`` text -> hour start (UTC) -> (temp C, radiation J/cm2).

    Lines: ``STN,YYYYMMDD,HH,T,Q`` (comma separated, padded with spaces). ``#``
    lines are comments. ``HH`` is the hour-ending 1..24 (UTC); ``T`` is in 0.1 C;
    ``Q`` is the global radiation over that hour in J/cm2. A row with an empty or
    unparsable T or Q is skipped (the fit then ignores that hour).
    """
    out: dict[datetime, tuple[float, float]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            day = datetime.strptime(parts[1], "%Y%m%d").replace(tzinfo=UTC)
            hh = int(parts[2])
            temp = int(parts[3]) / 10.0
            rad = float(parts[4])
        except ValueError:
            continue
        if not 1 <= hh <= 24 or rad < 0:
            continue
        out[day + timedelta(hours=hh - 1)] = (temp, rad)
    return out


def write_weather(path: Path, wx: dict[datetime, tuple[float, float]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(WEATHER_HEADER)
        for h in sorted(wx):
            w.writerow(
                [h.strftime("%Y-%m-%dT%H:%M:%SZ"), f"{wx[h][0]:.1f}", f"{wx[h][1]:.2f}"]
            )


def read_weather_csv(path: Path) -> dict[datetime, tuple[float, float]]:
    out: dict[datetime, tuple[float, float]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                stamp = datetime.fromisoformat(
                    row["timestamp_utc"].replace("Z", "+00:00")
                )
                out[stamp.astimezone(UTC)] = (
                    float(row["temp_c"]),
                    float(row["radiation_jcm2"]),
                )
            except (KeyError, ValueError):
                continue
    return out


def fetch_knmi(start: str, end: str, out: Path, station: int = KNMI_STATION) -> dict:
    """Download KNMI hourly T and Q and write a weather CSV plus a manifest.

    ``start`` and ``end`` are ``YYYYMMDDHH`` (hour-ending, UTC, as KNMI wants).
    The CSV is not committed; the manifest (sha256, rows, period) is enough.
    """
    if inside_git_tree(out):
        raise PrivacyError("--out must not be inside a git tree")
    body = urllib.parse.urlencode(
        {"start": start, "end": end, "stns": station, "vars": "T:Q"}
    ).encode()
    req = urllib.request.Request(KNMI_URL, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        text = resp.read().decode("utf-8", "replace")
    wx = parse_knmi(text)
    if not wx:
        raise ModelError("KNMI returned no usable rows")
    out.parent.mkdir(parents=True, exist_ok=True)
    write_weather(out, wx)
    manifest = {
        "source": KNMI_URL,
        "licence": "KNMI open data (CC BY 4.0)",
        "station": station,
        "variables": "T (0.1 C -> C), Q (J/cm2)",
        "request": {"start": start, "end": end},
        "fetched_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rows": len(wx),
        "first_hour_utc": min(wx).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_hour_utc": max(wx).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "csv_sha256": sha256_file(out),
    }
    out.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


# ---------------------------------------------------------------- data


def read_bundle_hours(
    path: Path,
) -> tuple[dict[datetime, tuple[float, float]], datetime]:
    """Measured bundle -> full hours (4 quarters): (pv, load), first quarter."""
    acc: dict[datetime, list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
    first: datetime | None = None
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames and "simulated" in reader.fieldnames:
            raise ModelError("bundle already has a 'simulated' column")
        for row in reader:
            ts = datetime.fromisoformat(
                row["timestamp"].replace("Z", "+00:00")
            ).astimezone(UTC)
            first = ts if first is None or ts < first else first
            if row["pv_kwh"] == "" or row["house_load_kwh"] == "":
                continue
            slot = acc[ts.replace(minute=0, second=0, microsecond=0)]
            slot[0] += float(row["pv_kwh"])
            slot[1] += float(row["house_load_kwh"])
            slot[2] += 1
    if first is None:
        raise ModelError("bundle has no rows")
    return {h: (v[0], v[1]) for h, v in acc.items() if v[2] == 4}, first


def is_cold(day: date) -> bool:
    """Heating-dominated days that get extra weight: Nov, Dec, March after the 12th."""
    return day.month in (11, 12) or (day.month == 3 and day.day > 12)


def local_day(hour: datetime, tz: ZoneInfo) -> date:
    return hour.astimezone(tz).date()


def day_hdd(temps: list[float]) -> float:
    return max(0.0, HDD_BASE_C - sum(temps) / len(temps))


def full_days(hours, wx, tz):
    """Local days with all 24 hours measured and with weather (DST days drop out)."""
    days: dict[date, list] = defaultdict(list)
    for h, (pv, ld) in hours.items():
        if h in wx:
            days[local_day(h, tz)].append((h, pv, ld, wx[h]))
    return {d: sorted(v) for d, v in days.items() if len(v) == 24}


def wols(xs, ys, ws) -> tuple[float, float]:
    sw = sum(ws)
    mx = sum(w * x for w, x in zip(ws, xs, strict=True)) / sw
    my = sum(w * y for w, y in zip(ws, ys, strict=True)) / sw
    sxx = sum(w * (x - mx) ** 2 for w, x in zip(ws, xs, strict=True))
    if sxx <= 1e-12:
        raise ModelError("no spread in heating degree days: cannot fit the slope")
    b = sum(w * (x - mx) * (y - my) for w, x, y in zip(ws, xs, ys, strict=True)) / sxx
    return my - b * mx, b


def fit(hours, wx, tz: ZoneInfo, cold_weight: float = COLD_WEIGHT) -> dict:
    days = full_days(hours, wx, tz)
    if len(days) < 3:
        raise ModelError("need at least 3 full measured days to fit")
    keys = sorted(days)
    w = {d: (cold_weight if is_cold(d) else 1.0) for d in keys}
    hdd = {d: day_hdd([x[3][0] for x in days[d]]) for d in keys}
    tot = {d: sum(x[2] for x in days[d]) for d in keys}
    a, b = wols([hdd[d] for d in keys], [tot[d] for d in keys], [w[d] for d in keys])
    shape: dict[tuple[bool, int], float] = defaultdict(float)
    wsum: dict[bool, float] = defaultdict(float)
    for d in keys:
        s = tot[d]
        if s <= 0:
            continue
        wk = d.weekday() >= 5
        wsum[wk] += w[d]
        for h, _pv, ld, _wx in days[d]:
            shape[(wk, h.astimezone(tz).hour)] += w[d] * ld / s
    for wk in (False, True):
        z = sum(shape[(wk, i)] for i in range(24))
        for i in range(24):
            # A day type without data falls back to the other one (flat if none).
            shape[(wk, i)] = shape[(wk, i)] / z if z else 1 / 24
    num = sum(w[d] * x[1] * x[3][1] for d in keys for x in days[d])
    den = sum(w[d] * x[3][1] ** 2 for d in keys for x in days[d])
    if den <= 0:
        raise ModelError("no radiation in the measured hours: cannot fit PV")
    resid = [tot[d] - (a + b * hdd[d]) for d in keys]
    sd = (sum(r * r for r in resid) / max(1, len(resid) - 2)) ** 0.5
    return {
        "a": a,
        "b": b,
        "k": num / den,
        "shape": dict(shape),
        "sd": sd,
        "n_days": len(keys),
        "cold_weight": cold_weight,
    }


def predict(
    model: dict, wx, hours: list[datetime], tz: ZoneInfo
) -> dict[datetime, tuple[float, float]]:
    """(pv, house load) per hour. Needs the weather of every hour of each local day."""
    out: dict[datetime, tuple[float, float]] = {}
    for h in hours:
        d = local_day(h, tz)
        day_start = datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(UTC)
        day_end = datetime(d.year, d.month, d.day, tzinfo=tz) + timedelta(days=1)
        span = [
            day_start + i * HOUR
            for i in range(int((day_end.astimezone(UTC) - day_start) / HOUR))
        ]
        if len(span) != 24:
            raise ModelError("DST day inside the modelled period is not supported")
        if any(x not in wx for x in span) or h not in wx:
            raise ModelError("weather is missing for a modelled local day")
        total = max(0.0, model["a"] + model["b"] * day_hdd([wx[x][0] for x in span]))
        load = total * model["shape"][(d.weekday() >= 5, h.astimezone(tz).hour)]
        out[h] = (max(0.0, model["k"] * wx[h][1]), load)
    return out


def cross_validate(hours, wx, tz: ZoneInfo, cold_weight: float = COLD_WEIGHT) -> dict:
    """Leave-one-local-month-out error of the monthly PV and house-load totals."""
    days = full_days(hours, wx, tz)
    months = sorted({d.strftime("%Y-%m") for d in days})
    res: dict[str, dict] = {}
    for mo in months:
        train = {
            h: v for h, v in hours.items() if local_day(h, tz).strftime("%Y-%m") != mo
        }
        test_days = [d for d in days if d.strftime("%Y-%m") == mo]
        if len({d.strftime("%Y-%m") for d in days}) < 2:
            continue
        try:
            m = fit(train, wx, tz, cold_weight)
        except ModelError:
            continue
        test_hours = [x[0] for d in test_days for x in days[d]]
        pred = predict(m, wx, test_hours, tz)
        act_pv = sum(x[1] for d in test_days for x in days[d])
        act_ld = sum(x[2] for d in test_days for x in days[d])
        p_pv = sum(v[0] for v in pred.values())
        p_ld = sum(v[1] for v in pred.values())
        res[mo] = {
            "fit_days": len(test_days),
            "pv_err_kwh": p_pv - act_pv,
            "load_err_kwh": p_ld - act_ld,
            "pv_err_pct": 100 * (p_pv - act_pv) / act_pv if act_pv > 0 else None,
            "load_err_pct": 100 * (p_ld - act_ld) / act_ld if act_ld > 0 else None,
        }
    return res


def mean_abs(cv: dict, key: str) -> float | None:
    vals = [abs(v[key]) for v in cv.values() if v[key] is not None]
    return sum(vals) / len(vals) if vals else None


# ---------------------------------------------------------------- merge


def gap_rows(model, wx, start: datetime, end: datetime, tz, lat, lon) -> list[dict]:
    hours = []
    h = start
    while h < end:
        hours.append(h)
        h += HOUR
    pred = predict(model, wx, hours, tz)
    temps = {h: v[0] for h, v in wx.items()}
    rows = []
    flat = flat_weights()
    for h in hours:
        pv, ld = pred[h]
        pv_q = split_hour(pv, solar_weights(h, lat, lon))
        ld_q = split_hour(ld, flat)
        for q in range(4):
            rows.append(
                {
                    "timestamp": (h + q * QUARTER).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "pv_kwh": pv_q[q],
                    "house_load_kwh": ld_q[q],
                    "house_metered_kwh": None,
                    "base_load_kwh": ld_q[q],  # EV/boiler/airco are not modelled
                    "ev_kwh": 0.0,
                    "boiler_kwh": 0.0,
                    "airco_kwh": 0.0,
                    "grid_import_kwh": None,
                    "grid_export_kwh": None,
                    "temp_c": temp_at(temps, h, q),
                }
            )
    return rows


def write_merged(rows: list[dict], bundle: Path, path: Path) -> None:
    """Modelled rows first (simulated=1), then measured lines verbatim (0)."""
    with (
        bundle.open(encoding="utf-8", newline="") as src,
        path.open("w", encoding="utf-8", newline="") as dst,
    ):
        dst.write(",".join(MERGED_COLUMNS) + "\n")
        for r in rows:
            cells = [
                r[c] if c == "timestamp" else ("" if r[c] is None else f"{r[c]:.6f}")
                for c in COLUMNS
            ]
            dst.write(",".join([*cells, "1"]) + "\n")
        lines = iter(src)
        header = next(lines).rstrip("\r\n")
        if tuple(header.split(",")) != COLUMNS:
            raise ModelError("bundle header differs from the expected columns")
        for line in lines:
            if line.strip():
                dst.write(line.rstrip("\r\n") + ",0\n")


def run(
    bundle: Path,
    weather: Path,
    out: Path,
    modelled: str = "include",
    gap_start: str = DEFAULT_GAP_START,
    cold_weight: float = COLD_WEIGHT,
    tz_name: str = DEFAULT_TZ,
    lat: float = DEFAULT_LAT,
    lon: float = DEFAULT_LON,
) -> dict:
    if modelled not in ("include", "exclude"):
        raise ModelError("--modelled must be include or exclude")
    check_out_path(out)
    if inside_git_tree(bundle):
        raise PrivacyError("--bundle must not be inside a git tree")
    tz = ZoneInfo(tz_name)
    hours, first = read_bundle_hours(bundle)
    wx = read_weather_csv(weather)
    start = datetime.fromisoformat(gap_start.replace("Z", "+00:00")).astimezone(UTC)
    if start >= first:
        raise ModelError("gap start is not before the first measured quarter")
    if first.minute or first.second:
        raise ModelError("first measured quarter is not on an hour boundary")
    model = fit(hours, wx, tz, cold_weight)
    cv = cross_validate(hours, wx, tz, cold_weight)
    rows = gap_rows(model, wx, start, first, tz, lat, lon)
    totals: dict[str, dict] = {}
    for r in rows:
        mo = datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")).astimezone(
            tz
        )
        t = totals.setdefault(mo.strftime("%Y-%m"), {"house_kwh": 0.0, "pv_kwh": 0.0})
        t["house_kwh"] += r["house_load_kwh"]
        t["pv_kwh"] += r["pv_kwh"]
    out.mkdir(parents=True, exist_ok=True)
    merged = out / "bundle_model_15min.csv"
    if modelled == "include":
        write_merged(rows, bundle, merged)
    else:
        shutil.copyfile(bundle, merged)  # measured-only bundle, byte for byte
    n_rows = sum(1 for _ in merged.open(encoding="utf-8")) - 1
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "model_gap",
        "modelled": modelled == "include",
        "gap_start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gap_end": first.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "modelled_quarters": len(rows) if modelled == "include" else 0,
        "rows": n_rows,
        "fit": {
            "a_kwh_per_day": model["a"],
            "b_kwh_per_hdd": model["b"],
            "k_pv_kwh_per_jcm2": model["k"],
            "hdd_base_c": HDD_BASE_C,
            "cold_weight": cold_weight,
            "fit_days": model["n_days"],
            "resid_sd_kwh_per_day": model["sd"],
        },
        "cv": cv,
        "uncertainty": {
            "load_err_pct": mean_abs(cv, "load_err_pct"),
            "pv_err_pct": mean_abs(cv, "pv_err_pct"),
        },
        "totals": totals,
        "weather_sha256": sha256_file(weather),
        "weather_rows": len(wx),
        "bundle_sha256": sha256_file(merged),
    }
    check_sim_output(report)
    (out / "model_report.json").write_text(json.dumps(report, indent=2) + "\n")
    manifest = {
        "schema_version": 1,
        "inputs": [
            {
                "role": "bundle-measured",
                "bytes": bundle.stat().st_size,
                "sha256": sha256_file(bundle),
            },
            {
                "role": "weather-knmi",
                "bytes": weather.stat().st_size,
                "sha256": sha256_file(weather),
            },
        ],
        "outputs": [
            {
                "role": "bundle-model",
                "rows": n_rows,
                "simulated_rows": report["modelled_quarters"],
                "start": (start if modelled == "include" else first).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                ),
                "end": _last_ts(merged),
                "sha256": sha256_file(merged),
            }
        ],
    }
    check_sim_output(manifest)
    (out / "model-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return report


def _last_ts(path: Path) -> str:
    last = ""
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = line
    return last.split(",", 1)[0]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="fetch KNMI hourly T and Q (public data)")
    f.add_argument("--out", type=Path, required=True)
    f.add_argument("--start", default="2025123123", help="YYYYMMDDHH hour-ending UTC")
    f.add_argument("--end", default="2026122724")
    f.add_argument("--station", type=int, default=KNMI_STATION)
    r = sub.add_parser("run", help="fit, cross-validate, merge the modelled period")
    r.add_argument("--bundle", type=Path, required=True)
    r.add_argument("--weather", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--modelled", choices=("include", "exclude"), default="include")
    r.add_argument("--gap-start", default=DEFAULT_GAP_START)
    r.add_argument("--cold-weight", type=float, default=COLD_WEIGHT)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "fetch":
            m = fetch_knmi(args.start, args.end, args.out, args.station)
            print(f"rows={m['rows']} sha256={m['csv_sha256']}")
        else:
            rep = run(
                args.bundle,
                args.weather,
                args.out,
                args.modelled,
                args.gap_start,
                args.cold_weight,
            )
            print(
                json.dumps(
                    {k: rep[k] for k in ("fit", "uncertainty", "totals")}, indent=2
                )
            )
    except (PrivacyError, ModelError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
