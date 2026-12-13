"""Shared harness of the install-type matrix.

``matrix_entry`` sets up a config entry for one case. Parametrise a test with
``@pytest.mark.parametrize("matrix_case", select("pairwise"), ids=...)`` or use
``CASE_SETS``; by default the fixture runs the minimal set. Installations are
built only through ``scenarios_adapter``.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.conftest import TEST_TIMEZONE

from . import scenarios_adapter
from .cases import Case, minimal_cases


def case_id(case: Case) -> str:
    return case.id


@pytest.fixture(params=minimal_cases(), ids=case_id)
def matrix_case(request: pytest.FixtureRequest) -> Case:
    """The case under test; override with ``parametrize(..., indirect=False)``."""
    return request.param


@pytest.fixture
async def matrix_entry(
    hass: HomeAssistant,
    matrix_case: Case,
    mock_config_entry: MockConfigEntry,
) -> MockConfigEntry:
    """A loaded Alpha EMS entry for ``matrix_case``."""
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    return await scenarios_adapter.setup_installation(
        hass, matrix_case, mock_config_entry
    )
