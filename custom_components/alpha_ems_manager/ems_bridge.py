"""Bridge from integration state to optimizer ``Problem`` inputs.

A thin adapter: the core (``ems/``) must not import Home Assistant, so the
integration state is first frozen into a ``BridgeSnapshot`` (reads only, no
writes) and then mapped by the pure function ``build_problem_inputs``.

Units: energy kWh, power kW, prices EUR/kWh, quarter steps of 15 minutes
starting on a quarter boundary in timezone-aware UTC. Load and PV forecasts
are P50 energy per quarter (kWh).

Sign conventions: grid import is positive, grid export is a separate
non-negative flow; battery charge is positive, discharge is a separate
non-negative flow; SoC is DC kWh of the battery, absolute (not above the
minimum SoC) and clamped into the configured window.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .alphaess_adapter import read_discharge_cutoff_percent
from .const import (
    AIRCO_THERMAL_A,
    AIRCO_THERMAL_B,
    AIRCO_THERMAL_C,
    BATTERY_MAX_SOC_PERCENT,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_STEERING,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    DEFAULT_INVERTER_AC_MAX_KW,
    DEFAULT_STEERING,
    EXECUTION_INTENT_GRID_CHARGE,
    GRID_PHASE_VOLTAGE_V,
    MIN_LEARNED_STANDBY_CONFIDENCE,
)
from .ems.assets.airco import AircoLoad
from .ems.assets.battery import BatterySpec, EfficiencyBand
from .ems.assets.boiler_buffer import BoilerBufferLoad
from .ems.assets.ev import EvCharger
from .ems.assets.pv import InverterSpec
from .ems.emergency_reserve.runtime import physical_floor_percent
from .ems.emergency_reserve.types import RiskLevel
from .ems.execution.steering import Steering, parse_steering
from .ems.execution.translate import ACTION_CHARGE, RowSpec
from .ems.forecast.battery_learn import (
    CAPACITY_FRAC_RANGE,
    STANDBY_W_RANGE,
)
from .ems.forecast.efficiency_resolve import (
    EfficiencyResolution,
    LastTrusted,
    last_trusted_from_mapping,
    resolve_efficiency,
)
from .ems.forecast.thermal import CopParams
from .ems.forecast.types import ForecastSeries
from .ems.insight.capacity_trend import CapacityTrendState
from .ems.insight.day_history import UNRESOLVED_EFFICIENCY_SOURCE
from .ems.insight.decision_benefit import (
    ActionCost,
    decision_benefit,
    holding_payload,
)
from .ems.insight.self_consumption_compare import (
    StrategyResult,
    lp_result,
    simulate_self_consumption,
)
from .ems.insight.wear_exposure import cycles_per_year_estimate
from .ems.optimizer.hold_value import hold_run_value_cumulative_eur, hold_value_eur
from .ems.optimizer.margins import (
    charge_net_benefit_eur,
    charge_net_benefit_ok,
    effective_export_margin,
    effective_hurdle,
    explain,
)
from .ems.optimizer.model import Problem, _blocked, _recovery_open, clamp_exports
from .ems.optimizer.params import season_margin_factor
from .ems.optimizer.result import (
    ChargeGateReport,
    DeviceIntent,
    PlanResult,
    solve_plan,
)
from .ems.optimizer.scenarios import (
    expected_load_surplus,
    export_uncertainty_margin,
    generate_scenarios,
)
from .ems.optimizer.terminal import (
    TerminalValue,
    conservative_clamp_detail,
    conservative_import_price,
    terminal_from_outlook,
    terminal_from_scenarios,
)
from .ems.optimizer.wear_derivation import (
    CAPACITY_SOURCE_OPTION,
    CAPACITY_SOURCE_SYSTEM,
    WearResolution,
    resolve_wear_dc,
)
from .ems.planner.grid_limit import effective_import_limit_kw
from .ems.planner.loop import PlannerInputs
from .ems.reserve_model.recovery_mode import resolve_recovery_mode
from .ems.reserve_model.rounding import rounded_cutoff_percent
from .ems.tariffs.gate import TariffGateState
from .ems.tariffs.marginal_export import marginal_export_prices
from .ems.tariffs.model import TariffRules, quarter_prices
from .ems.tariffs.netting_headroom import NettingHeadroom
from .ems.tariffs.year_totals import YearTotals
from .net_return import _quarter_floor

_LOGGER = logging.getLogger(__name__)

OK = "ok"
NO_PRICES = "no_prices"
NO_SOC = "no_soc"
NO_FORECAST = "no_forecast"
INVALID_CONFIG = "invalid_config"

# Shortest plannable window (2 h); a shorter horizon carries no terminal value.
MIN_STEPS = 8
MAX_STEPS = 192
# Extended horizon (flag-gated): up to four days, day +2 and +3 coarse.
MAX_STEPS_EXTENDED = 384
STEP = timedelta(minutes=15)
STEP_H = 0.25
# Joint P10/P50/P90 scenarios behind the terminal value on the extended horizon.
TERMINAL_SCENARIOS = 12
TERMINAL_SEED = 0
# Under net metering export == import price, so a grid-charged export cycle has
# zero price gain. This tie-break keeps the LP from planning it (EUR/kWh).
NETTING_EXPORT_HAIRCUT_EUR_KWH = 0.0001
_MARGINAL_FALLBACK_LOGGED = False


@dataclass(frozen=True)
class AircoInputs:
    """Local readings and options for the shadow-only airco load."""

    t_out_c: tuple[float, ...]
    start_temp_c: float
    power_max_kw: float
    heat_below_c: float
    cool_above_c: float
    # Learned values; ``None`` keeps the constants / default COP priors.
    thermal: Mapping[str, float] | None = None  # keys a, b, c
    cop_heating: CopParams | None = None
    cop_cooling: CopParams | None = None
    # Solar gain: degrees C per step at peak PV; runtime default, nothing sets it.
    solar_gain_c_per_step: float = 0.0
    # Comfort band: one value (scalar) or one per step; ``None`` keeps the
    # ``AircoLoad`` default band (20-24 C).
    t_min_c: float | tuple[float, ...] | None = None
    t_max_c: float | tuple[float, ...] | None = None


@dataclass(frozen=True)
class BoilerInputs:
    """Options and readings for the shadow-only boiler buffer."""

    power_max_kw: float
    volume_l: float
    t_min_c: float
    t_max_c: float
    start_temp_c: float
    loss_per_step: float
    t_amb_c: tuple[float, ...]
    draw_kwh_th: tuple[float, ...]
    legionella_min_c: float
    legionella_by_step: int | None
    # Per-step electrical bound; ``None`` keeps ``power_max_kw`` on every step.
    power_max_kw_by_step: tuple[float, ...] | None = None
    # Learned electric kWh per K in heat-pump mode; ``None`` keeps the COP formula.
    heat_kwh_el_per_k: float | None = None
    # Learned extra electricity share per K above the band; ``None`` keeps the default.
    above_band_factor: float | None = None
    # Steps heated by the resistive element (efficiency 1.0); empty = none.
    element_steps: frozenset[int] = frozenset()
    # Effective COP per step (water-temperature dependent); ``None`` = COP of t_amb.
    cop_by_step: tuple[float, ...] | None = None
    # Explicit comfort target; ``None`` (also the derived default) = plain band.
    t_comfort_c: float | None = None
    # Expected legionella cycle energy (kWh) per step, already part of
    # ``draw_kwh_th``; empty = none. Kept for the plan diagnostics.
    legionella_expected_kwh: tuple[float, ...] = ()
    # Where the expected cycle energy comes from: "learned" or "default".
    legionella_expected_source: str | None = None
    # A legionella run is open: the planner releases the upper band for the
    # first ``BOILER_LEGIONELLA_RELEASE_STEPS`` steps. 0 = normal band.
    band_release_steps: int = 0


@dataclass(frozen=True)
class LaterOutlook:
    """Expected period after the horizon, used for the outlook terminal value.

    Prices are effective EUR/kWh per quarter; the load is the AC load not
    covered by PV and the surplus the AC PV surplus, both in kWh.
    """

    import_prices: tuple[float, ...]
    export_prices: tuple[float, ...]
    expected_load_kwh: float
    expected_surplus_kwh: float
    # Day-type shadow (option ``terminal_daytype_shadow``, diagnostics only): the
    # import prices scaled per step by target / proxy day-type price ratio, the
    # day types and, when no scaling was possible, why. All ``None`` with the
    # option off; the plan never reads them.
    shadow_import_prices: tuple[float, ...] | None = None
    daytype_proxy: str | None = None
    daytype_target: str | None = None
    shadow_reason: str | None = None


@dataclass(frozen=True)
class BridgeSnapshot:
    """Everything the bridge needs, read once from the integration."""

    now: datetime
    soc_kwh: float | None
    battery_capacity_kwh: float | None
    battery_min_soc_percent: float
    battery_max_charge_kw: float | None
    battery_max_discharge_kw: float | None
    battery_round_trip_efficiency_percent: float
    # Market price (EUR/kWh) per quarter, the first one starting at prices_start.
    market_prices: tuple[float, ...] = ()
    prices_start: datetime | None = None
    load_forecast: ForecastSeries | None = None
    pv_forecast: ForecastSeries | None = None
    tariff: TariffRules | None = None
    # None: the sum of the battery limits is used as an AC bound.
    inverter_max_ac_kw: float | None = None
    max_export_kw: float | None = None
    # True while a Live net_export is known refused for a persistent reason (#2416).
    battery_export_blocked: bool = False
    # Guard-approved charge ceilings per SoC band as (band start %, kW), margin
    # applied; empty when none is approved. Read by the planner side only.
    battery_charge_ceiling_bands: tuple[tuple[float, float], ...] = ()
    # Per-row caps ``(band start %, kW)`` per direction on the learned band of the
    # SoC a quarter is expected to start at; empty unless the option
    # ``planner_cap_rows_on_achievable_power`` is on (#5232).
    battery_charge_row_cap_bands: tuple[tuple[float, float], ...] = ()
    battery_discharge_row_cap_bands: tuple[tuple[float, float], ...] = ()
    # Final per-quarter prices (EUR/kWh), the first one starting at prices_start.
    # When both are given they replace ``market_prices`` + ``tariff``: the
    # integration already holds the finished import and export prices.
    import_prices: tuple[float, ...] | None = None
    export_prices: tuple[float, ...] | None = None
    # Learned battery model (None: use the configured value). Round trip is a
    # fraction; each value is used only inside the learner's range constants.
    battery_standby_w: float | None = None
    # Confidence (0..1) of the learned standby loss; None counts as unproven.
    battery_standby_confidence: float | None = None
    battery_round_trip_learned: float | None = None
    # Confidence (0..1) of the learned round trip, and the Advanced override in
    # percent (None = no override); see ``resolve_efficiency``.
    battery_round_trip_confidence: float | None = None
    battery_efficiency_override_percent: float | None = None
    # Valid windows behind the learned value, the stored last-trusted value and
    # the local day it is aged against.
    battery_round_trip_windows_valid: int | None = None
    battery_round_trip_last_trusted: LastTrusted | None = None
    battery_efficiency_today: date | None = None
    battery_capacity_learned_kwh: float | None = None
    # Shadow-LP only: the PV-curtail option and the steering mode it depends on.
    # Off/legacy defaults keep every existing construction unchanged.
    pv_curtail_supported: bool = False
    # The PV-switch flag: an executable curtail command exists (live steering).
    pv_switch_open: bool = False
    # Emergency-reserve risk level and its source; None: no recovery mode.
    reserve_risk_level: RiskLevel | None = None
    reserve_source: str | None = None
    steering: str = DEFAULT_STEERING
    # Terminal value of the stored energy from the trailing 24 h of the horizon.
    terminal_enabled: bool = True
    # Optional outlook after the horizon; when set (and the terminal value is
    # enabled) it selects ``terminal_from_outlook`` over the horizon-based paths.
    later_outlook: LaterOutlook | None = None
    # Shadow-only airco load; None (default) adds no load.
    airco: AircoInputs | None = None
    # Every airco unit; when set it takes the place of ``airco`` (one load each).
    aircos: tuple[AircoInputs, ...] = ()
    # Room id per entry of ``aircos`` (same order); empty without rooms.
    airco_room_ids: tuple[str, ...] = ()
    # Shadow-only boiler input; None (default) means no boiler.
    boiler: BoilerInputs | None = None
    # Aligned with ``import_prices``: True for a quarter filled from the local
    # price forecast, False for a supplier quarter. Empty without prices.
    price_low_confidence: tuple[bool, ...] = ()
    # Estimated-price cap hand-off (shadow figure): quarters the cap lowered
    # (0 with the option off) and the plan price series before the cap.
    estimated_cap_n: int = 0
    imports_uncapped: tuple[float, ...] = ()
    # Price fill detail (diagnostics only): first and last forecast-filled
    # quarter start, first quarter without an all-in supplier price, how many
    # filled quarters the own store held a market price for, and the supplier
    # sensor availability for today and tomorrow.
    forecast_first_start: datetime | None = None
    forecast_last_start: datetime | None = None
    supplier_series_end: datetime | None = None
    filled_with_published_market: int = 0
    supplier_today_state: str | None = None
    supplier_tomorrow_state: str | None = None
    # How the prices after the published horizon were extended: ``profile``
    # (weekday profile), ``flat`` (fallback, under 7 history days) or ``none``.
    forecast_mode: str | None = None
    forecast_history_days: int | None = None
    forecast_quality: str | None = None
    # Aligned with ``import_prices`` (supplier quarters only, may be shorter):
    # True when the quarter is priced under net metering, and the feed-in price
    # the same quarter would earn outside it (None when unknown). Both are empty
    # when no quarter is netted; the weekly ledger caps netted exports with them.
    netting_quarters: tuple[bool, ...] = ()
    feed_in_prices: tuple[float | None, ...] = ()
    # Planned grid export and import (kWh) per quarter, aligned with
    # ``import_prices``; empty means unknown. They let the netting headroom be
    # consumed by planned export instead of the full export capacity.
    planned_export_kwh: tuple[float, ...] = ()
    planned_import_kwh: tuple[float, ...] = ()
    # First quarter filled in by the price extension (None: no padded quarters).
    padded_from_index: int | None = None
    # Year-to-date grid totals (recorder statistics, ledger fallback), or None.
    year_totals: YearTotals | None = None
    # Resolved netting headroom of the current period; None keeps the year totals.
    netting_headroom: NettingHeadroom | None = None
    # Legacy settings the LP honours: grid-charge switch, per-run minimum gain
    # (EUR), grid-charge margin (EUR/kWh) and the wear option (EUR per AC kWh
    # charged plus discharged). Neutral defaults change no existing construction.
    allow_grid_charging: bool = True
    # False when the tariffs behind the prices are not confirmed (see
    # ``ems.tariffs.assessment``); the LP then blocks arbitrage. ``tariff_reasons``
    # names the unconfirmed inputs (no amounts).
    tariffs_confirmed: bool = True
    tariff_reasons: tuple[str, ...] = ()
    # Aligned with ``import_prices``: True for a quarter whose own tariff is not
    # confirmed (e.g. no profile for its date). Empty (default) means "derive
    # from ``tariffs_confirmed``". ``tariff_global_block`` is True when a reason
    # that covers every quarter (not just the flagged ones) also holds.
    tariff_blocked_steps: tuple[bool, ...] = ()
    tariff_global_block: bool = False
    # Number of leading steps whose tariff is confirmed; the plan is built over
    # that prefix only, so no blocked step is priced or traded. ``None``: no cap.
    tariff_confirmed_steps: int | None = None
    # Derived gate state (regime, status, safe behaviour); data only, no effect on
    # the plan. `None` when the builder did not derive it.
    tariff_gate: TariffGateState | None = None
    # Season by date and PV outlook; scales the grid-charge margin (params.py).
    strategy_season: str = "winter"
    minimum_trade_gain_eur: float = 0.0
    grid_charge_margin_eur_per_kwh: float = 0.0
    min_charge_net_benefit_eur: float = 0.02
    # The options and capacity-trend raise ``resolve_wear_dc`` reads (wear is
    # derived, never a stored default).
    wear_options: Mapping[str, Any] | None = None
    wear_capacity_raise: float | None = None
    # Learned usage ratio (history over the warranty terms); None: plain average.
    wear_usage_ratio: float | None = None
    # Days of measured use behind ``wear_usage_ratio`` (None: unknown).
    wear_evidence_days: int | None = None
    # EUR per exported AC battery kWh; reaches ``Problem.export_margin_eur_kwh``.
    battery_export_margin_eur_per_kwh: float = DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH
    # EUR per AC kWh stored for later; reaches ``Problem.hold_threshold_eur_kwh``.
    # 0.0 here (fixtures, fakes); the live option defaults to 0.02 in const.py.
    battery_hold_threshold_eur_per_kwh: float = 0.0
    # True: a grid-charged kWh carries the grid hurdle only, not also the hold
    # threshold; reaches ``Problem.grid_margin_single_count``. Default off.
    grid_margin_single_count: bool = False
    # Surplus-only PV charging; reaches ``Problem.pv_charge_surplus_only``.
    # Default off; nothing reads it yet.
    pv_charge_surplus_only: bool = False
    # Cap of the forecast-uncertainty export margin (EUR per exported AC kWh);
    # 0 disables it. Only ever part of ``Problem.export_margin_eur_kwh``.
    export_uncertainty_cap_eur_per_kwh: float = 0.0
    # Option flag and the battery SoC at the start of the running quarter (kWh; None
    # when unknown or stale). Carried only: nothing reads either field yet.
    plan_quarter_start_soc_anchor: bool = False
    quarter_start_soc_kwh: float | None = None
    # Longest horizon to plan (quarters); above MAX_STEPS a 192-step fallback
    # problem is built as well.
    horizon_steps: int = MAX_STEPS
    # When the supplier price source last wrote its state (UTC), and the oldest
    # source update of the PV forecast; the PV age falls back to the series'
    # ``issued_at``. None: unknown, which the age check does not refuse.
    prices_updated_at: datetime | None = None
    pv_updated_at: datetime | None = None
    # Control-path limits (``ActuatorCapability``). None (default) leaves the
    # LP feasible set unchanged; when given, the LP respects them.
    actuator_capability: Any = None
    # Result of the extended-dispatch gate (``mode1_gate().open``).
    # False (default) keeps the LP free of the PV-only charge restriction.
    extended_dispatch_open: bool = False
    # Insight only: a day+2 PV total or a later outlook fed the plan.
    day2_pv_used: bool = False
    # Devices whose input derivation raised and was left out of the plan.
    input_build_failed: tuple[str, ...] = ()


@dataclass(frozen=True)
class BridgeResult:
    inputs: PlannerInputs | None
    reason: str
    # Steps whose export price was lowered to the import price (mispriced input).
    export_clamped_steps: int = 0
    # Netting budget the LP used (see ``_netting_exports``), or None when no
    # marginal-export result applied (no netting window, flat haircut).
    netting: dict[str, Any] | None = None
    # Which SoC started row 0: ``live``, ``quarter_start`` or ``fallback`` (the
    # quarter-start anchor was on but unusable). None when no problem was built.
    soc0_anchor: str | None = None
    # Devices whose load could not be built (left out of the problem).
    device_build_failed: tuple[str, ...] = ()


# Row kind the control path must be able to execute before the LP may be told
# to charge from PV only (none lists it yet, so the bridge leaves it unset).
PV_ONLY_CHARGE_ROW_KIND = "pv_only_charge"


def _fin(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _utc(t: datetime) -> datetime | None:
    if t.tzinfo is None or t.tzinfo.utcoffset(t) is None:
        return None
    return t.astimezone(UTC)


def _aware_utc(t: Any) -> datetime | None:
    return _utc(t) if isinstance(t, datetime) else None


def _slice(series: ForecastSeries, start: datetime, steps: int) -> list[float] | None:
    s = _utc(series.start)
    if s is None:
        return None
    off, rem = divmod(start - s, STEP)
    if rem or off < 0 or off + steps > len(series.p50):
        return None
    return [float(v) for v in series.p50[off : off + steps]]


def _slice_series(
    series: ForecastSeries, start: datetime, steps: int
) -> ForecastSeries | None:
    """The P10/P50/P90 bands of ``steps`` quarters from ``start``, or ``None``."""
    s = _utc(series.start)
    if s is None:
        return None
    off, rem = divmod(start - s, STEP)
    if rem or off < 0 or off + steps > len(series.p50):
        return None
    sl = slice(off, off + steps)
    try:
        return ForecastSeries(
            series.issued_at,
            start,
            series.step_minutes,
            tuple(float(v) for v in series.p10[sl]),
            tuple(float(v) for v in series.p50[sl]),
            tuple(float(v) for v in series.p90[sl]),
        )
    except ValueError:
        return None


def _in_range(value: Any, lo: float, hi: float) -> bool:
    return _fin(value) and lo <= value <= hi


def effective_round_trip_percent(
    configured_pct: float,
    learned: Any,
    confidence: Any = None,
    override_pct: Any = None,
    windows_valid: int | None = None,
    last_trusted: LastTrusted | None = None,
    today: date | None = None,
) -> float:
    """The round-trip efficiency in percent the LP uses (``resolve_efficiency``)."""
    return resolve_efficiency(
        configured_pct,
        override_pct,
        learned,
        confidence,
        windows_valid=windows_valid,
        last_trusted=last_trusted,
        today=today,
    ).value_pct


def _windows_valid(learned: Any) -> int | None:
    return getattr(learned, "windows_valid", None)


def resolve_coordinator_efficiency(coordinator: Any) -> EfficiencyResolution:
    """Resolve the LP efficiency from a coordinator's config and learned model."""
    cfg = getattr(coordinator, "config", None)
    learned = getattr(coordinator, "learned_battery", None)
    conf = getattr(learned, "confidence", None)
    return resolve_efficiency(
        getattr(
            cfg,
            "battery_round_trip_efficiency_percent",
            DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
        ),
        getattr(cfg, "battery_efficiency_override_percent", None),
        getattr(learned, "round_trip", None),
        conf.get("round_trip") if isinstance(conf, Mapping) else None,
        windows_valid=_windows_valid(learned),
        last_trusted=last_trusted_from_mapping(getattr(learned, "last_trusted", None)),
        today=dt_util.now().date(),
    )


