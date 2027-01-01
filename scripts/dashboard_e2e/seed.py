"""Seed content for the real-HA harness: synthetic config entry and sources only.

Standard library only. Every entity id is invented (``sensor.test_*``); nothing
here comes from a real installation.
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.dashboard_e2e import helper_surface  # noqa: E402
from tests.fixtures import beta58_seed as fixture  # noqa: E402

DOMAIN = "alpha_ems_manager"
#: The working-tree integration that gets copied into the temp config dir.
INTEGRATION_SOURCE = ROOT / "custom_components" / DOMAIN
ENTRY_TITLE = "Test EMS"
#: Supplier of the confirmed scenarios: the bundled Frank Energie dynamic profile.
#: From the first day after the netting end a plan quarter without a resolved
#: supplier profile is blocked (``no_supplier_profile``), so "confirmed" cannot
#: rest on the plain options alone: the planning horizon crosses 1 January 2027
#: from 31 December on, and every day after it. The 2027 profile is confirmed by
#: the catalogue; the user confirms the 2026 profile (``confirmed_user_terms``).
CONFIRMED_SUPPLIER_ID = "frank-energie"
CONFIRMED_CONTRACT_ID = "dynamic"
REGISTRY_FILE = (
    ROOT / "custom_components" / DOMAIN / "ems" / "tariffs" / "data" / "registry.json"
)

#: Supplier components that never block trading (fixed monthly amounts and the
#: conditional bonus). A copy of ``terms.NON_BLOCKING_KINDS``: importing the
#: integration would need Home Assistant; a harness test keeps the two equal.
NON_BLOCKING_KINDS = frozenset(
    {"fixed_monthly", "feed_in_fee_fixed_month", "feed_in_bonus"}
)
#: Days from today the blocked supplier's profile must stay valid: the seeded
#: prices and the planning horizon run into tomorrow.
BLOCKED_PROFILE_DAYS = 3


#: Tariff options that make the tariffs confirmed: the user's own energy tax, a
#: rules date in the past (so import and export differ) and the supplier above.
#: The ``blocked`` scenario sets only an unconfirmed supplier
#: (``blocked_tariff_options``). Invented values.
CONFIRMED_TARIFF_OPTIONS = {
    "tariff_rules_from": "2020-01-01",
    "energy_tax_eur_kwh": 0.1,
    "export_tax_refund_eur_kwh": 0.0,
    "supplier_id": CONFIRMED_SUPPLIER_ID,
    "contract_id": CONFIRMED_CONTRACT_ID,
}


def blocked_tariff_options(
    today: date, registry_file: Path = REGISTRY_FILE
) -> dict[str, str]:
    """A supplier whose catalogue profiles leave a trading component unconfirmed.

    The ``blocked`` scenario needs tariffs that stay unconfirmed on whatever day
    the harness runs, with a resolved profile so the price sensors still show a
    price. Leaving the supplier unset let the FQP migration pick Frank Energie,
    whose profile the catalogue confirms from 1 January 2027: from then on the
    plan was no longer blocked. This picks, from the bundled catalogue, the first
    supplier and contract (sorted) whose profile on ``today`` and on each of the
    next ``BLOCKED_PROFILE_DAYS`` days has an unconfirmed decision-relevant
    component. No user terms are seeded, so nothing confirms it.
    """
    registry = json.loads(registry_file.read_text(encoding="utf-8"))
    days = [
        (today + timedelta(days=n)).isoformat() for n in range(BLOCKED_PROFILE_DAYS + 1)
    ]

    def unconfirmed_on(pair: tuple[str, str], day: str) -> bool:
        return any(
            (p["supplier_id"], p["contract_id"]) == pair
            and p["valid_from"] <= day < (p["valid_to"] or "9999")
            and any(
                not c["confirmed"] and c["kind"] not in NON_BLOCKING_KINDS
                for c in p["components"]
            )
            for p in registry["profiles"]
        )

    pairs = sorted({(p["supplier_id"], p["contract_id"]) for p in registry["profiles"]})
    for pair in pairs:
        if all(unconfirmed_on(pair, day) for day in days):
            return {"supplier_id": pair[0], "contract_id": pair[1]}
    raise ValueError(
        f"no catalogue profile with an unconfirmed trading component on {days[0]}"
    )


def confirmed_user_terms(registry_file: Path = REGISTRY_FILE) -> dict[str, Any]:
    """The user's confirmation of every unconfirmed component of the 2026 profile.

    Read from the bundled catalogue (a JSON file: importing the integration would
    need Home Assistant), so a catalogue update cannot leave the seed unconfirmed.
    """
    registry = json.loads(registry_file.read_text(encoding="utf-8"))
    for profile in registry["profiles"]:
        if (
            profile["supplier_id"] == CONFIRMED_SUPPLIER_ID
            and profile["contract_id"] == CONFIRMED_CONTRACT_ID
            and profile["valid_from"] <= "2026-06-01" < (profile["valid_to"] or "9999")
        ):
            comps = profile["components"]
            return {
                "confirmations": [
                    {
                        "version": profile["version"],
                        "valid_from": profile["valid_from"],
                        "components": sorted(
                            {c["kind"] for c in comps if not c["confirmed"]}
                        ),
                        "conditions": sorted(
                            {c["condition"] for c in comps if c.get("condition")}
                        ),
                    }
                ]
            }
    raise ValueError("no 2026 profile of the confirmed supplier in the catalogue")


#: Synthetic ids only: a pin test asserts every id starts with ``sensor.test_``.
SOURCE_ENTITY_IDS = tuple(row[0] for row in fixture.SOURCE_STATES)


def _source_row(row: tuple) -> dict[str, Any]:
    entity_id, state, unit, device_class, state_class = row
    return {
        "entity_id": entity_id,
        "state": state,
        "unit": unit,
        "device_class": device_class,
        "state_class": state_class,
    }


def configuration_yaml(port: int) -> str:
    """The HA ``configuration.yaml``: a minimal stack plus template sources.

    JSON is valid YAML, so the template block is dumped with ``json.dumps``.
    """
    sources = [_source_row(row) for row in fixture.SOURCE_STATES]
    return (
        "homeassistant:\n"
        f"  time_zone: {fixture.SEED_TIMEZONE}\n"
        # Invented generic location (central NL), so the PV daylight window fits.
        f"  latitude: {HOME_LATITUDE}\n"
        f"  longitude: {HOME_LONGITUDE}\n"
        "http:\n"
        f"  server_port: {port}\n"
        "  server_host: 127.0.0.1\n"
        "api:\nauth:\nonboarding:\nfrontend:\nlovelace:\nconfig:\nenergy:\nrecorder:\n"
        "websocket_api:\n"
        f"sensor: {json.dumps([{'platform': SIM_SOURCES_DOMAIN, 'sensors': sources}])}"
        "\n" + helper_surface.yaml_blocks()
    )


def _entry(entry_id: str, domain: str, title: str, **fields: Any) -> dict:
    return {
        "created_at": "2026-08-01T00:00:00+00:00",
        "data": {},
        "disabled_by": None,
        "discovery_keys": {},
        "domain": domain,
        "entry_id": entry_id,
        "minor_version": 1,
        "modified_at": "2026-08-01T00:00:00+00:00",
        "options": {},
        "pref_disable_new_entities": False,
        "pref_disable_polling": False,
        "source": "user",
        "subentries": [],
        "title": title,
        "unique_id": None,
        "version": 1,
        **fields,
    }


#: Options both scenarios share, so the LP can make a plan: the integration's own
#: price store leads (the seeded synthetic prices below, no network source) and
#: the PV forecast comes from the synthetic Solcast stub.
PLAN_OPTIONS = {"use_pv_forecast": True}
#: Synthetic stand-in for the Solcast integration (two read-only actions).
SOLCAST_STUB_SOURCE = Path(__file__).resolve().parent / "stub_solcast"
SOLCAST_DOMAIN = "solcast_solar"
#: Entry data key of the Solcast stub: hours added to the local hour of its PV
#: curve (the stub reads it under the same name).
SOLCAST_HOUR_SHIFT = "hour_shift"
#: Simulated inverter and charger (number, select, switch). Copied only; no
#: option points at it until a scenario wires it in.
SIM_INVERTER_STUB_SOURCE = Path(__file__).resolve().parent / "sim_inverter"
SIM_INVERTER_DOMAIN = "sim_inverter"
#: Constant source sensors that carry a valid state from the moment they are added.
SIM_SOURCES_STUB_SOURCE = Path(__file__).resolve().parent / "sim_sources"
SIM_SOURCES_DOMAIN = "sim_sources"
#: Object id prefix of the seeded entry's entities (its name is "Test EMS").
ENTITY_PREFIX = "test_ems_"
#: Scenario in which control is active and the EMS writes to the simulated inverter.
WRITE_SCENARIO = "charge_write"
#: The same write scenario, but the LP takes over more than the admission lookback
#: into a quarter whose first charge row is that very quarter. The run is then
#: re-anchored to the next boundary and the write must follow from there.
MID_QUARTER_SCENARIO = "charge_write_mid_quarter"
#: Every scenario that runs with active control and the simulated inverter.
WRITE_SCENARIOS = (WRITE_SCENARIO, MID_QUARTER_SCENARIO)
#: The own price source fetches the real day-ahead prices over the network and
#: replaces a seeded day with them (stored as source "nordpool"). The write scenario
#: plans on the seeded synthetic prices only, so the planned charge does not depend
#: on the market of the day the check runs. ENTSO-E needs a token, and none is set,
#: so this order leaves the price service with no source to call.
WRITE_OFFLINE_PRICE_OPTIONS = {"own_price_source_order": ["entsoe"]}
#: Environment markers of the test-only write-target seam
#: (``custom_components/alpha_ems_manager/write_targets.py``). They exist only in the
#: environment of the harness's own Home Assistant process, never in an option.
E2E_MODE_ENV = "ALPHA_EMS_E2E_MODE"
E2E_WRITE_TARGETS_ENV = "ALPHA_EMS_E2E_WRITE_TARGETS"
#: The EMS Dispatch entities (original id -> service and simulated replacement).
#: Pinned against ``alphaess_device`` by a test; every replacement is a
#: ``sim_inverter`` entity.
WRITE_TARGET_MAP = {
    "input_boolean.alphaess_helper_dispatch": ("turn_on", "switch", "dispatch_enable"),
    "input_select.alphaess_helper_dispatch_mode": (
        "select_option",
        "select",
        "dispatch_mode",
    ),
    "input_number.alphaess_helper_dispatch_power": (
        "set_value",
        "number",
        "dispatch_power",
    ),
    "input_number.alphaess_helper_dispatch_cutoff_soc": (
        "set_value",
        "number",
        "dispatch_cutoff_soc",
    ),
    "input_number.alphaess_helper_dispatch_duration": (
        "set_value",
        "number",
        "dispatch_duration",
    ),
    "input_boolean.alphaess_helper_dispatch_pv_switch": (
        "turn_on",
        "switch",
        "dispatch_pv_switch",
    ),
}
#: The prefix of every simulated entity (same value as ``sim_inverter.core``).
SIM_OBJECT_PREFIX = "sim_inverter_"
HOME_LATITUDE = 52.1
HOME_LONGITUDE = 5.1
#: The day-ahead market's own zone (``ems/prices/quarters.py`` ``MARKET_TZ``).
MARKET_TZ = ZoneInfo("Europe/Amsterdam")
#: Synthetic day-ahead price shape, EUR/kWh: cheap at night, a midday dip and an
#: expensive evening peak, so the LP sees a spread worth trading.
PRICE_BASE_EUR_KWH = 0.12
PRICE_SWING_EUR_KWH = 0.10
PRICE_SOURCE = "e2e-synthetic"


def synthetic_price(local_hour: float) -> float:
    """Invented EUR/kWh for a local hour of day (always within 0.0 .. 0.35)."""
    evening = math.exp(-(((local_hour - 19.0) / 2.5) ** 2))
    night = math.exp(-(((local_hour - 3.5) / 2.5) ** 2))
    noon = math.exp(-(((local_hour - 13.0) / 2.0) ** 2))
    value = PRICE_BASE_EUR_KWH + PRICE_SWING_EUR_KWH * (
        1.8 * evening - 0.6 * night - 0.8 * noon
    )
    return round(value, 5)


def market_quarters(day) -> list[datetime]:
    """UTC quarter starts of the market day ``day`` (92, 96 or 100)."""
    following = day + timedelta(days=1)
    # Subtract in UTC: two datetimes with the same tzinfo subtract in wall-clock
    # time, which would hide the DST hour (92 or 100 quarters).
    first = datetime(day.year, day.month, day.day, tzinfo=MARKET_TZ).astimezone(UTC)
    end = datetime(
        following.year, following.month, following.day, tzinfo=MARKET_TZ
    ).astimezone(UTC)
    count = round((end - first).total_seconds() / 900)
    return [first + timedelta(minutes=15 * i) for i in range(count)]


#: The hour of the price shape that "now" is mapped to: just after the midday
#: dip, so now is the cheapest quarter ahead of an expensive peak and the LP
#: charges at once, whatever the time of day.
PRICE_SHAPE_HOUR_AT_NOW = 13.25


#: The local hour of the Solcast stub's PV curve that "now" is mapped to (the
#: curve is a half sine from 08:30 to 16:30, peaking at 12:30). Mid-afternoon,
#: so only a little PV is still to come before the evening price peak and the LP
#: buys the charge now. The curve used to follow the wall clock: around solar
#: noon the LP expected enough PV to fill the battery for free, planned no grid
#: charge (``nothing_to_command``) and the write scenario wrote nothing; from
#: about 13:05 local it charged. Pinning "now" removes that hour dependence.
PV_SHAPE_HOUR_AT_NOW = 14.5


#: The ``charge_write`` scenario keeps its charge in a quarter that starts *after*
#: the LP takes over steering, so the run is admitted before its window opens, as
#: in normal operation. Stage B admits a run as it stands only within
#: ``PLAN_ADMISSION_LOOKBACK_SECONDS`` (120 s) of its window opening; a run whose
#: first row opened longer ago is re-anchored to the next quarter boundary
#: (``execution.carry_plan_verbose``, outcome ``reanchored_next_quarter``). That
#: path has its own scenario, ``charge_write_mid_quarter``. A trough of cheap
#: quarters from the first boundary at least this far after the seed instant puts
#: the charge in a future window. Boot plus the recovery solves take about two to
#: four minutes.
WRITE_CHARGE_LEAD = timedelta(minutes=4)
#: ``charge_write_mid_quarter`` seeds only when the quarter is at least this far
#: (and at most ``MID_QUARTER_MAX_ELAPSED_S``) along, so the takeover after boot
#: and the recovery solves lands more than the admission lookback into the quarter
#: and still inside it.
MID_QUARTER_MIN_ELAPSED_S = 150.0
MID_QUARTER_MAX_ELAPSED_S = 480.0
#: Quarters in the trough (room for the whole planned charge) and their prices:
#: the first is the cheapest and each next one a little dearer, so the LP fills
#: the trough from its first quarter rather than from any of equal price.
WRITE_TROUGH_QUARTERS = 8
WRITE_TROUGH_EUR_KWH = 0.0
WRITE_TROUGH_STEP_EUR_KWH = 0.002


def write_charge_start(now: datetime) -> datetime:
    """The first UTC quarter boundary at least ``WRITE_CHARGE_LEAD`` after ``now``."""
    earliest = now.astimezone(UTC) + WRITE_CHARGE_LEAD
    floor = earliest.replace(
        minute=earliest.minute - earliest.minute % 15, second=0, microsecond=0
    )
    return floor if floor == earliest else floor + timedelta(minutes=15)


def quarter_start_of(now: datetime) -> datetime:
    """The UTC quarter boundary at or before ``now``."""
    instant = now.astimezone(UTC)
    return instant.replace(
        minute=instant.minute - instant.minute % 15, second=0, microsecond=0
    )


def mid_quarter_wait_seconds(now: datetime) -> float:
    """Seconds to wait before seeding ``charge_write_mid_quarter``.

    Zero while ``now`` sits within ``MID_QUARTER_MIN_ELAPSED_S`` ..
    ``MID_QUARTER_MAX_ELAPSED_S`` of its quarter, else the time until the next
    instant that does.
    """
    elapsed = (now.astimezone(UTC) - quarter_start_of(now)).total_seconds()
    if MID_QUARTER_MIN_ELAPSED_S <= elapsed <= MID_QUARTER_MAX_ELAPSED_S:
        return 0.0
    if elapsed < MID_QUARTER_MIN_ELAPSED_S:
        return MID_QUARTER_MIN_ELAPSED_S - elapsed
    return 900.0 - elapsed + MID_QUARTER_MIN_ELAPSED_S


def shape_shift_hours(now: datetime, hour_at_now: float) -> float:
    """Hours added to a local hour so that ``now`` reads as ``hour_at_now``."""
    local_now = now.astimezone(MARKET_TZ)
    return hour_at_now - (local_now.hour + local_now.minute / 60)


def price_store_document(
    entry_id: str,
    now: datetime,
    charge_ahead: bool = False,
    mid_quarter: bool = False,
) -> dict[str, Any]:
    """The own price store with complete synthetic days for today and tomorrow.

    Built for the wall-clock ``now`` (the LP plans from the current quarter), in
    the ``.storage`` format ``ems_price_store.PriceStore`` reads. The price shape
    is shifted so that ``now`` sits at ``PRICE_SHAPE_HOUR_AT_NOW``: the charge
    write the harness asserts on must not depend on the hour the check runs.
    ``charge_ahead`` adds the write scenario's trough from ``write_charge_start``,
    so the charge does not depend on the second of the quarter either.
    ``mid_quarter`` starts the same trough on the *current* quarter instead.
    """
    local_now = now.astimezone(MARKET_TZ)
    shift_h = shape_shift_hours(now, PRICE_SHAPE_HOUR_AT_NOW)
    today = local_now.date()
    trough_start = None
    if mid_quarter:
        trough_start = quarter_start_of(now)
    elif charge_ahead:
        trough_start = write_charge_start(now)
    days = {}
    for day in (today, today + timedelta(days=1)):
        prices = {}
        for start in market_quarters(day):
            local = start.astimezone(MARKET_TZ)
            hour = (local.hour + local.minute / 60 + shift_h) % 24
            prices[start.isoformat()] = synthetic_price(hour)
            if trough_start is not None:
                index = round((start - trough_start).total_seconds() / 900)
                if 0 <= index < WRITE_TROUGH_QUARTERS:
                    prices[start.isoformat()] = round(
                        WRITE_TROUGH_EUR_KWH + index * WRITE_TROUGH_STEP_EUR_KWH, 5
                    )
        days[day.isoformat()] = {
            "source": PRICE_SOURCE,
            "fetched_at": now.astimezone(UTC).isoformat(),
            "complete": True,
            "reason": None,
            "quarter_count": len(prices),
            "prices": prices,
        }
    return {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.{entry_id}.prices",
        "data": {"days": days},
    }


#: Emergency-reserve states a seeded setup can start in. ``off``: feature off.
#: ``on_not_raised``: on, every level target 0, so no floor sits above the
#: protection floor. ``on_raised``: on with the default targets (normal 0.30), so
#: the level floor sits above it and wins.
EMERGENCY_RESERVE_STATES = ("off", "on_not_raised", "on_raised")
_NOT_RAISED_TARGETS = {
    "emergency_target_normal": 0.0,
    "emergency_target_winter": 0.0,
    "emergency_target_elevated": 0.0,
    "emergency_target_storm": 0.0,
    "emergency_target_announced": 0.0,
}


def reserve_options(emergency_reserve: str) -> dict[str, Any]:
    """Options that put the seeded setup in one emergency-reserve state."""
    if emergency_reserve == "off":
        return {}
    if emergency_reserve == "on_not_raised":
        return {"emergency_reserve_enabled": True, **_NOT_RAISED_TARGETS}
    if emergency_reserve == "on_raised":
        return {"emergency_reserve_enabled": True}
    raise ValueError(f"unknown emergency reserve state {emergency_reserve!r}")


#: Reserve guard choices of the guard block (``reserve_guard``): the inverter
#: holds the reserve once its read-back matches the target; otherwise the EMS
#: fallback hold stays. A seeded setup can start with the release option off,
#: which pins the guard to ``ems_fallback``.
RESERVE_GUARDS = ("inverter", "ems_fallback")


def guard_options(reserve_guard: str | None) -> dict[str, Any]:
    """Options for one guard choice; ``None`` and ``inverter`` keep the default."""
    if reserve_guard in (None, "inverter"):
        return {}
    if reserve_guard == "ems_fallback":
        return {"inverter_guards_reserve": False}
    raise ValueError(f"unknown reserve guard {reserve_guard!r}")


def entry_options(
    scenario: str,
    emergency_reserve: str = "off",
    reserve_guard: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Synthetic entry options: ``blocked`` (unconfirmed tariffs) or ``confirmed``.

    ``emergency_reserve`` is one of ``EMERGENCY_RESERVE_STATES``;
    ``reserve_guard`` is one of ``RESERVE_GUARDS`` or ``None`` (the default).
    ``today`` (local market date, default now) picks the ``blocked`` supplier.
    """
    return {
        **_scenario_options(scenario, today),
        **reserve_options(emergency_reserve),
        **guard_options(reserve_guard),
    }


