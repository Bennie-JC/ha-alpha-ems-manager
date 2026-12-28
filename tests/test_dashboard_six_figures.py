"""The finance view shows the six separated figures (day / month / year)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles

ENTITY = "sensor.net_return_after_wear"


def _t(lang: str):
    return lambda key: titles.TITLES[lang][key]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_card_has_six_rows_with_three_values(lang: str) -> None:
    card = gen._six_figures_card(ENTITY, _t(lang))
    content = card["content"]
    for figure in gen._SIX_FIGURE_NAMES:
        for scope in ("day", "month", "year"):
            assert f"state_attr('{ENTITY}', '{scope}_{figure}')" in content
            assert f"state_attr('{ENTITY}', '{scope}_{figure}_reason')" in content
    assert content.count("}} / {% set") == 12  # two separators per row, six rows


def test_net_return_explanation() -> None:
    assert (
        "bill saving minus wear cost"
        in gen._six_figures_card(ENTITY, _t("en"))["content"]
    )
    assert "min slijtagekosten" in gen._six_figures_card(ENTITY, _t("nl"))["content"]
