"""Six figures: flat sensor attributes and the diagnostics block agree."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
    six_figures_attributes,
)
from tests.test_diagnostics import _FINANCE_ROWS, _FakeFinanceStore


@pytest.fixture(autouse=True)
def _fixed_local_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the local date to the newest fixture row (fixed clock)."""
    monkeypatch.setattr(
        dt_util, "now", lambda tzinfo=None: datetime(2027, 1, 5, 12, 0, tzinfo=tzinfo)
    )


def _coord(rows):
    return SimpleNamespace(finance_day_store=_FakeFinanceStore(rows))


def test_attributes_equal_diagnostics_for_newest_regime() -> None:
    coord = _coord(_FINANCE_ROWS)
    attrs = six_figures_attributes(coord)
    block = _finance_days_block(coord)["six_figures"]
    regime = attrs["six_figures_regime"]
    assert regime in block["day"]["by_regime"]
    for scope in SIX_FIGURE_SCOPES:
        # each scope fills its unprefixed keys from its own regime
        scope_regime = attrs[f"{scope}_regime"]
        assert scope_regime in (None, *block[scope].get("by_regime", {}))
        cell = block[scope].get("by_regime", {}).get(scope_regime)
        if scope == "lifetime" and cell is not None:
            # lifetime sums every regime of the scope
            regs = block[scope]["by_regime"].values()
            for name in SIX_FIGURE_NAMES:
                vals = [r[name]["value"] for r in regs]
                if None in vals:
                    assert attrs[f"lifetime_{name}"] is None
                else:
                    assert attrs[f"lifetime_{name}"] == pytest.approx(sum(vals))
            continue
        if cell is None:
            assert "value" not in block[scope] or block[scope]["reason"]
            for name in SIX_FIGURE_NAMES:
                assert attrs[f"{scope}_{name}"] is None
                assert attrs[f"{scope}_{name}_reason"]
            continue
        for name in SIX_FIGURE_NAMES:
            assert attrs[f"{scope}_{name}"] == cell[name]["value"]
    base = {
        f"{s}_{n}"
        for s in (*SIX_FIGURE_SCOPES, "today")
        for n in SIX_FIGURE_NAMES
        if f"{s}_{n}" in attrs
    }
    assert len(base) == len(SIX_FIGURE_NAMES) * (len(SIX_FIGURE_SCOPES) + 1)


def test_none_figure_has_reason_and_no_nested_values() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    # the fixture rows carry no no-solar reference cost
    assert attrs["day_solar_benefit_eur"] is None
    assert attrs["day_solar_benefit_eur_reason"]
    for row in attrs["cells"]:
        assert not any(isinstance(v, (dict, list, tuple)) for v in row.values()), row
    for key, value in attrs.items():
        if key == "cells":
            continue
        assert not isinstance(value, (dict, list, tuple)) or key.endswith("_regimes"), (
            key
        )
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


def test_new_scopes_flat_attributes_exist_with_reasons() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    for scope in ("yesterday", "last_month", "last_year", "lifetime", "today"):
        for name in SIX_FIGURE_NAMES:
            assert f"{scope}_{name}" in attrs
            if attrs[f"{scope}_{name}"] is None:
                assert attrs[f"{scope}_{name}_reason"]
    # no reliable running-day input here: empty with a reason, never a guess
    for name in SIX_FIGURE_NAMES:
        assert attrs[f"today_{name}"] is None
        assert "not sealed yet" in attrs[f"today_{name}_reason"]
    assert "today_kind" not in attrs
    # after the first 2027 day, 2026 stays visible through the per-regime keys
    for scope in ("last_year", "lifetime"):
        assert "netting_2026" in attrs[f"{scope}_regimes"]
        assert any(
            attrs[f"{scope}_netting_2026_{n}"] is not None for n in SIX_FIGURE_NAMES
        ), scope
        for n in SIX_FIGURE_NAMES:
            assert f"{scope}_netting_2026_{n}" in attrs
            assert "current regime" not in str(
                attrs.get(f"{scope}_netting_2026_{n}_reason", "")
            )


