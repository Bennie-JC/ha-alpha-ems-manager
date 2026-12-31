"""Six-figure sensor: days used per figure, days total and first data day."""

from __future__ import annotations

import json

from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
    flat_six_figures,
)

REG = "post_netting_2027"


def _block(days: int, used: dict[str, int | None]) -> dict:
    block: dict = {"days": days}
    for name in SIX_FIGURE_NAMES:
        n = used.get(name, days)
        block[name] = (
            {"value": 1.0, "days_used": n}
            if n
            else {"value": None, "reason": "no value", "days_used": 0}
        )
    return block


def _six(first: str | None = "2026-12-15") -> dict:
    six: dict = {}
    for scope in SIX_FIGURE_SCOPES:
        if scope == "lifetime" and first is None:
            six[scope] = {"reason": "no sealed day yet"}
            continue
        used = {"feed_in_revenue_eur": 1, "solar_benefit_eur": 1}
        six[scope] = {
            "from": first,
            "by_regime": {REG: _block(15, used)},
        }
    return six


def test_days_used_and_total_for_month() -> None:
    attrs = flat_six_figures(_six())
    assert attrs["month_feed_in_revenue_eur_days_used"] == 1
    assert attrs["month_days_total"] == 15
    assert attrs["month_net_return_eur_days_used"] == 15


def test_every_figure_of_every_scope_has_days_used() -> None:
    attrs = flat_six_figures({})
    for scope in SIX_FIGURE_SCOPES:
        assert attrs[f"{scope}_days_total"] is None
        for name in SIX_FIGURE_NAMES:
            assert f"{scope}_{name}_days_used" in attrs
            assert attrs[f"{scope}_{name}_days_used"] is None
            assert attrs[f"{scope}_{name}_reason"]


def test_lifetime_first_day_is_first_data_day() -> None:
    attrs = flat_six_figures(_six("2026-12-15"))
    assert attrs["lifetime_first_day"] == "2026-12-15"
    assert "lifetime_first_day_reason" not in attrs


def test_lifetime_first_day_none_with_reason_when_empty() -> None:
    attrs = flat_six_figures(_six(None))
    assert attrs["lifetime_first_day"] is None
    assert attrs["lifetime_first_day_reason"] == "no sealed day yet"


def test_published_size_within_recorder_limit() -> None:
    attrs = {k: v for k, v in flat_six_figures(_six()).items() if k != "cells"}
    new = {
        k: v
        for k, v in attrs.items()
        if k.endswith(("_days_used", "_days_total")) or k == "lifetime_first_day"
    }
    assert len(new) == len(SIX_FIGURE_NAMES) * len(SIX_FIGURE_SCOPES) + 8
    assert len(json.dumps(attrs)) < 16000
