"""Same-run dead-man alternation accepted by the dispatch read-back (#5097).

Mode: coordinator-ordered exception, no option (O-0106, 30-12-2026 06:48Z);
every read-back sequence that is not a same-run alternation behaves as before.
The night fixture below compares those sequences with the recorded pre-change
expectations and checks the written dispatch values.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.dispatch import deadman_minutes

FIELDS = const.EXECUTION_VERIFY_DISPATCH_FIELDS
NOW = datetime(2026, 12, 30, 3, 0, tzinfo=UTC)


def _coord(run_id: str | None = "A", fallback: bool = False):
    c = object.__new__(coord_mod.AlphaEmsCoordinator)
    c.hass = None
    c._schedule_options = None
    c._send_failure = None
    c._carried = SimpleNamespace(run_id=run_id) if run_id else None
    c._plan = None
    c._deadman_fallback_since = NOW if fallback else None
    c._deadman_review = lambda *a, **k: None
    return c


def _steps(c, n: int) -> list[float]:
    """Choose ``n`` dead-man durations, each following the last one written."""
    out: list[float] = []
    prev = None
    for _ in range(n):
        m = c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=prev), NOW)
        out.append(m)
        prev = m
    return out


def _check(c, monkeypatch, expected, **read) -> bool:
    snap = SimpleNamespace(
        dispatch_selected_mode=read.get("mode", expected.get("mode")),
        dispatch_setpoint_kw=read.get("power", expected.get("power")),
        dispatch_cutoff_percent=read.get("cutoff", expected.get("cutoff")),
        dispatch_duration_minutes=read.get("duration", expected.get("duration")),
        dispatch_pv_enabled=read.get("pv", expected.get("pv")),
    )
    c._expected_dispatch_fields = lambda _s: dict(expected)
    monkeypatch.setattr(coord_mod, "read_snapshot", lambda *a, **k: snap)
    return c._staged_write_landed(FIELDS, ())


def _exp(duration, mode=2, power=-3.0):
    return {"mode": mode, "power": power, "cutoff": 40.0, "duration": duration}


def _two_steps(c):
    first, second = _steps(c, 2)
    return first, second


def test_ac1_ac2_second_step_reads_back_first_value(monkeypatch) -> None:
    c = _coord()
    first, second = _two_steps(c)
    assert (first, second) == (3.0, 2.5)
    assert _check(c, monkeypatch, _exp(second), duration=first) is True
    assert c.readback_mismatches == []
    assert c.readback_mismatch_counts == {}
    assert c._send_failure is None
    assert c.readback_alternation_accepted_count == 1
    rec = c.readback_alternation_accepted[0]
    assert set(rec) == {"at", "attempt", "expected_duration", "got_duration", "run_id"}
    assert (rec["expected_duration"], rec["got_duration"], rec["run_id"]) == (
        2.5,
        3.0,
        "A",
    )


def test_ac1_mirror_case(monkeypatch) -> None:
    c = _coord()
    _steps(c, 3)  # 3.0, 2.5, 3.0
    assert _check(c, monkeypatch, _exp(3.0), duration=2.5) is True
    assert c.readback_alternation_accepted_count == 1


def test_ac2_list_capped_at_20(monkeypatch) -> None:
    c = _coord()
    _steps(c, 3)
    for _ in range(25):
        assert _check(c, monkeypatch, _exp(3.0), duration=2.5) is True
    assert c.readback_alternation_accepted_count == 25
    assert len(c.readback_alternation_accepted) == 20


@pytest.mark.parametrize("got", [5.0, 10.0, 2.0, 3.5, 20.0, 2.56])
def test_ac3_other_values_stay_mismatch(monkeypatch, got) -> None:
    c = _coord()
    _steps(c, 3)
    assert _check(c, monkeypatch, _exp(3.0), duration=got) is False
    assert c.readback_mismatch_counts == {"duration": 1}
    assert c.readback_alternation_accepted_count == 0


def test_ac3_fallback_pair_never_exempt(monkeypatch) -> None:
    c = _coord(fallback=True)
    first, second = _steps(c, 2)
    assert (first, second) == (5, 10)
    assert _check(c, monkeypatch, _exp(second), duration=first) is False
    assert c.readback_alternation_accepted_count == 0


def test_first_write_without_previous_step_accepts_other_pair_value(
    monkeypatch,
) -> None:
    """#5193: no previous step in the run (15:58 shape), both directions land."""
    c = _coord()
    first = _steps(c, 1)[0]
    assert first == 3.0 and c._deadman_run_steps[2] is None
    assert _check(c, monkeypatch, _exp(3.0), duration=2.5) is True
    assert _check(c, monkeypatch, _exp(2.5), duration=3.0) is True
    assert c._send_failure is None
    assert c.readback_mismatch_counts == {}
    assert c.readback_alternation_accepted_count == 2


def test_lagging_readback_accepts_pair_value(monkeypatch) -> None:
    c = _coord()
    _steps(c, 3)
    assert _check(c, monkeypatch, _exp(3.0), duration=2.5) is True


