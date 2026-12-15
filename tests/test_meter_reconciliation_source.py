"""The meter_reconciliation diagnostics block lists both counters and their state."""

from __future__ import annotations

from collections import deque
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

EXPORT = "sensor.test_export_total"
IMPORT = "sensor.test_import_total"


def _block(export, import_, export_reading, import_reading) -> dict:
    c = object.__new__(AlphaEmsCoordinator)
    c.config = SimpleNamespace(
        grid_power_entity="sensor.test_power",
        grid_export_energy_entity=export,
        grid_import_energy_entity=import_,
    )
    c._meter_audits = deque()
    c.read_grid_export_counter_kwh = lambda: export_reading
    c.read_grid_import_counter_kwh = lambda: import_reading
    return c._meter_reconciliation_block()


def test_source_lists_both_counter_entities() -> None:
    source = _block(EXPORT, IMPORT, 1.0, 2.0)["source"]
    assert source["cumulative_export_entity"] == EXPORT
    assert source["cumulative_import_entity"] == IMPORT


@pytest.mark.parametrize(
    ("entity", "reading", "expected"),
    [
        (None, None, "not_configured"),
        ("sensor.test_counter", None, "unavailable"),
        ("sensor.test_counter", 3.0, "ok"),
    ],
)
@pytest.mark.parametrize("which", ["export", "import"])
def test_counter_state_per_counter(which, entity, reading, expected) -> None:
    other = "sensor.test_other"
    if which == "export":
        block = _block(entity, other, reading, 1.0)
    else:
        block = _block(other, entity, 1.0, reading)
    assert block["counters"][which] == expected
    assert block["counters"]["export" if which == "import" else "import"] == "ok"
