"""Six-figure cells keep the 2026 values (regime in the period line) after 1 January.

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


SCOPE_ORDER = (
    "today",
    "yesterday",
    "month",
    "last_month",
    "year",
    "last_year",
    "lifetime",
)


def _blocks(lang: str, attrs: dict) -> dict[str, tuple[str, dict[str, str]]]:
    """Realised section per period: the period line and ``{figure label: cell}``."""
    content = gen._six_figures_card(ENTITY, _t(lang))["content"]
    out = _render(content, attrs)
    realised = out.split(f"**{titles.TITLES[lang]['six_section_theoretical']}**")[0]
    section = f"**{titles.TITLES[lang]['six_section_realised']}**"
    blocks: dict[str, tuple[str, dict[str, str]]] = {}
    scope = ""
    scope_iter = iter(SCOPE_ORDER)
    for line in realised.splitlines():
        if line.startswith("**") and line.endswith("**") and line != section:
            scope = next(scope_iter)
            blocks[scope] = (line.strip("*"), {})
        elif line.startswith("|") and not line.startswith("|---"):
            label, amount, *days = (c.strip() for c in line.strip("|").split("|"))
            if label == titles.TITLES[lang]["six_col_figure"]:
                continue  # the header row
            # The cell is the amount plus its days note (own column), if any.
            blocks[scope][1][label] = amount + (
                f" ({days[0]})" if days[0:1] != [""] and days else ""
            )
    return blocks


def _row(lang: str, figure: str, attrs: dict) -> list[str]:
    label = titles.TITLES[lang][f"six_{figure}"]
    blocks = _blocks(lang, attrs)
    return [blocks[scope][1][label] for scope in SCOPE_ORDER]


def _heads(lang: str, attrs: dict) -> dict[str, str]:
    return {scope: head for scope, (head, _c) in _blocks(lang, attrs).items()}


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
            # the lifetime sum: 2026 (100.0) + 2027 (2.0)
            lifetime_net_return_eur=102.0,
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
    a = _attrs("2-1")
    cols = _cols(_row(lang, "net_return_eur", a))
    heads = _heads(lang, a)
    marker = titles.TITLES[lang]["six_regime_netting_2026"]
    assert cols["last_year"] != DASH and "100" in cols["last_year"]
    assert "(" not in cols["last_year"]
    assert heads["last_year"].endswith(f"({marker})")
    assert heads["last_month"].endswith(f"({marker})")


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac2_lifetime_shows_the_published_sum(lang: str) -> None:
    a = _attrs("2-1")
    cols = _cols(_row(lang, "net_return_eur", a))
    marker = titles.TITLES[lang]["six_regime_post_netting_2027"]
    assert re.search(r"102[.,]00", cols["lifetime"])
    assert f"({marker})" in _heads(lang, a)["lifetime"]
    assert "(" not in cols["lifetime"]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_regime_name_appears_once_per_period_line(lang: str) -> None:
    a = _attrs("2-1")
    out = _render(gen._six_figures_card(ENTITY, _t(lang))["content"], a)
    for rid in ("netting_2026", "post_netting_2027"):
        name = titles.TITLES[lang][f"six_regime_{rid}"]
        lines = [ln for ln in out.splitlines() if name in ln]
        # Only period lines (bold, no table cell) carry a regime name.
        assert lines and all(
            ln.startswith("**") and ln.endswith("**") for ln in lines
        ), lines
    heads = _heads(lang, a)
    for scope in ("today", "yesterday", "month", "year"):
        assert "(" not in heads[scope]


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
            assert "(" not in cols[scope]
            assert _heads(lang, a)[scope].endswith(")")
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
    assert _heads("en", a)["last_year"].endswith("(future_regime)")
    a["last_year_regime"] = None
    assert not _heads("en", a)["last_year"].endswith(")")


def test_today_and_current_periods_carry_no_regime_marker() -> None:
    a = _attrs("31-12")
    cols = _cols(_row("en", "net_return_eur", a))
    assert "(" not in cols["month"] and "(" not in cols["year"]
    heads = _heads("en", a)
    assert "(" not in heads["month"] and "(" not in heads["year"]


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
    assert cols["lifetime"].count("(") == 1  # the day set only
    assert "days" not in cols["year"] and "dagen" not in cols["year"]


@pytest.mark.parametrize(("lang", "text"), [("nl", "31 dagen"), ("en", "31 days")])
def test_full_coverage_cell_shows_day_count(lang: str, text: str) -> None:
    cols = _cols(_row(lang, "net_return_eur", _days_attrs(31, 31)))
    for scope in ("month", "last_month", "lifetime"):
        assert f"({text})" in cols[scope]
        assert " of " not in cols[scope] and " van " not in cols[scope]


def test_unknown_coverage_has_no_marker() -> None:
    cols = _cols(_row("en", "net_return_eur", _days_attrs(None, 15)))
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
    title = titles.TITLES[lang]["six_period_lifetime"]
    a = {"lifetime_first_day": "2026-12-15"}
    assert _heads(lang, a)["lifetime"].startswith(f"{title} (15-12-2026)")
    assert not _heads(lang, {})["lifetime"].startswith(f"{title} (")
