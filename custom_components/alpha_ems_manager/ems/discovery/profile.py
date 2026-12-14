"""The ``InstallationProfile`` output model of discovery."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from typing import Any

from .confidence import SAFETY_CRITICAL_FIELDS, Discovered

PROFILE_SCHEMA_VERSION = 1

D = Discovered  # short alias for the field annotations below


@dataclass(frozen=True)
class InverterInfo:
    ref: str
    max_power_kw: D[float] | None = None
    is_hybrid: D[bool] | None = None
    model: D[str] | None = None
    sw_version: D[str] | None = None
    # Generic control capability names, e.g. ``set_charge_power_limit``.
    control_capabilities: D[tuple[str, ...]] | None = None


@dataclass(frozen=True)
class BatteryInfo:
    ref: str
    capacity_kwh_net: D[float] | None = None
    max_charge_kw: D[float] | None = None
    max_discharge_kw: D[float] | None = None
    sign_convention: D[str] | None = None
    soc_entity: D[str] | None = None
    power_entity: D[str] | None = None
    # ``reported`` when the capacity is stated as net/usable, else ``assumed``.
    net_basis: D[str] | None = None
    # Round-trip efficiency hint as a fraction (0..1); never safety-critical.
    round_trip_efficiency: D[float] | None = None
    inverter_ref: str | None = None


@dataclass(frozen=True)
class GridMeterInfo:
    ref: str
    power_entity: D[str] | None = None
    connection_limit_kw: D[float] | None = None
    sign_convention: D[str] | None = None
    export_energy_entity: D[str] | None = None
    # Separate import and export power sensors; the signed value is
    # ``import - export``. Only set when the meter has no single signed
    # ``power_entity``; a lone directional sensor fills just its own side.
    import_power_entity: D[str] | None = None
    export_power_entity: D[str] | None = None
    # Per-phase power sensors and every import/export energy counter found.
    phase_power_entities: tuple[D[str], ...] = ()
    import_energy_entities: tuple[D[str], ...] = ()
    export_energy_entities: tuple[D[str], ...] = ()


@dataclass(frozen=True)
class HouseLoadInfo:
    power_entity: D[str] | None = None
    daily_energy_entity: D[str] | None = None


@dataclass(frozen=True)
class PvBalanceReady:
    """Marker for the balance step: one total next to its strings."""

    total_ref: str
    string_refs: tuple[str, ...]


@dataclass(frozen=True)
class PvInfo:
    ref: str
    # The total when one exists, else the single string; never both. With
    # several strings and no total it is empty and ``string_refs`` is summed.
    power_entity: D[str] | None = None
    peak_kwp: D[float] | None = None
    total_ref: str | None = None
    string_refs: tuple[str, ...] = ()
    # Set only when a total and at least one string both exist.
    balance_ready: PvBalanceReady | None = None


@dataclass(frozen=True)
class PvForecastInfo:
    ref: str
    provider: D[str] | None = None


@dataclass(frozen=True)
class EvInfo:
    ref: str
    soc_entity: D[str] | None = None
    capacity_kwh: D[float] | None = None
    plug_entity: D[str] | None = None
    # ``ref`` of the linked charger device, when the registry shows a link.
    charger_ref: str | None = None


@dataclass(frozen=True)
class ChargerInfo:
    ref: str
    max_power_kw: D[float] | None = None
    phases: D[int] | None = None
    power_entity: D[str] | None = None
    switch_entity: D[str] | None = None
    # Current-control ``number`` entity (unit A) with its min/max in amperes.
    current_entity: D[str] | None = None
    current_min_a: D[float] | None = None
    current_max_a: D[float] | None = None
    # False when the charger has no current control (on/off at best).
    steerable: D[bool] | None = None


@dataclass(frozen=True)
class ClimateInfo:
    """Air-conditioning or heat pump (``air_conditioner`` / ``heat_pump``)."""

    ref: str
    kind: D[str] | None = None
    power_entity: D[str] | None = None
    # The ``climate`` entity itself.
    climate_entity: D[str] | None = None


@dataclass(frozen=True)
class BoilerInfo:
    ref: str
    power_kw: D[float] | None = None
    capacity_l: D[float] | None = None
    # ``water_heater`` entity or the boiler switch, whichever was found.
    entity: D[str] | None = None
    power_entity: D[str] | None = None


@dataclass(frozen=True)
class TemperatureInfo:
    """``role`` is e.g. ``indoor``, ``outdoor``, ``boiler`` or ``other``."""

    ref: str
    role: D[str] | None = None
    unit: D[str] | None = None
    # True for ``°F``: values must be converted to ``°C`` before use.
    needs_normalisation: bool = False


@dataclass(frozen=True)
class UpsInfo:
    ref: str
    battery_entity: D[str] | None = None
    status_entity: D[str] | None = None
    # Battery runtime sensor and its current value in seconds, when known.
    runtime_entity: D[str] | None = None
    runtime_s: D[float] | None = None
    load_entity: D[str] | None = None


@dataclass(frozen=True)
class NetworkInfo:
    ref: str
    role: D[str] | None = None
    power_entities: D[tuple[str, ...]] | None = None
    port_count: int = 0


@dataclass(frozen=True)
class PriceSourceInfo:
    """``ref`` is the candidate entity id."""

    ref: str
    kind: D[str] | None = None
    # True when the entity carries future-price arrays in its attributes.
    has_future_prices: bool = False
    # Recorded days for this entity; set only when history was supplied.
    history_days: D[int] | None = None
    # "import" or "export" when the name says so; None when it does not.
    direction: D[str] | None = None


@dataclass(frozen=True)
class HistoryInfo:
    recorder_available: D[bool] | None = None
    days_available: D[int] | None = None


@dataclass(frozen=True)
class InstallationProfile:
    inverters: tuple[InverterInfo, ...] = ()
    batteries: tuple[BatteryInfo, ...] = ()
    grid_meter: GridMeterInfo | None = None
    house_load: HouseLoadInfo | None = None
    pv: tuple[PvInfo, ...] = ()
    pv_forecast: tuple[PvForecastInfo, ...] = ()
    evs: tuple[EvInfo, ...] = ()
    chargers: tuple[ChargerInfo, ...] = ()
    climate: tuple[ClimateInfo, ...] = ()
    boilers: tuple[BoilerInfo, ...] = ()
    temperatures: tuple[TemperatureInfo, ...] = ()
    ups: tuple[UpsInfo, ...] = ()
    network: tuple[NetworkInfo, ...] = ()
    price_sources: tuple[PriceSourceInfo, ...] = ()
    history: HistoryInfo | None = None
    schema_version: int = PROFILE_SCHEMA_VERSION

    def confirmations_needed(self) -> tuple[str, ...]:
        """Pending safety-critical fields, e.g. ``batteries[0].max_charge_kw``.

        A safety-critical field that is set but below ``certain`` is pending.
        Fields left unset (``None``) are not listed: nothing was discovered.
        """
        pending: list[str] = []
        for section in ("batteries", "grid_meter"):
            value = getattr(self, section)
            if value is None:
                continue
            items = value if isinstance(value, tuple) else (value,)
            for index, item in enumerate(items):
                for f in fields(item):
                    if f"{section}.{f.name}" not in SAFETY_CRITICAL_FIELDS:
                        continue
                    found = getattr(item, f.name)
                    if found is not None and (
                        found.needs_confirmation or found.confidence.value != "certain"
                    ):
                        prefix = (
                            f"{section}[{index}]"
                            if isinstance(value, tuple)
                            else section
                        )
                        pending.append(f"{prefix}.{f.name}")
        return tuple(pending)

    def to_dict(self) -> dict[str, Any]:
        """Deterministic, JSON-serialisable dict (sorted keys, enums as strings)."""
        return _plain(self)  # type: ignore[return-value]


def _plain(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return {
            f.name: _plain(getattr(obj, f.name))
            for f in sorted(fields(obj), key=lambda f: f.name)
        }
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (tuple, list)):
        return [_plain(i) for i in obj]
    return obj
