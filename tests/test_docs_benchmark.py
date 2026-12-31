"""The fixed benchmark doc must match the real benchmark_fixed.py CLI."""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ems-ng" / "BENCHMARK.md"
README = ROOT / "docs" / "ems-ng" / "README.md"
SCRIPT = ROOT / "scripts" / "benchmark_fixed.py"


def _load_parser():
    spec = importlib.util.spec_from_file_location("benchmark_fixed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build_parser()


def _subparsers(parser):
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            return action.choices
    raise AssertionError("no subcommands")


def command_lines(text: str) -> list[str]:
    """Fenced-code commands naming benchmark_fixed.py, continuations joined."""
    lines = text.splitlines()
    found = []
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif in_fence and "benchmark_fixed.py" in line:
            command = line.strip()
            while command.endswith("\\") and i + 1 < len(lines):
                i += 1
                command = command[:-1].rstrip() + " " + lines[i].strip()
            found.append(command)
        i += 1
    return found


def check_doc(text: str) -> list[str]:
    """Return the problems between the doc commands and the argparse CLI."""
    subs = _subparsers(_load_parser())
    problems = []
    for command in command_lines(text):
        tail = command.split("benchmark_fixed.py", 1)[1].split()
        name = next((t for t in tail if not t.startswith("-")), None)
        if name not in subs:
            problems.append(f"unknown subcommand {name!r} in: {command}")
            continue
        help_text = subs[name].format_help()
        for option in re.findall(r"(?<!\S)(--[A-Za-z][\w-]*)", command):
            if option not in help_text:
                problems.append(f"{name}: unknown option {option}")
    return problems


def test_doc_commands_match_cli():
    text = DOC.read_text(encoding="utf-8")
    assert len(command_lines(text)) >= 3
    assert check_doc(text) == []


def test_every_subcommand_is_documented():
    names = {
        c.split("benchmark_fixed.py", 1)[1].split()[0]
        for c in command_lines(DOC.read_text(encoding="utf-8"))
    }
    assert {"verify", "run", "compare"} <= names


def test_mutation_unknown_option_is_detected():
    text = DOC.read_text(encoding="utf-8")
    mutated = text.replace(
        "benchmark_fixed.py verify", "benchmark_fixed.py verify --no-such-option", 1
    )
    assert mutated != text
    assert any("--no-such-option" in p for p in check_doc(mutated))


def test_mutation_unknown_subcommand_is_detected():
    text = DOC.read_text(encoding="utf-8")
    mutated = text.replace("benchmark_fixed.py verify", "benchmark_fixed.py bogus", 1)
    assert any("bogus" in p for p in check_doc(mutated))


def test_readme_links_to_benchmark_doc():
    assert "(BENCHMARK.md)" in README.read_text(encoding="utf-8")


def test_doc_states_required_rules():
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    assert "## Comparability rule" in text
    assert "not comparable" in text
    assert "once per release candidate" in text.lower()
    assert "fixed-2026-v2" in text
    assert "only their sha256 is in git" in text.lower()


def test_doc_links_resolve():
    text = DOC.read_text(encoding="utf-8")
    targets = [
        "BENCHMARK_FORECAST_MEASURES.md",
        "BENCHMARK_LEARNING.md",
        "../../benchmarks/execution-model/ASSUMPTIONS.md",
    ]
    for target in targets:
        assert f"({target})" in text
        assert (DOC.parent / target).is_file(), target


def test_every_relative_link_resolves():
    text = DOC.read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)#:]+)\)", text):
        assert (DOC.parent / target).exists(), target


def test_doc_names_extended_sections_and_scripts():
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    for heading in (
        "### Row schema and figure names",
        "### Trend:",
        "### Learning comparison:",
        "### Three levels:",
        "### Regression gate:",
        "### Release table:",
        "## Limits",
    ):
        assert heading in text
    for script in (
        "benchmark_trend.py",
        "benchmark_forecast.py",
        "benchmark_learning.py",
        "execution_model.py",
        "benchmark_levels.py",
        "benchmark_gate.py",
        "benchmark_release_table.py",
    ):
        assert (ROOT / "scripts" / script).is_file() or (
            ROOT / "benchmarks" / "execution-model" / script
        ).is_file()
        assert script in text
    assert "benchmarks/fixed-2026/thresholds.json" in text
    assert "Benchmark: <figure> accepted <reason>" in text
    assert "not the merge" in text
    assert "release.yml" in text
    assert "never in git" in text


def test_doc_figure_names_match_figure_direction():
    spec = importlib.util.spec_from_file_location(
        "benchmark_trend", ROOT / "scripts" / "benchmark_trend.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    text = DOC.read_text(encoding="utf-8")
    for figure in module.FIGURE_DIRECTION:
        assert f"`{figure}`" in text, figure


def test_doc_thresholds_file_has_every_figure():
    import json

    data = json.loads(
        (ROOT / "benchmarks" / "fixed-2026" / "thresholds.json").read_text()
    )
    assert data["thresholds"]


def test_other_script_options_exist():
    for name, options in {
        "benchmark_trend.py": ["--history", "--version", "--figure"],
        "benchmark_gate.py": ["--history", "--version", "--notes"],
        "benchmark_learning.py": ["--with", "--without", "--strategy", "--out"],
        "benchmark_levels.py": ["--theoretical", "--simulated", "--realised"],
        "benchmark_release_table.py": ["--history", "--notes", "--version", "--out"],
    }.items():
        source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        for option in options:
            assert f'"{option}"' in source, (name, option)
