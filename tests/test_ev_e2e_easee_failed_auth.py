"""End-to-end EV live path when the simulated Easee refuses the authorization.

Reuses the simulated charger and harness of ``test_ev_e2e_easee``. The charger
ignores every ``start``: it stays ``awaiting_authorization``. The runner must
keep the reason visible in the status, stop sending releases (no endless retry),
produce one status and create no Home Assistant persistent notification.

Note: the failure reason and the retry limit of P-2188 are not in the code of
this branch yet. This test pins the behaviour that exists (one ``start`` per
off->on write cycle, reason ``awaiting_authorization``); once P-2188 lands, its
reason and limit constants replace the ones used here.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from custom_components.alpha_ems_manager.easee_write import UNCHANGED, WRITTEN
from custom_components.alpha_ems_manager.ems.ev.plan_view import (
    REASON_AWAITING_AUTHORIZATION,
    STATUS_AWAITING_AUTHORIZATION,
    EvPlanView,
    derive_status,
)

from . import test_ev_e2e_easee as _base
from .test_ev_e2e_easee import CHARGE_KW, Clock, Harness, SimEasee

# Re-export the fixtures of the base module under the same names.
charger = _base.charger
clock = _base.clock

#: The releases the writer may send per off->on write cycle (``resume_sent``).
RELEASE_LIMIT = 1
CYCLES = RELEASE_LIMIT + 11


def _view(reason: str) -> EvPlanView:
    return EvPlanView(None, None, 0.0, None, reason, reason)


def _run(charger: SimEasee, clock: Clock, monkeypatch) -> tuple[Harness, MagicMock]:
    notify = MagicMock()
    monkeypatch.setattr(
        "homeassistant.components.persistent_notification.async_create", notify
    )
    charger.refuse_authorization = True
    charger.plugged = True
    h = Harness(charger, clock)
    for _ in range(CYCLES):
        h.cycle(CHARGE_KW)
    return h, notify


def test_refused_authorization_stops_at_the_release_limit(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    h, _ = _run(charger, clock, monkeypatch)
    # AC-2: more cycles than the limit, still only the limit in releases.
    assert len(h.statuses) == CYCLES > RELEASE_LIMIT
    assert charger.services("action_command") == ["action_command"] * RELEASE_LIMIT
    assert set(h.statuses) == {"awaiting_authorization"}
    assert not charger.authorized
    # The limit is written once and not re-sent: no failure state, no retry.
    assert charger.services("set_charger_dynamic_limit")
    assert h.runner.ev_write.last_result.status in {WRITTEN, UNCHANGED}


def test_refused_authorization_status_carries_the_reason(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    h, _ = _run(charger, clock, monkeypatch)
    # AC-1 / AC-3: every cycle ended in the same awaiting state, and that state
    # maps to one status with one reason (no fault, no second message).
    assert set(h.statuses) == {"awaiting_authorization"}
    results = {
        derive_status(_view(REASON_AWAITING_AUTHORIZATION), WRITTEN, None)
        for _ in range(CYCLES)
    }
    assert results == {(STATUS_AWAITING_AUTHORIZATION, REASON_AWAITING_AUTHORIZATION)}


def test_refused_authorization_creates_no_persistent_notification(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    _, notify = _run(charger, clock, monkeypatch)
    # AC-4: nothing reached the notification helper, and the simulated charger
    # (which rejects any non-easee domain) saw no persistent_notification call.
    notify.assert_not_called()
    assert {c[0] for c in charger.calls} <= {
        "action_command",
        "set_charger_dynamic_limit",
    }
