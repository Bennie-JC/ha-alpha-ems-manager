"""Legend line per figure with left-out days: plain words and a dd-mm range."""

from __future__ import annotations

import jinja2
import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    flat_six_figures,
)

ENTITY = "sensor.net_return_after_wear"
FIELD_NAMES = (
    "feed_in_revenue_eur",
    "export_revenue_eur",
    "cost_no_solar_no_battery_eur",
    "cost_without_battery_eur",
    "net_result_eur",
    "cash_saving_eur",
)


def _t(lang: str):
    return lambda key: titles.TITLES[lang][key]


def _render(content: str, attrs: dict) -> str:
    env = jinja2.Environment()
    return env.from_string(content).render(state_attr=lambda _e, name: attrs.get(name))


def _attrs() -> dict:
    return {
        "month_solar_benefit_eur_missing_first": "2026-12-03",
        "month_solar_benefit_eur_missing_last": "2026-12-14",
        "lifetime_solar_benefit_eur_missing_first": "2026-08-23",
        "lifetime_solar_benefit_eur_missing_last": "2026-12-14",
    }


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("nl", "Zonnegegevens niet beschikbaar van 23-08 tot 14-12"),
        ("en", "Solar data not available from 23-08 to 14-12"),
    ],
)
def test_legend_names_input_and_range(lang: str, text: str) -> None:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    out = _render(content, _attrs())
    assert text in out
    assert out.count("niet beschikbaar") + out.count("not available") == 1


@pytest.mark.parametrize("lang", ["nl", "en"])
def test_no_field_name_in_legend_of_rendered_card(lang: str) -> None:
    a = _attrs()
    for fig in SIX_FIGURE_NAMES:
        a[f"lifetime_{fig}_missing_first"] = "2026-08-23"
        a[f"lifetime_{fig}_missing_last"] = "2026-12-14"
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    out = _render(content, a)
    for name in FIELD_NAMES:
        assert name not in out


def test_no_gap_attribute_means_no_gap_line() -> None:
    content = gen._six_figures_card(ENTITY, _t("en"))["content"]
    assert "not available from" not in _render(content, {})


def test_compare_card_uses_its_two_scopes() -> None:
    a = _attrs()
    out = _render(
        gen._six_legend(ENTITY, _t("en"), ("solar_benefit_eur",), ("month",)), a
    )
    assert "Solar data not available from 03-12 to 14-12" in out


def test_every_figure_has_input_title_in_both_languages() -> None:
    for lang in ("nl", "en"):
        assert "{first}" in titles.TITLES[lang]["six_gap_line"]
        for fig in SIX_FIGURE_NAMES:
            assert titles.TITLES[lang][f"six_gap_input_{fig}"]


def test_published_range_attributes_are_flat_strings() -> None:
    fig = {
        "value": 1.0,
        "days_used": 1,
        "missing_first": "2026-12-01",
        "missing_last": "2026-12-04",
    }
    six = {"month": {"by_regime": {"r": {"days": 5, "solar_benefit_eur": fig}}}}
    a = flat_six_figures(six)
    assert a["month_solar_benefit_eur_missing_first"] == "2026-12-01"
    assert a["month_solar_benefit_eur_missing_last"] == "2026-12-04"
    assert a["month_bill_saving_eur_missing_first"] is None
    assert a["day_solar_benefit_eur_missing_first"] is None
