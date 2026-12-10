"""Twin-vs-realized monthly check: formula, inclusive margin, omission, hiding, refusals (synthetic values)."""

import copy

import pytest
from twin import realized_check as rc
from twin.private_run import check_output


def row(m=1, days=30, twin=115.0, realized=100.0):
    return {"month_index": m, "days": days, "twin_eur": twin, "realized_eur": realized}


def one(twin, realized, **kw):
    return rc.compare_monthly([row(twin=twin, realized=realized)], **kw)["months"][0]


def test_sign_and_formula():
    m = one(110.0, 100.0)
    assert m["deviation_pct"] == 10.0 and m["within_margin"] is True
    assert one(90.0, 100.0)["deviation_pct"] == -10.0
    assert one(-90.0, -100.0)["deviation_pct"] == 10.0  # relative to |realized|


@pytest.mark.parametrize("twin", [115.0, 85.0])
def test_exact_margin_passes(twin):
    assert one(twin, 100.0)["within_margin"] is True


@pytest.mark.parametrize("twin", [115.01, 84.99])
def test_just_over_margin_fails(twin):
    assert one(twin, 100.0)["within_margin"] is False


def test_float_boundary_passes():
    assert one(0.3 * 1.15, 0.3)["within_margin"] is True


def test_custom_margin():
    assert one(110.0, 100.0, margin=0.05)["within_margin"] is False


def test_tiny_realized_omitted():
    out = rc.compare_monthly([row(realized=0.009), row(2, realized=-0.005, twin=1.0)])
    for m in out["months"]:
        assert "deviation_pct" not in m and "within_margin" not in m
    assert "mape_pct" not in out and "bias_pct" not in out
    assert "deviation_pct" in one(1.0, 0.01)


def test_thin_month_hidden():
    out = rc.compare_monthly([row(1, days=4), row(2, days=5)])
    assert [m["month_index"] for m in out["months"]] == [2]
    assert out["hidden_months"] == 1
    assert rc.compare_monthly([row(1, days=4)], min_days=4)["hidden_months"] == 0


def test_mape_and_bias_reported_over_visible_months():
    out = rc.compare_monthly([row(1, twin=110.0), row(2, twin=80.0), row(3, days=2, twin=500.0)])
    assert out["mape_pct"] == 15.0 and out["bias_pct"] == -5.0
    assert not {"verdict", "passed", "ok"} & set(out)


def test_output_passes_guard():
    out = rc.compare_monthly([row(m, twin=100.0 + m) for m in range(1, 13)])
    check_output(out)
    assert out["schema_version"] == 1 and len(out["months"]) == 12


BAD = {
    "unknown_key": lambda r: r[0].update(extra_secret=1),
    "missing_key": lambda r: r[0].pop("days"),
    "nan": lambda r: r[0].update(twin_eur=float("nan")),
    "inf": lambda r: r[0].update(realized_eur=float("inf")),
    "bool": lambda r: r[0].update(days=True),
    "string": lambda r: r[0].update(twin_eur="secret"),
    "month0": lambda r: r[0].update(month_index=0),
    "month13": lambda r: r[0].update(month_index=13),
    "duplicate": lambda r: r.append(copy.deepcopy(r[0])),
    "rows13": lambda r: r.extend(row(m) for m in range(2, 14)),
}


@pytest.mark.parametrize("name", BAD)
def test_refusals_name_no_value(name):
    rows = [row()]
    BAD[name](rows)
    with pytest.raises(ValueError) as e:
        rc.compare_monthly(rows)
    for leak in ("extra_secret", "secret", "nan", "13"):
        assert leak not in str(e.value)


def test_non_list_and_bad_margin_refused():
    with pytest.raises(ValueError):
        rc.compare_monthly({"months": []})
    for bad in (-0.1, float("nan"), True):
        with pytest.raises(ValueError):
            rc.compare_monthly([row()], margin=bad)


def test_schema_exact_at_every_level():
    good = {"schema_version": 1, "months": [row()]}
    rc.check_realized_schema(good)
    for mutate in (
        lambda d: d.update(extra=1),
        lambda d: d["months"][0].update(extra=1),
        lambda d: d.update(schema_version=2),
        lambda d: d.update(schema_version=True),
        lambda d: d.update(months=[row()] * 13),
        lambda d: d.update(months=[[1, 2]]),
    ):
        d = copy.deepcopy(good)
        mutate(d)
        with pytest.raises(ValueError):
            rc.check_realized_schema(d)


def test_leaf_cap(monkeypatch):
    monkeypatch.setattr(rc, "MAX_LEAVES", 5)
    with pytest.raises(ValueError):
        rc.check_realized_schema({"schema_version": 1, "months": [row(), row(2)]})
    with pytest.raises(ValueError):
        rc.compare_monthly([row(), row(2)])


def test_pair_rows_matches_by_month_index():
    f = {"schema_version": 1, "months": [{"month_index": 1, "days": 20, "realized_eur": 10.0},
                                          {"month_index": 7, "days": 20, "realized_eur": 10.0}]}
    twin = [{"month_index": 1, "days": 25, "net_eur": 11.0}, {"month_index": 2, "days": 25, "net_eur": 1.0}]
    assert rc.pair_rows(f, twin) == [row(1, days=20, twin=11.0, realized=10.0)]
