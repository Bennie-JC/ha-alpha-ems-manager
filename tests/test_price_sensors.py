"""Own import and export price sensors, pinned to the tariffs the LP uses (#551, #552).

All data is invented. The expected prices are literals worked out by hand from
the invented tariff below, never produced by the production pricing function.

Tariff: rules from 2027-01-01 (the quarters sit in 2030), energy tax 0.10,
purchase margin 0.015, VAT 21 %, export adjustment 0.0182, feed-in fee 0.02.
    import = (m + 0.015 + 0.10) * 1.21
    export = m + 0.0182 - 0.02 = m - 0.0018
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import EXPORT_BASIS_SUPPLIER_FEED_IN
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems_runner import _tariff_prices
from custom_components.alpha_ems_manager.sensor import (
    SENSORS,
    UNRECORDED_ATTRIBUTES,
    AlphaEmsSensor,
    AlphaEmsUnrecordedSensor,
)
from custom_components.alpha_ems_manager.sensor_provider import unavailable_reason

FIRST = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
NOW = FIRST + timedelta(minutes=7)
STEP = timedelta(minutes=15)

# Market prices of 8 quarters: a negative one (-0.03) and a zero one included.
MARKET = (0.10, 0.08, 0.05, 0.02, 0.00, -0.03, 0.12, 0.20)
# (m + 0.115) * 1.21, worked out by hand:
#   0.215*1.21  0.195*1.21  0.165*1.21  0.135*1.21
#   0.115*1.21  0.085*1.21  0.235*1.21  0.315*1.21
IMPORT_LITERALS = (
    0.26015,
    0.23595,
    0.19965,
    0.16335,
    0.13915,
    0.10285,
    0.28435,
    0.38115,
)
# m - 0.0018 (adjustment 0.0182 minus feed-in fee 0.02); negative without a floor.
EXPORT_LITERALS = (0.0982, 0.0782, 0.0482, 0.0182, -0.0018, -0.0318, 0.1182, 0.1982)


class FakeStore:
    """The two reads of the own price store that the accessor uses."""

    def __init__(self, days: dict[date, PriceDay]) -> None:
        self._days = days

    def days(self) -> list[date]:
        return sorted(self._days)

    def get_day(self, day: date) -> PriceDay | None:
        return self._days.get(day)


def make_config(fee: float = 0.02) -> SimpleNamespace:
    return SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.10,
        feed_in_fee_eur_kwh=fee,
    )


def make_store(market=MARKET) -> FakeStore:
    """One invented market day holding the given quarters from FIRST on.

    A ``None`` market price is a missing quarter: the store simply has no entry.
    """
    prices = tuple((FIRST + STEP * i, m) for i, m in enumerate(market) if m is not None)
    day = PriceDay(
        day=date(2030, 1, 10), source="invented", prices=prices, complete=False
    )
    return FakeStore({day.day: day})


def _bind_display_rows(coord: MagicMock) -> None:
    """Run the real display accessors on the mock (they read its own mocks)."""
    coord.display_price_rows.side_effect = lambda: (
        AlphaEmsCoordinator.display_price_rows(coord)
    )
    coord.price_rows_unconfirmed.side_effect = lambda: (
        AlphaEmsCoordinator.price_rows_unconfirmed(coord)
    )


def make_coordinator(market=MARKET, config=None, own_source: bool = True) -> MagicMock:
    """A coordinator whose ``priced_quarters`` is the real method.

    ``own_source=False`` is the state before the price service is built (it is
    always built in setup): the price store holds days, but without a service the
    stored days are never read back.
    """
    state = SimpleNamespace(
        price_store=make_store(market),
        price_service=object() if own_source else None,
        config=config or make_config(),
    )
    state._own_prices_active = lambda: AlphaEmsCoordinator._own_prices_active(state)
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.price_store = state.price_store
    coord.price_service = state.price_service
    coord.config = state.config
    coord.market_quarters.side_effect = lambda: AlphaEmsCoordinator.market_quarters(
        state
    )
    coord.priced_quarters.side_effect = lambda: AlphaEmsCoordinator.priced_quarters(
        state
    )
    _bind_display_rows(coord)
    return coord


def description(key: str):
    return next(d for d in SENSORS if d.key == key)


def state_of(key: str, coord) -> float | None:
    return description(key).value_fn(coord)


def attrs_of(key: str, coord) -> dict:
    return description(key).attributes_fn(coord)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: NOW)


def test_descriptions_have_unit_state_class_and_are_unrecorded():
    for key in ("import_price", "export_price"):
        d = description(key)
        assert d.state_class == "measurement"
        assert d.unrecorded is True
    assert "prices" in UNRECORDED_ATTRIBUTES
    assert issubclass(AlphaEmsUnrecordedSensor, AlphaEmsSensor)


def test_unit_is_the_ha_currency_per_kwh():
    entity = object.__new__(AlphaEmsSensor)
    entity.entity_description = description("import_price")
    entity.hass = SimpleNamespace(config=SimpleNamespace(currency="SEK"))
    assert entity.native_unit_of_measurement == "SEK/kWh"


def test_state_is_the_current_quarter_all_in_price():
    coord = make_coordinator()
    assert state_of("import_price", coord) == IMPORT_LITERALS[0]
    assert state_of("export_price", coord) == EXPORT_LITERALS[0]


def test_prices_cover_every_quarter_up_to_known_until():
    coord = make_coordinator()
    imp = attrs_of("import_price", coord)
    exp = attrs_of("export_price", coord)
    until = (FIRST + STEP * 8).isoformat()
    assert imp["known_until"] == exp["known_until"] == until
    assert imp["prices"]["known_until"] == until
    assert imp["prices"]["start"] == FIRST.isoformat()
    assert imp["prices"]["step_minutes"] == 15
    assert imp["prices"]["values"] == list(IMPORT_LITERALS)
    assert exp["prices"]["values"] == list(EXPORT_LITERALS)
    assert imp["market_eur_kwh"] == MARKET[0]
    assert "market_eur_kwh" not in exp


def test_known_until_is_the_end_of_the_last_known_quarter_not_the_hole():
    coord = make_coordinator(market=(*MARKET, None, None))
    imp = attrs_of("import_price", coord)
    assert imp["known_until"] == (FIRST + STEP * 8).isoformat()
    assert len(imp["prices"]["values"]) == 8


def test_a_hole_inside_the_series_is_none_never_zero():
    market = (0.10, None, 0.05)
    coord = make_coordinator(market=market)
    assert attrs_of("import_price", coord)["prices"]["values"][1] is None
    assert attrs_of("export_price", coord)["prices"]["values"][1] is None


def test_an_unknown_current_quarter_is_unknown_not_zero():
    coord = make_coordinator(market=(None, 0.10))
    assert state_of("import_price", coord) is None
    assert state_of("export_price", coord) is None
    # the series starts at the first stored quarter, not at the missing one
    assert (
        attrs_of("import_price", coord)["prices"]["start"] == (FIRST + STEP).isoformat()
    )


def test_no_price_service_everything_is_unknown_never_zero():
    coord = make_coordinator(own_source=False)
    assert state_of("import_price", coord) is None
    attrs = attrs_of("export_price", coord)
    assert (attrs["known_until"], attrs["prices"]) == (None, None)
    assert attrs["unavailable_reason"] == "own_price_source_off"
    assert attrs_of("import_price", coord)["market_eur_kwh"] is None


def test_past_quarters_are_not_listed(monkeypatch):
    coord = make_coordinator()
    later = NOW + STEP * 2
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: later)
    prices = attrs_of("import_price", coord)["prices"]
    assert prices["start"] == (FIRST + STEP * 2).isoformat()
    assert prices["values"] == list(IMPORT_LITERALS[2:])


# --- #552: the sensors equal the prices handed to the optimizer -------------


def optimizer_input(config) -> tuple[list[float], list[float]]:
    """The import and export lists the runner builds for the LP."""
    starts = [FIRST + STEP * i for i in range(len(MARKET))]
    by_start = {
        s: SimpleNamespace(market_price_eur_kwh=m)
        for s, m in zip(starts, MARKET, strict=True)
    }
    view = SimpleNamespace(tz=UTC)
    zero = [0.0] * len(MARKET)
    imports, exports = _tariff_prices(config, view, FIRST, by_start, zero, zero)
    return list(imports), list(exports)


def test_optimizer_input_equals_the_hand_computed_literals():
    imports, exports = optimizer_input(make_config())
    assert imports == pytest.approx(IMPORT_LITERALS)
    assert exports == pytest.approx(EXPORT_LITERALS)


def test_sensor_series_equals_optimizer_input_quarter_by_quarter():
    coord = make_coordinator()
    imports, exports = optimizer_input(make_config())
    sensor_imp = attrs_of("import_price", coord)["prices"]["values"]
    sensor_exp = attrs_of("export_price", coord)["prices"]["values"]
    assert len(sensor_imp) == len(sensor_exp) == 8
    assert sensor_imp == pytest.approx(imports)
    assert sensor_exp == pytest.approx(exports)
    assert state_of("import_price", coord) == pytest.approx(imports[0])
    assert state_of("export_price", coord) == pytest.approx(exports[0])
    # the feed-in fee quarter and the negative-price quarter
    assert sensor_exp[5] == -0.0318 and sensor_exp[5] < 0


def test_one_fee_change_moves_sensor_and_optimizer_by_the_same_amount():
    base_imp, base_exp = optimizer_input(make_config(fee=0.02))
    more_imp, more_exp = optimizer_input(make_config(fee=0.03))
    coord = make_coordinator(config=make_config(fee=0.03))
    sensor_exp = attrs_of("export_price", coord)["prices"]["values"]
    sensor_imp = attrs_of("import_price", coord)["prices"]["values"]
    for i in range(8):
        # a hand-set +0.01 fee lowers each export price by exactly 0.01
        assert more_exp[i] - base_exp[i] == pytest.approx(-0.01)
        assert sensor_exp[i] - EXPORT_LITERALS[i] == pytest.approx(-0.01)
        assert sensor_exp[i] == pytest.approx(more_exp[i])
        assert sensor_imp[i] == pytest.approx(IMPORT_LITERALS[i])
        assert more_imp[i] == pytest.approx(base_imp[i])


def test_empty_rules_date_gives_all_in_prices_not_the_market_price():
    coord = make_coordinator(config=SimpleNamespace(tariff_rules_from=""))
    imp = state_of("import_price", coord)
    exp = state_of("export_price", coord)
    assert imp is not None and exp is not None
    assert imp != pytest.approx(MARKET[0])
    assert imp != pytest.approx(exp)


def test_default_install_uses_the_automatic_rules_not_the_market_price():
    """An empty ``tariff_rules_from`` means automatic rules (#1155): all-in prices."""
    coord = make_coordinator(config=SimpleNamespace(tariff_rules_from=""))
    assert state_of("import_price", coord) is not None
    assert state_of("import_price", coord) != pytest.approx(MARKET[0])
    assert attrs_of("import_price", coord)["unavailable_reason"] is None


def test_no_tariff_options_means_unknown_not_a_market_price(monkeypatch):
    from custom_components.alpha_ems_manager import coordinator as module

    # The config path now falls back to the automatic rules, so options are
    # only absent when the runner helper says so.
    monkeypatch.setattr(module, "_runner_tariff_options", lambda cfg, *a, **k: None)
    coord = make_coordinator()
    assert state_of("import_price", coord) is None
    assert state_of("export_price", coord) is None
    assert attrs_of("import_price", coord)["prices"] is None


def test_an_empty_store_is_unknown():
    coord = make_coordinator(market=())
    assert state_of("import_price", coord) is None


# --- #1157: safe and cached priced_quarters ----------------------------------


def make_real(market=MARKET, config=None):
    """A real-method state whose store counts its reads, plus a pricing spy."""
    state = SimpleNamespace(
        price_store=make_store(market),
        price_service=object(),
        config=config or make_config(),
        priced_quarters_error=None,
        _priced_quarters_cache=None,
    )
    state._own_prices_active = lambda: AlphaEmsCoordinator._own_prices_active(state)
    return state


def test_default_rules_and_a_covered_quarter_give_numeric_sensors():
    # beta.61 symptom: store filled, no explicit rules date, sensors unknown.
    config = SimpleNamespace(energy_tax_eur_kwh=0.10, feed_in_fee_eur_kwh=0.02)
    coord = make_coordinator(config=config)
    assert isinstance(state_of("import_price", coord), float)
    assert isinstance(state_of("export_price", coord), float)


def test_a_pricing_error_gives_unknown_sensors_and_does_not_raise(monkeypatch, caplog):
    from custom_components.alpha_ems_manager.ems.tariffs import all_in as module

    def boom(*args, **kwargs):
        raise ValueError("no rules for this date")

    monkeypatch.setattr(module, "prices_for_quarters", boom)
    state = make_real()
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.market_quarters.side_effect = lambda: AlphaEmsCoordinator.market_quarters(
        state
    )
    coord.priced_quarters.side_effect = lambda: AlphaEmsCoordinator.priced_quarters(
        state
    )
    _bind_display_rows(coord)
    for _ in range(3):
        assert state_of("import_price", coord) is None
        assert attrs_of("export_price", coord)["prices"] is None
    assert state.priced_quarters_error == "no rules for this date"
    assert caplog.text.count("pricing failed") == 1


def test_second_call_is_cached_and_store_or_options_change_recompute(monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs import all_in as module

    calls = []
    real = module.prices_for_quarters

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "prices_for_quarters", spy)
    state = make_real()
    first = AlphaEmsCoordinator.priced_quarters(state)
    assert AlphaEmsCoordinator.priced_quarters(state) is first
    assert len(calls) == 1
    # store write: a new day object under the same key
    day = PriceDay(
        day=date(2030, 1, 10),
        source="invented",
        prices=tuple((FIRST + STEP * i, 0.5) for i in range(4)),
        complete=False,
    )
    state.price_store._days[day.day] = day
    changed = AlphaEmsCoordinator.priced_quarters(state)
    assert len(calls) == 2
    assert changed != first
    # options change
    state.config = make_config(fee=0.05)
    assert AlphaEmsCoordinator.priced_quarters(state) != changed
    assert len(calls) == 3


def test_a_store_without_the_current_quarter_stays_unknown():
    coord = make_coordinator(market=(None, None, 0.10, 0.08))
    assert state_of("import_price", coord) is None
    assert state_of("export_price", coord) is None


# --- #1175: reason codes and the unresolved supplier --------------------------


def _resolver(monkeypatch, resolves: bool, unconfirmed: bool = False):
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    profile = SimpleNamespace(profile=object()) if resolves else None
    if unconfirmed:
        profile = SimpleNamespace(profile=None, needs_confirmation=True)
    monkeypatch.setattr(registry_notice, "resolve_supplier", lambda cfg: profile)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("source_off", "own_price_source_off"),
        ("no_supplier", "no_supplier"),
        ("unresolved", "supplier_unresolved"),
        ("unconfirmed", "supplier_unconfirmed"),
        ("failed", "price_calculation_failed"),
        ("rules", "no_tariff_rules"),
        ("no_data", "no_price_data"),
    ],
)
def test_price_unavailable_reason_codes(monkeypatch, case, expected):
    from custom_components.alpha_ems_manager.sensor_provider import (
        price_unavailable_reason,
    )

    supplier = "" if case == "no_supplier" else "acme"
    _resolver(
        monkeypatch,
        case not in ("unresolved", "unconfirmed"),
        unconfirmed=case == "unconfirmed",
    )
    coord = SimpleNamespace(
        price_store=object(),
        price_service=None if case == "source_off" else object(),
        config=SimpleNamespace(supplier_id=supplier, contract_id="c"),
        priced_quarters_error="boom" if case == "failed" else None,
        tariff_rules_missing=case == "rules",
    )
    assert price_unavailable_reason(coord) == expected


