import ast
from pathlib import Path

from custom_components.alpha_ems_manager.ems.execution import external_writes
from custom_components.alpha_ems_manager.ems.execution.external_writes import (
    ExternalWriteTracker,
    classify,
)


def _own(cid):
    return cid == "own-1"


class FakeOwner:
    def __init__(self):
        self.calls = []

    def observe(self, now, sources):
        self.calls.append((now, set(sources)))


def test_own_context_ignored_even_with_user_id():
    assert classify("own-1", "user-1", None, _own) is None


def test_user_id_wins_over_parent():
    assert classify("c", "user-1", "p", _own) == "user"


def test_parent_without_user_is_automation():
    assert classify("c", None, "p", _own) == "automation"


def test_no_ids_is_automation():
    assert classify(None, None, None, _own) == "automation"


def test_empty_registry_classifies_as_external():
    assert classify("own-1", None, None, lambda _c: False) == "automation"


def test_tracker_observes_user_and_automation_not_own():
    owner = FakeOwner()
    t = ExternalWriteTracker(owner, _own)
    assert t.handle("number.a", "c", "u", None, 1.0) == "user"
    assert t.handle("number.b", "c", None, "p", 2.0) == "automation"
    assert t.handle("number.c", "own-1", "u", None, 3.0) is None
    assert owner.calls == [(1.0, {"user:number.a"}), (2.0, {"automation:number.b"})]


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(external_writes.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
