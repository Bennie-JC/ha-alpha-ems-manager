"""What each seeded scenario must show in the browser (pure, no browser needed).

Strings come from the integration's own title tables and translation files, so a
wording change follows automatically instead of drifting from a copied literal.
"""

from __future__ import annotations

import importlib.util
import re

from scripts.dashboard_e2e import seed

SCENARIOS = ("blocked", "confirmed")
BLOCKED_STATE = "blocked_unconfirmed_tariffs"
#: The decision card renders the benefit as ``12.34 EUR`` (generator template).
BENEFIT_PATTERN = r"-?\d+\.\d{2}\s*EUR"

_TITLES_FILE = seed.INTEGRATION_SOURCE / "dashboard" / "titles.py"


def _load_titles() -> dict[str, dict[str, str]]:
    """Load ``titles.py`` by path: importing the package would need Home Assistant."""
    spec = importlib.util.spec_from_file_location("e2e_dashboard_titles", _TITLES_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.TITLES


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


def view_title(key: str, language: str) -> str:
    """A dashboard title from the integration's own table."""
    return _load_titles()[language][key]


def explanation_entity(states: list[dict]) -> dict | None:
    """The decision explanation sensor (the one carrying ``benefit_eur``)."""
    for item in states:
        if str(item.get("entity_id", "")).startswith("sensor.") and (
            "benefit_eur" in (item.get("attributes") or {})
        ):
            return item
    return None


def benefit_eur(states: list[dict]) -> float | None:
    """The explanation's euro benefit when it is a number, else ``None``."""
    entity = explanation_entity(states)
    value = None if entity is None else entity["attributes"].get("benefit_eur")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def plan_reached(scenario: str, states: list[dict]) -> bool:
    """Whether HA reached the state the scenario asserts on.

    ``blocked``: a sensor holds ``blocked_unconfirmed_tariffs`` (the live selector
    chose the LP and refused it on unconfirmed tariffs). ``confirmed``: the
    explanation carries a numeric euro benefit.
    """
    if scenario == "blocked":
        return not state_problems(scenario, states)
    if scenario == "confirmed":
        return benefit_eur(states) is not None and not state_problems(scenario, states)
    raise ValueError(f"unknown scenario {scenario!r}")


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