def test_unresolved_supplier_never_shows_market_price(monkeypatch):
    _resolver(monkeypatch, False, unconfirmed=False)
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    coord = make_coordinator(config=config)
    for key in ("import_price", "export_price"):
        assert state_of(key, coord) is None
        attrs = attrs_of(key, coord)
        assert attrs["unavailable_reason"] == "supplier_unresolved"
        assert attrs["prices"] is None
        assert attrs["unconfirmed"] is False
    # The bare market price of the current quarter stays filled (#1343).
    assert attrs_of("import_price", coord)["market_eur_kwh"] == 0.1
    assert "market_eur_kwh" not in attrs_of("export_price", coord)


def test_unconfirmed_supplier_shows_flagged_market_price(monkeypatch):
    _resolver(monkeypatch, False, unconfirmed=True)
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    coord = make_coordinator(config=config)
    for key in ("import_price", "export_price"):
        assert state_of(key, coord) == 0.1
        attrs = attrs_of(key, coord)
        assert attrs["unconfirmed"] is True
        assert attrs["price_basis"] == "market"
        assert attrs["unavailable_reason"] is None
        assert attrs["prices"] is not None
    # Planning input stays empty.
    assert coord.priced_quarters() == []


def test_unconfirmed_supplier_without_market_prices_stays_unknown(monkeypatch):
    _resolver(monkeypatch, False, unconfirmed=True)
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    coord = make_coordinator(config=config)
    coord.market_quarters = lambda: []
    for key in ("import_price", "export_price"):
        assert state_of(key, coord) is None
        attrs = attrs_of(key, coord)
        assert attrs["unavailable_reason"] == "supplier_unconfirmed"
        assert attrs["unconfirmed"] is False


