"""The test-only write-target seam: identity by default, fail closed otherwise."""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import write_targets
from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    CommandStep,
    plan_dispatch_arm,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_GRID_CHARGE
from custom_components.alpha_ems_manager.easee_write import (
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.write_targets import (
    MODE_ENV,
    SIM_OBJECT_PREFIX,
    TARGETS_ENV,
    resolve_step,
)
from tests.dispatch_labels import STANDARD_OPTIONS

PKG = Path("custom_components/alpha_ems_manager")
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
SIM_POWER = "number.sim_inverter_dispatch_power"
CHARGER_KEY = "easee.set_charger_dynamic_limit"


def _arm() -> tuple[CommandStep, ...]:
    return plan_dispatch_arm(
        mode=2, power_kw=-2.3, cutoff_soc_percent=95, duration_minutes=20
    )


def _mark(monkeypatch, mapping, mode="1") -> None:
    if mode is not None:
        monkeypatch.setenv(MODE_ENV, mode)
    monkeypatch.setenv(
        TARGETS_ENV, mapping if isinstance(mapping, str) else json.dumps(mapping)
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    monkeypatch.delenv(TARGETS_ENV, raising=False)


def _power_entry(**over):
    entry = {"domain": "sim_inverter", "service": "set_value", "entity_id": SIM_POWER}
    entry.update(over)
    return {DISPATCH_POWER: entry}


# -- resolve_step -------------------------------------------------------------


def test_identity_without_markers() -> None:
    assert resolve_step("input_number", "set_value", DISPATCH_POWER) == (
        "input_number",
        "set_value",
        DISPATCH_POWER,
    )
    assert resolve_step("easee", "set_charger_dynamic_limit", None) == (
        "easee",
        "set_charger_dynamic_limit",
        None,
    )


def test_override_with_both_markers(monkeypatch) -> None:
    _mark(monkeypatch, _power_entry())
    assert resolve_step("input_number", "set_value", DISPATCH_POWER) == (
        "sim_inverter",
        "set_value",
        SIM_POWER,
    )


SIM_ENABLE = "switch.sim_inverter_dispatch_enable"


@pytest.mark.parametrize("mapped", ["turn_on", "turn_off"])
@pytest.mark.parametrize("sent", ["turn_on", "turn_off"])
def test_switch_write_keeps_its_direction(monkeypatch, sent, mapped) -> None:
    # The mapping names one service per entity; the EMS switches the enable both
    # ways, so a stop must stay a stop on the simulated switch.
    _mark(
        monkeypatch,
        {
            DISPATCH_ENABLE: {
                "domain": "sim_inverter",
                "service": mapped,
                "entity_id": SIM_ENABLE,
            }
        },
    )
    assert resolve_step("input_boolean", sent, DISPATCH_ENABLE) == (
        "sim_inverter",
        sent,
        SIM_ENABLE,
    )


@pytest.mark.parametrize(
    ("sent", "mapped"), [("set_value", "turn_on"), ("turn_off", "set_value")]
)
def test_only_switch_directions_are_kept(monkeypatch, sent, mapped) -> None:
    _mark(
        monkeypatch,
        {
            DISPATCH_ENABLE: {
                "domain": "sim_inverter",
                "service": mapped,
                "entity_id": SIM_ENABLE,
            }
        },
    )
    assert resolve_step("input_boolean", sent, DISPATCH_ENABLE) == (
        "sim_inverter",
        mapped,
        SIM_ENABLE,
    )


def test_charger_override(monkeypatch) -> None:
    _mark(
        monkeypatch,
        {CHARGER_KEY: {"domain": "sim_inverter", "service": CHARGER_KEY.split(".")[1]}},
    )
    assert resolve_step("easee", "set_charger_dynamic_limit", None) == (
        "sim_inverter",
        "set_charger_dynamic_limit",
        None,
    )


def test_unmapped_step_is_identity(monkeypatch) -> None:
    _mark(monkeypatch, _power_entry())
    other = "input_number.synthetic_other"
    assert resolve_step("input_number", "set_value", other) == (
        "input_number",
        "set_value",
        other,
    )


def _identity(domain="input_number", service="set_value", entity=DISPATCH_POWER):
    return domain, service, entity


@pytest.mark.parametrize(
    ("env", "mapping"),
    [
        ("only_targets", _power_entry()),
        ("only_mode", None),
        ("mode_not_one", _power_entry()),
        ("invalid_json", "{not json"),
        ("not_an_object", "[1, 2]"),
        ("entry_not_object", {DISPATCH_POWER: "x"}),
        ("bad_domain", _power_entry(domain="input_number")),
        ("bad_prefix", _power_entry(entity_id="number.alphaess_helper_dispatch_power")),
        ("bare_prefix", _power_entry(entity_id="number.sim_inverter_")),
        ("no_platform", _power_entry(entity_id="sim_inverter_x")),
        ("nested_dot", _power_entry(entity_id="number.sim_inverter_a.b")),
        (
            "missing_entity",
            {DISPATCH_POWER: {"domain": "sim_inverter", "service": "set_value"}},
        ),
        ("bad_service", _power_entry(service="reload")),
        ("non_str_entity", _power_entry(entity_id=5)),
    ],
)
def test_rejections_are_identity(monkeypatch, env, mapping) -> None:
    if env == "only_targets":
        monkeypatch.setenv(TARGETS_ENV, json.dumps(mapping))
    elif env == "only_mode":
        monkeypatch.setenv(MODE_ENV, "1")
    elif env == "mode_not_one":
        _mark(monkeypatch, mapping, mode="true")
    else:
        _mark(monkeypatch, mapping)
    assert resolve_step(*_identity()) == _identity()


def test_charger_entry_with_entity_id_or_bad_service_is_ignored(monkeypatch) -> None:
    for entry in (
        {
            "domain": "sim_inverter",
            "service": "set_charger_dynamic_limit",
            "entity_id": SIM_POWER,
        },
        {"domain": "sim_inverter", "service": "reload"},
        {"domain": "easee", "service": "set_charger_dynamic_limit"},
    ):
        _mark(monkeypatch, {CHARGER_KEY: entry})
        assert resolve_step("easee", "set_charger_dynamic_limit", None) == (
            "easee",
            "set_charger_dynamic_limit",
            None,
        )


def test_six_services_exactly() -> None:
    assert {
        "set_value",
        "select_option",
        "turn_on",
        "turn_off",
        "set_charger_dynamic_limit",
        "action_command",
    } == write_targets.ALLOWED_SERVICES


def test_easee_actions_pinned_and_literals_match() -> None:
    import ast

    from custom_components.alpha_ems_manager import easee_write

    assert frozenset({"resume", "start"}) == easee_write.EASEE_ACTIONS
    tree = ast.parse(Path(easee_write.__file__).read_text(encoding="utf-8"))
    found = {
        v.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "_call_action"
        for k, v in zip(n.args[1].keys, n.args[1].values, strict=True)
        if isinstance(k, ast.Constant)
        and k.value == "action_command"
        and isinstance(v, ast.Constant)
    }
    assert found == set(easee_write.EASEE_ACTIONS)


def test_prefix_matches_the_stub() -> None:
    spec = importlib.util.spec_from_file_location(
        "sim_core", Path("scripts/dashboard_e2e/sim_inverter/core.py")
    )
    core = importlib.util.module_from_spec(spec)
    sys.modules["sim_core"] = core
    try:
        spec.loader.exec_module(core)
    finally:
        del sys.modules["sim_core"]
    assert SIM_OBJECT_PREFIX == core.OBJECT_PREFIX
    assert write_targets.SIM_DOMAIN == core.DOMAIN


def test_module_is_pure() -> None:
    tree = ast.parse((PKG / "write_targets.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    assert "homeassistant" not in names
    assert not any(n.level for n in ast.walk(tree) if isinstance(n, ast.ImportFrom))


# -- never reachable by the user ---------------------------------------------


def test_override_is_not_an_option_or_stored_setting() -> None:
    for name in ("config_flow.py", "const.py", "options.py", "__init__.py"):
        path = PKG / name
        if path.exists():
            text = path.read_text()
            assert "ALPHA_EMS_E2E" not in text, name
            assert "write_targets" not in text, name
    for path in (PKG / "translations").glob("*.json"):
        assert "ALPHA_EMS_E2E" not in path.read_text()
    # Only the two send sites import the seam.
    users = {
        p.name
        for p in PKG.rglob("*.py")
        if "write_targets import" in p.read_text()
        or "import write_targets" in p.read_text()
    }
    assert users == {"alphaess_adapter.py", "easee_write.py"}
    # It takes no options or entry data, so a stored value cannot reach it.
    assert list(inspect.signature(resolve_step).parameters) == [
        "domain",
        "service",
        "entity_id",
    ]


def test_flow_schemas_expose_no_override_field() -> None:
    from custom_components.alpha_ems_manager import config_flow

    text = inspect.getsource(config_flow).lower()
    assert "e2e" not in text
    assert "write_target" not in text


# -- the two send sites -------------------------------------------------------


def _hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    hass.states.get.return_value = MagicMock(
        attributes={"options": list(STANDARD_OPTIONS)}
    )
    return hass


def _sent(hass):
    return [
        (c.args[0], c.args[1], c.args[2])
        for c in hass.services.async_call.await_args_list
    ]


def test_battery_default_sends_the_original_targets() -> None:
    steps = _arm()
    hass = _hass()
    asyncio.run(async_execute(hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE))
    sent = _sent(hass)
    assert len(sent) == len(steps)
    for step, (domain, service, data) in zip(steps, sent, strict=True):
        assert (domain, service) == (step.domain, step.service)
        assert data["entity_id"] == step.entity_id


def test_battery_override_redirects_only_the_mapped_step(monkeypatch) -> None:
    _mark(monkeypatch, _power_entry())
    steps = _arm()
    hass = _hass()
    asyncio.run(async_execute(hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE))
    for step, (domain, service, data) in zip(steps, _sent(hass), strict=True):
        if step.entity_id == DISPATCH_POWER:
            assert (domain, service) == ("sim_inverter", "set_value")
            assert data["entity_id"] == SIM_POWER
            assert data["value"] == step.value
        else:
            assert (domain, service) == (step.domain, step.service)
            assert data["entity_id"] == step.entity_id


def test_harness_mapping_sends_a_stop_as_a_stop(monkeypatch) -> None:
    # Through the send site with the restart-cycle/e2e harness's own mapping:
    # the Dispatch stop (enable off) reached the simulated inverter as turn_on,
    # so the enable read back on and every stop logged a read-back warning.
    from scripts.dashboard_e2e import seed

    _mark(monkeypatch, seed.write_targets())
    stop = plan_dispatch_stop()
    hass = _hass()
    asyncio.run(async_execute(hass, stop, intent=EXECUTION_INTENT_GRID_CHARGE))
    assert _sent(hass) == [
        ("sim_inverter", "turn_off", {"entity_id": SIM_ENABLE}),
    ]
    arm = _arm()
    hass = _hass()
    asyncio.run(async_execute(hass, arm, intent=EXECUTION_INTENT_GRID_CHARGE))
    enable = [sent for sent in _sent(hass) if sent[2]["entity_id"] == SIM_ENABLE]
    assert [(domain, service) for domain, service, _ in enable] == [
        ("sim_inverter", "turn_on")
    ]


def test_refusal_still_sees_the_original_constants(monkeypatch) -> None:
    _mark(monkeypatch, _power_entry())
    bad = (CommandStep("input_number", "set_value", DISPATCH_POWER, 2.3),)
    hass = _hass()
    with pytest.raises(ControlActionNotPermitted):
        asyncio.run(async_execute(hass, bad, intent=EXECUTION_INTENT_GRID_CHARGE))
    hass.services.async_call.assert_not_awaited()


def _ev_write(hass):
    state = EvWriteState()

    async def read():
        return state.last_written

    return asyncio.run(
        async_write_ev_limit(
            hass,
            EvIntent(True, 6 * 690.0, 6.0, NOW),
            {
                "ev_control_enabled": True,
                "ev_control_stage": "live",
                "ev_charger_device": "synthetic-device",
            },
            control_mode="active",
            state=state,
            read_limit=read,
            now=NOW,
        )
    )


def test_charger_default_and_override(monkeypatch) -> None:
    hass = _hass()
    _ev_write(hass)
    (domain, service, data) = _sent(hass)[0]
    assert (domain, service) == ("easee", "set_charger_dynamic_limit")
    assert data["device_id"] == "synthetic-device"

    _mark(
        monkeypatch,
        {
            CHARGER_KEY: {
                "domain": "sim_inverter",
                "service": "set_charger_dynamic_limit",
            }
        },
    )
    hass2 = _hass()
    _ev_write(hass2)
    (domain2, service2, data2) = _sent(hass2)[0]
    assert (domain2, service2) == ("sim_inverter", "set_charger_dynamic_limit")
    assert data2 == data


def test_release_flag_and_shadow_default_untouched() -> None:
    from custom_components.alpha_ems_manager import const

    assert const.CONTROL_MODE_SHADOW == "shadow"
