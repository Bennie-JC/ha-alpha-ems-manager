"""Synthetic outage scenarios and golden-trace helpers (no real data).

Every scenario is small generated data with synthetic names (``device_a``,
``area_x``). Each one runs under all three balance profiles.

Regenerate the golden files after an intended logic change with::

    python -m tests.ems.outage.scenarios

and review the diff of ``tests/ems/outage/golden/``.
"""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.alpha_ems_manager.ems.outage.const import (
    OUTAGE_BALANCE_PROFILES,
)
from custom_components.alpha_ems_manager.ems.outage.detection import SourceState
from custom_components.alpha_ems_manager.ems.outage.simulation import (
    Scenario,
    ScenarioStep,
    SimDevice,
    SimulationConfig,
    simulate,
)

GOLDEN_DIR = Path(__file__).parent / "golden"
GOOD = {"voltage": SourceState.GOOD, "work_mode": SourceState.GOOD}
BAD = {"voltage": SourceState.BAD, "work_mode": SourceState.BAD}

DEVICES = (
    SimDevice("device_a", "p4", load_kw=1.0, phase="l1"),
    SimDevice("device_b", "p3", load_kw=0.8, phase="l1"),
    SimDevice("device_c", "p2", load_kw=0.2, phase="l2"),
    SimDevice("device_d", "p1", load_kw=0.05, phase="l3"),
)


def _step(
    sources, soc: float, *, announced: float | None = None, solar: float = 0.0
) -> ScenarioStep:
    return ScenarioStep(
        sources,
        round(max(0.0, soc), 4),
        load_w=900.0,
        outdoor_temp_c=5.0,
        announced_remaining_hours=announced,
        solar_credit_kwh=solar,
    )


def _drain(n: int, soc: float, rate: float, **kw) -> list[ScenarioStep]:
    return [_step(BAD, soc - rate * i, **kw) for i in range(n)]


def _scenario(steps: list[ScenarioStep], step_s: float) -> Scenario:
    return Scenario(tuple(steps), DEVICES, step_s=step_s)


def build_scenarios() -> dict[str, Scenario]:
    """Return the named synthetic scenarios (area_x, device_a..d)."""
    good = [_step(GOOD, 0.9)] * 2
    return {
        "short_outage": _scenario(
            [*good, *_drain(4, 0.9, 0.01), *[_step(GOOD, 0.88)] * 3], 60.0
        ),
        "long_outage": _scenario([*good, *_drain(16, 0.9, 0.05)], 900.0),
        "flicker": _scenario(
            [
                *good,
                _step(BAD, 0.9),
                _step(GOOD, 0.9),
                _step(BAD, 0.9),
                _step(GOOD, 0.9),
                *_drain(3, 0.9, 0.01),
                _step(GOOD, 0.88),
            ],
            30.0,
        ),
        "solar_assisted": _scenario([*good, *_drain(12, 0.5, 0.01, solar=2.0)], 900.0),
        "low_battery": _scenario([*good, *_drain(10, 0.2, 0.01)], 600.0),
        "announced_outage": _scenario(
            [*good, *_drain(10, 0.5, 0.02, announced=12.0)], 900.0
        ),
    }


def run(name: str, profile: str) -> dict:
    """Run one scenario under one balance profile and return its trace dict."""
    cfg = SimulationConfig(balance_profile=profile)
    return simulate(build_scenarios()[name], cfg).to_dict()


def golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.json"


def render(name: str) -> str:
    """Compact golden text: one trace step per line, per profile."""
    lines = ["{"]
    for p_idx, profile in enumerate(OUTAGE_BALANCE_PROFILES):
        steps = run(name, profile)["steps"]
        lines.append(f' "{profile}": [')
        for s_idx, step in enumerate(steps):
            sep = "," if s_idx < len(steps) - 1 else ""
            lines.append("  " + json.dumps(step, separators=(",", ":")) + sep)
        lines.append(" ]" + ("," if p_idx < len(OUTAGE_BALANCE_PROFILES) - 1 else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


def regenerate() -> None:
    GOLDEN_DIR.mkdir(exist_ok=True)
    for name in build_scenarios():
        golden_path(name).write_text(render(name))


if __name__ == "__main__":
    regenerate()
