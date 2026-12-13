"""Every config and options step is complete and identical in en and nl."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "translations"
)
LANGUAGES = ("en", "nl")
FLOWS = ("config", "options")


def _load(lang: str) -> dict:
    return json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))


def completeness_problems(catalogs: dict[str, dict]) -> list[str]:
    """Return every missing, empty or language-mismatched step key."""
    problems: list[str] = []
    for flow in FLOWS:
        steps = {lang: catalogs[lang][flow]["step"] for lang in catalogs}
        ids = set().union(*(set(s) for s in steps.values()))
        for step_id in sorted(ids):
            for lang, step in steps.items():
                if step_id not in step:
                    problems.append(f"{lang}:{flow}.{step_id} missing")
                    continue
                body = step[step_id]
                menu = "menu_options" in body
                required = ["title", "description"] + (["menu_options"] if menu else [])
                for key in required:
                    if not body.get(key):
                        problems.append(f"{lang}:{flow}.{step_id}.{key} empty")
                for group in ("data", "data_description"):
                    for k, text in body.get(group, {}).items():
                        if not isinstance(text, str) or not text.strip():
                            problems.append(
                                f"{lang}:{flow}.{step_id}.{group}.{k} empty"
                            )
            present = [s[step_id] for s in steps.values() if step_id in s]
            for key in ("data", "data_description", "menu_options"):
                sets = {frozenset(b.get(key, {})) for b in present}
                if len(sets) > 1:
                    problems.append(
                        f"{flow}.{step_id}.{key} keys differ between languages"
                    )
    return problems


def test_all_steps_are_complete_in_both_languages() -> None:
    assert completeness_problems({lang: _load(lang) for lang in LANGUAGES}) == []


def test_new_wizard_steps_exist() -> None:
    steps = _load("en")["config"]["step"]
    assert {"welcome", "detected", "missing", "summary", "identity"} <= set(steps)


@pytest.mark.parametrize("mutation", ["missing_step", "empty_text", "missing_key"])
def test_the_check_fails_on_a_gap(mutation: str) -> None:
    catalogs = {lang: _load(lang) for lang in LANGUAGES}
    nl = catalogs["nl"]["config"]["step"]
    if mutation == "missing_step":
        del nl["welcome"]
    elif mutation == "empty_text":
        nl["welcome"]["title"] = " "
        nl["welcome"]["title"] = ""
    else:
        del nl["identity"]["data"]["name"]
    assert completeness_problems(catalogs)
