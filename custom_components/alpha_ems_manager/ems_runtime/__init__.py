"""EMS-NG runtime glue moved out of the coordinator (re-exports only)."""

from .hooks import (
    EmsHooks,
    fire_finalised_quarter,
    fire_refresh,
    register_finalised_quarter,
    register_refresh,
)
from .learned import (
    learn_battery,
    persist_learned,
    record_outdoor,
    schedule_battery_learning,
    schedule_weather_learning,
    teach_load,
    teach_pv,
)
from .ledger import feed_weekly_ledger
from .shadow import live_targets, run_shadow, sync_fallback_issues

__all__ = [
    "EmsHooks",
    "feed_weekly_ledger",
    "fire_finalised_quarter",
    "fire_refresh",
    "learn_battery",
    "live_targets",
    "persist_learned",
    "record_outdoor",
    "register_finalised_quarter",
    "register_refresh",
    "run_shadow",
    "schedule_battery_learning",
    "schedule_weather_learning",
    "sync_fallback_issues",
    "teach_load",
    "teach_pv",
]