def test_a_valued_price_has_no_reason(monkeypatch):
    from custom_components.alpha_ems_manager import coordinator as module
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        options_from_config,
    )

    _resolver(monkeypatch, True)
    monkeypatch.setattr(
        module, "_runner_tariff_options", lambda cfg, *a, **k: options_from_config(cfg)
    )
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    coord = make_coordinator(config=config)
    assert state_of("import_price", coord) is not None
    assert attrs_of("import_price", coord)["unavailable_reason"] is None


# --- uncertain attribute (#1299) -------------------------------------------


def _supplier_config(**terms):
    return SimpleNamespace(
        supplier_id="frank-energie", contract_id="dynamic", user_terms=terms
    )


@pytest.fixture
def real_resolver(monkeypatch):
    from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    monkeypatch.setattr(registry_notice, "_registry", load_bundled)
    monkeypatch.setattr(
        registry_notice.dt_util, "now", lambda: datetime(2026, 6, 1, tzinfo=UTC)
    )


def test_price_sensors_are_certain_without_a_supplier():
    for key in ("import_price", "export_price"):
        attrs = attrs_of(key, make_coordinator())
        assert attrs["uncertain"] is False
        assert attrs["uncertain_components"] == []


def test_price_sensors_are_uncertain_while_a_component_is_unconfirmed(real_resolver):
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        UserTerms,
        resolve,
        unconfirmed_kinds,
    )

    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    version = profile.version
    stamp = {"version": version, "valid_from": profile.valid_from.isoformat()}
    open_kinds = unconfirmed_kinds(
        resolve(
            reg,
            UserTerms.from_dict({"confirmations": [stamp]}),
            "frank-energie",
            "dynamic",
            date(2026, 6, 1),
        ).profile
    )
    assert open_kinds
    cfg = _supplier_config(confirmations=[stamp])
    for key in ("import_price", "export_price"):
        attrs = attrs_of(key, make_coordinator(config=cfg))
        assert attrs["uncertain"] is True
        assert attrs["uncertain_components"] == list(open_kinds)

    # Confirming every open component (no amounts) clears the flag.
    cfg = _supplier_config(confirmations=[{**stamp, "components": list(open_kinds)}])
    attrs = attrs_of("import_price", make_coordinator(config=cfg))
    assert attrs["uncertain"] is False
    assert attrs["uncertain_components"] == []


