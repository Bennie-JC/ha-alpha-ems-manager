"""Net-metering export cap: split at the year's imported volume."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.comparison import netting_fraction
from custom_components.alpha_ems_manager.ems.tariffs.netting_cap import (
    split_export,
    year_key,
)


def test_within_headroom_is_fully_at_import_price():
    assert split_export(1000.0, 400.0, 100.0) == (100.0, 0.0)


def test_beyond_headroom_is_fully_at_feed_in():
    assert split_export(500.0, 500.0, 40.0) == (0.0, 40.0)
    assert split_export(100.0, 300.0, 40.0) == (0.0, 40.0)


def test_straddling_quarter_is_split():
    assert split_export(1000.0, 950.0, 80.0) == (50.0, 30.0)


def test_negative_or_zero_export():
    assert split_export(10.0, 0.0, 0.0) == (0.0, 0.0)
    assert split_export(10.0, 0.0, -5.0) == (0.0, 0.0)


def test_year_key_uses_local_calendar_year():
    tz = ZoneInfo("Europe/Amsterdam")
    assert year_key(datetime(2026, 12, 31, 22, 45, tzinfo=UTC), tz) == 2026
    assert year_key(datetime(2026, 12, 31, 23, 0, tzinfo=UTC), tz) == 2027


def test_counters_reset_at_year_boundary():
    tz = ZoneInfo("Europe/Amsterdam")
    ytd = {}
    out = []
    for start, imp, exp in [
        (datetime(2026, 12, 31, 21, 0, tzinfo=UTC), 100.0, 0.0),
        (datetime(2026, 12, 31, 22, 0, tzinfo=UTC), 0.0, 60.0),
        (datetime(2026, 12, 31, 23, 0, tzinfo=UTC), 0.0, 10.0),
    ]:
        y = year_key(start, tz)
        i, e = ytd.get(y, (0.0, 0.0))
        out.append(split_export(i, e, exp))
        ytd[y] = (i + imp, e + exp)
    assert out[1] == (60.0, 0.0)
    # 2027 starts at 0: no headroom despite 2026's surplus import.
    assert out[2] == (0.0, 10.0)


@pytest.mark.parametrize("imp_scale", [0.5, 1.0, 2.0])
def test_agrees_with_netting_fraction_on_full_year(imp_scale):
    n = 96 * 5
    imp = [((i * 7) % 5) * imp_scale for i in range(n)]
    exp = [((i * 3) % 4) * 1.0 for i in range(n)]
    ytd_i = ytd_e = 0.0
    credited = 0.0
    for a, b in zip(imp, exp, strict=True):
        c, _ = split_export(ytd_i, ytd_e, b)
        credited += c
        ytd_i += a
        ytd_e += b
    # Sequential cap credits at most the annual fraction's volume, and both
    # agree on the full-year cap when imports precede exports.
    f = netting_fraction([2026] * n, imp, exp)[2026]
    assert credited <= f * sum(exp) + 1e-9

    # Imports first, exports after: identical to f * export.
    credited_total, _ = split_export(sum(imp), 0.0, sum(exp))
    assert credited_total == pytest.approx(f * sum(exp))
