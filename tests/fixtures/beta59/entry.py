"""Invented beta.59 config entry (minor 2 shape) for the 2.3 -> 2.4 migration tests.

Standard library only. Every value is made up: ``sensor.test_*`` entity ids and
round numbers. ``ENTRY_ID`` matches ``seed.ENTRY_ID`` so the stored documents of
``seed.py`` belong to this entry.
"""

from __future__ import annotations

from typing import Any

from .seed import ENTRY_ID

#: The FQP entry id the beta.59 entry points at (invented).
FRANK_ENTRY_ID = "01TESTFRANKENTRY"

#: Config-entry ``data`` as the beta.59 config flow wrote it, with an FQP link.
DATA_WITH_FRANK: dict[str, Any] = {
    "name": "Test Home",
    "house_load_entity": "sensor.test_house_load",
    "frank_entry_id": FRANK_ENTRY_ID,
}
#: The same entry without an FQP link.
DATA_WITHOUT_FRANK: dict[str, Any] = {
    "name": "Test Home",
    "house_load_entity": "sensor.test_house_load",
}
#: ``options`` of a beta.59 entry that has been through the 2.2 steering step.
OPTIONS: dict[str, Any] = {
    "control_horizon_minutes": 45,
    "steering": "ems_lp",
    "custom_note": [1, 2, 3],
}
__all__ = [
    "DATA_WITHOUT_FRANK",
    "DATA_WITH_FRANK",
    "ENTRY_ID",
    "FRANK_ENTRY_ID",
    "OPTIONS",
]
