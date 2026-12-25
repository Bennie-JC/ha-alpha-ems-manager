"""Gate: the self-learning diagnostics never change reserve, floor or dispatch.

Two identical real refresh cycles (a real entry, the live Stage-B charge path and
the managed backup-reserve writer behind a fake hub): one with every read-only
learning block active (``ev_shadow_joint_enabled`` plus seeded decision days,
regret attribution, bias evidence and a forecast-error trend), one with them off
and empty. What the inverter is told must be identical. Synthetic values only.

Closes #3662 AC-6: no limit is ever loosened by a diagnostics or shadow block.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    NEVER_WRITE_REGISTERS,
)
from custom_components.alpha_ems_manager.const import (
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    CONFIG_ENTRY_VERSION,
    CONTROL_MODE_ACTIVE,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    BIAS_MIN_EVIDENCE_DAYS,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.insight.regret_attribution import (
    SECTION_ATTRIBUTION,
)
from custom_components.alpha_ems_manager.ems_runner import _bias_scaled
from custom_components.alpha_ems_manager.ems_runtime.learned import (
    BIAS_EVIDENCE_KEY,
    restore_bias_correction,
)
from custom_components.alpha_ems_manager.pv_forecast import PvForecast
from custom_components.alpha_ems_manager.storage import expected_quarters_for
from tests.phase3_decision import freeze_phase3_decision
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_backup_reserve_startup_path import _Reader
from tests.test_backup_reserve_writer import FakeHub

from .forecast_helpers import NORMAL, local, refresh_at
from .test_stage_b_command_path import CAMPAIGN, _dispatch_with_dry_run
from .test_stage_b_runtime import prepared

pytestmark = pytest.mark.usefixtures(
    "control_surface", "confirmed_tariffs", "supplier_price_path"
)

HUB = "alpha_hub"
#: Synthetic, non-default level of the real emergency reserve (override option).
EMERGENCY = 37.0
DISPATCH_KEYS = (DISPATCH_MODE_SELECT, DISPATCH_POWER, DISPATCH_DURATION)
BASE_OPTIONS = {
    CONF_PROBE_HUB: HUB,
    CONF_MANAGED_BACKUP_RESERVE: True,
    "emergency_reserve_enabled": True,
    "emergency_reserve_override_percent": EMERGENCY,
}
TARGET_KEYS = (
    "reserve_guard",
    "resolved_level",
    "target_pct",
    "target_source",
    "last_written_pct",
)
ALLOWED_CUTOFF_HELPERS = {
    DISPATCH_CUTOFF_SOC,
    "input_number.alphaess_helper_force_discharging_cutoff_soc",
    "input_number.alphaess_helper_force_charging_cutoff_soc",
}
WALL_CLOCK_KEYS = ("last_write_at", "readback_age_s")
SEEDED_DAYS = BIAS_MIN_EVIDENCE_DAYS + 3


def _seed_learning_data(coord: AlphaEmsCoordinator) -> None:
    """Synthetic decision-day, regret and bias-evidence data; nothing real."""
    for i in range(1, SEEDED_DAYS + 1):
        day = (NORMAL - timedelta(days=i)).isoformat()
        coord.decision_day_store.put_row(day, {"schema": 1, "regret_eur": 0.5})
        coord.evidence_store.merge_section(
            day,
            SECTION_ATTRIBUTION,
            {
                "split": "computed",
                "categories": {
                    "forecast_load": {"value": 0.4},
                    "forecast_pv": {"value": 0.1},
                    "price": {"value": 0.0},
                    "non_executable": {"value": 0.0},
                    "execution": {"value": 0.05},
                    "model": {"value": 0.05},
                    "unknown": {"value": 0.0},
                },
            },
        )
    rows = [
        {
            "day": (NORMAL - timedelta(days=i)).isoformat(),
            "eligible": True,
            "forecast_share": 0.8,
            "bias_pct": 12.0,
        }
        for i in range(SEEDED_DAYS, 0, -1)
    ]
    coord.runtime_store.set_section(BIAS_EVIDENCE_KEY, {"v": 1, "days": rows})


async def _synthetic_pv(self, *, today, tz):
    """A flat synthetic PV forecast for three days (the PV source is an input)."""
    out = {}
    for n in range(3):
        day = today + timedelta(days=n)
        count = expected_quarters_for(day, tz)
        sun = range(count // 3, 2 * count // 3)
        out[day] = PvForecast(
            target_day=day,
            tz_key=str(tz),
            interval_count=count,
            intervals=tuple(0.3 if i in sun else 0.0 for i in range(count)),
            p10=tuple(0.2 if i in sun else 0.0 for i in range(count)),
            p90=tuple(0.4 if i in sun else 0.0 for i in range(count)),
        )
    return out


async def _cycle(
    hass: HomeAssistant, config_data: dict, frank: Any, *, active: bool
) -> dict[str, Any]:
    """One full cycle on a fresh entry; return everything the inverter was told."""
    options = (
        {**BASE_OPTIONS, "ev_shadow_joint_enabled": True}
        if active
        else dict(BASE_OPTIONS)
    )
    hub = FakeHub()
    hub.value = 90  # the register holds a level the writer must correct
    _Reader.hub = hub
    log: list[tuple[str, str, dict]] = []
    unsub = hass.bus.async_listen(
        EVENT_CALL_SERVICE,
        lambda ev: log.append(
            (ev.data["domain"], ev.data["service"], dict(ev.data["service_data"]))
        ),
    )

    async def _write(call) -> None:
        hub.writes.append((call.data["address"], call.data["value"][0]))
        hub.value = call.data["value"][0]

    hass.services.async_register("modbus", "write_register", _write)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS",
        data=config_data,
        options=options,
        version=CONFIG_ENTRY_VERSION,
    )
    entry.add_to_hass(hass)
    with (
        patch.object(coord_mod, "HubHoldingReader", _Reader),
        patch.object(AlphaEmsCoordinator, "_start_register_probe"),
        patch.object(AlphaEmsCoordinator, "_async_pv_forecasts", _synthetic_pv),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coord = entry.runtime_data
        coord.backup_reserve._settle_s = 0
        freeze_phase3_decision(coord)
        coord = await prepared(hass, entry, frank, CONTROL_MODE_ACTIVE)
        if active:
            _seed_learning_data(coord)
        executed = []
        for hour, minute in CAMPAIGN[:3]:
            await refresh_at(coord, local(NORMAL, hour, minute))
            executed.append(
                [
                    (c.entity_id, getattr(c, "service", None), repr(c))
                    for c in coord._pending_commands or ()
                ]
            )
        # Send the last planned command list through the real dispatch site.
        await _dispatch_with_dry_run(coord, False)
        diag = await async_get_config_entry_diagnostics(hass, entry)
        series = ForecastSeries(
            local(NORMAL, 0, 0), local(NORMAL, 0, 0), 15, (1.0,), (2.0,), (3.0,)
        )
        scaled, _ = _bias_scaled(
            coord,
            "load",
            (series, "learned"),
            "learned",
            type("V", (), {"today": NORMAL, "tz": None})(),
        )
        factor = restore_bias_correction(coord).effective("load", NORMAL)[0]
    unsub()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    return {
        "diag": diag,
        "executed": executed,
        "calls": log,
        "hub_writes": list(hub.writes),
        "scaled": scaled,
        "series": series,
        "factor": factor,
    }


@pytest.fixture
async def both(hass: HomeAssistant, config_data, source_entities, frank, writes):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    quiet = await _cycle(hass, config_data, frank, active=False)
    writes.clear()
    busy = await _cycle(hass, config_data, frank, active=True)
    return quiet, busy


async def test_the_active_run_really_has_the_new_blocks_filled(both) -> None:
    """Guard against a vacuous pass: the active side carries the seeded data."""
    quiet, busy = both
    assert "ev_shadow_joint" in busy["diag"]
    assert "ev_shadow_joint" not in quiet["diag"]
    assert busy["diag"]["bias_evidence"]["evidence_days"] >= BIAS_MIN_EVIDENCE_DAYS
    assert quiet["diag"]["bias_evidence"]["evidence_days"] == 0
    assert len(busy["diag"]["decision_days"]["rows"]) >= 1
    assert busy["diag"]["regret_attribution"]["days"]
    assert not quiet["diag"]["regret_attribution"]["days"]


async def test_executed_dispatch_commands_are_identical(both) -> None:
    quiet, busy = both
    assert any(quiet["executed"]), "the cycle must really build a dispatch"
    assert busy["executed"] == quiet["executed"]
    sent = {c[2].get("entity_id") for c in quiet["calls"] if c[0] != "modbus"}
    assert set(DISPATCH_KEYS) <= sent, "the dispatch must really reach the wire"
    # Event-bus order of the concurrent helper writes is not deterministic (the
    # write order itself is pinned in test_stage_b_command_path); the set of
    # calls with their values must be identical.
    assert sorted(map(repr, busy["calls"])) == sorted(map(repr, quiet["calls"]))
    planned = {entity for step in busy["executed"] for entity, _, _ in step}
    assert set(DISPATCH_KEYS) <= planned  # mode, power and duration are in it


async def test_emergency_reserve_level_and_source_are_identical(both) -> None:
    """The real automatic reserve (option on, override level) is the same."""
    quiet, busy = both
    for run in both:
        block = run["diag"]["emergency_reserve"]
        print("emergency_reserve:", block)  # shown with -s: proves it is populated
        assert block["enabled"] is True
        assert block["percent"] == EMERGENCY
        assert block["write_floor_percent"] == EMERGENCY
        assert block["reserve_source"] == "fresh"
        assert block["protection_floor_percent"] == 10.0  # the owner's floor
    assert busy["diag"]["emergency_reserve"] == quiet["diag"]["emergency_reserve"]


async def test_backup_reserve_target_written_is_identical(both) -> None:
    """The write follows from the real level, and is the same with the blocks on."""
    quiet, busy = both
    expected = [(BACKUP_RESERVE_WRITE_REGISTER, int(EMERGENCY))]
    assert quiet["hub_writes"] == expected
    assert busy["hub_writes"] == expected
    for run in both:
        block = run["diag"]["backup_reserve"]
        print("backup_reserve:", {k: block[k] for k in TARGET_KEYS})
        assert block["resolved_level"] == EMERGENCY
        assert block["target_pct"] == int(EMERGENCY)
        assert block["target_source"] == "override"
        assert block["last_written_pct"] == int(EMERGENCY)
    # The writer stamps ``last_write_at`` and ``readback_age_s`` from the wall
    # clock (outside the frozen refresh); every other field must match.
    block = dict(busy["diag"]["backup_reserve"])
    base = dict(quiet["diag"]["backup_reserve"])
    for key in WALL_CLOCK_KEYS:
        block.pop(key, None)
        base.pop(key, None)
    # The post-write peak window stamps its start from the wall clock (#4056).
    block["post_write_peak"] = {
        k: v for k, v in block["post_write_peak"].items() if k != "window_start_at"
    }
    base["post_write_peak"] = {
        k: v for k, v in base["post_write_peak"].items() if k != "window_start_at"
    }
    assert block == base


async def test_inverter_floor_registers_are_never_written(both) -> None:
    """0x0712 and 0x084F never; 0x0850 only by the backup reserve writer."""
    for run in both:
        addresses = {a for a, _ in run["hub_writes"]}
        assert not addresses & set(NEVER_WRITE_REGISTERS)
        assert addresses <= {BACKUP_RESERVE_WRITE_REGISTER}
        modbus = [c for c in run["calls"] if c[0] == "modbus"]
        assert [c[2]["address"] for c in modbus] == [a for a, _ in run["hub_writes"]]
        assert all(c[2]["hub"] == HUB for c in modbus)
        # No direct write to a discharge-cutoff entity, by id or by domain: the
        # only cutoff writes allowed are the dispatch helper's own (a charge or
        # discharge command bound, not the inverter's discharge floor).
        cutoff_writes = {
            str(c[2].get("entity_id"))
            for c in run["calls"]
            if c[0] in ("number", "input_number", "select")
            and "cutoff" in str(c[2].get("entity_id")).lower()
        }
        assert cutoff_writes <= ALLOWED_CUTOFF_HELPERS
        assert not [c for c in run["calls"] if c[0] == "number"]


async def test_lp_load_bias_factor_stays_one_and_is_never_applied(both) -> None:
    for run in both:
        assert run["factor"] == 1.0
        assert run["scaled"] == run["series"]
        assert run["diag"]["bias_evidence"]["applied"] is False
    quiet, busy = both
    assert busy["scaled"] == quiet["scaled"]
