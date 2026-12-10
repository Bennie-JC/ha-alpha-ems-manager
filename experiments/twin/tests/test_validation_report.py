"""Validation report generator: contract with the route's allow-list, refusals, determinism, number set (SYNTHETIC fixture)."""

import copy
import json
import re
from pathlib import Path

import pytest
from twin import ems_private_run as epr
from twin import validation_report as vr

FIX = Path(__file__).parent / "fixtures" / "validation_aggregate_example.json"
HEX = re.compile(r"[0-9a-f]{64}")


@pytest.fixture
def agg():
    return json.loads(FIX.read_text())


def keyset(obj):
    if isinstance(obj, dict):
        return {k: keyset(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return tuple(sorted({k for row in obj for k in row}))
    return None


def run(agg, tmp_path, name="r.md"):
    src = tmp_path / "in.json"
    src.write_text(json.dumps(agg))
    out = tmp_path / name
    return vr.main(["--in", str(src), "--out", str(out)]), out


def test_fixture_key_set_equals_allow_list(agg):
    assert keyset(agg) == epr.ALLOWED_KEYS
    assert len(agg["months"]["ems_lp"]) <= 12


def test_schema_version_matches_route():
    assert vr.EXPECTED_SCHEMA_VERSION == epr.SCHEMA_VERSION


def test_all_sections_and_deterministic(agg, tmp_path):
    rc, out = run(agg, tmp_path, "a.md")
    assert rc == 0
    text = out.read_text()
    for title in vr.SECTIONS:
        assert f"## {title}\n" in text
    assert len(re.findall(r"^## ", text, re.M)) == len(vr.SECTIONS) + 1  # + input fingerprints
    rc2, out2 = run(agg, tmp_path, "b.md")
    assert out.read_bytes() == out2.read_bytes()
    assert "Not part of the backtest route output; taken from the shadow-mode diagnostics." in text


def test_delta_functions(agg):
    assert vr.delta_eur(agg, "current_dp") == round(405.1234 - 425.75, 2)
    assert vr.delta_pct(agg, "current_dp") == round(100 * round(405.1234 - 425.75, 2) / 425.75, 1)
    agg["strategies"]["self_consumption"]["soc_adjusted_total_eur"] = 0
    assert vr.delta_pct(agg, "self_consumption") is None
    assert "| n/a |" in vr.render(agg)


def test_report_numbers_are_read_or_derived(agg):
    text = vr.render(agg)
    body = HEX.sub("", text)
    found = sorted(float(x) for x in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])", body))
    s = agg["strategies"]
    allowed = set()
    for k in vr.STRATEGY_ORDER:
        allowed |= {float(v) for v in s[k].values()}
        for r in agg["months"][k]:
            allowed |= {float(r["month_index"]), float(r["days"]), float(r["net_eur"])}
    for ref in vr.REFERENCES:
        allowed |= {vr.delta_eur(agg, ref), vr.delta_pct(agg, ref)}
    assert set(found) <= allowed
    assert {f"{h}" for h in agg["input_sha256"].values()} == set(HEX.findall(text))


def bad(agg, fn):
    a = copy.deepcopy(agg)
    fn(a)
    return a


MUTATIONS = {
    "list14": lambda a: a["months"]["ems_lp"].extend([a["months"]["ems_lp"][0]] * 2),
    "epoch": lambda a: a["strategies"]["ems_lp"].update(end_soc_kwh=1_700_000_000),
    "yyyymmdd": lambda a: a["strategies"]["ems_lp"].update(end_soc_kwh=20250110),
    "entity": lambda a: a["input_sha256"].update(prices="sensor.secret_name"),
    "index_keys": lambda a: a["strategies"].update({str(i): 1 for i in range(13)}),
    "leaves": lambda a: a.update(seed=[[0] * 12] * 13 * 12),
    "unknown_key": lambda a: a.update(extra_secret_key=1),
    "missing_version": lambda a: a.pop("schema_version"),
    "wrong_version": lambda a: a.update(schema_version=999),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_refusals(agg, tmp_path, name):
    with pytest.raises(SystemExit) as e:
        run(bad(agg, MUTATIONS[name]), tmp_path)
    msg = str(e.value)
    assert msg and msg != "0"
    for leak in ("sensor.secret_name", "extra_secret_key", "20250110", "1700000000", "999"):
        assert leak not in msg
    assert not (tmp_path / "r.md").exists()


def test_out_inside_repo_refused(agg, tmp_path):
    target = Path(vr.__file__).parent / "never_written.md"
    with pytest.raises(SystemExit):
        run_in = tmp_path / "in.json"
        run_in.write_text(json.dumps(agg))
        vr.main(["--in", str(run_in), "--out", str(target)])
    assert not target.exists()


def test_template_and_fixture_hold_no_private_markers():
    root = Path(__file__).resolve().parents[3]
    text = (root / "docs/ems-ng/VALIDATION_REPORT_TEMPLATE.md").read_text()
    assert not HEX.search(text)
    assert "sensor." not in text and "sensor." not in FIX.read_text()


REALIZED = Path(__file__).parent / "fixtures" / "realized_monthly_example.json"


def run_realized(agg, tmp_path, realized, name="rr.md"):
    src = tmp_path / "in.json"
    src.write_text(json.dumps(agg))
    rel = tmp_path / "realized.json"
    rel.write_text(realized if isinstance(realized, str) else json.dumps(realized))
    out = tmp_path / name
    return vr.main(["--in", str(src), "--out", str(out), "--realized", str(rel)]), out


def test_realized_section_with_option(agg, tmp_path):
    rc, out = run_realized(agg, tmp_path, json.loads(REALIZED.read_text()))
    assert rc == 0
    text = out.read_text()
    assert "## Twin vs. realized\n" in text
    assert "Not provided" not in text
    assert "| 1 | 29 | 7.50 | yes |" in text  # 32.25 vs 30.0
    assert "| 2 | 30 | -12.50 | yes |" in text  # 31.5 vs 36.0
    assert "| 3 |" not in text.split("## Twin vs. realized")[1].split("## Caveats")[0]  # thin month hidden
    assert "| 4 | 29 | n/a | n/a |" in text
    assert "Reported only, not judged." in text
    assert len(re.findall(r"^## ", text, re.M)) == len(vr.SECTIONS) + 1


def test_realized_section_not_provided_without_option(agg, tmp_path):
    rc, out = run(agg, tmp_path)
    assert "Not provided (no `--realized` input)." in out.read_text()


def test_realized_numbers_are_derived(agg):
    rel = json.loads(REALIZED.read_text())
    text = vr.render(agg, rel)
    sec = text.split("## Twin vs. realized")[1].split("## Caveats")[0]
    nums = vr.numbers_of(agg, rel)["realized"]
    allowed = {float(nums["margin"] * 100), float(nums["mape_pct"]), float(nums["bias_pct"]), float(nums["hidden_months"])}
    for m in nums["months"]:
        allowed |= {float(m["month_index"]), float(m["days"])} | ({m["deviation_pct"]} if "deviation_pct" in m else set())
    found = {float(x) for x in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])", sec)}
    assert found <= allowed


REALIZED_BAD = {
    "unknown_key": lambda d: d.update(extra_secret_key=1),
    "row_key": lambda d: d["months"][0].update(extra_secret_key=1),
    "twin_key": lambda d: d["months"][0].update(twin_eur=1.0),
    "version": lambda d: d.update(schema_version=999),
    "rows13": lambda d: d.update(months=[d["months"][0]] * 13),
}


@pytest.mark.parametrize("name", REALIZED_BAD)
def test_invalid_realized_refused(agg, tmp_path, name):
    rel = json.loads(REALIZED.read_text())
    REALIZED_BAD[name](rel)
    with pytest.raises(SystemExit) as e:
        run_realized(agg, tmp_path, rel)
    assert "extra_secret_key" not in str(e.value) and "999" not in str(e.value)
    assert not (tmp_path / "rr.md").exists()


def test_realized_not_json_refused(agg, tmp_path):
    with pytest.raises(SystemExit):
        run_realized(agg, tmp_path, "not json")
    assert not (tmp_path / "rr.md").exists()


def test_out_inside_repo_refused_with_realized(agg, tmp_path):
    target = Path(vr.__file__).parent / "never_written.md"
    src, rel = tmp_path / "in.json", tmp_path / "rel.json"
    src.write_text(json.dumps(agg))
    rel.write_text(REALIZED.read_text())
    with pytest.raises(SystemExit):
        vr.main(["--in", str(src), "--out", str(target), "--realized", str(rel)])
    assert not target.exists()
