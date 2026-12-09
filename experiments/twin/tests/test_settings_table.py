import importlib.util
import json
from pathlib import Path

import pytest

TWIN = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("settings_table", TWIN / "scripts" / "settings_table.py")
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

SAMPLE = TWIN / "results" / "synthetic-2027-current" / "sample-weeks"


def _strat(v):
    return {"savings_vs_no_battery_eur": v, "cycles": 1.0, "degradation_eur": 0.5}


def _write(root, d, w, strategies, timing="skip", meta=None):
    p = root / d / w
    p.mkdir(parents=True, exist_ok=True)
    (p / "summary.json").write_text(json.dumps({"strategies": strategies}))
    if timing != "skip":
        (p / "timings.json").write_text(json.dumps(timing))
    if meta:
        (p / "meta.json").write_text(json.dumps(meta))


T = {"current_integration": {"dp_calls": 10, "dp_mean_ms": 5.0, "dp_p95_ms": 9.0}}


def _tree(tmp_path, dirs, ems_timing=T):
    for w in st.WEEKS:
        _write(tmp_path, "live", w, {
            "current_integration": _strat(2), "perfect_foresight_lp": _strat(4),
            "self_consumption": _strat(1), "mpc_lp": _strat(3)}, T)
        for d in dirs:
            if d == "ems":
                _write(tmp_path, d, w, {"ems_lp": _strat(3.5)}, ems_timing)
            elif d != "live":
                _write(tmp_path, d, w, {"current_integration": _strat(2), "perfect_foresight_lp": _strat(4)}, T)
    return tmp_path


def _line(out, prefix):
    return [ln for ln in out.splitlines() if ln.startswith(prefix)]


def test_all_dirs_one_row_each_with_interval_and_ems(tmp_path):
    _tree(tmp_path, ["live", "degradation", "fine", "matched-eff", "degradation-quarterly", "ems"])
    out = st.main(tmp_path)
    table = out.split("### Cycles")[0]
    for label in ("P0 live (quarterly)", "P1 degradation (hourly)", "P2 fine (hourly)", "P3 matched-eff (hourly)",
                  "P1 degradation (quarterly)", "ems_lp"):
        assert len(_line(table, f"| {label} |")) == 1
    assert "n/a" not in table


def test_meta_overrides_default_interval(tmp_path):
    _tree(tmp_path, ["live", "degradation"])
    for w in st.WEEKS:
        _write(tmp_path, "degradation", w, {"current_integration": _strat(2), "perfect_foresight_lp": _strat(4)}, T, {"dp_replan_every": 1})
    assert "| P1 degradation (quarterly) |" in st.main(tmp_path)


def test_ems_without_timing_key_is_na_in_runtime_table(tmp_path):
    _tree(tmp_path, ["live", "ems"], ems_timing={})
    out = st.main(tmp_path)
    rt = out.split("### DP runtime per call")[1]
    assert "| ems_lp | n/a | n/a / n/a / n/a / n/a | n/a / n/a / n/a / n/a |" in rt


def test_missing_dir_and_week_render_na(tmp_path):
    _tree(tmp_path, ["live", "degradation"])
    (tmp_path / "degradation" / "2025-04-14" / "summary.json").unlink()
    out = st.main(tmp_path)
    assert "| P3 matched-eff (hourly) | n/a | n/a | n/a | n/a | n/a |" in out
    row = _line(out, "| P1 degradation (hourly) |")[0]
    assert row.split("|")[3].strip() == "n/a"


def test_main_on_empty_tree_does_not_raise(tmp_path):
    assert "n/a" in st.main(tmp_path)


@pytest.mark.skipif(not SAMPLE.exists(), reason="sample-weeks results not present")
def test_golden_committed_tree():
    out = st.main(SAMPLE)
    assert _line(out, "| P0 live")[0].endswith("| +11.94 (61 %) |")
    assert _line(out, "| P1 degradation")[0].endswith("| +9.77 (50 %) |")
    assert _line(out, "| P2 fine")[0].endswith("| +11.58 (60 %) |")
    assert "- P0 live (quarterly): +11.94 €" in out
    assert _line(out, "| mpc_lp |")[0].endswith("| +20.33 (105 %) |")
    assert _line(out, "| perfect_foresight_lp |")[0].endswith("| +19.43 (100 %) |")
    assert _line(out, "| self_consumption")[0].endswith("| +10.40 (54 %) |")
