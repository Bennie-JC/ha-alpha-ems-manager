"""Tests for scripts/dashboard_registry_check.py (synthetic data only)."""

import importlib.util
import json
import re
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "dashboard_registry_check.py"
spec = importlib.util.spec_from_file_location("dashboard_registry_check", SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

DASHBOARD = {
    "views": [
        {
            "sections": [
                {
                    "cards": [
                        {"type": "tile", "entity": "sensor.a1"},
                        {"type": "gauge", "entity": "sensor.a2"},
                        {"type": "statistic", "entity": "sensor.a3"},
                        {"type": "button", "entity": "switch.a4"},
                        {
                            "type": "entities",
                            "entities": ["sensor.a5", {"entity": "sensor.a6"}],
                        },
                        {
                            "type": "history-graph",
                            "entities": [{"entity": "sensor.a7"}],
                        },
                        {"type": "statistics-graph", "entities": ["sensor.a8"]},
                        {
                            "type": "vertical-stack",
                            "cards": [
                                {
                                    "type": "horizontal-stack",
                                    "cards": [{"type": "tile", "entity": "sensor.a9"}],
                                },
                                {
                                    "type": "grid",
                                    "cards": [
                                        {"type": "statistic", "entity": "sensor.a10"}
                                    ],
                                },
                            ],
                        },
                        {"type": "custom", "statistic": {"entity": "sensor.a11"}},
                    ]
                }
            ]
        }
    ]
}
IDS = {f"sensor.a{i}" for i in (1, 2, 3, 5, 6, 7, 8, 9, 10, 11)} | {"switch.a4"}


def make_export(drop=(), states=None, extra=()):
    states = states or {}
    ids = sorted(IDS)
    return {
        "registry": [
            {"entity_id": e, "unique_id": "u" + e} for e in ids if e not in drop
        ]
        + [{"entity_id": e, "unique_id": "x"} for e in extra],
        "states": [{"entity_id": e, "state": states.get(e, "5")} for e in ids]
        + [{"entity_id": e, "state": "secretstate"} for e in extra],
    }


def run(tmp_path, export, dashboard=DASHBOARD, capsys=None, explain=None, extra=()):
    (tmp_path / "e.json").write_text(json.dumps(export))
    (tmp_path / "d.json").write_text(json.dumps(dashboard))
    args = [
        "--export",
        str(tmp_path / "e.json"),
        "--dashboard",
        str(tmp_path / "d.json"),
    ]
    if explain is not None:
        (tmp_path / "x.json").write_text(json.dumps(explain))
        args += ["--explain", str(tmp_path / "x.json")]
    code = tool.main(args + list(extra))
    return code, capsys.readouterr().out


def test_walked_keys_pinned():
    assert tool.WALKED_KEYS == ("entity", "entities", "cards")


def test_all_card_shapes_found():
    assert tool.collect_entities(DASHBOARD) == IDS


def test_clean_pair_exits_zero(tmp_path, capsys):
    code, out = run(tmp_path, make_export(), capsys=capsys)
    assert code == 0
    assert "failing: 0" in out


def test_missing_unavailable_unknown_invalid_reported(tmp_path, capsys):
    export = make_export(
        drop=("sensor.a1",),
        states={"sensor.a2": "unavailable", "sensor.a3": "unknown", "sensor.a5": ""},
    )
    export["states"] = [s for s in export["states"] if s["entity_id"] != "sensor.a7"]
    code, out = run(tmp_path, export, capsys=capsys)
    assert code == 1
    assert "missing_from_registry (1):\n  sensor.a1" in out
    assert "unavailable (1):\n  sensor.a2" in out
    assert "unknown (1):\n  sensor.a3" in out
    assert "invalid_state (1):\n  sensor.a5" in out
    assert "missing_from_states (1):\n  sensor.a7" in out


def test_extra_export_entities_never_leak(tmp_path, capsys):
    export = make_export(
        extra=("sensor.zz_extra", "light.zz_other"), states={"sensor.a1": "unavailable"}
    )
    code, out = run(tmp_path, export, capsys=capsys)
    assert code == 1
    assert "zz_" not in out
    assert "secretstate" not in out


def test_yaml_dashboard(tmp_path, capsys):
    (tmp_path / "e.json").write_text(json.dumps(make_export()))
    (tmp_path / "d.yaml").write_text(
        "views:\n- cards:\n  - type: tile\n    entity: sensor.a1\n"
    )
    code = tool.main(
        ["--export", str(tmp_path / "e.json"), "--dashboard", str(tmp_path / "d.yaml")]
    )
    assert code == 0


def test_unreadable_input_exits_two(tmp_path, capsys):
    code = tool.main(
        [
            "--export",
            str(tmp_path / "no.json"),
            "--dashboard",
            str(tmp_path / "no.json"),
        ]
    )
    assert code == 2


def test_no_hardcoded_entity_ids():
    src = SCRIPT.read_text()
    assert not re.search(
        r"\b(sensor|switch|number|select|binary_sensor|light|button)\.[a-z0-9_]+", src
    )


UNKNOWNS = {"sensor.a2": "unavailable", "sensor.a3": "unknown"}


def test_explained_entries_listed_with_reason(tmp_path, capsys):
    explain = {
        "sensor.a2": "disabled_by_default",
        "sensor.a3": "optional_integration: needs add-on",
    }
    code, out = run(
        tmp_path, make_export(states=UNKNOWNS), capsys=capsys, explain=explain
    )
    assert code == 1  # non-strict exit code unchanged
    assert "  sensor.a2 [disabled_by_default]" in out
    assert "  sensor.a3 [optional_integration: needs add-on]" in out


def test_strict_passes_when_all_unknowns_explained(tmp_path, capsys):
    explain = {"sensor.a2": "not_yet_published", "sensor.a3": "disabled_by_default"}
    code, _ = run(
        tmp_path,
        make_export(states=UNKNOWNS),
        capsys=capsys,
        explain=explain,
        extra=["--strict"],
    )
    assert code == 0


def test_strict_fails_on_unexplained_unknown(tmp_path, capsys):
    code, out = run(
        tmp_path,
        make_export(states=UNKNOWNS),
        capsys=capsys,
        explain={"sensor.a2": "not_yet_published"},
        extra=["--strict"],
    )
    assert code == 1
    assert "  sensor.a3\n" in out + "\n"


def test_strict_fails_on_missing_even_when_explained(tmp_path, capsys):
    code, _ = run(
        tmp_path,
        make_export(drop=("sensor.a1",)),
        capsys=capsys,
        explain={"sensor.a1": "not_yet_published"},
        extra=["--strict"],
    )
    assert code == 1


def test_strict_clean_exits_zero_and_without_strict_unchanged(tmp_path, capsys):
    code, _ = run(tmp_path, make_export(), capsys=capsys, extra=["--strict"])
    assert code == 0
    code, _ = run(tmp_path, make_export(states=UNKNOWNS), capsys=capsys)
    assert code == 1


def test_bad_reason_category_exits_two(tmp_path, capsys):
    code, _ = run(
        tmp_path,
        make_export(states=UNKNOWNS),
        capsys=capsys,
        explain={"sensor.a2": "because"},
    )
    assert code == 2
