"""Required keys of the Lovelace card types the dashboard generator may emit.

Taken from the public Home Assistant dashboard documentation and frontend
card editors for the version in ``scripts.dashboard_e2e.RELEASE_CHECK_HA_VERSION``
(https://www.home-assistant.io/dashboards/). The frontend schema changes
between versions; the browser test is the ground truth, this is the fast
pre-check.
"""

from __future__ import annotations

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION

FRONTEND_VERSION = RELEASE_CHECK_HA_VERSION

_PERIOD_CALENDAR = {"day", "week", "month", "year"}

CARD_SCHEMA: dict[str, dict] = {
    "statistic": {
        "required": ["entity", "period", "stat_type"],
        "enums": {
            "stat_type": {"mean", "min", "max", "sum", "state", "change"},
        },
    },
    "statistics-graph": {
        "required": ["entities", "stat_types", "period"],
        "enums": {},
    },
    "energy-distribution": {"required": [], "enums": {}},
    "energy-usage-graph": {"required": [], "enums": {}},
    "energy-sources-table": {"required": [], "enums": {}},
    "history-graph": {"required": ["entities"], "enums": {}},
    "entities": {"required": ["entities"], "enums": {}},
    "gauge": {"required": ["entity"], "enums": {}},
    "tile": {"required": ["entity"], "enums": {}},
    "glance": {"required": ["entities"], "enums": {}},
    "markdown": {"required": ["content"], "enums": {}},
    "horizontal-stack": {"required": ["cards"], "enums": {}},
    "vertical-stack": {"required": ["cards"], "enums": {}},
    # Core conditional card: ``conditions`` plus one nested ``card`` (the nested
    # card is validated like any other because the walker recurses into it).
    "conditional": {
        "required": ["conditions", "card"],
        "enums": {},
        "allowed_keys": {"type", "conditions", "card", "visibility"},
    },
}

#: Keys of a conditional-card condition: the legacy ``entity`` form and the
#: newer ``condition: state`` form both carry ``state`` or ``state_not``; a
#: ``condition: numeric_state`` carries ``above`` and/or ``below``. Either form may
#: read an ``attribute`` instead of the state.
CONDITION_STATE_KEYS = {"state", "state_not"}
CONDITION_NUMERIC_KEYS = {"above", "below"}
CONDITION_ALLOWED_KEYS = (
    {"condition", "entity", "attribute"} | CONDITION_STATE_KEYS | CONDITION_NUMERIC_KEYS
)

#: Container node types that are not cards (layout); their ``cards`` are walked.
LAYOUT_TYPES = {"sections", "grid"}

PERIOD_CALENDAR_VALUES = _PERIOD_CALENDAR
