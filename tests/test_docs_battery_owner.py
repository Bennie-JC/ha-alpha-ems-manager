"""Guards for the battery owner documentation (public repository: no private data)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "ems-ng" / "BATTERY_OWNER.md"
README = ROOT / "docs" / "ems-ng" / "README.md"
TRADING_LOG = ROOT / "docs" / "TRADING_LOG.md"

SECTIONS = ("The kinds, and which to render", "Outcome mapping")

REQUIRED_TERMS = (
    "automatic",
    "manual",
    "external",
    "returning",
    "take_over",
    "release",
    "interruption",
    "owner_state",
    "manual_takeover",
    "external_writer",
    "60",
    "86400",
)

# A token-like prefix, built by concatenation so the literal never appears here.
_TOKEN_PREFIX = "gh" + "s_"

FORBIDDEN_PATTERNS = (
    re.compile(
        r"\b(?:sensor|switch|number|select|binary_sensor|input_boolean|"
        r"input_datetime|climate|light)\."
        r"(?!alpha_ems_battery_owner\b)[a-z0-9_]+",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:kWp|Wp)\b", re.IGNORECASE),
    re.compile(re.escape(_TOKEN_PREFIX), re.IGNORECASE),
)


def _section(text: str, heading: str) -> str:
    """Return the body under ``## heading`` up to the next ``## `` heading."""
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"heading not found: {heading}"
    rest = text[match.end() :]
    nxt = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: nxt.start()] if nxt else rest


def _log_sections() -> str:
    text = TRADING_LOG.read_text(encoding="utf-8")
    return "\n".join(_section(text, heading) for heading in SECTIONS)


def _forbidden_hits(text: str) -> list[str]:
    return [m.group(0) for p in FORBIDDEN_PATTERNS for m in p.finditer(text)]


def test_required_terms_are_present() -> None:
    corpus = PAGE.read_text(encoding="utf-8") + "\n" + _log_sections()
    missing = [t for t in REQUIRED_TERMS if t not in corpus]
    assert not missing, f"missing terms: {missing}"
    assert "BATTERY_OWNER_CLEAR_READINGS" in corpus
    assert "OWNER_RETURN_MAX_ATTEMPTS" in corpus


def test_no_forbidden_pattern_occurs() -> None:
    corpus = PAGE.read_text(encoding="utf-8") + "\n" + _log_sections()
    assert _forbidden_hits(corpus) == []


def test_a_forbidden_pattern_is_detected() -> None:
    sample = (
        "switch.garage_boiler 192.0.2.10 a@example.com 5 kWp " + _TOKEN_PREFIX + "x"
    )
    assert len(_forbidden_hits(sample)) == 5
    assert _forbidden_hits("sensor.alpha_ems_battery_owner switch.<name>") == []


def test_trading_log_keeps_stopped_unrendered() -> None:
    kinds = _section(
        TRADING_LOG.read_text(encoding="utf-8"), "The kinds, and which to render"
    )
    rows = {
        line.split("|")[1].strip(): line
        for line in kinds.splitlines()
        if line.startswith("| `")
    }
    stopped = rows["`stopped`"].rstrip()
    assert stopped.rstrip("|").rstrip().endswith("nothing")
    assert "interruption" in stopped and "owner_state" in stopped
    removed = rows["`removed`"]
    assert "interruption" in removed and "owner_state" in removed


def test_trading_log_maps_a_takeover_to_partial() -> None:
    outcome = _section(TRADING_LOG.read_text(encoding="utf-8"), "Outcome mapping")
    assert re.search(r"takeover.*`partial`", outcome)


def test_readme_links_the_page() -> None:
    assert "BATTERY_OWNER.md" in README.read_text(encoding="utf-8")


def test_relative_links_resolve() -> None:
    text = PAGE.read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text)
    assert links
    for link in links:
        if re.match(r"[a-z]+:", link):
            continue
        assert (PAGE.parent / link).resolve().exists(), link
