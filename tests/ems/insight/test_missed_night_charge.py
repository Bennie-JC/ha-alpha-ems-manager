"""Tests for the missed-night-charge value helper (diagnostics only)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.insight.missed_night_charge import (
    missed_night_charge_value,
)

from ..integration.conftest import requires_solver

KW = {"charge_kw_limit": 4.0, "max_soc_kwh": 10.0, "eta": 0.9}


def _hour(start):
    return start.hour if isinstance(start, datetime) else None


def _row(h, price, *, imp=0.0, bat=0.0, soc=5.0):
    return {
        "start": datetime(2027, 1, 5, h, 0, tzinfo=UTC),
        "soc_kwh": soc,
        "battery_kw": bat,
        "import_kw": imp,
        "import_price": price,
        "action": "hold",
    }


def _call(rows, **over):
    return missed_night_charge_value(rows, local_hour_of=_hour, **{**KW, **over})


def _example():
    return [_row(23, 0.20), _row(8, 0.30, imp=2.0), _row(9, 0.28, imp=1.0)]


def test_worked_example():
    out = _call(_example())
    assert out["basis"] == "matched"
    assert out["missed_kwh_ac"] == pytest.approx(0.8333, abs=1e-3)
    assert out["value_eur"] == pytest.approx(0.0533, abs=1e-3)
    assert out["naive_top_quarter_eur"] == pytest.approx(0.0750, abs=1e-3)
    assert out["value_eur"] < out["naive_top_quarter_eur"]
    assert out["matched_quarters"] == 2


@pytest.mark.parametrize(
    "rows",
    [None, [], "abc", 5, [None, 3, {}], [{"start": "x"}], {"a": 1}, [_row(23, None)]],
)
def test_malformed_rows_never_raise(rows):
    out = _call(rows)
    assert out["basis"] == "no_rows"
    assert out["value_eur"] == 0.0


def test_raising_hour_callback_and_bad_params_do_not_raise():
    def boom(_):
        raise ValueError

    out = missed_night_charge_value(_example(), local_hour_of=boom, **KW)
    assert out["basis"] == "no_rows"
    assert _call(_example(), eta=0)["basis"] == "no_rows"
    assert _call(_example(), step_h=0)["basis"] == "no_rows"


def test_none_local_hour_rows_are_skipped():
    rows = [{**_row(23, 0.2), "start": None}, *_example()]
    assert _call(rows)["basis"] == "matched"


def test_no_night_rows():
    assert _call([_row(10, 0.3, imp=1.0)])["basis"] == "no_night_rows"


def test_no_later_import():
    rows = [_row(23, 0.2), _row(8, 0.3, imp=0.0), _row(9, 0.3, imp=-1.0)]
    out = _call(rows)
    assert out["basis"] == "no_later_import"
    assert out["value_eur"] == 0.0
    # A non-night quarter before the first night quarter is not "later".
    rows = [_row(8, 0.3, imp=2.0), _row(23, 0.2)]
    assert _call(rows)["basis"] == "no_later_import"


def test_each_later_quarter_absorbs_at_most_import_energy():
    rows = [_row(h, 0.1) for h in (22, 23, 0, 1)] + [_row(8, 0.5, imp=2.0)]
    out = _call(rows)
    assert out["missed_kwh_ac"] == pytest.approx(2.0 * 0.25 / 0.9)
    assert out["matched_quarters"] == 1


def test_capacity_accounts_for_battery_already_charging():
    rows = [_row(23, 0.1, bat=3.5), _row(8, 0.5, imp=4.0)]
    assert _call(rows)["missed_kwh_ac"] == pytest.approx(0.5 * 0.25)


def test_headroom_caps_the_match():
    rows = [_row(23, 0.1, soc=9.8), _row(8, 0.5, imp=4.0)]
    assert _call(rows)["missed_kwh_ac"] == pytest.approx(0.2 / 0.9)
    assert _call(rows, max_soc_kwh=9.0)["missed_kwh_ac"] == 0.0


def test_negative_value_match_is_skipped():
    rows = [_row(23, 0.30), _row(8, 0.25, imp=2.0)]  # 0.9*0.25 < 0.30
    out = _call(rows)
    assert out["basis"] == "matched"
    assert out["missed_kwh_ac"] == 0.0
    assert out["value_eur"] == 0.0
    assert out["matched_quarters"] == 0


def test_cheapest_night_quarter_fills_first():
    rows = [_row(22, 0.20), _row(23, 0.10), _row(8, 0.5, imp=1.0)]
    out = _call(rows)
    need = 0.25 / 0.9
    assert out["value_eur"] == pytest.approx(need * (0.9 * 0.5 - 0.10))


@requires_solver
def test_real_lp_series_rows_feed_the_helper():
    from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated
    from custom_components.alpha_ems_manager.ems_plan_view import (
        build_plan_view,
        lp_series_rows,
    )

    from ..lp_scenario_helpers import STEPS_PER_DAY as N
    from ..lp_scenario_helpers import battery, make_problem

    price = []
    for q in range(N):
        hour = (18 + q // 4) % 24
        price.append(0.40 if hour in (18, 19, 20) else 0.06 if 1 <= hour < 5 else 0.18)
    export = [max(0.0, x - 0.03) for x in price]
    problem = make_problem(
        price, export, [0.15] * N, [0.0] * N, battery(capacity_kwh=8.0, wear=0.0), 6.0
    )
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    now = datetime(2027, 1, 5, 18, 0, tzinfo=UTC)
    rows = lp_series_rows(build_plan_view(plan, problem, now), None, True)
    assert rows
    out = missed_night_charge_value(
        rows,
        local_hour_of=lambda s: datetime.fromisoformat(s).hour,
        charge_kw_limit=4.0,
        max_soc_kwh=8.0,
        eta=0.9,
    )
    assert out["basis"] in {"matched", "no_later_import"}
    assert out["value_eur"] >= 0.0
    assert (
        out["value_eur"] <= out["naive_top_quarter_eur"] + 1e-9
        or out["missed_kwh_ac"] == 0.0
    )


def test_module_docstring_states_definitions_and_difference_from_missed():
    from custom_components.alpha_ems_manager.ems.insight import missed_night_charge

    doc = missed_night_charge.__doc__
    for term in (
        "Night quarter",
        "Later quarter",
        "Headroom cap",
        "Greedy match",
        "naive_top_quarter_eur",
        "no_later_import",
        "ems/insight/missed.py",
        "perfect-foresight",
    ):
        assert term in doc, term
