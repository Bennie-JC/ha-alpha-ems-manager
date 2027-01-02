"""The finance card shows all periods, realised and theoretical separated."""

from __future__ import annotations

import re

import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles

DASH = "\u2013"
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
    head = f"\n\n**{_t(lang)('six_section_theoretical')}**\n"
    realised, theoretical = content.split(head)
    return realised, head.lstrip("\n") + theoretical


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
            assert f"state_attr('{ENTITY}', '{scope}_{figure}_reason_code')" in content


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
    # One table per period and section (today has two columns, the other
    # periods a third days column), no shared total row.
    for section in (realised, theoretical):
        rows = [ln for ln in section.splitlines() if ln.startswith("|")]
        figures = REALISED if section is realised else THEORETICAL
        assert len(rows) == len(SCOPES) * (2 + len(figures))
        for row in rows:
            # Template filters ("| string") sit inside {{ }}; drop them first.
            plain = re.sub(r"\{[{%].*?[}%]\}", "", row)
            assert plain.count("|") in (3, 4)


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
    rows = [ln for ln in content.splitlines() if "net_return_eur" in ln]
    # Rows are in period order: today first, then yesterday, month, ...
    return rows[0 if today else 2].split(" | ")[1].removesuffix(" |")


def _render_cell(cell: str, attrs: dict) -> str:
    from jinja2 import Environment

    return Environment().from_string(cell).render(state_attr=lambda _e, n: attrs.get(n))


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (14.80478666695615, "€\u00a014,80"),
        (0.166752, "€\u00a00,17"),
        (0, "€\u00a00,00"),
        (-3.456, "\u2212€\u00a03,46"),
        (-0.001, "€\u00a00,00"),
        (1234.5, "€\u00a01.234,50"),
        (-1234567.891, "\u2212€\u00a01.234.567,89"),
    ],
)
def test_dutch_card_formats_euros(value: float, text: str) -> None:
    assert _render_cell(_cell("nl"), {"month_net_return_eur": value}) == text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (1234.5, "€\u00a01,234.50"),
        (14.80478666695615, "€\u00a014.80"),
        (-3.456, "\u2212€\u00a03.46"),
    ],
)
def test_english_card_formats_euros(value: float, text: str) -> None:
    assert _render_cell(_cell("en"), {"month_net_return_eur": value}) == text


def test_today_value_carries_short_marker() -> None:
    attrs = {"today_net_return_eur": 2.444065}
    assert _render_cell(_cell("nl", True), attrs) == "€\u00a02,44 (voorlopig)"
    assert _render_cell(_cell("en", True), attrs) == "€\u00a02.44 (provisional)"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_non_numbers_render_as_before(lang: str) -> None:
    cell = _cell(lang)
    assert _render_cell(cell, {"month_net_return_eur_reason": "no day"}) == DASH
    assert _render_cell(cell, {}) == DASH
    assert _render_cell(cell, {"month_net_return_eur": True}) == "True"


@pytest.mark.parametrize(
    ("lang", "value", "text"),
    [
        ("nl", 1234.5, "€\u00a01.234,50"),
        ("en", 1234.5, "€\u00a01,234.50"),
        ("nl", "x", "x"),
        ("nl", False, "False"),
    ],
)
def test_money_expr_direct_render(lang: str, value: object, text: str) -> None:
    from jinja2 import Environment

    expr = gen._money_expr("x", lang, nbsp=True)
    assert Environment().from_string("{{ " + expr + " }}").render(x=value) == text


def test_money_expr_default_keeps_the_plain_space() -> None:
    from jinja2 import Environment

    expr = gen._money_expr("x", "nl")
    assert Environment().from_string("{{ " + expr + " }}").render(x=1.5) == "€ 1,50"


# --- compact table and legend -------------------------------------------------


def _render_section(lang: str, index: int, attrs: dict) -> str:
    from jinja2 import Environment

    text = _sections(lang)[index]
    return Environment().from_string(text).render(state_attr=lambda _e, n: attrs.get(n))


def _table_rows(rendered: str) -> list[str]:
    return [ln for ln in rendered.splitlines() if ln.startswith("|")]


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def test_today_missing_is_dash_and_legend_has_dutch_sentence() -> None:
    attrs = {f"today_{f}_reason_code": "not_sealed_yet" for f in REALISED}
    out = _render_section("nl", 0, attrs)
    row = next(r for r in _table_rows(out) if r.startswith("| Nettorendement"))
    assert _cells(row)[1] == DASH
    assert "_Vandaag: nog niet afgesloten, geen waarde geraden_" in out
    assert out.count("geen waarde geraden") == 1  # many cells, one line
    assert "nog niet afgesloten" in titles.TITLES["nl"]["six_reason_not_sealed_yet"]


def test_missing_input_legend_uses_dutch_label() -> None:
    attrs = {"month_net_return_eur_reason_code": "missing_input:feed_in_revenue_eur"}
    out = _render_section("nl", 0, attrs)
    label = titles.TITLES["nl"]["six_feed_in_revenue_eur"]
    assert f"_Ontbrekende invoer: {label}_" in out
    assert "issing input" not in out
    alias = {"month_net_return_eur_reason_code": "missing_input:export_revenue_eur"}
    assert f"_Ontbrekende invoer: {label}_" in _render_section("nl", 0, alias)
    unknown = {"month_net_return_eur_reason_code": "missing_input:zzz"}
    assert "_Ontbrekende invoer: zzz_" in _render_section("nl", 0, unknown)


