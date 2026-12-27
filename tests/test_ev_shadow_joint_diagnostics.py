"""The ``ev_shadow_joint`` diagnostics block: option gate and per-status shape."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
    shadow_joint_block,
)

OK = sj.ShadowJointResult(
    status="ok",
    net_cost_eur=1.23,
    ev_kwh=8.0,
    boiler_kwh=2.5,
    battery_charge_kwh=3.0,
    battery_discharge_kwh=1.5,
    export_kwh=4.0,
    dead_band_steps=[1, 2, 3],
    need_source="learned_efficiency",
    import_limit_kw=11.0,
    import_limit_source="option",
)


async def _payload(hass, entry, option, joint, executed=None):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "ev_shadow_joint_enabled": option}
    )
    # Set the attribute on the coordinator that diagnostics will read.
    entry.runtime_data.ems_shadow.shadow_joint = joint
    entry.runtime_data.ems_shadow.executed_import = executed
    return await async_get_config_entry_diagnostics(hass, entry)


async def test_option_off_key_absent_for_any_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for joint in (None, OK, sj.skipped("x"), sj.failed(ValueError())):
        payload = await _payload(hass, setup_integration, False, joint)
        assert "ev_shadow_joint" not in payload


async def test_option_on_none_is_skipped_not_run(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(hass, setup_integration, True, None)
    assert payload["ev_shadow_joint"] == {
        "status": "skipped",
        "reason": "not_run",
        "actual": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "cost_basis": None,
            "unknown_reason": "joint_not_run",
        },
    }


async def test_option_on_skipped_carries_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(
        hass, setup_integration, True, sj.skipped(sj.REASON_NO_EV_SPEC)
    )
    assert payload["ev_shadow_joint"] == {
        "status": "skipped",
        "reason": "no_ev_spec",
        "actual": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "cost_basis": None,
            "unknown_reason": "joint_not_run",
        },
    }


async def test_option_on_skipped_with_ev_reason_carries_the_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(
        hass,
        setup_integration,
        True,
        replace(sj.skipped(sj.REASON_NO_EV_SPEC), ev_reason="not_connected"),
    )
    assert payload["ev_shadow_joint"]["reason"] == "no_ev_spec"
    assert payload["ev_shadow_joint"]["ev_reason"] == "not_connected"


async def test_option_on_ok_has_all_fields_and_keeps_existing_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    base = await _payload(hass, setup_integration, False, None)
    payload = await _payload(hass, setup_integration, True, OK)
    assert payload["ev_shadow_joint"] == {
        "status": "ok",
        "shadow_net_cost_eur": 1.23,
        "ev_kwh": 8.0,
        "boiler_kwh": 2.5,
        "battery_charge_kwh": 3.0,
        "battery_discharge_kwh": 1.5,
        "export_kwh": 4.0,
        "dead_band_count": 3,
        "battery_to_car_kwh": None,
        "battery_to_car_quarters": None,
        "need_source": "learned_efficiency",
        "stop_time_local": None,
        "stop_shortfall_kwh": None,
        "import_limit_kw": 11.0,
        "import_limit_source": "option",
        "import_limit_hint": None,
        "peak_sum_max_kw": None,
        "quarters_above_limit": None,
        "phase_limit_binding_quarters": None,
        "per_load_eur": None,
        "penalty_eur": None,
        "surplus_routed_kwh": None,
        "surplus_export_after_kwh": None,
        "boiler_ordering_extra_eur": None,
        "boiler_ordering_relaxed": None,
        "negative_price": {
            "negative_bare_quarters": None,
            "negative_all_in_quarters": None,
            "exception_quarters_used": None,
        },
        "joint": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "unknown_reason": "not_computed",
        },
        "side": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "unknown_reason": "not_computed",
        },
        "assumptions": {
            "charger_efficiency": None,
            "wear_eur_per_dc_kwh": None,
            "stored_energy_value_eur_kwh": None,
            "reserve_floor_pct": None,
        },
        "actual": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "cost_basis": None,
            "unknown_reason": "joint_not_run",
        },
    }
    # Only the new key is added; no existing key is removed or renamed.
    assert set(payload) - set(base) == {"ev_shadow_joint"}
    assert set(base) <= set(payload)
    json.dumps(payload["ev_shadow_joint"])


async def test_option_on_failed_has_no_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(hass, setup_integration, True, sj.failed(ValueError()))
    assert payload["ev_shadow_joint"] == {
        "status": "failed",
        "reason": "ValueError",
        "actual": {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "cost_basis": None,
            "unknown_reason": "joint_not_run",
        },
    }


def test_ok_block_has_no_entity_ids_or_location():
    text = json.dumps(shadow_joint_block(OK))
    assert "sensor." not in text and "lat" not in text and "token" not in text


def test_dead_band_count_unknown_stays_none():
    block = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    assert block["dead_band_count"] is None
    assert block["need_source"] is None


def test_unknown_import_limit_renders_null_and_unknown():
    res = sj.ShadowJointResult(
        status="ok", import_limit_kw=None, import_limit_source="unknown"
    )
    block = shadow_joint_block(res)
    assert block["import_limit_kw"] is None
    assert block["import_limit_source"] == "unknown"
    json.dumps(block)


def test_phase_limit_binding_quarters_render():
    res = sj.ShadowJointResult(status="ok", phase_limit_binding_quarters=3)
    block = shadow_joint_block(res)
    assert block["phase_limit_binding_quarters"] == 3
    json.dumps(block)


def test_peak_sum_fields_and_hint_render():
    res = sj.ShadowJointResult(
        status="ok",
        import_limit_source="unknown",
        peak_sum_max_kw=12.34567,
        quarters_above_limit=None,
        import_limit_hint="set_ev_grid_import_limit_kw",
    )
    block = shadow_joint_block(res)
    assert block["peak_sum_max_kw"] == pytest.approx(12.3457, abs=1e-3)
    assert block["quarters_above_limit"] is None
    assert block["import_limit_hint"] == "set_ev_grid_import_limit_kw"
    assert block["import_limit_source"] == "unknown"
    json.dumps(block)


def _fig(cost, kwh, quarters):
    return {"cost_eur": cost, "kwh": kwh, "quarters": quarters}


def test_block_has_joint_side_and_assumptions() -> None:
    res = sj.ShadowJointResult(
        status="ok",
        joint=_fig(1.5, 6.0, 3),
        side=_fig(1.2, 6.0, 2),
        assumptions={"charger_efficiency": 0.9, "wear_eur_per_dc_kwh": 0.02},
    )
    block = shadow_joint_block(res)
    assert block["joint"] == {**_fig(1.5, 6.0, 3), "unknown_reason": None}
    assert block["side"] == {**_fig(1.2, 6.0, 2), "unknown_reason": None}
    assert block["assumptions"] == {
        "charger_efficiency": 0.9,
        "wear_eur_per_dc_kwh": 0.02,
        "stored_energy_value_eur_kwh": None,
        "reserve_floor_pct": None,
    }


def test_block_missing_comparison_is_null_with_closed_reason() -> None:
    block = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    for key in ("joint", "side"):
        assert block[key] == {
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "unknown_reason": "not_computed",
        }
    assert set(block["assumptions"].values()) == {None}


def test_block_partial_and_unlisted_reason() -> None:
    res = sj.ShadowJointResult(
        status="ok",
        joint={
            **dict.fromkeys(("cost_eur", "kwh", "quarters")),
            "unknown_reason": "no_price",
        },
        side={
            "cost_eur": None,
            "kwh": 2.0,
            "quarters": 1,
            "unknown_reason": "free text",
        },
    )
    block = shadow_joint_block(res)
    assert block["joint"]["unknown_reason"] == "no_price"
    assert block["side"]["unknown_reason"] == "not_computed"
    assert block["side"]["kwh"] == 2.0


def test_joint_ev_kw_and_assumptions() -> None:
    from types import SimpleNamespace as NS

    plan = NS(
        intents={
            "ev": NS(kind="ev", kw=(0.0, 2.0, 4.0)),
            "boiler": NS(kind="boiler", kw=(9.0, 9.0, 9.0)),
        }
    )
    assert sj.joint_ev_kw(plan) == (0.0, 2.0, 4.0)
    assert sj.joint_ev_kw(NS(intents={})) is None
    problem = NS(
        battery=NS(wear_eur_per_dc_kwh=0.03),
        terminal=NS(slopes_eur_kwh=(0.1, 0.05)),
        emergency_floor_frac=(0.1, 0.2),
    )
    assert sj.comparison_assumptions(problem, 0.9) == {
        "charger_efficiency": 0.9,
        "wear_eur_per_dc_kwh": 0.03,
        "stored_energy_value_eur_kwh": 0.1,
        "reserve_floor_pct": 20.0,
    }
    empty = sj.comparison_assumptions(NS(), None)
    assert set(empty.values()) == {None}


def test_block_has_only_numbers_and_closed_strings_no_entity_ids() -> None:
    res = sj.ShadowJointResult(
        status="ok",
        joint=_fig(1.5, 6.0, 3),
        side={
            "cost_eur": None,
            "kwh": None,
            "quarters": None,
            "unknown_reason": "no_price",
        },
        assumptions={"charger_efficiency": 0.9},
    )
    block = shadow_joint_block(res)
    strings = []

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                strings.append(key)
                walk(value)
        elif isinstance(node, str):
            strings.append(node)

    walk(block)
    assert all("." not in s and "/" not in s for s in strings)
    assert {"no_price", "ok"} <= set(strings)


def _ok(actual):
    return sj.ShadowJointResult(status="ok", actual=actual)


def test_block_actual_ok_holds_kwh_cost_and_quarters() -> None:
    block = shadow_joint_block(
        _ok(
            {
                "kwh": 6.0,
                "cost_eur": 1.2,
                "quarters": 8,
                "cost_basis": "weighted",
                "unknown_reason": None,
            }
        )
    )
    assert block["actual"] == {
        "kwh": 6.0,
        "cost_eur": 1.2,
        "quarters": 8,
        "cost_basis": "weighted",
        "unknown_reason": None,
    }


def test_block_actual_cost_unknown_keeps_kwh_and_has_no_reason() -> None:
    block = shadow_joint_block(
        _ok({"kwh": 6.0, "cost_eur": None, "quarters": 8, "unknown_reason": None})
    )
    assert block["actual"]["kwh"] == 6.0 and block["actual"]["cost_eur"] is None
    assert block["actual"]["unknown_reason"] is None


@pytest.mark.parametrize(
    "reason",
    [
        "no_energy_counter",
        "power_sensor_stale",
        "no_session",
        "no_ev_spec",
        "recognition_not_ok",
    ],
)
def test_block_actual_null_carries_its_reason(reason) -> None:
    block = shadow_joint_block(
        _ok({"kwh": None, "cost_eur": None, "quarters": None, "unknown_reason": reason})
    )
    assert block["actual"]["kwh"] is None
    assert block["actual"]["unknown_reason"] == reason


@pytest.mark.parametrize(
    "raw", [None, "junk", {}, {"kwh": None, "unknown_reason": "x"}]
)
def test_block_actual_missing_or_unlisted_reason_is_joint_not_run(raw) -> None:
    assert shadow_joint_block(_ok(raw))["actual"]["unknown_reason"] == "joint_not_run"


@pytest.mark.parametrize(
    "result", [None, sj.skipped("x"), sj.failed(ValueError()), object()]
)
def test_block_actual_joint_not_run_when_skipped_failed_or_missing(result) -> None:
    actual = shadow_joint_block(result)["actual"]
    assert actual["unknown_reason"] == "joint_not_run"
    assert actual["kwh"] is None


async def test_executed_import_block_in_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    block = {
        "status": "binding",
        "source": "executed_plan",
        "series_unit": "kW per quarter-step",
        "series": [1.0, 4.0],
        "limit_kw": 3.0,
        "quarters_over": 1,
        "max_excess_kw": 1.0,
        "ev_load_deducted_kw": 0.0,
    }
    for option in (True, False):  # present also while the shadow option is off
        payload = await _payload(hass, setup_integration, option, None, block)
        assert payload["ev_executed_import"] == block
    payload = await _payload(hass, setup_integration, True, None)
    assert "ev_executed_import" not in payload


NEGATIVE_PRICE_KEYS = {
    "negative_bare_quarters",
    "negative_all_in_quarters",
    "exception_quarters_used",
}


def test_negative_price_counters_render_nested_and_always_complete():
    res = sj.ShadowJointResult(
        status="ok",
        negative_price={
            "negative_bare_quarters": 5,
            "negative_all_in_quarters": 3,
            "exception_quarters_used": 2,
        },
    )
    block = shadow_joint_block(res)["negative_price"]
    assert block == {
        "negative_bare_quarters": 5,
        "negative_all_in_quarters": 3,
        "exception_quarters_used": 2,
    }
    partial = shadow_joint_block(
        sj.ShadowJointResult(
            status="ok", negative_price={"negative_all_in_quarters": 1}
        )
    )["negative_price"]
    assert set(partial) == NEGATIVE_PRICE_KEYS
    assert partial["negative_bare_quarters"] is None
    json.dumps(block)


def test_negative_price_counts_separate_bare_all_in_and_used():
    from types import SimpleNamespace

    steps = [SimpleNamespace(grid_charge_kwh=g) for g in (1.0, 1.0, 0.0, 1.0)]
    plan = SimpleNamespace(
        steps=steps, loads={"ev": [2.0, 0.0, 2.0, 2.0], "boiler": [0.0] * 4}
    )
    problem = SimpleNamespace(all_in_import_price=[-0.1, -0.1, 0.2, 0.3])
    out = sj.negative_price_counts(plan, problem, [-0.2, 0.1, -0.05, 0.1])
    assert out["negative_price"] == {
        "negative_bare_quarters": 2,
        "negative_all_in_quarters": 2,
        "exception_quarters_used": 1,  # step 0: grid charge + EV at all-in < 0
    }
    unknown = sj.negative_price_counts(plan, problem, [None, 0.1, 0.1, 0.1])
    assert unknown["negative_price"]["negative_bare_quarters"] is None
    assert (
        sj.negative_price_counts(plan, SimpleNamespace(all_in_import_price=None)) == {}
    )


def test_stop_keys_render_time_and_shortfall_and_stay_none_when_off():
    res = sj.ShadowJointResult(
        status="ok", stop_time_local="02:30", stop_shortfall_kwh=4.25
    )
    block = shadow_joint_block(res)
    assert block["stop_time_local"] == "02:30"
    assert block["stop_shortfall_kwh"] == 4.25
    off = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    assert off["stop_time_local"] is None and off["stop_shortfall_kwh"] is None
    json.dumps(block)
