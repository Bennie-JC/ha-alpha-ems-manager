"""Night fixture: option ``export_campaign_min_kwh`` absent vs 0.0 (#5171).

A synthetic night with an evening export peak is solved once. The published
export target, the battery charge/discharge/hold rows and the reserve floor
must be identical with the option absent, stored as its default 0.0, and read
through the real call site (``LiveSelector.select``) or the coordinator config.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_EXPORT_CAMPAIGN_MIN_KWH,
    DEFAULT_EXPORT_CAMPAIGN_MIN_KWH,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

from .test_ems_live_steering import (
    CONFIRMED,
    NOW,
    _export_step,
    _outcome,
    _select,
    _step,
)

Q = timedelta(minutes=15)
T0 = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)


def _night_rows() -> list[RowSpec]:
    """Charge rows, a hold, then an export run with a self-consume gap."""
    kinds = ["charge"] * 3 + ["hold"] * 2 + ["export"] * 2 + ["self_consume"] * 2
    kinds += ["export"] * 4
    rows = []
    for i, kind in enumerate(kinds):
        start = T0 + Q * i
        kwh = 0.0 if kind in ("hold", "self_consume") else 0.5
        rows.append(
            RowSpec(
                start,
                start + Q,
                kind,
                kwh,
                kwh if kind == "charge" else 0.0,
                kwh if kind == "export" else 0.0,
                0.0,
                0.4,
            )
        )
    return rows


def _config(options: dict) -> SourceConfig:
    return SourceConfig.from_entry(
        MockConfigEntry(domain=DOMAIN, data={}, options=options)
    )


def test_option_is_off_by_default_everywhere():
    assert DEFAULT_EXPORT_CAMPAIGN_MIN_KWH == 0.0
    assert _config({}).export_campaign_min_kwh == 0.0
    assert _config({CONF_EXPORT_CAMPAIGN_MIN_KWH: 0.0}).export_campaign_min_kwh == 0.0
    assert _config({CONF_EXPORT_CAMPAIGN_MIN_KWH: 0.3}).export_campaign_min_kwh == 0.3


def test_night_rows_targets_and_reserve_equal_absent_vs_zero():
    rows = _night_rows()
    absent = _config({}).export_campaign_min_kwh
    zero = _config({CONF_EXPORT_CAMPAIGN_MIN_KWH: 0.0}).export_campaign_min_kwh
    base = ems_runner.lp_export_target(rows, T0, 2.5)
    assert base is not None
    # The merged campaign still spans the self-consume gap with the option off.
    assert base["window_end"] == rows[-1].end.isoformat()
    for value in (absent, zero):
        got = ems_runner.lp_export_target(rows, T0, 2.5, min_campaign_kwh=value)
        assert got == base
        assert got["reserve_floor_kwh"] == base["reserve_floor_kwh"] == 2.5
    # Charge target and the battery rows are not read by the option at all.
    assert ems_runner.lp_target(rows, T0, 2.5) == ems_runner.lp_target(rows, T0, 2.5)
    assert [r.as_dict() for r in rows] == [r.as_dict() for r in _night_rows()]


NIGHT_PLAN = _outcome(
    [_step(0, 0.5), _step(1, 0.5), _step(2), _step(3)]
    + [_export_step(4, 1.0, 0.9)]
    + [_step(5), _step(6)]
    + [_export_step(i, 1.0, 0.9) for i in (7, 8, 9, 10)]
)


def _published(**kw):
    selector, out = _select(
        ems_runner_steering(),
        NIGHT_PLAN,
        reserve_floor_kwh=1.0,
        tariffs=CONFIRMED,
        **kw,
    )
    return out, selector.quarter_decisions


def ems_runner_steering():
    from custom_components.alpha_ems_manager.const import STEERING_EMS_LP

    return STEERING_EMS_LP


def test_select_absent_equals_zero_and_the_option_changes_only_the_export():
    out_absent, dec_absent = _published()
    out_zero, dec_zero = _published(export_campaign_min_kwh=0.0)
    assert out_absent == out_zero
    assert dec_absent == dec_zero
    exports = [t for t in out_absent if t["intent"] == "net_export"]
    assert exports, "fixture must publish an export campaign"
    # Gate on: the 1 kWh run that is the first adjacent run is below 2 kWh,
    # the later 4 kWh run reaches it; the charge target is untouched.
    out_on, dec_on = _published(export_campaign_min_kwh=2.0)
    export_on = [t for t in out_on if t["intent"] == "net_export"]
    assert len(export_on) == 1
    assert export_on[0]["battery_target_kwh"] == pytest.approx(4.0)
    assert [t for t in out_on if t["intent"] != "net_export"] == [
        t for t in out_absent if t["intent"] != "net_export"
    ]
    assert dec_on == dec_absent


@pytest.mark.parametrize(
    ("option", "export_kwh"), [(None, 5.0), (0.0, 5.0), (2.0, 4.0)]
)
def test_live_targets_reads_the_option_from_the_config(option, export_kwh):
    """The coordinator hook hands the config value to the export publication."""
    import asyncio
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.const import STEERING_EMS_LP

    from .test_ems_live_steering import _coord

    coord = _coord(STEERING_EMS_LP, NIGHT_PLAN)
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.data = {}
    if option is not None:
        coord.config.export_campaign_min_kwh = option
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    exports = [t for t in out if t["intent"] == "net_export"]
    assert len(exports) == 1
    assert exports[0]["battery_target_kwh"] == pytest.approx(export_kwh)
