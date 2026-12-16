"""Repair fix flow of the supplier profile issue (synthetic registry only)."""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import repairs
from custom_components.alpha_ems_manager.config_flow import AlphaEmsOptionsFlow
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_registry,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import ISSUE_ID

BUNDLED = (
    Path(registry_notice.__file__).parent.parent
    / "ems"
    / "tariffs"
    / "data"
    / "registry.json"
)
TODAY = date(2027, 7, 1)


def _registry():
    """One profile from the bundled catalogue with every component unconfirmed."""
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    prof = copy.deepcopy(base)
    prof["valid_from"] = "2027-01-01"
    prof["valid_to"] = None
    if not any(c["kind"] == "purchase_markup" for c in prof["components"]):
        prof["components"].append(
            {
                "kind": "purchase_markup",
                "value": 0.0,
                "unit": "eur_per_kwh",
                "incl_vat": False,
                "condition": None,
                "confirmed": True,
            }
        )
    for comp in prof["components"]:
        comp["confirmed"] = False
        comp.pop("status", None)  # derived from ``confirmed`` again
    doc["profiles"] = [prof]
    return load_registry(doc)


@pytest.fixture
def registry():
    reg = _registry()
    now = datetime(2027, 7, 1, 12, tzinfo=UTC)
    with (
        patch.object(repairs, "async_load_registry", AsyncMock(return_value=reg)),
        patch(
            "custom_components.alpha_ems_manager.config_flow.async_load_registry",
            AsyncMock(return_value=reg),
        ),
        patch("homeassistant.util.dt.now", return_value=now),
    ):
        yield reg


def _entry(hass: HomeAssistant, reg) -> MockConfigEntry:
    prof = reg.profiles[0]
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        options={
            "supplier_id": prof.supplier_id,
            "contract_id": prof.contract_id,
            "other_option": 7,
        },
    )
    entry.add_to_hass(hass)
    return entry


def _flow(hass: HomeAssistant, entry_id: str | None):
    flow = repairs.ConfirmSupplierTermsRepairFlow(entry_id)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.issue_id = ISSUE_ID
    return flow


async def test_factory_routes_on_the_issue_id(hass: HomeAssistant) -> None:
    flow = await repairs.async_create_fix_flow(hass, ISSUE_ID, {"entry_id": "e1"})
    assert isinstance(flow, repairs.ConfirmSupplierTermsRepairFlow)
    tariffs = await repairs.async_create_fix_flow(
        hass, "tariffs_unconfirmed", {"entry_id": "e1"}
    )
    assert isinstance(tariffs, repairs.ConfirmSupplierTermsRepairFlow)
    with pytest.raises(ValueError, match="unknown repair issue"):
        await repairs.async_create_fix_flow(hass, "something_else", None)


async def test_form_shows_version_components_and_source(
    hass: HomeAssistant, registry
) -> None:
    entry = _entry(hass, registry)
    result = await _flow(hass, entry.entry_id).async_step_init()
    assert result["type"] is FlowResultType.FORM
    prof = registry.profiles[0]
    ph = result["description_placeholders"]
    assert ph["version"] == str(prof.version)
    assert ph["source_url"] == prof.source.url
    assert ph["source_date"]
    for comp in prof.components:
        assert comp.kind in ph["components"]
    assert "excl. VAT" in ph["components"] or "incl. VAT" in ph["components"]
    assert any(w in ph["components"] for w in ("compensation", "cost"))


async def test_form_carries_the_notice_texts_from_the_issue_data(
    hass: HomeAssistant, registry
) -> None:
    entry = _entry(hass, registry)
    data = {"entry_id": entry.entry_id, "reasons": "r1", "missing": "VAT"}
    flow = await repairs.async_create_fix_flow(hass, ISSUE_ID, data)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.issue_id = ISSUE_ID
    ph = (await flow.async_step_init())["description_placeholders"]
    assert ph["reasons"] == "r1" and ph["missing"] == "VAT"
    # a key the issue did not carry falls back to a dash, never a KeyError
    assert ph["compensation"] == "-"


async def test_confirm_equals_the_options_step_and_skips_conditions(
    hass: HomeAssistant, registry
) -> None:
    entry = _entry(hass, registry)
    prof = registry.profiles[0]
    result = await _flow(hass, entry.entry_id).async_step_confirm(
        {"confirm_profile": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    via_repair = dict(entry.options)

    options_flow = AlphaEmsOptionsFlow()
    options_flow.hass = hass
    options_flow.handler = entry.entry_id
    options_flow._pending_options = {
        "supplier_id": prof.supplier_id,
        "contract_id": prof.contract_id,
        "other_option": 7,
    }
    from custom_components.alpha_ems_manager.config_flow import _confirm_key
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        unconfirmed_kinds,
    )

    submit = {"confirm_profile": True}
    submit.update({_confirm_key(k): True for k in unconfirmed_kinds(prof)})
    created = await options_flow.async_step_supplier_terms(submit)
    # The options flow also records the origin of changed values (beta.65); the
    # repair only confirms the terms, so compare the options themselves.
    assert {k: v for k, v in created["data"].items() if k != "value_origin"} == {
        k: v for k, v in via_repair.items() if k != "value_origin"
    }

    terms = UserTerms.from_dict(via_repair["user_terms"], registry=registry)
    conf = terms.confirmation_for(profile_at(registry, "zonneplan", "dynamic", TODAY))
    assert conf is not None and conf.conditions == frozenset()
    assert via_repair["other_option"] == 7


async def test_abort_without_a_profile_or_entry(hass: HomeAssistant, registry) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={})
    entry.add_to_hass(hass)
    result = await _flow(hass, entry.entry_id).async_step_init()
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_profile"
    result = await _flow(hass, "missing").async_step_init()
    assert result["reason"] == "entry_not_found"
    assert entry.options == {}