def _system_first_capacity(cap: Any, learned: Any) -> tuple[Any, str]:
    """The learned capacity when it passes the sanity range, else the option."""
    if (
        _fin(cap)
        and cap > 0
        and _in_range(
            learned, CAPACITY_FRAC_RANGE[0] * cap, CAPACITY_FRAC_RANGE[1] * cap
        )
    ):
        return learned, CAPACITY_SOURCE_SYSTEM
    return cap, CAPACITY_SOURCE_OPTION


def _planning_floor_percent(floor_percent: float) -> float:
    """The LP floor: the rounded write floor the reserve writer can enforce.

    Never lower than the floor itself. A rounded floor that would reach the
    ceiling cannot be planned against (the battery window would be empty), so
    the floor then stays as it is.
    """
    rounded = float(rounded_cutoff_percent(floor_percent))
    if rounded >= BATTERY_MAX_SOC_PERCENT:
        return floor_percent
    return max(floor_percent, rounded)


def _battery(snap: BridgeSnapshot) -> BatterySpec | None:
    cap = snap.battery_capacity_kwh
    chg, dis = snap.battery_max_charge_kw, snap.battery_max_discharge_kw
    rt = snap.battery_round_trip_efficiency_percent
    mn = snap.battery_min_soc_percent
    if not all(_fin(x) for x in (cap, chg, dis, rt, mn)):
        return None
    if not 0 < rt <= 100:
        return None
    mn = _planning_floor_percent(mn)
    standby_kw = 0.0
    sconf = snap.battery_standby_confidence
    if (
        _fin(sconf)
        and sconf >= MIN_LEARNED_STANDBY_CONFIDENCE
        and _in_range(snap.battery_standby_w, *STANDBY_W_RANGE)
    ):
        standby_kw = snap.battery_standby_w / 1000.0
    rt = effective_round_trip_percent(
        rt,
        snap.battery_round_trip_learned,
        snap.battery_round_trip_confidence,
        snap.battery_efficiency_override_percent,
        snap.battery_round_trip_windows_valid,
        snap.battery_round_trip_last_trusted,
        snap.battery_efficiency_today,
    )
    cap, _capacity_source = _system_first_capacity(
        cap, snap.battery_capacity_learned_kwh
    )
    eta = math.sqrt(rt / 100.0)
    try:
        return BatterySpec(
            capacity_kwh=cap,
            min_soc_frac=mn / 100.0,
            max_soc_frac=BATTERY_MAX_SOC_PERCENT / 100.0,
            max_charge_kw=chg,
            max_discharge_kw=dis,
            bands=(EfficiencyBand(max(chg, dis), eta, eta),),
            standby_kw=standby_kw,
            charge_ceiling_bands=snap.battery_charge_ceiling_bands,
            charge_row_cap_bands=snap.battery_charge_row_cap_bands,
            discharge_row_cap_bands=snap.battery_discharge_row_cap_bands,
        )
    except ValueError:
        return None