@pytest.mark.parametrize("got", [1.0, 4.0])
@pytest.mark.parametrize("want", [3.0, 2.5])
def test_duration_outside_pair_still_mismatches(monkeypatch, want, got) -> None:
    c = _coord()
    assert _check(c, monkeypatch, _exp(want), duration=got) is False
    assert c.readback_mismatch_counts == {"duration": 1}


def test_ac4_run_identity(monkeypatch) -> None:
    c = _coord("A")
    _steps(c, 1)  # run A wrote 3.0
    c._carried = None  # run A ended
    assert (
        c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=3.0), NOW) == 2.5
    )
    assert c._deadman_run_steps is None  # no run id: nothing recorded
    c._carried = SimpleNamespace(run_id="B")
    b1 = c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=3.0), NOW)
    assert b1 == 2.5  # B's first step, previous is A's value
    b2 = c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=b1), NOW)
    # B's second step: only one B step is known to be the "previous"
    assert _check(c, monkeypatch, _exp(b2), duration=b1) is True
    assert c.readback_alternation_accepted_count == 1


def test_ac4_none_run_id_and_fallback(monkeypatch) -> None:
    c = _coord("A")
    _first, _second = _two_steps(c)
    c._carried = None
    c = _coord("A")
    _two_steps(c)
    c._deadman_fallback_since = NOW
    c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=2.5), NOW)
    assert c._deadman_run_steps is None


def test_preview_records_nothing() -> None:
    c = _coord()
    c._deadman_minutes(SimpleNamespace(dispatch_duration_minutes=None), None)
    assert getattr(c, "_deadman_run_steps", None) is None


@pytest.mark.parametrize(
    "other",
    [
        {"power": -9.2},
        {"mode": 3},
        {"cutoff": 55.0},
        {"pv": False},
    ],
)
def test_ac5_combined_with_other_field_is_mismatch(monkeypatch, other) -> None:
    c = _coord()
    _steps(c, 2)
    expected = {**_exp(2.5, power=-8.7), "pv": True}
    assert _check(c, monkeypatch, expected, duration=3.0, **other) is False
    assert c.readback_alternation_accepted_count == 0
    assert "duration" in c.readback_mismatches[-1]["fields"]
    assert len(c.readback_mismatches[-1]["fields"]) == 2


def test_ac5_night_0308_power_and_duration(monkeypatch) -> None:
    c = _coord()
    _steps(c, 2)
    assert (
        _check(c, monkeypatch, _exp(2.5, power=-8.7), power=-9.2, duration=3.0) is False
    )
    assert c.readback_mismatches[-1]["fields"] == ["power", "duration"]
    assert c.readback_alternation_accepted_count == 0


def test_ac6_mode1_sign_rule(monkeypatch) -> None:
    c = _coord()
    _steps(c, 2)
    # Power within tolerance of the expected value but not negative.
    bad = _check(
        c, monkeypatch, _exp(2.5, mode=1, power=-0.05), power=0.0, duration=3.0
    )
    assert bad is False
    assert c.readback_mismatches[-1]["fields"] == ["power"]
    assert c.readback_alternation_accepted_count == 0
    ok = _check(c, monkeypatch, _exp(2.5, mode=1, power=-3.0), duration=3.0)
    assert ok is True
    assert c.readback_alternation_accepted_count == 1


def test_ac7_unavailable_duration(monkeypatch) -> None:
    c = _coord()
    _steps(c, 2)
    snap_expected = _exp(2.5)
    assert _check(c, monkeypatch, snap_expected, duration=None) is False
    assert c.readback_mismatches[-1]["kind"] == "unavailable"
    assert c._send_failure == coord_mod.BLOCK_ENTITY_UNAVAILABLE
    assert c.readback_alternation_accepted_count == 0


def test_passive_check_records_nothing(monkeypatch) -> None:
    c = _coord()
    _steps(c, 2)
    c._expected_dispatch_fields = lambda _s: _exp(2.5)
    snap = SimpleNamespace(
        dispatch_selected_mode=2,
        dispatch_setpoint_kw=-3.0,
        dispatch_cutoff_percent=40.0,
        dispatch_duration_minutes=3.0,
        dispatch_pv_enabled=None,
    )
    monkeypatch.setattr(coord_mod, "read_snapshot", lambda *a, **k: snap)
    assert c._staged_write_landed(FIELDS, (), record=False) is True
    assert c.readback_alternation_accepted_count == 0


def test_counter_proof_without_exemption(monkeypatch) -> None:
    c = _coord()
    first, second = _two_steps(c)
    monkeypatch.setattr(
        coord_mod.AlphaEmsCoordinator,
        "_is_run_alternation_step",
        lambda *a: False,
    )
    assert _check(c, monkeypatch, _exp(second), duration=first) is False


