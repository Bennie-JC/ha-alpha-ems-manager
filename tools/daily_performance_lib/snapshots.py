"""Snapshot mode: diagnostics snapshots, explicit time zones, the plan-age guard."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .inputs import InputError
from .window import TZ

PLAN_SNAPSHOT_LOCAL = time(16, 30)
WINDOW_START_LOCAL = time(17, 0)
SERIES = ("actual", "baseline", "plain", "planned", "optimum", "missed")
_ROW_FIELDS = {
    "actual": "actual_net_cost_eur",
    "baseline": "cost_without_battery_eur",
    "plain": "plain_self_consumption_cost_eur",
    "planned": "planned_net_cost_eur",
    "missed": "missed_eur",
}


def parse_local(value: str) -> datetime:
    """ISO time to an aware UTC datetime; a naive value means Europe/Amsterdam."""
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(UTC)


def local_at(day: date, at: time) -> datetime:
    """A wall-clock time on a Europe/Amsterdam day, as UTC."""
    return datetime.combine(day, at, TZ).astimezone(UTC)


def fmt(dt: datetime) -> str:
    """Local time, zone name and UTC offset: ``2027-03-10 17:30 CET (UTC+01:00)``."""
    local = dt.astimezone(TZ)
    off = local.utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hh, mm = divmod(abs(minutes), 60)
    return f"{local:%Y-%m-%d %H:%M} {local.tzname()} (UTC{sign}{hh:02d}:{mm:02d})"


def newest(directory: str | Path, prefix: str) -> Path:
    """Newest ``<prefix>_<ISO>.json`` (ISO names sort by time)."""
    found = sorted(Path(directory).glob(f"{prefix}_*.json"))
    if not found:
        raise InputError(f"no {prefix}_<ISO>.json file in {directory}")
    return found[-1]


def plan_generated_at(plan_diag: dict[str, Any]) -> datetime | None:
    meta = plan_diag.get("plan_meta")
    raw = meta.get("generated_at") if isinstance(meta, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        return parse_local(raw)
    except ValueError:
        return None


def resolve_times(
    plan_diag: dict[str, Any],
    snapshot_time: str,
    plan_snapshot_time: str | None,
    window_start: str | None,
    flags: list[str],
) -> dict[str, Any]:
    """The run's instants (UTC); refuses a plan generated after the snapshot."""
    snap = parse_local(snapshot_time)
    generated = plan_generated_at(plan_diag)
    if generated is None:
        flags.append("plan_time_unknown")
    elif generated > snap:
        raise InputError(
            f"plan_after_snapshot: plan generated {fmt(generated)} is later than "
            f"the snapshot time {fmt(snap)}"
        )
    if plan_snapshot_time:
        plan_snap = parse_local(plan_snapshot_time)
    else:
        basis = generated or snap
        plan_snap = local_at(basis.astimezone(TZ).date(), PLAN_SNAPSHOT_LOCAL)
    if window_start is None:
        window_start = local_at(plan_snap.astimezone(TZ).date(), WINDOW_START_LOCAL)
        window_start = window_start.astimezone(TZ).isoformat()
    return {
        "snapshot_time": snap,
        "plan_generated_at": generated,
        "plan_snapshot_time": plan_snap,
        "window_start": window_start,
    }


def finance_rows(source: dict[str, Any], history: str | None) -> list[dict[str, Any]]:
    """Finance day rows from ``--history`` (JSON or JSON lines) or the snapshot."""
    if history is None:
        block = source.get("finance_days")
        raw: Any = block.get("rows") if isinstance(block, dict) else None
    else:
        text = Path(history).read_text(encoding="utf-8")
        try:
            raw = json.loads(text)
        except ValueError:
            raw = [json.loads(line) for line in text.splitlines() if line.strip()]
        if isinstance(raw, dict) and "date" in raw:
            raw = [raw]
        elif isinstance(raw, dict):
            block = raw.get("finance_days")
            raw = raw.get(
                "rows", block.get("rows") if isinstance(block, dict) else None
            )
    rows = [r for r in raw or [] if isinstance(r, dict) and r.get("date")]
    return sorted(rows, key=lambda r: str(r["date"]))


REASON_TEXT = {
    "no_battery_plan": "no battery plan is available yet, so no day can be sealed",
    "intervals_missing": "some quarter-hour intervals of the day are missing",
    "load_boundary_incomplete": "the load readings at the day boundary are incomplete",
    "price_hole": "the day has a gap in its prices",
    "production_incomplete": "the solar production data of the day is incomplete",
    "grid_flows_incomplete": "the grid import or export data of the day is incomplete",
}