def _scenario_options(scenario: str, today: date | None = None) -> dict[str, Any]:
    if scenario == "blocked":
        day = datetime.now(MARKET_TZ).date() if today is None else today
        return {
            **fixture.BETA58_OPTIONS_FIXTURE,
            **PLAN_OPTIONS,
            **blocked_tariff_options(day),
        }
    if scenario == "confirmed":
        return {
            **fixture.BETA58_OPTIONS_FIXTURE,
            **PLAN_OPTIONS,
            **CONFIRMED_TARIFF_OPTIONS,
            "user_terms": confirmed_user_terms(),
        }
    if scenario in WRITE_SCENARIOS:
        # Confirmed tariffs so the plan is real; execution is enabled here, in the
        # simulated environment only. The control mode default stays off in the
        # package: the harness selects ``active`` over the API (see ``drive``).
        return {
            **_scenario_options("confirmed"),
            "control_execution_enabled": True,
            **WRITE_OFFLINE_PRICE_OPTIONS,
        }
    raise ValueError(f"unknown scenario {scenario!r}")


def write_targets() -> dict[str, dict[str, str]]:
    """The write-target mapping: EMS Dispatch entity -> simulated inverter target."""
    return {
        original: {
            "domain": SIM_INVERTER_DOMAIN,
            "service": service,
            "entity_id": f"{platform}.{SIM_OBJECT_PREFIX}{key}",
        }
        for original, (service, platform, key) in WRITE_TARGET_MAP.items()
    }


