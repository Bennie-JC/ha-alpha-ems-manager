"""Every error key a flow can set must have a real text in en and nl.

``config_flow.py`` and ``validation.py`` are parsed with ``ast``; no pinned list
is involved, so a new ``errors[...] = "key"`` without a translation fails here.
The install wizard reads ``config.error``, the options flow ``options.error``.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

PKG = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
LANGUAGES = ("en", "nl")
FLOW_CLASSES = {"AlphaEmsConfigFlow": "config", "AlphaEmsOptionsFlow": "options"}
SECTIONS = {"config", "options"}

# Module-level helpers that set error keys, and the flows that reach them.
# Read from the call sites; test_helper_table_matches_call_sites re-derives it
# from the source, so a wrong or missing entry fails instead of being guessed.
HELPER_FLOWS: dict[str, set[str]] = {
    "_validate_safety": {"config"},  # wizard safety step
    "_validate_battery": {"config", "options"},  # via _validate_safety + battery page
    "_validate_supplier": {"options"},  # options supplier page
    "_validate_tariff": set(),  # wrapper only, no caller of its own
    "_validate_statutory": {"options"},  # options supplier_advanced page
    "_validate_price_source_order": {"options"},  # options advanced page
    "_validate_netting_period": {"options"},  # options advanced page
    "_validate_netting_baseline": {"options"},  # options advanced page
    "_validate_tax_reduction": {"options"},  # via _validate_statutory
    "_validate_preferences": {"config", "options"},  # both preferences steps
    "_validate_ev_vehicle": {"options"},  # the merged EV page
}

# ERROR_* constants in validation.py come back from validate_*_entity. The
# wizard only calls validate_power_entity; the options flow uses all of them.
CONSTANT_FLOWS: dict[str, set[str]] = {
    "ERROR_NOT_FOUND": {"config", "options"},
    "ERROR_INVALID_POWER": {"config", "options"},
    "ERROR_NOT_NUMERIC": {"config", "options"},
    "ERROR_INVALID_ENERGY": {"options"},
    "ERROR_INVALID_PERCENTAGE": {"options"},
}

# Keys the static pass cannot see because the value is a variable. Each entry
# says where the key really comes from; none is skipped silently.
DYNAMIC_SETTERS = {
    # errors[fid] = error, error = validate_power_entity(...): the ERROR_* constants
    "AlphaEmsConfigFlow.async_step_missing",
    # errors[key] = error, same validators: the ERROR_* constants
    "AlphaEmsOptionsFlow._validate",
}


def _str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _scope_keys(func: ast.AST) -> set[str]:
    keys: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "errors"
                    and (value := _str(node.value))
                ):
                    keys.add(value)
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                if _str(k) == "base" and (value := _str(v)):
                    keys.add(value)
    return keys


def _placeholders(func: ast.AST) -> set[str] | None:
    """Placeholder names a scope supplies; None when not a literal dict."""
    names: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.keyword) and node.arg == "description_placeholders":
            if not isinstance(node.value, ast.Dict):
                return None
            names |= {s for k in node.value.keys if (s := _str(k))}
    return names


def _functions(tree: ast.Module):
    """Yield (scope, flow or None, name, node) for module functions and methods."""
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node.name, None, node.name, node
        elif isinstance(node, ast.ClassDef) and node.name in FLOW_CLASSES:
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield (
                        f"{node.name}.{item.name}",
                        FLOW_CLASSES[node.name],
                        item.name,
                        item,
                    )


def _names_used(func: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(func) if isinstance(n, ast.Name)}


def derive_helper_flows(flow_source: str) -> dict[str, set[str]]:
    """Flows reaching each module-level function, through direct or nested use."""
    funcs = list(_functions(ast.parse(flow_source)))
    helpers = {name for scope, flow, name, _ in funcs if flow is None}
    uses = {scope: _names_used(node) & helpers for scope, _, _, node in funcs}
    flow_of = {scope: flow for scope, flow, _, _ in funcs}
    reach: dict[str, set[str]] = {h: set() for h in helpers}
    for scope, used in uses.items():
        if flow_of[scope]:
            for h in used:
                reach[h].add(flow_of[scope])
    changed = True
    while changed:  # a helper called by a reached helper is reached too
        changed = False
        for caller in helpers:
            for h in uses[caller] - {caller}:
                if not reach[caller] <= reach[h]:
                    reach[h] |= reach[caller]
                    changed = True
    return reach


def collect(
    flow_source: str, validation_source: str
) -> list[tuple[str, str, set[str], set[str] | None]]:
    """Return (key, origin, flows, placeholders supplied) for every static key."""
    tree = ast.parse(flow_source)
    funcs = list(_functions(tree))
    placeholders = {scope: _placeholders(node) for scope, _, _, node in funcs}
    out: list[tuple[str, str, set[str], set[str] | None]] = []
    for scope, flow, name, node in funcs:
        keys = _scope_keys(node)
        if not keys:
            continue
        if flow:
            out += [(k, scope, {flow}, placeholders[scope]) for k in sorted(keys)]
            continue
        assert name in HELPER_FLOWS, (
            f"{name} sets error keys but is not in HELPER_FLOWS: classify it"
        )
        supplied: set[str] | None = set()
        for s, f, _, n in funcs:
            if f and name in _names_used(n):
                supplied = (
                    None
                    if None in (supplied, placeholders[s])
                    else (supplied | placeholders[s])
                )
        out += [(k, scope, set(HELPER_FLOWS[name]), supplied) for k in sorted(keys)]
    for node in ast.parse(validation_source).body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id.startswith("ERROR_")
            and (value := _str(node.value))
        ):
            name = node.targets[0].id
            assert name in CONSTANT_FLOWS, f"{name} is not in CONSTANT_FLOWS"
            out.append((value, name, set(CONSTANT_FLOWS[name]), set()))
    return out


def problems(collected, texts: dict[str, dict[str, dict[str, str]]]) -> list[str]:
    """Check every key against ``texts[language][section]``."""
    found: list[str] = []
    for key, origin, flows, supplied in collected:
        for language, sections in texts.items():
            for flow in sorted(flows):
                text = sections[flow].get(key)
                where = f"{key} ({origin}) in {language} {flow}.error"
                if not text or text == key:
                    found.append(f"{where}: missing, empty or raw")
                    continue
                for name in re.findall(r"{(\w+)}", text):
                    if supplied is None or name not in supplied:
                        found.append(f"{where}: placeholder {{{name}}} not supplied")
    return found


def _texts() -> dict[str, dict[str, dict[str, str]]]:
    texts = {}
    for language in LANGUAGES:
        data = json.loads(
            (PKG / "translations" / f"{language}.json").read_text("utf-8")
        )
        texts[language] = {s: data[s]["error"] for s in SECTIONS}
    return texts


def _sources() -> tuple[str, str]:
    return (
        (PKG / "config_flow.py").read_text("utf-8"),
        (PKG / "validation.py").read_text("utf-8"),
    )


def test_every_flow_error_key_is_translated() -> None:
    assert problems(collect(*_sources()), _texts()) == []


def test_ast_pass_finds_the_known_keys() -> None:
    keys = {(k, f) for k, _, flows, _ in collect(*_sources()) for f in flows}
    assert ("min_soc_not_below_max", "config") in keys
    assert ("min_soc_not_below_max", "options") in keys
    assert ("entity_not_found", "config") in keys
    assert ("supplier_unknown", "config") in keys


def test_helper_table_matches_call_sites() -> None:
    flow_source, _ = _sources()
    derived = derive_helper_flows(flow_source)
    for name, flows in HELPER_FLOWS.items():
        assert derived.get(name) is not None, f"{name} no longer exists"
        assert derived[name] == flows, f"{name}: table {flows}, source {derived[name]}"


def test_every_validate_helper_is_classified() -> None:
    names = {
        n.name
        for n in ast.parse(_sources()[0]).body
        if isinstance(n, ast.FunctionDef) and n.name.startswith("_validate")
    }
    assert names == set(HELPER_FLOWS), names ^ set(HELPER_FLOWS)


def test_dynamic_setters_exist() -> None:
    scopes = {scope for scope, *_ in _functions(ast.parse(_sources()[0]))}
    assert scopes >= DYNAMIC_SETTERS


def test_validation_constants_are_the_values_flows_can_return() -> None:
    _, validation_source = _sources()
    names = {
        n.targets[0].id
        for n in ast.parse(validation_source).body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id.startswith("ERROR_")
    }
    assert names == set(CONSTANT_FLOWS)


FLOW_SNIPPET = """
class AlphaEmsConfigFlow:
    async def async_step_x(self, user_input=None):
        errors = {}
        errors["field"] = "brand_new_key"
        return self.async_show_form(
            errors=errors, description_placeholders={"have": "1"}
        )

