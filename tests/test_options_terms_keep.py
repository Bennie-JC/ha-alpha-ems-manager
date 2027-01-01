"""Supplier terms steps and the SAFE steps keep stored values when input is absent.

An override, its VAT flag and the confirmation missing from the submitted input
keep their stored state; ``clear_override_<kind>`` removes exactly one override.
Synthetic values only.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_CONTRACT_ID,
    CONF_SUPPLIER_ID,
    CONF_USER_TERMS,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Profile,
    load_bundled,
    next_profile_after,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    UserTerms,
    catalogue_confirms_profile,
    unconfirmed_kinds,
)

from .tariff_clock import pinned_2026_clock  # noqa: F401
from .test_tariff_options_flow import open_economics

pytestmark = pytest.mark.usefixtures("pinned_2026_clock")

SUPPLIER = "frank-energie"
CONTRACT = "dynamic"
STORED = (("fixed_monthly", 4.0), ("purchase_markup", 0.02))
STORED_VAT = (("fixed_monthly", False), ("purchase_markup", True))


def _profile(step_id: str):
    registry = load_bundled()
    today = dt_util.now().date()
    find = next_profile_after if step_id == "supplier_terms_next" else profile_at
    profile = find(registry, SUPPLIER, CONTRACT, today)
    assert profile is not None
    return profile


def _store(
    hass: HomeAssistant, entry: MockConfigEntry, step_id: str, *, confirmed: bool
) -> None:
    profile = _profile(step_id)
    terms = UserTerms().with_overrides(profile, STORED, STORED_VAT)
    if confirmed:
        terms = terms.confirm_profile(profile, unconfirmed_kinds(profile), ())
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_SUPPLIER_ID: SUPPLIER,
            CONF_CONTRACT_ID: CONTRACT,
            CONF_USER_TERMS: terms.to_dict(),
        },
    )


async def _open_terms(
    hass: HomeAssistant, entry: MockConfigEntry, step_id: str
) -> dict[str, Any]:
    form = await open_economics(hass, entry.entry_id, "supplier")
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_SUPPLIER_ID: SUPPLIER, CONF_CONTRACT_ID: CONTRACT}
    )
    if step_id == "supplier_terms_next":
        form = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert form["step_id"] == step_id
    return form


async def _submit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    step_id: str,
    payload: dict[str, Any],
) -> tuple[UserTerms, Profile]:
    form = await _open_terms(hass, entry, step_id)
    result = await hass.config_entries.options.async_configure(form["flow_id"], payload)
    if step_id == "supplier_terms":
        # The upcoming profile follows; leave it untouched.
        assert result["step_id"] == "supplier_terms_next"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    profile = _profile(step_id)
    return UserTerms.from_dict(entry.options[CONF_USER_TERMS]), profile


STEPS = ["supplier_terms", "supplier_terms_next"]


@pytest.mark.parametrize("step_id", STEPS)
async def test_absent_override_keeps_the_other_stored_override_and_vat(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str
) -> None:
    _store(hass, setup_integration, step_id, confirmed=False)
    terms, profile = await _submit(
        hass, setup_integration, step_id, {"override_purchase_markup": 0.05}
    )
    assert dict(terms.overrides_for(profile)) == {
        "fixed_monthly": 4.0,
        "purchase_markup": 0.05,
    }
    assert dict(terms.incl_vat_for(profile)) == dict(STORED_VAT)


@pytest.mark.parametrize("step_id", STEPS)
async def test_empty_submission_keeps_everything(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str
) -> None:
    _store(hass, setup_integration, step_id, confirmed=True)
    terms, profile = await _submit(hass, setup_integration, step_id, {})
    assert terms.overrides_for(profile) == STORED
    assert terms.incl_vat_for(profile) == STORED_VAT
    assert terms.is_confirmed(profile)


async def test_options_flow_confirms_the_profile_and_stores_user_terms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The options flow is the confirmation route once the repair flow is gone."""
    assert CONF_USER_TERMS not in setup_integration.options
    terms, profile = await _submit(
        hass, setup_integration, "supplier_terms", {"confirm_profile": True}
    )
    assert CONF_USER_TERMS in setup_integration.options
    assert terms.is_confirmed(profile)