def _non_negative(value: Any) -> float:
    return max(0.0, float(value)) if _fin(value) else 0.0


def _export_margins(
    snap: BridgeSnapshot, start: datetime, steps: int, imports: Sequence[float]
) -> tuple[float, ...]:
    """Per-step battery export margin: max(flat, uncertainty), never a sum.

    The uncertainty part comes from the load and PV bands (0 without them or
    with a zero cap). Only the export side is touched.
    """
    flat = _non_negative(snap.battery_export_margin_eur_per_kwh)
    load = pv = None
    if snap.load_forecast is not None and snap.pv_forecast is not None:
        load = _slice_series(snap.load_forecast, start, steps)
        pv = _slice_series(snap.pv_forecast, start, steps)
    cap = _non_negative(snap.export_uncertainty_cap_eur_per_kwh)
    unc = export_uncertainty_margin(load, pv, imports[:steps], cap)
    return tuple(effective_export_margin(flat, u) for u in unc)


def _step_export_margin(
    snap: BridgeSnapshot, steps: int, margins: Sequence[float] | None
) -> float | Sequence[float]:
    """The flat margin when no per-step margin is given or all steps agree."""
    flat = _non_negative(snap.battery_export_margin_eur_per_kwh)
    if margins is None or len(margins) != steps:
        return flat
    if all(m == margins[0] for m in margins):
        return margins[0]
    return tuple(margins)


def wear_for_battery(snap: BridgeSnapshot, battery: BatterySpec) -> WearResolution:
    """The one wear resolution (EUR per DC kWh) for a planned battery."""
    band = battery.bands[0]
    _cap, source = _system_first_capacity(
        snap.battery_capacity_kwh, snap.battery_capacity_learned_kwh
    )
    return resolve_wear_dc(
        snap.wear_options,
        battery.capacity_kwh,
        source,
        band.eta_charge,
        band.eta_discharge,
        snap.wear_capacity_raise,
        snap.wear_usage_ratio,
        usable_capacity_kwh=battery.usable_kwh,
        evidence_days=snap.wear_evidence_days,
        nominal_capacity_kwh=snap.battery_capacity_kwh,
        learned_capacity_kwh=snap.battery_capacity_learned_kwh,
    )


def _hurdle_and_wear(
    snap: BridgeSnapshot, battery: BatterySpec
) -> tuple[float, BatterySpec]:
    """The effective hurdle and the battery with the resolved wear."""
    wear = wear_for_battery(snap, battery).eur_per_dc_kwh
    hurdle = effective_hurdle(*_hurdle_args(snap, battery, wear))
    return hurdle, replace(battery, wear_eur_per_dc_kwh=wear)


def _hurdle_args(
    snap: BridgeSnapshot, battery: BatterySpec, wear: float
) -> tuple[float, float, float, float, float]:
    """The one argument tuple of ``effective_hurdle`` and ``explain``."""
    return (
        _non_negative(snap.minimum_trade_gain_eur),
        battery.usable_kwh,
        _non_negative(snap.grid_charge_margin_eur_per_kwh)
        * season_margin_factor(snap.strategy_season),
        wear,
        battery.bands[0].eta_charge,
    )


def hurdle_report(coordinator: Any, now: datetime) -> dict[str, Any]:
    """The trade hurdle the planner uses and the margin that binds it.

    Reads the same snapshot, battery and wear as the planner. When the battery
    spec is unavailable (or anything fails) the fields are null; never raises.
    """
    empty: dict[str, Any] = {
        "effective_hurdle_eur_per_kwh": None,
        "binding_margin": None,
        "inputs": {
            "hold_threshold_eur_per_kwh": None,
            "export_margin_eur_per_kwh": None,
            "minimum_trade_gain_eur": None,
            "usable_kwh": None,
            "grid_charge_margin_eur_per_kwh": None,
            "wear_eur_per_dc_kwh": None,
            "eta_charge": None,
        },
    }
    try:
        snap = snapshot_from_coordinator(coordinator, now)
        battery = _battery(snap)
        if battery is None:
            return empty
        wear = wear_for_battery(snap, battery).eur_per_dc_kwh
        args = _hurdle_args(snap, battery, wear)
        gain, usable, margin, _wear, eta_c = args
        hold = _non_negative(snap.battery_hold_threshold_eur_per_kwh)
        export = _non_negative(snap.battery_export_margin_eur_per_kwh)
        return {
            "effective_hurdle_eur_per_kwh": effective_hurdle(*args),
            "binding_margin": explain(
                *args,
                hold_threshold_eur_kwh=hold,
                export_margin_eur_kwh=export,
            ),
            "inputs": {
                "hold_threshold_eur_per_kwh": hold,
                "export_margin_eur_per_kwh": export,
                "minimum_trade_gain_eur": gain,
                "usable_kwh": usable,
                "grid_charge_margin_eur_per_kwh": margin,
                "wear_eur_per_dc_kwh": wear,
                "eta_charge": eta_c,
            },
        }
    except Exception:
        return empty


def terminal_for_horizon(
    imports: Sequence[float],
    exports: Sequence[float],
    load: Sequence[float],
    pv: Sequence[float],
    battery: BatterySpec,
    step_h: float,
) -> TerminalValue | None:
    """Terminal value from the trailing 24 h window of the horizon itself.

    The window is a crude stand-in for the "later period". When all four
    series share one length ``L`` with ``MIN_STEPS <= L < n``, the window is
    the known part cycled from its first quarter (``w[i] = x[i % L]``), a
    full-day stand-in without time-of-day alignment. Returns ``None`` (no
    terminal term) for unequal, empty or too short series.
    """
    n = round(24 / step_h)
    if n <= 0:
        return None
    lengths = {len(imports), len(exports), len(load), len(pv)}
    if len(lengths) == 1:
        known = lengths.pop()
        if MIN_STEPS <= known < n:
            imports, exports, load, pv = (
                [s[i % known] for i in range(n)] for s in (imports, exports, load, pv)
            )
    if any(len(s) < n for s in (imports, exports, load, pv)):
        return None
    w_load, w_pv = load[-n:], pv[-n:]
    expected_load = sum(max(0.0, d - p) for d, p in zip(w_load, w_pv, strict=True))
    expected_surplus = sum(max(0.0, p - d) for d, p in zip(w_load, w_pv, strict=True))
    try:
        window = imports[-n:]
        return terminal_from_scenarios(
            window,
            exports[-n:],
            expected_load,
            expected_surplus,
            battery,
            max_high_import_eur_kwh=conservative_import_price(window, window),
        )
    except ValueError:
        return None


def terminal_from_scenario_tail(
    imports: Sequence[float],
    exports: Sequence[float],
    load_fc: ForecastSeries | None,
    pv_fc: ForecastSeries | None,
    battery: BatterySpec,
    step_h: float,
    steps: int,
) -> TerminalValue | None:
    """Terminal value from joint P10/P50/P90 scenarios over the last 24 h.

    The load and PV bands cover the whole horizon (``steps`` quarters). The
    expected net load and PV surplus of the tail come from the scenarios; the
    prices are the final import and export prices of the tail. Returns
    ``None`` (no terminal term) on short, non-finite or inconsistent input.
    """
    if load_fc is None or pv_fc is None or step_h <= 0:
        return None
    n = round(24 / step_h)
    if n <= 0 or n > steps or any(len(s) != steps for s in (imports, exports)):
        return None
    try:
        # Degenerate price series: no price randomness, only the input checks.
        flat = tuple(float(v) for v in imports)
        prices = ForecastSeries(
            load_fc.issued_at, load_fc.start, load_fc.step_minutes, flat, flat, flat
        )
        scenarios = generate_scenarios(
            load_fc, pv_fc, prices, n=TERMINAL_SCENARIOS, seed=TERMINAL_SEED
        )
        expected_load, expected_surplus = expected_load_surplus(scenarios, steps - n)
        window = imports[steps - n :]
        return terminal_from_scenarios(
            window,
            exports[steps - n :],
            expected_load,
            expected_surplus,
            battery,
            max_high_import_eur_kwh=conservative_import_price(window, window),
        )
    except ValueError:
        return None


def build_problem_inputs(snapshot: BridgeSnapshot) -> BridgeResult:
    """Map a snapshot to planner inputs; never raises."""
    try:
        return _build(snapshot)
    except Exception:  # the bridge contract is "never raise"
        return BridgeResult(None, INVALID_CONFIG)


def _planned_slice(series: tuple[float, ...], off: int, n: int) -> list[float] | None:
    """``series[off:off+n]`` padded with 0.0, or None when it carries no data.

    None for an empty series or one that does not reach past ``off``: a missing
    quarter means no information, so the caller keeps the full-capacity use.
    """
    if len(series) <= off:
        return None
    out = [float(x) if _fin(x) else 0.0 for x in series[off : off + n]]
    return out + [0.0] * (n - len(out))


