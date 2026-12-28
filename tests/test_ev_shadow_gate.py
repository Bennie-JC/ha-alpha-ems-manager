"""The hard EV shadow gate: nothing reaches the charger or the car unless live.

Five gate sites each have their own test that goes red when only that gate is
removed: ``async_write_ev_limit``, ``async_write_ev``, ``_call_service``,
``ShadowRunner._write_ev`` and ``ShadowRunner._write_ev_generic``.
"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import (
    easee_write,
    ems_runner,
    ev_adapter,
    migration,
)
from custom_components.alpha_ems_manager.const import (
    CONF_EV_CONTROL_STAGE,
    DEFAULT_EV_CONTROL_STAGE,
)
from custom_components.alpha_ems_manager.easee_write import EvWriteState
from custom_components.alpha_ems_manager.ev_adapter import (
    EvAdapterState,
    ev_capabilities,
    ev_write_allowed,
)

from .test_ev_adapter import CURRENT, NOW, _intent
from .test_ev_adapter import _hass as _generic_hass
from .test_ev_write_site import (
    DEVICE,
    _coordinator,
    _hass,
    _runner,
    _write,
)
from .test_ev_write_site import _intent as _easee_intent
from .test_ev_write_site import _options as _easee_options

PKG = Path(ems_runner.__file__).parent

# Everything that could open a write is on; only the stage is under test.
_ALL_ON = {"ev_planning_enabled": True, "permit_ev": True}


def _shadow(options: dict) -> dict:
    out = {**options, **_ALL_ON}
    out.pop(CONF_EV_CONTROL_STAGE, None)
    return out


# -- AC-1: the pure predicate -------------------------------------------------


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, False),
        ({"ev_control_enabled": True, "permit_ev": True}, False),
        ({CONF_EV_CONTROL_STAGE: None}, False),
        ({CONF_EV_CONTROL_STAGE: "shadow"}, False),
        ({CONF_EV_CONTROL_STAGE: "Live"}, False),
        ({CONF_EV_CONTROL_STAGE: "LIVE"}, False),
        ({CONF_EV_CONTROL_STAGE: " live"}, False),
        ({CONF_EV_CONTROL_STAGE: "on"}, False),
        ({CONF_EV_CONTROL_STAGE: True}, False),
        ({CONF_EV_CONTROL_STAGE: ""}, False),
        ({CONF_EV_CONTROL_STAGE: "live"}, True),
    ],
)
def test_ev_write_allowed_only_for_the_exact_live_value(options, expected):
    assert ev_write_allowed(options) is expected


@pytest.mark.parametrize("stage", [None, "shadow", "Live", "live"])
@pytest.mark.parametrize("joint", [True, False])
def test_shadow_joint_option_never_changes_the_gate(stage, joint):
    base = {} if stage is None else {CONF_EV_CONTROL_STAGE: stage}
    with_option = {**base, "ev_shadow_joint_enabled": joint}
    assert ev_write_allowed(with_option) is ev_write_allowed(base)
    assert ev_write_allowed({"ev_shadow_joint_enabled": joint}) is False


def test_default_stage_is_shadow_and_options_none_is_closed():
    assert DEFAULT_EV_CONTROL_STAGE == "shadow"
    assert ev_write_allowed({CONF_EV_CONTROL_STAGE: DEFAULT_EV_CONTROL_STAGE}) is False
    assert ev_write_allowed(None) is False


# -- AC-2: the migration ------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"ev_control_enabled": True},
        {"permit_ev": True},
        {"ev_control_enabled": True, "permit_ev": True, "other": [1]},
    ],
)
def test_migration_sets_shadow_and_changes_nothing_else(options):
    once = migration.map_ev_control_stage(options)
    assert once == {**options, "ev_control_stage": "shadow"}
    assert migration.map_ev_control_stage(once) == once
    assert "ev_control_stage" not in options  # the input is not mutated


def test_migration_keeps_an_existing_live_and_is_idempotent():
    options = {"ev_control_enabled": True, "ev_control_stage": "live"}
    once = migration.map_ev_control_stage(options)
    assert once == options
    assert migration.map_ev_control_stage(once) == once


# -- AC-3/AC-4: through the runner, 8 cycles ----------------------------------


def test_easee_path_shadow_zero_calls_over_8_cycles_and_counts():
    options = _shadow(_easee_options())
    coord = _coordinator(options, "active")
    runner = _runner(_easee_intent(10.0))
    runner.ev_plan = replace(runner.ev_plan, would_write=True)
    for cycle in range(1, 9):
        asyncio.run(runner._write_ev(coord))
        assert runner.write_attempts_blocked == cycle
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_result.status == "skipped"
    assert runner.ev_write.last_result.detail == "ev_shadow"
    assert runner.ev_write.last_written is None
    assert runner.would_write["ev"]["would_write"] is True


def test_generic_path_shadow_zero_calls_over_8_cycles_and_counts():
    options = _shadow(CURRENT)
    hass = _generic_hass()
    coord = _coordinator(options, "active")
    coord.hass = hass
    runner = ems_runner.ShadowRunner()
    runner.ev_plan = ems_runner.EvDevicePlan(_intent(10.0), 2.0, 2000.0, None, 1)
    for cycle in range(1, 9):
        asyncio.run(runner._write_ev(coord))
        assert runner.write_attempts_blocked == cycle
    hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_result.detail == "ev_shadow"
    assert runner.ev_adapter.last_on is None


def test_live_stage_still_writes_through_the_runner(monkeypatch):
    monkeypatch.setattr(ev_adapter, "RETRY_INTERVAL_S", 0.0)
    coord = _coordinator(_easee_options(), "active")
    runner = _runner(_easee_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    assert coord.hass.services.async_call.await_count == 1
    assert runner.write_attempts_blocked == 0


# -- AC-7: one named test per gate site ---------------------------------------


def test_site_async_write_ev_limit_blocks_shadow():
    hass = _hass()
    options = _shadow(_easee_options())
    result = _write(hass, _easee_intent(10.0), options)
    assert (result.status, result.detail) == ("skipped", "ev_shadow")
    hass.services.async_call.assert_not_called()


def test_site_async_write_ev_limit_restore_zero_amp_path_is_gated():
    # A restored entry in force and an off intent: the 0 A clear is gated too.
    hass = _hass()
    state = EvWriteState()
    state.last_written = 10.0
    state.written_at = NOW
    options = _shadow(_easee_options())
    result = _write(hass, _easee_intent(0.0, on=False), options, state=state)
    assert (result.status, result.detail) == ("skipped", "ev_shadow")
    hass.services.async_call.assert_not_called()
    assert state.last_written == 10.0


def test_site_async_write_ev_blocks_shadow():
    hass = _generic_hass()
    options = _shadow(CURRENT)
    state = EvAdapterState()
    result = asyncio.run(
        ev_adapter.async_write_ev(
            hass,
            ev_capabilities(options),
            _intent(10.0),
            state,
            options=options,
            control_mode="active",
            now=NOW,
        )
    )
    assert (result.status, result.detail) == ("skipped", "ev_shadow")
    hass.services.async_call.assert_not_called()


def test_site_call_service_blocks_shadow_and_passes_live():
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    for options in (None, {}, {CONF_EV_CONTROL_STAGE: "shadow"}):
        with pytest.raises(PermissionError):
            asyncio.run(
                ev_adapter._call_service(
                    hass, "switch", "turn_on", {}, {}, options=options
                )
            )
    hass.services.async_call.assert_not_called()
    asyncio.run(
        ev_adapter._call_service(
            hass, "switch", "turn_on", {}, {}, options={CONF_EV_CONTROL_STAGE: "live"}
        )
    )
    assert hass.services.async_call.await_count == 1


def test_site_write_ev_blocks_before_any_writer(monkeypatch):
    easee = AsyncMock()
    generic = AsyncMock()
    monkeypatch.setattr(ems_runner, "async_write_ev_limit", easee)
    monkeypatch.setattr(ems_runner, "async_write_ev", generic)
    for options in (_shadow(_easee_options()), _shadow(CURRENT)):
        coord = _coordinator(options, "active")
        runner = _runner(_easee_intent(10.0))
        runner.ev_plan = replace(runner.ev_plan, would_write=True)
        asyncio.run(runner._write_ev(coord))
        assert runner.write_attempts_blocked == 1
        assert runner.would_write["ev"]["would_write"] is True
    easee.assert_not_awaited()
    generic.assert_not_awaited()


def test_site_write_ev_generic_blocks_before_the_adapter(monkeypatch):
    generic = AsyncMock()
    monkeypatch.setattr(ems_runner, "async_write_ev", generic)
    options = _shadow(CURRENT)
    coord = _coordinator(options, "active")
    runner = _runner(_easee_intent(10.0))
    asyncio.run(
        runner._write_ev_generic(
            coord, runner.ev_plan, options, ev_capabilities(options), None
        )
    )
    generic.assert_not_awaited()


# -- AC-6: AST ----------------------------------------------------------------


def _is_gate(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.If):
        return False
    test = stmt.test
    if (
        isinstance(test, ast.BoolOp)
        and isinstance(test.op, ast.And)
        and len(test.values) == 2
        and ast.unparse(test.values[0]) == "not manual"
    ):
        # The one manual bypass (#4038): only the stage check is skipped.
        test = test.values[1]
    if not (isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)):
        return False
    call = test.operand
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "ev_write_allowed"
    ):
        return False
    return isinstance(stmt.body[-1], ast.Return | ast.Raise)


def _first_statement(fn: ast.AsyncFunctionDef | ast.FunctionDef) -> ast.stmt:
    body = list(fn.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return body[0]


def _service_functions(
    tree: ast.Module,
) -> list[ast.AsyncFunctionDef | ast.FunctionDef]:
    """Outermost functions whose subtree sends a service call (or uses the sender)."""
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Attribute) and func.attr == "async_call") or (
                isinstance(func, ast.Name)
                and func.id in ("_call_service", "_call_limit", "_call_action")
            ):
                found.append(fn)
                break
    # Keep the outermost only: a nested helper is covered by its enclosing gate.
    nested = {
        id(inner)
        for outer in found
        for inner in ast.walk(outer)
        if inner is not outer and inner in found
    }
    return [fn for fn in found if id(fn) not in nested]


@pytest.mark.parametrize("module", ["easee_write.py", "ev_adapter.py"])
def test_every_service_function_starts_with_the_gate(module):
    tree = ast.parse((PKG / module).read_text())
    functions = _service_functions(tree)
    assert functions, "the module must contain a service call"
    # The write-site helpers of easee_write are gate-free on purpose: only the
    # gated ``async_write_ev_limit`` may call them (checked below).
    # ``_send_release`` (the Easee ``start``/``resume`` release, #4470) is one of
    # them; it reaches ``_call_action`` and is itself called only from the gate.
    helpers = (
        {"_call_limit", "_call_action", "_send_release"}
        if module == "easee_write.py"
        else set()
    )
    for fn in functions:
        if fn.name in helpers:
            continue
        assert _is_gate(_first_statement(fn)), f"{module}:{fn.name} has no gate"
    names = {fn.name for fn in functions} - helpers
    for helper in helpers:
        assert helper in {fn.name for fn in functions}
        owners = {
            fn.name
            for fn in ast.walk(tree)
            if isinstance(fn, ast.AsyncFunctionDef | ast.FunctionDef)
            for n in ast.walk(fn)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == helper
        }
        allowed = {"async_write_ev_limit", "call"}
        if helper == "_call_action":
            allowed.add("_send_release")
        assert owners <= allowed, (helper, owners)
    expected = {
        "easee_write.py": {"async_write_ev_limit"},
        "ev_adapter.py": {"_call_service", "async_write_ev"},
    }[module]
    assert names == expected


def test_the_ast_checker_flags_a_missing_gate():
    source = (
        "async def f(hass, options):\n"
        '    """doc"""\n'
        "    await hass.services.async_call('a', 'b', {})\n"
    )
    fn = _service_functions(ast.parse(source))[0]
    assert not _is_gate(_first_statement(fn))
    ok = (
        "async def f(hass, options):\n"
        "    if not ev_write_allowed(options):\n"
        "        return None\n"
        "    await hass.services.async_call('a', 'b', {})\n"
    )
    assert _is_gate(_first_statement(_service_functions(ast.parse(ok))[0]))


def test_device_constant_is_used():
    # Keeps the shared Easee helper import honest.
    assert DEVICE
    assert easee_write.SKIPPED == "skipped"


# -- unload: the stage gate ---------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        {k: v for k, v in _easee_options().items() if k != CONF_EV_CONTROL_STAGE},
        _easee_options(ev_control_stage="shadow"),
        _easee_options(ev_control_enabled=False),
    ],
    ids=["default_stage", "shadow_stage", "control_disabled"],
)
async def test_unload_in_shadow_sends_nothing(
    hass, setup_integration, monkeypatch, options
):
    from .test_ev_write_site import run_real_unload

    calls, coordinator, result = await run_real_unload(
        hass, setup_integration, monkeypatch, options=options
    )
    assert result is True
    assert calls == []
    assert coordinator.ems_shadow.ev_write.last_written == 10.0


def test_session_decision_in_shadow_sends_nothing():
    from types import SimpleNamespace

    coord = _coordinator(_shadow(_easee_options()), "active")
    coord.hass.states.get = lambda eid: SimpleNamespace(state="6.0", attributes={})
    runner = _runner(_easee_intent(10.0))
    runner._ev_charging = True
    for _ in range(3):
        asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_written is None
    assert runner.ev_write.last_result.detail == "ev_shadow"
    assert runner.ev_write.session_decision == "left_running"
    assert runner.write_attempts_blocked == 3
