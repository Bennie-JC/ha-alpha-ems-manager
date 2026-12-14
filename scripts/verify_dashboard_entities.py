"""Release gate: every dashboard entity must show a real value.

Read-only. Takes a Home Assistant states export (a JSON list of state objects
with ``entity_id``, ``state`` and optional ``attributes``; path given at run time)
and the dashboard the integration generates, and classifies every dashboard
entity as ``missing``, ``unavailable``, ``unknown`` (unexplained),
``unknown_explained``, ``unexplained_zero`` or ``ok``. A key whose entity id
occurs more than once in the export is counted as ``ambiguous``.

The dashboard is built with ``build_dashboard`` and the resolver of
``scripts/export_dashboard.py`` (``default_entity_ids``, imported, not copied).

Join: the states export has no ``unique_id``, so the join between a state and a
sensor key is the *name slug*, not the key. A dashboard entity with default id
``<domain>.alpha_ems_<slug>`` matches the state whose domain is the same and
whose object id is exactly ``<prefix><slug>`` (``--prefix``, default
``alpha_ems_``; use e.g. ``alpha_ems_manager_`` when the device name differs).
The match is exact, never a suffix match, so ``import_price`` and
``net_import_price`` cannot collide. Older sensors with translated object ids
report ``missing``.

Scope: only the keys of the resolver map (sensor descriptions plus the problem
binary sensor) are classified. A dashboard entity outside that map is out of
scope: it is counted in the fixed aggregate ``unmapped``, never listed and never
a failure.

An ``unknown`` state is explained only when its ``unavailable_reason`` attribute
is a code of ``UNAVAILABLE_REASONS``. A numeric 0 is ``unexplained_zero`` only on
a key of ``ZERO_IMPLAUSIBLE``.

Output: counts per class, plus per failing class the first ``MAX_LIST`` sorted
generic sensor keys and a ``truncated`` flag. No entity ids, no values. The
whole result passes ``check_output``; ``--out`` refuses a path inside a git work
tree. Exit 0 = pass, 1 = at least one failing entity, 2 = bad input or output.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, REPO_ROOT / "scripts" / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Reuse the privacy helpers of the backtest CLI instead of copying them.
_bt = _load("backtest_cli_for_dashboard_verify", "backtest_energy_expectation.py")
_export = _load("export_dashboard_for_verify", "export_dashboard.py")
CliError = _bt.CliError
check_output = _bt.check_output
inside_git_worktree = _bt.inside_git_worktree
MAX_LIST = _bt.MAX_LIST
default_entity_ids = _export.default_entity_ids

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.sensor_provider import UNAVAILABLE_REASONS

DEFAULT_PREFIX = "alpha_ems_"
BASE = "alpha_ems_"

#: Sensor keys whose value cannot be exactly 0 while the integration runs.
ZERO_IMPLAUSIBLE = frozenset(
    {
        "import_price",  # all-in EUR/kWh price; a zero is a failed calculation
        "export_price",  # all-in EUR/kWh price; a zero is a failed calculation
        "dynamic_battery_reserve",  # kWh stored-energy requirement; floor is above 0
    }
)

FAIL_CLASSES = ("missing", "unavailable", "unknown", "unexplained_zero", "ambiguous")
ALL_CLASSES = (*FAIL_CLASSES, "unknown_explained", "ok")
PROFILE_FLAGS = (
    "pv",
    "battery",
    "ev",
    "heating_cooling",
    "boiler",
    "outage_management",
)


def build_profile(spec: str) -> InstallationProfile:
    """``full`` or a comma list of ``PROFILE_FLAGS`` (``none`` for no equipment)."""
    spec = spec.strip().lower()
    if spec == "full":
        names = set(PROFILE_FLAGS)
    elif spec in ("", "none"):
        names = set()
    else:
        names = {part.strip() for part in spec.split(",")}
    if not names <= set(PROFILE_FLAGS):
        raise CliError("invalid profile")
    return InstallationProfile(**{f"has_{n}": n in names for n in PROFILE_FLAGS})


def _collect(node: Any, found: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "entity" and isinstance(value, str):
                found.append(value)
            elif key == "entities" and isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        found.append(item)
                    elif isinstance(item, dict) and isinstance(item.get("entity"), str):
                        found.append(item["entity"])
                    else:
                        _collect(item, found)
            else:
                _collect(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect(item, found)


def dashboard_entities(profile: InstallationProfile) -> tuple[dict[str, str], int]:
    """Return ``({key: default_entity_id}, unmapped_count)`` for the dashboard."""
    ids = default_entity_ids()
    inverse = {entity_id: key for key, entity_id in ids.items()}
    config = build_dashboard(profile, resolve=ids.get, language="en")
    found: list[str] = []
    _collect(config, found)
    keys: dict[str, str] = {}
    unmapped = 0
    for entity_id in set(found):
        key = inverse.get(entity_id)
        if key is None:
            unmapped += 1
        else:
            keys[key] = entity_id
    return keys, unmapped


def load_states(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CliError("cannot read the states export") from None
    if not isinstance(data, list):
        raise CliError("malformed states export")
    for item in data:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("entity_id"), str)
            or "." not in item["entity_id"]
            or not isinstance(item.get("state"), str)
            or not isinstance(item.get("attributes", {}), dict)
        ):
            raise CliError("malformed states export")
    return data


def _is_zero(state: str) -> bool:
    try:
        return float(state) == 0.0
    except ValueError:
        return False


def classify(
    keys: dict[str, str], states: list[dict[str, Any]], prefix: str
) -> dict[str, list[str]]:
    """Map every class to the sorted generic keys that fall in it."""
    index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in states:
        domain, _, obj = item["entity_id"].partition(".")
        index.setdefault((domain, obj), []).append(item)
    result: dict[str, list[str]] = {name: [] for name in ALL_CLASSES}
    for key, entity_id in keys.items():
        domain, _, obj = entity_id.partition(".")
        slug = obj.removeprefix(BASE)
        matches = index.get((domain, f"{prefix}{slug}"), [])
        if not matches:
            result["missing"].append(key)
        elif len(matches) > 1:
            result["ambiguous"].append(key)
        else:
            state = matches[0]["state"]
            attrs = matches[0].get("attributes", {})
            if state == "unavailable":
                result["unavailable"].append(key)
            elif state == "unknown":
                reason = attrs.get("unavailable_reason")
                explained = isinstance(reason, str) and reason in UNAVAILABLE_REASONS
                result["unknown_explained" if explained else "unknown"].append(key)
            elif key in ZERO_IMPLAUSIBLE and _is_zero(state):
                result["unexplained_zero"].append(key)
            else:
                result["ok"].append(key)
    return {name: sorted(values) for name, values in result.items()}


def build_result(classes: dict[str, list[str]], unmapped: int) -> dict[str, Any]:
    counts = {name: len(classes[name]) for name in ALL_CLASSES}
    counts["unmapped"] = unmapped
    failing = {
        name: {
            "keys": classes[name][:MAX_LIST],
            "truncated": len(classes[name]) > MAX_LIST,
        }
        for name in FAIL_CLASSES
        if classes[name]
    }
    return {
        "passed": not failing,
        "counts": counts,
        "failing": failing,
    }


def render(result: dict[str, Any], fmt: str) -> str:
    if fmt == "json":
        return json.dumps(result, indent=2, sort_keys=True) + "\n"
    lines = ["class\tcount"]
    lines += [f"{name}\t{n}" for name, n in result["counts"].items()]
    for name, info in result["failing"].items():
        more = " (truncated)" if info["truncated"] else ""
        lines.append(f"{name}: {', '.join(info['keys'])}{more}")
    lines.append("result: " + ("pass" if result["passed"] else "fail"))
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # never echo the offending argument
        self.exit(2, "error: invalid command line arguments (see --help)\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument("states", type=Path, help="states export (JSON list)")
    parser.add_argument("--profile", default="full", help="full, none or a flag list")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help="entity id prefix")
    parser.add_argument("--format", choices=("table", "json"), default="table")
    parser.add_argument("--out", type=Path, default=None, help="write here")
    args = parser.parse_args(argv)
    try:
        if args.out is not None and inside_git_worktree(args.out):
            raise CliError("refusing to write inside a git work tree")
        profile = build_profile(args.profile)
        states = load_states(args.states)
        keys, unmapped = dashboard_entities(profile)
        result = build_result(classify(keys, states, args.prefix), unmapped)
        check_output(result)
        text = render(result, args.format)
        check_output(text)
    except CliError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    if args.out is not None:
        try:
            args.out.write_text(text, encoding="utf-8")
        except OSError:
            print("error: cannot write the output", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
