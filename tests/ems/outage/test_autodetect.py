"""Zero-config phase-voltage detection on synthetic snapshots."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from custom_components.alpha_ems_manager.ems.outage.autodetect import (
    detect_phase_voltages,
)
from tests.ems.discovery.scenarios.builders import Builder, add_inverter


def _volt(b: Builder, eid: str, dev: str, **kw) -> None:
    args = {"device_class": "voltage", "unit": "V", "state": "230"}
    args.update(kw)
    b.entity(eid, device_id=dev, category=None, **args)


def _inverter() -> tuple[Builder, str]:
    b = Builder()
    return b, add_inverter(b)


def _detect(b: Builder) -> dict[str, str]:
    return detect_phase_voltages(b.build("t").snapshot)


def test_three_phases_of_inverter_and_child_sorted() -> None:
    b, inv = _inverter()
    child = b.device("child", "Child")
    b.devices[-1] = replace(b.devices[-1], via_device_id=inv)
    _volt(b, "sensor.test_z_phase", child)
    _volt(b, "sensor.test_b_phase", inv)
    _volt(b, "sensor.test_a_phase", inv)
    meter = b.device("meter", "Meter")
    _volt(b, "sensor.test_m_phase", meter)
    _volt(b, "sensor.test_cls", inv, device_class="power")
    _volt(b, "sensor.test_unit", inv, unit="mV")
    _volt(b, "sensor.test_dis", inv, disabled=True)
    assert _detect(b) == {
        "phase_1": "sensor.test_a_phase",
        "phase_2": "sensor.test_b_phase",
        "phase_3": "sensor.test_z_phase",
    }


def test_hidden_entity_is_skipped() -> None:
    b, inv = _inverter()
    _volt(b, "sensor.a", inv)
    _volt(b, "sensor.h", inv)
    b.entities[-1] = replace(b.entities[-1], hidden=True)
    assert _detect(b) == {"phase_1": "sensor.a"}


def test_more_than_three_is_capped() -> None:
    b, inv = _inverter()
    for name in "dcba":
        _volt(b, f"sensor.{name}", inv)
    assert list(_detect(b).values()) == ["sensor.a", "sensor.b", "sensor.c"]


def test_no_matching_entity_is_empty() -> None:
    b, _inv = _inverter()
    assert _detect(b) == {}


def test_no_inverter_is_empty_and_never_raises() -> None:
    b = Builder()
    meter = b.device("meter", "Meter")
    _volt(b, "sensor.m", meter)
    assert _detect(b) == {}
    assert detect_phase_voltages(None) == {}  # type: ignore[arg-type]


def test_modules_hold_no_entity_id_literal() -> None:
    root = Path(__file__).parents[3] / "custom_components/alpha_ems_manager"
    for rel in ("ems/outage/autodetect.py", "ems_runtime/outage_autodetect.py"):
        assert "sensor." not in (root / rel).read_text()
