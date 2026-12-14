"""Profile model, purity and serialisation."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

from custom_components.alpha_ems_manager.ems.discovery import (
    BatteryInfo,
    Confidence,
    GridMeterInfo,
    InstallationProfile,
    RegistrySnapshot,
    Source,
    discovered,
)

SRC = Source("entity", "sensor.x")


def _d(value, conf, critical=False):
    return discovered(value, conf, SRC, safety_critical=critical)


def test_imports_without_homeassistant():
    pkg_dir = (
        Path(__file__).resolve().parents[3] / "custom_components" / "alpha_ems_manager"
    )
    code = textwrap.dedent(
        f"""
        import importlib, sys, types
        sys.modules["homeassistant"] = None
        parent = types.ModuleType("custom_components.alpha_ems_manager")
        parent.__path__ = [{str(pkg_dir)!r}]
        root = types.ModuleType("custom_components")
        root.__path__ = []
        sys.modules["custom_components"] = root
        sys.modules["custom_components.alpha_ems_manager"] = parent
        name = "custom_components.alpha_ems_manager.ems.discovery"
        mod = importlib.import_module(name)
        assert mod.InstallationProfile().to_dict()
        print("ok")
        """
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_safety_critical_likely_is_listed_not_auto_accepted():
    profile = InstallationProfile(
        batteries=(
            BatteryInfo(
                ref="b1",
                capacity_kwh_net=_d(10.0, Confidence.LIKELY, True),
                max_charge_kw=_d(5.0, Confidence.CERTAIN, True),
                max_discharge_kw=_d(5.0, Confidence.UNCERTAIN, True),
                sign_convention=_d("positive_charge", Confidence.LIKELY, True),
                soc_entity=_d("sensor.soc", Confidence.LIKELY),
            ),
        ),
        grid_meter=GridMeterInfo(
            ref="g",
            connection_limit_kw=_d(17.0, Confidence.LIKELY, True),
            sign_convention=_d("positive_import", Confidence.CERTAIN, True),
        ),
    )
    assert profile.confirmations_needed() == (
        "batteries[0].capacity_kwh_net",
        "batteries[0].max_discharge_kw",
        "batteries[0].sign_convention",
        "grid_meter.connection_limit_kw",
    )


def test_certain_profile_has_no_confirmations():
    profile = InstallationProfile(
        batteries=(
            BatteryInfo(ref="b", max_charge_kw=_d(5.0, Confidence.CERTAIN, True)),
        )
    )
    assert profile.confirmations_needed() == ()


def test_to_dict_is_deterministic_and_json_serialisable():
    profile = InstallationProfile(
        batteries=(
            BatteryInfo(ref="b", capacity_kwh_net=_d(10.0, Confidence.LIKELY, True)),
        ),
    )
    first = json.dumps(profile.to_dict())
    assert first == json.dumps(profile.to_dict())
    data = json.loads(first)
    assert list(data) == sorted(data)
    cap = data["batteries"][0]["capacity_kwh_net"]
    assert cap["confidence"] == "likely"
    assert cap["needs_confirmation"] is True
    assert data["schema_version"] == 1


def test_empty_snapshot_defaults():
    snap = RegistrySnapshot()
    assert snap.entities == () and snap.states == ()


def test_grid_meter_phase_and_counter_fields_default_to_empty():
    grid = GridMeterInfo(ref="g")
    assert grid.phase_power_entities == ()
    assert grid.import_energy_entities == ()
    assert grid.export_energy_entities == ()
    assert grid.import_power_entity is None
    assert grid.export_power_entity is None