def e2e_environment(scenario: str) -> dict[str, str]:
    """Environment markers for the harness's Home Assistant (empty off the write
    scenario, so the other scenarios boot exactly as before)."""
    if scenario not in WRITE_SCENARIOS:
        return {}
    return {
        E2E_MODE_ENV: "1",
        E2E_WRITE_TARGETS_ENV: json.dumps(write_targets(), sort_keys=True),
    }


def config_entries_store(
    entry_id: str,
    frank_id: str,
    scenario: str = "blocked",
    emergency_reserve: str = "off",
    now: datetime | None = None,
) -> dict:
    """The ``core.config_entries`` document with the synthetic EMS entry.

    ``now`` is the instant the price store was built for: the Solcast stub entry
    then carries the hour shift that puts ``now`` at ``PV_SHAPE_HOUR_AT_NOW`` on
    its PV curve, as the prices put it at ``PRICE_SHAPE_HOUR_AT_NOW``. Without it
    the curve follows the wall clock.
    """
    merged = {
        **entry_options(
            scenario,
            emergency_reserve,
            today=None if now is None else now.astimezone(MARKET_TZ).date(),
        ),
        "frank_entry_id": frank_id,
    }
    entries = [
        _entry(
            entry_id,
            DOMAIN,
            ENTRY_TITLE,
            data={k: v for k, v in merged.items() if k in fixture.DATA_KEYS},
            options={k: v for k, v in merged.items() if k not in fixture.DATA_KEYS},
            version=2,
            minor_version=1,
        ),
        _entry(
            frank_id,
            fixture.FRANK_DOMAIN,
            fixture.FRANK_TITLE,
            data=dict(fixture.FRANK_DATA),
            unique_id=fixture.FRANK_UNIQUE_ID,
        ),
        _entry(
            merged["solcast_entry_id"],
            SOLCAST_DOMAIN,
            "Solcast stub (synthetic)",
            data=(
                {}
                if now is None
                else {SOLCAST_HOUR_SHIFT: shape_shift_hours(now, PV_SHAPE_HOUR_AT_NOW)}
            ),
        ),
    ]
    if scenario in WRITE_SCENARIOS:
        # The simulated inverter's own entry registers its fake services.
        entries.append(
            _entry(
                "SIMINVERTER0000000000000001",
                SIM_INVERTER_DOMAIN,
                "Simulated inverter (synthetic)",
            )
        )
    return {
        "version": 1,
        "minor_version": 5,
        "key": "core.config_entries",
        "data": {"entries": entries},
    }


