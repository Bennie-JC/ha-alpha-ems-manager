"""Actuation matrix: mode x permit x safety x device against the fake devices.

Each cell drives the real write path of one device against its fake and asserts
the result (status and blocker code) and the service calls the fake received.
The zero-write test then runs ``off`` and ``trial`` over all devices together.
All values are invented.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import airco_write, boiler_write, easee_write
from custom_components.alpha_ems_manager.ems.execution.airco import AircoIntent
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision
from tests.fakes import FakeAirco, FakeBoiler, FakeEvCharger

from .actuation_cases import CELLS, DEVICES, MODES, Cell

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
EV_DEVICE = "test-ev-charger-device"


@pytest.fixture(autouse=True)
def released(monkeypatch):
    """Open the release gates, so the permit and the mode are what decides."""
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )
    monkeypatch.setattr(airco_write.const, "AIRCO_CONTROL_EXECUTION_AVAILABLE", True)
    monkeypatch.setattr(easee_write, "EV_CONTROL_EXECUTION_AVAILABLE", True)


class Rig:
    """The three fake devices and one write call per device."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.boiler = FakeBoiler(hass)
        self.airco = FakeAirco(hass)
        self.ev = FakeEvCharger(hass)
        # The airco and EV writers address the device by ``device_id``/no entity.
        self.airco.register(
            "climate",
            "set_temperature",
            lambda d: self.airco.manual_change(
                d["device_id"], "heat", temperature=d["temperature"]
            ),
        )
        self.ev.register("easee", "set_circuit_dynamic_limit", lambda d: None)

    def devices(self) -> dict[str, object]:
        return {"boiler": self.boiler, "airco": self.airco, "ev": self.ev}

    def snapshot(self) -> dict[str, tuple]:
        """Every fake entity's state and attributes, to prove nothing changed."""
        return {
            s.entity_id: (s.state, dict(s.attributes))
            for s in self.hass.states.async_all()
        }

    def make_unsafe(self, device: str) -> None:
        if device == "boiler":
            self.boiler.manual_change(
                self.boiler.entity_id, "eco", supported_features=2
            )
        elif device == "airco":
            self.airco.manual_change(self.airco.entity_id, "off", supported_features=2)

    async def write(self, device: str, mode: str, permit: bool, safe: bool):
        if device == "boiler":
            return await boiler_write.async_write_boiler_setpoint(
                self.hass,
                58.0,
                {
                    "boiler_control_enabled": permit,
                    "boiler_device": self.boiler.entity_id,
                },
                control_mode=mode,
                ownership=Decision.WRITE,
                state=boiler_write.BoilerWriteState(),
                now=NOW,
                base_c=45.0,
            )
        if device == "airco":
            return await airco_write.async_write_airco_setpoint(
                self.hass,
                AircoIntent("heat", 1.0, NOW),
                {
                    "airco_control_enabled": permit,
                    "airco_devices": [self.airco.entity_id],
                },
                control_mode=mode,
                ownership=Decision.WRITE,
                state=airco_write.AircoWriteState(),
                now=NOW,
                base_c=21.0,
            )

        async def read_limit():
            return (6.0, 6.0, 6.0)

        return await easee_write.async_write_ev_limit(
            self.hass,
            EvIntent(True, 4140.0, 6.0, NOW),
            {"ev_control_enabled": permit, "ev_charger_device": EV_DEVICE},
            control_mode=mode,
            owner_state=None if safe else "external",
            state=easee_write.EvWriteState(),
            read_limit=read_limit,
            now=NOW,
        )


@pytest.mark.parametrize("cell", CELLS, ids=[c.id for c in CELLS])
async def test_cell(hass: HomeAssistant, cell: Cell) -> None:
    rig = Rig(hass)
    if not cell.safe:
        rig.make_unsafe(cell.device)
    result = await rig.write(cell.device, cell.mode, cell.permit, cell.safe)

    assert (result.status, result.detail) == (cell.status, cell.detail)
    device = rig.devices()[cell.device]
    assert len(device.calls) == cell.calls
    # Nothing else was touched: the other devices received no call at all.
    for name, other in rig.devices().items():
        if name != cell.device:
            assert other.calls == []


def test_table_covers_every_combination() -> None:
    assert len(CELLS) == len(DEVICES) * len(MODES) * 2 * 2
    assert len({c.id for c in CELLS}) == len(CELLS)
    # Only one corner of the table may write.
    writing = [c for c in CELLS if c.calls]
    assert {(c.mode, c.permit, c.safe) for c in writing} == {("active", True, True)}
    assert len(writing) == len(DEVICES)


@pytest.mark.parametrize("mode", ["off", "trial"])
@pytest.mark.parametrize("permit", [True, False])
@pytest.mark.parametrize("safe", [True, False])
async def test_off_and_trial_write_nothing_to_any_device(
    hass: HomeAssistant, mode: str, permit: bool, safe: bool
) -> None:
    rig = Rig(hass)
    for device in DEVICES:
        if not safe:
            rig.make_unsafe(device)
    before = rig.snapshot()
    for device in DEVICES:
        result = await rig.write(device, mode, permit, safe)
        assert result.status == "skipped"
    for fake in rig.devices().values():
        assert fake.calls == []
    assert rig.snapshot() == before
