"""Shared fixture: let steering tests run with confirmed tariffs."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    StepAssessment,
    TariffAssessment,
)


@pytest.fixture
def confirmed_tariffs(monkeypatch):
    """Default ``LiveSelector.select`` and the runner to confirmed tariffs.

    Steering tests are about the plan, not the tariff safeguard. The refusal on
    unconfirmed or missing tariffs is covered by
    ``tests/ems/execution/test_blocked_dispatch.py``.
    """
    original = ems_runner.LiveSelector.select

    def select(self, *args, **kwargs):
        if kwargs.get("tariffs") is None:
            kwargs["tariffs"] = TariffAssessment(True)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ems_runner.LiveSelector, "select", select)
    # A real runner cycle derives its assessment from the test config: confirm it.
    monkeypatch.setattr(
        ems_runner, "assess_tariffs", lambda *a, **k: TariffAssessment(True)
    )

    def all_steps_confirmed(options, resolutions, starts, *a, **k):
        n = len(starts)
        return StepAssessment((False,) * n, ((),) * n)

    monkeypatch.setattr(ems_runner, "assess_tariffs_by_step", all_steps_confirmed)