def test_legend_only_for_codes_in_this_table() -> None:
    attrs = {"month_solar_benefit_eur_reason_code": "no_sealed_day"}
    realised = _render_section("nl", 0, attrs)
    theoretical = _render_section("nl", 1, attrs)
    assert "Geen afgesloten dag" not in realised
    assert theoretical.count("Geen afgesloten dag in deze periode") == 1
    assert "Reden onbekend" not in theoretical
    attrs.update({"year_ems_extra_eur_reason_code": "no_sealed_day"})
    assert _render_section("nl", 1, attrs).count("Geen afgesloten dag") == 1
    attrs["year_ems_extra_eur_reason_code"] = "no_value"
    two = _render_section("nl", 1, attrs)
    assert "Geen waarde beschikbaar" in two and "Geen afgesloten dag" in two


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_tables_have_two_columns_for_today_and_three_otherwise(lang: str) -> None:
    attrs = {
        "today_net_return_eur": 1234.5,
        "month_net_return_eur": -1.0,
        "last_month_regime": "netting_2026",
        "last_year_regime": "post_netting_2027",
        "lifetime_regime": "netting_2026",
        "lifetime_first_day": "2026-12-15",
    }
    for index in (0, 1):
        rows = _table_rows(_render_section(lang, index, attrs))
        # Per period: header row, separator row and one row per figure.
        assert len(rows) >= len(gen._SIX_FIGURE_SCOPES) * 3
        # Today is the first table (header, separator, its figures): no days column.
        today_rows = 2 + len((REALISED, THEORETICAL)[index])
        for number, row in enumerate(rows):
            assert len(_cells(row)) == (2 if number < today_rows else 3), row
        # Also the raw template: no row has a fourth column outside Jinja tags.
        for row in _table_rows(_sections(lang)[index]):
            assert re.sub(r"\{[{%].*?[}%]\}", "", row).count("|") in (3, 4), row


def test_no_nl_cell_is_longer_than_22_characters() -> None:
    big = {f"{s}_{f}": 1234.5 for s in SCOPES for f in REALISED + THEORETICAL}
    for index in (0, 1):
        rows = _table_rows(_render_section("nl", index, big))
        assert "€\u00a01.234,50 (voorlopig)" in rows[2]
        for row in rows[2:]:
            for cell in _cells(row)[1:]:
                assert len(cell) <= 22, cell
        for cell in _cells(rows[0])[1:]:
            assert len(cell) <= 12, cell


def test_attribute_reason_texts_and_codes_are_unchanged() -> None:
    from custom_components.alpha_ems_manager import sensor_provider as sp

    assert sp.SIX_FIGURE_TODAY_REASON == (
        "today is not sealed yet: finance rows hold sealed days only, "
        "no value is guessed"
    )


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_table_has_real_headers_and_a_right_aligned_amount(lang: str) -> None:
    t = _t(lang)
    for index in (0, 1):
        rows = _table_rows(_sections(lang)[index])
        assert "| | |" not in rows
        heads = [r for r in rows if t("six_col_figure") in r]
        seps = [r for r in rows if r.startswith("|---")]
        assert len(heads) == len(seps) == len(SCOPES)
        for head, sep in zip(heads, seps, strict=True):
            cells = _cells(head)
            assert all(cells), head
            assert cells[:2] == [t("six_col_figure"), t("six_col_amount")]
            assert _cells(sep)[1] == "---:"
            assert len(cells) == len(_cells(sep))
        assert sum(t("six_col_days") in h for h in heads) == len(SCOPES) - 1


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_rendered_amounts_never_hold_a_plain_space_after_the_euro(lang: str) -> None:
    attrs = {
        f"{s}_{f}": 1234.5 - 2000 * (f == "wear_cost_eur")
        for s in SCOPES
        for f in REALISED + THEORETICAL
    }
    attrs["month_net_return_eur_days_used"] = 17
    attrs["month_days_total"] = 131
    for index in (0, 1):
        out = _render_section(lang, index, attrs)
        assert "€\u00a0" in out
        assert "€ " not in out


def test_days_note_sits_in_its_own_column_only_when_partial() -> None:
    attrs = {"month_net_return_eur": 20.7, "month_days_total": 131}
    attrs["month_net_return_eur_days_used"] = 17
    rows = [
        r
        for r in _table_rows(_render_section("nl", 0, attrs))
        if r.startswith("| Nettorendement")
    ]
    # Tables in order: today, yesterday, month.
    assert _cells(rows[2]) == ["Nettorendement", "€\u00a020,70", "17 van 131 dagen"]
    assert _cells(rows[1])[2] == ""
    attrs["month_net_return_eur_days_used"] = 131
    full = [
        r
        for r in _table_rows(_render_section("nl", 0, attrs))
        if r.startswith("| Nettorendement")
    ]
    assert _cells(full[2])[2] == ""


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_realised_section_names_the_definition_of_the_today_figure(lang: str) -> None:
    realised, theoretical = _sections(lang)
    text = _t(lang)("six_today_definition")
    assert text and f"_{text}_" in realised
    assert text not in theoretical
