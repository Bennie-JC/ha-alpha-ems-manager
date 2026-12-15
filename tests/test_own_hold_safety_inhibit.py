"""Our own floor hold must not inhibit the control loop (#2113 live repair).

Synthetic values only. With our in-memory floor hold on the register (mode 2,
0 W, cutoff at the hold) the ownership rule says ``own_hold``. The safety gate
used to take only ``OWNERSHIP_OWNED`` as ours, so it reported
``dispatch_active`` and the control state stayed ``inhibited`` at every
refresh. A dispatch with no own record must still inhibit.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.safety import INHIBIT_DISPATCH_ACTIVE
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import charge_now_price, live_coordinator
from .test_floor_hold_ownership import _snapshot

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


async def _refresh_with_hold(hass, config_data, frank, *, own_record: bool):
    from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
    from .frank_capture import synthetic_day

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    moment = local(NORMAL, 10, 30)
    if own_record:
        coordinator._floor_hold = (20, moment - timedelta(minutes=5))
    snapshot = _snapshot(dispatch_cutoff_percent=20.0)
    seen: list = []
    real = coordinator_module.evaluate

    def spy(intent, context):
        verdict = real(intent, context)
        seen.append((context, verdict))
        return verdict

    kind = type(coordinator)
    guarded = kind._build_control_report_safely
    kind._build_control_report_safely = kind._build_control_report
    try:
        with (
            patch.object(coordinator_module, "read_snapshot", lambda *a, **k: snapshot),
            patch.object(coordinator_module, "evaluate", spy),
        ):
            await refresh_at(coordinator, moment)
            await hass.async_block_till_done()
    finally:
        kind._build_control_report_safely = guarded
    return coordinator, seen


async def test_own_floor_hold_does_not_inhibit_the_control_loop(
    hass, config_data, source_entities, frank
) -> None:
    coordinator, seen = await _refresh_with_hold(
        hass, config_data, frank, own_record=True
    )
    assert seen, "the safety gate never ran"
    assert all(context.dispatch_active for context, _ in seen)
    assert all(context.dispatch_owned for context, _ in seen)
    assert all(v.inhibit_reason != INHIBIT_DISPATCH_ACTIVE for _, v in seen)
    report = coordinator.control_report or {}
    assert (report.get("safety") or {}).get("inhibit_reason") != INHIBIT_DISPATCH_ACTIVE


async def test_a_foreign_dispatch_without_an_own_hold_still_inhibits(
    hass, config_data, source_entities, frank
) -> None:
    _, seen = await _refresh_with_hold(hass, config_data, frank, own_record=False)
    assert seen, "the safety gate never ran"
    assert not any(context.dispatch_owned for context, _ in seen)
    assert any(v.inhibit_reason == INHIBIT_DISPATCH_ACTIVE for _, v in seen)


async def test_a_hold_with_a_different_cutoff_is_foreign_and_inhibits(
    hass, config_data, source_entities, frank
) -> None:
    from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
    from .frank_capture import synthetic_day

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    moment = local(NORMAL, 10, 30)
    coordinator._floor_hold = (20, moment)
    snapshot = _snapshot(dispatch_cutoff_percent=35.0)
    seen: list = []
    real = coordinator_module.evaluate
    with (
        patch.object(coordinator_module, "read_snapshot", lambda *a, **k: snapshot),
        patch.object(
            coordinator_module,
            "evaluate",
            lambda i, c: seen.append(c) or real(i, c),
        ),
    ):
        await refresh_at(coordinator, moment)
    assert seen
    assert not any(context.dispatch_owned for context in seen)
