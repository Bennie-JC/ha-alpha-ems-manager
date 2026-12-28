"""The canonical calibration and how runners/run_continuous.py records it.

The canonical file is kept outside git (D-0487/D-0488): its own values are only
checked when ``BENCH_CALIBRATION`` points at it; the recording logic runs on the
fictional example and on a stand-in canonical copy of it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BASE / "scripts"))

import calibration_source as cs  # noqa: E402
import flex_loads as fl  # noqa: E402
import private_results  # noqa: E402
import strategies as st  # noqa: E402
from calibration_fixtures import (  # noqa: E402
    REAL_CALIBRATION,
    install_fake_canonical,
    needs_real_calibration,
)

CAL_PATH = cs.EXAMPLE  # fictional values; the canonical file is outside git
_spec = importlib.util.spec_from_file_location(
    "run_continuous", _BASE / "runners" / "run_continuous.py"
)
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


@pytest.fixture
def fake_canonical(tmp_path, monkeypatch) -> Path:
    """A copy of the example pinned as canonical and set in BENCH_CALIBRATION."""
    return install_fake_canonical(monkeypatch, tmp_path)


@needs_real_calibration
def test_canonical_file_loads_and_is_internally_consistent():
    """The real file (no values written here): loader, flex section, relations."""
    path = REAL_CALIBRATION
    raw = json.loads(path.read_text())
    cal = st.load_calibration(path)
    assert cs.sha256(path) == cs.CANONICAL_SHA256
    assert raw["round_trip_efficiency"] == pytest.approx(
        cal.eff_charge * cal.eff_discharge, abs=1e-4
    )
    assert raw["wear_eur_per_kwh_throughput"] == pytest.approx(
        cal.wear_eur_per_dc_kwh / 2, abs=1e-5
    )
    assert cal.floor_frac <= cal.reserve_frac <= raw["reserve_frac_winter"] < 1
    assert cal.start_soc_frac == raw["end_soc_frac"]
    # one file also serves the joint run (flex section read by flex_loads)
    assert fl.load_flex_spec(path).boiler is not None
    ident = rc.calibration_identity(path)
    assert ident == {
        "calibration_file": cs.CANONICAL_LABEL,
        "calibration_sha256": cs.CANONICAL_SHA256,
    }


def test_example_has_every_key_of_the_canonical_structure():
    raw = json.loads(CAL_PATH.read_text())
    assert "NOT the household" in raw["_comment"]
    cal = st.load_calibration(CAL_PATH)
    assert raw["round_trip_efficiency"] == pytest.approx(
        cal.eff_charge * cal.eff_discharge, abs=1e-4
    )
    assert raw["wear_eur_per_kwh_throughput"] == pytest.approx(
        cal.wear_eur_per_dc_kwh / 2, abs=1e-5
    )
    assert fl.load_flex_spec(CAL_PATH).boiler is not None
    if REAL_CALIBRATION is not None:
        assert (
            raw.keys() - {"_comment"} == json.loads(REAL_CALIBRATION.read_text()).keys()
        )


def test_run_continuous_records_label_and_sha256_of_the_canonical_bytes(
    fake_canonical,
):
    ident = rc.calibration_identity(fake_canonical)
    assert ident["calibration_file"] == cs.CANONICAL_LABEL
    assert ident["calibration_file"] == (
        "benchmarks/2026-under-2027/config/calibration.2026.json"
    )
    assert (
        ident["calibration_sha256"]
        == hashlib.sha256(fake_canonical.read_bytes()).hexdigest()
    )


def test_run_continuous_records_a_repo_file_by_its_path():
    ident = rc.calibration_identity(CAL_PATH)
    assert ident["calibration_file"] == (
        "benchmarks/2026-under-2027/config/calibration.example.json"
    )


def test_identity_of_a_file_outside_the_repo_shows_only_its_name(tmp_path):
    p = tmp_path / "cal.json"
    p.write_bytes(CAL_PATH.read_bytes() + b" ")
    ident = rc.calibration_identity(p)
    assert ident["calibration_file"] == "cal.json"
    assert (
        ident["calibration_sha256"]
        != rc.calibration_identity(CAL_PATH)["calibration_sha256"]
    )


def test_winter_rule_comes_from_the_file_and_defaults_when_absent(tmp_path):
    raw = json.loads(CAL_PATH.read_text())
    months = tuple(raw["reserve_winter_months"])
    assert rc.winter_rule(CAL_PATH) == (raw["reserve_frac_winter"], months)
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"reserve_frac": 0.3}))
    assert rc.winter_rule(bare) == (rc.WINTER_RESERVE_FRAC, rc.WINTER_MONTHS)
    other = tmp_path / "other.json"
    other.write_text(
        json.dumps({"reserve_frac_winter": 0.5, "reserve_winter_months": [12]})
    )
    assert rc.winter_rule(other) == (0.5, (12,))


def test_reserve_array_uses_the_winter_value_by_local_date():
    cal = st.load_calibration(CAL_PATH)
    winter, months = rc.winter_rule(CAL_PATH)
    starts = [
        datetime(2026, 1, 15, 12, tzinfo=UTC),
        datetime(2026, 7, 15, 12, tzinfo=UTC),
        datetime(2026, 10, 31, 23, 30, tzinfo=UTC),  # 1 Nov 00:30 local
    ]
    res = rc.reserve_array(cal, starts, [0, 1, 2], winter, months)
    w, s = winter * cal.capacity_kwh, cal.reserve_frac * cal.capacity_kwh
    assert winter != cal.reserve_frac
    assert res == pytest.approx([w, s, w])


def test_private_reference_declares_the_canonical_calibration():
    ref = json.loads(private_results.path("reference.json").read_text())
    assert ref["calibration_sha256"] == cs.CANONICAL_SHA256
    assert ref["calibration_file"].endswith(cs.CANONICAL_REL)