# --- unavailable reasons of the ledger sensors (#1322, #1327) ---------------

LEDGER_KEYS = (
    "ng_net_return_today",
    "ng_net_return_month",
    "battery_throughput",
    "ng_equivalent_cycles_today",
)


def ledger_coordinator(
    *,
    insight="present",
    throughput=2.0,
    capacity=4.0,
    net_today=1.5,
    net_month=9.0,
) -> SimpleNamespace:
    """A coordinator with just the insight snapshot and capacity the sensors read."""
    if insight == "present":
        net = (
            None
            if throughput is None
            else SimpleNamespace(
                throughput_dc_kwh=throughput,
                discharge_dc_kwh=throughput / 2,
                import_saving_eur=1.0,
                export_gain_eur=1.0,
                wear_eur=0.0,
                soc_adjust_eur=0.0,
                total_eur=2.0,
            )
        )
        insight = SimpleNamespace(
            net_today=net,
            net_today_eur=net_today,
            net_month_eur=net_month,
            net_today_reset=None,
            net_month_reset=None,
        )
    return SimpleNamespace(
        insight=insight,
        config=SimpleNamespace(battery_capacity_kwh=capacity),
        battery_plan=None,
    )


@pytest.mark.parametrize("key", LEDGER_KEYS)
def test_ledger_sensors_without_snapshot_say_no_ledger_yet(key):
    reason = unavailable_reason(ledger_coordinator(insight=None), key)
    assert reason["code"] == "no_ledger_yet"
    assert reason["text"]


