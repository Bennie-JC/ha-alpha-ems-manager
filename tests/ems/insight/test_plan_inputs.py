"""Plan-input record: shape, alignment, JSON safety, size, no mutation."""

import copy
import json
import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.insight.plan_inputs import (
    COLUMNS,
    PLAN_INPUT_SCHEMA_VERSION,
    build_plan_input_record,
    estimated_for,
)

N = 96
NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def _problem(**over):
    p = SimpleNamespace(
        steps=N,
        step_h=0.25,
        import_price=[0.2512345 + i * 0.001 for i in range(N)],
        export_price=[0.0512345 + i * 0.0005 for i in range(N)],
        load_kwh=[0.1234567 + i * 0.002 for i in range(N)],
        pv_kwh=[max(0.0, 0.3 - abs(i - 48) * 0.01) for i in range(N)],
        soc0_kwh=3.14159265,
        battery=SimpleNamespace(wear_eur_per_dc_kwh=0.0345678),
        hurdle_eur_kwh=0.02,
        hold_threshold_eur_kwh=0.01,
        min_charge_net_benefit_eur=0.05,
        export_margin_eur_kwh=0.015,
    )
    for k, v in over.items():
        setattr(p, k, v)
    return p


def _plan():
    return SimpleNamespace(
        steps=[
            SimpleNamespace(
                step=i,
                charge_ac_kwh=0.111111 * (i % 3),
                discharge_ac_kwh=0.222222 * (i % 2),
                soc_kwh=2.0 + i * 0.0314159,
            )
            for i in range(N)
        ]
    )


def test_shape_and_scalars():
    r = build_plan_input_record(_problem(), _plan(), "tick", NOW)
    assert r["v"] == PLAN_INPUT_SCHEMA_VERSION == 2
    assert r["t"] == NOW.isoformat()
    assert r["trigger"] == "tick"
    assert r["steps"] == N and len(r["rows"]) == N
    assert r["step_h"] == 0.25
    assert r["soc0_kwh"] == 3.1416
    assert r["wear_eur_per_dc_kwh"] == 0.0346
    assert r["hurdle_eur_kwh"] == 0.02
    assert r["hold_threshold_eur_kwh"] == 0.01
    assert r["min_charge_net_benefit_eur"] == 0.05
    assert r["export_margin_eur_kwh"] == 0.015


def test_row_alignment():
    p, pl = _problem(), _plan()
    r = build_plan_input_record(p, pl, None, NOW)
    for i in (0, 1, 47, 95):
        s = pl.steps[i]
        assert r["rows"][i][:7] == [
            round(p.load_kwh[i], 4),
            round(p.pv_kwh[i], 4),
            round(p.import_price[i], 4),
            round(p.export_price[i], 4),
            round(s.charge_ac_kwh, 4),
            round(s.discharge_ac_kwh, 4),
            round(s.soc_kwh, 4),
        ]


def test_json_round_trip_and_nonfinite_to_null():
    p = _problem()
    p.load_kwh[3] = float("nan")
    p.import_price[4] = float("inf")
    pl = _plan()
    pl.steps[5].soc_kwh = float("-inf")
    p.export_margin_eur_kwh = [0.01, float("nan")] + [0.02] * (N - 2)
    r = build_plan_input_record(p, pl, "x", NOW)
    assert r["rows"][3][0] is None
    assert r["rows"][4][2] is None
    assert r["rows"][5][6] is None
    assert r["export_margin_eur_kwh"][1] is None
    text = json.dumps(r, allow_nan=False)
    assert json.loads(text) == r
    assert not any(
        isinstance(x, float) and not math.isfinite(x) for row in r["rows"] for x in row
    )


def test_export_margin_sequence_kept_as_list():
    p = _problem(export_margin_eur_kwh=[0.01234567] * N)
    r = build_plan_input_record(p, _plan(), None, NOW)
    assert r["export_margin_eur_kwh"] == [0.0123] * N


def test_size_bound_96_steps():
    r = build_plan_input_record(_problem(), _plan(), "scheduled", NOW)
    assert len(json.dumps(r, separators=(",", ":"))) <= 7 * 1024
    r = build_plan_input_record(_problem(), _plan(), "scheduled", NOW, _extras())
    assert len(json.dumps(r, separators=(",", ":"))) <= 9 * 1024


def test_no_mutation_and_trigger_none():
    p, pl = _problem(), _plan()
    p0, pl0 = copy.deepcopy(p), copy.deepcopy(pl)
    r = build_plan_input_record(p, pl, None, NOW)
    assert r["trigger"] is None
    assert p == p0 and pl == pl0


