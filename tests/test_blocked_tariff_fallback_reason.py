"""The published fallback reason while unconfirmed tariffs block steering.

Drives the live runner (``live_targets`` -> ``select`` -> ``apply_strategy``)
without confirmed tariffs and reads the reason the way the sensor does.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.sensor import _ng_fallback_reason_value

from .test_ems_runner_insight import _cycle, _live_coordinator
from .test_ems_shadow_runner import no_registry_cache  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_registry_cache")


def test_unconfirmed_tariffs_publish_the_blocked_reason_every_cycle():
    coord = _live_coordinator("ems_lp")
    for _ in range(3):  # including the first cycle after the block starts
        _cycle(coord)
        assert coord.ems_live.blocked_reason == "blocked_unconfirmed_tariffs"
        assert coord.insight.fallback_reason == "blocked_unconfirmed_tariffs"
        assert _ng_fallback_reason_value(coord) == "blocked_unconfirmed_tariffs"
