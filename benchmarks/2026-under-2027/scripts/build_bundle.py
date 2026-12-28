"""Private Home Assistant long-term statistics -> quarter-hour benchmark bundle.

    python benchmarks/2026-under-2027/scripts/build_bundle.py \
        --data PRIVATE_DIR --config PRIVATE_IDS.json --out DIR_OUTSIDE_GIT \
        [--five-minute PRIVATE_5MIN.csv]

``--data`` is searched recursively for ``statistics.json`` files (the Home
Assistant ``recorder/statistics_during_period`` dump: statistic id -> hourly
rows with ``start`` in epoch ms and ``change`` for cumulative counters). The id
mapping (``--config``) and the data stay outside git; ``--out`` is refused
inside a git tree. Only aggregates go to stdout and ``report.json``.

Outputs in ``--out``: ``bundle_15min.csv`` (UTC quarters), ``report.json``
(coverage, gaps, sign checks, clipping, margin), ``margin_report.json`` and
``data-manifest.json`` (file role names, rows, period, sha256).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from disaggregate import (  # noqa: E402
    DEFAULT_LAT,
    DEFAULT_LON,
    QUARTER,
    flat_weights,
    margin_report,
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
REQUIRED_ROLES = ("pv", "house_load")
OPTIONAL_ROLES = (
    "ev",
    "boiler",
    "airco",
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
)
ROLES = REQUIRED_ROLES + OPTIONAL_ROLES
SUBTRACT_FROM_HOUSE = ("ev", "boiler", "airco")
LOAD_SOURCES = ("derived", "metered")
GRID_ROLES = ("grid_import", "grid_export")
BATTERY_ROLES = ("battery_charge", "battery_discharge")
BALANCE_ROLES = GRID_ROLES + BATTERY_ROLES
#: A metered house hour above this is a counter spike (no home draws 50 kW for
#: a full hour); it is only counted, the derived load replaces it.
SPIKE_KWH = 50.0
#: A derived-vs-metered residual above this is counted as "large".
RESIDUAL_LIMIT_KWH = 1.0
UNIT_FACTOR = {"kWh": 1.0, "Wh": 1e-3, "MWh": 1e3}
COLUMNS = (
    "timestamp",
    "pv_kwh",
    "house_load_kwh",
    "house_metered_kwh",
    "base_load_kwh",
    "ev_kwh",
    "boiler_kwh",
    "airco_kwh",
    "grid_import_kwh",
    "grid_export_kwh",
    "temp_c",
)
DEFAULT_TZ = "Europe/Amsterdam"
WEATHER = _REPO / "experiments/twin/data/weather"


class BuildError(ValueError):
    """Invalid input or mapping; the message never contains an entity id."""


# ---------------------------------------------------------------- mapping


def read_mapping(path: Path) -> dict:
    """Read the id mapping with the digital twin's ``load_mapping`` and validate."""
    try:
        from experiments.twin.twin.loaders import load_mapping

        cfg = load_mapping(path)
    except ImportError:  # twin dependencies (pandas) not installed
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict) or not cfg.get("entities"):
            raise BuildError("mapping needs an 'entities' section") from None
    entities = cfg["entities"]
    if not isinstance(entities, dict):
        raise BuildError("'entities' must be an object")
    for spec in entities.values():
        if not isinstance(spec, dict) or spec.get("role") not in ROLES:
            raise BuildError(f"an entity has an unknown role (allowed: {ROLES})")
        if spec.get("unit", "kWh") not in UNIT_FACTOR:
            raise BuildError(f"an entity has an unsupported unit {spec.get('unit')!r}")
    for spec in entities.values():
        scale = spec.get("scale", 1.0)
        if not isinstance(scale, (int, float)) or isinstance(scale, bool) or scale <= 0:
            raise BuildError("an entity has a 'scale' that is not a positive number")
    present = {spec["role"] for spec in entities.values()}
    missing = [r for r in REQUIRED_ROLES if r not in present]
    if missing:
        raise BuildError(f"mapping lacks required roles: {missing}")
    return cfg


