"""Fix flow of the device-function repair issues.

The supplier-terms confirmation flow is gone (D-0314); the supplier terms are
confirmed on the economics page of the options flow.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_DEVICE_ROLES,
    CONF_DEVICE_ROLES_CONFIRMED,
    DEVICE_ROLES,
    DOMAIN,
)
from .ems_runtime.dashboard_sync import async_rebuild_dashboard
from .ems_runtime.device_functions import (
    is_device_function_issue,
    with_confirmed,
)


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Return the fix flow of ``issue_id``; an unknown id is an error."""
    if issue_id.startswith("dashboard_outdated_"):
        return DashboardRebuildRepairFlow(data or {})
    if is_device_function_issue(issue_id):
        return DeviceFunctionRepairFlow(data or {})
    raise ValueError(f"unknown repair issue: {issue_id}")


class DashboardRebuildRepairFlow(RepairsFlow):
    """Confirm and run a dashboard rebuild; changes no entry option."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry_id = self._data.get("entry_id")
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if entry is None or entry.domain != DOMAIN:
            return self.async_abort(reason="entry_not_found")
        if user_input is not None:
            if not await async_rebuild_dashboard(self.hass, entry):
                return self.async_abort(reason="rebuild_failed")
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}))


class DeviceFunctionRepairFlow(RepairsFlow):
    """Let the user pick the stored role of one uncertain device.

    Offers exactly the ``DEVICE_ROLES`` values, pre-selected with the suggested
    role. The pick is stored as the role and recorded as confirmed (also when
    it is ``base``), so the issue never returns.
    """

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Open the form; the start data is not a submitted form."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry_id = self._data.get("entry_id")
        stat_id = self._data.get("stat_id")
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if entry is None or entry.domain != DOMAIN or not stat_id:
            return self.async_abort(reason="entry_not_found")
        suggested = self._data.get("suggested_role")
        if suggested not in DEVICE_ROLES:
            suggested = "base"
        if user_input is not None:
            role = user_input.get("role")
            if role not in DEVICE_ROLES:
                return self.async_abort(reason="invalid_role")
            stored = entry.options.get(CONF_DEVICE_ROLES)
            roles = dict(stored) if isinstance(stored, dict) else {}
            roles[stat_id] = role
            self.hass.config_entries.async_update_entry(
                entry,
                options={
                    **entry.options,
                    CONF_DEVICE_ROLES: roles,
                    CONF_DEVICE_ROLES_CONFIRMED: with_confirmed(
                        entry.options, [stat_id]
                    ),
                },
            )
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required("role", default=suggested): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=list(DEVICE_ROLES),
                            mode=selector.SelectSelectorMode.DROPDOWN,
                            translation_key="device_role",
                        )
                    )
                }
            ),
            description_placeholders={
                "name": str(self._data.get("name") or "-"),
                "area": str(self._data.get("area") or "-"),
                "function": str(self._data.get("function") or "-"),
            },
        )