@pytest.mark.parametrize("kind", ["fixed_monthly", "purchase_markup"])
@pytest.mark.parametrize("step_id", STEPS)
async def test_clear_checkbox_removes_exactly_that_override(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str, kind: str
) -> None:
    _store(hass, setup_integration, step_id, confirmed=False)
    terms, profile = await _submit(
        hass, setup_integration, step_id, {f"clear_override_{kind}": True}
    )
    other = [(k, v) for k, v in STORED if k != kind]
    assert terms.overrides_for(profile) == tuple(other)
    assert terms.incl_vat_for(profile) == tuple(
        (k, v) for k, v in STORED_VAT if k != kind
    )


@pytest.mark.parametrize("step_id", STEPS)
async def test_clear_checkbox_wins_over_a_submitted_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str
) -> None:
    _store(hass, setup_integration, step_id, confirmed=False)
    terms, profile = await _submit(
        hass,
        setup_integration,
        step_id,
        {"override_fixed_monthly": 9.0, "clear_override_fixed_monthly": True},
    )
    assert terms.overrides_for(profile) == (("purchase_markup", 0.02),)


@pytest.mark.parametrize("step_id", STEPS)
async def test_confirmation_survives_and_explicit_untick_removes_it(
    hass: HomeAssistant, setup_integration: MockConfigEntry, step_id: str
) -> None:
    _store(hass, setup_integration, step_id, confirmed=True)
    terms, profile = await _submit(
        hass, setup_integration, step_id, {"override_purchase_markup": 0.03}
    )
    assert terms.is_confirmed(profile)
    terms, profile = await _submit(
        hass, setup_integration, step_id, {"confirm_profile": False}
    )
    # The untick removes the user's confirmation. Since #3434 a profile whose
    # blocking kinds the catalogue confirms (the bundled next-year profile)
    # stays confirmed through the catalogue alone, so assert both sources.
    assert terms.confirmation_for(profile) is None
    assert terms.is_confirmed(profile) == catalogue_confirms_profile(profile)
    assert terms.overrides_for(profile) == (
        ("fixed_monthly", 4.0),
        ("purchase_markup", 0.03),
    )


async def test_redacted_and_absent_confirm_overwrite_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, "supplier_terms", confirmed=True)
    form = await _open_terms(hass, setup_integration, "supplier_terms")
    # The number selector rejects text, so drive the step handler directly.
    flow = hass.config_entries.options._progress[form["flow_id"]]
    await flow._supplier_terms_form(
        "supplier_terms", {"override_fixed_monthly": REDACTED}
    )
    terms = UserTerms.from_dict(flow._pending_options[CONF_USER_TERMS])
    profile = _profile("supplier_terms")
    assert terms.overrides_for(profile) == STORED
    assert terms.is_confirmed(profile)


# -- audited SAFE steps: stored values survive absent optional input ----------

_ENERGY_READ = "custom_components.alpha_ems_manager.config_flow.async_read_energy_prefs"
_STORED_EXTRA = {
    "emergency_critical_load_kw": 1.5,
    "synthetic_marker": "kept",
    "outage_protected_extra": ["garage"],
    "outage_phase_limit_kw": 4.4,
    "outage_voltage_threshold_v": 160,
}


async def _open(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> Any:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    if step == "energy":
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_preferences_absent_input_keeps_stored_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "synthetic_marker": "kept"},
    )
    before = dict(setup_integration.options)
    form = await _open(hass, setup_integration, "preferences")
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["synthetic_marker"] == "kept"
    for key, value in before.items():
        assert setup_integration.options[key] == value


async def test_energy_absent_input_keeps_roles_and_prefill_flag(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from unittest.mock import patch

    from .test_energy_options import PROPOSAL, open_energy

    roles = {"sensor.a_kwh": "airco", "sensor.c_kwh": "ev"}
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "device_roles": roles,
            "energy_prefill_sources": True,
            "synthetic_marker": "kept",
        },
    )
    form = await open_energy(hass, setup_integration, PROPOSAL)
    with patch(_ENERGY_READ, return_value=PROPOSAL):
        result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts["device_roles"]["sensor.a_kwh"] == "airco"
    assert opts["device_roles"]["sensor.c_kwh"] == "ev"
    assert opts["energy_prefill_sources"] is True
    assert opts["synthetic_marker"] == "kept"


async def test_outage_priorities_absent_input_keeps_stored_assumptions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, **_STORED_EXTRA},
    )
    form = await _open(hass, setup_integration, "outage_priorities")
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts["synthetic_marker"] == "kept"
    assert opts["outage_phase_limit_kw"] == 4.4
    assert opts["outage_voltage_threshold_v"] == 160
    assert "garage" in opts["outage_protected_extra"]
