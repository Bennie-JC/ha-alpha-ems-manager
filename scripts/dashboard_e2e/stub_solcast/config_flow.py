"""Minimal config flow so Home Assistant sets up the seeded stub entry."""

from __future__ import annotations

from homeassistant import config_entries

from . import DOMAIN


class StubFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """No user flow: the harness seeds the entry directly."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        return self.async_abort(reason="seeded_by_the_harness")