# ---------------------------------------------------------------- reading


def find_statistics(data: Path) -> list[Path]:
    found = sorted(data.rglob("statistics.json")) if data.is_dir() else [data]
    if not found:
        raise BuildError("no statistics.json found under --data")
    return found


def _ms_to_hour(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def read_hourly(files: list[Path], cfg: dict) -> tuple[dict, dict]:
    """Return ``(per_entity, stats)``; per_entity[id][hour] = kWh of that hour.

    The first file that has an (entity, hour) wins; duplicates are counted.
    """
    wanted = cfg["entities"]
    per_entity: dict[str, dict[datetime, float]] = {i: {} for i in wanted}
    stats = {"duplicate_rows": 0, "negative_changes": defaultdict(int)}
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise BuildError("a statistics file is not readable JSON") from None
        if not isinstance(raw, dict):
            raise BuildError("a statistics file has an unexpected shape")
        for ident, spec in wanted.items():
            factor = UNIT_FACTOR[spec.get("unit", "kWh")] * float(
                spec.get("scale", 1.0)
            )
            for row in raw.get(ident) or []:
                change = row.get("change")
                if change is None:
                    continue
                hour = _ms_to_hour(int(row["start"]))
                if hour in per_entity[ident]:
                    stats["duplicate_rows"] += 1
                    continue
                value = float(change) * factor
                if value < 0:
                    stats["negative_changes"][spec["role"]] += 1
                    # The metered house value stays raw: it is a diagnostic and
                    # the balance check needs to see the negative hour.
                    if spec["role"] != "house_load":
                        value = 0.0
                per_entity[ident][hour] = value
    return per_entity, stats


def roles_hourly(per_entity: dict, cfg: dict) -> dict[str, dict[datetime, float]]:
    """Sum the entities of a role; an hour is present only if all have it."""
    by_role: dict[str, list[dict]] = defaultdict(list)
    for ident, spec in cfg["entities"].items():
        by_role[spec["role"]].append(per_entity[ident])
    out: dict[str, dict[datetime, float]] = {}
    for role, parts in by_role.items():
        hours = set(parts[0])
        for part in parts[1:]:
            hours &= set(part)
        out[role] = {h: sum(p[h] for p in parts) for h in hours}
    return out


# ---------------------------------------------------------------- weather


def read_weather(path: Path | None) -> dict[datetime, float]:
    path = path or next(iter(sorted(WEATHER.glob("*.csv"))), None)
    if path is None or not path.exists():
        return {}
    out: dict[datetime, float] = {}
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                stamp = datetime.fromisoformat(
                    row["timestamp_utc"].replace("Z", "+00:00")
                )
                out[stamp.astimezone(UTC)] = float(row["temperature_2m"])
            except (KeyError, ValueError):
                continue
    return out


def temp_at(weather: dict[datetime, float], hour: datetime, q: int) -> float | None:
    """Linear interpolation between the hourly values around the quarter start."""
    a = weather.get(hour)
    if a is None:
        return None
    b = weather.get(hour + HOUR)
    if b is None:
        return a if q == 0 else None
    return a + (b - a) * q / 4


# ---------------------------------------------------------------- build


def _quarter_label(hour: datetime, tz: ZoneInfo) -> str:
    local = hour.astimezone(tz)
    return f"{local.year}-Q{(local.month - 1) // 3 + 1}"


def _month_stats() -> dict:
    return {
        "hours_simulated": 0,
        "load_clipped_hours": 0,
        "load_clipped_kwh": 0.0,
        "spike_hours_replaced": 0,
        "metered_negative_hours": 0,
        "metered_fallback_hours": 0,
        "battery_missing_hours": 0,
        "residual_hours": 0,
        "residual_sum_kwh": 0.0,
        "residual_abs_sum_kwh": 0.0,
        "residual_max_abs_kwh": 0.0,
        "residual_over_1kwh_hours": 0,
    }


def _finish_month(m: dict) -> dict:
    n = m.pop("residual_hours")
    total = m.pop("residual_sum_kwh")
    abs_total = m.pop("residual_abs_sum_kwh")
    m["residual_mean_kwh"] = total / n if n else 0.0
    m["residual_mean_abs_kwh"] = abs_total / n if n else 0.0
    return m


def build_rows(
    roles: dict,
    weather: dict,
    site: dict,
    load_source: str = "derived",
    tz: ZoneInfo | None = None,
) -> tuple[list[dict], dict]:
    """Make the quarter rows for every hour with all required roles present.

    ``load_source="derived"`` (default) sets the house load of an hour to
    ``import - export + pv + discharge - charge`` clipped at 0; the metered house
    value only goes to ``house_metered_kwh``. An hour without grid import/export
    falls back to the metered value (clipped at 0) and is counted.
    ``"metered"`` uses the metered value (clipped at 0).
    """
    if load_source not in LOAD_SOURCES:
        raise BuildError(f"load source must be one of {LOAD_SOURCES}")
    tz = tz or ZoneInfo(DEFAULT_TZ)
    lat = float(site.get("lat", DEFAULT_LAT))
    lon = float(site.get("lon", DEFAULT_LON))
    hours = sorted(set(roles["pv"]) & set(roles["house_load"]))
    rows: list[dict] = []
    clipped_hours = 0
    clipped_kwh = 0.0
    kept_hours: list[datetime] = []
    months: dict[str, dict] = {}
    for hour in hours:
        parts = {r: roles.get(r, {}).get(hour, 0.0) for r in ROLES}
        metered = parts["house_load"]
        month = months.setdefault(hour.astimezone(tz).strftime("%Y-%m"), _month_stats())
        month["hours_simulated"] += 1
        # Every mapped balance role needs a value for the hour. A battery role
        # that is not mapped at all only gets here with the explicit opt-out
        # (build() refuses otherwise) and then counts as 0.
        needed = [r for r in BALANCE_ROLES if r in GRID_ROLES or r in roles]
        has_balance = all(hour in roles.get(r, {}) for r in needed)
        if not has_balance and any(
            r in BATTERY_ROLES and hour not in roles[r] for r in needed
        ):
            month["battery_missing_hours"] += 1
        derived = (
            parts["grid_import"]
            - parts["grid_export"]
            + parts["pv"]
            + parts["battery_discharge"]
            - parts["battery_charge"]
        )
        if metered < 0:
            month["metered_negative_hours"] += 1
        if load_source == "derived" and has_balance:
            load_raw = derived
            if metered > SPIKE_KWH:
                month["spike_hours_replaced"] += 1
            else:
                resid = metered - derived
                month["residual_hours"] += 1
                month["residual_sum_kwh"] += resid
                month["residual_abs_sum_kwh"] += abs(resid)
                month["residual_max_abs_kwh"] = max(
                    month["residual_max_abs_kwh"], abs(resid)
                )
                if abs(resid) > RESIDUAL_LIMIT_KWH:
                    month["residual_over_1kwh_hours"] += 1
        else:
            load_raw = metered
            if load_source == "derived":
                month["metered_fallback_hours"] += 1
        load = max(0.0, load_raw)
        if load_raw < 0:
            month["load_clipped_hours"] += 1
            month["load_clipped_kwh"] += -load_raw
        base = load - sum(parts[r] for r in SUBTRACT_FROM_HOUSE)
        if base < 0:
            clipped_hours += 1
            clipped_kwh += -base
            base = 0.0
        kept_hours.append(hour)
        pv_q = split_hour(parts["pv"], solar_weights(hour, lat, lon))
        flat = flat_weights()
        cols = {
            "house_load_kwh": split_hour(load, flat),
            "house_metered_kwh": split_hour(metered, flat),
            "base_load_kwh": split_hour(base, flat),
            "ev_kwh": split_hour(parts["ev"], flat),
            "boiler_kwh": split_hour(parts["boiler"], flat),
            "airco_kwh": split_hour(parts["airco"], flat),
            "grid_import_kwh": split_hour(parts["grid_import"], flat),
            "grid_export_kwh": split_hour(parts["grid_export"], flat),
        }
        for q in range(4):
            temp = temp_at(weather, hour, q)
            row = {"timestamp": (hour + q * QUARTER).strftime("%Y-%m-%dT%H:%M:%SZ")}
            row["pv_kwh"] = pv_q[q]
            row.update({k: v[q] for k, v in cols.items()})
            row["temp_c"] = temp
            rows.append(row)
    info = {
        "clipped_hours": clipped_hours,
        "clipped_kwh": clipped_kwh,
        "hours": kept_hours,
        "months": {k: _finish_month(v) for k, v in sorted(months.items())},
    }
    return rows, info


def write_bundle(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow(
                [
                    row[c]
                    if c == "timestamp"
                    else ("" if row[c] is None else f"{row[c]:.6f}")
                    for c in COLUMNS
                ]
            )


def coverage(
    roles: dict, period: tuple[datetime, datetime], tz: ZoneInfo
) -> list[dict]:
    """Hours present / missing per role and calendar quarter, plus gap runs."""
    first, last = period
    all_hours = []
    cur = first
    while cur <= last:
        all_hours.append(cur)
        cur += HOUR
    out = []
    for role in ROLES:
        if role not in roles:
            continue
        present = roles[role]
        by_q: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
        run = longest = runs = 0
        for hour in all_hours:
            slot = by_q[_quarter_label(hour, tz)]
            slot[0] += 1
            if hour in present:
                slot[1] += 1
                run = 0
            else:
                slot[2] += 1
                if run == 0:
                    runs += 1
                    slot[3] += 1
                run += 1
                longest = max(longest, run)
        out.append(
            {
                "role": role,
                "hours_expected": len(all_hours),
                "hours_present": sum(v[1] for v in by_q.values()),
                "hours_missing": sum(v[2] for v in by_q.values()),
                "gap_runs": runs,
                "longest_gap_hours": longest,
                "quarter": [
                    {
                        "period": label,
                        "hours_expected": v[0],
                        "hours_present": v[1],
                        "hours_missing": v[2],
                        "gap_runs": v[3],
                    }
                    for label, v in sorted(by_q.items())
                ],
            }
        )
    return out


def read_five_minute(path: Path) -> dict[str, dict[datetime, float]]:
    """CSV ``timestamp`` (UTC, start of the 5 min) + one ``<role>_kwh`` column each."""
    truth: dict[str, dict[datetime, float]] = defaultdict(dict)
    with path.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            stamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            for col, val in row.items():
                if (
                    col != "timestamp"
                    and col.endswith("_kwh")
                    and val not in (None, "")
                ):
                    truth[col[: -len("_kwh")]][stamp.astimezone(UTC)] = float(val)
    return truth


def sha256_text(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(
    data: Path,
    config: Path,
    out: Path,
    five_minute: Path | None = None,
    weather_path: Path | None = None,
    load_source: str = "derived",
    allow_missing_battery_roles: bool = False,
) -> dict:
    """Run the pipeline and return the (allow-list checked) report."""
    check_out_path(out)
    if inside_git_tree(data):
        raise PrivacyError("--data must not be inside a git tree")
    if inside_git_tree(config) and not config.name.endswith(".example.json"):
        raise PrivacyError("--config must not be inside a git tree")
    cfg = read_mapping(config)
    tz = ZoneInfo(cfg.get("timezone", DEFAULT_TZ))
    files = find_statistics(data)
    per_entity, stats = read_hourly(files, cfg)
    roles = roles_hourly(per_entity, cfg)
    if not roles["pv"] or not roles["house_load"]:
        raise BuildError("no usable hours for a required role")
    if load_source not in LOAD_SOURCES:
        raise BuildError(f"load source must be one of {LOAD_SOURCES}")
    mapped = {spec["role"] for spec in cfg["entities"].values()}
    battery_missing: list[str] = []
    if load_source == "derived":
        if not set(GRID_ROLES) <= mapped:
            raise BuildError(
                "the derived load needs grid_import and grid_export in the mapping "
                "(or use --load-source metered)"
            )
        battery_missing = [r for r in BATTERY_ROLES if r not in mapped]
        if battery_missing and not allow_missing_battery_roles:
            raise BuildError(
                f"the derived load needs the battery roles {battery_missing} in the "
                "mapping; a missing battery role would count as 0 kWh (use "
                "--allow-missing-battery-roles for an installation without battery, "
                "or --load-source metered)"
            )
    weather = read_weather(weather_path)
    rows, info = build_rows(roles, weather, cfg.get("site", {}), load_source, tz)
    if not rows:
        raise BuildError("no hour has all required roles")
    period = (
        min(roles["pv"].keys() | roles["house_load"].keys()),
        max(roles["pv"].keys() | roles["house_load"].keys()),
    )

    out.mkdir(parents=True, exist_ok=True)
    bundle_path = out / "bundle_15min.csv"
    write_bundle(rows, bundle_path)

    lat = float(cfg.get("site", {}).get("lat", DEFAULT_LAT))
    lon = float(cfg.get("site", {}).get("lon", DEFAULT_LON))
    if five_minute is not None:
        weights_for = {
            r: (lambda h, lat=lat, lon=lon: solar_weights(h, lat, lon))
            if r == "pv"
            else (lambda h: flat_weights())
            for r in ROLES
        }
        margin = margin_report(roles, read_five_minute(five_minute), weights_for)
    else:
        margin = {"status": "not_available", "reason": "no five-minute data given"}
    (out / "margin_report.json").write_text(json.dumps(margin, indent=2) + "\n")

    temp_missing = sum(1 for r in rows if r["temp_c"] is None)
    report = {
        "schema_version": SCHEMA_VERSION,
        "rows": len(rows),
        "start": rows[0]["timestamp"],
        "end": rows[-1]["timestamp"],
        "hours_simulated": len(info["hours"]),
        "coverage": coverage(roles, period, tz),
        "negative_changes": [
            {"role": r, "rows": n} for r, n in sorted(stats["negative_changes"].items())
        ],
        "clipped_hours": info["clipped_hours"],
        "clipped_kwh": info["clipped_kwh"],
        "load_source": load_source,
        "battery_roles_missing": battery_missing,
        "months": info["months"],
        "temp_missing_rows": temp_missing,
        "duplicate_rows": stats["duplicate_rows"],
        "margin": margin,
    }
    check_sim_output(report)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "load_source": load_source,
        "battery_roles_missing": battery_missing,
        "months": info["months"],
        "inputs": [
            {
                "role": f"statistics-part-{i}",
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
            for i, p in enumerate(files, start=1)
        ],
        "outputs": [
            {
                "role": "bundle",
                "rows": len(rows),
                "start": report["start"],
                "end": report["end"],
                "sha256": sha256_file(bundle_path),
            }
        ],
    }
    check_sim_output(manifest)
    (out / "data-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--five-minute", type=Path, default=None)
    ap.add_argument("--weather", type=Path, default=None)
    ap.add_argument(
        "--load-source",
        choices=LOAD_SOURCES,
        default="derived",
        help="house load: derived from the energy balance (default) or metered",
    )
    ap.add_argument(
        "--allow-missing-battery-roles",
        action="store_true",
        help="derived load: accept a mapping without battery_charge/battery_discharge "
        "(counted as 0 kWh, listed in battery_roles_missing)",
    )
    args = ap.parse_args(argv)
    try:
        report = build(
            args.data,
            args.config,
            args.out,
            args.five_minute,
            args.weather,
            args.load_source,
            args.allow_missing_battery_roles,
        )
    except (PrivacyError, BuildError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(f"rows={report['rows']} start={report['start']} end={report['end']}")
    print(
        f"base_load_clipped: {report['clipped_hours']} hours, "
        f"{report['clipped_kwh']:.3f} kWh"
    )
    for series in report["coverage"]:
        print(
            f"coverage {series['role']}: {series['hours_present']}/"
            f"{series['hours_expected']} h, gaps={series['gap_runs']}"
        )
    print(f"bundle sha256={sha256_file(args.out / 'bundle_15min.csv')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