def _netting_exports(
    snap: BridgeSnapshot,
    imports: list[float],
    exports: list[float],
    off: int,
    ac_kw: float,
    report: dict[str, Any] | None = None,
) -> list[float]:
    """Export prices of a netting window.

    ``report`` (optional) is filled with the budget behind the prices when the
    marginal-export path applies: ``source``, ``headroom_kwh``, ``partial_year``,
    ``quarters_at_import``, ``quarters_at_feed_in`` and ``price_basis`` (per
    quarter ``"import"``, ``"feed_in"`` or ``None`` outside netting). Pure read.

    With year totals and a feed-in series the per-quarter marginal export
    price replaces the flat haircut; quarters still valued at the import price
    keep the tiny tie-break. Without them the flat haircut applies everywhere.
    """
    global _MARGINAL_FALLBACK_LOGGED
    totals = snap.year_totals
    if totals is None or not snap.feed_in_prices or not snap.netting_quarters:
        if not _MARGINAL_FALLBACK_LOGGED:
            _MARGINAL_FALLBACK_LOGGED = True
            _LOGGER.info("No year totals or feed-in prices; flat netting haircut")
        flags = list(snap.netting_quarters[off : off + len(exports)])
        if len(flags) < len(exports):
            return [e - NETTING_EXPORT_HAIRCUT_EUR_KWH for e in exports]
        # Quarters outside netting keep their feed-in price.
        return [
            e - NETTING_EXPORT_HAIRCUT_EUR_KWH if f else e
            for e, f in zip(exports, flags, strict=True)
        ]
    n = len(imports)
    flags = list(snap.netting_quarters[off : off + n])
    feed = list(snap.feed_in_prices[off : off + n])
    flags += [False] * (n - len(flags))
    feed += [None] * (n - len(feed))
    feed = [f if _fin(f) else None for f in feed]
    headroom = snap.netting_headroom
    start_headroom = headroom.headroom_kwh if headroom is not None else None
    marginal = marginal_export_prices(
        imports,
        feed,
        flags,
        [max(0.0, ac_kw) * STEP.total_seconds() / 3600.0] * n,
        totals.import_kwh,
        totals.export_kwh,
        planned_import_kwh=_planned_slice(snap.planned_import_kwh, off, n),
        partial_year=totals.partial_year,
        export_consumption_kwh=_planned_slice(snap.planned_export_kwh, off, n),
        headroom_kwh=start_headroom,
        fallback_export_prices=exports[:n],
    )
    if report is not None:
        basis: list[str | None] = [
            None if not fl else ("import" if p >= i - 1e-9 else "feed_in")
            for fl, p, i in zip(flags, marginal.prices, imports, strict=True)
        ]
        report.update(
            source=totals.source,
            headroom_kwh=(
                max(0.0, start_headroom)
                if start_headroom is not None
                else 0.0
                if totals.partial_year
                else max(0.0, totals.import_kwh - totals.export_kwh)
            ),
            partial_year=totals.partial_year,
            quarters_at_import=basis.count("import"),
            quarters_at_feed_in=basis.count("feed_in"),
            price_basis=basis,
        )
    pad = snap.padded_from_index
    out: list[float] = []
    for k, (p, i) in enumerate(zip(marginal.prices, imports, strict=True)):
        if pad is not None and off + k >= pad and feed[k] is None:
            # Padded quarter without feed-in: keep the extension's own export
            # price (market + markup); never copy the import price.
            out.append(exports[k])
        elif not flags[k] and feed[k] is None:
            # Non-netting quarter without feed-in: never at the import price.
            out.append(p if p < i else 0.0)
        else:
            out.append(p - NETTING_EXPORT_HAIRCUT_EUR_KWH if p >= i else p)
    return out


def _legacy_netting_flags(
    snap: BridgeSnapshot, off: int, steps: int
) -> list[bool] | None:
    """Per-quarter netting flags for the legacy path, or None to price as one.

    Only a netting tariff with a full-length flag tuple splits the series; a
    missing or short tuple keeps the single-tariff pricing.
    """
    if snap.tariff is None or not snap.tariff.netting:
        return None
    flags = list(snap.netting_quarters[off : off + steps])
    return flags if len(flags) == steps else None


def _build(snap: BridgeSnapshot) -> BridgeResult:
    now = _utc(snap.now)
    if now is None:
        return BridgeResult(None, INVALID_CONFIG)
    start = now - (now - datetime(1970, 1, 1, tzinfo=UTC)) % STEP
    ps = _utc(snap.prices_start) if snap.prices_start else None
    final = snap.import_prices is not None and snap.export_prices is not None
    if final and len(snap.import_prices) != len(snap.export_prices):
        return BridgeResult(None, NO_PRICES)
    if final:
        series = tuple(snap.import_prices)
    else:
        series = tuple(snap.market_prices)
    if not series or ps is None or (not final and snap.tariff is None):
        return BridgeResult(None, NO_PRICES)
    if not _fin(snap.soc_kwh):
        return BridgeResult(None, NO_SOC)
    if snap.load_forecast is None or snap.pv_forecast is None:
        return BridgeResult(None, NO_FORECAST)
    battery = _battery(snap)
    if battery is None:
        return BridgeResult(None, INVALID_CONFIG)

    off, rem = divmod(start - ps, STEP)
    if rem or off < 0:
        return BridgeResult(None, NO_PRICES)
    horizon = snap.horizon_steps
    limit_reason = "none"
    if snap.tariff_confirmed_steps is not None:
        # Truncate, never mask: no step beyond the confirmed prefix is priced.
        horizon = min(horizon, max(0, snap.tariff_confirmed_steps))
        if horizon < snap.horizon_steps:
            limit_reason = "tariff_prefix_unconfirmed"
    market = series[off : off + horizon]
    if limit_reason == "none" and len(market) < horizon:
        limit_reason = "prices_short"
    if len(market) < MIN_STEPS or not all(_fin(m) for m in market):
        return BridgeResult(None, NO_PRICES)
    steps = len(market)
    load = _slice(snap.load_forecast, start, steps)
    pv = _slice(snap.pv_forecast, start, steps)
    if load is None or pv is None or not all(_fin(v) for v in (*load, *pv)):
        # A shorter forecast shortens the horizon, down to the minimum.
        pv_avail = len(snap.pv_forecast.p50) - _off(snap.pv_forecast, start)
        load_avail = len(snap.load_forecast.p50) - _off(snap.load_forecast, start)
        n = min(load_avail, pv_avail, steps)
        if n < MIN_STEPS:
            return BridgeResult(None, NO_FORECAST)
        if n < steps and limit_reason == "none":
            limit_reason = (
                "pv_forecast_short" if pv_avail < steps else "load_forecast_short"
            )
        steps = n
        market = market[:steps]
        load = _slice(snap.load_forecast, start, steps)
        pv = _slice(snap.pv_forecast, start, steps)
        if load is None or pv is None or not all(_fin(v) for v in (*load, *pv)):
            return BridgeResult(None, NO_FORECAST)

    legacy_flags = None
    if final:
        imports = list(market)
        exports = list(snap.export_prices[off : off + steps])
        if len(exports) < steps or not all(_fin(e) for e in exports):
            return BridgeResult(None, NO_PRICES)
    else:
        imports, exports = quarter_prices(market, snap.tariff)
        legacy_flags = _legacy_netting_flags(snap, off, steps)
        if legacy_flags is not None:
            # Quarters after the netting end date take the feed-in terms.
            plain_imports, plain_exports = quarter_prices(
                market, replace(snap.tariff, netting=False)
            )
            imports = [
                a if f else b
                for f, a, b in zip(legacy_flags, imports, plain_imports, strict=True)
            ]
            exports = [
                a if f else b
                for f, a, b in zip(legacy_flags, exports, plain_exports, strict=True)
            ]
    exports, clamped = clamp_exports(imports, exports)
    if clamped:
        _LOGGER.info("Export price above import price at %d step(s); clamped", clamped)
    ac = snap.inverter_max_ac_kw
    if ac is None:
        ac = DEFAULT_INVERTER_AC_MAX_KW
    if final:
        # Final prices carry no tariff: the runner's flags mark the netting quarters.
        netted = any(snap.netting_quarters[off : off + steps])
    else:
        netted = snap.tariff is not None and snap.tariff.netting
        if legacy_flags is not None:
            netted = any(legacy_flags)
    netting_report: dict[str, Any] = {}
    if netted:
        exports = _netting_exports(snap, imports, exports, off, ac, netting_report)
    soc_hi = battery.capacity_kwh * battery.max_soc_frac
    live_soc = min(max(snap.soc_kwh, 0.0), soc_hi)
    soc, soc0_anchor = _soc0_with_anchor(snap, live_soc, soc_hi)
    hurdle, battery = _hurdle_and_wear(snap, battery)
    export_margins = _export_margins(snap, start, steps, imports)
    scenario_bands = None
    if steps > MAX_STEPS:
        scenario_bands = (
            _slice_series(snap.load_forecast, start, steps),
            _slice_series(snap.pv_forecast, start, steps),
        )
    device_failed: list[str] = []
    problem = _make_problem(
        snap,
        steps,
        imports,
        exports,
        load,
        pv,
        battery,
        ac,
        soc,
        hurdle,
        scenario_bands,
        export_margins,
        limit_reason,
        device_failed,
    )
    fallback = None
    if steps > MAX_STEPS:
        fallback = _make_problem(
            snap,
            MAX_STEPS,
            imports[:MAX_STEPS],
            exports[:MAX_STEPS],
            load[:MAX_STEPS],
            pv[:MAX_STEPS],
            battery,
            ac,
            soc,
            hurdle,
            export_margin=export_margins[:MAX_STEPS],
        )
    digest = hashlib.sha256(
        repr((start.isoformat(), tuple(market), tuple(exports), snap.tariff)).encode()
    ).hexdigest()[:16]
    stamp = max(
        _utc(snap.load_forecast.issued_at) or now,
        _utc(snap.pv_forecast.issued_at) or now,
    )
    return BridgeResult(
        PlannerInputs(
            problem=problem,
            soc_kwh=soc,
            expected_soc_kwh=None,
            price_set_id=digest,
            forecast_stamp=stamp,
            fallback_problem=fallback,
        ),
        OK,
        export_clamped_steps=clamped,
        netting=netting_report or None,
        soc0_anchor=soc0_anchor,
        device_build_failed=tuple(sorted(set(device_failed))),
    )


def _soc0_with_anchor(
    snap: BridgeSnapshot, live_soc: float, soc_hi: float
) -> tuple[float, str]:
    """The SoC that starts row 0 and the anchor label.

    Row 0 is a full quarter step, so with ``plan_quarter_start_soc_anchor`` on it
    starts at the quarter-start SoC instead of the live one. An unknown anchor, an
    unknown power limit or an anchor further from the live SoC than the battery
    can move in one quarter falls back to the live SoC.
    """
    if not snap.plan_quarter_start_soc_anchor:
        return live_soc, "live"
    anchor = snap.quarter_start_soc_kwh
    powers = [
        x
        for x in (snap.battery_max_charge_kw, snap.battery_max_discharge_kw)
        if _fin(x)
    ]
    max_kw = max(powers) if powers else 0.0
    if (
        not _fin(anchor)
        or not _fin(snap.soc_kwh)
        or max_kw <= 0
        or abs(anchor - snap.soc_kwh) > max_kw * STEP_H
    ):
        return live_soc, "fallback"
    return min(max(float(anchor), 0.0), soc_hi), "quarter_start"


def _daytype_shadow(outlook: LaterOutlook, battery: Any) -> tuple[Any, ...] | None:
    """``(proxy, target, shadow_slope, reason)`` of the day-type shadow (read-only).

    ``None`` when the shadow was not computed (option off). The slope is the top
    segment of the terminal value rebuilt from the scaled outlook prices with the
    same helpers as the live one; it is never used by the plan.
    """
    if (
        outlook.shadow_import_prices is None
        and outlook.shadow_reason is None
        and outlook.daytype_proxy is None
    ):
        return None
    slope: float | None = None
    reason = outlook.shadow_reason
    prices = outlook.shadow_import_prices
    if prices is not None:
        try:
            slope = terminal_from_outlook(
                prices,
                outlook.export_prices,
                outlook.expected_load_kwh,
                outlook.expected_surplus_kwh,
                battery,
                max_high_import_eur_kwh=conservative_import_price(prices, prices),
            ).slopes_eur_kwh[0]
        except ValueError:
            slope, reason = None, "invalid_history"
    return (outlook.daytype_proxy, outlook.daytype_target, slope, reason)


