"""Tests for the read-only energy preferences adapter."""

from __future__ import annotations

import ast
import builtins
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager import energy_adapter
from custom_components.alpha_ems_manager.ems.forecast.energy_prefs import (
    EnergyPrefsProposal,
    parse_energy_prefs,
)

MODULE = "homeassistant.components.energy.data"
SOURCE = Path(energy_adapter.__file__)

PAYLOAD = {
    "energy_sources": [
        {
            "type": "grid",
            "flow_from": [{"stat_energy_from": "sensor.a_in"}],
            "flow_to": [{"stat_energy_to": "sensor.a_out"}],
        },
        {"type": "solar", "stat_energy_from": "sensor.a_pv"},
    ],
    "device_consumption": [{"stat_consumption": "sensor.a_dev"}],
}


def _install(monkeypatch, manager_data):
    async def async_get_manager(hass):
        return SimpleNamespace(data=manager_data)

    module = types.ModuleType(MODULE)
    module.async_get_manager = async_get_manager
    monkeypatch.setitem(sys.modules, MODULE, module)


async def test_returns_proposal_from_pure_reader(monkeypatch):
    _install(monkeypatch, PAYLOAD)
    result = await energy_adapter.async_read_energy_prefs(object())
    assert isinstance(result, EnergyPrefsProposal)
    assert result == parse_energy_prefs(PAYLOAD)
    assert result.pv is not None and result.pv.energy == "sensor.a_pv"


async def test_none_when_manager_has_no_data(monkeypatch):
    _install(monkeypatch, None)
    assert await energy_adapter.async_read_energy_prefs(object()) is None


async def test_none_when_energy_module_missing(monkeypatch):
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == MODULE:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert await energy_adapter.async_read_energy_prefs(object()) is None


def test_module_never_assigns_to_an_attribute():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        assert not any(isinstance(t, ast.Attribute) for t in targets)


def test_manifest_declares_energy_as_after_dependency():
    manifest = json.loads((SOURCE.parent / "manifest.json").read_text("utf-8"))
    assert manifest["after_dependencies"] == ["energy", "lovelace", "recorder"]
    assert "dependencies" not in manifest
