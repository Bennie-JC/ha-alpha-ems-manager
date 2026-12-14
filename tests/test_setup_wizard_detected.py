"""Detected-installation step and missing-data step of the guided wizard."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    DOMAIN,
)
from custom_components.alpha_ems_manager.setup_profile import (
    MISSING_CONFIDENCE_THRESHOLD,
    InstallationProfile,
    ProfileItem,
    confidence_label,
    item_is_asked,
    missing_items,
    required_missing_items,
    set_profile_provider,
    stub_profile,
)


@pytest.fixture(autouse=True)
def _restore_provider():
    yield
    set_profile_provider(None)


_GRID_SOURCE = (("grid_power_entity", "sensor.det_grid"),)


def _profile(
    confidence: float = 0.9,
    *,
    skip: str | None = None,
    sources: tuple[tuple[str, str], ...] = _GRID_SOURCE,
    by_key: dict[str, float] | None = None,
):
    items = tuple(
        ProfileItem(
            i.category, i.key, i.value, (by_key or {}).get(i.key, confidence), "test"
        )
        for i in stub_profile().items
        if i.key != skip
    )
    return InstallationProfile(items, sources=sources)


async def _to_detected(hass: HomeAssistant, profile: InstallationProfile):
    set_profile_provider(lambda _hass: profile)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(result["flow_id"], {})


SAFETY = {
    "battery_capacity_kwh": 10.0,
    "battery_max_charge_kw": 5.0,
    "battery_max_discharge_kw": 5.0,
    "grid_connection_kw": 10.0,
    "battery_min_soc_percent": 20.0,
    "battery_power_sign": "negative_is_charge",
    "grid_power_sign": "positive_is_import",
}


async def _confirm_safety(hass: HomeAssistant, result, **override):
    assert result["step_id"] == "safety"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {**SAFETY, **override}
    )


def test_confidence_wording_is_not_numeric() -> None:
    assert confidence_label(0.95) == "high"
    assert confidence_label(MISSING_CONFIDENCE_THRESHOLD) == "medium"
    assert confidence_label(0.1) == "low"


def test_missing_items_absent_uncertain_and_rejected() -> None:
    assert missing_items(_profile(0.9)) == []
    assert missing_items(_profile(0.9, skip="peak_kw")) == [("solar", "peak_kw")]
    assert ("grid", "connection_kw") in missing_items(_profile(0.1))
    assert missing_items(_profile(0.9), {("ev", "present")}) == [("ev", "present")]


def test_required_missing_items_only_asks_what_has_no_safe_default() -> None:
    grid = ("grid", "power_entity")
    assert required_missing_items(_profile(0.9)) == []
    # Solar peak and EV presence default safely and are not asked.
    assert required_missing_items(_profile(0.9, skip="peak_kw")) == []
    assert required_missing_items(_profile(0.1)) == []
    assert required_missing_items(_profile(0.9, sources=())) == [grid]
    # A rejected item is always asked again.
    assert required_missing_items(_profile(0.9), {("ev", "present")}) == [
        ("ev", "present")
    ]


async def test_detected_step_lists_items_grouped_with_confidence(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.9))
    assert result["step_id"] == "detected"
    text = result["description_placeholders"]["detected"]
    assert text.index("grid:") < text.index("solar:") < text.index("battery:")
    assert "capacity_kwh: 10.0 (high, found, please confirm)" in text
    assert "present: True (high, found)" in text
    assert "0.9" not in text


async def test_everything_accepted_skips_missing_and_fills_draft(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.9))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await _confirm_safety(hass, result)
    while result["step_id"] in ("supplier", "preferences"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BATTERY_CAPACITY_KWH] == 10.0


async def test_rejected_item_moves_to_missing_step(hass: HomeAssistant) -> None:
    result = await _to_detected(hass, _profile(0.9, by_key={"present": 0.3}))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"wrong_items": ["battery_capacity_kwh", "ev_present"]}
    )
    # Battery capacity is a safety item: it is re-asked there, not in missing.
    result = await _confirm_safety(hass, result, battery_capacity_kwh=13.5)
    assert result["step_id"] == "missing"
    assert list(result["data_schema"].schema) == ["ev_present"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ev_present": True}
    )
    while result["step_id"] in ("supplier", "preferences"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["data"][CONF_BATTERY_CAPACITY_KWH] == 13.5
    assert result["data"]["pv_peak_kw"] == 5.0


async def test_absent_item_with_a_safe_default_is_not_asked(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.9, skip="peak_kw"))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await _confirm_safety(hass, result)
    assert result["step_id"] == "supplier"


async def test_an_undetected_grid_meter_is_asked_and_only_that_one(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.9, sources=()))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await _confirm_safety(hass, result)
    assert result["step_id"] == "missing"
    assert list(result["data_schema"].schema) == ["grid_power_entity"]


async def test_rejected_value_is_not_kept_when_missing_answer_differs(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.9, by_key={"present": 0.3}))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"wrong_items": ["ev_present"]}
    )
    result = await _confirm_safety(hass, result)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ev_present": False}
    )
    while result["step_id"] != "summary":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["data"]["ev_planning_enabled"] is False


@pytest.mark.parametrize(
    ("confidence", "safety_critical", "asked"),
    [
        (1.0, False, False),
        (1.0, True, False),
        (0.7, False, False),
        (0.7, True, True),
        (0.3, False, True),
        (0.3, True, True),
    ],
)
def test_only_uncertain_roles_and_unsure_safety_roles_are_asked(
    confidence: float, safety_critical: bool, asked: bool
) -> None:
    item = ProfileItem(
        "ev", "present", True, confidence, "test", safety_critical=safety_critical
    )
    assert item_is_asked(item) is asked


def test_battery_capacity_and_grid_meter_count_as_safety_critical() -> None:
    for category, key in (
        ("battery", "capacity_kwh"),
        ("grid", "power_entity"),
        ("grid", "connection_kw"),
    ):
        assert item_is_asked(ProfileItem(category, key, 1.0, 0.7, "test"))
        assert not item_is_asked(ProfileItem(category, key, 1.0, 1.0, "test"))


async def test_the_step_lists_only_the_roles_to_ask(hass: HomeAssistant) -> None:
    profile = _profile(
        1.0, by_key={"capacity_kwh": 0.7, "peak_kw": 0.7, "present": 0.3}
    )
    result = await _to_detected(hass, profile)
    assert result["step_id"] == "detected"
    options = result["data_schema"].schema["wrong_items"].config["options"]
    assert [o["value"] for o in options] == ["battery_capacity_kwh", "ev_present"]
    text = result["description_placeholders"]["detected"]
    assert "capacity_kwh: 10.0 (medium, found, please confirm)" in text
    assert "connection_kw: 10.0 (high, found)" in text


async def test_the_step_is_skipped_when_every_role_is_reliable(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(1.0))
    assert result["step_id"] == "safety"
    assert result["data_schema"] is not None


async def test_skipped_roles_are_still_accepted_into_the_draft(
    hass: HomeAssistant,
) -> None:
    result = await _to_detected(hass, _profile(0.7, by_key={"capacity_kwh": 1.0}))
    # Likely non-safety roles are skipped and the certain capacity too.
    assert result["step_id"] == "detected"  # grid connection is likely + safety
    options = result["data_schema"].schema["wrong_items"].config["options"]
    assert [o["value"] for o in options] == ["grid_connection_kw"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await _confirm_safety(hass, result)
    while result["step_id"] != "summary":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["data"]["pv_peak_kw"] == 5.0
