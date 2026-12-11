"""The integration's own battery and charger writes carry a recognisable context."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import Context
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import easee_write
from custom_components.alpha_ems_manager.alphaess_adapter import async_execute
from custom_components.alpha_ems_manager.alphaess_device import plan_release_marker
from custom_components.alpha_ems_manager.easee_write import (
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.own_context import OwnContextRegistry

PKG = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
OPTIONS = {"ev_control_enabled": True, "ev_charger_device": "synthetic-device-id"}


def _hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    return hass


def _write_ev(hass, registry=None):
    kwargs = {} if registry is None else {"context_registry": registry}
    now = dt_util.utcnow()
    intent = EvIntent(True, 5520.0, 8.0, now)

    async def read_limit():
        return None  # first write: nothing written yet, never consulted

    return asyncio.run(
        async_write_ev_limit(
            hass,
            intent,
            OPTIONS,
            control_mode="active",
            state=EvWriteState(),
            read_limit=read_limit,
            now=now,
            **kwargs,
        )
    )


def test_registry_is_bounded_and_evicts_the_oldest() -> None:
    reg = OwnContextRegistry()
    contexts = [reg.new_context() for _ in range(65)]
    assert all(isinstance(c, Context) for c in contexts)
    assert len(reg) == 64
    assert not reg.contains(contexts[0].id)
    assert reg.contains(contexts[1].id)
    assert reg.contains(contexts[-1].id)
    assert not reg.contains("unknown")


def test_async_execute_passes_a_registered_context() -> None:
    hass, reg = _hass(), OwnContextRegistry()
    steps = plan_release_marker()
    sent = asyncio.run(async_execute(hass, steps, context_registry=reg))
    assert sent == len(steps) > 0
    for call in hass.services.async_call.call_args_list:
        assert reg.contains(call.kwargs["context"].id)


def test_ev_write_passes_a_registered_context(monkeypatch) -> None:
    monkeypatch.setattr(easee_write, "EV_CONTROL_EXECUTION_AVAILABLE", True)
    hass, reg = _hass(), OwnContextRegistry()
    _write_ev(hass, reg)
    hass.services.async_call.assert_awaited_once()
    assert reg.contains(hass.services.async_call.call_args.kwargs["context"].id)


def test_without_a_registry_no_context_argument_is_added(monkeypatch) -> None:
    monkeypatch.setattr(easee_write, "EV_CONTROL_EXECUTION_AVAILABLE", True)
    hass = _hass()
    _write_ev(hass)
    assert "context" not in hass.services.async_call.call_args.kwargs
    assert hass.services.async_call.call_args.kwargs == {"blocking": True}

    hass = _hass()
    steps = plan_release_marker()
    asyncio.run(async_execute(hass, steps))
    for call in hass.services.async_call.call_args_list:
        assert call.kwargs == {"blocking": True}


def _write_calls(filename: str, name: str) -> list[ast.Call]:
    tree = ast.parse((PKG / filename).read_text())
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == name
    ]


def test_every_call_site_passes_a_context_registry() -> None:
    expected = {
        ("coordinator.py", "async_execute", "self.own_contexts", 3),
        ("ems_runner.py", "async_write_ev_limit", "coordinator.own_contexts", 1),
    }
    for filename, name, value, count in expected:
        calls = _write_calls(filename, name)
        assert len(calls) == count, (filename, name)
        for call in calls:
            kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
            assert kw.get("context_registry") == value, (filename, name)
