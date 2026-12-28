"""Six figures: flat sensor attributes and the diagnostics block agree."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
    six_figures_attributes,
)
from tests.test_diagnostics import _FINANCE_ROWS, _FakeFinanceStore


def _coord(rows):
    return SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))


def test_attributes_equal_diagnostics_for_newest_regime() -> None:
    coord = _coord(_FINANCE_ROWS)
    attrs = six_figures_attributes(coord)
    block = _finance_days_block(coord)["six_figures"]
    regime = attrs["six_figures_regime"]
    assert regime in block["day"]["by_regime"]
    for scope in SIX_FIGURE_SCOPES:
        cell = block[scope]["by_regime"][regime]
        for name in SIX_FIGURE_NAMES:
            assert attrs[f"{scope}_{name}"] == cell[name]["value"]
    assert len([k for k in attrs if k.endswith("_eur")]) == 18


def test_none_figure_has_reason_and_no_nested_values() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    # the fixture rows carry no no-solar reference cost
    assert attrs["day_solar_benefit_eur"] is None
    assert attrs["day_solar_benefit_eur_reason"]
    for key, value in attrs.items():
        assert not isinstance(value, (dict, list, tuple)), key
        if key.endswith("_eur") and value is None:
            assert attrs[f"{key}_reason"]


def test_without_store_all_figures_none_with_reason() -> None:
    attrs = six_figures_attributes(SimpleNamespace())
    assert attrs["six_figures_regime"] is None
    for scope in SIX_FIGURE_SCOPES:
        for name in SIX_FIGURE_NAMES:
            assert attrs[f"{scope}_{name}"] is None
            assert attrs[f"{scope}_{name}_reason"]


def test_sensor_attributes_include_six_figures() -> None:
    from custom_components.alpha_ems_manager import sensor

    coord = _coord(_FINANCE_ROWS)
    attrs = sensor._net_return_after_wear_attributes(coord)
    assert (
        attrs["month_bill_saving_eur"]
        == six_figures_attributes(coord)["month_bill_saving_eur"]
    )
    assert "import_saving_eur" in attrs
