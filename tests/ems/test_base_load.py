"""Pure base-load derivation (total minus flexible sub-meters)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import base_load
from custom_components.alpha_ems_manager.ems.forecast.base_load import derive_base_load


def test_empty_flexible_returns_total_with_none_positions():
    total = [0.3, None, 0.0, 1.2]
    assert derive_base_load(total, {}) == total


def test_subtracts_several_sub_meters():
    out = derive_base_load(
        [1.0, 2.0],
        {"ev": [0.25, 0.5], "boiler": [0.25, 0.5], "airco": [0.0, 0.5]},
    )
    assert out == pytest.approx([0.5, 0.5])


def test_missing_total_or_sub_meter_gives_none():
    out = derive_base_load(
        [None, 1.0, 1.0],
        {"ev": [0.1, None, 0.1], "boiler": [0.1, 0.1, 0.1]},
    )
    assert out == [None, None, pytest.approx(0.8)]


def test_small_negative_clamps_large_negative_is_none():
    out = derive_base_load([0.495, 0.0], {"ev": [0.5, 0.5]})
    assert out == [0.0, None]


def test_mismatched_lengths_raise():
    with pytest.raises(ValueError, match="sub-meter"):
        derive_base_load([1.0, 2.0], {"ev": [1.0]})


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(base_load.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)


# --- teach_load_models reads through the storage reader (#595) ------------------


def _teach_coord(records, marker, thermal=None):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from tests.test_storage_reader import _coord_for

    coord = _coord_for(records, marker)
    from datetime import UTC, datetime, timedelta

    from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer

    roles = {CONF_DEVICE_ROLES: {"a": "airco", "b": "boiler"}}
    coord.entry = SimpleNamespace(entry_id="entry-1", data={}, options=roles)
    obs = ObsBuffer()
    moment = datetime(2026, 3, 27, tzinfo=UTC)
    while moment < datetime(2027, 1, 9, tzinfo=UTC):
        obs.add(moment, 5.0 + 12.0 * ((moment.toordinal() * 7) % 11) / 10)
        moment += timedelta(minutes=15)
    coord.ems_learned = LearnedState(
        thermal=dict(thermal or {}), weather={"obs": obs.to_state()}
    )
    return coord


def test_first_run_after_migration_does_no_refit(monkeypatch) -> None:
    from datetime import datetime
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.test_storage_reader import TZ, VERIFIED, _healthy

    records = _healthy()
    now = datetime(2027, 1, 8, 12, 0, tzinfo=TZ)
    old = _teach_coord(records, None)
    newest = old.store.learned_days(before=now.date())[-1].day.isoformat()
    for marker in (None, VERIFIED):
        coord = _teach_coord(records, marker, {"base": {"last_day": newest}})
        spy = MagicMock()
        monkeypatch.setattr(load_models, "learn_load_models", spy)
        load_models.teach_load_models(coord, now, TZ)
        spy.assert_not_called()
    # without the gate set, both paths see the same newest day
    seen = []
    for marker in (None, VERIFIED):
        coord = _teach_coord(records, marker)
        spy = MagicMock(return_value={})
        monkeypatch.setattr(load_models, "learn_load_models", spy)
        monkeypatch.setattr(
            load_models, "load_days", lambda recs, *a: [r.day for r in recs]
        )
        load_models.teach_load_models(coord, now, TZ)
        seen.append(spy.call_args.args[0])
    assert seen[0] == seen[1] and seen[0][-1].isoformat() == newest


def test_device_demand_learns_when_base_model_is_current(monkeypatch) -> None:
    from datetime import datetime
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.test_storage_reader import TZ, VERIFIED, _healthy

    records = _healthy()
    now = datetime(2027, 1, 8, 12, 0, tzinfo=TZ)
    probe = _teach_coord(records, VERIFIED)
    newest = probe.store.learned_days(before=now.date())[-1].day.isoformat()
    coord = _teach_coord(records, VERIFIED, {"base": {"last_day": newest}})
    refit = MagicMock()
    monkeypatch.setattr(load_models, "learn_load_models", refit)
    assert load_models.DEVICE_DEMAND_KEY not in coord.ems_learned.extra
    load_models.teach_load_models(coord, now, TZ)
    refit.assert_not_called()
    extra = coord.ems_learned.extra
    assert load_models.DEVICE_DEMAND_KEY in extra
    assert extra[load_models.DEVICE_DEMAND_DAY_KEY] == newest
    # a second call the same day neither relearns nor rewrites the state
    state = coord.ems_learned
    learn = MagicMock()
    monkeypatch.setattr(load_models, "learn_device_demand", learn)
    load_models.teach_load_models(coord, now, TZ)
    learn.assert_not_called()
    assert coord.ems_learned is state
