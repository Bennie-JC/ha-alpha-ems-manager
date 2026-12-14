"""The committed docs/dashboards/alpha-ems.yaml is the generator's output."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from tests.entity_ids import (
    ALL_ENTITY_IDS,
    EMERGENCY_RESERVE_ENTITY_IDS,
    EXPECTATION_OPTIONAL_ENTITIES,
    OUTAGE_ENTITY_IDS,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "export_dashboard.py"
COMMITTED = ROOT / "docs" / "dashboards" / "alpha-ems.yaml"


def _load_script():
    spec = importlib.util.spec_from_file_location("export_dashboard", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_yaml_equals_generator_output():
    expected = _load_script().render()
    assert COMMITTED.read_text(encoding="utf-8") == expected, (
        "run `python scripts/export_dashboard.py` and commit the result"
    )


def test_check_mode_reports_a_stale_file(tmp_path):
    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    module.TARGET.write_text("stale\n", encoding="utf-8")
    assert module.main(["--check"]) == 1
    assert module.TARGET.read_text(encoding="utf-8") == "stale\n"
    assert module.main([]) == 0
    assert module.main(["--check"]) == 0


def test_export_has_no_retired_or_unknown_sensor():
    text = _load_script().render()
    assert "actual_load_so_far" not in text
    # The system status sensor exists (sensor.py, #1095); only the entity id the
    # integration really registers may appear, never a guessed one.
    assert "sensor.alpha_ems_manager_system_status" not in text
    assert "sensor.alpha_ems_system_status" in text


def test_export_only_references_registered_entities():
    text = _load_script().render()
    referenced = set(re.findall(r"(?:binary_)?sensor\.alpha_ems_\w+", text))
    known = (
        set(ALL_ENTITY_IDS)
        | set(OUTAGE_ENTITY_IDS)
        | set(EMERGENCY_RESERVE_ENTITY_IDS)
        | set(EXPECTATION_OPTIONAL_ENTITIES)
        | {"binary_sensor.alpha_ems_problem"}
    )
    assert referenced - known == set()


def test_header_and_docs_explain_the_device_name_prefix():
    header = "".join(
        line for line in COMMITTED.read_text(encoding="utf-8").splitlines(True)[:12]
    )
    assert "device name" in header
    assert "auto_dashboard" in header
    assert "Developer tools" in header
    for lang in ("en", "nl"):
        text = (ROOT / "docs" / lang / "dashboard.md").read_text(encoding="utf-8")
        assert "sensor.alpha_ems_manager_*" in text, lang
        assert "auto_dashboard" in text, lang
