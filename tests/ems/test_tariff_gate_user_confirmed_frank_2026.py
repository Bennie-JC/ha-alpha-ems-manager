"""A user-confirmed Frank Energie 2026 dynamic profile through the trading gate.

Drives the bundled profile through ``resolve``, ``assess_tariffs_by_step`` and
``build_tariff_gate``, with and without the user's confirmation, and checks the
``field_status`` labels. Synthetic inputs only.

Scope: this covers the by-step part of the runner flow only. The runner passes
``(assessment.confirmed and by_step.confirmed) or prefix_ok`` as
``tariffs_confirmed``; this test does not call ``assess_tariffs`` and does not
touch the ``prefix_ok`` branch. It passes ``rule_statuses_by_date={}`` (the
runner passes ``config_rule_statuses`` per date), so ``tariff_status`` reflects
the profile reasons only, not the statutory rule statuses.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    assess_tariffs_by_step,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import build_tariff_gate
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
    field_status,
    resolve,
)

D26 = date(2026, 6, 1)
OPTS = TariffOptions(rules_from=date(2027, 1, 1))
TZ = ZoneInfo("Europe/Amsterdam")
KINDS = ("purchase_markup", "feed_in_markup", "fixed_monthly")


def _profile():
    p = profile_at(load_bundled(), "frank-energie", "dynamic", D26)
    assert p is not None
    return p


def _confirmed_terms(p) -> UserTerms:
    return UserTerms(
        confirmations=(ProfileConfirmation(p.version, p.valid_from, frozenset(KINDS)),)
    )


def _run(terms: UserTerms):
    starts = [datetime(2026, 6, 1, 12, 0, tzinfo=TZ)]
    res = resolve(load_bundled(), terms, "frank-energie", "dynamic", D26)
    by_step = assess_tariffs_by_step(OPTS, [res], starts, TZ, supplier_configured=True)
    gate = build_tariff_gate(
        starts,
        TZ,
        rule_statuses_by_date={},
        reasons=by_step.reasons,
        blocked=by_step.blocked,
        global_block=False,
        confirmed_steps=None,
        tariffs_confirmed=by_step.confirmed,
    )
    return by_step, gate


def _rows(p, terms: UserTerms) -> dict[str, dict[str, str]]:
    status = field_status(p, terms)
    assert status is not None
    return {row["kind"]: row for row in status["fields"]}


def test_user_confirmed_profile_passes_the_gate() -> None:
    by_step, gate = _run(_confirmed_terms(_profile()))
    assert by_step.confirmed is True
    assert by_step.blocked == (False,)
    assert not any(
        r.startswith("unconfirmed_supplier_profile") for r in by_step.reasons
    )
    assert "missing_energy_tax" not in by_step.reasons
    assert gate is not None
    assert gate.tariff_status == "confirmed"
    assert gate.safe_behaviour == "none"


def test_unconfirmed_profile_blocks_the_gate() -> None:
    by_step, gate = _run(UserTerms())
    assert by_step.blocked == (True,)
    assert "unconfirmed_supplier_profile:purchase_markup" in by_step.reasons
    assert "unconfirmed_supplier_profile:feed_in_markup" in by_step.reasons
    assert gate is not None
    assert gate.safe_behaviour == "block_arbitrage"


@pytest.mark.parametrize("kind", KINDS)
def test_field_status_labels_user_confirmed(kind: str) -> None:
    p = _profile()
    row = _rows(p, _confirmed_terms(p))[kind]
    assert (row["status"], row["source"], row["reason"]) == (
        "confirmed",
        "user",
        "user_confirmed",
    )


@pytest.mark.parametrize("kind", KINDS)
def test_field_status_labels_unconfirmed(kind: str) -> None:
    row = _rows(_profile(), UserTerms())[kind]
    assert row["status"] == "unconfirmed"
    assert row["reason"] == "value_not_confirmed"