def test_small_problem_uses_defaults():
    p = SimpleNamespace(
        step_h=0.25,
        load_kwh=[1.0],
        pv_kwh=[0.0],
        import_price=[0.3],
        export_price=[0.1],
        soc0_kwh=1.0,
    )
    pl = SimpleNamespace(
        steps=[SimpleNamespace(charge_ac_kwh=0.0, discharge_ac_kwh=0.5, soc_kwh=0.5)]
    )
    r = build_plan_input_record(p, pl, None, NOW)
    assert r["wear_eur_per_dc_kwh"] is None
    assert r["hurdle_eur_kwh"] == 0.0
    assert r["export_margin_eur_kwh"] == 0.0
    assert [row[:7] for row in r["rows"]] == [[1.0, 0.0, 0.3, 0.1, 0.0, 0.5, 0.5]]


def _extras(**over):
    e = {
        "start": "2026-01-05T12:00:00+00:00",
        "market_price": [0.1 + i * 0.001 for i in range(N)],
        "price_estimated": [i >= 48 for i in range(N)],
        "temperature_c": [5.0 + i * 0.01 for i in range(N)],
        "temperature_reason": None,
        "temperature_source": "primary",
    }
    e.update(over)
    return e


def test_v2_record_has_start_columns_and_ten_column_rows():
    from custom_components.alpha_ems_manager.ems.insight.plan_inputs import COLUMNS

    base = build_plan_input_record(_problem(), _plan(), "x", NOW)
    rec = build_plan_input_record(_problem(), _plan(), "x", NOW, _extras())
    assert rec["v"] == 2
    assert rec["start"] == "2026-01-05T12:00:00+00:00"
    assert rec["columns"] == list(COLUMNS)
    assert len(rec["columns"]) == 10
    assert all(len(r) == 10 for r in rec["rows"])
    assert [r[:7] for r in rec["rows"]] == [r[:7] for r in base["rows"]]
    assert rec["rows"][0][7:] == [0.1, 0, 5.0]
    assert rec["rows"][60][8] == 1
    assert rec["temperature_source"] == "primary"


def test_without_extras_new_columns_are_null():
    rec = build_plan_input_record(_problem(), _plan(), None, NOW)
    assert rec["start"] is None
    assert all(r[7:] == [None, None, None] for r in rec["rows"])


def test_row_value_reads_v2_and_returns_none_for_v1_rows():
    from custom_components.alpha_ems_manager.ems.insight.plan_inputs import row_value

    rec = build_plan_input_record(_problem(), _plan(), None, NOW, _extras())
    assert row_value(rec, rec["rows"][0], "market_price") == 0.1
    assert row_value(rec, rec["rows"][0], "load") == rec["rows"][0][0]
    v1 = {"v": 1, "rows": [[1, 2, 3, 4, 5, 6, 7]]}
    assert row_value(v1, v1["rows"][0], "soc") == 7
    assert row_value(v1, v1["rows"][0], "market_price") is None
    assert row_value(v1, v1["rows"][0], "temperature_c") is None


def test_v2_record_is_json_safe_with_non_finite_extras():
    rec = build_plan_input_record(
        _problem(),
        _plan(),
        None,
        NOW,
        _extras(
            market_price=[math.nan] * N,
            temperature_c=[math.inf] * N,
            price_estimated=[None] * N,
        ),
    )
    json.dumps(rec, allow_nan=False)
    assert all(r[7:] == [None, None, None] for r in rec["rows"])


def _est_record(start, flags, v=2):
    rows = [[None] * 8 + [f, None] for f in flags]
    return {
        "v": v,
        "start": start.isoformat(),
        "columns": list(COLUMNS),
        "steps": len(flags),
        "step_h": 0.25,
        "rows": rows,
    }


def test_estimated_for_reads_the_right_step_of_the_newest_record():
    t0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    old = _est_record(t0, [0, 0, 0, 0])
    new = _est_record(t0 + timedelta(minutes=15), [0, 1, 0])
    # Step 1 of the newest record is 10:30; the old record says 0 there.
    assert estimated_for([old, new], t0 + timedelta(minutes=30)) == (1, None)
    assert estimated_for([new, old], t0 + timedelta(minutes=30)) == (1, None)
    assert estimated_for([old, new], t0) == (0, None)


def test_estimated_for_without_a_covering_record():
    t0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    rec = _est_record(t0, [1, 1])
    assert estimated_for([], t0) == (None, "no_plan_input_record")
    assert estimated_for([rec], t0 - timedelta(minutes=15)) == (
        None,
        "no_plan_input_record",
    )
    assert estimated_for([rec], t0 + timedelta(minutes=30)) == (
        None,
        "no_plan_input_record",
    )


def test_estimated_for_v1_record_and_null_cell():
    t0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    v1 = {"v": 1, "steps": 4, "step_h": 0.25, "rows": [[0.0] * 7] * 4}
    assert estimated_for([v1], t0) == (None, "plan_input_v1")
    v1_start = dict(_est_record(t0, [1]), columns=list(COLUMNS[:7]))
    assert estimated_for([v1_start], t0) == (None, "plan_input_v1")
    assert estimated_for([_est_record(t0, [None])], t0) == (None, "no_flag")
