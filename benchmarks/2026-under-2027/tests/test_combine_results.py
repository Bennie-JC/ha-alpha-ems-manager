"""combine_results: views, scaling, missing groups, sensitivity range."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import combine_results as cr
import private_results

from tools.simulation.privacy import PrivacyError


def _row(cost: float) -> dict:
    row = dict.fromkeys(cr.SUM_KEYS, 0.0)
    return row | {
        "adjusted_cost_eur": cost,
        "total_cost_eur": cost,
        "energy_tax_owed_eur": 5.0,
        "tax_reduction_eur": 8.0,
    }


def _month(month, days, costs, modelled=False, complete=True):
    return {
        "month": month,
        "quarters_simulated": int(days * 96),
        "modelled": modelled,
        "complete": complete,
        "strategies": {n: _row(c) for n, c in costs.items()},
    }


CAL_SHA = cr.cs.CANONICAL_SHA256  # pinned; the file itself is outside git
# The private group files the final table reads (sha256 in results/MANIFEST.md).
GROUP_FILES = (
    "reference.json",
    "s3.json",
    "s4.json",
    "variants.json",
    "joint.json",
    "sensitivity.json",
    "split_proof.json",
)


def _write(d: Path, name: str, data, sha: str | None = CAL_SHA) -> None:
    """Group file; a data file declares the canonical calibration by default."""
    if isinstance(data, dict) and "monthly" in data and sha is not None:
        data = {"calibration_sha256": sha} | data
    (d / f"{name}.json").write_text(json.dumps(data))


@pytest.fixture
def rdir(tmp_path):
    base = [
        _month("2026-01", 31, {"S0": 100.0, "R": 50.0}, modelled=True),
        _month("2026-03", 31, {"S0": 40.0, "R": 4.0}, modelled=True),
        _month("2026-04", 30, {"S0": 30.0, "R": 3.0}),
        _month("2026-05", 20, {"S0": 99.0, "R": 9.0}, complete=False),
    ]
    _write(tmp_path, "reference", {"monthly": base})
    _write(
        tmp_path,
        "s3",
        {
            "monthly": [
                _month(
                    m["month"],
                    m["quarters_simulated"] / 96,
                    {"S3": 20.0},
                    m["modelled"],
                    m["complete"],
                )
                for m in base
            ]
        },
    )
    return tmp_path


def test_views_follow_the_runner_and_skip_incomplete_months(rdir):
    res = cr.combine(rdir)
    assert res["measured_only"]["months"] == ["2026-04"]
    assert res["modelled"]["months"] == ["2026-01", "2026-03"]
    assert res["full_year"]["months"] == ["2026-01", "2026-03", "2026-04"]
    fy = res["full_year"]
    assert fy["strategies"]["S0"]["adjusted_cost_eur"] == pytest.approx(170)
    assert fy["strategies"]["S3"]["adjusted_cost_eur"] == pytest.approx(60)
    assert fy["days"] == pytest.approx(92)
    assert fy["uncovered_days"] == pytest.approx(365 - 92)
    assert fy["scaled_to_365"]["S0"]["adjusted_cost_eur"] == pytest.approx(
        170 * 365 / 92
    )


def test_measured_only_year_is_linear_and_separate(rdir):
    res = cr.combine(rdir)
    assert res["measured_only_year"]["strategies"]["S0"][
        "adjusted_cost_eur"
    ] == pytest.approx(30 * 365 / 30)


def test_missing_groups_and_files_are_listed_not_fatal(rdir):
    res = cr.combine(rdir)
    assert res["missing_groups"] == ["s4", "variants", "joint"]
    assert set(res["missing_files"]) == {"sensitivity.json", "split_proof.json"}
    assert "Missing" in cr.render(res)


def test_groups_that_disagree_are_refused(rdir):
    _write(rdir, "s0", {"monthly": [_month("2026-04", 30, {"S0": 31.0})]})
    with pytest.raises(ValueError, match="disagree"):
        cr.combine(rdir)
    _write(rdir, "s0", {"monthly": [_month("2026-04", 29, {"S0": 30.0})]})
    with pytest.raises(ValueError, match="period"):
        cr.combine(rdir)


def test_no_measured_month_or_quarter_count_fails(tmp_path):
    _write(
        tmp_path, "reference", {"monthly": [_month("2026-01", 31, {"S0": 1.0}, True)]}
    )
    with pytest.raises(ValueError, match="no complete measured"):
        cr.combine(tmp_path)
    _write(tmp_path, "reference", {"monthly": [{"month": "2026-04", "strategies": {}}]})
    with pytest.raises(ValueError, match="quarter count"):
        cr.combine(tmp_path)


def test_sensitivity_range_and_split_proof_pass_through(rdir):
    _write(
        rdir,
        "sensitivity",
        {
            "house_up": {"S0": 190.0, "S3": {"full_year_eur": 70.0}},
            "house_dn": {"S0": 150.0, "junk": "x"},
        },
    )
    _write(rdir, "split_proof", {"identical": True})
    res = cr.combine(rdir)
    s0 = res["sensitivity"]["S0"]
    assert (s0["low_eur"], s0["high_eur"], s0["nominal_eur"]) == (150.0, 190.0, 170.0)
    assert res["sensitivity"]["S3"]["high_eur"] == 70.0
    assert "junk" not in res["sensitivity"]
    assert res["split_proof"] == {"identical": True}
    assert res["missing_files"] == []


def test_cli_writes_json_and_markdown(rdir, tmp_path_factory):
    out = tmp_path_factory.mktemp("out") / "o"
    assert cr.main(["--results-dir", str(rdir), "--out", str(out)]) == 0
    assert (
        json.loads((out / "annual.json").read_text())["cost_key"] == "adjusted_cost_eur"
    )
    assert "simulated" in (out / "annual.md").read_text().lower()


def test_old_group_names_are_read_as_aliases(rdir):
    (rdir / "reference.json").rename(rdir / "base.json")
    _write(rdir, "s4s5", {"monthly": [_month("2026-04", 30, {"S4": 21.0})]})
    res = cr.combine(rdir)
    assert "reference" not in res["missing_groups"]
    assert "s4" not in res["missing_groups"]
    assert res["measured_only"]["strategies"]["S4"]["adjusted_cost_eur"] == 21.0


def test_alias_and_canonical_file_must_still_agree(rdir):
    _write(rdir, "base", {"monthly": [_month("2026-04", 30, {"S0": 77.0})]})
    with pytest.raises(ValueError, match="disagree"):
        cr.combine(rdir)


def test_s4_status_file_is_a_note_and_reports_s3_figures(rdir):
    # exact shape of results/s4.json on agent/benchmark-2026
    _write(
        rdir,
        "s4",
        {
            "status": "S4 equals S3",
            "reason": "line-116 planner plans identically to the S3 release by default",
        },
    )
    res = cr.combine(rdir)
    assert res["notes"][0]["file"] == "s4.json"
    assert res["notes"][0]["equals"] == {"S4": "S3"}
    assert "s4" not in res["missing_groups"]
    fy = res["full_year"]["strategies"]
    assert fy["S4"]["adjusted_cost_eur"] == fy["S3"]["adjusted_cost_eur"]
    md = cr.render(res)
    assert "s4: S4 equals S3" in md and "S3's figures" in md


def test_status_note_without_the_target_strategy_is_listed_but_not_applied(tmp_path):
    _write(tmp_path, "reference", {"monthly": [_month("2026-04", 30, {"S0": 1.0})]})
    _write(tmp_path, "s4", {"status": "S4 equals S3", "reason": "x"})
    res = cr.combine(tmp_path)
    assert "equals" not in res["notes"][0]
    assert "S4" not in res["full_year"]["strategies"]


def test_status_note_without_status_text_does_not_crash(tmp_path):
    _write(tmp_path, "reference", {"monthly": [_month("2026-04", 30, {"S0": 1.0})]})
    _write(tmp_path, "s3", {"reason": "not run"})
    assert cr.combine(tmp_path)["notes"][0]["status"] == ""


def test_default_proof_uses_the_pinned_hash_without_a_file(rdir):
    """The canonical file is kept outside git: the default compares the groups
    with the pinned sha256 and records the canonical label."""
    assert CAL_SHA == "1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff"
    res = cr.combine(rdir, None)
    assert res["calibration_sha256"] == CAL_SHA
    assert res["calibration_file"] == cr.cs.CANONICAL_LABEL


# calibration proof ---------------------------------------------------------
def test_records_the_calibration_file_and_each_group_hash(rdir):
    res = cr.combine(rdir)
    assert res["calibration_sha256"] == CAL_SHA
    assert res["calibration_file"].endswith("config/calibration.2026.json")
    assert res["group_calibration"]["reference.json"] == {
        "declared_sha256": CAL_SHA,
        "declared_file": None,
        "proven": True,
        "kind": "data",
    }
    assert res["calibration_not_proven"] == [] and res["not_proven"] is None
    md = cr.render(res)
    assert CAL_SHA in md and "| reference.json |" in md


@pytest.mark.parametrize("sha", [None, "0" * 64])
def test_group_without_or_with_another_hash_is_excluded_and_listed(rdir, sha):
    # same shape as results/variants.json on agent/benchmark-2026-c2-variants
    _write(
        rdir,
        "variants",
        {
            "schema_version": 1,
            "tariff_regime": "2027",
            "planner": {},
            "variants": {},
            "monthly": [_month("2026-04", 30, {"S5-h24": 7.0})],
            "annual": {},
            "calibration_file": "config/calibration.2026.json",
        },
        sha=sha,
    )
    res = cr.combine(rdir)
    assert res["calibration_not_proven"] == ["variants.json"]
    assert res["group_calibration"]["variants.json"]["declared_sha256"] == sha
    assert "S5-h24" not in res["full_year"]["strategies"]
    assert "S5-h24" not in res["measured_only"]["strategies"]
    assert res["not_proven"]["strategies"]["S5-h24"]["adjusted_cost_eur"] == 7.0
    md = cr.render(res)
    assert "## Calibration not proven (excluded from the totals above)" in md
    assert "calibration not proven" in md


def test_unproven_groups_alone_give_no_totals(tmp_path):
    _write(
        tmp_path,
        "reference",
        {"monthly": [_month("2026-04", 30, {"S0": 1.0})]},
        sha=None,
    )
    with pytest.raises(ValueError, match="proven calibration"):
        cr.combine(tmp_path)


def test_other_calibration_file_changes_what_is_proven(rdir, tmp_path_factory):
    other = tmp_path_factory.mktemp("cal") / "cal.json"
    other.write_bytes(cr.cs.EXAMPLE.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="proven calibration"):
        cr.combine(rdir, other)


def test_real_reference_and_s4_files_carry_the_canonical_hash(tmp_path):
    for name in ("reference.json", "s4.json"):
        shutil.copy(private_results.path(name), tmp_path / name)
    res = cr.combine(tmp_path)
    assert res["group_calibration"]["reference.json"]["proven"] is True
    assert res["group_calibration"]["s4.json"]["kind"] == "data"
    assert res["group_calibration"]["s4.json"]["proven"] is True
    assert res["calibration_not_proven"] == []
    assert {"S0", "S1", "S2", "R", "S4"} <= set(res["full_year"]["strategies"])


def test_real_reference_without_its_hash_is_not_proven(tmp_path):
    ref = json.loads(private_results.path("reference.json").read_text())
    ref.pop("calibration_sha256")
    ref.pop("calibration_file")
    (tmp_path / "reference.json").write_text(json.dumps(ref))
    with pytest.raises(ValueError, match="proven calibration"):
        cr.combine(tmp_path)


def test_s4_equals_s3_inherits_the_proof_of_s3(rdir):
    _write(rdir, "s4", {"status": "S4 equals S3", "reason": "default-off"})
    res = cr.combine(rdir)
    assert "S4" in res["full_year"]["strategies"]
    s3 = json.loads((rdir / "s3.json").read_text())
    _write(rdir, "s3", s3 | {"calibration_sha256": "f" * 64}, sha=None)
    res = cr.combine(rdir)
    assert "S3" not in res["full_year"]["strategies"]
    assert "S4" not in res["full_year"]["strategies"]
    assert set(res["not_proven"]["strategies"]) == {"S3", "S4"}


# ------------------------------------------------------------ final table (O-0139)

OFFICIAL = {
    "S0": 1203.25,
    "S1": 916.53,
    "S2": 916.53,
    "R": 672.90,
    "S3": 827.42,
    "S4": 827.42,
    "J_causal": 822.68,
    "J_perfect_foresight_theoretical": 667.20,
    "S5-h24": 769.39,
    "S5-m002": 767.17,
    "S5-m005": 778.20,
    "S5-profile": 827.42,
    "S5-sigma0": 679.27,
    "S5-zero": 767.71,
}


@pytest.fixture
def real(tmp_path):
    """Copy of every private group file (never re-computed)."""
    for name in GROUP_FILES:
        shutil.copy(private_results.path(name), tmp_path / name)
    return tmp_path


def test_final_table_gives_every_official_hard_end_figure(real):
    res = cr.combine(real)
    rows = res["final"]["strategies"]
    assert {n: round(r["total_cost_eur"], 2) for n, r in rows.items()} == OFFICIAL
    assert all(r["status"] == cr.OFFICIAL for r in rows.values())
    assert round(rows["J_causal"]["adjusted_cost_eur"], 2) == 822.62
    for name in set(OFFICIAL) - {"S0", "S1", "S2"}:
        assert rows[name]["end_condition"] == "end SoC = start SoC (hard end)", name
        assert rows[name]["end_soc_vs_start_pct"] == 100.0
    assert rows["S0"]["end_condition"] == "no battery use"
    assert rows["S1"]["end_condition"].startswith("end SoC 80 % of the start")
    # relative only: no absolute SoC kWh in the final table (battery size, D-0488)
    for row in rows.values():
        assert not {"start_soc_kwh", "end_soc_kwh", "residual_kwh"} & row.keys()
    assert rows["S4"]["by_month"] == rows["S3"]["by_month"]
    period = res["final"]["period"]
    assert len(period["months"]) == 12 and len(period["complete_months"]) == 11
    assert round(period["days"], 2) == 360.71


def test_final_table_differences_gaps_cycles_and_kinds(real):
    rows = cr.combine(real)["final"]["strategies"]
    s3 = rows["S3"]
    assert round(s3["delta_vs_baseline"]["S0"], 2) == round(827.42 - 1203.25, 2)
    assert round(s3["delta_vs_baseline"]["S1"], 2) == -89.10
    assert round(s3["gap_to_perfect_foresight_eur"]["R"], 2) == 154.53
    assert list(rows["J_causal"]["gap_to_perfect_foresight_eur"]) == [
        "J_perfect_foresight_theoretical"
    ]
    assert (
        round(rows["J_causal"]["gap_to_perfect_foresight_eur"][cr.PERFECT_JOINT], 2)
        == 155.48
    )
    assert round(s3["cycles"], 1) == 155.9 and round(s3["wear_eur"], 2) == 152.03
    kinds = {n: r["kind"] for n, r in rows.items()}
    assert {n for n, k in kinds.items() if k == "theoretical"} == {
        "R",
        "S5-sigma0",
        "J_perfect_foresight_theoretical",
    }
    assert {n for n, k in kinds.items() if k == cr.NOISY} == {
        "S5-h24",
        "S5-m002",
        "S5-m005",
        "S5-zero",
    }
    order = list(rows)
    assert order.index("J_causal") < order.index("S5-h24") < order.index("R")


def test_free_end_figures_are_listed_apart_and_labelled_superseded(real):
    res = cr.combine(real)
    free = res["superseded"]
    assert {r["status"] for r in free} == {cr.SUPERSEDED}
    labels = {r["label"]: round(r["total_cost_eur"], 2) for r in free}
    assert labels["S3-free: s3 run without end condition"] == 828.43
    assert labels["S4-free: s4 run without end condition"] == 828.43
    assert labels["S5-profile: variants run without end condition"] == 828.43
    assert sum("split proof" in lb for lb in labels) == 1
    assert len(free) == 2 + 6 + 1
    official = {
        round(r["total_cost_eur"], 2) for r in res["final"]["strategies"].values()
    }
    assert 828.43 not in official
    md = cr.render_final(cr.final_document(res, real))
    table = md.split("## Non-official")[0]
    assert "828.43" not in table and "826.32" not in table
    assert md.count("SUPERSEDED / non-official") >= len(free)


def test_sensitivity_reads_the_committed_annual_eur_block(real):
    res = cr.combine(real)
    assert set(res["sensitivity"]) == {"R", "S3"}
    assert round(res["sensitivity"]["S3"]["low_eur"], 2) == 712.96
    doc = cr.final_document(res, real)
    assert doc["sensitivity"]["R"]["status"] == "base equals the official figure"
    assert doc["sensitivity"]["S3"]["status"] == cr.SUPERSEDED


def test_final_table_sums_the_partial_last_month(rdir):
    res = cr.combine(rdir)
    rows = res["final"]["strategies"]
    assert rows["S0"]["total_cost_eur"] == 100.0 + 40.0 + 30.0 + 99.0
    assert res["full_year"]["strategies"]["S0"][cr.COST_KEY] == 170.0
    assert rows["S0"]["delta_vs_baseline"] == {"S0": 0.0}
    assert rows["S3"]["gap_to_perfect_foresight_eur"] == {"R": 80.0 - 66.0}
    assert rows["S0"]["end_condition"].startswith("unknown")
    assert rows["S0"]["adjusted_cost_eur"] is None


def test_final_table_refuses_a_monthly_sum_that_differs_from_the_file_total(rdir):
    s3 = json.loads((rdir / "s3.json").read_text())
    total = _row(80.0) | {"start_soc_kwh": 5.0, "end_soc_kwh": 5.0}
    _write(rdir, "s3", s3 | {"annual": {"totals": {"S3": total}}})
    assert cr.combine(rdir)["final"]["strategies"]["S3"]["total_cost_eur"] == 80.0
    total["total_cost_eur"] = 80.5
    _write(rdir, "s3", s3 | {"annual": {"totals": {"S3": total}}})
    with pytest.raises(ValueError, match="differs from the file total"):
        cr.combine(rdir)


def test_final_table_reports_s4_from_a_status_note(rdir):
    _write(rdir, "s4", {"status": "S4 equals S3", "reason": "default-off"})
    rows = cr.combine(rdir)["final"]["strategies"]
    assert rows["S4"]["by_month"] == rows["S3"]["by_month"]
    assert rows["S4"]["reason"] == "status note: reported with S3's figures"
    assert rows["S4"]["label"] == cr.BASE_LABELS["S4"]


def test_final_document_passes_the_privacy_gate_and_refuses_entity_labels(real):
    res = cr.combine(real)
    doc = cr.final_document(res, real)
    assert {s["label"] for s in doc["sources"]} >= {
        "reference",
        "s3",
        "s4",
        "variants",
        "joint",
        "sensitivity",
        "split_proof",
    }
    res["final"]["strategies"]["S3"]["label"] = "sensor.house_power"
    with pytest.raises(PrivacyError):
        cr.final_document(res, real)


def test_committed_combined_files_are_reproduced_byte_for_byte(tmp_path_factory):
    names = ("combined.json", "combined.md")
    rdir = private_results.results_dir(*GROUP_FILES, *names)
    out = tmp_path_factory.mktemp("out") / "o"
    assert cr.main(["--results-dir", str(rdir), "--out", str(out)]) == 0
    for name in names:
        assert (out / name).read_bytes() == (rdir / name).read_bytes(), name
