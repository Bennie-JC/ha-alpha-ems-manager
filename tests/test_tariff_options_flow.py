"""Tariff options on the supplier page: defaults, validation, no side effects."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    _tariff_rules_placeholders,
    _validate_supplier,
)
from custom_components.alpha_ems_manager.const import (
    CONF_CONTRACT_ID,
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_ENERGY_TAX_TABLE,
    CONF_EXPORT_FLOOR_EUR_KWH,
    CONF_EXPORT_TAX_REFUND_EUR_KWH,
    CONF_FEED_IN_FEE_EUR_KWH,
    CONF_SUPPLIER_ID,
    CONF_TARIFF_RULES_FROM,
    CONF_USER_TERMS,
    CONFIG_ENTRY_VERSION,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    options_from_mapping,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    next_profile_after,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms

from .tariff_clock import pinned_2026_clock  # noqa: F401

pytestmark = pytest.mark.usefixtures("pinned_2026_clock")

TARIFF_KEYS = {
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_EXPORT_TAX_REFUND_EUR_KWH,
    CONF_EXPORT_FLOOR_EUR_KWH,
    CONF_FEED_IN_FEE_EUR_KWH,
    CONF_ENERGY_TAX_TABLE,
}


async def open_economics(
    hass: HomeAssistant, entry_id: str, step: str = "supplier_advanced"
) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    if step in ("supplier_advanced", "advanced", "control"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def submit(
    hass: HomeAssistant, entry_id: str, *, step: str | None = None, **tariff: Any
) -> dict[str, Any]:
    """Submit the statutory page, or the supplier page when a supplier is given."""
    if step is None:
        picked = {CONF_SUPPLIER_ID, CONF_CONTRACT_ID} & set(tariff)
        step = "supplier" if picked else "supplier_advanced"
    form = await open_economics(hass, entry_id, step)
    return await hass.config_entries.options.async_configure(form["flow_id"], tariff)


async def test_form_shows_the_three_fields_with_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert not TARIFF_KEYS & set(setup_integration.options)
    form = await open_economics(hass, setup_integration.entry_id)
    assert form["type"] is FlowResultType.FORM
    schema = form["data_schema"].schema
    assert {str(k) for k in schema} >= TARIFF_KEYS
    defaults = {
        str(k): k.default()
        for k in schema
        if k.default is not vol.UNDEFINED and not str(k).startswith("clear_")
    }
    assert [str(k) for k in schema if not str(k).startswith("clear_")] == [
        CONF_ENERGY_TAX_EUR_KWH,
        CONF_EXPORT_TAX_REFUND_EUR_KWH,
        CONF_EXPORT_FLOOR_EUR_KWH,
        CONF_FEED_IN_FEE_EUR_KWH,
        CONF_ENERGY_TAX_TABLE,
        "tax_reduction_eur_year",
        "tax_reduction_from",
        "registry_remote_update",
    ]
    assert {str(k) for k in schema if str(k).startswith("clear_")} == {
        f"clear_{key}"
        for key in (
            CONF_ENERGY_TAX_EUR_KWH,
            CONF_EXPORT_TAX_REFUND_EUR_KWH,
            CONF_FEED_IN_FEE_EUR_KWH,
            CONF_EXPORT_FLOOR_EUR_KWH,
        )
    }
    assert CONF_TARIFF_RULES_FROM not in {str(k) for k in schema}
    assert CONF_ENERGY_TAX_EUR_KWH not in defaults
    tax_key = next(k for k in schema if str(k) == CONF_ENERGY_TAX_EUR_KWH)
    assert tax_key.default is vol.UNDEFINED
    assert tax_key.description is None or not tax_key.description.get("suggested_value")
    for key in (CONF_EXPORT_TAX_REFUND_EUR_KWH, CONF_FEED_IN_FEE_EUR_KWH):
        assert key not in defaults
    assert defaults[CONF_ENERGY_TAX_TABLE] == ""
    floor_key = next(k for k in schema if str(k) == CONF_EXPORT_FLOOR_EUR_KWH)
    assert floor_key.default is vol.UNDEFINED


async def test_saving_untouched_stores_the_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = setup_integration.options
    assert options[CONF_TARIFF_RULES_FROM] == ""
    assert CONF_ENERGY_TAX_EUR_KWH not in options
    assert CONF_EXPORT_TAX_REFUND_EUR_KWH not in options
    assert CONF_FEED_IN_FEE_EUR_KWH not in options
    assert CONF_ENERGY_TAX_TABLE not in options
    assert CONF_EXPORT_FLOOR_EUR_KWH not in options
    assert setup_integration.version == CONFIG_ENTRY_VERSION


@pytest.mark.parametrize(
    "key",
    [
        CONF_ENERGY_TAX_EUR_KWH,
        CONF_EXPORT_TAX_REFUND_EUR_KWH,
        CONF_FEED_IN_FEE_EUR_KWH,
    ],
)
async def test_clearing_an_automatic_field_removes_the_stored_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    await submit(hass, setup_integration.entry_id, **{key: 0.05})
    assert setup_integration.options[key] == 0.05
    result = await submit(hass, setup_integration.entry_id, **{f"clear_{key}": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert key not in setup_integration.options


async def test_legacy_stored_values_are_shown_on_the_advanced_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    legacy = {
        CONF_ENERGY_TAX_EUR_KWH: 0.11,
        CONF_EXPORT_TAX_REFUND_EUR_KWH: 0.02,
        CONF_EXPORT_FLOOR_EUR_KWH: 0.01,
        CONF_FEED_IN_FEE_EUR_KWH: 0.03,
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **legacy}
    )
    form = await open_economics(hass, setup_integration.entry_id)
    suggested = {
        str(k): (k.description or {}).get("suggested_value")
        for k in form["data_schema"].schema
    }
    assert {k: suggested[k] for k in legacy} == legacy


async def test_valid_values_are_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass,
        setup_integration.entry_id,
        energy_tax_eur_kwh=0.1228,
        export_tax_refund_eur_kwh=0.05,
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_ENERGY_TAX_EUR_KWH] == 0.1228


async def test_empty_energy_tax_resolves_to_the_statutory_rate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ENERGY_TAX_EUR_KWH not in setup_integration.options
    opts = options_from_mapping(setup_integration.options)
    assert tax_at(opts, date(2026, 6, 1)) == pytest.approx(0.09161)


async def test_clearing_the_energy_tax_drops_the_stored_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_ENERGY_TAX_EUR_KWH: 0.05},
    )
    form = await open_economics(hass, setup_integration.entry_id)
    key = next(
        k for k in form["data_schema"].schema if str(k) == CONF_ENERGY_TAX_EUR_KWH
    )
    assert key.description["suggested_value"] == 0.05
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {f"clear_{CONF_ENERGY_TAX_EUR_KWH}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ENERGY_TAX_EUR_KWH not in setup_integration.options
    opts = options_from_mapping(setup_integration.options)
    assert tax_at(opts, date(2026, 6, 1)) == pytest.approx(0.09161)


TABLE = '[["2026-01-01", 0.0916], ["2027-01-01", 0.0880]]'


async def test_valid_table_is_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{CONF_ENERGY_TAX_TABLE: TABLE},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_ENERGY_TAX_TABLE] == TABLE


@pytest.mark.parametrize(
    "bad",
    ["not json", '[["2027-01-01", 1], ["2026-01-01", 1]]', '[["2027-01-01", -1]]'],
)
async def test_invalid_table_is_rejected(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    bad: str,
) -> None:
    before = dict(setup_integration.options)
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{CONF_ENERGY_TAX_TABLE: bad},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_tax_table"
    assert dict(setup_integration.options) == before


async def test_date_is_not_accepted_as_form_input(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    with pytest.raises(vol.Invalid):
        await submit(hass, setup_integration.entry_id, tariff_rules_from="2027-01-01")


@pytest.mark.parametrize("stored", ["2027-01-01", "2026-06-01"])
async def test_saving_keeps_a_stored_override_date(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: str
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_TARIFF_RULES_FROM: stored},
    )
    result = await submit(hass, setup_integration.entry_id, energy_tax_eur_kwh=0.1)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_TARIFF_RULES_FROM] == stored


async def test_form_describes_automatic_rules(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    form = await open_economics(hass, setup_integration.entry_id)
    ph = form["description_placeholders"]
    assert ph["rules_from"] == "2027-01-01"
    assert ph["rules_source"] == "automatic"
    assert ph["rules_unconfirmed"]


async def test_form_describes_a_stored_override(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_TARIFF_RULES_FROM: "2026-06-01"},
    )
    form = await open_economics(hass, setup_integration.entry_id)
    ph = form["description_placeholders"]
    assert ph["rules_from"] == "2026-06-01"
    assert ph["rules_source"].startswith("override")


def test_placeholders_survive_a_malformed_stored_date() -> None:
    ph = _tariff_rules_placeholders(
        {CONF_TARIFF_RULES_FROM: "garbage"}, date(2026, 12, 13), "nl"
    )
    assert ph["rules_from"] == "garbage"
    assert ph["rules_source"].startswith("overschrijving")


@pytest.mark.parametrize(
    "field", [CONF_ENERGY_TAX_EUR_KWH, CONF_EXPORT_TAX_REFUND_EUR_KWH]
)
async def test_negative_tax_is_rejected(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    field: str,
) -> None:
    before = dict(setup_integration.options)
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{field: -0.01},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_tax"
    assert dict(setup_integration.options) == before


async def test_floor_and_fee_are_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{CONF_EXPORT_FLOOR_EUR_KWH: 0.02, CONF_FEED_IN_FEE_EUR_KWH: 0.01},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EXPORT_FLOOR_EUR_KWH] == 0.02
    assert setup_integration.options[CONF_FEED_IN_FEE_EUR_KWH] == 0.01


@pytest.mark.parametrize("field", [CONF_EXPORT_FLOOR_EUR_KWH, CONF_FEED_IN_FEE_EUR_KWH])
async def test_negative_floor_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry, field: str
) -> None:
    before = dict(setup_integration.options)
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{field: -0.1},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_tax"
    assert dict(setup_integration.options) == before


async def test_cleared_floor_is_stored_as_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await submit(
        hass,
        setup_integration.entry_id,
        **{CONF_EXPORT_FLOOR_EUR_KWH: 0.02},
    )
    assert setup_integration.options[CONF_EXPORT_FLOOR_EUR_KWH] == 0.02
    result = await submit(
        hass, setup_integration.entry_id, **{f"clear_{CONF_EXPORT_FLOOR_EUR_KWH}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EXPORT_FLOOR_EUR_KWH] == ""


async def test_no_supplier_stores_nothing_and_skips_the_terms_step(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            k: v
            for k, v in setup_integration.options.items()
            if k not in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID, CONF_USER_TERMS)
        },
    )
    result = await submit(hass, setup_integration.entry_id, step="supplier")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID, CONF_USER_TERMS):
        assert key not in setup_integration.options


async def test_half_chosen_or_unknown_supplier_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    # The 2.3 -> 2.4 migration maps the fixture's FQP entry onto a supplier, so
    # the choice stored before the flow is the baseline, not an empty one.
    before = dict(setup_integration.options)
    half = await submit(hass, setup_integration.entry_id, supplier_id="zonneplan")
    assert half["type"] is FlowResultType.FORM
    assert half["errors"] == {"base": "supplier_incomplete"}
    assert dict(setup_integration.options) == before


def test_unknown_pair_is_rejected_by_the_validator() -> None:
    registry = load_bundled()
    today = date(2027, 6, 1)
    bad = {CONF_SUPPLIER_ID: "zonneplan", CONF_CONTRACT_ID: "no-such-contract"}
    assert _validate_supplier(registry, bad, today) == {"base": "supplier_unknown"}
    assert _validate_supplier(registry, {}, today) == {}
    good = {CONF_SUPPLIER_ID: "zonneplan", CONF_CONTRACT_ID: "dynamic"}
    assert _validate_supplier(registry, good, today) == {}


async def finish_next(hass: HomeAssistant, result: dict[str, Any]) -> dict[str, Any]:
    """Pass the upcoming-profile step untouched so the options get saved."""
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "supplier_terms_next"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm_profile": False}
    )


async def test_supplier_shows_components_and_stores_confirmation_and_correction(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    assert step["type"] is FlowResultType.FORM
    assert step["step_id"] == "supplier_terms"
    shown = step["description_placeholders"]["components_summary"]
    assert "UNCONFIRMED" not in shown.upper()
    assert "please confirm" in shown
    # Nothing is stored before the terms step is submitted.
    assert dict(setup_integration.options) == before
    result = await hass.config_entries.options.async_configure(
        step["flow_id"],
        {"confirm_profile": True, "override_purchase_markup": 0.01},
    )
    result = await finish_next(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = setup_integration.options
    assert options[CONF_SUPPLIER_ID] == "frank-energie"
    assert options[CONF_CONTRACT_ID] == "dynamic"
    terms = UserTerms.from_dict(options[CONF_USER_TERMS])
    assert dict(terms.profile_overrides[0].values) == {"purchase_markup": 0.01}
    assert len(terms.confirmations) == 1
    assert terms.confirmations[0].version == 1


async def test_clearing_the_supplier_drops_stored_terms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="zonneplan",
        contract_id="dynamic",
    )
    nxt = await hass.config_entries.options.async_configure(
        step["flow_id"], {"confirm_profile": False}
    )
    await finish_next(hass, nxt)
    assert setup_integration.options[CONF_USER_TERMS]["confirmations"] == []
    result = await submit(
        hass,
        setup_integration.entry_id,
        step="supplier",
        **{f"clear_{CONF_SUPPLIER_ID}": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID, CONF_USER_TERMS):
        assert key not in setup_integration.options


def test_config_flow_never_loads_the_bundled_registry_directly():
    """Every registry read in the flow goes through the override-aware helper."""
    import ast
    from pathlib import Path

    import custom_components.alpha_ems_manager.config_flow as cf

    source = Path(cf.__file__).read_text(encoding="utf-8")
    assert "load_bundled" not in source
    # The call sites are pinned by (class, step) rather than a bare count. All of
    # them use the override-aware helper; the wizard confirmation step (#1517)
    # is the third one and is not a direct bundled-registry load.
    sites = []
    for cls in ast.walk(ast.parse(source)):
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and ast.unparse(node) == "async_load_registry(self.hass)"
                ):
                    sites.append((cls.name, fn.name))
    assert sorted(sites) == [
        ("AlphaEmsConfigFlow", "async_step_supplier_terms"),
        ("AlphaEmsOptionsFlow", "_supplier_terms_form"),
        ("AlphaEmsOptionsFlow", "async_step_supplier"),
    ]


async def test_tax_reduction_is_stored_stripped(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass,
        setup_integration.entry_id,
        tax_reduction_eur_year=" 123.45 ",
        tax_reduction_from=" 2027-07-01 ",
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["tax_reduction_eur_year"] == "123.45"
    assert setup_integration.options["tax_reduction_from"] == "2027-07-01"


async def test_tax_reduction_empty_is_stored_as_empty_string(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["tax_reduction_eur_year"] == ""
    assert setup_integration.options["tax_reduction_from"] == ""


async def test_tax_reduction_date_without_amount_is_accepted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass, setup_integration.entry_id, tax_reduction_from="2027-01-01"
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["tax_reduction_eur_year"] == ""


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        (
            {"tax_reduction_eur_year": "-1", "tax_reduction_from": "2027-01-01"},
            "invalid_tax_reduction",
        ),
        (
            {"tax_reduction_eur_year": "abc", "tax_reduction_from": "2027-01-01"},
            "invalid_tax_reduction",
        ),
        (
            {"tax_reduction_eur_year": "nan", "tax_reduction_from": "2027-01-01"},
            "invalid_tax_reduction",
        ),
        ({"tax_reduction_eur_year": "10"}, "tax_reduction_date_required"),
        (
            {"tax_reduction_eur_year": "10", "tax_reduction_from": "2027-13-01"},
            "invalid_date",
        ),
        ({"tax_reduction_from": "soon"}, "invalid_date"),
    ],
)
async def test_invalid_tax_reduction_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry, fields, error
) -> None:
    before = dict(setup_integration.options)
    result = await submit(hass, setup_integration.entry_id, **fields)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == error
    assert dict(setup_integration.options) == before


async def test_terms_form_lists_open_components_and_stores_confirmation(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    keys = [str(k) for k in step["data_schema"].schema]
    assert "confirm_purchase_markup" in keys
    assert "confirm_feed_in_markup" in keys
    assert "confirm_feed_in_fee_per_kwh" not in keys  # not in the 2026 profile
    assert "purchase_markup" in step["description_placeholders"]["open"]
    result = await hass.config_entries.options.async_configure(
        step["flow_id"],
        {
            "confirm_profile": True,
            "confirm_purchase_markup": True,
            "override_feed_in_markup": 0.01,
        },
    )
    result = await finish_next(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    assert terms.confirmations[0].components == frozenset({"purchase_markup"})
    assert dict(terms.profile_overrides[0].values) == {"feed_in_markup": 0.01}


async def test_terms_form_shows_nothing_open_once_settled(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    first = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    nxt = await hass.config_entries.options.async_configure(
        first["flow_id"],
        {
            "confirm_profile": True,
            "confirm_purchase_markup": True,
            "confirm_feed_in_markup": True,
            "confirm_fixed_monthly": True,
            "confirm_feed_in_bonus": True,
            "confirmed_conditions": ["frank_panel_control_daytime"],
        },
    )
    await finish_next(hass, nxt)
    again = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    assert again["description_placeholders"]["open"] == "-"


async def test_next_profile_step_stores_overrides_and_vat_basis_separately(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    nxt = await hass.config_entries.options.async_configure(
        step["flow_id"],
        {
            "confirm_profile": True,
            "override_purchase_markup": 0.01,
            "override_purchase_markup_incl_vat": True,
        },
    )
    assert nxt["step_id"] == "supplier_terms_next"
    _assert_serialisable(nxt)
    keys = [str(k) for k in nxt["data_schema"].schema]
    assert "override_purchase_markup_incl_vat" in keys
    assert "override_fixed_monthly_incl_vat" in keys
    result = await hass.config_entries.options.async_configure(
        nxt["flow_id"],
        {
            "confirm_profile": True,
            "override_purchase_markup": 0.02,
            "override_purchase_markup_incl_vat": False,
            "override_fixed_monthly": 5.0,
            "override_fixed_monthly_incl_vat": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    first, second = terms.profile_overrides
    assert first.valid_from == date(2026, 1, 1)
    assert dict(first.values) == {"purchase_markup": 0.01}
    assert dict(first.incl_vat) == {"purchase_markup": True}
    assert second.valid_from == date(2027, 1, 1)
    assert dict(second.values) == {"fixed_monthly": 5.0, "purchase_markup": 0.02}
    assert dict(second.incl_vat) == {
        "fixed_monthly": True,
        "purchase_markup": False,
    }
    assert [c.valid_from for c in terms.confirmations] == [
        date(2026, 1, 1),
        date(2027, 1, 1),
    ]


async def test_next_profile_step_is_skipped_without_an_upcoming_profile(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    import custom_components.alpha_ems_manager.config_flow as cf

    monkeypatch.setattr(cf, "next_profile_after", lambda *a, **k: None)
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    result = await hass.config_entries.options.async_configure(
        step["flow_id"], {"confirm_profile": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    assert len(terms.confirmations) == 1


def _assert_serialisable(result: dict[str, Any]) -> None:
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )


async def test_next_profile_confirmation_settles_the_2027_unconfirmed_kind(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        unconfirmed_kinds,
    )

    registry = load_bundled()
    profile_2027 = next(
        p
        for p in registry.profiles
        if p.supplier_id == "frank-energie" and p.valid_from == date(2027, 1, 1)
    )
    # fixed_monthly was confirmed by #3397; since #4698/#4700 only the unconfirmed,
    # non-blocking feed-in bonus is left
    assert unconfirmed_kinds(profile_2027) == ("feed_in_bonus",)
    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    nxt = await hass.config_entries.options.async_configure(
        step["flow_id"], {"confirm_profile": False}
    )
    result = await hass.config_entries.options.async_configure(
        nxt["flow_id"],
        {
            "confirm_profile": True,
            "override_purchase_markup": 0.02,
            "override_fixed_monthly": 4.0,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    from custom_components.alpha_ems_manager.ems.tariffs.terms import resolve

    res = resolve(registry, terms, "frank-energie", "dynamic", date(2027, 1, 1))
    assert res.profile.version == profile_2027.version
    assert "fixed_monthly" not in unconfirmed_kinds(res.profile)


@pytest.mark.parametrize("step_id", ["supplier_terms", "supplier_terms_next"])
async def test_vat_choice_is_shown_stored_and_reloaded_as_default(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str
) -> None:
    async def open_terms() -> dict[str, Any]:
        form = await submit(
            hass,
            setup_integration.entry_id,
            supplier_id="frank-energie",
            contract_id="dynamic",
        )
        if step_id == "supplier_terms_next":
            form = await hass.config_entries.options.async_configure(
                form["flow_id"], {"confirm_profile": False}
            )
        assert form["step_id"] == step_id
        _assert_serialisable(form)
        return form

    def defaults(form: dict[str, Any]) -> dict[str, Any]:
        return {
            str(k): k.default()
            for k in form["data_schema"].schema
            if str(k).endswith("_incl_vat")
        }

    form = await open_terms()
    shown = defaults(form)
    assert set(shown) == {
        "override_purchase_markup_incl_vat",
        "override_fixed_monthly_incl_vat",
    }
    flipped = {k: not v for k, v in shown.items()}
    user_input = {"confirm_profile": False, **flipped}
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input
    )
    if step_id == "supplier_terms":
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm_profile": False}
        )
    # The flags are only stored together with a value; supply one and repeat.
    assert result["type"] is FlowResultType.CREATE_ENTRY
    form = await open_terms()
    user_input = {
        "confirm_profile": False,
        "override_purchase_markup": 0.02,
        "override_fixed_monthly": 4.0,
        **flipped,
    }
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input
    )
    if step_id == "supplier_terms":
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm_profile": False}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    form = await open_terms()
    assert defaults(form) == flipped


async def test_on_a_2027_date_there_is_no_next_profile_step_and_nothing_is_open(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    freezer,
    no_real_clock_quarter_tick,
) -> None:
    """Year boundary: the 2027 profile is current and no profile follows it.

    The flow shows the current profile only, saves right after it without the
    upcoming-profile step, and once confirmed lists nothing open. A second pass
    with nothing submitted keeps the confirmation (no downgrade, D-0436).
    """
    freezer.move_to("2027-06-15 12:00:00+00:00")
    registry = load_bundled()
    today = date(2027, 6, 15)
    current = profile_at(registry, "frank-energie", "dynamic", today)
    assert current is not None
    assert current.valid_from == date(2027, 1, 1)
    assert next_profile_after(registry, "frank-energie", "dynamic", today) is None

    step = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    assert step["type"] is FlowResultType.FORM
    assert step["step_id"] == "supplier_terms"
    result = await hass.config_entries.options.async_configure(
        step["flow_id"],
        {
            "confirm_profile": True,
            "confirm_feed_in_bonus": True,
            "confirmed_conditions": ["frank_panel_control_daytime"],
        },
    )
    # The upcoming-profile step is skipped: the flow saves straight away.
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    assert [c.valid_from for c in terms.confirmations] == [current.valid_from]

    again = await submit(
        hass,
        setup_integration.entry_id,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    assert again["step_id"] == "supplier_terms"
    assert again["description_placeholders"]["open"] == "-"
    saved = await hass.config_entries.options.async_configure(again["flow_id"], {})
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    kept = UserTerms.from_dict(setup_integration.options[CONF_USER_TERMS])
    assert [c.valid_from for c in kept.confirmations] == [current.valid_from]
    assert kept.confirmations == terms.confirmations
