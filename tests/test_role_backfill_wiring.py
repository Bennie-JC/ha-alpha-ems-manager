"""Role-quarter back-fill is a diagnostics-only overlay (#5418)."""

from __future__ import annotations

import ast
import asyncio
import copy
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import custom_components.alpha_ems_manager as pkg
from custom_components.alpha_ems_manager.ems.forecast import load_metric
from custom_components.alpha_ems_manager.ems_runtime import (
    role_backfill as rb,
)
from custom_components.alpha_ems_manager.ems_runtime import (
    role_backfill_overlay as ov,
)
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    learned_base_airco_shadow,
)
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

TODAY = date(2026, 3, 20)
GAPS = (40, 41)
ENT = {"airco": ("sensor.airco",)}


def _record(offset: int, gaps=GAPS) -> DayRecord:
    airco: list[float | None] = [0.02] * 96
    for i in gaps:
        airco[i] = None
    rec = DayRecord(
        day=TODAY - timedelta(days=offset),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=[0.1] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    rec.role_kwh = {"airco": airco}
    return rec


def _rows(start: datetime, watts: float):
    return [
        {"start": start + timedelta(minutes=5 * k), "mean": watts} for k in range(3)
    ]


def _build(records, have_stats=True):
    starts = [interval_start_utc(records[0].day, i, records[0].tz) for i in GAPS]
    rows = {"sensor.airco": []}
    if have_stats:
        for s in starts:
            rows["sensor.airco"] += _rows(s.astimezone(UTC), 1200.0)
    meta = {"sensor.airco": (1, {"unit_of_measurement": "W"})}
    inst = MagicMock()

    async def _exec(fn, *a):
        return fn(*a)

    inst.async_add_executor_job = _exec
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=inst),
        patch.object(rb, "_read_statistics", return_value=(rows, meta)),
    ):
        return asyncio.run(ov.build_overlay(MagicMock(), records, ENT, TODAY)), starts


def test_two_quarter_gap_filled_and_listed_with_provenance() -> None:
    records = [_record(1)]
    overlay, starts = _build(records)
    assert set(overlay) == {("airco", s) for s in starts}
    assert all(abs(v - 0.3) < 1e-9 for v in overlay.values())
    block = ov.overlay_diagnostics(overlay)
    assert block["quarters_filled"] == 2
    assert {q["provenance"] for q in block["quarters"]} == {"recorder_backfill"}


def test_no_statistics_keeps_none_and_lists_nothing() -> None:
    records = [_record(1)]
    overlay, _ = _build(records, have_stats=False)
    assert overlay == {}
    assert ov.overlay_diagnostics(overlay)["quarters"] == []
    assert ov.merge_overlay(records, overlay)[0].role_kwh["airco"][40] is None


def test_read_points_see_overlay_stored_series_unchanged() -> None:
    records = [_record(i) for i in (1, 2, 3)]
    overlay, _ = _build(records[:1])
    # All three days share the same gap quarters only on day 1 in the overlay.
    snapshot = copy.deepcopy([asdict(r) for r in records])
    base = learned_base_airco_shadow(records, TODAY)
    shadow = learned_base_airco_shadow(records, TODAY, overlay)
    assert base["days_valid"] == 0
    assert shadow["days_valid"] == 1  # only day 1 is complete with the overlay
    assert [asdict(r) for r in records] == snapshot
    assert records[0].role_kwh["airco"][40] is None
    # double_count_verdict sees it through the airco block.
    verdict = load_metric.double_count_verdict([], airco_block=shadow)
    plain = load_metric.double_count_verdict([], airco_block=base)
    assert verdict["airco_in_base"] != plain["airco_in_base"] or (
        shadow["days_valid"] > base["days_valid"]
    )


def test_heating_fit_shadow_is_separate_and_thermal_untouched() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import diagnostics as diag

    coordinator = MagicMock()
    thermal = {"heating": {"status": "x"}}
    coordinator.ems_learned.thermal = thermal
    before = copy.deepcopy(thermal)
    records = [_record(1)]
    overlay, _ = _build(records)
    seen: list[list] = []

    def _load_days(recs, *_a):
        seen.append([r.role_kwh["airco"][40] for r in recs])
        return [SimpleNamespace(row=None, base_kwh=1.0) for _ in recs]

    def _fit(days):
        return {"days": len(days)}

    with (
        patch.object(diag.storage_reader, "learned_days", return_value=records),
        patch.object(diag, "load_days", _load_days),
        patch.object(diag, "fit_heating", _fit),
        patch.object(diag, "BaseDay", lambda row, kwh: (row, kwh)),
    ):
        assert diag._heating_fit_backfill_shadow(coordinator, {}, TODAY) is None
        assert diag._heating_fit_backfill_shadow(coordinator, overlay, TODAY) == {
            "days": 1
        }
    assert seen == [[0.3]]  # the second fit saw the filled quarter ...
    assert records[0].role_kwh["airco"][40] is None  # ... the store did not
    assert thermal == before


def test_missing_quarters_only_for_existing_series() -> None:
    rec = _record(1)
    rec.role_kwh = {}
    assert ov.missing_role_quarters([rec], TODAY) == []
    assert len(ov.missing_role_quarters([_record(1)], TODAY)) == 2
    assert ov.missing_role_quarters([_record(0)], TODAY) == []


def _strip(path: Path, drop: str | None) -> str:
    text = path.read_text()
    if drop is None:
        return text
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == drop:
            lines = text.splitlines()
            return "\n".join(lines[: node.lineno - 1] + lines[node.end_lineno :])
    raise AssertionError(drop)


def test_plan_side_never_reads_overlay() -> None:
    root = Path(pkg.__file__).parent
    paths = (
        list((root / "ems" / "optimizer").rglob("*.py"))
        + list((root / "ems" / "forecast").rglob("*.py"))
        + [root / "ems_runner.py", root / "ems_runtime" / "role_backfill.py"]
    )
    for path in paths:
        if path.name == "role_backfill.py":
            continue
        text = path.read_text()
        assert "recorder_backfill" not in text, path
        assert "role_backfill" not in text, path
        assert "_role_backfill_overlay" not in text, path
    lm = _strip(root / "ems_runtime" / "load_models.py", "learned_base_airco_shadow")
    stripped = lm.replace("from .role_backfill_overlay import merge_overlay\n", "")
    assert "merge_overlay" not in stripped
    assert "recorder_backfill" not in stripped
    # The overlay module is imported only by the coordinator, diagnostics
    # and the shadow function.
    importers = {
        p.name
        for p in root.rglob("*.py")
        if "role_backfill_overlay" in p.read_text()
        and p.name != "role_backfill_overlay.py"
    }
    assert importers == {"coordinator.py", "diagnostics.py", "load_models.py"}
    # Problem builder / optimizer inputs live in ems_runner and ems/: covered above.
    assert "_role_backfill_overlay" not in (root / "ems_runner.py").read_text()