@pytest.mark.parametrize(
    ("key", "kwargs"),
    [
        ("ng_net_return_today", {"net_today": None}),
        ("ng_net_return_month", {"net_month": None}),
        ("battery_throughput", {"throughput": None}),
        ("ng_equivalent_cycles_today", {"throughput": None}),
    ],
)
def test_ledger_sensors_without_day_data_say_no_day_data(key, kwargs):
    reason = unavailable_reason(ledger_coordinator(**kwargs), key)
    assert reason["code"] == "no_day_data"


@pytest.mark.parametrize("key", ["ng_net_return_today", "ng_net_return_month"])
@pytest.mark.parametrize(
    ("started", "sealed", "code"),
    [
        (True, False, "first_day_in_progress"),
        (False, False, "no_day_data"),
        (True, True, "no_day_data"),
    ],
)
def test_net_return_reason_follows_the_accumulator_day_state(
    key, started, sealed, code
):
    coord = ledger_coordinator(net_today=None, net_month=None)
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(
            no_soc_source=False, first_day_in_progress=started and not sealed
        )
    )
    assert unavailable_reason(coord, key)["code"] == code


def test_no_soc_source_wins_over_first_day_in_progress():
    coord = ledger_coordinator(net_today=None)
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(no_soc_source=True, first_day_in_progress=True)
    )
    assert unavailable_reason(coord, "ng_net_return_today")["code"] == "no_soc_source"


