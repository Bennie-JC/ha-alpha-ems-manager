"""``log_problems`` of the HA integration smoke: one tolerated ERROR, the rest fails."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = "custom_components.alpha_ems_manager.ems_runner"
HEAD = "2026-12-22 11:15:57.412+00:00 ERROR (MainThread) "


def _module():
    spec = importlib.util.spec_from_file_location(
        "ha_integration_smoke", ROOT / "scripts" / "ha_integration_smoke.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(tmp_path: Path, *lines: str):
    log = tmp_path / "home-assistant.log"
    log.write_text("\n".join(lines) + "\n")
    return _module().log_problems(log)


def test_no_forecast_skip_escalation_is_tolerated_and_listed(tmp_path):
    first = f"{HEAD}[{RUNNER}] EMS plan round skipped 3 rounds in a row: no_forecast"
    second = f"{HEAD}[{RUNNER}] EMS plan round skipped 4 rounds in a row: no_forecast"
    problems, tolerated = _run(tmp_path, first, second)
    assert problems == []
    assert tolerated == [first, second]


def test_other_skip_reason_still_fails(tmp_path):
    line = f"{HEAD}[{RUNNER}] EMS plan round skipped 3 rounds in a row: no_prices"
    problems, tolerated = _run(tmp_path, line)
    assert problems == [line]
    assert tolerated == []


def test_same_message_from_another_logger_still_fails(tmp_path):
    line = (
        f"{HEAD}[custom_components.alpha_ems_manager.coordinator] "
        "EMS plan round skipped 3 rounds in a row: no_forecast"
    )
    problems, tolerated = _run(tmp_path, line)
    assert problems == [line]
    assert tolerated == []


def test_trailing_text_after_the_pattern_still_fails(tmp_path):
    line = (
        f"{HEAD}[{RUNNER}] EMS plan round skipped 3 rounds in a row: no_forecast "
        "and something else"
    )
    problems, tolerated = _run(tmp_path, line)
    assert problems == [line]
    assert tolerated == []


def test_any_other_error_fails_next_to_a_tolerated_one(tmp_path):
    ok = f"{HEAD}[{RUNNER}] EMS plan round skipped 3 rounds in a row: no_forecast"
    bad = f"{HEAD}[custom_components.alpha_ems_manager.coordinator] boom"
    problems, tolerated = _run(tmp_path, ok, bad)
    assert problems == [bad]
    assert tolerated == [ok]


def test_integration_traceback_still_fails(tmp_path):
    problems, tolerated = _run(
        tmp_path,
        "Traceback (most recent call last):",
        '  File "/config/custom_components/alpha_ems_manager/x.py", line 1, in f',
        "ValueError: boom",
    )
    assert len(problems) == 1
    assert problems[0].startswith("Traceback")
    assert tolerated == []


def test_missing_log_fails(tmp_path):
    problems, tolerated = _module().log_problems(tmp_path / "absent.log")
    assert problems == ["home-assistant.log is missing"]
    assert tolerated == []


def test_smoke_config_sets_the_integration_logger_to_info(tmp_path):
    module = _module()
    module.seed_config_dir(tmp_path)
    text = (tmp_path / "configuration.yaml").read_text()
    assert "custom_components.alpha_ems_manager: info" in text
