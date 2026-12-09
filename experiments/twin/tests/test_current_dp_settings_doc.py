"""The settings doc reports the staged P3 / quarterly-P1 / ems runs and the committed aggregates are public-only."""
import json
import re
from pathlib import Path

TWIN = Path(__file__).resolve().parents[1]
DOC = (TWIN / "CURRENT_DP_SETTINGS.md").read_text()
ROOT = TWIN / "results" / "synthetic-2027-current" / "sample-weeks"
WEEKS = ["2025-01-13", "2025-04-14", "2025-07-14", "2025-10-13"]
NEW_DIRS = ["matched-eff", "degradation-quarterly", "ems"]
FILES = {"summary.json", "summary.md", "REPORT.md", "daily.csv", "timings.json"}
REPLACEMENT = (
    "P3 matched-eff and a quarterly P1 were run on the four public weeks (see Results); jobs listed as not run "
    "(time limit) did not finish. **P1 and P2 are hourly** in the original table."
)


def _section(start, stop):
    i = DOC.index(start)
    return DOC[i : DOC.index(stop, i)]


def test_old_not_run_sentences_are_gone():
    assert not re.search(r"P3\W+matched-eff\W+was not run", DOC)
    assert not re.search(r"a quarterly P1\W+was not run", DOC)
    assert REPLACEMENT in DOC


def test_table_has_the_new_rows():
    for label in ("P3 matched-eff (hourly)", "P1 degradation (quarterly)", "| ems_lp |"):
        assert label in DOC
    assert "ems_lp_pessimistic" in DOC


def test_bound_wording_and_end_soc_for_the_bound_rows():
    assert "near-upper-bound" in DOC
    assert "end_soc_kwh" in DOC
    assert re.search(r"\| ems_lp \|", DOC) and re.search(r"\| perfect_foresight_lp \|", DOC)


def test_reproduce_block_and_results_line():
    repro = DOC[DOC.index("## Reproduce") :]
    assert "--seed 42" in repro
    results = repro[repro.index("Results:") :]
    for kw in ("matched-eff", "degradation-quarterly", "ems"):
        assert kw in repro
        assert kw in results


def test_golden_values_unchanged():
    for v in ("+11.94", "+9.77", "+11.58"):
        assert DOC.count(v) >= 2


def test_new_run_dirs_hold_exactly_the_runner_files_or_a_time_limit_row():
    for d in NEW_DIRS:
        for w in WEEKS:
            p = ROOT / d / w
            if p.exists():
                assert {f.name for f in p.iterdir()} == FILES, p
            else:
                assert re.search(rf"not run \(time limit\).*{d}.*{w}|{d}.*{w}.*not run \(time limit\)", DOC), p


def test_new_summaries_are_public_only():
    for d in NEW_DIRS:
        for f in (ROOT / d).glob("*/summary.json"):
            s = json.loads(f.read_text())
            assert s["calibration"] == "none/example", f
            assert s["external_files_sha256"] == "none", f
