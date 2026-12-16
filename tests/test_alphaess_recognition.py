"""Tests for the read-only AlphaESS setup recogniser."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import alphaess_recognition as rec
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENTITIES,
    DISPATCH_MODE_SELECT,
    RECOGNITION_VERSION_SENSORS,
)

OPTIONS = tuple(f"Mode name ({n})" for n in range(1, 9))


def _good() -> rec.RecognitionInputs:
    return rec.RecognitionInputs(
        model=None,
        firmware=None,
        version_sensors={e: "1.2.3" for e, _ in RECOGNITION_VERSION_SENSORS},
        select_options=OPTIONS,
        helpers_present=dict.fromkeys(DISPATCH_ENTITIES, True),
    )


def _failed(report: rec.RecognitionReport) -> list[str]:
    return [c.name for c in report.checks if not c.ok]


def test_module_imports_neither_adapter_nor_coordinator() -> None:
    tree = ast.parse(Path(rec.__file__).read_text())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(f"{node.module or ''} " + " ".join(a.name for a in node.names))
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    assert not [n for n in names if "alphaess_adapter" in n or "coordinator" in n]


def test_matching_input_is_recognised_and_null_identity_is_fine() -> None:
    report = rec.recognise(_good())
    assert report.recognised is True
    assert _failed(report) == []
    assert any(c.name == "registry_identity" for c in report.checks)


def test_missing_helper_fails_one_check() -> None:
    inputs = _good()
    present = dict(inputs.helpers_present)
    present[DISPATCH_ENTITIES[0]] = False
    report = rec.recognise(replace(inputs, helpers_present=present))
    assert _failed(report) == ["helpers_present"]
    assert report.recognised is False


def test_options_unreadable_or_wrong_fail() -> None:
    for options in (None, OPTIONS[:7], (*OPTIONS, "Extra (9)"), ("a",) * 8):
        report = rec.recognise(replace(_good(), select_options=options))
        assert _failed(report) == ["select_options"], options
        assert report.recognised is False


def test_unknown_or_mismatching_version_sensor_fails() -> None:
    entity = RECOGNITION_VERSION_SENSORS[0][0]
    assert not any("." in c.name for c in rec.recognise(_good()).checks)
    for value in (None, "garbage"):
        sensors = {e: "1.2.3" for e, _ in RECOGNITION_VERSION_SENSORS}
        sensors[entity] = value
        report = rec.recognise(replace(_good(), version_sensors=sensors))
        assert _failed(report) == ["version_sensor_1"]
        assert report.recognised is False


def test_all_checks_reported_when_everything_fails() -> None:
    bad = rec.RecognitionInputs(None, None, {}, None, {})
    report = rec.recognise(bad)
    assert len(report.checks) == len(rec.recognise(_good()).checks)
    assert len(_failed(report)) == len(report.checks) - 1


async def test_read_inputs_uses_state_options_attribute(hass: HomeAssistant) -> None:
    hass.states.async_set(DISPATCH_MODE_SELECT, "x", {"options": list(OPTIONS)})
    snap = SimpleNamespace(inverter_model="M", inverter_firmware="F")
    inputs = rec.read_recognition_inputs(hass, snap)
    assert inputs.select_options == OPTIONS
    assert (inputs.model, inputs.firmware) == ("M", "F")
    assert inputs.helpers_present[DISPATCH_MODE_SELECT] is True

    hass.states.async_set(DISPATCH_MODE_SELECT, "x", {"options": "nope"})
    assert rec.read_recognition_inputs(hass, None).select_options is None
    hass.states.async_remove(DISPATCH_MODE_SELECT)
    assert rec.read_recognition_inputs(hass, None).select_options is None
