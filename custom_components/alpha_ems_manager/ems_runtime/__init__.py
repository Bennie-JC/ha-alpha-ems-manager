"""EMS-NG runtime glue moved out of the coordinator (re-exports only)."""

from .deprecation_notices import (
    clear_deprecation_issues,
    remove_retired_sensor_entries,
    sync_deprecation_issues,
    sync_tariff_rules_issue,
)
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
    record_indoor,
    record_issued_champion,
    record_outdoor,
    resolve_inverter_profile,
    restore_component_bias,
    restore_learned_battery,
    retry_inverter_profile,
    schedule_battery_learning,
    schedule_weather_learning,
    teach_load,
    teach_pv,
)
from .ledger import feed_weekly_ledger
from .outage_shadow import run_outage_shadow
from .owner_notices import clear_owner_issues, sync_owner_issue
from .shadow import (
    _refresh_marker as refresh_restart_marker,
)
from .shadow import (
    live_targets,
    run_shadow,
    sync_fallback_issues,
)

__all__ = [
    "EmsHooks",
    "clear_deprecation_issues",
    "clear_owner_issues",
    "feed_weekly_ledger",
    "fire_finalised_quarter",
    "fire_refresh",
    "learn_battery",
    "live_targets",
    "persist_learned",
    "record_indoor",
    "record_issued_champion",
    "record_outdoor",
    "refresh_restart_marker",
    "register_finalised_quarter",
    "register_refresh",
    "remove_retired_sensor_entries",
    "resolve_inverter_profile",
    "restore_component_bias",
    "restore_learned_battery",
    "retry_inverter_profile",
    "run_outage_shadow",
    "run_shadow",
    "schedule_battery_learning",
    "schedule_weather_learning",
    "sync_deprecation_issues",
    "sync_fallback_issues",
    "sync_owner_issue",
    "sync_tariff_rules_issue",
    "teach_load",
    "teach_pv",
]