# Night fixture: sequences without a same-run alternation. Pre-change
# expectations: (expected duration, read-back duration, other reads, landed,
# recorded mismatch fields).
NIGHT = [
    (3.0, 3.0, {}, True, None),
    (2.5, 2.5, {}, True, None),
    (3.0, 5.0, {}, False, ["duration"]),
    (2.5, 5.0, {}, False, ["duration"]),
    (3.0, 4.2, {}, False, ["duration"]),
    (2.5, 3.0, {"power": -9.2}, False, ["power", "duration"]),
    (3.0, 2.5, {"cutoff": 60.0}, False, ["cutoff", "duration"]),
    (3.0, 3.0, {"power": -9.9}, False, ["power"]),
]


def test_ac8_night_fixture_matches_pre_change_expectations(monkeypatch) -> None:
    # Other-run values: the record belongs to run B, the reads are run A's.
    c = _coord("B")
    _steps(c, 1)
    results = []
    for want, got, other, landed, fields in NIGHT:
        n_before = len(c.readback_mismatches)
        result = _check(c, monkeypatch, _exp(want), duration=got, **other)
        assert result is landed
        if fields is None:
            assert len(c.readback_mismatches) == n_before
        else:
            assert c.readback_mismatches[-1]["fields"] == fields
        results.append(result)
    assert c.readback_alternation_accepted_count == 0
    assert c.readback_alternation_accepted == []
    # A retry that lands after a mismatch is still flagged as before.
    assert _check(c, monkeypatch, _exp(3.0), duration=5.0) is False
    snap = SimpleNamespace(
        dispatch_selected_mode=2,
        dispatch_setpoint_kw=-3.0,
        dispatch_cutoff_percent=40.0,
        dispatch_duration_minutes=3.0,
        dispatch_pv_enabled=None,
    )
    c._expected_dispatch_fields = lambda _s: _exp(3.0)
    monkeypatch.setattr(coord_mod, "read_snapshot", lambda *a, **k: snap)
    c._readback_mismatches[-1]["attempt"] = 1
    assert c._staged_write_landed(FIELDS, (), attempt=2) is True
    assert c.readback_mismatches[-1]["retry_landed"] is True


def test_ac8_written_dispatch_values_unchanged() -> None:
    """The written durations alternate 3.0/2.5 exactly as before the change."""
    c = _coord()
    assert _steps(c, 6) == [3.0, 2.5, 3.0, 2.5, 3.0, 2.5]
    prev = None
    expect = []
    for _ in range(6):
        prev = deadman_minutes(prev)
        expect.append(prev)
    assert expect == [3.0, 2.5, 3.0, 2.5, 3.0, 2.5]


def test_ac10_no_forbidden_register_writes_in_the_new_code() -> None:
    import inspect

    src = inspect.getsource(coord_mod.AlphaEmsCoordinator._is_run_alternation_step)
    src += inspect.getsource(coord_mod.AlphaEmsCoordinator._record_alternation_accepted)
    for reg in ("0x0712", "0x084F", "0x0850", "async_write", "async_call"):
        assert reg not in src


def test_ac9_docs_describe_both_keys_in_en_and_nl() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "docs"
    for lang in ("en", "nl"):
        text = (root / lang / "diagnostics.md").read_text()
        assert "execution.readback_alternation_accepted_count" in text
        assert "execution.readback_alternation_accepted`" in text
        assert "5/10" in text


def test_ac10_real_run_writes_no_forbidden_register_and_no_cutoff_below_10(
    monkeypatch,
) -> None:
    """Drive a real run: arm, then six dead-man steps with alternation read-backs.

    Every step the run writes is collected from the real planners. None may
    target 0x0712, 0x084F or 0x0850, and no cutoff written may be below 10.
    """
    from custom_components.alpha_ems_manager import alphaess_device as dev

    c = _coord()
    written = list(
        dev.plan_dispatch_arm(
            mode=2, power_kw=-3.0, cutoff_soc_percent=10, duration_minutes=3
        )
    )
    prev = 3.0
    accepted = 0
    for _ in range(6):
        minutes = c._deadman_minutes(
            SimpleNamespace(dispatch_duration_minutes=prev), NOW
        )
        written.extend(dev.plan_dispatch_rearm(minutes))
        # The inverter still shows the other step: accepted, no extra write.
        if c._deadman_run_steps[2] is not None:
            assert _check(c, monkeypatch, _exp(minutes), duration=prev) is True
            accepted += 1
        prev = minutes
    assert accepted == 5
    assert c.readback_alternation_accepted_count == 5
    assert c.readback_mismatches == []
    assert c._send_failure is None
    assert [s.value for s in written if s.entity_id == dev.DISPATCH_DURATION][1:] == [
        2.5,
        3.0,
        2.5,
        3.0,
        2.5,
        3.0,
    ]
    for step in written:
        blob = f"{step.entity_id} {step.domain} {step.service}".lower()
        assert not any(r in blob for r in ("0712", "084f", "0850"))
    cutoffs = [s.value for s in written if s.entity_id == dev.DISPATCH_CUTOFF_SOC]
    assert cutoffs and all(v >= 10 for v in cutoffs)
