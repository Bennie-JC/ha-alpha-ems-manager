"""Redacted profile export: no identifiers, deterministic, allow-listed."""

from __future__ import annotations

import json

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    BatteryInfo,
    Confidence,
    GridMeterInfo,
    HouseLoadInfo,
    InstallationProfile,
    RegistrySnapshot,
    Source,
    discovered,
)
from custom_components.alpha_ems_manager.ems.discovery.export import redacted_profile
from tests.ems.discovery.scenarios import ALL_SCENARIOS

NAMES = sorted(ALL_SCENARIOS)


def _profile(snap: RegistrySnapshot) -> InstallationProfile:
    """A profile whose refs and values are the scenario's real identifiers."""
    ents = [e.entity_id for e in snap.entities]
    grid = ents[0]
    src = Source("entity", grid)
    batteries = tuple(
        BatteryInfo(
            ref=e,
            soc_entity=discovered(e, Confidence.LIKELY, Source("entity", e)),
            capacity_kwh_net=discovered(
                13.5, Confidence.UNCERTAIN, src, safety_critical=True
            ),
        )
        for e in ents[1:3]
    )
    return InstallationProfile(
        batteries=batteries,
        grid_meter=GridMeterInfo(
            ref=grid, power_entity=discovered(grid, Confidence.CERTAIN, src)
        ),
    )


def _identifiers(snap: RegistrySnapshot) -> set[str]:
    out = {e.entity_id for e in snap.entities}
    for d in snap.devices:
        out.add(d.device_id)
        out.add(d.name)
        for attr in ("serial_number", "sw_version", "hw_version"):
            value = getattr(d, attr, None)
            if value:
                out.add(value)
    return {i for i in out if i}


@pytest.mark.parametrize("name", NAMES)
def test_export_contains_no_identifiers(name):
    snap = ALL_SCENARIOS[name]().snapshot
    text = json.dumps(redacted_profile(_profile(snap)))
    for ident in _identifiers(snap):
        assert ident not in text
    assert "13.5" not in text


@pytest.mark.parametrize("name", NAMES)
def test_export_is_deterministic(name):
    first = redacted_profile(_profile(ALL_SCENARIOS[name]().snapshot))
    again = redacted_profile(_profile(ALL_SCENARIOS[name]().snapshot))
    assert first == again
    assert json.dumps(first) == json.dumps(again)


def test_export_shape_and_placeholders():
    snap = ALL_SCENARIOS["full"]().snapshot
    out = redacted_profile(_profile(snap))
    assert out["counts"]["batteries"] == 2
    assert out["counts"]["grid_meter"] == 1
    assert out["counts"]["pv"] == 0
    assert out["pending_confirmations"] == [
        "batteries[0].capacity_kwh_net",
        "batteries[1].capacity_kwh_net",
    ]
    battery = out["sections"]["batteries"][0]
    assert battery["capacity_kwh_net"] == {
        "has_value": True,
        "confidence": "uncertain",
        "needs_confirmation": True,
        "safety_critical": True,
        "source": {
            "kind": "entity",
            "ref": battery["capacity_kwh_net"]["source"]["ref"],
        },
    }
    assert battery["ref"].startswith("entity_")
    # The same identifier maps to the same placeholder everywhere.
    grid = out["sections"]["grid_meter"][0]
    assert grid["power_entity"]["value"] == grid["ref"]


def test_empty_profile():
    out = redacted_profile(InstallationProfile())
    assert out["pending_confirmations"] == []
    assert all(n == 0 for n in out["counts"].values())


def test_export_energy_entity_is_redacted():
    entity = "sensor.secret_meter_energy_export"
    src = Source("entity", entity)
    profile = InstallationProfile(
        grid_meter=GridMeterInfo(
            ref="dev_secret",
            export_energy_entity=discovered(entity, Confidence.LIKELY, src),
        )
    )
    out = redacted_profile(profile)
    text = json.dumps(out)
    assert "secret" not in text
    field = out["sections"]["grid_meter"][0]["export_energy_entity"]
    assert field["has_value"] is True
    assert field["value"].startswith("entity_")


def test_daily_energy_entity_is_redacted():
    entity = "sensor.secret_house_energy_today"
    profile = InstallationProfile(
        house_load=HouseLoadInfo(
            daily_energy_entity=discovered(
                entity, Confidence.LIKELY, Source("entity", entity)
            )
        )
    )
    out = redacted_profile(profile)
    assert "secret" not in json.dumps(out)
    field = out["sections"]["house_load"][0]["daily_energy_entity"]
    assert field["has_value"] is True
    assert field["value"].startswith("entity_")


@pytest.mark.parametrize("name", NAMES)
def test_export_does_not_carry_registry_facts(name):
    """unique_id, config entry, area and user names never reach the export."""
    snap = ALL_SCENARIOS[name]().snapshot
    text = json.dumps(redacted_profile(_profile(snap)))
    for key in ("unique_id", "config_entry_id", "area_id", "name_by_user"):
        assert key not in text
    for ent in snap.entities:
        for value in (ent.unique_id, ent.config_entry_id, ent.area_id):
            if value:
                assert value not in text
