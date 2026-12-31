"""Six-figure cells keep the 2026 values (with a regime marker) after 1 January.

A small local Jinja helper renders the generated cells over synthetic sensor
attributes shaped like ``flat_six_figures`` output for 31-12, 1-1 and 2-1.
"""

from __future__ import annotations

import re

import jinja2
import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles

ENTITY = "sensor.net_return_after_wear"
DASH = "\u2013"
REGIME_SCOPES = ("last_month", "last_year", "lifetime")


def _t(lang: str):
    return lambda key: titles.TITLES[lang][key]


def _render(content: str, attrs: dict) -> str:
    env = jinja2.Environment()
    return env.from_string(content).render(state_attr=lambda _e, name: attrs.get(name))


def _row(lang: str, figure: str, attrs: dict) -> list[str]:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    out = _render(content, attrs)
    label = titles.TITLES[lang][f"six_{figure}"]
    line = next(x for x in out.splitlines() if x.startswith(f"| {label} |"))
    return [c.strip() for c in line.strip("|").split("|")][1:]


def _attrs(day: str) -> dict:
    """Synthetic attributes per date: scope values and ``<scope>_regime``."""
    a: dict = {}
    for scope in (
        "today",
        "yesterday",
        "month",
        "last_month",
        "year",
        "last_year",
        "lifetime",
    ):
        a[f"{scope}_net_return_eur"] = None
        a[f"{scope}_regime"] = None
    if day == "31-12":
        a.update(
            month_net_return_eur=10.0,
            month_regime="netting_2026",
            year_net_return_eur=100.0,
            year_regime="netting_2026",
            last_month_net_return_eur=9.0,
            last_month_regime="netting_2026",
            lifetime_net_return_eur=100.0,
            lifetime_regime="netting_2026",
        )
    elif day == "1-1":
        # new year holds no sealed day yet; 2026 sits in last_year / lifetime
        a.update(
            last_month_net_return_eur=10.0,
            last_month_regime="netting_2026",
            last_year_net_return_eur=100.0,
            last_year_regime="netting_2026",
            lifetime_net_return_eur=100.0,
            lifetime_regime="netting_2026",
        )
    else:
        a.update(
            month_net_return_eur=2.0,
            month_regime="post_netting_2027",
            year_net_return_eur=2.0,
            year_regime="post_netting_2027",
            last_month_net_return_eur=10.0,
            last_month_regime="netting_2026",
            last_year_net_return_eur=100.0,
            last_year_regime="netting_2026",
            # latest regime only, never 2026 + 2027
            lifetime_net_return_eur=2.0,
            lifetime_regime="post_netting_2027",
        )
    return a


def _cols(row: list[str]) -> dict[str, str]:
    names = (
        "today",
        "yesterday",
        "month",
        "last_month",
        "year",
        "last_year",
        "lifetime",
    )
    return dict(zip(names, row, strict=True))


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac1_last_year_shows_2026_amount_on_2_jan(lang: str) -> None:
    cols = _cols(_row(lang, "net_return_eur", _attrs("2-1")))
    marker = titles.TITLES[lang]["six_regime_netting_2026"]
    assert cols["last_year"] != DASH
    assert "100" in cols["last_year"] and f"({marker})" in cols["last_year"]
    assert cols["last_month"].endswith(f"({marker})")


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac2_lifetime_shows_latest_regime_not_a_sum(lang: str) -> None:
    cols = _cols(_row(lang, "net_return_eur", _attrs("2-1")))
    marker = titles.TITLES[lang]["six_regime_post_netting_2027"]
    assert re.search(r"2[.,]00", cols["lifetime"])
    assert "102" not in cols["lifetime"]
    assert cols["lifetime"].endswith(f"({marker})")


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac2_legend_states_regimes_are_not_summed(lang: str) -> None:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    assert titles.TITLES[lang]["six_regime_note"] in content
    assert titles.TITLES[lang]["six_regime_note"] in _render(content, {})


