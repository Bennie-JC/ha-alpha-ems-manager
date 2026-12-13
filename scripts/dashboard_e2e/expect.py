"""What each seeded scenario must show in the browser (pure, no browser needed).

Strings come from the integration's own title tables and translation files, so a
wording change follows automatically instead of drifting from a copied literal.
"""

from __future__ import annotations

import importlib.util
import json
import re
from typing import Any

from scripts.dashboard_e2e import seed

SCENARIOS = ("blocked", "confirmed")
BLOCKED_STATE = "blocked_unconfirmed_tariffs"
#: The decision card renders the benefit as ``12.34 EUR`` (generator template).
BENEFIT_PATTERN = r"-?\d+\.\d{2}\s*EUR"

_TITLES_FILE = seed.INTEGRATION_SOURCE / "dashboard" / "titles.py"
_TRANSLATIONS = seed.INTEGRATION_SOURCE / "translations"


def _load_titles() -> dict[str, dict[str, str]]:
    """Load ``titles.py`` by path: importing the package would need Home Assistant."""
    spec = importlib.util.spec_from_file_location("e2e_dashboard_titles", _TITLES_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.TITLES


def _find_state_text(node: Any, key: str) -> str | None:
    if isinstance(node, dict):
        if isinstance(node.get(key), str):
            return node[key]
        for value in node.values():
            found = _find_state_text(value, key)
            if found is not None:
                return found
    return None


def state_problems(scenario: str, states: list[dict]) -> list[str]:
    """Check the raw state ``blocked_unconfirmed_tariffs`` in HA's state machine.

    The dashboard never prints that state: it only shows the notice card when a
    sensor holds it. So the state is read from the API, and the notice in the DOM
    proves the card condition on it fired.
    """
    held = any(item.get("state") == BLOCKED_STATE for item in states)
    if scenario == "blocked" and not held:
        return [f"missing state: {BLOCKED_STATE}"]
    if scenario != "blocked" and held:
        return [f"unexpected state: {BLOCKED_STATE}"]
    return []


def state_text(language: str) -> str:
    """The translated display text of the blocked decision reason state."""
    data = json.loads((_TRANSLATIONS / f"{language}.json").read_text())
    text = _find_state_text(data.get("entity", {}), BLOCKED_STATE)
    if text is None:
        raise ValueError(f"no {BLOCKED_STATE} state text in {language}.json")
    return text


def normalize(text: str) -> str:
    """Collapse whitespace, so a rendered paragraph matches its source sentence."""
    return re.sub(r"\s+", " ", text).strip()


def _plain(text: str) -> str:
    """Markdown source to the text the browser shows (bold markers removed)."""
    return normalize(text.replace("**", ""))


def expectations(scenario: str, language: str) -> dict[str, list[tuple[str, ...]]]:
    """``present`` (each tuple: regexes, any one must match) and ``absent`` regexes."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    titles = _load_titles()[language]
    if scenario == "blocked":
        notice = _plain(titles["plan_blocked_warning"]).split(". ")[0]
        return {
            "present": [
                (re.escape(titles["card_plan_blocked"]),),
                (re.escape(notice),),
            ],
            "absent": [],
        }
    return {
        "present": [
            (re.escape(titles["card_plan_decision"]),),
            (re.escape(titles["plan_label_benefit"]) + r".{0,20}?" + BENEFIT_PATTERN,),
        ],
        "absent": [re.escape(titles["card_plan_blocked"])],
    }


def missing(
    scenario: str,
    language: str,
    page_text: str,
    states: list[dict] | None = None,
) -> list[str]:
    """Readable list of failed expectations against the text of the pages."""
    text = normalize(page_text)
    wanted = expectations(scenario, language)
    problems = [
        "missing: " + " | ".join(alts)
        for alts in wanted["present"]
        if not any(re.search(p, text, re.I | re.S) for p in alts)
    ]
    problems += [
        f"unexpected: {p}" for p in wanted["absent"] if re.search(p, text, re.I)
    ]
    if states is not None:
        problems += state_problems(scenario, states)
    return problems