def test_cycles_without_capacity_say_no_usable_capacity():
    reason = unavailable_reason(
        ledger_coordinator(capacity=None), "ng_equivalent_cycles_today"
    )
    assert reason["code"] == "no_usable_capacity"


def test_ledger_reason_codes_exist_in_every_translation():
    import json
    from pathlib import Path

    root = Path(sensor_module.__file__).parent / "translations"
    for path in root.glob("*.json"):
        options = json.loads(path.read_text(encoding="utf-8"))["selector"][
            "unavailable_reason"
        ]["options"]
        for code in ("no_ledger_yet", "no_day_data", "no_usable_capacity"):
            assert options[code], (path.name, code)


@pytest.mark.parametrize("key", LEDGER_KEYS)
def test_ledger_attributes_carry_the_reason_while_unknown(key):
    attrs = description(key).attributes_fn(ledger_coordinator(insight=None))
    assert attrs["unavailable_reason"] == "no_ledger_yet"
    assert attrs["unavailable_reason_text"]


@pytest.mark.parametrize("key", LEDGER_KEYS)
def test_ledger_attributes_have_no_reason_with_a_value(key):
    coord = ledger_coordinator()
    assert description(key).value_fn(coord) is not None
    attrs = description(key).attributes_fn(coord)
    assert attrs["unavailable_reason"] is None
    assert attrs["unavailable_reason_text"] is None


def test_throughput_reason_keeps_cycles_and_capacity_attributes():
    attrs = description("battery_throughput").attributes_fn(
        ledger_coordinator(throughput=None)
    )
    assert attrs["unavailable_reason"] == "no_day_data"
    assert attrs["equivalent_cycles"] is None
    assert attrs["nominal_capacity_kwh"] == 4.0


def test_known_keys_keep_their_reason():
    assert (
        unavailable_reason(make_coordinator(own_source=False), "import_price")["code"]
        == "own_price_source_off"
    )
    assert unavailable_reason(make_coordinator(), "some_other_key") is None


def test_export_price_names_both_export_bases():
    attrs = attrs_of("export_price", make_coordinator())
    assert attrs["export_basis"] == "supplier_feed_in"
    # The fixed clock is in 2030: netting has ended, so no blend either.
    assert attrs["plan_export_basis"] == EXPORT_BASIS_SUPPLIER_FEED_IN


def test_export_bases_with_netting_config_and_unavailable_supplier(monkeypatch):
    # Netting configuration, unresolved supplier: the labels follow the shown
    # quarter (2030 here), not the configuration.
    _resolver(monkeypatch, False)
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    coord = make_coordinator(config=config)
    attrs = attrs_of("export_price", coord)
    assert state_of("export_price", coord) is None
    assert attrs["export_basis"] == "supplier_feed_in"
    assert attrs["plan_export_basis"] == EXPORT_BASIS_SUPPLIER_FEED_IN


def test_import_price_has_no_export_basis_keys():
    attrs = attrs_of("import_price", make_coordinator())
    assert "export_basis" not in attrs
    assert "plan_export_basis" not in attrs
