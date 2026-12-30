"""Guard: no learned-data store or key may be removed by a retirement table.

Owner decision: learned base load, per-device demand, PV corrections,
round-trip efficiency and the LP history survive the beta.63/64 -> beta.65
upgrade. This module pins the inventory of learned stores and fails when one
is named in a ``RETIRED_*`` table or touched by ``_migrate_2_8_to_2_9``.
Only synthetic values are used.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

PKG = "custom_components.alpha_ems_manager"
PKG_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "alpha_ems_manager"
)

#: (module relative to the package, attribute name, expected storage version or None).
LEARNED_STORES: tuple[tuple[str, str, int | None], ...] = (
    ("const", "STORAGE_KEY_TEMPLATE", None),
    ("const", "STORAGE_VERSION", 2),
    ("const", "EMS_STORAGE_KEY", None),
    ("const", "STORAGE_VERSION_EMS", 1),
    ("const", "FORECAST_INDEX_KEY_TEMPLATE", None),
    ("const", "FORECAST_MONTH_KEY_TEMPLATE", None),
    ("const", "FORECAST_STORAGE_VERSION", 1),
    ("const", "QUARTER_STORAGE_KEY", None),
    ("const", "QUARTER_STORAGE_VERSION", 1),
    ("const", "LEDGER_STORAGE_KEY", None),
    ("const", "LEDGER_STORAGE_VERSION", 1),
    ("const", "RUNTIME_STORAGE_KEY", None),
    ("const", "RUNTIME_STORAGE_VERSION", 1),
    ("const", "EV_SESSIONS_STORAGE_KEY", None),
    ("const", "EV_SESSIONS_STORAGE_VERSION", 1),
    ("const", "PRICE_STORAGE_KEY", None),
    ("const", "PRICE_STORAGE_VERSION", 1),
    ("const", "REGISTRY_CACHE_STORAGE_KEY", None),
    ("const", "REGISTRY_CACHE_STORAGE_VERSION", 1),
    ("const", "FINANCE_DAY_STORAGE_KEY", None),
    ("const", "FINANCE_DAY_STORAGE_VERSION", 3),
    ("ems_flow_store", "NET_RETURN_STORAGE_KEY", None),
    ("ems_flow_store", "NET_RETURN_STORAGE_VERSION", 1),
    ("storage_migration", "S1_PARTITION_KEY", None),
    ("storage_migration", "LEARNED_CARRY_KEY", None),
)

#: Tables the scan must find (module, name); a rename cannot disable the guard.
REQUIRED_TABLES = (
    ("__init__", "_RETIRED_OPTION_KEYS"),
    ("ems_runtime.deprecation_notices", "RETIRED_SENSORS"),
)

LEARNED_PREFIX = "learned_"
_REMOVERS = {"pop", "popitem", "async_remove", "remove", "discard", "clear"}


def _module_name(rel: str) -> str:
    return PKG if rel == "__init__" else f"{PKG}.{rel}"


def _resolve(module: str, name: str):
    return getattr(importlib.import_module(_module_name(module)), name)


def _stores() -> list[tuple[str, str, object]]:
    return [(m, n, _resolve(m, n)) for m, n, _ in LEARNED_STORES]


def _key_values() -> list[str]:
    return [v for _, _, v in _stores() if isinstance(v, str)]


def _prefixes() -> list[str]:
    """The fixed part of every key template (text before the first ``{``)."""
    out = set()
    for value in _key_values():
        # Keep the part after the entry id placeholder as the distinguishing tail.
        tail = value.split("{entry_id}", 1)[-1].lstrip(".")
        if tail:
            out.add(tail.split("{", 1)[0].rstrip("."))
    return sorted(out)


def _flatten(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k in value for s in _flatten(k)]
    if isinstance(value, (tuple, list, set, frozenset)):
        return [s for v in value for s in _flatten(v)]
    return []


def discover_tables() -> dict[tuple[str, str], list[str]]:
    """Module-level ``RETIRED_*`` / ``_RETIRED_*`` tables, values resolved."""
    found: dict[tuple[str, str], list[str]] = {}
    for path in sorted(PKG_DIR.rglob("*.py")):
        rel = path.relative_to(PKG_DIR).with_suffix("")
        parts = list(rel.parts)
        mod = ".".join(parts[:-1] if parts[-1] == "__init__" else parts) or "__init__"
        if parts == ["__init__"]:
            mod = "__init__"
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Name) and target.id.lstrip("_").startswith(
                    "RETIRED"
                ):
                    found[(mod, target.id)] = _flatten(_resolve(mod, target.id))
    return found


def offending_entries(entries: list[str]) -> list[str]:
    keys = set(_key_values())
    prefixes = _prefixes()
    bad = []
    for entry in entries:
        if (
            entry in keys
            or entry.startswith(LEARNED_PREFIX)
            or any(entry == p or entry.startswith(p + "{") for p in prefixes)
            or any(k.startswith(entry + "{") or entry.startswith(k) for k in keys)
        ):
            bad.append(entry)
    return bad


def _calls_touching_learned(source: str) -> list[str]:
    """Removal calls, deletes and ``Store(`` calls that name a learned key."""
    keys = set(_key_values())

    def learned_literals(node: ast.AST) -> list[str]:
        return [
            n.value
            for n in ast.walk(node)
            if isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and (n.value.startswith(LEARNED_PREFIX) or n.value in keys)
        ]

    def mentions_store_name(node: ast.AST) -> bool:
        names = {n for _, n, _ in LEARNED_STORES}
        return any(
            (isinstance(n, ast.Name) and n.id in names)
            or (isinstance(n, ast.Attribute) and n.attr in names)
            for n in ast.walk(node)
        )

    hits: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Delete):
            if learned_literals(node) or mentions_store_name(node):
                hits.append("del")
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if (name in _REMOVERS or name == "Store") and (
                learned_literals(node) or mentions_store_name(node)
            ):
                hits.append(name)
    return hits


def _migration_sources() -> str:
    """Source of ``_migrate_2_8_to_2_9`` plus every ``__init__`` helper it calls."""
    tree = ast.parse((PKG_DIR / "__init__.py").read_text(encoding="utf-8"))
    funcs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    seen: set[str] = set()
    todo = ["_migrate_2_8_to_2_9"]
    while todo:
        name = todo.pop()
        if name in seen or name not in funcs:
            continue
        seen.add(name)
        for n in ast.walk(funcs[name]):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                todo.append(n.func.id)
    assert "_migrate_2_8_to_2_9" in seen
    return "\n\n".join(ast.unparse(funcs[n]) for n in sorted(seen))


@pytest.mark.parametrize(("module", "name", "version"), LEARNED_STORES)
def test_pinned_store_resolves(module: str, name: str, version: int | None) -> None:
    value = _resolve(module, name)
    if version is None:
        assert isinstance(value, str) and value
    else:
        assert value == version


def test_net_return_key_lives_in_flow_store_not_const() -> None:
    const = importlib.import_module(f"{PKG}.const")
    assert not hasattr(const, "NET_RETURN_STORAGE_KEY")
    assert "net_return" in _resolve("ems_flow_store", "NET_RETURN_STORAGE_KEY")


def test_scan_finds_required_tables() -> None:
    tables = discover_tables()
    assert tables, "no RETIRED_* table found: the guard would be off"
    for key in REQUIRED_TABLES:
        assert key in tables, f"required retirement table {key} not found"


def test_no_learned_entry_in_any_retirement_table() -> None:
    for table, entries in discover_tables().items():
        assert offending_entries(entries) == [], f"{table} names learned data"


#: A boolean switch, not learned data: it stores nothing learned (#5136).
NOT_LEARNED_DATA_OPTIONS = frozenset({"CONF_LEARNED_BASE_SUBTRACT_AIRCO"})


def test_no_learned_config_option_in_const() -> None:
    const = importlib.import_module(f"{PKG}.const")
    bad = [
        n
        for n in dir(const)
        if n.startswith(("CONF_", "OPT_"))
        and n not in NOT_LEARNED_DATA_OPTIONS
        and isinstance(getattr(const, n), str)
        and getattr(const, n).startswith(LEARNED_PREFIX)
    ]
    assert bad == []


def test_migration_2_8_to_2_9_does_not_touch_learned_data() -> None:
    assert _calls_touching_learned(_migration_sources()) == []


# --- self-tests: prove the guard trips -------------------------------------


@pytest.mark.parametrize(
    "injected",
    [
        "learned_base_load",
        "learned_anything",
        "{domain}.{{entry_id}}.ems".format(domain="alpha_ems_manager"),
        "alpha_ems_manager.{entry_id}.learning",
        "alpha_ems_manager.{entry_id}.q.{month}",
        "alpha_ems_manager.net_return.{entry_id}",
    ],
)
def test_self_injected_learned_entry_trips(injected: str) -> None:
    table = list(discover_tables()[("__init__", "_RETIRED_OPTION_KEYS")])
    assert offending_entries(table) == []
    assert offending_entries([*table, injected]) == [injected]


def test_self_every_pinned_key_trips() -> None:
    for key in _key_values():
        assert offending_entries([key]) == [key]


@pytest.mark.parametrize(
    "source",
    [
        "def f(options):\n    options.pop('learned_efficiency')\n",
        "def f(o):\n    del o['learned_x']\n",
        "def f(hass):\n    hass.registry.async_remove('learned_sensor')\n",
        "def f(s):\n    s.pop(EMS_STORAGE_KEY)\n",
        "def f(hass):\n    Store(hass, 1, 'alpha_ems_manager.{entry_id}.ems')\n",
    ],
)
def test_self_synthetic_removal_trips(source: str) -> None:
    assert _calls_touching_learned(source) != []


def test_self_unrelated_removal_does_not_trip() -> None:
    assert _calls_touching_learned("def f(o):\n    o.pop('ev_label')\n") == []
