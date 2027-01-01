"""Enumerate every write-like call in the integration and pin it to the checklist.

The scan is by AST and by called attribute name (the AST has no types). A site
that is missing from ``docs/ems-ng/SAFETY_CHECKLIST.md`` fails the test, and so
does a checklist entry without a site.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
CHECKLIST = ROOT / "docs" / "ems-ng" / "SAFETY_CHECKLIST.md"
README = ROOT / "docs" / "ems-ng" / "README.md"

CLASSES = {
    "async_call": "service",
    "async_save": "storage",
    "async_delay_save": "storage",
    "async_remove": "storage",
    "async_update_entry": "config",
    "async_fire": "event",
}
# async_write_ha_state only publishes entity state and is deliberately absent.
STORE_MODULES = {
    "storage.py",
    "history_store.py",
    "ems_store.py",
    "ems_ledger_store.py",
    "ems_flow_store.py",
    "ems_price_store.py",
    "registry_source.py",
    "store.py",
    "ems_evidence_store.py",
    "ems_quarter_store.py",
    "ems_decision_day_store.py",
    "ems_learning_journal_store.py",
    "ems_hold_gate_comparison_store.py",
    "ems_write_budget_shadow_store.py",
    "ems_reserve_write_lifetime_store.py",
    "boiler_plan_error.py",
    "ems_finance_day_store.py",
    "ems_shadow_log_store.py",
    "ems_purchase_value_store.py",
    "ems_runtime_store.py",
    "ems_restart_marker_store.py",
    "ems_migration_marker_store.py",
    "dashboard_sync.py",
    "storage_migration.py",
}
BLOCK_RE = re.compile(r"<!-- write-sites\n(.*?)-->", re.S)
RELEASE_GATE = (
    "A merge to `main` happens only after the director has explicitly approved "
    "it. Nothing from the program branch merges to `main` automatically."
)
ENTITY_RE = re.compile(
    r"\b(sensor|select|number|switch|binary_sensor|button)\."
    r"(?!(py|md|json|yaml|yml|txt|toml)\b)[a-z0-9_]+\b"
)
SECTIONS = (
    "## 1. Write sites",
    "## 2. Default-off flags",
    "## 3. Shadow guarantees",
    "## 4. Fallback chain",
    "## 5. Privacy guards",
    "## 6. Release gate",
)


def _is_debouncer_call(fn: ast.Attribute) -> bool:
    """True for ``<x>._..._debouncer.async_call()``: a HA Debouncer, not a service.

    Deliberately narrow: only an ``async_call`` on a receiver attribute whose name
    ends in ``_debouncer``. ``hass.services.async_call`` still counts as a service.
    """
    recv = fn.value
    return (
        fn.attr == "async_call"
        and isinstance(recv, ast.Attribute)
        and recv.attr.endswith("_debouncer")
    )


class _Visitor(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.stack: list[str] = []
        self.sites: set[tuple[str, str]] = set()
        self.store_imports: list[int] = []

    def _scope(self, node: ast.AST) -> None:
        self.stack.append(node.name)  # type: ignore[attr-defined]
        self.generic_visit(node)
        self.stack.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _scope

    def _add(self, name: str) -> None:
        func = ".".join(self.stack) or "<module>"
        self.sites.add((f"{self.rel}::{func}::{name}", CLASSES[name]))

    def visit_Call(self, node: ast.Call) -> None:
        fn = node.func
        if isinstance(fn, ast.Attribute) and fn.attr in CLASSES:
            if not _is_debouncer_call(fn):
                self._add(fn.attr)
        elif (
            isinstance(fn, ast.Name)
            and fn.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in CLASSES
        ):
            self._add(node.args[1].value)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if any(a.name == "Store" for a in node.names):
            self.store_imports.append(node.lineno)

    def visit_Import(self, node: ast.Import) -> None:
        if any(a.name.rsplit(".", 1)[-1] == "Store" for a in node.names):
            self.store_imports.append(node.lineno)


def scan(root: Path) -> tuple[set[tuple[str, str]], list[str]]:
    sites: set[tuple[str, str]] = set()
    bad_imports: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        visitor = _Visitor(rel)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        sites |= visitor.sites
        if visitor.store_imports and path.name not in STORE_MODULES:
            bad_imports.append(rel)
    return sites, bad_imports


def parse_block(text: str) -> set[tuple[str, str]]:
    match = BLOCK_RE.search(text)
    assert match, "checklist has no write-sites block"
    entries: set[tuple[str, str]] = set()
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(maxsplit=2)
        assert len(parts) == 3, f"block line needs id, class and guard: {line!r}"
        site_id, cls, guard = parts
        assert guard.strip(), f"empty guard for {site_id}"
        entries.add((site_id, cls))
    return entries


def entity_ids_outside_code(text: str) -> list[str]:
    text = BLOCK_RE.sub("", text)
    text = re.sub(r"`[^`\n]*`", "", text)
    return [m.group(0) for m in ENTITY_RE.finditer(text)]


def diff(sites: set, listed: set) -> tuple[set, set]:
    return sites - listed, listed - sites


def _write(tmp_path: Path, name: str, body: str) -> Path:
    (tmp_path / name).write_text(body, encoding="utf-8")
    return tmp_path


# -- the real tree ---------------------------------------------------------


def test_every_site_is_listed_and_every_entry_has_a_site():
    sites, _ = scan(PACKAGE)
    listed = parse_block(CHECKLIST.read_text(encoding="utf-8"))
    missing, stale = diff(sites, listed)
    assert not missing, f"sites missing from the checklist: {sorted(missing)}"
    assert not stale, f"checklist entries without a site: {sorted(stale)}"


CALENDAR_QUERY = (
    "ems/emergency_reserve/sources/calendar.py::CalendarSource._fetch::async_call"
)


def test_ems_and_runner_have_no_service_sites():
    sites, _ = scan(PACKAGE)
    offenders = [
        i
        for i, c in sites
        if c == "service" and (i.startswith("ems/") or i.startswith("ems_runner.py"))
    ]
    # The one allowed exception: a read-only calendar.get_events query.
    assert offenders == [CALENDAR_QUERY]


def test_only_the_adapter_solcast_and_easee_call_services():
    sites, _ = scan(PACKAGE)
    modules = {i.split("::")[0] for i, c in sites if c == "service"}
    assert modules == {
        "alphaess_adapter.py",
        "backup_reserve.py",
        "solcast_source.py",
        "easee_write.py",
        "ev_adapter.py",
        "boiler_write.py",
        "airco_write.py",
        "outage_write.py",
        "weather_source.py",
        "ems/emergency_reserve/sources/calendar.py",
    }


def test_store_is_imported_only_by_the_store_modules():
    _, bad = scan(PACKAGE)
    assert bad == []


def test_guards_are_filled():
    block = BLOCK_RE.search(CHECKLIST.read_text(encoding="utf-8")).group(1)
    for line in block.splitlines():
        if line.strip():
            assert len(line.split(maxsplit=2)[2]) >= 10, line


# -- the scanner itself ----------------------------------------------------


def test_unlisted_service_call_is_found(tmp_path):
    _write(
        tmp_path,
        "rogue.py",
        "async def go(hass):\n    await hass.services.async_call('a', 'b')\n",
    )
    sites, _ = scan(tmp_path)
    assert sites == {("rogue.py::go::async_call", "service")}
    missing, _ = diff(sites, set())
    assert missing


def test_removed_entry_is_detected():
    sites, _ = scan(PACKAGE)
    listed = parse_block(CHECKLIST.read_text(encoding="utf-8"))
    victim = sorted(listed)[0]
    missing, _ = diff(sites, listed - {victim})
    assert missing == {victim}


def test_extra_entry_is_detected():
    sites, _ = scan(PACKAGE)
    listed = parse_block(CHECKLIST.read_text(encoding="utf-8"))
    _, stale = diff(sites, listed | {("x.py::f::async_call", "service")})
    assert stale == {("x.py::f::async_call", "service")}


def test_write_ha_state_is_excluded(tmp_path):
    _write(
        tmp_path,
        "ent.py",
        "class E:\n    def upd(self):\n        self.async_write_ha_state()\n",
    )
    assert scan(tmp_path) == (set(), [])


def test_getattr_constant_name_is_flagged_only_for_known_names(tmp_path):
    _write(
        tmp_path,
        "g.py",
        "def f(x):\n    getattr(x, 'async_fire')\n    getattr(x, 'other')\n",
    )
    sites, _ = scan(tmp_path)
    assert sites == {("g.py::f::async_fire", "event")}


def test_store_import_outside_store_modules_fails(tmp_path):
    _write(tmp_path, "rogue.py", "from homeassistant.helpers.storage import Store\n")
    _write(tmp_path, "storage.py", "from homeassistant.helpers.storage import Store\n")
    _, bad = scan(tmp_path)
    assert bad == ["rogue.py"]


# -- the checklist text ----------------------------------------------------


def test_six_sections_exist():
    text = CHECKLIST.read_text(encoding="utf-8")
    for heading in SECTIONS:
        assert heading in text, heading


def test_release_gate_sentence():
    text = CHECKLIST.read_text(encoding="utf-8")
    assert RELEASE_GATE in text
    for word in ("director", "explicitly", "`main`"):
        assert word in RELEASE_GATE


def test_readme_links_the_checklist():
    assert "SAFETY_CHECKLIST.md" in README.read_text(encoding="utf-8")


def test_entity_id_check_cases():
    assert entity_ids_outside_code("see sensor.py::x::async_fire") == []
    assert entity_ids_outside_code("see ems_runner.py") == []
    assert entity_ids_outside_code("a `sensor.my_power` b") == []
    assert entity_ids_outside_code("sensor.my_power") == ["sensor.my_power"]


def test_checklist_has_no_entity_ids():
    assert entity_ids_outside_code(CHECKLIST.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("name", sorted(CLASSES))
def test_classification_table(name):
    assert CLASSES[name] in {"service", "storage", "config", "event"}


def test_a_debouncer_call_is_not_a_service_site_but_a_real_service_call_is(
    tmp_path: Path,
) -> None:
    root = _write(
        tmp_path,
        "mod.py",
        "class C:\n"
        "    async def a(self):\n"
        "        await self._price_refresh_debouncer.async_call()\n"
        "    async def b(self):\n"
        "        await self.hass.services.async_call('d', 's', {})\n"
        "    async def c(self):\n"
        "        await self._debounce.async_call()\n",
    )
    sites, _ = scan(root)
    assert sites == {
        ("mod.py::C.b::async_call", "service"),
        ("mod.py::C.c::async_call", "service"),
    }


def test_overlay_save_goes_through_the_listed_finance_save_site():
    """The correction overlay adds no new save call: it reuses schedule_save."""
    text = (ROOT / "docs/ems-ng/SAFETY_CHECKLIST.md").read_text()
    assert (
        "ems_finance_day_store.py::FinanceDayStore.schedule_save::async_delay_save"
        in text
    )
    source = (PACKAGE / "ems_finance_day_store.py").read_text()
    body = source.split("def set_overlay", 1)[1].split("    @property", 1)[0]
    assert "self.schedule_save()" in body
    assert "async_save" not in body and "async_delay_save" not in body
