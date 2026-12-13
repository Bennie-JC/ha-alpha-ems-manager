"""Audit flow reconstruction on SYNTHETIC quarters (hand-computed cases)."""

import pandas as pd
import pytest
from fixtures.audit.generate import main as generate_fixture
from twin import audit_flows as af
from twin import audit_loader as al
from twin import audit_private_run as apr
from twin.battery import BatteryParams

P = BatteryParams()  # bands (0.5 kW, 0.89), (inf, 0.94); degradation 0.04


def _frame(rows):
    idx = pd.date_range("2001-03-05", periods=len(rows), freq="15min", tz=al.TZ)
    cols = [
        "pv_kwh",
        "load_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
        "decision",
        "target_w",
    ]
    df = pd.DataFrame(rows, columns=cols, index=idx)
    df["target_w"] = df["target_w"].astype(float)
    return df


def _one(pv, load, imp, exp, decision=None, target=None):
    f = af.reconstruct_flows(_frame([(pv, load, imp, exp, decision, target)]), P)
    return f.iloc[0]


def test_derived_charge():
    r = _one(0.0, 0.1, 1.1, 0.0)  # battery +1.0 kWh = 4 kW -> eff 0.94
    assert (r["decision"], r["decision_source"]) == ("charge", "derived")
    assert r["battery_kwh"] == pytest.approx(1.0)
    assert r["charge_loss_kwh"] == pytest.approx(0.06)
    assert r["wear_eur"] == 0.0


def test_derived_discharge_wear_hand_computed():
    r = _one(0.0, 0.8, 0.0, 0.0)  # battery -0.8 kWh = 3.2 kW -> eff 0.94
    assert (r["decision"], r["decision_source"]) == ("discharge", "derived")
    assert r["wear_eur"] == pytest.approx(0.8 / 0.94 * 0.04)
    assert r["charge_loss_kwh"] == 0.0


def test_derived_export():
    r = _one(0.0, 0.1, 0.0, 0.6)  # battery -0.7, exporting
    assert r["decision"] == "export"


def test_derived_idle():
    assert _one(0.3, 0.3, 0.0, 0.0)["decision"] == "idle"


def test_deadband_boundary():
    at = _one(0.0, 0.0, af.DEADBAND_KWH, 0.0)
    above = _one(0.0, 0.0, af.DEADBAND_KWH + 0.001, 0.0)
    assert at["decision"] == "idle"
    assert above["decision"] == "charge"


def test_low_power_band_loss():
    r = _one(0.0, 0.0, 0.1, 0.0)  # 0.4 kW -> eff 0.89
    assert r["charge_loss_kwh"] == pytest.approx(0.1 * 0.11)


def test_plan_label_wins_over_flow():
    r = _one(0.0, 0.1, 1.1, 0.0, decision="idle")
    assert (r["decision"], r["decision_source"]) == ("idle", "plan")


def test_plan_setpoint_sign_and_deadband():
    assert _one(0.3, 0.3, 0, 0, target=2000.0)["decision"] == "charge"
    assert _one(0.3, 0.3, 0, 0, target=-2000.0)["decision"] == "discharge"
    assert _one(0.3, 0.3, 0, 0, target=af.SETPOINT_DEADBAND_W)["decision"] == "idle"
    assert _one(0.0, 0.1, 0.0, 0.6, target=-2000.0)["decision"] == "export"


def test_unknown_label_without_target_is_derived():
    r = _one(0.0, 0.1, 1.1, 0.0, decision="weird")
    assert (r["decision"], r["decision_source"]) == ("charge", "derived")


def test_unbalanced_quarter_reports_residual():
    r = _one(0.0, 0.0, 2.0, 0.0)  # 2 kWh in a quarter exceeds 5 kW * 0.25 h = 1.25
    assert r["battery_kwh"] == pytest.approx(1.25)
    assert r["balance_residual_kwh"] == pytest.approx(0.75)
    f = af.reconstruct_flows(
        _frame([(0, 0, 2.0, 0, None, None), (0, 0.5, 0, 0, None, None)]), P
    )
    s = af.balance_summary(f)
    assert s["residual_total_kwh"] == pytest.approx(0.75)
    assert s["quarters_unbalanced"] == 1


def test_missing_inputs_give_nan_not_decision():
    f = af.reconstruct_flows(_frame([(None, 0.1, 0.0, 0.0, None, None)]), P)
    assert f["decision"].iloc[0] is None
    assert af.balance_summary(f)["quarters_without_balance"] == 1


def test_pv_self_consumption_via_battery_is_discharge_offsetting_import():
    r = _one(0.0, 0.5, 0.0, 0.0)  # load fully covered by the battery: no import
    assert r["grid_import_kwh"] == 0.0 and r["decision"] == "discharge"


def test_columns_and_wiring_on_fixture(tmp_path):
    d = tmp_path / "snap"
    d.mkdir()
    generate_fixture(d)
    frame, _ = al.load_snapshot_dir(d)
    flows = af.reconstruct_flows(frame)
    assert list(flows.columns) == list(af.FLOW_COLUMNS)
    assert len(flows) == 96
    res = apr.build_result(d)
    assert res["flows"]["quarters"] == 96
    apr.check_schema(res)
    del res["flows"]["wear_total_eur"]
    with pytest.raises(ValueError, match="unexpected keys"):
        apr.check_schema(res)