def _make_problem(
    snap: BridgeSnapshot,
    steps: int,
    imports: list[float],
    exports: list[float],
    load: list[float],
    pv: list[float],
    battery: Any,
    ac: float,
    soc: float,
    hurdle: float,
    scenario_bands: tuple[ForecastSeries | None, ForecastSeries | None] | None = None,
    export_margin: Sequence[float] | None = None,
    horizon_limit_reason: str = "none",
    device_failed: list[str] | None = None,
) -> Problem:
    """``scenario_bands`` (extended horizon) selects the scenario terminal value."""
    terminal: TerminalValue | None = None
    terminal_basis = "none"
    terminal_outlook: tuple[float, float, float, float, str] | None = None
    terminal_shadow: tuple[Any, ...] | None = None
    # Unconfirmed tariffs: no terminal value (it would value energy at guessed
    # prices). This sits before every path, the outlook one included.
    if not snap.tariffs_confirmed:
        terminal_basis = "none_unconfirmed_tariffs"
    elif snap.terminal_enabled:
        outlook = snap.later_outlook
        if outlook is not None:
            try:
                n = round(24 / STEP_H)
                detail = conservative_clamp_detail(outlook.import_prices, imports[-n:])
                terminal = terminal_from_outlook(
                    outlook.import_prices,
                    outlook.export_prices,
                    outlook.expected_load_kwh,
                    outlook.expected_surplus_kwh,
                    battery,
                    max_high_import_eur_kwh=conservative_import_price(
                        outlook.import_prices, imports[-n:]
                    ),
                )
                terminal_basis = "conservative_outlook"
                terminal_outlook = detail
                terminal_shadow = _daytype_shadow(outlook, battery)
            except ValueError:
                terminal = None
        elif scenario_bands is None:
            terminal = terminal_for_horizon(imports, exports, load, pv, battery, STEP_H)
            terminal_basis = (
                "horizon_tail"
                if len(imports) >= round(24 / STEP_H)
                else "horizon_tail_filled"
            )
        else:
            terminal = terminal_from_scenario_tail(
                imports, exports, *scenario_bands, battery, STEP_H, steps
            )
            terminal_basis = "scenario_tail"
    if terminal is None and terminal_basis != "none_unconfirmed_tariffs":
        terminal_basis = "none"
    if terminal is None:
        terminal_outlook = None
        terminal_shadow = None
    devices = snapshot_devices(snap, steps, pv, device_failed)
    cap = snap.actuator_capability
    cap_fields: dict[str, Any] = {}
    if cap is not None:
        cap_fields = {
            "max_battery_ac_kw": cap.max_power_kw,
            "curtail_write_path": "curtail" not in cap.uncommandable_actions,
            "grid_charge_write_path": EXECUTION_INTENT_GRID_CHARGE
            in cap.executable_row_kinds,
        }
        if snap.extended_dispatch_open and PV_ONLY_CHARGE_ROW_KIND in (
            cap.executable_row_kinds
        ):
            cap_fields["pv_only_charge"] = (True,) * steps
    block_all, block_steps = _arbitrage_block(snap, steps)
    mode = resolve_recovery_mode(snap.reserve_risk_level, snap.reserve_source)
    return Problem(
        steps=steps,
        step_h=STEP_H,
        import_price=imports,
        export_price=exports,
        load_kwh=load,
        pv_kwh=pv,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=ac, curtail_supported=_curtail_allowed(snap)),
        soc0_kwh=soc,
        recovery_soc0_kwh=snap.soc_kwh,
        recovery_mode=None if mode is None else str(mode.mode),
        hurdle_eur_kwh=hurdle,
        min_charge_net_benefit_eur=(
            max(0.0, float(snap.min_charge_net_benefit_eur))
            if _fin(snap.min_charge_net_benefit_eur)
            else 0.0
        ),
        export_margin_eur_kwh=_step_export_margin(snap, steps, export_margin),
        hold_threshold_eur_kwh=_non_negative(snap.battery_hold_threshold_eur_per_kwh),
        grid_margin_single_count=snap.grid_margin_single_count is True,
        pv_charge_surplus_only=snap.pv_charge_surplus_only is True,
        allow_grid_charging=snap.allow_grid_charging,
        block_arbitrage=block_all,
        block_arbitrage_steps=block_steps,
        max_export_kw=snap.max_export_kw,
        battery_export_blocked=snap.battery_export_blocked,
        loads=tuple(d.load for d in devices),
        terminal=terminal,
        terminal_basis=terminal_basis,
        terminal_outlook=terminal_outlook,
        terminal_shadow=terminal_shadow,
        horizon_limit_reason=horizon_limit_reason,
        day2_pv_used=snap.day2_pv_used,
        **cap_fields,
    )


def shadow_pv_only_problem(problem: Problem) -> Problem:
    """A copy of ``problem`` with ``pv_only_charge`` forced on for every step.

    For the shadow solve only: it is solved for evidence and never executed or
    shown as the plan. Curtail is not forced. The live problem is not touched.
    """
    return replace(problem, pv_only_charge=(True,) * problem.steps)


def phase_limit_from_amps(
    amps: Any, voltage_v: float = GRID_PHASE_VOLTAGE_V
) -> tuple[float, float, float] | None:
    """Per-phase kW limit ``(A x V) / 1000`` for three phases; ``None`` if unset.

    Empty, non-numeric, non-finite or non-positive values give ``None`` (no
    limit, today's behaviour).
    """
    if amps is None or isinstance(amps, bool):
        return None
    try:
        value = float(amps)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    kw = value * voltage_v / 1000.0
    return (kw, kw, kw)


def effective_grid_import_limit_kw(options: Mapping[str, Any]) -> float | None:
    """Effective total grid import limit in kW (see ``ems.planner.grid_limit``)."""
    return effective_import_limit_kw(options, GRID_PHASE_VOLTAGE_V)


def shadow_joint_problem(
    base: Problem,
    ev_spec: Any,
    phases: tuple[int, ...] | None = None,
    max_import_kw: float | None = None,
    phase_limit_kw: Sequence[float] | None = None,
    all_in_prices: Sequence[float] | None = None,
    *,
    boiler_before_ev: bool = False,
    element_peak_kw: float | None = None,
) -> Problem:
    """EV-free ``base`` (boiler already in its loads) plus the shadow EV spec.

    ``boiler_before_ev`` orders the boiler ahead of the EV (``Problem``
    flag, set only when both loads are present). With a learned
    ``element_peak_kw`` the boiler then heats at the element level on every step
    (the scalar ``power_max_kw``) instead of the heat-pump level; without one the
    per-step heat-pump bound stays.

    ``all_in_prices`` (EUR/kWh per step) switches on the joint exclusivity rule
    of ``Problem.all_in_import_price``; None leaves the plain joint LP.

    For the shadow solve only; ``base`` is not touched and the boiler load is
    reused as the executed path built it. ``phase_limit_kw`` fills the phase
    rows of the shadow problem; boiler and airco ``load_phases`` stay ``None``
    (an explicit assumption: their load counts in full on every phase).
    """
    if max_import_kw is not None:
        base = replace(base, max_import_kw=max_import_kw)
    if phase_limit_kw is not None:
        base = replace(base, phase_limit_kw=tuple(phase_limit_kw))
    if boiler_before_ev and element_peak_kw is not None:
        base = replace(
            base,
            loads=tuple(
                replace(x, power_max_kw_by_step=None)
                if isinstance(x, BoilerBufferLoad)
                else x
                for x in base.loads
            ),
        )
    return (
        JointProblemBuilder(base)
        .add_ev(ev_spec, phases=phases)
        .with_all_in_prices(all_in_prices)
        .with_boiler_before_ev(boiler_before_ev)
        .build()
    )


def _arbitrage_block(
    snap: BridgeSnapshot, steps: int
) -> tuple[bool, tuple[bool, ...] | None]:
    """(global flag, per-step mask) for ``Problem``.

    The global flag is set for global reasons only: unconfirmed tariffs without
    a usable per-step mask (missing, wrong length or all clear), or a reason
    that covers every quarter. Otherwise the blocked quarters alone are masked.
    """
    if snap.tariffs_confirmed:
        return False, None
    mask = tuple(bool(x) for x in snap.tariff_blocked_steps)
    if snap.tariff_global_block or len(mask) != steps or not any(mask):
        return True, None
    return False, mask


def _boiler_load(boiler: BoilerInputs | None, steps: int) -> BoilerBufferLoad | None:
    """One ``BoilerBufferLoad``; ``None`` when inputs are missing or invalid."""
    if boiler is None or len(boiler.t_amb_c) < steps or len(boiler.draw_kwh_th) < steps:
        return None
    extra = (
        {}
        if boiler.above_band_factor is None
        else {"above_band_factor": boiler.above_band_factor}
    )
    if boiler.t_comfort_c is not None:
        extra = {**extra, "t_comfort_c": boiler.t_comfort_c}
    if boiler.cop_by_step is not None:
        if len(boiler.cop_by_step) < steps:
            return None
        extra = {**extra, "cop_by_step": tuple(boiler.cop_by_step[:steps])}
    # A deadline beyond the problem horizon is no constraint (same rule as
    # ``legionella_by_step()``); element steps past the horizon are irrelevant.
    by = boiler.legionella_by_step
    if by is not None and by > steps:
        by = None
    element_steps = frozenset(i for i in boiler.element_steps if i < steps)
    try:
        return BoilerBufferLoad(
            steps=steps,
            step_hours=STEP_H,
            power_max_kw=boiler.power_max_kw,
            volume_l=boiler.volume_l,
            t_min_c=boiler.t_min_c,
            t_max_c=boiler.t_max_c,
            start_temp_c=boiler.start_temp_c,
            loss_per_step=boiler.loss_per_step,
            t_amb_c=tuple(boiler.t_amb_c[:steps]),
            draw_kwh_th=tuple(boiler.draw_kwh_th[:steps]),
            # No legionella step: the bound is inert, but must stay within t_max.
            legionella_min_c=(
                boiler.legionella_min_c
                if by is not None
                else min(boiler.legionella_min_c, boiler.t_max_c)
            ),
            legionella_by_step=by,
            power_max_kw_by_step=(
                None
                if boiler.power_max_kw_by_step is None
                else tuple(boiler.power_max_kw_by_step[:steps])
            ),
            heat_kwh_el_per_k=boiler.heat_kwh_el_per_k,
            element_steps=element_steps,
            band_release_steps=min(max(int(boiler.band_release_steps), 0), steps),
            **extra,
        )
    except ValueError:
        return None


def _solar_gain(
    pv: Sequence[float] | None, k: float, steps: int
) -> tuple[float, ...] | None:
    """``k * pv[t] / max(pv)`` per step; ``None`` when there is no usable gain."""
    if pv is None or k == 0 or len(pv) < steps:
        return None
    peak = max(pv[:steps], default=0.0)
    if not peak > 0:
        return None
    return tuple(k * pv[t] / peak for t in range(steps))