def test_period_spanning_regimes_keeps_them_apart() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    regs = attrs["lifetime_regimes"]
    assert regs == sorted(regs)
    assert {"netting_2026", "post_netting_2027"} <= set(regs)
    for reg in regs:
        for n in SIX_FIGURE_NAMES:
            assert f"lifetime_{reg}_{n}" in attrs
    # no cross-regime total is published
    assert not [k for k in attrs if k.startswith("lifetime_all_")]


def test_existing_day_month_year_keys_unchanged() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    for scope in ("day", "month", "year"):
        for name in SIX_FIGURE_NAMES:
            assert f"{scope}_{name}" in attrs


def test_attributes_follow_local_date_not_newest_sealed_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On local 2027-01-06 the newest sealed day is 2027-01-05: yesterday."""
    monkeypatch.setattr(
        dt_util, "now", lambda tzinfo=None: datetime(2027, 1, 6, 0, 30, tzinfo=tzinfo)
    )
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    assert attrs["six_figures_regime"] is not None
    for name in SIX_FIGURE_NAMES:
        assert attrs[f"day_{name}"] is None
        assert attrs[f"day_{name}_reason"]
    assert (
        attrs["yesterday_net_return_eur"] is not None
        or attrs["yesterday_net_return_eur_reason"] != "no sealed day yesterday"
    )


def test_cells_attribute_published() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    assert isinstance(attrs["cells"], list)
    assert attrs["cells"]
    assert {r["scope"] for r in attrs["cells"]} == {*SIX_FIGURE_SCOPES, "today"}


def test_flat_attributes_unchanged_by_cells() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        decode_row,
    )
    from custom_components.alpha_ems_manager.ems.insight.six_figures import (
        six_figures,
    )
    from custom_components.alpha_ems_manager.ems_runtime.missed import regime_of
    from custom_components.alpha_ems_manager.sensor_provider import flat_six_figures

    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    decoded = [d for d in map(decode_row, _FINANCE_ROWS) if d is not None]
    six = six_figures(decoded, regime_of, today=datetime(2027, 1, 5).date())
    flat = flat_six_figures(six)
    assert {k: v for k, v in attrs.items() if k != "cells"} == {
        k: v for k, v in flat.items() if k != "cells"
    }
    for row in attrs["cells"]:
        if row["scope"] != "today" and row["value"] is not None:
            assert row["value"] == attrs[f"{row['scope']}_{row['figure']}"]


def test_cells_size_bounded() -> None:
    import json

    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    # one row per scope and figure, plus the running day (today)
    assert len(attrs["cells"]) <= (len(SIX_FIGURE_SCOPES) + 1) * len(SIX_FIGURE_NAMES)
    assert len(json.dumps(attrs["cells"])) <= 16000


def _live_coord(rows, **insight_over):
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    insight = {
        "net_today": NetReturn(1.0, 2.0, -0.5, 0.3, 2.5),
        "net_today_reset": datetime(
            2027, 1, 5, 12, 0, tzinfo=dt_util.get_default_time_zone()
        ),
        "incomplete_minutes_today": 7,
        **insight_over,
    }
    return SimpleNamespace(
        finance_day_store=_FakeFinanceStore(rows),
        insight=SimpleNamespace(**insight),
        ems_shadow=SimpleNamespace(net_return=SimpleNamespace(no_soc_source=False)),
    )


def test_provisional_today_published_flat() -> None:
    attrs = six_figures_attributes(_live_coord(_FINANCE_ROWS))
    assert attrs["six_figures_regime"] == "post_netting_2027"
    assert attrs["today_bill_saving_eur"] == pytest.approx(3.0)
    assert "today_bill_saving_eur_reason" not in attrs
    assert attrs["today_kind"] == "provisional"
    assert attrs["today_incomplete_minutes"] == 7
    assert attrs["today_solar_benefit_eur"] is None
    assert attrs["today_solar_benefit_eur_reason"]


def test_provisional_today_not_in_periods() -> None:
    plain = six_figures_attributes(_coord(_FINANCE_ROWS))
    live = six_figures_attributes(_live_coord(_FINANCE_ROWS))
    assert live["today_bill_saving_eur"] is not None
    skip = ("today_", "cells")
    assert {k: v for k, v in plain.items() if not k.startswith(skip)} == {
        k: v for k, v in live.items() if not k.startswith(skip)
    }
    assert [r for r in plain["cells"] if r["scope"] != "today"] == [
        r for r in live["cells"] if r["scope"] != "today"
    ]


def test_provisional_today_uses_its_own_regime(monkeypatch) -> None:
    only_2026 = [r for r in _FINANCE_ROWS if r["date"].startswith("2026")]
    attrs = six_figures_attributes(_live_coord(only_2026))
    # sealed periods are 2026, the running day is 2027: still published
    assert attrs["six_figures_regime"] == "netting_2026"
    assert attrs["today_bill_saving_eur"] == pytest.approx(3.0)
    assert attrs["today_kind"] == "provisional"
    assert attrs["today_regime"] == "post_netting_2027"
    today_cells = {r["figure"]: r for r in attrs["cells"] if r["scope"] == "today"}
    assert today_cells["bill_saving_eur"]["kind"] == "provisional"
    assert today_cells["solar_benefit_eur"]["reason_code"] == "not_sealed_yet"
    # the same figure of the sealed scopes is not touched by today
    assert attrs["yesterday_regime"] in (None, "netting_2026")

    # an unreliable running day (no SoC source) is still a dash with its reason
    none = six_figures_attributes(_live_coord(only_2026, net_today=None))
    assert none["today_bill_saving_eur"] is None
    assert none["today_bill_saving_eur_reason_code"] == "not_sealed_yet"
    assert "today_kind" not in none

    monkeypatch.setattr(
        dt_util, "now", lambda tzinfo=None: datetime(2026, 12, 3, 12, 0, tzinfo=tzinfo)
    )
    coord = _live_coord(
        only_2026,
        net_today_reset=datetime(
            2026, 12, 3, 12, 0, tzinfo=dt_util.get_default_time_zone()
        ),
    )
    attrs = six_figures_attributes(coord)
    assert attrs["today_bill_saving_eur"] == pytest.approx(3.0)


def test_provisional_today_reads_only() -> None:
    class _Boom:
        def __getattr__(self, name):
            raise AssertionError(f"unexpected write or call: {name}")

    class _Store(_FakeFinanceStore):
        put_row = async_save = _Boom().__getattr__

    coord = _live_coord(_FINANCE_ROWS)
    coord.finance_day_store = _Store(_FINANCE_ROWS)
    coord.hass = SimpleNamespace(services=_Boom())
    attrs = six_figures_attributes(coord)
    assert attrs["today_kind"] == "provisional"


def _code_ok(code: str) -> bool:
    from custom_components.alpha_ems_manager.ems.insight.finance_cells import (
        FINANCE_CELL_REASON_CODES,
    )

    return code in FINANCE_CELL_REASON_CODES or code.startswith("missing_input:")


def test_today_reason_code_is_not_sealed_yet() -> None:
    attrs = six_figures_attributes(_coord(_FINANCE_ROWS))
    assert attrs["today_bill_saving_eur_reason_code"] == "not_sealed_yet"
    assert "not sealed yet" in attrs["today_bill_saving_eur_reason"]


def test_scope_without_sealed_day_code_is_no_sealed_day() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import flat_six_figures

    six = {
        "month": {"by_regime": {"post_netting_2027": {}}},
        "last_year": {"by_regime": {}, "reason": "no sealed day last year"},
    }
    flat = flat_six_figures(six)
    for name in SIX_FIGURE_NAMES:
        assert flat[f"last_year_{name}_reason_code"] == "no_sealed_day"
        assert flat[f"last_year_{name}_reason"] == "no sealed day last year"


def test_missing_input_code_figure_level_and_per_regime() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import flat_six_figures

    reason = "missing input: feed_in_revenue_eur"
    block = {"feed_in_revenue_eur": {"value": None, "reason": reason}}
    six = {"month": {"by_regime": {"post_netting_2027": block}}}
    flat = flat_six_figures(six)
    assert flat["month_feed_in_revenue_eur_reason"] == reason
    assert (
        flat["month_feed_in_revenue_eur_reason_code"]
        == "missing_input:feed_in_revenue_eur"
    )
    # per-regime path, pinned separately
    assert (
        flat["month_post_netting_2027_feed_in_revenue_eur_reason_code"]
        == "missing_input:feed_in_revenue_eur"
    )


def test_all_reason_codes_closed_and_only_where_reason_exists() -> None:
    for attrs in (
        six_figures_attributes(_coord(_FINANCE_ROWS)),
        six_figures_attributes(_live_coord(_FINANCE_ROWS)),
        six_figures_attributes(SimpleNamespace()),
    ):
        codes = [k for k in attrs if k.endswith("_reason_code")]
        assert codes
        for key in codes:
            assert _code_ok(attrs[key]), key
            assert f"{key[: -len('_code')]}" in attrs, key
        for key in [k for k in attrs if k.endswith("_reason")]:
            assert f"{key}_code" in attrs, key
        # a figure with a value has neither reason nor code
        for key, value in attrs.items():
            if key.endswith("_eur") and value is not None:
                assert f"{key}_reason_code" not in attrs, key


def _gap_attrs(days):
    from custom_components.alpha_ems_manager import sensor
    from tests.test_diagnostics import _finance_row

    rows = [_finance_row(d, "v1", 1.0) for d in days]
    return sensor._net_return_after_wear_attributes(_coord(rows))


def test_sensor_missing_days_without_gap() -> None:
    attrs = _gap_attrs(["2026-12-01", "2026-12-02", "2026-12-03"])
    assert attrs["missing_days"] == []
    assert attrs["missing_days_total"] == 0


def test_sensor_missing_days_one_gap() -> None:
    attrs = _gap_attrs(["2026-12-01", "2026-12-02", "2026-12-04"])
    assert attrs["missing_days"] == ["2026-12-03"]
    assert attrs["missing_days_total"] == 1


def test_sensor_missing_days_ten_gaps_lists_eight_most_recent() -> None:
    attrs = _gap_attrs(["2026-12-01", "2026-12-12"])
    assert attrs["missing_days_total"] == 10
    assert attrs["missing_days"] == [f"2026-12-{d:02d}" for d in range(4, 12)]
    assert len(attrs["missing_days"]) == 8
    assert attrs["missing_days"] == sorted(attrs["missing_days"])


def test_sensor_missing_days_matches_diagnostics_block() -> None:
    days = ["2026-12-01", "2026-12-03", "2026-12-07"]
    attrs = _gap_attrs(days)
    block = _finance_days_block(
        _coord(
            [
                __import__("tests.test_diagnostics", fromlist=["x"])._finance_row(
                    d, "v1", 1.0
                )
                for d in days
            ]
        )
    )
    assert attrs["missing_days"] == block["missing_days"]
    assert attrs["missing_days_total"] == len(block["missing_days"])


def test_sensor_unfigured_days_lists_rows_without_a_figure() -> None:
    from custom_components.alpha_ems_manager import sensor
    from tests.test_diagnostics import _finance_row

    rows = [_finance_row(f"2026-12-{d:02d}", "v1", 1.0) for d in range(1, 12)]
    for row in rows[:10]:
        row["actual_net_cost_eur"] = None
    attrs = sensor._net_return_after_wear_attributes(_coord(rows))
    assert attrs["unfigured_days_total"] == 10
    assert attrs["unfigured_days"] == [f"2026-12-{d:02d}" for d in range(3, 11)]
    assert attrs["missing_days"] == [] and attrs["missing_days_total"] == 0


def test_sensor_unfigured_days_without_store_is_empty() -> None:
    from custom_components.alpha_ems_manager import sensor

    attrs = sensor._net_return_after_wear_attributes(SimpleNamespace())
    assert attrs["unfigured_days"] == []
    assert attrs["unfigured_days_total"] == 0


def test_sensor_missing_days_without_store_is_empty() -> None:
    from custom_components.alpha_ems_manager import sensor

    attrs = sensor._net_return_after_wear_attributes(SimpleNamespace())
    assert attrs["missing_days"] == []
    assert attrs["missing_days_total"] == 0
