"""One pinned clock for tests that need a current and a next tariff profile.

The bundled registry holds one profile per supplier and year. Against the real
date the current profile, and whether a next one exists, changes every new year
(since 2027-01-01 the confirmed 2027 profile is current and none follows). A
test that walks the current-plus-next profile steps of the flow therefore pins
the clock here, inside 2026 where the 2026 profile is current and the 2027
profile is the unconfirmed next one, so it gives the same result on any real
date. The year-boundary case without a next profile is pinned in
``test_tariff_options_flow.py``.
"""

from __future__ import annotations

import pytest

#: A day inside the 2026 profile; the 2027 profile is the upcoming one.
PINNED_2026_DAY = "2026-12-15 12:00:00+00:00"


@pytest.fixture
def pinned_2026_clock(freezer, no_real_clock_quarter_tick) -> None:
    """Freeze the clock on ``PINNED_2026_DAY`` (and drop the real-clock timers).

    ``freezer`` exempts a test from the autouse drop of the real-clock timers, so
    ``no_real_clock_quarter_tick`` applies that drop explicitly.
    """
    freezer.move_to(PINNED_2026_DAY)
