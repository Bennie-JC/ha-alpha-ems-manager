"""Price reconstruction and parity (synthetic numbers only)."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from twin import audit_loader as al
from twin import audit_prices as ap
from twin import audit_private_run as apr

TERMS = {
    "vat": 0.21,
    "purchase_margin_eur_kwh": 0.02,
    "export_adjustment_eur_kwh": -0.01,
    "feed_in_fee_eur_kwh": 0.005,
    "export_tax_refund_eur_kwh": 0.0,
    "export_floor_fraction": 0.0,
    "energy_tax_eur_kwh": {"2026": 0.1, "2027": 0.11},
    "rules_from": "2027-01-01",
}
T = ap.parse_terms(TERMS)
SPOT = 0.10


def imp(tax):
    return (SPOT + 0.02 + tax) * 1.21


def _frame(start, n=1, spot=SPOT, imp_kwh=1.0, exp_kwh=0.0, used=(None, None)):
    idx = pd.date_range(start, periods=n, freq="15min", tz="Europe/Amsterdam")
    return pd.DataFrame(
        {
            "price_eur_kwh": spot,
            "grid_import_kwh": imp_kwh,
            "grid_export_kwh": exp_kwh,
            "import_eur_kwh_used": used[0],
            "export_eur_kwh_used": used[1],
        },
        index=idx,
    )


def _check(frame, terms=T, **kw):
    return ap.check_price_parity(frame, terms, **kw).iloc[0]


# 2027: post-netting terms, export = spot + adjustment - fee
I27 = imp(0.11)
E27 = SPOT - 0.01 - 0.005


def test_correct_prices_2027_ok():
    r = _check(_frame("2027-03-01", used=(I27, E27)))
    assert r.price_parity_ok
    assert r.import_eur_kwh_actual == pytest.approx(I27)
    assert r.export_eur_kwh_actual == pytest.approx(E27)
    assert r.price_delta == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize(
    ("name", "used", "import_delta", "export_delta"),
    [
        ("wrong markup", ((SPOT + 0.03 + 0.11) * 1.21, E27), 0.01 * 1.21, 0.0),
        ("wrong vat", ((SPOT + 0.02 + 0.11) * 1.09, E27), (SPOT + 0.13) * -0.12, 0.0),
        ("feed-in sign error", (I27, SPOT + 0.01 - 0.005), 0.0, 0.02),
    ],
)
def test_parity_failures_2027(name, used, import_delta, export_delta):
    r = _check(_frame("2027-03-01", used=used))
    assert not r.price_parity_ok, name
    assert r.import_delta == pytest.approx(import_delta)
    assert r.export_delta == pytest.approx(export_delta)
    assert r.price_delta == pytest.approx(max(abs(import_delta), abs(export_delta)))


def test_net_metering_2026_under_cap_credits_import_price():
    # imports 1.0 >= exports 0.5: all export at the import price
    i26 = imp(0.10)
    f = _frame("2026-06-01", imp_kwh=1.0, exp_kwh=0.5, used=(i26, i26))
    r = _check(f)
    assert r.export_eur_kwh_actual == pytest.approx(i26)
    assert r.price_parity_ok


def test_missing_net_metering_case_fails_with_delta():
    i26 = imp(0.10)
    feed_in = SPOT - 0.01
    f = _frame("2026-06-01", imp_kwh=1.0, exp_kwh=0.5, used=(i26, feed_in))
    r = _check(f)
    assert not r.price_parity_ok
    assert r.export_delta == pytest.approx(feed_in - i26)


def test_net_metering_cap_blends_import_and_feed_in_price():
    # imports 2.0 vs exports 4.0: half of the export is credited at the import price
    i26 = imp(0.10)
    feed_in = SPOT - 0.01
    f = _frame("2026-06-01", n=2, imp_kwh=1.0, exp_kwh=2.0)
    out = ap.rebuild_prices(f, T)
    assert out["export_eur_kwh_actual"].iloc[0] == pytest.approx(
        0.5 * i26 + 0.5 * feed_in
    )


def test_cap_is_per_local_year_and_boundary_is_local_midnight():
    # 2026-12-31 23:45 local is 2026 (netting), 2027-01-01 00:00 local is 2027 (post)
    f = pd.concat([_frame("2026-12-31 23:45"), _frame("2027-01-01 00:00")])
    out = ap.rebuild_prices(f, T)
    assert out["import_eur_kwh_actual"].iloc[0] == pytest.approx(imp(0.10))
    assert out["import_eur_kwh_actual"].iloc[1] == pytest.approx(imp(0.11))
    assert out["export_eur_kwh_actual"].iloc[0] == pytest.approx(
        imp(0.10)
    )  # no export: cap share 1
    assert out["export_eur_kwh_actual"].iloc[1] == pytest.approx(E27)


def test_cap_function_is_pluggable():
    f = _frame("2026-06-01", imp_kwh=1.0, exp_kwh=0.5)
    never = lambda frame, years, mask: np.zeros(len(frame))  # noqa: E731
    out = ap.rebuild_prices(f, T, cap_fractions=never)
    assert out["export_eur_kwh_actual"].iloc[0] == pytest.approx(SPOT - 0.01)


def test_missing_market_or_used_price_is_not_ok_and_counted():
    f = _frame("2027-03-01", n=3, used=(I27, E27))
    f.iloc[0, f.columns.get_loc("price_eur_kwh")] = np.nan
    f.iloc[1, f.columns.get_loc("import_eur_kwh_used")] = np.nan
    prices = ap.check_price_parity(f, T)
    assert list(prices["price_parity_ok"]) == [False, False, True]
    assert ap.price_summary(prices) == {
        "quarters_checked": 1,
        "quarters_unpriced": 2,
        "quarters_parity_failed": 0,
        "price_delta_max_eur_kwh": 0.0,
    }


def test_year_without_energy_tax_is_unpriced():
    r = _check(_frame("2028-03-01", used=(I27, E27)))
    assert not r.price_parity_ok
    assert np.isnan(r.import_eur_kwh_actual)


def test_tolerance_edges():
    tol = ap.PRICE_TOLERANCE_EUR_KWH
    inside = _check(_frame("2027-03-01", used=(I27 + tol, E27)))
    outside = _check(_frame("2027-03-01", used=(I27 + 2 * tol, E27)))
    assert inside.price_parity_ok
    assert not outside.price_parity_ok
    assert _check(
        _frame("2027-03-01", used=(I27 + 0.01, E27)), tolerance=0.02
    ).price_parity_ok


def test_export_floor_and_refund_apply_from_rules_from_only():
    terms = ap.parse_terms(
        {**TERMS, "export_tax_refund_eur_kwh": 0.03, "export_floor_eur_kwh": 0.12}
    )
    f = pd.concat([_frame("2026-12-31 23:45"), _frame("2027-01-01 00:00")])
    out = ap.rebuild_prices(f, terms)
    assert out["export_eur_kwh_actual"].iloc[1] == pytest.approx(0.12)  # floor wins
    assert out["export_eur_kwh_actual"].iloc[0] == pytest.approx(imp(0.10))


def test_terms_missing_or_invalid_value_is_refused():
    bad = {k: v for k, v in TERMS.items() if k != "vat"}
    with pytest.raises(ValueError, match="missing vat"):
        ap.parse_terms(bad)
    with pytest.raises(ValueError, match="invalid value"):
        ap.parse_terms({**TERMS, "vat": "x"})


def test_terms_file_inside_repo_is_refused_and_outside_is_read(tmp_path):
    example = Path(ap.__file__).parents[1] / "terms.example.json"
    assert (
        ap.parse_terms(json.loads(example.read_text())).vat == 0.21
    )  # generic schema example
    with pytest.raises(ValueError, match="outside the repository"):
        ap.load_terms(example)
    p = tmp_path / "terms.json"
    p.write_text(json.dumps(TERMS))
    assert ap.load_terms(p) == T
    with pytest.raises(ValueError, match="cannot read"):
        ap.load_terms(tmp_path / "nope.json")


def _snapshot(tmp_path):
    d = tmp_path / "snap"
    d.mkdir()
    start = pd.Timestamp("2027-03-05", tz="Europe/Amsterdam")
    t = [(start + pd.Timedelta(minutes=15 * q)).isoformat() for q in range(4)]
    pd.DataFrame(
        {
            "start": t,
            "pv_kwh": 0.0,
            "load_kwh": 0.1,
            "grid_import_kwh": 0.1,
            "grid_export_kwh": 0.0,
        }
    ).to_csv(d / "statistics.csv", index=False)
    pd.DataFrame({"time": t, "battery_soc_pct": 50.0, "price_eur_kwh": SPOT}).to_csv(
        d / "history.csv", index=False
    )
    recs = [
        {
            "time": x,
            "decision": "idle",
            "target_w": 0,
            "import_eur_kwh_used": I27,
            "export_eur_kwh_used": E27 if i else E27 + 0.05,
        }
        for i, x in enumerate(t)
    ]
    (d / "diagnostics.json").write_text(json.dumps({"records": recs}))
    (d / "states.json").write_text(json.dumps({"states": {}}))
    return d


def test_loader_carries_used_prices_and_private_run_reports_counts(tmp_path):
    d = _snapshot(tmp_path)
    frame, _ = al.load_snapshot_dir(d)
    assert list(frame.columns[-2:]) == ["import_eur_kwh_used", "export_eur_kwh_used"]
    terms = tmp_path / "terms.json"
    terms.write_text(json.dumps(TERMS))
    res = apr.build_result(d, terms)
    assert res["prices"] == {
        "quarters_checked": 4,
        "quarters_unpriced": 0,
        "quarters_parity_failed": 1,
        "price_delta_max_eur_kwh": 0.05,
    }
    apr.check_schema(res)
    out = apr.write_result(res, tmp_path / "out")
    assert json.loads(out.read_text())["prices"]["quarters_parity_failed"] == 1


def test_private_run_without_terms_leaves_prices_empty(tmp_path):
    res = apr.build_result(_snapshot(tmp_path))
    assert set(res["prices"].values()) == {None}