def _validate_new(user_input):
    return {"base": "other_new_key"}
"""


def test_guard_detects_an_untranslated_key() -> None:
    flow_source, validation_source = _sources()
    collected = collect(
        flow_source + FLOW_SNIPPET.replace("_validate_new", "_validate_safety"),
        validation_source,
    )
    found = problems(collected, _texts())
    assert any("brand_new_key" in p and "en config" in p for p in found)
    assert any("brand_new_key" in p and "nl config" in p for p in found)


def test_unclassified_helper_fails() -> None:
    flow_source, validation_source = _sources()
    with pytest.raises(AssertionError, match="not in HELPER_FLOWS"):
        collect(flow_source + FLOW_SNIPPET, validation_source)


def test_placeholder_passes_only_when_supplied() -> None:
    texts = {"en": {"config": {"k": "Day {have} of {need}"}, "options": {}}}
    ok = [("k", "x", {"config"}, {"have", "need"})]
    bad = [("k", "x", {"config"}, {"have"})]
    unknown = [("k", "x", {"config"}, None)]
    assert problems(ok, texts) == []
    assert any("{need}" in p for p in problems(bad, texts))
    assert problems(unknown, texts)


def test_empty_or_raw_text_fails() -> None:
    texts = {"en": {"config": {"a": "", "b": "b"}, "options": {}}}
    collected = [(k, "x", {"config"}, set()) for k in ("a", "b", "c")]
    assert len(problems(collected, texts)) == 3
