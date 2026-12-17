"""A populated price store without a price for the current quarter (#2663).

All data is invented. Nearest reproducible state of "price sensors unknown while
the plan runs": the store holds quarters, but none prices the current one. The
reason used to fall through to ``no_price_data`` ("nothing stored yet").
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems_runtime import price_options
from custom_components.alpha_ems_manager.sensor_provider import (
    UNAVAILABLE_REASONS,
    price_unavailable_reason,
)
from tests.test_price_sensors import (
    FIRST,
    MARKET,
    NOW,
    STEP,
    attrs_of,
    make_config,
    state_of,
)
from tests.test_price_sensors import (
    make_coordinator as _make_coordinator,
)

CODE = "no_price_for_current_quarter"


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: NOW)


@pytest.fixture(autouse=True)
def confirmed_supplier(monkeypatch):
    """A resolved, confirmed supplier priced on the plain options (invented)."""
    from custom_components.alpha_ems_manager import coordinator as coordinator_module
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    monkeypatch.setattr(
        registry_notice,
        "resolve_supplier",
        lambda cfg: SimpleNamespace(profile=object(), needs_confirmation=False),
    )
    monkeypatch.setattr(
        coordinator_module,
        "_runner_tariff_options",
        lambda cfg, tz, starts: price_options.options_from_config(cfg),
    )


def make_coordinator(market=MARKET, own_source=True):
    config = make_config()
    config.supplier_id = "acme"
    config.contract_id = "c"
    return _make_coordinator(market=market, config=config, own_source=own_source)


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_stored_quarters_that_miss_the_current_one_name_their_own_reason(key):
    coord = make_coordinator(market=(None, None, 0.10, 0.08))
    assert state_of(key, coord) is None
    attrs = attrs_of(key, coord)
    assert attrs["unavailable_reason"] == CODE
    assert attrs["unavailable_reason_text"] == UNAVAILABLE_REASONS[CODE]


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_stored_past_quarters_only_name_the_same_reason(key):
    # Every stored quarter lies before the current one (FIRST + 7 min).
    coord = make_coordinator(market=(0.10,))
    coord.price_store._days[FIRST.date()] = replace(
        coord.price_store._days[FIRST.date()],
        prices=((FIRST - STEP * 3, 0.1), (FIRST - STEP * 2, 0.2)),
    )
    assert state_of(key, coord) is None
    assert attrs_of(key, coord)["unavailable_reason"] == CODE


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_an_empty_store_keeps_no_price_data_and_is_never_zero(key):
    coord = make_coordinator(market=())
    assert state_of(key, coord) is None
    assert attrs_of(key, coord)["unavailable_reason"] == "no_price_data"


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_a_covered_quarter_has_a_value_and_no_reason(key):
    coord = make_coordinator(market=MARKET)
    assert isinstance(state_of(key, coord), float)
    assert attrs_of(key, coord).get("unavailable_reason") is None


def test_own_source_off_keeps_its_code_even_with_stored_quarters():
    coord = make_coordinator(market=(None, None, 0.10), own_source=False)
    assert price_unavailable_reason(coord) == "own_price_source_off"


def test_a_current_row_with_unknown_prices_is_the_same_reason(monkeypatch):
    """Row exists but its date has no supplier profile: unknown, now explained."""
    from custom_components.alpha_ems_manager import coordinator as coordinator_module

    def unresolved(cfg, tz, starts):
        options = price_options.options_from_config(cfg)
        return replace(options, unresolved_profile_dates=(NOW.date(),))

    monkeypatch.setattr(coordinator_module, "_runner_tariff_options", unresolved)
    coord = make_coordinator(market=MARKET)
    assert state_of("import_price", coord) is None
    assert attrs_of("import_price", coord)["unavailable_reason"] == CODE


def test_the_check_does_not_recurse_through_priced_quarters(monkeypatch):
    """``priced_quarters`` asks for the reason; that call must skip the new check."""
    calls = []
    coord = SimpleNamespace(
        price_service=object(),
        config=SimpleNamespace(supplier_id=""),
        priced_quarters_error=None,
        tariff_rules_missing=False,
        market_quarters=lambda: [(FIRST, 0.1)],
        priced_quarters=lambda: calls.append(1) or [],
    )
    assert price_unavailable_reason(coord, check_current_quarter=False) == (
        "no_supplier"
    )
    assert calls == []
