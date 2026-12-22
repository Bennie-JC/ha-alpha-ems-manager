"""The documented hold_leak keys match the real summary output."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)

DOC = Path(__file__).parents[3] / "docs/ems-ng/QUARTER_WATCH_FIELDS.md"
T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


def _section() -> str:
    text = DOC.read_text(encoding="utf-8")
    start = text.index("## `plan_execution.hold_leak`")
    return text[start : text.index("\n## ", start + 1)]


def _keys(summary: dict) -> set[str]:
    leak = summary["hold_leak"]
    keys = {"days", "soc_drop_threshold_pct", "reserve_margin_pct"}
    for day in leak["days"].values():
        keys |= {f"days.<date>.{k}" for k in day if k != "quarters"}
        keys.add("days.<date>.quarters")
        for q in day["quarters"]:
            keys |= {f"days.<date>.quarters[].{k}" for k in q}
    return keys


def test_every_hold_leak_key_is_documented_and_vice_versa() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True, action="hold", price=0.3)
    trace.sample(T0, 0.0, 1000.0, soc_pct=69.0, reserve_pct=40.0, hold_active=False)
    trace.sample(
        T0 + timedelta(minutes=15),
        0.0,
        1000.0,
        soc_pct=67.0,
        reserve_pct=40.0,
        hold_active=False,
    )
    trace.resolve(T0, -1.6, -0.4, "integrated", None, 1.0, 1.6)
    real = _keys(trace.summary())
    documented = set(re.findall(r"^\| `([^`]+)` \|", _section(), flags=re.M))
    assert real == documented