def _airco_load(
    airco: AircoInputs | None,
    steps: int,
    pv_kwh: Sequence[float] | None = None,
    name: str = "airco",
    room_id: str | None = None,
) -> AircoLoad | None:
    """One ``AircoLoad`` with heat/cool gated by the outdoor thresholds."""
    if airco is None or len(airco.t_out_c) < steps:
        return None
    t_out = tuple(airco.t_out_c[:steps])
    th = airco.thermal
    cop: dict[str, CopParams] = {}
    if airco.cop_heating is not None:
        cop["cop_heating_params"] = airco.cop_heating
    if airco.cop_cooling is not None:
        cop["cop_cooling_params"] = airco.cop_cooling
    band: dict[str, Any] = {}
    lows, highs = airco.t_min_c, airco.t_max_c
    if lows is not None and highs is not None:
        if isinstance(lows, (int, float)) and isinstance(highs, (int, float)):
            band = {"t_min_c": float(lows), "t_max_c": float(highs)}
        elif (
            not isinstance(lows, (int, float))
            and not isinstance(highs, (int, float))
            and len(lows) >= steps
            and len(highs) >= steps
        ):
            band = {
                "t_min_by_step": tuple(lows[:steps]),
                "t_max_by_step": tuple(highs[:steps]),
            }
    return AircoLoad(
        steps=steps,
        t_out_c=t_out,
        start_temp_c=airco.start_temp_c,
        a=AIRCO_THERMAL_A if th is None else th["a"],
        b=AIRCO_THERMAL_B if th is None else th["b"],
        c=AIRCO_THERMAL_C if th is None else th["c"],
        power_max_kw=airco.power_max_kw,
        step_hours=STEP_H,
        heat_allowed=tuple(t < airco.heat_below_c for t in t_out),
        cool_allowed=tuple(t > airco.cool_above_c for t in t_out),
        gain_c=_solar_gain(pv_kwh, airco.solar_gain_c_per_step, steps),
        name=name,
        room_id=room_id,
        **band,
        **cop,
    )


@dataclass(frozen=True)
class JointDevice:
    """One flexible device for the joint LP: its load module plus optional rows.

    Production fills these rows only from data that already exists (audit):

    - EV phases: the ``ev_phases`` option. 3 gives ``(0, 1, 2)``; 1 or 2 do not
      say which phase the charger sits on, so ``None`` (the load counts in full
      on every phase, the conservative choice).
    - Boiler and airco phases: no option, so ``None``. This is a deliberate
      assumption (the load counts in full on every phase), not a gap.
    - Comfort rows are energy rows (kWh by step). No kWh source exists; the
      temperature limits are enforced inside the load modules. Always empty.
    - Phase rows only bind when ``Problem.phase_limit_kw`` is set. Only the
      shadow joint solve sets it, from ``grid_connection_a_per_phase`` (see
      ``phase_limit_from_amps``); the executed problem never carries it.
    """

    kind: str
    load: Any
    phases: tuple[int, ...] | None = None
    comfort: tuple[Any, ...] = ()


def ev_phase_indices(ev_phases: Any) -> tuple[int, ...] | None:
    """Phase rows for the EV: ``(0, 1, 2)`` for exactly 3 phases, else ``None``."""
    if type(ev_phases) is int and ev_phases == 3:
        return (0, 1, 2)
    return None


_KIND_ORDER = {"airco": 0, "boiler": 1, "ev": 2}


def airco_load_name(index: int) -> str:
    """Load name of the ``index``-th planned airco (legacy: airco, airco_2)."""
    return "airco" if index == 0 else f"airco_{index + 1}"


def snapshot_devices(
    snap: BridgeSnapshot,
    steps: int,
    pv: Sequence[float] | None,
    failed: list[str] | None = None,
) -> list[JointDevice]:
    """Enabled airco units (own load each, in unit order) and the boiler.

    A fault while building one device leaves that device out; its kind is
    appended to ``failed`` (when given) and the rest of the plan goes on.
    """
    units = snap.aircos or ((snap.airco,) if snap.airco is not None else ())
    devices: list[JointDevice] = []
    for i, unit in enumerate(units):
        name = airco_load_name(i)
        try:
            room_id = snap.airco_room_ids[i] if i < len(snap.airco_room_ids) else None
            load = _airco_load(unit, steps, pv, name, room_id=room_id)
        except Exception as err:
            _LOGGER.warning("Airco load left out of the plan: %s", type(err).__name__)
            if failed is not None:
                failed.append("airco")
            continue
        if load is not None:
            devices.append(JointDevice("airco", load))
    try:
        boiler = _boiler_load(snap.boiler, steps)
    except Exception as err:
        _LOGGER.warning("Boiler load left out of the plan: %s", type(err).__name__)
        if failed is not None:
            failed.append("boiler")
        boiler = None
    if (
        boiler is None
        and snap.boiler is not None
        and failed is not None
        and "boiler" not in failed
    ):
        failed.append("boiler")
    if boiler is not None:
        devices.append(JointDevice("boiler", boiler))
    return devices


class JointProblemBuilder:
    """Put battery, boiler, every airco unit and the EV into one ``Problem``.

    Added devices join ``problem.loads`` in a fixed order (aircos in the order
    added, then boiler, then EV) on the battery's time grid. Phase and comfort
    rows of a device are merged into the problem. Without devices the problem
    is returned unchanged. Pure data: no actuator wiring.
    """

    def __init__(self, problem: Problem) -> None:
        self._problem = problem
        self._devices: list[JointDevice] = []
        self._all_in_prices: tuple[float, ...] | None = None
        self._boiler_before_ev = False

    def with_boiler_before_ev(self, on: bool) -> JointProblemBuilder:
        """Order the boiler ahead of the EV (``Problem.boiler_before_ev``).

        Takes effect only when the boiler and the EV load are both present.
        """
        self._boiler_before_ev = bool(on)
        return self

    def with_all_in_prices(self, prices: Sequence[float] | None) -> JointProblemBuilder:
        """Set ``Problem.all_in_import_price`` (None clears it).

        Only used when an EV load is added: grid charge, EV and boiler then
        exclude each other in quarters with an all-in price >= 0.
        """
        self._all_in_prices = (
            None if prices is None else tuple(float(p) for p in prices)
        )
        return self

    def add(self, device: JointDevice) -> JointProblemBuilder:
        self._devices.append(device)
        return self

    def add_ev(
        self, spec: Any, phases: tuple[int, ...] | None = None
    ) -> JointProblemBuilder:
        """Add the EV load (``None`` adds nothing) with optional phase rows."""
        if spec is not None:
            self._devices.append(JointDevice("ev", spec, phases=phases))
        return self

    def build(self) -> Problem:
        problem = self._problem
        if not self._devices:
            return problem
        ordered = sorted(self._devices, key=lambda d: _KIND_ORDER.get(d.kind, 99))
        names = [x.spec.name for x in problem.loads]
        names += [d.load.spec.name for d in ordered]
        if len(set(names)) != len(names):
            raise ValueError("joint loads need unique names")
        changes: dict[str, Any] = {
            "loads": (*problem.loads, *(d.load for d in ordered))
        }
        if any(d.phases is not None for d in ordered):
            phases = dict(problem.load_phases or {})
            phases.update(
                {d.load.spec.name: d.phases for d in ordered if d.phases is not None}
            )
            changes["load_phases"] = phases
        if any(d.comfort for d in ordered):
            changes["comfort"] = (
                *problem.comfort,
                *(c for d in ordered for c in d.comfort),
            )
        ev_steps = [
            tuple(bool(a) for a in d.load.spec.allowed)
            for d in ordered
            if d.kind == "ev"
        ]
        if ev_steps:
            n = problem.steps
            changes["discharge_house_only_steps"] = tuple(
                any(t < len(a) and a[t] for a in ev_steps) for t in range(n)
            )
            if self._all_in_prices is not None:
                changes["all_in_import_price"] = self._all_in_prices
            if self._boiler_before_ev and any(
                isinstance(x, BoilerBufferLoad) for x in changes["loads"]
            ):
                changes["boiler_before_ev"] = True
        return replace(problem, **changes)

    def solve(self, *, time_limit_s: float | None = None) -> PlanResult:
        """Solve the joint problem; the plan carries one intent per load."""
        return solve_joint(self.build(), time_limit_s=time_limit_s)


def _load_kind(load: Any) -> str:
    if isinstance(load, AircoLoad):
        return "airco"
    if isinstance(load, BoilerBufferLoad):
        return "boiler"
    if isinstance(load, EvCharger):
        return "ev"
    return "load"


def solve_joint(problem: Problem, *, time_limit_s: float | None = None) -> PlanResult:
    """Solve ``problem`` and attach one ``DeviceIntent`` per planned load."""
    plan = solve_plan(problem, time_limit_s=time_limit_s)
    kinds = {x.spec.name: _load_kind(x) for x in problem.loads}
    intents = {
        name: DeviceIntent(name, kinds.get(name, "load"), kw)
        for name, kw in plan.loads.items()
    }
    return replace(plan, intents=intents)


_GATE_TOL = 1e-6


