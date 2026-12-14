"""The verification plan holds the seven-point final-validation matrix."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ems-ng" / "VERIFICATION_PLAN.md"
HEADINGS = (
    "F1. Automatic emergency reserve",
    "F2. Battery protection",
    "F3. Financial optimisation",
    "F4. Configuration",
    "F5. Sensors",
    "F6. Dashboard",
    "F7. Preservation of historical data and learned data",
)
STATES = (
    "reserve off",
    "reserve on and not raised",
    "reserve on and raised",
)
FORBIDDEN = (
    "press",
    "call the service",
    "set the option",
    "write to",
    "edit",
    "change the option",
    "restart the add-on",
)
LINES = ("Observe", "Proof", "Pass", "Fail")


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def _matrix(text: str | None = None) -> str:
    text = _text() if text is None else text
    match = re.search(
        r"^## Final validation matrix\n(.*?)(?=^## |\Z)", text, re.S | re.M
    )
    assert match, "the plan has no '## Final validation matrix' section"
    return match.group(1)


def _sections(body: str) -> dict[str, str]:
    parts = re.split(r"^### ", body, flags=re.M)[1:]
    return {p.split("\n", 1)[0].strip(): p for p in parts}


def _line(section: str, label: str) -> str:
    match = re.search(rf"^- {label}:(.*?)(?=^- |\Z)", section, re.S | re.M)
    assert match, f"missing '{label}' line"
    return " ".join(match.group(1).lower().split())


def test_matrix_has_the_seven_headings_in_order():
    assert tuple(re.findall(r"^### (.+)$", _matrix(), re.M)) == HEADINGS


def test_every_point_has_a_check_and_a_covered_by_line():
    sections = _sections(_matrix())
    for heading in HEADINGS:
        for label in (*LINES, "Covered before install by"):
            assert _line(sections[heading], label), (heading, label)


def test_reserve_points_name_all_three_states():
    sections = _sections(_matrix())
    for heading in HEADINGS[:2]:
        observe = _line(sections[heading], "Observe")
        assert all(state in observe for state in STATES), heading
        pass_line = _line(sections[heading], "Pass")
        assert "reserve on and raised" in pass_line, heading
        assert "higher" in pass_line and "floor" in pass_line, heading
        fail = _line(sections[heading], "Fail")
        assert "reserve on and raised" in fail, heading
    # Pass names the states: F1 in full, F2 as "reserve off" plus the two
    # reserve-on states.
    for heading in HEADINGS[:2]:
        pass_line = _line(sections[heading], "Pass")
        assert "reserve off" in pass_line, heading
        assert "reserve on and not raised" in pass_line, heading
    fail_f2 = _line(sections[HEADINGS[1]], "Fail")
    assert "reserve off" in fail_f2 and "not raised" in fail_f2


def test_dispatch_expiry_scenario_has_its_four_lines():
    text = _text()
    match = re.search(
        r"^### D1\. Dispatch expiry after a non-executable quarter\n"
        r"(.*?)(?=^#{2,3} |\Z)",
        text,
        re.S | re.M,
    )
    assert match, "D1 heading missing"
    for label in LINES:
        assert _line(match.group(1), label), label
    assert "read-back" in match.group(1)
    assert match.start() < text.index("## Final validation matrix")


def test_reporting_names_all_points_and_the_blocking_set():
    text = _text()
    body = text[text.index("## Reporting") :]
    for point in ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "D1"):
        assert point in body, point
    flat = " ".join(body.split())
    assert re.search(
        r"fail in F1 .*?F2 .*?F3 .*?or F7 .*?blocks the release.*?D1", flat
    )
    assert re.search(r"F4 .*?F5 .*?and F6 .*?triaged", flat)


def test_covered_by_names_exist_or_say_none_yet():
    sections = _sections(_matrix())
    for heading in HEADINGS:
        line = _line(sections[heading], "Covered before install by")
        names = re.findall(
            r"`([^`]+)`", sections[heading].split("Covered before install by:")[1]
        )
        if not names:
            assert "none yet" in line, heading
        for name in names:
            assert name.startswith(("tests/", "scripts/")), (heading, name)
            assert (ROOT / name).exists(), (heading, name)


def test_matrix_has_no_write_wording():
    body = _matrix().lower()
    for word in FORBIDDEN:
        assert not re.search(rf"\b{re.escape(word)}\b", body), word


def test_guard_detects_a_missing_state_and_write_wording():
    broken = _text().replace("reserve on and not raised", "reserve idle", 1)
    f1 = _sections(_matrix(broken))[HEADINGS[0]]
    assert "reserve on and not raised" not in _line(f1, "Observe")
    assert re.search(r"\bwrite to\b", "write to the inverter")
