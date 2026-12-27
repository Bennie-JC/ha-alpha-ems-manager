"""The committed docs/dashboards/alpha-ems.yaml is the generator's output."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from tests.entity_ids import (
    ALL_ENTITY_IDS,
    DEFERRABLE_DEVICE_ENTITY_IDS,
    EMERGENCY_RESERVE_ENTITY_IDS,
    EV_PLAN_ENTITY_IDS,
    EXPECTATION_OPTIONAL_ENTITIES,
    OUTAGE_ENTITY_IDS,
    PAYBACK_DEVICE_ENTITY_IDS,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "export_dashboard.py"
COMMITTED = ROOT / "docs" / "dashboards" / "alpha-ems.yaml"


def _load_script():
    spec = importlib.util.spec_from_file_location("export_dashboard", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_yaml_equals_generator_output():
    expected = _load_script().render()
    assert COMMITTED.read_text(encoding="utf-8") == expected, (
        "run `python scripts/export_dashboard.py` and commit the result"
    )


def test_check_mode_reports_a_stale_file(tmp_path):
    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    module.TARGET.write_text("stale\n", encoding="utf-8")
    assert module.main(["--check"]) == 1
    assert module.TARGET.read_text(encoding="utf-8") == "stale\n"
    assert module.main([]) == 0
    assert module.main(["--check"]) == 0


def test_export_has_no_retired_or_unknown_sensor():
    text = _load_script().render()
    assert "actual_load_so_far" not in text
    # The system status sensor exists (sensor.py, #1095); only the entity id the
    # integration really registers may appear, never a guessed one.
    assert "sensor.alpha_ems_manager_system_status" not in text
    assert "sensor.alpha_ems_system_status" in text


def test_export_only_references_registered_entities():
    text = _load_script().render()
    referenced = set(re.findall(r"(?:binary_)?sensor\.alpha_ems_\w+", text))
    known = (
        set(ALL_ENTITY_IDS)
        | set(DEFERRABLE_DEVICE_ENTITY_IDS)
        | set(EV_PLAN_ENTITY_IDS)
        | set(OUTAGE_ENTITY_IDS)
        | set(EMERGENCY_RESERVE_ENTITY_IDS)
        | set(PAYBACK_DEVICE_ENTITY_IDS)
        | set(EXPECTATION_OPTIONAL_ENTITIES)
        | {"binary_sensor.alpha_ems_problem"}
    )
    assert referenced - known == set()


def test_header_and_docs_explain_the_device_name_prefix():
    header = "".join(
        line for line in COMMITTED.read_text(encoding="utf-8").splitlines(True)[:12]
    )
    assert "device name" in header
    assert "auto_dashboard" in header
    assert "Developer tools" in header
    for lang in ("en", "nl"):
        text = (ROOT / "docs" / lang / "dashboard.md").read_text(encoding="utf-8")
        assert "sensor.alpha_ems_manager_*" in text, lang
        assert "auto_dashboard" in text, lang


def test_json_option_writes_the_parsed_yaml_and_check_is_unchanged(tmp_path, capsys):
    import json

    import yaml

    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    module.TARGET.write_text("stale\n", encoding="utf-8")
    target = tmp_path / "out" / "alpha-ems.json"
    assert module.main(["--check", "--json", str(target)]) == 1
    assert capsys.readouterr().out == (
        f"{module.TARGET} is out of date; run scripts/export_dashboard.py\n"
    )
    assert module.TARGET.read_text(encoding="utf-8") == "stale\n"
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported == yaml.safe_load(COMMITTED.read_text(encoding="utf-8"))
    module.TARGET = COMMITTED
    assert module.main(["--check"]) == 0
    assert capsys.readouterr().out == ""


def test_json_export_holds_no_states_or_owner_data(tmp_path):
    module = _load_script()
    target = tmp_path / "d.json"
    module.main(["--json", str(target)])
    text = target.read_text(encoding="utf-8")
    assert "state" not in module.document()
    assert "owner" not in text.lower() and "hash" not in text.lower()


def test_export_contains_the_devices_view_with_generic_names():
    text = COMMITTED.read_text(encoding="utf-8")
    assert "path: devices" in text
    for generic in ("Washing machine", "Living room", "No area"):
        assert generic in text


def _decision_labels():
    from custom_components.alpha_ems_manager.dashboard.titles import title_lookup

    t = title_lookup("en")
    return t("plan_label_alternative"), t("plan_label_benefit"), t("card_plan_decision")


def _decision_card(config):
    for view in config["views"]:
        stack = [view]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if node.get("title") == _decision_labels()[2]:
                    return node
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
    raise AssertionError("decision card not found")


def test_decision_card_pins_entity_attributes_and_labels():
    import yaml

    module = _load_script()
    alt, benefit, _title = _decision_labels()
    content = _decision_card(yaml.safe_load(module.render()))["content"]
    entity = "sensor.alpha_ems_decision_explanation"
    assert f"state_attr('{entity}', 'alternative')" in content
    assert f"state_attr('{entity}', 'benefit_eur')" in content
    assert f"**{alt}:**" in content
    assert f"**{benefit}:**" in content
    assert (alt, benefit) == ("Best alternative", "Benefit (estimate)")


def test_render_with_a_custom_prefix_uses_it_everywhere():
    module = _load_script()
    text = module.render("alpha_ems_manager_")
    assert "sensor.alpha_ems_manager_decision_explanation" in text
    stray = re.findall(r"(?:binary_)?sensor\.alpha_ems_(?!manager_)\w+", text)
    assert stray == []


def test_prefix_without_output_is_a_parser_error(tmp_path):
    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    module.TARGET.write_text("keep\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        module.main(["--prefix", "x_"])
    assert exc.value.code == 2
    assert module.TARGET.read_text(encoding="utf-8") == "keep\n"


@pytest.mark.parametrize("extra", [["--prefix", "x_"], ["--output", "OUT"]])
def test_check_with_prefix_or_output_is_a_parser_error(tmp_path, extra):
    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    out = tmp_path / "out.yaml"
    args = [a.replace("OUT", str(out)) for a in extra]
    with pytest.raises(SystemExit) as exc:
        module.main(["--check", *args])
    assert exc.value.code == 2
    assert not out.exists()
    assert not module.TARGET.exists()


@pytest.mark.parametrize("prefix", [None, "alpha_ems_manager_"])
def test_json_equals_parsed_yaml_for_default_and_custom_prefix(tmp_path, prefix):
    import json

    import yaml

    module = _load_script()
    module.TARGET = tmp_path / "alpha-ems.yaml"
    yml, js = tmp_path / "a.yaml", tmp_path / "a.json"
    args = ["--output", str(yml), "--json", str(js)]
    if prefix:
        args = ["--prefix", prefix, *args]
    assert module.main(args) == 0
    assert yaml.safe_load(yml.read_text(encoding="utf-8")) == json.loads(
        js.read_text(encoding="utf-8")
    )
    assert not module.TARGET.exists()
    expected = module.render(prefix) if prefix else module.render()
    assert yml.read_text(encoding="utf-8") == expected


def test_prefix_is_normalised(tmp_path):
    module = _load_script()
    out = tmp_path / "o.yaml"
    assert module.main(["--prefix", "Alpha EMS Manager", "--output", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "sensor.alpha_ems_manager_decision_explanation" in text


@pytest.mark.parametrize("value", ["", "   ", "___"])
def test_empty_prefix_is_a_parser_error(tmp_path, value):
    module = _load_script()
    out = tmp_path / "o.yaml"
    with pytest.raises(SystemExit) as exc:
        module.main(["--prefix", value, "--output", str(out)])
    assert exc.value.code == 2
    assert not out.exists()


def test_header_and_docs_describe_prefix_and_output():
    module = _load_script()
    assert "--prefix" in module.HEADER and "--output" in module.HEADER
    for lang in ("en", "nl"):
        text = (ROOT / "docs" / lang / "dashboard.md").read_text(encoding="utf-8")
        assert "export_dashboard.py --prefix" in text, lang
        assert "--output" in text, lang
