"""Golden traces of the synthetic outage scenarios under every profile.

On a diff, review the change and regenerate with
``python -m tests.ems.outage.scenarios``.
"""

from __future__ import annotations

import json
import re

import pytest

from custom_components.alpha_ems_manager.ems.outage.const import (
    OUTAGE_BALANCE_PROFILES,
)

from . import scenarios

NAMES = tuple(scenarios.build_scenarios())
ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")


def test_at_least_six_scenarios_and_three_profiles() -> None:
    assert len(NAMES) >= 6
    assert len(OUTAGE_BALANCE_PROFILES) == 3


@pytest.mark.parametrize("name", NAMES)
def test_golden_file_matches_the_engine(name: str) -> None:
    text = scenarios.golden_path(name).read_text()
    assert text == scenarios.render(name), (
        "golden drift: review it, then run python -m tests.ems.outage.scenarios"
    )


@pytest.mark.parametrize("name", NAMES)
def test_golden_covers_every_profile_with_content(name: str) -> None:
    golden = json.loads(scenarios.golden_path(name).read_text())
    assert tuple(golden) == tuple(OUTAGE_BALANCE_PROFILES)
    for steps in golden.values():
        assert len(steps) >= 5
        assert any(s["state"] == "confirmed" for s in steps) or name == "flicker"


def test_scenarios_differ_between_profiles() -> None:
    # The profiles must actually matter somewhere, or the goldens prove little.
    differs = False
    for name in NAMES:
        golden = json.loads(scenarios.golden_path(name).read_text())
        modes = {p: [s["mode"] for s in golden[p]] for p in golden}
        differs = differs or len({tuple(m) for m in modes.values()}) > 1
    assert differs


def test_golden_detects_a_changed_trace(monkeypatch) -> None:
    original = scenarios.build_scenarios

    def tweaked():
        sc = original()
        steps = list(sc["long_outage"].steps)
        steps[-1] = scenarios._step(scenarios.BAD, 0.0)
        return {**sc, "long_outage": scenarios._scenario(steps, 900.0)}

    monkeypatch.setattr(scenarios, "build_scenarios", tweaked)
    assert (
        scenarios.render("long_outage")
        != scenarios.golden_path("long_outage").read_text()
    )


@pytest.mark.parametrize("name", NAMES)
def test_golden_has_no_entity_ids(name: str) -> None:
    golden = json.loads(scenarios.golden_path(name).read_text())
    for steps in golden.values():
        for s in steps:
            for text in (s["mode_reason"], *(a[2] for a in s["actions"])):
                assert not ENTITY_ID.search(text), text