def _grid_charge_runs(plan: PlanResult) -> list[tuple[int, int]]:
    """Contiguous ``(first, last)`` step ranges with grid charging."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for sp in plan.steps:
        if sp.grid_charge_kwh > _GATE_TOL:
            if start is None:
                start = sp.step
        elif start is not None:
            runs.append((start, sp.step - 1))
            start = None
    if start is not None:
        runs.append((start, plan.steps[-1].step))
    return runs


def _run_net_benefits(
    problem: Problem, plan: PlanResult, runs: list[tuple[int, int]]
) -> list[tuple[float, float] | None]:
    """Net benefit (EUR) and grid kWh per run, or ``None`` when it cannot be judged.

    Stored energy leaves the battery first-in first-out: the energy already in
    the battery at the start first, then each run's lot in time order. A run's
    discharge value is the energy-weighted mean avoided price (export price for
    the exported part of a discharge quarter, import price for the rest) of the
    discharge its lot supplies; a lot left at the horizon end is valued at that
    mean. A run whose lot never reaches a discharge is not judged.
    """
    b = problem.battery
    eta_c = b.charge_segments(problem.step_h)[0].eta_charge
    eta_d = b.discharge_segments(problem.step_h)[0].eta_discharge
    lo = b.capacity_kwh * b.min_soc_frac
    # lots: [remaining DC kWh, available from step, delivered AC kWh, value EUR]
    lots: list[list[float]] = [[max(0.0, problem.soc0_kwh - lo), 0, 0.0, 0.0]]
    run_lot: dict[int, int] = {}
    for i, (first, last) in enumerate(runs):
        stored = sum(plan.steps[t].grid_charge_kwh for t in range(first, last + 1))
        run_lot[i] = len(lots)
        lots.append([stored * eta_c, last + 1, 0.0, 0.0])
    for sp in plan.steps:
        if sp.discharge_ac_kwh <= _GATE_TOL:
            continue
        exported = min(sp.export_kwh, sp.discharge_ac_kwh)
        price = (
            exported * problem.export_price[sp.step]
            + (sp.discharge_ac_kwh - exported) * problem.import_price[sp.step]
        ) / sp.discharge_ac_kwh
        need_dc = sp.discharge_ac_kwh / eta_d
        for lot in lots:
            if need_dc <= _GATE_TOL:
                break
            if lot[0] <= _GATE_TOL or lot[1] > sp.step:
                continue
            take = min(lot[0], need_dc)
            lot[0] -= take
            need_dc -= take
            lot[2] += take * eta_d
            lot[3] += take * eta_d * price
    out: list[tuple[float, float] | None] = []
    for i, (first, last) in enumerate(runs):
        lot = lots[run_lot[i]]
        grid = sum(plan.steps[t].grid_charge_kwh for t in range(first, last + 1))
        if lot[2] <= _GATE_TOL or grid <= _GATE_TOL:
            out.append(None)
            continue
        mean_value = lot[3] / lot[2]
        cost = (
            sum(
                plan.steps[t].grid_charge_kwh * problem.import_price[t]
                for t in range(first, last + 1)
            )
            / grid
        )
        net = charge_net_benefit_eur(
            grid,
            max(0.0, cost),
            max(0.0, mean_value),
            b.wear_eur_per_dc_kwh,
            eta_c,
            eta_d,
        )
        out.append((net, grid))
    return out


def _gate_exempt(problem: Problem, plan: PlanResult, first: int, last: int) -> bool:
    """Reserve, recovery and Safety Buy charges are never gated."""
    b = problem.battery
    lo = b.capacity_kwh * b.min_soc_frac
    # Charge in a blocked-arbitrage step only exists to recover a shortfall.
    if _recovery_open(problem) and any(
        _blocked(problem, t) for t in range(first, last + 1)
    ):
        return True
    # Start below the minimum SoC: the first run is a min-SoC recovery.
    start = problem.recovery_soc0_kwh
    start = problem.soc0_kwh if not _fin(start) else min(start, problem.soc0_kwh)
    if start < lo - 1e-3 and not any(
        sp.step < first and sp.grid_charge_kwh > _GATE_TOL for sp in plan.steps
    ):
        return True
    # A raised emergency floor wins: a run that the floor binds on is kept.
    frac = problem.emergency_floor_frac
    if frac is not None:
        horizon_end = plan.steps[-1].step
        for t in range(first, horizon_end + 1):
            floor = min(max(float(frac[t]), 0.0) * b.capacity_kwh, b.capacity_kwh)
            if floor > lo + 1e-3 and plan.steps[t].soc_kwh <= floor + 1e-3:
                return True
    return False


def _gate_reason(
    dropped: Sequence[tuple[int, int, float, float]], minimum: float
) -> str:
    parts = ", ".join(f"{kwh:.2f} kWh {net:+.2f} EUR" for _f, _l, kwh, net in dropped)
    return (
        f"Planned grid charge skipped: expected net benefit ({parts}) is below "
        f"the minimum of {minimum:.2f} EUR."
    )


def solve_joint_gated(
    problem: Problem, *, time_limit_s: float | None = None
) -> PlanResult:
    """``solve_joint`` plus the per-charge minimum net benefit.

    Solves once; every grid-charge run whose expected net benefit is below
    ``problem.min_charge_net_benefit_eur`` is pinned to PV-only charging
    (``pv_only_charge``, merged with existing flags) and the problem is solved
    once more, so the SoC path and the later discharge stay consistent. PV
    charging and reserve, recovery and Safety Buy charges are exempt. At most
    one re-solve; when it fails the first plan is kept and the reason recorded
    on ``PlanResult.charge_gate``. A threshold of 0 returns the first plan.
    """
    first_plan = solve_joint(problem, time_limit_s=time_limit_s)
    minimum = problem.min_charge_net_benefit_eur
    if not (_fin(minimum) and minimum > 0) or not first_plan.steps:
        return first_plan
    runs = _grid_charge_runs(first_plan)
    if not runs:
        return first_plan
    nets = _run_net_benefits(problem, first_plan, runs)
    failing: list[tuple[int, int, float, float]] = []
    for (first, last), judged in zip(runs, nets, strict=True):
        if judged is None or charge_net_benefit_ok(judged[0], minimum):
            continue
        if _gate_exempt(problem, first_plan, first, last):
            continue
        failing.append((first, last, judged[1], judged[0]))
    if not failing:
        return first_plan
    flags = list(problem.pv_only_charge or (False,) * problem.steps)
    imports = problem.import_price
    for first, last, _kwh, _net in failing:
        top = max(imports[t] for t in range(first, last + 1))
        lo_t, hi_t = first, last
        # An equally priced neighbour would just host the same run again.
        while lo_t > 0 and abs(imports[lo_t - 1] - top) <= 1e-9:
            lo_t -= 1
        while hi_t < problem.steps - 1 and abs(imports[hi_t + 1] - top) <= 1e-9:
            hi_t += 1
        for t in range(lo_t, hi_t + 1):
            flags[t] = True
    reason = _gate_reason(failing, minimum)
    try:
        second = solve_joint(
            replace(problem, pv_only_charge=tuple(flags)), time_limit_s=time_limit_s
        )
    except Exception as err:
        _LOGGER.debug("net-benefit gate re-solve failed", exc_info=True)
        report = ChargeGateReport(
            minimum,
            tuple(failing),
            True,
            f"{reason} Re-plan failed ({type(err).__name__}).",
        )
        return replace(first_plan, charge_gate=report)
    return replace(
        second, charge_gate=ChargeGateReport(minimum, tuple(failing), False, reason)
    )


#: A step holds when the stored energy is worth more than the grid price and the
#: battery does not discharge: the energy is kept for later.
_HOLD_EPS_KWH = 1e-3
_HOLD_EPS_EUR_KWH = 0.005


def plan_holds(problem: Problem, plan: PlanResult) -> bool:
    """True when the plan keeps energy for later because of the hold threshold.

    Needs a positive ``hold_threshold_eur_kwh`` (a zero threshold is zero-effect)
    and at least one step whose stored-energy value exceeds the import price
    while nothing is discharged.
    """
    if not (
        _fin(problem.hold_threshold_eur_kwh) and problem.hold_threshold_eur_kwh > 0
    ):
        return False
    if plan.raw is None or len(plan.steps) != problem.steps:
        return False
    return any(
        s.discharge_ac_kwh <= _HOLD_EPS_KWH
        and s.stored_energy_value_eur_kwh > problem.import_price[t] + _HOLD_EPS_EUR_KWH
        for t, s in enumerate(plan.steps)
    )


def _action_cost(name: str, r: StrategyResult) -> ActionCost:
    return ActionCost(
        name,
        import_cost_eur=r.import_cost_eur,
        export_revenue_eur=r.export_revenue_eur,
        wear_eur=r.wear_eur,
        terminal_value_eur=r.end_value_eur,
    )


def hold_run_value_eur(problem: Problem, plan: PlanResult) -> float | None:
    """Sum of ``hold_value_eur`` over the plain-hold quarters of ``plan``.

    The deliverable-energy cap is applied per quarter, so a long flat run counts
    the same energy again in every quarter: this is the old (overstated) value;
    the corrected one is never above it.
    ``hold_run_value_cumulative_eur`` is the corrected one. ``None`` when no
    quarter has a value (no plain hold, or no later step).
    """
    values = [hold_value_eur(problem, plan, k) for k in range(len(plan.steps))]
    found = [v for v in values if v is not None]
    return sum(found) if found else None


def holding_benefit_report(
    problem: Problem,
    plan: PlanResult,
    assessment: Any,
    *,
    soc_value_eur_kwh: float = 0.0,
    solve: Any = None,
    time_limit_s: float | None = None,
) -> dict[str, object] | None:
    """The ``what_if.holding`` payload, or ``None`` when the plan does not hold.

    The reference is plain self-consumption simulated directly (PV to load and
    battery, battery discharged straight into the house, no trading), with the
    flexible loads of ``plan.loads`` as given. It is not a second LP solve: an
    LP would defer discharge to the same expensive hours and show about 0.
    ``benefit_eur`` is the value of the hold itself (``hold_run_value_eur``) and
    ``benefit_cumulative_eur`` the same run with one shared energy budget
    (``hold_run_value_cumulative_eur``); the whole-plan difference against this
    reference is published separately as ``plan_vs_self_consumption_eur``.
    ``solve`` and ``time_limit_s`` are accepted for existing callers and unused.
    Both plans are valued by the same accountant on the same ``problem`` prices.
    """
    if not plan_holds(problem, plan):
        return None
    try:
        flex = [
            sum(float(series[t]) for series in plan.loads.values()) * problem.step_h
            for t in range(problem.steps)
        ]
        held = lp_result(problem, plan.raw, soc_value_eur_kwh)
        alt = simulate_self_consumption(problem, soc_value_eur_kwh, flex)
    except Exception:
        _LOGGER.debug("holding benefit reference failed", exc_info=True)
        return None
    benefit = decision_benefit(
        _action_cost("holding", held),
        [_action_cost("self_consumption", alt)],
        assessment,
    )
    return holding_payload(
        benefit,
        hold_run_value_eur(problem, plan),
        hold_run_value_cumulative_eur(problem, plan),
    )


CURTAIL_ALLOWED = "allowed"
CURTAIL_NOT_SUPPORTED = "pv_curtail_not_supported"
CURTAIL_NO_EXECUTABLE_PATH = "no_executable_curtail_path"


def curtail_decision(snap: BridgeSnapshot) -> tuple[bool, str]:
    """Whether the LP may plan curtailment, with the reason for the answer.

    Under ``ems_lp`` steering the plan is executed by us, and no PV-off command is
    written any more, so a planned curtail would count on PV=0 while the real PV
    keeps producing: the LP never plans one, whatever the PV-switch flag says.
    ``alphaess_own`` is unchanged (the inverter's own logic runs). Reasons:
    ``allowed``, ``pv_curtail_not_supported`` (option off) and
    ``no_executable_curtail_path`` (``ems_lp``).
    """
    if snap.pv_curtail_supported is not True:
        return False, CURTAIL_NOT_SUPPORTED
    if parse_steering(snap.steering) is Steering.EMS_LP:
        return False, CURTAIL_NO_EXECUTABLE_PATH
    return True, CURTAIL_ALLOWED


def _curtail_allowed(snap: BridgeSnapshot) -> bool:
    """Curtailment is planned only when the option is on and the LP is not live."""
    return curtail_decision(snap)[0]


def _off(series: ForecastSeries, start: datetime) -> int:
    s = _utc(series.start)
    if s is None:
        return len(series.p50)
    return max(0, (start - s) // STEP) if start >= s else 10**9


def entry_options(coordinator: Any) -> dict[str, Any]:
    """The entry's data and options merged (options win); unusable reads as empty."""
    entry = getattr(coordinator, "entry", None)
    try:
        merged = {**(entry.data or {}), **(entry.options or {})}
    except Exception:
        return {}
    return merged


def capacity_raise_for(coordinator: Any, today: date | None = None) -> float | None:
    trend = getattr(coordinator, "capacity_trend", None)
    if isinstance(trend, CapacityTrendState):
        return trend.raise_factor(today or datetime.now(UTC).date())
    return None


_CPY_LOGGED: set[str] = set()


def _cpy_log_once(reason: str, detail: str) -> None:
    """Warn once per distinct failure (no per-refresh spam)."""
    if reason in _CPY_LOGGED:
        return
    if len(_CPY_LOGGED) < 32:
        _CPY_LOGGED.add(reason)
    _LOGGER.warning(
        "Cycles-per-year estimate unavailable (%s): %s; the wear factor "
        "uses the prior of 365 cycles per year",
        reason,
        detail,
    )


def _cpy_diagnose(
    coordinator: Any,
) -> tuple[float | None, int | None, str | None]:
    """(cpy, counted days, unavailable reason); never raises."""
    try:
        exposure = getattr(coordinator, "wear_exposure", None)
        if exposure is None:
            return None, None, "wear_exposure_missing"
        days = getattr(exposure, "days", None)
        if not isinstance(days, dict):
            return None, None, "wear_exposure_days_not_a_dict"
        cfg = getattr(coordinator, "config", None)
        learned = getattr(
            getattr(coordinator, "learned_battery", None), "capacity_kwh", None
        )
        cap, _source = _system_first_capacity(
            getattr(cfg, "battery_capacity_kwh", None), learned
        )
        cpy, evidence = cycles_per_year_estimate(days, cap if _fin(cap) else None)
        if cpy is None:
            return None, evidence, "estimate_unavailable"
        return cpy, evidence, None
    except Exception as err:
        reason = f"exception:{type(err).__name__}"
        _cpy_log_once(reason, str(err))
        return None, None, reason


def _cpy_estimate(coordinator: Any) -> tuple[float | None, int | None]:
    """The cycles-per-year estimate and its counted days (never raises)."""
    cpy, evidence, _reason = _cpy_diagnose(coordinator)
    return cpy, evidence


def cpy_unavailable_reason_for(coordinator: Any) -> str | None:
    """Why the cycles-per-year estimate is missing (None: available)."""
    return _cpy_diagnose(coordinator)[2]


def evidence_days_for(coordinator: Any) -> int | None:
    """Counted days behind the cycles-per-year estimate (None: no window)."""
    return _cpy_estimate(coordinator)[1]


def usage_ratio_for(
    coordinator: Any, options: Mapping[str, Any] | None = None
) -> float | None:
    """Estimated equivalent cycles per year from ``coordinator.wear_exposure``.

    Blended with the 14-day prior (never raises). Uses the capacity the resolver
    uses (learned when in range). ``None`` without a window, without a usable
    capacity or on garbage: the wear then uses the prior of 365 cycles per year.
    """
    return _cpy_estimate(coordinator)[0]


def _usable_capacity(coordinator: Any, cap: Any) -> float | None:
    """Capacity times the SoC window the LP battery spec uses (None: unknown)."""
    if not (_fin(cap) and cap > 0):
        return None
    try:
        cfg = getattr(coordinator, "config", None)
        mn = _planning_floor_percent(
            physical_floor_percent(
                getattr(cfg, "battery_min_soc_percent", 0.0),
                entry_options(coordinator),
                read_discharge_cutoff_percent(getattr(coordinator, "hass", None)),
            )
        )
        usable = cap * (BATTERY_MAX_SOC_PERCENT - mn) / 100.0
    except Exception:
        return None
    return usable if _fin(usable) and usable > 0 else None


# The one ``apply_raise`` value for the displayed applied wear rate and for the
# wear a settlement is sealed with (D-0321: one set of assumptions).
WEAR_APPLY_RAISE: bool = True


def resolved_wear_dc(
    coordinator: Any, today: date | None = None, *, apply_raise: bool = True
) -> WearResolution:
    """The one wear resolution (EUR per DC kWh) outside a plan snapshot.

    Same inputs as the planner: the learned capacity when in range, else the
    configured one, and the resolved round-trip efficiency (it only matters for
    an override). Total: unknown inputs resolve to the fallback.
    """
    cfg = getattr(coordinator, "config", None)
    learned = getattr(
        getattr(coordinator, "learned_battery", None), "capacity_kwh", None
    )
    cap, source = _system_first_capacity(
        getattr(cfg, "battery_capacity_kwh", None), learned
    )
    try:
        eta = math.sqrt(resolve_coordinator_efficiency(coordinator).value_pct / 100.0)
    except Exception:
        eta = 1.0
    return resolve_wear_dc(
        entry_options(coordinator),
        cap if _fin(cap) else None,
        source,
        eta,
        eta,
        capacity_raise_for(coordinator, today) if apply_raise else None,
        usage_ratio_for(coordinator),
        nominal_capacity_kwh=getattr(cfg, "battery_capacity_kwh", None),
        learned_capacity_kwh=learned,
        usable_capacity_kwh=_usable_capacity(coordinator, cap),
        evidence_days=evidence_days_for(coordinator),
    )


def settlement_assumptions(coordinator: Any) -> dict[str, Any]:
    """The efficiency and wear (with sources) a settlement is computed with.

    Read from the planner's own resolvers; the wear with ``WEAR_APPLY_RAISE``,
    the same as the applied rate shown now.
    Total: a failing efficiency resolver labels the day ``unresolved`` (never
    ``None``, so a sealed row always carries a source); a failing wear
    resolver leaves its two fields ``None``.
    """
    out: dict[str, Any] = {
        "round_trip_percent": None,
        "round_trip_source": None,
        "wear_eur_per_dc_kwh": None,
        "wear_source": None,
    }
    try:
        eff = resolve_coordinator_efficiency(coordinator)
        out["round_trip_percent"] = float(eff.value_pct)
        out["round_trip_source"] = str(eff.source)
    except Exception as err:
        _LOGGER.debug("Settlement efficiency unresolved: %r", err, exc_info=True)
        out["round_trip_source"] = UNRESOLVED_EFFICIENCY_SOURCE
    try:
        wear = resolved_wear_dc(coordinator, apply_raise=WEAR_APPLY_RAISE)
        out["wear_eur_per_dc_kwh"] = float(wear.eur_per_dc_kwh)
        out["wear_source"] = str(wear.source)
    except Exception:
        pass
    return out


def efficiency_evidence_fields(learned: Any) -> dict[str, Any]:
    """The three evidence fields ``resolve_efficiency`` needs, for both builders."""
    return {
        "battery_round_trip_windows_valid": _windows_valid(learned),
        "battery_round_trip_last_trusted": last_trusted_from_mapping(
            getattr(learned, "last_trusted", None)
        ),
        "battery_efficiency_today": dt_util.now().date(),
    }


# Attribute names read from the coordinator (all optional, read-only).
def _finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _quarter_start_soc_kwh(
    quarter_key: Any, soc_first_percent: Any, capacity_kwh: Any, now: datetime
) -> float | None:
    """The SoC at the start of the running quarter in kWh, or None.

    None when the coordinator's quarter is not the quarter of ``now`` (stale), or
    the percent or the capacity is missing, non-finite or not usable.
    """
    if not isinstance(quarter_key, datetime) or quarter_key.tzinfo is None:
        return None
    if quarter_key.astimezone(UTC) != _quarter_floor(now):
        return None
    if not _finite_number(soc_first_percent) or not _finite_number(capacity_kwh):
        return None
    if capacity_kwh <= 0:
        return None
    return float(soc_first_percent) / 100.0 * float(capacity_kwh)


def snapshot_from_coordinator(coordinator: Any, now: datetime) -> BridgeSnapshot:
    """Read the coordinator into a snapshot; only ``getattr``, never writes."""
    cfg = getattr(coordinator, "config", None)

    def c(name: str, default: Any = None) -> Any:
        return getattr(cfg, name, default)

    def g(name: str, default: Any = None) -> Any:
        return getattr(coordinator, name, default)

    learned = g("learned_battery")
    conf_map = getattr(learned, "confidence", None)
    options = entry_options(coordinator)
    return BridgeSnapshot(
        now=now,
        battery_standby_w=getattr(learned, "standby_w", None),
        battery_standby_confidence=(
            conf_map.get("standby_w") if isinstance(conf_map, Mapping) else None
        ),
        battery_round_trip_learned=getattr(learned, "round_trip", None),
        battery_round_trip_confidence=(
            conf_map.get("round_trip") if isinstance(conf_map, Mapping) else None
        ),
        **efficiency_evidence_fields(learned),
        battery_efficiency_override_percent=c("battery_efficiency_override_percent"),
        battery_capacity_learned_kwh=getattr(learned, "capacity_kwh", None),
        soc_kwh=g("soc_kwh"),
        battery_capacity_kwh=c("battery_capacity_kwh"),
        battery_min_soc_percent=physical_floor_percent(
            c("battery_min_soc_percent", 0.0),
            options,
            read_discharge_cutoff_percent(getattr(coordinator, "hass", None)),
        ),
        battery_max_charge_kw=c("battery_max_charge_kw"),
        battery_max_discharge_kw=c("battery_max_discharge_kw"),
        battery_round_trip_efficiency_percent=c(
            "battery_round_trip_efficiency_percent",
            DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
        ),
        market_prices=tuple(g("market_prices", ()) or ()),
        prices_start=g("prices_start"),
        prices_updated_at=_aware_utc(g("prices_updated_at")),
        load_forecast=g("load_forecast"),
        pv_forecast=g("pv_forecast"),
        tariff=g("tariff_rules"),
        inverter_max_ac_kw=g("inverter_max_ac_kw"),
        max_export_kw=c("max_export_kw"),
        pv_curtail_supported=options.get(CONF_PV_CURTAIL_SUPPORTED, False) is True,
        steering=str(parse_steering(options.get(CONF_STEERING))),
        allow_grid_charging=bool(c("allow_grid_charging", DEFAULT_ALLOW_GRID_CHARGING)),
        minimum_trade_gain_eur=c("minimum_trade_gain_eur", 0.0),
        grid_charge_margin_eur_per_kwh=c("grid_charge_margin_eur_per_kwh", 0.0),
        min_charge_net_benefit_eur=c("min_charge_net_benefit_eur", 0.02),
        wear_options=options,
        wear_capacity_raise=capacity_raise_for(coordinator),
        wear_usage_ratio=usage_ratio_for(coordinator, options),
        wear_evidence_days=evidence_days_for(coordinator),
        battery_export_margin_eur_per_kwh=c(
            "battery_export_margin_eur_per_kwh",
            DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
        ),
        battery_hold_threshold_eur_per_kwh=c("battery_hold_threshold_eur_per_kwh", 0.0),
        grid_margin_single_count=c("grid_margin_single_count", False) is True,
        pv_charge_surplus_only=c("pv_charge_surplus_only", False) is True,
        export_uncertainty_cap_eur_per_kwh=c("export_uncertainty_cap_eur_per_kwh", 0.0),
        plan_quarter_start_soc_anchor=c("plan_quarter_start_soc_anchor", False) is True,
        quarter_start_soc_kwh=_quarter_start_soc_kwh(
            g("_quarter_key"),
            g("_quarter_soc_first"),
            c("battery_capacity_kwh"),
            now,
        ),
    )


def baseline_battery_spec(coordinator: Any, now: datetime) -> BatterySpec | None:
    """The battery the optimizer would plan with, for the realised baselines.

    Same efficiency resolution, floor and standby loss as the plan; ``None``
    when a hardware fact is missing. Never raises.
    """
    try:
        return _battery(snapshot_from_coordinator(coordinator, now))
    except Exception:
        return None


def rows_to_target_dict(
    rows: tuple[RowSpec, ...], *, plan_id: str, issued_at: datetime
) -> dict[str, Any] | None:
    """Build the dict ``execution.parse_target`` accepts, or ``None`` without rows.

    Data only. The intent is always grid charge, the one executable kind; rows of
    any other action ride along marked not executable. Everything else on the
    target is left absent so the parser defaults it inertly.
    """
    if not rows:
        return None
    charge = [r for r in rows if r.action == ACTION_CHARGE and r.not_executable is None]
    total = sum(r.battery_kwh for r in charge)
    first = rows[0]
    mean_kw = total / (len(charge) * STEP_H) if charge else 0.0
    return {
        "plan_id": plan_id,
        "revision": 1,
        "intent": "grid_charge",
        "purpose": "lp_plan",
        "window_start": first.start.isoformat(),
        "window_end": rows[-1].end.isoformat(),
        "issued_at": issued_at.isoformat(),
        "battery_target_kwh": total,
        "average_power_kw": mean_kw,
        "first_power_kw": first.desired_grid_kw if first in charge else 0.0,
        "desired_grid_kw": first.desired_grid_kw,
        "quarter_schedule": [r.as_dict() for r in rows],
    }
