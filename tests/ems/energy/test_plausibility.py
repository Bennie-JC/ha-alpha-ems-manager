"""Synthetic cases for the plausibility check."""

from custom_components.alpha_ems_manager.ems.energy.plausibility import (
    FAIL,
    OK,
    WARN,
    check_plausibility,
)


def _run(**kw):
    args = {
        "today_includes": {"base"},
        "tomorrow_includes": {"base"},
        "base_today_kwh": 10.0,
        "base_tomorrow_kwh": 10.0,
        "total_today_kwh": 10.0,
        "total_tomorrow_kwh": 10.0,
        "mean_30d_kwh": 10.0,
    }
    args.update(kw)
    return check_plausibility(**args)


def test_baseline_ok():
    assert _run().status == OK


def test_beta62_situation_fails_hard():
    r = _run(
        today_includes={"base", "ev"},
        tomorrow_includes={"base"},
        base_today_kwh=26.0,
        base_tomorrow_kwh=10.0,
    )
    assert r.status == FAIL
    assert "includes_differ" in r.failures
    assert "base_ratio_out_of_range" in r.failures


def test_includes_differ_alone_fails():
    assert _run(today_includes={"base", "ev"}).failures == ("includes_differ",)


def test_two_x_charging_day_passes():
    assert _run(total_today_kwh=20.0).status == OK


def test_ratio_boundaries():
    assert _run(base_today_kwh=17.0).status == OK
    assert _run(base_today_kwh=17.01).status == FAIL
    assert _run(base_today_kwh=6.0).status == OK
    assert _run(base_today_kwh=5.99).status == FAIL


def test_warn_boundary():
    assert _run(total_today_kwh=25.0).status == OK
    r = _run(total_today_kwh=25.01)
    assert r.status == WARN and r.warnings == ("today_total_above_warn_factor",)
    assert _run(total_tomorrow_kwh=25.01).warnings == (
        "tomorrow_total_above_warn_factor",
    )


def test_fail_boundary():
    assert _run(total_today_kwh=30.0).status == WARN
    r = _run(total_today_kwh=30.01)
    assert r.status == FAIL and r.failures == ("today_total_above_fail_factor",)
    assert _run(total_tomorrow_kwh=30.01).status == FAIL


def test_missing_mean_skips_total_rule():
    assert _run(mean_30d_kwh=None, total_today_kwh=99.0).status == OK


def test_zero_tomorrow_base():
    assert _run(base_tomorrow_kwh=0.0).status == FAIL
    assert _run(base_tomorrow_kwh=0.0, base_today_kwh=0.0).base_ratio is None


def test_output_is_aggregates_only():
    r = _run()
    assert set(vars(r)) == {"status", "failures", "warnings", "base_ratio"}