async def test_unticked_box_changes_nothing(hass: HomeAssistant, registry) -> None:
    entry = _entry(hass, registry)
    before = dict(entry.options)
    result = await _flow(hass, entry.entry_id).async_step_confirm(
        {"confirm_profile": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert entry.options == before


def test_issue_is_fixable_with_the_entry_id() -> None:
    cfg = MagicMock(supplier_id="zonneplan", contract_id="dynamic", user_terms={})
    coord = MagicMock(config=cfg)
    coord.hass.data = {}
    coord.entry.entry_id = "e9"
    res = MagicMock(needs_confirmation=True, reasons=["x"], profile=None)
    with (
        patch.object(registry_notice, "resolve_supplier", return_value=res),
        patch.object(registry_notice, "_sync_invalid_issue"),
        patch.object(registry_notice.ir, "async_create_issue") as create,
    ):
        registry_notice.sync_registry_issue(coord)
    kwargs = create.call_args.kwargs
    assert kwargs["is_fixable"] is True
    assert kwargs["data"]["entry_id"] == "e9"
    assert {"reasons", "compensation", "costs", "conditional_bonus"} <= set(
        kwargs["data"]
    )
    assert kwargs["translation_key"] == "supplier_profile_unconfirmed"


def test_both_translation_keys_carry_the_same_fix_flow_placeholders() -> None:
    import re

    base = Path(registry_notice.__file__).parent.parent / "translations"
    for lang in ("en", "nl"):
        issues = json.loads((base / f"{lang}.json").read_text("utf-8"))["issues"]
        texts = []
        for key in ("supplier_profile", "supplier_profile_unconfirmed"):
            init = issues[key]["fix_flow"]["step"]["confirm"]
            texts.append(set(re.findall(r"\{(\w+)\}", init["description"])))
            assert {"no_profile", "entry_not_found"} <= set(
                issues[key]["fix_flow"]["abort"]
            )
        assert texts[0] == texts[1]
    en = json.loads((base / "en.json").read_text("utf-8"))["issues"]
    nl = json.loads((base / "nl.json").read_text("utf-8"))["issues"]
    assert re.findall(
        r"\{(\w+)\}",
        en["supplier_profile"]["fix_flow"]["step"]["confirm"]["description"],
    ) == re.findall(
        r"\{(\w+)\}",
        nl["supplier_profile"]["fix_flow"]["step"]["confirm"]["description"],
    )


async def _manager(hass: HomeAssistant, entry: MockConfigEntry):
    from homeassistant.components.repairs.issue_handler import RepairsFlowManager
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "repairs", {})
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="supplier_profile",
        data={"entry_id": entry.entry_id},
    )
    # Register this integration's repairs platform (as HA does on load).
    hass.data["repairs"]["platforms"] = {DOMAIN: repairs}
    return RepairsFlowManager(hass)


async def test_manager_start_shows_the_confirm_form_then_submit_confirms(
    hass: HomeAssistant, registry
) -> None:
    entry = _entry(hass, registry)
    manager = await _manager(hass, entry)
    result = await manager.async_init(DOMAIN, data={"issue_id": ISSUE_ID})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert "user_terms" not in entry.options
    done = await manager.async_configure(result["flow_id"], {"confirm_profile": True})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["user_terms"]


async def test_manager_unticked_box_aborts_and_changes_nothing(
    hass: HomeAssistant, registry
) -> None:
    entry = _entry(hass, registry)
    before = dict(entry.options)
    manager = await _manager(hass, entry)
    result = await manager.async_init(DOMAIN, data={"issue_id": ISSUE_ID})
    assert result["step_id"] == "confirm"
    bad = await manager.async_configure(result["flow_id"], {"confirm_profile": False})
    assert bad["type"] is FlowResultType.ABORT
    assert bad["reason"] == "not_confirmed"
    assert entry.options == before


async def test_init_ignores_its_user_input(hass: HomeAssistant, registry) -> None:
    entry = _entry(hass, registry)
    result = await _flow(hass, entry.entry_id).async_step_init({"issue_id": "x"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
