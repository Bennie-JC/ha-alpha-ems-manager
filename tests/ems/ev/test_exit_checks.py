"""The read-only shadow-exit readiness checks: ok / missing / unknown each."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.ev.exit_checks import (
    build_shadow_exit_checks,
    charger_write_readback_check,
    import_limit_check,
    plan_restore_check,
)


def test_three_named_checks_in_order() -> None:
    checks = build_shadow_exit_checks({}, None, None)
    assert [c["name"] for c in checks] == [
        "charger_write_readback",
        "plan_restore_after_restart",
        "import_limit_known",
    ]
    assert all(set(c) == {"name", "status", "evidence"} for c in checks)


def test_readback_ok_only_with_evidence() -> None:
    state = {"last_written": [10.0], "readback_matches_write": True}
    check = charger_write_readback_check(state)
    assert check["status"] == "ok"
    assert check["evidence"] == {"write_recorded": True, "readback_matched": True}


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (
            {"last_written": [10.0], "readback_matches_write": False},
            "no_matching_readback",
        ),
        (
            {"last_written": [10.0], "readback_matches_write": None},
            "no_matching_readback",
        ),
        ({"readback_matches_write": None}, "no_write"),
        ({"readback_matches_write": True}, "no_write"),
    ],
)
def test_readback_missing(state: dict, reason: str) -> None:
    check = charger_write_readback_check(state)
    assert check["status"] == "missing"
    assert check["evidence"]["reason"] == reason


@pytest.mark.parametrize("state", [None, "x", 3])
def test_readback_unknown_when_unreadable(state: object) -> None:
    check = charger_write_readback_check(state)
    assert check["status"] == "unknown"
    assert check["evidence"]["reason"] == "write_state_unreadable"


def test_readback_unknown_when_snapshot_lacks_evidence() -> None:
    """A snapshot without a verdict key stays unknown."""
    check = charger_write_readback_check({"last_written": [10.0], "written_at": "t"})
    assert check["status"] == "unknown"
    assert check["evidence"]["reason"] == "readback_not_persisted"


def test_readback_ok_for_true_verdict_from_a_real_snapshot() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.easee_write import EvWriteState

    state = EvWriteState(
        last_written=10.0,
        written_at=datetime(2026, 1, 1, tzinfo=UTC),
        readback_matches_write=True,
    )
    check = charger_write_readback_check(state.snapshot())
    assert check["status"] == "ok"


def test_readback_missing_for_false_verdict() -> None:
    check = charger_write_readback_check(
        {"last_written": [10.0], "readback_matches_write": False}
    )
    assert check["status"] == "missing"


def test_readback_unknown_when_verdict_invalid() -> None:
    check = charger_write_readback_check(
        {"last_written": [1.0], "readback_matches_write": "yes"}
    )
    assert check["status"] == "unknown"


def test_plan_restore_ok_missing_unknown() -> None:
    assert plan_restore_check("restored")["status"] == "ok"
    assert plan_restore_check("restored")["evidence"] == {"outcome": "restored"}
    for outcome in ("empty", "rejected:version", "rejected:need_delta"):
        check = plan_restore_check(outcome)
        assert check["status"] == "missing"
        assert check["evidence"] == {"outcome": outcome}
    none = plan_restore_check(None)
    assert none["status"] == "unknown"
    assert none["evidence"]["reason"] == "no_restart_measured"
    assert plan_restore_check(5)["status"] == "unknown"
    assert plan_restore_check("weird")["status"] == "unknown"


def test_import_limit_ok_missing_unknown() -> None:
    ok = import_limit_check(11.0)
    assert ok["status"] == "ok"
    assert ok["evidence"] == {"import_limit_kw": 11.0}
    assert import_limit_check("7.5")["status"] == "ok"
    for unset in (None, ""):
        check = import_limit_check(unset)
        assert check["status"] == "missing"
        assert check["evidence"]["reason"] == "option_unset"


@pytest.mark.parametrize(
    "value", [0, -1.0, float("nan"), float("inf"), "abc", True, [1], object()]
)
def test_import_limit_unknown_when_invalid(value: object) -> None:
    check = import_limit_check(value)
    assert check["status"] == "unknown"
    assert check["evidence"]["reason"] == "value_invalid"


def test_unavailable_sources_all_unknown_with_reason() -> None:
    checks = build_shadow_exit_checks(None, None, object())
    assert [c["status"] for c in checks] == ["unknown"] * 3
    assert all(c["evidence"]["reason"] for c in checks)
