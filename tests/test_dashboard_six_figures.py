"""The finance card shows all periods, realised and theoretical separated."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles

ENTITY = "sensor.net_return_after_wear"
SCOPES = (
    "today",
    "yesterday",
    "month",
    "last_month",
    "year",
    "last_year",
    "lifetime",
)
REALISED = (
    "bill_saving_eur",
    "feed_in_revenue_eur",
    "wear_cost_eur",
    "net_return_eur",
    "battery_loss_eur",
)
THEORETICAL = ("solar_benefit_eur", "battery_benefit_eur", "ems_extra_eur")


def _t(lang: str):
    return lambda key: titles.TITLES[lang][key]


def _sections(lang: str) -> tuple[str, str]:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    realised, theoretical = content.split("\n\n")
    return realised, theoretical


def test_seven_periods_are_the_published_attribute_scopes() -> None:
    from custom_components.alpha_ems_manager import sensor_provider as sp

    assert tuple(s for s, _ in gen._SIX_FIGURE_SCOPES) == SCOPES
    assert set(SCOPES) - {"today"} <= {
        {"day": "month"}.get(s, s) for s in sp.SIX_FIGURE_SCOPES
    }
    assert set(gen._SIX_FIGURE_NAMES) == set(sp.SIX_FIGURE_NAMES)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_figure_reads_every_period_with_reason_fallback(lang: str) -> None:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    for figure in gen._SIX_FIGURE_NAMES:
        for scope in SCOPES:
            assert f"state_attr('{ENTITY}', '{scope}_{figure}')" in content
            assert f"state_attr('{ENTITY}', '{scope}_{figure}_reason')" in content


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_section_mapping_and_explanations(lang: str) -> None:
    realised, theoretical = _sections(lang)
    t = _t(lang)
    for figure in REALISED:
        assert f"| {t(f'six_{figure}')} |" in realised
        assert f"| {t(f'six_{figure}')} |" not in theoretical
    for figure in THEORETICAL:
        assert f"| {t(f'six_{figure}')} |" in theoretical
        assert f"| {t(f'six_{figure}')} |" not in realised
    assert realised.startswith(f"**{t('six_section_realised')}**\n")
    assert theoretical.startswith(f"**{t('six_section_theoretical')}**\n")
    assert t("six_section_realised_explain") in realised
    assert t("six_section_theoretical_explain") in theoretical
    # One table of seven period columns per section, no shared total row.
    for section in (realised, theoretical):
        header = next(ln for ln in section.splitlines() if ln.startswith("| |"))
        assert header.count("|") == len(SCOPES) + 2


def test_today_cell_shows_reason_or_value_with_not_final_label() -> None:
    from jinja2 import Environment

    content = gen._six_figures_card(ENTITY, _t("en"))["content"]
    assert "Today (not final)" in content  # header, always visible
    row = next(ln for ln in content.splitlines() if ln.startswith("| Bill saving"))
    cell = row.split(" | ")[1]
    env = Environment()

    def render(attrs: dict) -> str:
        return env.from_string(cell).render(state_attr=lambda _e, name: attrs.get(name))

    reason = "today is not sealed yet"
    assert render({"today_bill_saving_eur_reason": reason}) == reason
    assert render({"today_bill_saving_eur": 1.5}) == "€ 1.50 (provisional)"
    assert render({"today_bill_saving_eur": 0}) == "€ 0.00 (provisional)"
    assert render({}) == "-"


def test_missing_shows_reason_and_real_zero_shows_zero() -> None:
    from jinja2 import Environment

    content = gen._six_figures_card(ENTITY, _t("en"))["content"]
    row = next(ln for ln in content.splitlines() if ln.startswith("| Bill saving"))
    cell = row.split(" | ")[3]  # month
    env = Environment()

    def render(attrs: dict) -> str:
        return env.from_string(cell).render(state_attr=lambda _e, name: attrs.get(name))

    assert render({"month_bill_saving_eur": 0.0}) == "€ 0.00"
    assert render({"month_bill_saving_eur_reason": "no sealed day"}) == "no sealed day"


def test_net_return_explanation() -> None:
    assert (
        "bill saving minus wear cost"
        in gen._six_figures_card(ENTITY, _t("en"))["content"]
    )
    assert "min slijtagekosten" in gen._six_figures_card(ENTITY, _t("nl"))["content"]


def test_dutch_and_english_titles_exist_for_new_keys() -> None:
    keys = [k for k in titles.TITLES["en"] if k.startswith(("six_", "card_six"))]
    assert "six_period_lifetime" in keys and "six_battery_loss_eur" in keys
    for key in keys:
        assert titles.TITLES["nl"][key], key


def _cell(lang: str, today: bool = False) -> str:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    row = next(ln for ln in content.splitlines() if "net_return_eur" in ln)
    return row.split(" | ")[1 if today else 3]


def _render_cell(cell: str, attrs: dict) -> str:
    from jinja2 import Environment

    return Environment().from_string(cell).render(state_attr=lambda _e, n: attrs.get(n))


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (14.80478666695615, "€ 14,80"),
        (0.166752, "€ 0,17"),
        (0, "€ 0,00"),
        (-3.456, "-€ 3,46"),
        (-0.001, "€ 0,00"),
        (1234.5, "€ 1.234,50"),
        (-1234567.891, "-€ 1.234.567,89"),
    ],
)
def test_dutch_card_formats_euros(value: float, text: str) -> None:
    assert _render_cell(_cell("nl"), {"month_net_return_eur": value}) == text


@pytest.mark.parametrize(
    ("value", "text"),
    [(1234.5, "€ 1,234.50"), (14.80478666695615, "€ 14.80"), (-3.456, "-€ 3.46")],
)
def test_english_card_formats_euros(value: float, text: str) -> None:
    assert _render_cell(_cell("en"), {"month_net_return_eur": value}) == text


def test_today_value_carries_short_marker() -> None:
    attrs = {"today_net_return_eur": 2.444065}
    assert _render_cell(_cell("nl", True), attrs) == "€ 2,44 (voorlopig)"
    assert _render_cell(_cell("en", True), attrs) == "€ 2.44 (provisional)"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_non_numbers_render_as_before(lang: str) -> None:
    cell = _cell(lang)
    assert _render_cell(cell, {"month_net_return_eur_reason": "no day"}) == "no day"
    assert _render_cell(cell, {}) == "-"
    assert _render_cell(cell, {"month_net_return_eur": True}) == "True"


@pytest.mark.parametrize(
    ("lang", "value", "text"),
    [
        ("nl", 1234.5, "€ 1.234,50"),
        ("en", 1234.5, "€ 1,234.50"),
        ("nl", "x", "x"),
        ("nl", False, "False"),
    ],
)
def test_money_expr_direct_render(lang: str, value: object, text: str) -> None:
    from jinja2 import Environment

    expr = gen._money_expr("x", lang)
    assert Environment().from_string("{{ " + expr + " }}").render(x=value) == text