def finance_reasons(source: dict[str, Any]) -> dict[str, Any]:
    """Unsealed-day reasons the integration publishes (empty if absent/malformed)."""
    out: dict[str, Any] = {"by_reason": {}, "days": [], "blocked": None}
    block = source.get("finance_days")
    if not isinstance(block, dict):
        return out
    by = block.get("unsealed_by_reason")
    if isinstance(by, dict):
        out["by_reason"] = {
            str(k): v
            for k, v in by.items()
            if isinstance(v, int | float) and not isinstance(v, bool)
        }
    days = block.get("unsealed_days")
    if isinstance(days, list):
        out["days"] = [
            (str(d.get("day")), str(d.get("reason")))
            for d in days
            if isinstance(d, dict) and d.get("day") and d.get("reason")
        ]
    blocked = block.get("seal_pass_blocked_reason")
    if isinstance(blocked, str) and blocked:
        out["blocked"] = blocked
    return out


def _reason_text(code: str) -> str:
    return REASON_TEXT.get(code, code)


def reasons_block(reasons: dict[str, Any]) -> list[str]:
    lines = ["Why no sealed days:"]
    if reasons["blocked"]:
        lines.append(
            f"- The last seal pass was blocked: {_reason_text(reasons['blocked'])}."
        )
    for code, count in sorted(reasons["by_reason"].items()):
        n = int(count)
        lines.append(
            f"- {n} day{'s' if n != 1 else ''} not sealed: {_reason_text(code)}."
        )
    for day, code in reasons["days"]:
        lines.append(f"  - {day}: {_reason_text(code)}")
    if len(lines) == 1:
        lines.append("- The integration published no reason.")
    return lines


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def chart_data(
    rows: list[dict[str, Any]],
    times: dict[str, Any],
    window_optimum: tuple[str, float] | None,
    window_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Per-day series for a chart: actual, baseline, plain, planned, optimum, missed."""
    dates = [str(r["date"]) for r in rows]
    series: dict[str, list[float | None]] = {
        name: [_num(r.get(f)) for r in rows] for name, f in _ROW_FIELDS.items()
    }
    series["optimum"] = [
        window_optimum[1] if window_optimum and d == window_optimum[0] else None
        for d in dates
    ]
    return {
        "schema": 1,
        "snapshot_time": fmt(times["snapshot_time"]),
        "timezone": "Europe/Amsterdam",
        "dates": dates,
        "series": {name: series[name] for name in SERIES},
        # Separate series for the 17:00-17:00 window; never mixed into "dates".
        "window": None
        if window_row is None
        else {
            "date": window_row["date"],
            "source": window_row["source"],
            "quarters": window_row.get("quarters"),
            "actual": _num(window_row.get("actual_net_cost_eur")),
            "baseline": _num(window_row.get("cost_without_battery_eur")),
            "planned": _num(window_row.get("planned_net_cost_eur")),
        },
    }


def _offset_line(times: dict[str, Any]) -> str:
    """Offset of the plan snapshot from the window start, in whole minutes."""
    delta = times["plan_snapshot_time"] - parse_local(times["window_start"])
    minutes = round(delta.total_seconds() / 60)
    return f"Plan snapshot offset from window start: {minutes:+d} min"


def table(
    rows: list[dict[str, Any]],
    times: dict[str, Any],
    assume: dict[str, Any],
    flags: list[str],
    optimum_line: str,
    reasons: dict[str, Any] | None = None,
    window_row: dict[str, Any] | None = None,
) -> str:
    def cell(v: Any) -> str:
        n = _num(v)
        return "n/a" if n is None else f"{n:.4f}"

    gen = times["plan_generated_at"]
    lines = [
        f"Snapshot time: {fmt(times['snapshot_time'])}",
        f"Plan snapshot time: {fmt(times['plan_snapshot_time'])}",
        _offset_line(times),
        "Plan generated at: " + ("unknown" if gen is None else fmt(gen)),
    ]
    lines += [
        "",
        "| Day | Actual | Baseline | Plain | Planned | Missed | Efficiency source |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| {r['date']} | "
            + " | ".join(
                cell(r.get(_ROW_FIELDS[k]))
                for k in ("actual", "baseline", "plain", "planned", "missed")
            )
            + f" | {r.get('efficiency_source') or 'n/a'} |"
        )
    if window_row is not None:
        lines.append(
            f"| window {window_row['date']} | "
            + " | ".join(
                cell(window_row.get(f))
                for f in (
                    "actual_net_cost_eur",
                    "cost_without_battery_eur",
                    None,
                    "planned_net_cost_eur",
                    None,
                )
            )
            + f" | {window_row['source']} ({window_row.get('quarters')} quarters) |"
        )
    reasons = {"blocked": None, "by_reason": {}, "days": [], **(reasons or {})}
    if not rows or reasons["blocked"] or reasons["by_reason"] or reasons["days"]:
        lines += ["", *reasons_block(reasons)]
    rt = assume.get("round_trip_percent")
    lines += [
        "",
        "Assumptions: round trip "
        + ("n/a" if rt is None else f"{rt:.2f}%")
        + f" ({assume.get('round_trip_source')}), wear "
        f"{assume.get('wear_eur_per_dc_kwh')} EUR/DC kWh ({assume.get('wear_source')})",
        optimum_line,
    ]
    if flags:
        lines.append("Quality: " + ", ".join(flags))
    return "\n".join(lines) + "\n"