@pytest.mark.parametrize("day", ["31-12", "1-1", "2-1"])
@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac3_cells_over_the_year_boundary(lang: str, day: str) -> None:
    a = _attrs(day)
    cols = _cols(_row(lang, "net_return_eur", a))
    for scope in REGIME_SCOPES:
        value = a[f"{scope}_net_return_eur"]
        if value is None:
            assert cols[scope] == DASH
        else:
            assert cols[scope] != DASH
            assert cols[scope].endswith(")")
    if day != "2-1":
        # 2026 is never lost: lifetime keeps 2026 until a 2027 day is sealed
        assert "100" in cols["lifetime"]
    if day == "1-1":
        assert "100" in cols["last_year"]
        assert cols["year"] == DASH and cols["month"] == DASH


def test_cell_without_value_keeps_dash_and_reason_in_legend() -> None:
    a = _attrs("1-1")
    a["lifetime_net_return_eur"] = None
    a["lifetime_net_return_eur_reason_code"] = "no_sealed_day"
    content = gen._six_figures_card(ENTITY, _t("en"))["content"]
    out = _render(content, a)
    cols = _cols(_row("en", "net_return_eur", a))
    assert cols["lifetime"] == DASH
    assert titles.TITLES["en"]["six_reason_no_sealed_day"] in out


def test_unknown_regime_id_is_shown_raw_and_no_regime_adds_no_marker() -> None:
    a = _attrs("1-1")
    a["last_year_regime"] = "future_regime"
    assert _cols(_row("en", "net_return_eur", a))["last_year"].endswith(
        "(future_regime)"
    )
    a["last_year_regime"] = None
    assert not _cols(_row("en", "net_return_eur", a))["last_year"].endswith(")")


def test_today_and_current_periods_carry_no_regime_marker() -> None:
    cols = _cols(_row("en", "net_return_eur", _attrs("31-12")))
    assert "(" not in cols["month"] and "(" not in cols["year"]


def _days_attrs(used: int, total: int) -> dict:
    a = _attrs("2-1")
    for scope in ("month", "last_month", "lifetime"):
        a[f"{scope}_net_return_eur_days_used"] = used
        a[f"{scope}_days_total"] = total
    return a


@pytest.mark.parametrize(
    ("lang", "text"), [("nl", "1 van 15 dagen"), ("en", "1 of 15 days")]
)
def test_partial_coverage_cell_shows_day_set(lang: str, text: str) -> None:
    cols = _cols(_row(lang, "net_return_eur", _days_attrs(1, 15)))
    for scope in ("month", "last_month", "lifetime"):
        assert f"({text})" in cols[scope]
    assert cols["lifetime"].count("(") == 2  # regime marker and day set
    assert "days" not in cols["year"] and "dagen" not in cols["year"]


@pytest.mark.parametrize("used", [15, None])
def test_full_or_unknown_coverage_has_no_marker(used) -> None:
    cols = _cols(_row("en", "net_return_eur", _days_attrs(used, 15)))
    assert " of " not in cols["month"] and " days" not in cols["month"]
    assert "(" not in cols["month"]


def test_today_cell_never_gets_day_set() -> None:
    a = _days_attrs(1, 15)
    a["today_net_return_eur"] = 1.0
    a["today_net_return_eur_days_used"] = 1
    a["today_days_total"] = 15
    assert "days" not in _cols(_row("en", "net_return_eur", a))["today"]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_lifetime_header_names_first_data_day(lang: str) -> None:
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    title = titles.TITLES[lang]["six_period_lifetime"]
    out = _render(content, {"lifetime_first_day": "2026-12-15"})
    head = next(x for x in out.splitlines() if title in x and "---" not in x)
    assert f"{title} (15-12-2026)" in head
    out = _render(content, {})
    assert f"{title} |" in out and f"{title} (" not in out
