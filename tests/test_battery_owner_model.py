"""Pure battery owner model: transitions, debounce and manual timeout."""

import ast
from pathlib import Path

from custom_components.alpha_ems_manager.battery_owner import BatteryOwner


def test_module_imports_nothing_from_homeassistant():
    import custom_components.alpha_ems_manager.battery_owner as mod

    tree = ast.parse(Path(mod.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("homeassistant") for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("homeassistant")


def test_source_then_clear_returns_only_after_readings_and_60s():
    o = BatteryOwner()
    assert o.observe(0, {"src_a"}) == "external"
    assert o.observe(10, set()) == "external"
    assert o.observe(70, set()) == "returning"
    assert o.complete_return() == "automatic"


def test_two_readings_alone_are_not_enough():
    o = BatteryOwner()
    o.observe(0, {"src_a"})
    o.observe(10, set())
    assert o.observe(20, set()) == "external"
    assert o.observe(70, set()) == "returning"


def test_flapping_within_5s_stays_external():
    o = BatteryOwner()
    o.observe(0, {"src_a"})
    for t in range(1, 60):
        o.observe(t * 5, set() if t % 2 else {"src_a"})
    assert o.state == "external"


def test_manual_expires_at_duration():
    o = BatteryOwner()
    o.start_manual(0, 900)
    assert o.tick(899) == "manual"
    assert o.tick(900) == "returning"


def test_manual_ignores_sources_and_expires_to_external_when_present():
    o = BatteryOwner()
    o.start_manual(0, 900)
    assert o.observe(100, {"src_a"}) == "manual"
    assert o.observe(900, {"src_a"}) == "external"


def test_manual_duration_is_clamped_and_release_works():
    o = BatteryOwner()
    o.start_manual(0, 1)
    assert o.tick(59) == "manual"
    assert o.tick(60) == "returning"
    o.start_manual(0, 10**9)
    assert o.manual_until == 86400.0
    assert o.release_manual(5) == "returning"


def test_complete_return_noop_outside_returning():
    o = BatteryOwner()
    o.observe(0, {"a"})
    assert o.complete_return() == "external"


def test_source_during_returning_goes_back_to_external():
    o = BatteryOwner()
    o.observe(0, {"a"})
    o.observe(1, set())
    o.observe(61, set())
    assert o.state == "returning"
    assert o.observe(62, {"a"}) == "external"
