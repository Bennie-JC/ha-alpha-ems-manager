"""``tariffs_unconfirmed`` repair issue: raised once, cleared on confirmation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_runtime import tariff_notice
from custom_components.alpha_ems_manager.ems_runtime.tariff_notice import (
    ISSUE_ID,
    missing_items,
    sync_tariff_issue,
)

TRANSLATIONS = Path(tariff_notice.__file__).parents[1] / "translations"
UNCONFIRMED = TariffAssessment(
    False, ("missing_energy_tax", "unconfirmed_supplier_profile:fixed_fee")
)


@pytest.fixture
def spies():
    with (
        patch.object(tariff_notice.ir, "async_create_issue") as create,
        patch.object(tariff_notice.ir, "async_delete_issue") as delete,
    ):
        yield create, delete


def _coord(language="en"):
    return SimpleNamespace(
        hass=MagicMock(data={}, config=SimpleNamespace(language=language))
    )


def test_raised_once_and_not_on_every_cycle(spies):
    create, delete = spies
    coord = _coord()
    for _ in range(3):
        sync_tariff_issue(coord, UNCONFIRMED)
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, ISSUE_ID)
    assert kwargs["translation_key"] == ISSUE_ID and kwargs["is_fixable"] is False
    delete.assert_not_called()


def test_cleared_when_confirmed_and_not_deleted_twice(spies):
    create, delete = spies
    coord = _coord()
    sync_tariff_issue(coord, UNCONFIRMED)
    sync_tariff_issue(coord, TariffAssessment(True))
    sync_tariff_issue(coord, TariffAssessment(True))
    assert create.call_count == 1 and delete.call_count == 1


def test_changed_missing_items_update_the_issue(spies):
    create, _ = spies
    coord = _coord()
    sync_tariff_issue(coord, UNCONFIRMED)
    sync_tariff_issue(coord, TariffAssessment(False, ("missing_vat",)))
    assert create.call_count == 2


def test_no_assessment_counts_as_unconfirmed(spies):
    create, _ = spies
    sync_tariff_issue(_coord(), None)
    assert create.call_count == 1


def test_a_coordinator_without_hass_is_a_noop(spies):
    create, delete = spies
    sync_tariff_issue(SimpleNamespace(), UNCONFIRMED)
    create.assert_not_called()
    delete.assert_not_called()


@pytest.mark.parametrize("language", ["en", "nl"])
def test_missing_items_are_named_without_amounts(spies, language):
    create, _ = spies
    sync_tariff_issue(_coord(language), UNCONFIRMED)
    text = create.call_args.kwargs["translation_placeholders"]["missing"]
    assert not re.search(r"\d", text)
    assert text.count(",") == 1
    assert text == missing_items(UNCONFIRMED.reasons, language)


def test_names_differ_per_language():
    assert missing_items(("missing_vat",), "nl") == "btw"
    assert missing_items(("missing_vat",), "en") == "VAT"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_translations_exist_with_the_placeholder(lang):
    doc = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    issue = doc["issues"][ISSUE_ID]
    assert issue["title"] and "{missing}" in issue["description"]
    assert not re.search(r"\d", issue["description"].replace("{missing}", ""))
    assert doc["entity"]["sensor"]["ng_decision_reason"]["state"][
        "blocked_unconfirmed_tariffs"
    ]