def _copy_tree(source: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def copy_integration(config_dir: Path) -> Path:
    """Copy the working-tree integration into ``config_dir/custom_components``."""
    return _copy_tree(INTEGRATION_SOURCE, config_dir / "custom_components" / DOMAIN)


def copy_solcast_stub(config_dir: Path) -> Path:
    """Copy the synthetic Solcast stub next to the integration (test config only)."""
    return _copy_tree(
        SOLCAST_STUB_SOURCE, config_dir / "custom_components" / SOLCAST_DOMAIN
    )


def copy_sim_inverter_stub(config_dir: Path) -> Path:
    """Copy the simulated inverter stub next to the integration (test config only)."""
    return _copy_tree(
        SIM_INVERTER_STUB_SOURCE,
        config_dir / "custom_components" / SIM_INVERTER_DOMAIN,
    )


def copy_sim_sources_stub(config_dir: Path) -> Path:
    """Copy the simulated source sensors next to the integration (test config only)."""
    return _copy_tree(
        SIM_SOURCES_STUB_SOURCE,
        config_dir / "custom_components" / SIM_SOURCES_DOMAIN,
    )


def reanchor_learning(document: dict, today: date) -> dict:
    """Move the planted learned days to the six days before ``today``.

    The planted history is dated in the past; the load forecast only looks back
    28 days, so a fixed date leaves it with no baseline once the clock moves on
    and the EMS never plans. Only the keys move; the values stay as planted.
    """
    out = json.loads(json.dumps(document))
    data = out["data"]
    data["days"] = {
        (today - timedelta(days=offset)).isoformat(): record
        for offset, record in zip(range(1, 7), data["days"].values(), strict=False)
    }
    data["last_finalized"] = (
        datetime(today.year, today.month, today.day, 21, 45, tzinfo=UTC)
        - timedelta(days=1)
    ).isoformat()
    return out


def _recent_plant_documents(entry_id: str) -> dict:
    documents = fixture.plant_documents(entry_id)
    key = f"{DOMAIN}.{entry_id}.learning"
    today = datetime.now(MARKET_TZ).date()
    documents[key] = reanchor_learning(documents[key], today)
    return documents


def seed_config_dir(
    config_dir: Path,
    port: int,
    scenario: str = "blocked",
    emergency_reserve: str = "off",
    charge_ahead: bool = False,
) -> str:
    """Write configuration, entries, stores and integration; return the entry id.

    ``charge_ahead``: seed the write scenario's charge trough (see
    ``WRITE_CHARGE_LEAD``). The dashboard e2e boot asks for it; the restart cycle
    keeps the plain price shape and its own steering bound.
    """
    entry_id = uuid.uuid4().hex.upper()[:26]
    frank_id = uuid.uuid4().hex.upper()[:26]
    storage = config_dir / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    # One instant for the prices and the PV curve, so neither drifts from the other.
    now = datetime.now(UTC)
    documents = {
        "core.config_entries": config_entries_store(
            entry_id, frank_id, scenario, emergency_reserve, now=now
        ),
        **_recent_plant_documents(entry_id),
        f"{DOMAIN}.{entry_id}.prices": price_store_document(
            entry_id,
            now,
            charge_ahead,
            mid_quarter=scenario == MID_QUARTER_SCENARIO,
        ),
    }
    for key, document in documents.items():
        (storage / key).write_text(json.dumps(document))
    copy_integration(config_dir)
    copy_solcast_stub(config_dir)
    copy_sim_inverter_stub(config_dir)
    copy_sim_sources_stub(config_dir)
    (config_dir / "configuration.yaml").write_text(configuration_yaml(port))
    return entry_id
