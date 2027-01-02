"""Profile-driven dashboard generator: sections, vocabulary, determinism."""

from __future__ import annotations

import dataclasses
import re

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    config_hash,
    registry_resolver,
)
from custom_components.alpha_ems_manager.dashboard.generator import (
    _PAYBACK_REASON_CODES,
    CORE_CARD_TYPES,
)
from custom_components.alpha_ems_manager.dashboard.profile_stub import DeviceView
from custom_components.alpha_ems_manager.dashboard.titles import TITLES
from custom_components.alpha_ems_manager.data_provider import reasons
from tests.test_dashboard_yaml import CORE_CARDS

ENTRY_ID = "synthetic_entry"

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_boiler_plan=True,
    has_outage_management=True,
)
NO_EV = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_boiler_plan=True,
    has_outage_management=True,
)
PV_ONLY = InstallationProfile(has_pv=True)

#: Golden hash of the full profile; update on purpose when the layout changes.
#: Updated for #3574: the EV view gained the expected EV charging cost card.
#: Updated for #3985: the EV view gained the EV status card (the only dashboard
#: change since the previous hash; the old hash still held on a6c5ad5^).
#: Updated for #4528: the decision card reads the best-alternative attributes.
#: Updated for #4490: the plan view gained the planned-versus-executed card.
#: Updated for the expected airco sensors (#5001). Earlier: the six-figure finance
#: card. Earlier: the main merge, the plan view also carries "Now (this quarter)"
#: and the "Next planned actions" wording.
#: Updated for #5042: euro amounts in the six-figure cells (money format).
#: Updated for #5046: payback reason texts in the investment and payback cards.
#: Updated for #5047: fallback card status line and neutral title.
#: Updated for #5060: the decision card headlines the executed action.
#: Updated for #5062: reserve lines show the inverter read-back.
#: Updated for #5192: the net-return card is markdown with window and days.
#: Updated for #5313: the payback row also takes the reason branch on status.
#: Updated for #5542: comparison card with three columns.
#: Updated for #5543: six figures as one two-column table per period.
#: Updated for #5544: net-return card in plain Dutch (labels, euros, dates).
#: Updated for #5545 and #5622: day, month and year net-return cards.
#: Updated for #5546: battery return and wear as a Dutch markdown card.
#: Updated for #5547: missing finance days line next to the six-figure card.
FULL_HASH = "038b4e4124170f38284290ba4026afa62bbd2ff3398f0ab6dca7fa2781468d17"


class _Entry:
    """Minimal registry-entry stand-in (``unique_id`` and ``entity_id``)."""

    def __init__(self, unique_id, entity_id):
        self.unique_id = unique_id
        self.entity_id = entity_id


def _requested_keys(profile):
    seen = []
    build_dashboard(profile, resolve=lambda key: seen.append(key))
    return seen


def _all_present(profile=FULL):
    """Registry entries for every key the generator asks for (full profile)."""
    keys = set(_requested_keys(FULL)) | set(_requested_keys(profile))
    return [_Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}") for k in sorted(keys)]


def _build(profile):
    return build_dashboard(profile, registry_resolver(_all_present(), ENTRY_ID))


def _paths(config):
    return [view["path"] for view in config["views"]]


def _cards(config):
    for view in config["views"]:
        for section in view["sections"]:
            stack = list(section["cards"])
            while stack:
                card = stack.pop()
                yield card
                stack.extend(card.get("cards", []))


def _entity_ids(config):
    found = set()
    for card in _cards(config):
        if "entity" in card:
            found.add(card["entity"])
        for item in card.get("entities", []):
            found.add(item if isinstance(item, str) else item["entity"])
    return found


def test_card_vocabulary_matches_the_yaml_test():
    # The yaml test now allows the conditional card (#1328), so the two agree.
    assert CORE_CARD_TYPES == CORE_CARDS


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_cards_core_and_period(profile):
    config = _build(profile)
    assert _entity_ids(config)
    for card in _cards(config):
        assert card["type"] in CORE_CARD_TYPES
        if card["type"] in {"statistic", "statistics-graph"}:
            assert card.get("period")


def test_full_profile_has_every_view():
    assert _paths(_build(FULL)) == [
        "plan",
        "flows",
        "expectations",
        "solar",
        "battery",
        "ev",
        "thermal",
        "prices",
        "financial",
        "reserve",
        "learning",
        "status",
    ]


def test_no_ev_has_no_ev_section():
    config = _build(NO_EV)
    assert "ev" not in _paths(config)
    assert not [i for i in _entity_ids(config) if "_ev_" in i]


def test_pv_only_has_no_battery_thermal_ev_or_outage():
    config = _build(PV_ONLY)
    paths = _paths(config)
    for absent in ("battery", "ev", "thermal", "reserve"):
        assert absent not in paths
    assert "solar" in paths
    ids = _entity_ids(config)
    assert not [i for i in ids if "battery" in i]
    assert not [i for i in ids if "outage" in i]


def test_outage_only_with_outage_management():
    ids = _entity_ids(_build(InstallationProfile(has_outage_management=True)))
    assert {i for i in ids if "outage" in i}
    assert not {i for i in _entity_ids(_build(PV_ONLY)) if "outage" in i}


def test_system_status_is_resolved_like_any_key():
    assert "sensor.reg_system_status" in _entity_ids(_build(FULL))
    entries = [e for e in _all_present() if not e.unique_id.endswith("_system_status")]
    config = build_dashboard(FULL, registry_resolver(entries, ENTRY_ID))
    assert "sensor.reg_system_status" not in _entity_ids(config)
    assert "sensor.reg_problem" in _entity_ids(config)


def test_statistic_cards_carry_a_period():
    stats = [c for c in _cards(_build(FULL)) if c["type"] == "statistic"]
    assert all(c["period"] for c in stats)


def test_no_resolver_means_nothing_resolves():
    assert build_dashboard(FULL)["views"] == []


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_deterministic(profile):
    first, second = _build(profile), _build(profile)
    assert first == second
    assert config_hash(first) == config_hash(second)


def test_hash_differs_between_profiles_and_is_canonical():
    assert config_hash(_build(FULL)) != config_hash(_build(PV_ONLY))
    assert config_hash({"a": 1, "b": 2}) == config_hash({"b": 2, "a": 1})


def test_full_profile_golden_hash():
    assert config_hash(_build(FULL)) == FULL_HASH


def _view(config, path):
    return next(v for v in config["views"] if v["path"] == path)


def _view_cards(config, path):
    return [c for s in _view(config, path)["sections"] for c in s["cards"]]


def _graph_entities(config, path):
    return [
        (c["title"], c["entities"])
        for c in _view_cards(config, path)
        if c["type"] == "history-graph"
    ]


def test_no_graph_mixes_measured_with_forecast_or_plan():
    config = _build(FULL)
    forecast = {"sensor.reg_expected_pv", "sensor.reg_battery_planned_power"}
    for path in ("flows", "solar", "battery", "ev"):
        for title, ids in _graph_entities(config, path):
            has_plan = bool(forecast & set(ids))
            if has_plan:
                assert title.startswith(("Planned:", "Forecast:")), title
                assert len(ids) == 1
            else:
                assert title.startswith("Measured:"), title


def test_solar_forecast_is_its_own_labelled_card():
    cards = _view_cards(_build(FULL), "solar")
    forecast = [c for c in cards if c.get("title") == "Forecast: solar production"]
    assert forecast[0]["entities"] == ["sensor.reg_expected_pv"]


def test_missing_source_is_explained_in_both_languages():
    for language, word in (("en", "No data"), ("nl", "Geen gegevens")):
        config = build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language
        )
        for path, key in (
            ("flows", "grid_power"),
            ("solar", "solar_power"),
            ("battery", "battery_soc"),
            ("ev", "ev_charge_plan"),
        ):
            notes = [c for c in _view_cards(config, path) if c["type"] == "conditional"]
            assert {c["conditions"][0]["state"] for c in notes} == {
                "unknown",
                "unavailable",
            }
            for note in notes:
                assert note["conditions"][0]["entity"] == f"sensor.reg_{key}"
                assert word in note["card"]["content"]


def test_half_the_sources_missing_builds_without_notes_for_them():
    half = [e for i, e in enumerate(_all_present()) if i % 2]
    config = build_dashboard(FULL, registry_resolver(half, ENTRY_ID))
    present = {e.entity_id for e in half}
    for card in _cards(config):
        is_note = card["type"] == "conditional" and (
            "No data" in card["card"].get("content", "")
        )
        if is_note:
            assert card["conditions"][0]["entity"] in present
    assert build_dashboard(FULL, registry_resolver([], ENTRY_ID))["views"] == []


def _card(config, title):
    return next(c for c in _cards(config) if c.get("title") == title)


def _render(content, states, attrs):
    from jinja2 import Environment

    env = Environment()
    env.globals["states"] = lambda entity: states.get(entity, "unknown")
    env.globals["state_attr"] = lambda entity, name: attrs.get(entity, {}).get(name)
    return env.from_string(content).render()


RESERVE_STATES = [
    pytest.param(
        "unavailable",
        {"recovery_mode": "normal", "reserve_level": "normal", "level_source": "none"},
        "Emergency reserve off",
        id="off",
    ),
    pytest.param(
        "30.0",
        {"recovery_mode": "normal", "reserve_level": "winter", "level_source": "seed"},
        "on, not raised",
        id="on-not-raised",
    ),
    pytest.param(
        "60.0",
        {
            "recovery_mode": "elevated_risk",
            "reserve_level": "storm",
            "level_source": "reserve",
        },
        "Emergency reserve raised",
        id="on-raised",
    ),
]


@pytest.mark.parametrize(("reserve_state", "attrs", "line"), RESERVE_STATES)
def test_recovery_card_per_reserve_state(reserve_state, attrs, line):
    config = _build(FULL)
    card = _card(config, "Recovery and reserve")
    explanation = "sensor.reg_ng_decision_explanation"
    reserve = "sensor.reg_emergency_reserve_percent"
    text = _render(card["content"], {reserve: reserve_state}, {explanation: attrs})
    for value in attrs.values():
        # Known codes show their English title, unknown ones pass through.
        assert TITLES["en"].get(f"value_{value}", value) in text
    assert line in text
    others = {"Emergency reserve off", "on, not raised", "Emergency reserve raised"}
    assert not any(other in text for other in others - {line})
    assert "floor" not in text.replace("higher reserve floor", "")


def test_recovery_card_absent_without_battery():
    assert "Recovery and reserve" not in {
        c.get("title") for c in _cards(_build(PV_ONLY))
    }


def test_payback_card_shows_value_or_reason():
    card = _card(_build(FULL), "Payback")
    total = "sensor.reg_payback_total"
    battery = "sensor.reg_payback_battery"
    boiler = "sensor.reg_payback_boiler"
    text = _render(
        card["content"],
        {total: "7.5", battery: "6.0", boiler: "unknown"},
        {
            boiler: {
                "unavailable_reason": "no_investment_configured",
                "unavailable_reason_text": "No investment amount is set.",
            },
        },
    )
    assert "7.5 years" in text
    assert "6.0 years" in text
    # A known code renders its localised text, not the published English one.
    assert TITLES["en"]["payback_reason_no_investment_configured"] in text
    assert "No investment amount is set." not in text
    # A sensor without any reason still never renders blank.
    assert "Cannot be computed (no reason reported)" in text
    assert "unknown" not in text


def test_payback_card_has_no_total_row_without_the_total_entity():
    """No total entity in the registry snapshot: no total row, no unknown row."""
    entries = [e for e in _all_present() if e.unique_id != f"{ENTRY_ID}_payback_total"]
    resolve = registry_resolver(entries, ENTRY_ID)
    assert resolve("payback_total") is None
    card = _card(build_dashboard(FULL, resolve), "Payback")
    battery = "sensor.reg_payback_battery"
    assert battery in str(card)
    assert "payback_total" not in str(card)
    text = _render(card["content"], {battery: "6.0"}, {})
    assert "6.0 years" in text
    assert "unknown" not in text.lower()
    with_total = _card(_build(FULL), "Payback")
    assert "sensor.reg_payback_total" in str(with_total)


def test_net_return_and_savings_card_present():
    card = _card(_build(FULL), "Net return after wear and savings")
    assert card["type"] == "markdown"
    assert len(card["content"].split("\n\n")) == 3


# --- devices view (grouped by area) -----------------------------------------

_DEVICES = (
    DeviceView("Washer", "Living room", "washing_machine", "certain", ("sensor.w",)),
    DeviceView("Dryer", "Living room", "dryer", "certain", ("sensor.d", "sensor.d2")),
    DeviceView("Tank", None, "boiler", "uncertain", ("sensor.t",)),
    DeviceView("Oven", "Attic", "other", "certain", ("sensor.o",)),
    DeviceView("Silent", "Attic", "boiler", "certain", ()),
)
WITH_DEVICES = dataclasses.replace(FULL, devices=_DEVICES)


def _devices_view(config):
    return next(v for v in config["views"] if v["path"] == "devices")


def _device_cards(view):
    return [c for s in view["sections"] for c in s["cards"]]


def test_devices_view_has_one_section_per_area_with_no_area_last():
    view = _devices_view(build_dashboard(WITH_DEVICES, lambda k: f"sensor.x_{k}"))
    headings = [s["cards"][0]["content"] for s in view["sections"]]
    assert headings == ["## Attic", "## Living room", "## No area"]
    living = [c["title"] for c in view["sections"][1]["cards"][1:]]
    assert living == ["Dryer", "Washer"]


def test_devices_view_uses_only_snapshot_entity_ids_and_core_device_cards():
    view = _devices_view(build_dashboard(WITH_DEVICES, lambda k: f"sensor.x_{k}"))
    cards = _device_cards(view)
    assert {c["type"] for c in cards} <= CORE_CARD_TYPES
    ids = {
        e
        for c in cards
        if c["type"] == "entities"
        for e in c["entities"]
        if isinstance(e, str)
    }
    assert ids == {"sensor.w", "sensor.d", "sensor.d2", "sensor.t", "sensor.o"}
    assert "device_" not in str(view).replace("Device", "")


def test_unknown_or_uncertain_function_shows_a_note_under_its_own_name():
    view = _devices_view(build_dashboard(WITH_DEVICES, lambda k: f"sensor.x_{k}"))
    by_title = {c["title"]: c for c in _device_cards(view) if c["type"] == "entities"}
    note = {"type": "section", "label": "Function unknown or uncertain"}
    assert by_title["Tank"]["entities"][0] == note
    assert by_title["Oven"]["entities"][0] == note
    assert by_title["Washer"]["entities"][0]["label"] == "Washing machine"
    assert "Silent" not in by_title


def test_no_devices_means_no_devices_view_and_paths_are_unchanged():
    plain = build_dashboard(FULL, lambda k: f"sensor.x_{k}")
    with_devices = build_dashboard(WITH_DEVICES, lambda k: f"sensor.x_{k}")
    assert "devices" not in [v["path"] for v in plain["views"]]
    paths = [v["path"] for v in with_devices["views"] if v["path"] != "devices"]
    assert paths == [v["path"] for v in plain["views"]]


def test_devices_view_is_deterministic_regardless_of_input_order():
    resolve = lambda k: f"sensor.x_{k}"  # noqa: E731
    first = build_dashboard(WITH_DEVICES, resolve)
    reordered = dataclasses.replace(FULL, devices=tuple(reversed(_DEVICES)))
    assert config_hash(first) == config_hash(build_dashboard(WITH_DEVICES, resolve))
    assert config_hash(first) == config_hash(build_dashboard(reordered, resolve))


def test_devices_view_titles_exist_in_both_languages():
    nl = _devices_view(build_dashboard(WITH_DEVICES, lambda k: k, language="nl"))
    assert nl["title"] == "Apparaten per ruimte"
    assert nl["sections"][-1]["cards"][0]["content"] == "## Geen ruimte"


def test_reserve_status_card_shows_dispatch_mode_and_guard():
    config = build_dashboard(FULL, lambda k: f"sensor.x_{k}")
    card = next(
        c
        for v in config["views"]
        for s in v["sections"]
        for c in s["cards"]
        if c.get("title") == "Emergency reserve status"
    )
    for attribute in ("dispatch_mode", "reserve_guard"):
        assert f"'{attribute}'" in card["content"]
    for gone in ("floor_hold_", "enforcement_"):
        assert gone not in card["content"]
    assert "@" not in card["content"]


def test_ev_expectation_cards_need_ev_planning():
    """The EV day sensors exist only with EV planning, so no cards (#2125)."""
    on = _requested_keys(FULL)
    off = _requested_keys(dataclasses.replace(FULL, ev_planning=False))
    for key in ("expected_ev_today", "expected_ev_tomorrow"):
        assert key in on
        assert key not in off
    # The whole EV view goes with EV planning (see test_ev_view_needs_ev_planning).
    assert "ev_charge_plan" in on
    assert "ev_charge_plan" not in off


def test_ev_view_needs_ev_planning():
    """Without EV planning the planning sensors do not exist: no EV view."""
    assert "ev" in _paths(_build(FULL))
    off = dataclasses.replace(FULL, ev_planning=False)
    assert "ev" not in _paths(_build(off))
    assert "ev_charge_plan" not in _requested_keys(off)


def test_start_advice_needs_a_deferrable_device():
    """The prices card lists the start advice only when its sensor exists."""
    on = _requested_keys(FULL)
    off = _requested_keys(dataclasses.replace(FULL, has_start_advice=False))
    assert "ng_start_advice_time" in on
    assert "ng_start_advice_time" not in off
    assert "import_price" in off


def test_prices_card_title_follows_start_advice():
    def titles(profile):
        return [
            c.get("title")
            for c in _cards(_build(profile))
            if c.get("type") == "entities"
        ]

    assert "Prices and start advice" in titles(FULL)
    off = titles(dataclasses.replace(FULL, has_start_advice=False))
    assert "Prices and start advice" not in off
    assert "Prices" in off


def test_learning_card_shows_the_reliability_reason_while_unknown():
    """The learning view renders the reason text of the reliability sensor (#2284)."""
    entity = "sensor.reg_forecast_reliability"
    cards = [c for c in _cards(_build(FULL)) if entity in str(c.get("content", ""))]
    assert len(cards) == 1 and cards[0]["type"] == "markdown"
    text = _render(
        cards[0]["content"],
        {entity: "unknown"},
        {
            entity: {
                "unavailable_reason": "no_challenger_forecast",
                "unavailable_reason_text": "No weather-based comparison forecast.",
            }
        },
    )
    assert "No weather-based comparison forecast." in text
    assert "unknown" not in text
    shown = _render(cards[0]["content"], {entity: "95.0"}, {})
    assert "95.0 %" in shown
    # Without any reason the row still never renders blank.
    bare = _render(cards[0]["content"], {entity: "unknown"}, {})
    assert "No value yet (no reason reported)" in bare


def _six_card(config):
    return _card(config, "Six figures separated")


def test_six_figures_card_values_reasons_and_explanation():
    card = _six_card(_build(FULL))
    ent = "sensor.reg_net_return_after_wear"
    attrs = {
        "month_net_return_eur": "40",
        "year_net_return_eur": "300",
        "lifetime_net_return_eur": "900",
        "month_bill_saving_eur": None,
        "month_bill_saving_eur_reason_code": "no_sealed_day",
        "today_net_return_eur": "2",
    }
    text = _render(card["content"], {ent: "1.5"}, {ent: attrs})
    assert "| Net return | " in text
    assert "2 (provisional)" in text
    assert "40" in text and "300" in text and "900" in text
    assert "No sealed day in this period" in text
    assert "Net return = bill saving minus wear cost" in text
    assert "Realised (metered, cash)" in text and "Theoretical (modelled)" in text
    assert "None" not in text.replace("None of", "")


def test_six_figures_card_absent_without_the_sensor_entity():
    entries = [
        e for e in _all_present() if e.unique_id != f"{ENTRY_ID}_net_return_after_wear"
    ]
    resolve = registry_resolver(entries, ENTRY_ID)
    assert resolve("net_return_after_wear") is None
    assert "Six figures separated" not in {
        c.get("title") for c in _cards(build_dashboard(FULL, resolve))
    }


def test_six_figures_card_dutch():
    card = _card(
        build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language="nl"
        ),
        "Zes cijfers apart",
    )
    assert "min slijtagekosten" in card["content"]


@pytest.mark.parametrize("zero", [0, 0.0])
def test_six_figures_card_shows_a_zero_value_not_its_reason(zero):
    card = _six_card(_build(FULL))
    ent = "sensor.reg_net_return_after_wear"
    attrs = {
        "month_net_return_eur": zero,
        "month_net_return_eur_reason": "stale reason",
        "year_net_return_eur": None,
        "year_net_return_eur_reason": "no sealed day",
        # last_year_net_return_eur absent: a dash as well
    }
    text = _render(card["content"], {ent: "0"}, {ent: attrs})
    rows = [ln for ln in text.splitlines() if ln.startswith("| Net return |")]
    cells = [[c.strip() for c in r.strip("|").split("|")][1] for r in rows]
    # Period order: today, yesterday, month, last month, year, last year, start.
    assert cells[2] == "€\u00a00.00"
    assert cells[4] == "\u2013"
    assert cells[5] == "\u2013"
    assert "stale reason" not in text


BATTERY_ONLY = InstallationProfile(has_battery=True)
_INVEST_TITLES = {
    "Investment: Solar panels",
    "Investment: Battery",
    "Investment: Boiler",
}


def _invest_titles(config):
    return {c.get("title") for c in _cards(config)} & _INVEST_TITLES


def test_investment_cards_per_profile():
    assert _invest_titles(_build(BATTERY_ONLY)) == {"Investment: Battery"}
    assert _invest_titles(_build(PV_ONLY)) == {"Investment: Solar panels"}
    assert "Investment: Battery" in _invest_titles(_build(FULL))
    assert "Investment: Solar panels" in _invest_titles(_build(FULL))


def test_investment_card_labelled_realised_and_forecast_blocks():
    card = _card(_build(FULL), "Investment: Battery")
    entity = "sensor.reg_payback_battery"
    attrs = {
        "investment_eur": 9000,
        "realised_net_saving_eur": 1234.5,
        "recovered_pct": 13.7,
        "annual_return_pct_realised": 6.1,
        "forecast_remaining_payback_years": 7.25,
        "forecast_annual_return_pct": 8.4,
    }
    text = _render(card["content"], {entity: "7.3"}, {entity: attrs})
    realised, forecast = text.split("**Forecast**")
    assert "**Realised**" in realised
    assert "Total investment: € 9,000.00" in text
    for expected in ("Net saving: € 1,234.50", "Paid back: 13.70 %"):
        assert expected in realised
    assert "Annual return: 6.1 %" in realised
    assert "Remaining payback time: 7.2 years" in forecast
    assert "Annual return: 8.4 %" in forecast
    assert "6.1" not in forecast
    assert "7.25" not in realised


def test_investment_card_shows_sensor_reason_never_its_own_amount():
    card = _card(_build(FULL), "Investment: Battery")
    entity = "sensor.reg_payback_battery"
    attrs = {
        "investment_eur": None,
        "realised_net_saving_eur": None,
        "recovered_pct": None,
        "annual_return_pct_realised": None,
        "annual_return_reason": "no_investment_configured",
        "forecast_remaining_payback_years": None,
        "forecast_annual_return_pct": None,
        "forecast_reason": "insufficient_history",
    }
    text = _render(card["content"], {entity: "unknown"}, {entity: attrs})
    en = TITLES["en"]
    # The reason sentence is shown once per card, the rows show a dash.
    assert text.count(en["payback_reason_no_investment_configured"]) == 1
    assert en["payback_reason_insufficient_history"] not in text
    assert text.count(": -") == 6
    assert "no_investment_configured" not in text
    assert "EUR" not in text
    assert "11000" not in text
    # No reason at all: a fixed line, never blank, never an amount.
    bare = _render(card["content"], {entity: "unknown"}, {})
    assert bare.count("Cannot be computed (no reason reported)") == 1
    assert "EUR" not in bare


def test_investment_card_zero_is_a_value_not_a_missing_one():
    card = _card(_build(FULL), "Investment: Solar panels")
    entity = "sensor.reg_payback_pv"
    text = _render(
        card["content"],
        {entity: "5"},
        {entity: {"recovered_pct": 0, "realised_net_saving_eur": 0.0}},
    )
    assert "Paid back: 0.00 %" in text
    assert "Net saving: € 0.00" in text


def _invest_text(language, attrs):
    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language=language
    )
    title = "Investering: Batterij" if language == "nl" else "Investment: Battery"
    card = _card(config, title)
    entity = "sensor.reg_payback_battery"
    return _render(card["content"], {entity: "1"}, {entity: attrs})


def test_investment_card_dutch_formats_euro_percent_and_years():
    text = _invest_text(
        "nl",
        {
            "investment_eur": 9750.0,
            "realised_net_saving_eur": 14.80478666695615,
            "recovered_pct": 0.166752,
            "annual_return_pct_realised": 0.2,
            "forecast_remaining_payback_years": 7.456,
            "forecast_annual_return_pct": 0,
        },
    )
    assert "€ 9.750,00" in text
    assert "€ 14,80" in text
    assert "Terugverdiend: 0,17 %" in text
    assert text.count("0,2 %") == 1
    assert "7,5 jaar" in text
    assert "0,0 %" in text


def test_investment_card_english_formats_euro_percent_and_years():
    text = _invest_text(
        "en",
        {
            "investment_eur": 9750.0,
            "realised_net_saving_eur": 14.80478666695615,
            "recovered_pct": 0.2,
            "forecast_remaining_payback_years": 7.456,
        },
    )
    assert "€ 9,750.00" in text
    assert "€ 14.80" in text
    assert "Paid back: 0.20 %" in text
    assert "7.5 years" in text


def test_investment_card_percentage_equals_the_recovered_pct_attribute():
    """AC-1: the card text and the sensor attribute show the same 0.15."""
    from custom_components.alpha_ems_manager.sensor_provider import _recovered_pct

    pct = _recovered_pct(14.8, 9750.0)
    assert pct == 0.15
    en = _invest_text("en", {"investment_eur": 9750.0, "recovered_pct": pct})
    nl = _invest_text("nl", {"investment_eur": 9750.0, "recovered_pct": pct})
    assert "Paid back: 0.15 %" in en
    assert "Terugverdiend: 0,15 %" in nl


def test_investment_card_non_numbers_pass_through_unformatted():
    for lang in ("nl", "en"):
        text = _invest_text(
            lang,
            {
                "investment_eur": True,
                "realised_net_saving_eur": "n/a",
                "recovered_pct": True,
                "forecast_remaining_payback_years": "n/a",
            },
        )
        assert ": True" in text
        assert ": n/a" in text
        assert "True %" not in text and "n/a %" not in text
        assert "€ True" not in text and "n/a jaar" not in text
        assert "n/a years" not in text


DASH = "\u2013"


def _cmp_card(config):
    return _card(config, "Month and year comparison")


def _cmp_rows(text, label):
    return [ln for ln in text.splitlines() if ln.startswith(f"| {label} |")]


def _cmp_cells(row):
    return [c.strip() for c in row.strip("|").split("|")]


CMP_ENT = "sensor.reg_net_return_after_wear"


def _cmp_text(attrs, language="en"):
    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language=language
    )
    title = (
        "Month and year comparison"
        if language == "en"
        else ("Vergelijking maand en jaar")
    )
    card = _card(config, title)
    return _render(card["content"], {CMP_ENT: "1"}, {CMP_ENT: attrs})


def test_comparison_card_month_and_year_with_difference():
    card = _cmp_card(_build(FULL))
    assert card["type"] == "markdown"
    attrs = {
        "month_net_return_eur": 14.80478666695615,
        "last_month_net_return_eur": 10.0,
        "year_net_return_eur": 100,
        "last_year_net_return_eur": 400,
    }
    text = _render(card["content"], {CMP_ENT: "1"}, {CMP_ENT: attrs})
    month, year = _cmp_rows(text, "Net return")
    cells = _cmp_cells(month)
    assert cells[1:] == ["€\u00a014.80", "€\u00a010.00", "+€\u00a04.80"]
    cells = _cmp_cells(year)
    assert cells[1:] == ["€\u00a0100.00", "€\u00a0400.00", "\u2212€\u00a0300.00"]
    assert "| Figure | This month | Last month | Difference |" in text
    assert "| Figure | This year | Last year | Difference |" in text
    assert text.count("|---|---:|---:|---:|") == 4
    assert "None" not in text


def test_comparison_card_dutch_amounts():
    text = _cmp_text(
        {"month_net_return_eur": 14.80478666695615, "last_month_net_return_eur": 10.0},
        "nl",
    )
    cells = _cmp_cells(_cmp_rows(text, "Nettorendement")[0])
    assert cells[1:] == ["€\u00a014,80", "€\u00a010,00", "+€\u00a04,80"]
    assert "| Cijfer | Deze maand | Vorige maand | Verschil |" in text


def test_comparison_card_missing_negative_and_zero_values():
    attrs = {
        "month_net_return_eur": None,
        "month_net_return_eur_reason_code": "no_sealed_day",
        "last_month_net_return_eur": 5,
        "month_solar_benefit_eur": 0,
        "last_month_solar_benefit_eur": 0.0,
        "month_battery_benefit_eur": -10,
        "last_month_battery_benefit_eur": 5,
        "month_ems_extra_eur": -2.5,
        "last_month_ems_extra_eur": -5,
    }
    text = _cmp_text(attrs)
    cells = _cmp_cells(_cmp_rows(text, "Net return")[0])
    assert cells[1:] == [DASH, "€\u00a05.00", DASH]
    cells = _cmp_cells(_cmp_rows(text, "Feed-in revenue")[0])
    assert cells[1:] == [DASH, DASH, DASH]
    cells = _cmp_cells(_cmp_rows(text, "Solar benefit")[0])
    assert cells[1:] == ["€\u00a00.00", "€\u00a00.00", "€\u00a00.00"]
    cells = _cmp_cells(_cmp_rows(text, "Battery benefit")[0])
    assert cells[1:] == ["\u2212€\u00a010.00", "€\u00a05.00", "\u2212€\u00a015.00"]
    cells = _cmp_cells(_cmp_rows(text, "EMS extra")[0])
    assert cells[1:] == ["\u2212€\u00a02.50", "\u2212€\u00a05.00", "+€\u00a02.50"]
    bare = _render(_cmp_card(_build(FULL))["content"], {CMP_ENT: "unknown"}, {})
    assert len(_cmp_rows(bare, "Net return")) == 2


def test_comparison_card_legend_names_reason_in_dutch():
    attrs = {
        "month_net_return_eur": None,
        "month_net_return_eur_reason_code": "no_sealed_day",
        "last_month_net_return_eur": 5,
    }
    text = _cmp_text(attrs, "nl")
    assert "Geen afgesloten dag in deze periode" in text
    assert "no_sealed_day" not in text and "no sealed day" not in text
    # No code, no legend line.
    assert "Geen afgesloten dag" not in _cmp_text({}, "nl")


@pytest.mark.parametrize(
    ("attrs", "diff", "reason"),
    [
        (
            {"month_net_return_eur": 7.5, "last_month_net_return_eur": 5},
            "+€\u00a02.50",
            None,
        ),
        (
            {
                "last_month_net_return_eur": 5,
                "month_net_return_eur_reason_code": "no_sealed_day",
            },
            DASH,
            "No sealed day in this period",
        ),
        (
            {
                "month_net_return_eur": 5,
                "last_month_net_return_eur_reason_code": "no_value",
            },
            DASH,
            "No value available",
        ),
        ({}, DASH, None),
    ],
)
def test_comparison_card_difference_and_legend_per_missing_side(attrs, diff, reason):
    text = _cmp_text(attrs)
    cells = _cmp_cells(_cmp_rows(text, "Net return")[0])
    assert cells[3] == diff
    if reason:
        assert reason in text
    else:
        assert "No sealed day" not in text and "No value available" not in text


def test_comparison_card_rows_have_four_short_cells():
    attrs = {
        "month_net_return_eur": 12345.67,
        "last_month_net_return_eur": -12345.67,
        "year_net_return_eur": 0,
        "last_year_net_return_eur": 0,
    }
    for lang in ("en", "nl"):
        text = _cmp_text(attrs, lang)
        table = [ln for ln in text.splitlines() if ln.startswith("|")]
        assert len(table) >= 4 * 5
        for line in table:
            cells = _cmp_cells(line)
            assert len(cells) == 4 == line.count("|") - 1, line
            assert all(len(c) <= 20 for c in cells[1:]), line
            assert all(len(w) <= 18 for c in cells[1:] for w in c.split()), line
    month = _cmp_cells(_cmp_rows(_cmp_text(attrs), "Net return")[0])
    assert month[1:] == [
        "€\u00a012,345.67",
        "\u2212€\u00a012,345.67",
        "+€\u00a024,691.34",
    ]
    year = _cmp_cells(_cmp_rows(_cmp_text(attrs), "Net return")[1])
    assert year[1:] == ["€\u00a00.00", "€\u00a00.00", "€\u00a00.00"]


def test_comparison_card_absent_without_the_sensor_and_dutch():
    entries = [
        e for e in _all_present() if e.unique_id != f"{ENTRY_ID}_net_return_after_wear"
    ]
    titles = {
        c.get("title")
        for c in _cards(build_dashboard(FULL, registry_resolver(entries, ENTRY_ID)))
    }
    assert "Month and year comparison" not in titles
    card = _card(
        build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language="nl"
        ),
        "Vergelijking maand en jaar",
    )
    assert "Verschil" in card["content"] and "Deze maand" in card["content"]


# --- #5060: the decision card headlines the executed action ------------------

_EXPLANATION = "sensor.reg_ng_decision_explanation"


def _decision_text(attrs, language="nl", state="Vasthouden"):
    from custom_components.alpha_ems_manager.dashboard.generator import (
        build_dashboard,
    )

    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language
    )
    card = next(c for c in _cards(config) if c.get("title") in _DECISION_TITLES)
    return _render(card["content"], {_EXPLANATION: state}, {_EXPLANATION: attrs})


_DECISION_TITLES = {"Huidige beslissing", "Current decision"}
# Derived, synthetic values shaped like the 30-12 snapshot (no household data).
_PLAN_HOLD = {
    "action": "hold",
    "benefit_eur": 1.59,
    "reasons": [],
    "executed_action": "self_consume",
    "executed_reason": "hold_not_executable",
    "planned_action": "hold",
    "plan_differs": True,
}


def test_decision_card_headlines_executed_action_with_planned_second_line():
    text = _decision_text(_PLAN_HOLD)
    headline = text.split("**Actie:**")[1].splitlines()[0]
    assert "Batterij dekt huisverbruik" in headline
    assert (
        "vasthouden kan nu niet, omdat de reserve onder de huidige lading staat"
        in headline
    )
    assert "Gepland: Vasthouden" in text
    assert headline.strip().split(" ")[0] != "Vasthouden"
    assert text.index("Gepland:") > text.index("vasthouden kan nu niet")


def test_decision_card_english_executed_and_planned_lines():
    text = _decision_text(_PLAN_HOLD, language="en")
    assert "Battery covers house load: holding is not possible now, because" in text
    assert "the reserve is below the current charge" in text
    assert "Planned: Hold" in text


def test_decision_card_equal_actions_has_no_planned_line():
    attrs = {
        **_PLAN_HOLD,
        "executed_action": "hold",
        "executed_reason": None,
        "plan_differs": False,
    }
    text = _decision_text(attrs)
    assert "Gepland" not in text
    assert "kan nu niet" not in text
    assert "**Actie:** Vasthouden" in text


def test_decision_card_without_new_attributes_is_unchanged():
    text = _decision_text({"action": "hold", "benefit_eur": 1.59, "reasons": []})
    assert "**Actie:** Vasthouden" in text
    assert "Gepland" not in text


def test_decision_card_hold_by_reserve_keeps_hold_headline():
    attrs = {
        **_PLAN_HOLD,
        "executed_action": "hold",
        "executed_reason": "hold_by_reserve",
        "plan_differs": False,
    }
    text = _decision_text(attrs)
    assert "**Actie:** Vasthouden" in text
    assert "Gepland" not in text


@pytest.mark.parametrize(
    ("language", "expected", "claim"),
    [
        (
            "nl",
            "de reserve nog niet is teruggelezen",
            "reserve onder de huidige lading",
        ),
        (
            "en",
            "the reserve read-back is not confirmed yet",
            "reserve is below the current charge",
        ),
    ],
)
def test_decision_card_hold_readback_unconfirmed(language, expected, claim):
    attrs = {**_PLAN_HOLD, "executed_reason": "hold_readback_unconfirmed"}
    text = _decision_text(attrs, language=language)
    assert expected in text
    assert claim not in text


def test_decision_card_unknown_reason_code_shows_raw_code():
    text = _decision_text({**_PLAN_HOLD, "executed_reason": "brand_new_code"})
    assert "geen reden gemeld (brand_new_code)" in text
    assert "Gepland: Vasthouden" in text


def test_decision_card_no_reason_code_still_shows_executed_action():
    text = _decision_text({**_PLAN_HOLD, "executed_reason": None})
    assert "**Actie:** Batterij dekt huisverbruik\n" in text
    assert "Gepland: Vasthouden" in text


def test_executed_reason_titles_have_same_keys_in_both_languages():
    from custom_components.alpha_ems_manager.dashboard.titles import (
        DECISION_NOT_EXECUTABLE_CODES,
        TITLES,
    )

    wanted = {"decision_executed_prefix", "decision_planned_line"} | {
        f"decision_not_executable_reason_{c}" for c in DECISION_NOT_EXECUTABLE_CODES
    }
    assert wanted <= set(TITLES["nl"]) and wanted <= set(TITLES["en"])
    assert set(TITLES["nl"]) == set(TITLES["en"])
    assert all(TITLES[lang][k].strip() for lang in TITLES for k in wanted)


_PAYBACK_REASON_CONSTANTS = (
    reasons.REASON_NO_INVESTMENT,
    reasons.REASON_NO_REALISED_BENEFIT,
    reasons.REASON_BATTERY_INVESTMENT_NOT_CONFIGURED,
    reasons.REASON_NO_REALISED_SOURCE,
    reasons.REASON_INSUFFICIENT_HISTORY,
)


@pytest.mark.parametrize("code", _PAYBACK_REASON_CONSTANTS)
def test_payback_reason_codes_have_titles_in_both_languages(code):
    assert code in _PAYBACK_REASON_CODES
    assert f"payback_reason_{code}" in TITLES["nl"]
    assert f"payback_reason_{code}" in TITLES["en"]


def test_payback_reason_codes_tuple_is_exactly_the_constants():
    assert set(_PAYBACK_REASON_CODES) == set(_PAYBACK_REASON_CONSTANTS)


def _nl_payback_text(states, attrs):
    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language="nl"
    )
    return config, _render(_card(config, "Terugverdientijd")["content"], states, attrs)


def test_investment_card_dutch_reason_from_annual_return_reason():
    card = _card(
        build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language="nl"
        ),
        "Investering: Batterij",
    )
    entity = "sensor.reg_payback_battery"
    attrs = {"annual_return_reason": "insufficient_history", "forecast_reason": None}
    text = _render(card["content"], {entity: "unknown"}, {entity: attrs})
    assert TITLES["nl"]["payback_reason_insufficient_history"] in text
    assert "insufficient_history" not in text


@pytest.mark.parametrize(
    ("lang", "title"),
    [("en", "Investment: Battery"), ("nl", "Investering: Batterij")],
)
def test_investment_card_shows_complete_days_and_reason_summary(lang, title):
    card = _card(
        build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language=lang
        ),
        title,
    )
    entity = "sensor.reg_payback_battery"
    attrs = {
        "complete_days": 5,
        "needed_days": 30,
        "incomplete_day_details": [
            {"reason": "measurement_gap"},
            {"reason": "measurement_gap"},
            {"reason": "unattributed"},
        ],
    }
    text = _render(card["content"], {entity: "unknown"}, {entity: attrs})
    t = TITLES[lang]
    line = t["payback_complete_days"].replace("@CD@", "5").replace("@ND@", "30")
    assert line in text
    assert (
        "days with at least 95% coverage"
        if lang == "en"
        else "dagen met minstens 95% dekking"
    ) in line
    assert f"2 x {t['payback_incomplete_measurement_gap']}" in text
    assert f"1 x {t['payback_incomplete_unattributed']}" in text
    assert t["payback_incomplete_unpriced_quarter"] not in text
    assert "@" not in text
    # Without the attributes the card shows no progress line.
    plain = _render(card["content"], {entity: "unknown"}, {entity: {}})
    assert line not in plain


def test_investment_card_unknown_code_shows_published_text():
    card = _card(_build(FULL), "Investment: Battery")
    entity = "sensor.reg_payback_battery"
    attrs = {
        "annual_return_reason": "something_new",
        "unavailable_reason_text": "Published fallback text.",
    }
    text = _render(card["content"], {entity: "unknown"}, {entity: attrs})
    assert "Published fallback text." in text
    assert "something_new" not in text


def test_investment_card_falls_back_to_unavailable_reason_code():
    card = _card(_build(FULL), "Investment: Battery")
    entity = "sensor.reg_payback_battery"
    attrs = {"unavailable_reason": "no_realised_source"}
    text = _render(card["content"], {entity: "unknown"}, {entity: attrs})
    assert TITLES["en"]["payback_reason_no_realised_source"] in text


def test_payback_row_dutch_reason_and_unknown_code_fallback():
    boiler = "sensor.reg_payback_boiler"
    _, text = _nl_payback_text(
        {boiler: "unknown"},
        {
            boiler: {
                "unavailable_reason": "no_realised_source",
                "unavailable_reason_text": "English text.",
            }
        },
    )
    assert TITLES["nl"]["payback_reason_no_realised_source"] in text
    assert "English text." not in text
    _, other = _nl_payback_text(
        {boiler: "unknown"},
        {
            boiler: {
                "unavailable_reason": "sensor_specific",
                "unavailable_reason_text": "English text.",
            }
        },
    )
    assert "English text." in other


DAY = "sensor.reg_ng_net_return_today"
MONTH = "sensor.reg_ng_net_return_month"
_ATTRS = ("cash_result_eur", "soc_revaluation_eur", "net_incl_stored_value_eur")


def _net_return_card(language="en", period="today"):
    from custom_components.alpha_ems_manager.dashboard.titles import TITLES

    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language
    )
    header = "**" + TITLES[language][f"card_net_return_{period}"] + "**"
    return next(
        c
        for c in _view_cards(config, "financial")
        if c.get("type") == "markdown" and c["content"].startswith(header)
    )


def _net_return_today_card(language="en"):
    return _net_return_card(language, "today")


def test_net_return_today_card_shows_cash_stored_and_total():
    card = _net_return_today_card("nl")
    assert "name" not in card
    assert card["content"].startswith("**Nettorendement vandaag**\n\n")
    for attr in _ATTRS:
        assert f"state_attr('{DAY}', '{attr}')" in card["content"]
    assert "Opladen voor later is een kost vandaag, geen verlies." in card["content"]
    attrs = {
        DAY: {
            "cash_result_eur": -1.749,
            "soc_revaluation_eur": 2.5425,
            "net_incl_stored_value_eur": 0.7934,
            "incomplete_minutes": 0,
        }
    }
    text = _render(card["content"], {}, attrs)
    assert "-\u20ac 1,75 (voorlopig)" in text
    assert "\u20ac 2,54 (voorlopig)" in text
    assert "\u20ac 0,79 (voorlopig)" in text
    assert "EUR" not in text and "1.75" not in text


def test_net_return_today_card_shows_dash_when_unavailable():
    text = _render(_net_return_today_card("nl")["content"], {}, {})
    assert text.count(": \u2013") == 3
    assert "\u20ac" not in text


def test_net_return_month_card_shows_cash_stored_and_total():
    card = _net_return_card("nl", "month")
    assert "name" not in card
    assert card["content"].startswith("**Nettorendement deze maand**\n\n")
    assert "vandaag" not in card["content"]
    for attr in _ATTRS:
        assert f"state_attr('{MONTH}', '{attr}')" in card["content"]
    attrs = {
        MONTH: {
            "cash_result_eur": 1234.5,
            "soc_revaluation_eur": -2.5,
            "net_incl_stored_value_eur": 1232.0,
            "incomplete_minutes": 0,
        }
    }
    text = _render(card["content"], {}, attrs)
    assert "Gemeten geldstromen: \u20ac 1.234,50 (voorlopig)" in text
    assert "Waarde van de batterijlading: -\u20ac 2,50 (voorlopig)" in text
    assert "Totaal incl. opgeslagen waarde: \u20ac 1.232,00 (voorlopig)" in text


_PERIODS = pytest.param("today", id="day"), pytest.param("month", id="month")


@pytest.mark.parametrize("period", _PERIODS)
def test_net_return_card_real_zero_shows_provisional_zero(period):
    ent = DAY if period == "today" else MONTH
    attrs = {ent: dict.fromkeys(_ATTRS, 0.0) | {"incomplete_minutes": 0}}
    text = _render(_net_return_card("nl", period)["content"], {}, attrs)
    assert text.count("\u20ac 0,00 (voorlopig)") == 3
    assert "nog geen gemeten cijfers" not in text


@pytest.mark.parametrize("period", _PERIODS)
def test_net_return_card_zero_with_incomplete_minutes_shows_dash_and_reason(period):
    ent = DAY if period == "today" else MONTH
    attrs = {ent: dict.fromkeys(_ATTRS, 0) | {"incomplete_minutes": 15}}
    text = _render(_net_return_card("nl", period)["content"], {}, attrs)
    assert text.count("\u2013 nog geen gemeten cijfers") == 3
    assert "\u20ac" not in text


@pytest.mark.parametrize("period", _PERIODS)
def test_net_return_card_unknown_shows_dash(period):
    text = _render(_net_return_card("nl", period)["content"], {}, {})
    assert text.count(": \u2013") == 3
    assert "nog geen" not in text and "\u20ac" not in text


def test_net_return_cards_render_nl_and_en():
    nl = dict.fromkeys(_ATTRS, 1.5) | {"incomplete_minutes": 0}
    for period, ent in (("today", DAY), ("month", MONTH)):
        text = _render(_net_return_card("nl", period)["content"], {}, {ent: nl})
        assert "\u20ac 1,50 (voorlopig)" in text
        text = _render(_net_return_card("en", period)["content"], {}, {ent: nl})
        assert "\u20ac 1.50 (provisional)" in text


YEAR = "sensor.reg_ng_net_return_year"


def test_financial_view_has_day_and_year_markdown_cards_and_no_statistic_card():
    config = build_dashboard(FULL, registry_resolver(_all_present(), ENTRY_ID), "nl")
    cards = _view_cards(config, "financial")
    assert not [c for c in cards if c.get("type") == "statistic"]
    day = [
        c
        for c in cards
        if c.get("content", "").startswith("**Nettorendement vandaag**")
    ]
    year = [
        c
        for c in cards
        if c.get("content", "").startswith("**Nettorendement dit jaar**")
    ]
    assert len(day) == 1 and len(year) == 1
    assert "net_return_today_sentence" not in str(day)
    for attr in _ATTRS:
        assert f"state_attr('{YEAR}', '{attr}')" in year[0]["content"]


@pytest.mark.parametrize(
    ("language", "title", "amount"),
    [
        ("nl", "Nettorendement dit jaar", "-\u20ac 1,57"),
        ("en", "Net return this year", "-\u20ac 1.57"),
    ],
)
def test_year_net_return_card_shows_full_title_and_euro_notation(
    language, title, amount
):
    card = _net_return_card(language, "year")
    assert card["type"] == "markdown"
    attrs = {
        YEAR: {
            "cash_result_eur": -1.57,
            "soc_revaluation_eur": 0.0,
            "net_incl_stored_value_eur": -1.57,
            "incomplete_minutes": 0,
        }
    }
    text = _render(card["content"], {}, attrs)
    assert text.startswith(f"**{title}**")
    assert amount in text
    assert "EUR" not in text


def test_year_and_day_cards_show_the_same_amount_for_equal_attributes():
    values = {
        "cash_result_eur": -1.55,
        "soc_revaluation_eur": 0.0,
        "net_incl_stored_value_eur": -1.55,
        "incomplete_minutes": 0,
    }
    for language in ("nl", "en"):
        day = _render(_net_return_card(language, "today")["content"], {}, {DAY: values})
        year = _render(
            _net_return_card(language, "year")["content"], {}, {YEAR: values}
        )
        day_lines = [ln.split(": ", 1)[1] for ln in day.splitlines() if ": " in ln][:3]
        year_lines = [ln.split(": ", 1)[1] for ln in year.splitlines() if ": " in ln][
            :3
        ]
        assert day_lines == year_lines
        assert all(
            line.startswith("-\u20ac 1.55")
            or line.startswith("-\u20ac 1,55")
            or line.startswith("\u20ac 0")
            for line in year_lines
        )
    # the card names where the year figure comes from
    from custom_components.alpha_ems_manager.dashboard.titles import TITLES

    for language in ("nl", "en"):
        sentence = TITLES[language]["net_return_year_sentence"]
        assert sentence in _net_return_card(language, "year")["content"]


def test_year_net_return_card_is_omitted_without_the_entity():
    from custom_components.alpha_ems_manager.dashboard.titles import TITLES

    assert TITLES["nl"]["card_net_return_year"] == "Nettorendement dit jaar"
    assert TITLES["en"]["card_net_return_year"] == "Net return this year"
    present = [
        x for x in _all_present() if not x.unique_id.endswith("ng_net_return_year")
    ]
    full = _view_cards(
        build_dashboard(FULL, registry_resolver(_all_present(), ENTRY_ID), "en"),
        "financial",
    )
    config = build_dashboard(FULL, registry_resolver(present, ENTRY_ID), "en")
    cards = _view_cards(config, "financial")
    assert not [c for c in cards if c.get("type") == "statistic"]
    assert not [
        c for c in cards if c.get("content", "").startswith("**Net return this year**")
    ]
    assert len(cards) == len(full) - 1


def test_net_return_today_english_sentence_exists():
    from custom_components.alpha_ems_manager.dashboard.titles import TITLES

    assert "Charging for later is a cost today, not a loss." in str(TITLES["en"])


@pytest.mark.parametrize("language", ["en", "nl"])
def test_payback_boiler_card_shows_the_real_control_state(language):
    boiler = "sensor.reg_payback_boiler"
    content = _card(
        build_dashboard(FULL, registry_resolver(_all_present(), ENTRY_ID), language),
        TITLES[language]["card_payback"],
    )["content"]
    attrs = {
        "status": "not_applicable_shadow",
        "unavailable_reason": "no_realised_source",
    }
    states = {boiler: "not_applicable_shadow"}
    active = _render(content, states, {boiler: {**attrs, "control_state": "active"}})
    assert TITLES[language]["payback_control_active"] in active
    assert TITLES[language]["payback_control_shadow"] not in active
    assert "schaduw" not in active.lower()
    assert "shadow" not in active.lower()
    off = _render(content, states, {boiler: {**attrs, "control_state": "shadow"}})
    assert TITLES[language]["payback_control_shadow"] in off
    assert TITLES[language]["payback_control_active"] not in off
    idle = _render(
        content, states, {boiler: {**attrs, "control_state": "not_executed"}}
    )
    assert TITLES[language]["payback_control_not_executed"] in idle
    for reason in ("writer_never_ran", "restored_no_run"):
        never = _render(
            content,
            states,
            {
                boiler: {
                    **attrs,
                    "control_state": "not_executed",
                    "control_reason": reason,
                }
            },
        )
        assert TITLES[language]["payback_control_not_executed"] in never
    legionella = _render(
        content,
        states,
        {
            boiler: {
                **attrs,
                "control_state": "not_executed",
                "control_reason": "skipped",
                "control_detail": "legionella_run",
            }
        },
    )
    assert TITLES[language]["payback_control_skipped_legionella"] in legionella
    assert TITLES[language]["payback_control_not_executed"] not in legionella
    other_skip = _render(
        content,
        states,
        {
            boiler: {
                **attrs,
                "control_state": "not_executed",
                "control_reason": "skipped",
                "control_detail": "mode_not_active",
            }
        },
    )
    assert TITLES[language]["payback_control_not_executed"] in other_skip
    assert TITLES[language]["payback_control_active"] not in idle
    assert TITLES[language]["payback_control_shadow"] not in idle
    missing = _render(content, states, {boiler: attrs})
    assert TITLES[language]["payback_control_active"] not in missing
    assert TITLES[language]["payback_control_shadow"] not in missing


def test_payback_row_renders_the_shadow_state_as_the_reason_text():
    """#5313: the enum state never shows raw, a numeric state keeps 'years'."""
    boiler = "sensor.reg_payback_boiler"
    content = _card(_build(FULL), "Payback")["content"]
    shadow = _render(
        content,
        {boiler: "not_applicable_shadow"},
        {
            boiler: {
                "status": "not_applicable_shadow",
                "unavailable_reason": "no_realised_source",
                "unavailable_reason_text": "English fallback",
            }
        },
    )
    assert TITLES["en"]["payback_reason_no_realised_source"] in shadow
    assert "not_applicable_shadow" not in shadow
    numeric = _render(content, {boiler: "4.2"}, {boiler: {}})
    assert "4.2 years" in numeric
    unknown = _render(
        content,
        {boiler: "unknown"},
        {boiler: {"unavailable_reason": "no_realised_source"}},
    )
    assert TITLES["en"]["payback_reason_no_realised_source"] in unknown


ROI = "sensor.reg_battery_roi"
THROUGHPUT = "sensor.reg_battery_throughput"
CYCLES = "sensor.reg_ng_equivalent_cycles_today"


def _wear_card(language="nl", profile=FULL):
    from custom_components.alpha_ems_manager.dashboard.titles import TITLES

    config = build_dashboard(
        profile, registry_resolver(_all_present(profile), ENTRY_ID), language
    )
    title = TITLES[language]["card_battery_return_wear"]
    return next(
        (c for c in _view_cards(config, "financial") if c.get("title") == title),
        None,
    )


def test_battery_return_wear_card_renders_values_nl_and_en():
    states = {ROI: "12.34", THROUGHPUT: "1.2345", CYCLES: "0.1234"}
    nl = _wear_card("nl")
    assert nl["type"] == "markdown"
    assert "sensor." not in _render(nl["content"], states, {})
    text = _render(nl["content"], states, {})
    assert "**Terugverdiend:** 12,3 %" in text
    assert "**Doorvoer vandaag:** 1,234 kWh" in text
    assert "**Cycli vandaag:** 0,123 cycli" in text
    text = _render(_wear_card("en")["content"], states, {})
    assert "**Recovered:** 12.3 %" in text
    assert "**Throughput today:** 1.234 kWh" in text
    assert "**Cycles today:** 0.123 cycles" in text


def test_battery_return_wear_card_real_zero():
    states = {ROI: "0", THROUGHPUT: "0.0", CYCLES: "0"}
    text = _render(_wear_card("nl")["content"], states, {})
    assert "**Doorvoer vandaag:** 0,000 kWh" in text
    assert "**Cycli vandaag:** 0,000 cycli" in text
    assert "\u2013" not in text


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("no_day_data", "nog geen gegevens van vandaag"),
        ("no_usable_capacity", "geen bruikbare batterijcapaciteit bekend"),
        ("no_ledger_yet", "nog geen dagboek beschikbaar"),
        ("no_investment_configured", "geen investeringsbedrag ingesteld"),
        ("no_finalised_days", "nog geen afgesloten dagen"),
        (
            "no_finalised_days_in_accounting_period",
            "nog geen afgesloten dagen in deze boekperiode",
        ),
        ("battery_investment_not_configured", "geen batterij-investering ingesteld"),
    ],
)
@pytest.mark.parametrize("state", ["unknown", "unavailable"])
def test_battery_return_wear_card_unknown_with_reason(code, expected, state):
    states = {ROI: state, THROUGHPUT: state, CYCLES: state}
    attrs = {e: {"unavailable_reason": code} for e in states}
    text = _render(_wear_card("nl")["content"], states, attrs)
    assert text.count(f"\u2013 {expected}") == 3
    assert "unknown" not in text and "0,000" not in text


def test_battery_return_wear_card_unknown_without_reason():
    text = _render(_wear_card("nl")["content"], {}, {})
    assert text.count("\u2013 geen reden gemeld") == 3
    attrs = {
        e: {"unavailable_reason": "brand_new_code"} for e in (ROI, THROUGHPUT, CYCLES)
    }
    text = _render(_wear_card("nl")["content"], {}, attrs)
    assert text.count("\u2013 geen reden gemeld") == 3


def test_battery_return_wear_card_absent_without_battery():
    assert _wear_card("nl", InstallationProfile(has_battery=False)) is None


def _missing_days_text(
    language, days, total=None, omit=False, unfigured=None, unfigured_total=None
):
    config = build_dashboard(
        FULL, registry_resolver(_all_present(), ENTRY_ID), language=language
    )
    ent = "sensor.reg_net_return_after_wear"
    outer = next(
        c
        for c in _cards(config)
        if c.get("type") == "conditional"
        and "missing_days" in c["card"].get("content", "")
    )
    card = outer["card"]
    attrs = {} if omit else {"missing_days": days, "missing_days_total": total}
    if unfigured is not None:
        attrs["unfigured_days"] = unfigured
        attrs["unfigured_days_total"] = unfigured_total
    return card, _render(card["content"], {ent: "1"}, {ent: attrs}).strip()


@pytest.mark.parametrize(
    ("language", "days", "total", "expected"),
    [
        ("nl", [], 0, ""),
        ("nl", ["2026-12-16"], 1, "Geen dagcijfers voor 16-12"),
        ("nl", ["2026-12-16", "2026-12-20"], 2, "Geen dagcijfers voor 16-12 en 20-12"),
        (
            "nl",
            ["2026-12-16", "2026-12-17", "2026-12-20"],
            3,
            "Geen dagcijfers voor 16-12, 17-12 en 20-12",
        ),
        ("en", [], 0, ""),
        ("en", ["2026-12-16"], 1, "No day figures for 16-12"),
        ("en", ["2026-12-16", "2026-12-20"], 2, "No day figures for 16-12 and 20-12"),
    ],
)
def test_missing_days_line(language, days, total, expected):
    assert _missing_days_text(language, days, total)[1] == expected


@pytest.mark.parametrize(
    ("language", "tail"), [("nl", "en 3 andere"), ("en", "and 3 others")]
)
def test_missing_days_line_more_than_listed(language, tail):
    days = [f"2026-12-{d:02d}" for d in range(1, 9)]
    text = _missing_days_text(language, days, 11)[1]
    assert text.endswith(tail)
    assert "01-12, 02-12" in text and "08-12" in text


@pytest.mark.parametrize("language", ["nl", "en"])
def test_missing_days_line_empty_without_attribute(language):
    card, text = _missing_days_text(language, None, omit=True)
    assert text == ""
    assert "title" not in card


def test_missing_days_card_is_conditional_on_the_attribute():
    config = _build(FULL)
    outer = next(
        c
        for c in _cards(config)
        if c.get("type") == "conditional"
        and "missing_days" in c["card"].get("content", "")
    )
    entity = "sensor.reg_net_return_after_wear"
    assert outer["conditions"] == [
        {
            "condition": "or",
            "conditions": [
                {
                    "condition": "numeric_state",
                    "entity": entity,
                    "attribute": attribute,
                    "above": 0,
                }
                for attribute in ("missing_days_total", "unfigured_days_total")
            ],
        }
    ]


@pytest.mark.parametrize(
    ("language", "expected"),
    [("nl", "Geen dagcijfers voor 20-12"), ("en", "No day figures for 20-12")],
)
def test_missing_days_line_names_unfigured_day_alone(language, expected):
    text = _missing_days_text(
        language, [], 0, unfigured=["2026-12-20"], unfigured_total=1
    )
    assert text[1] == expected


def test_missing_days_line_merges_sorted_deduplicated():
    text = _missing_days_text(
        "nl",
        ["2026-12-16", "2026-12-20"],
        2,
        unfigured=["2026-12-18", "2026-12-20"],
        unfigured_total=2,
    )[1]
    # 3 distinct days listed, totals add up to 4 -> one other
    assert text == "Geen dagcijfers voor 16-12, 18-12, 20-12 en 1 andere"


def test_missing_days_line_others_uses_both_totals():
    days = [f"2026-12-{d:02d}" for d in range(1, 9)]
    text = _missing_days_text(
        "en", days, 8, unfigured=["2026-12-20"], unfigured_total=3
    )[1]
    assert text.endswith("and 2 others")
    assert "20-12" in text


def _fin_attr(_entity, name):
    """A filled attribute value by name: list, window, reason, day or number."""
    if name in ("window", "period"):
        return "2026-03-01/2026-03-31"
    if name in ("incomplete_day_details", "missing_days", "missing_dates"):
        return [{"reason": "measurement_gap"}]
    if name.endswith(("_reason", "_reason_code")) or name in (
        "status",
        "reconciliation_status",
    ):
        return "mismatch" if name == "reconciliation_status" else "no_day_data"
    if name.endswith("_regime"):
        return "netting_2026"
    if name.endswith("_text"):
        return "Some text"
    if name.endswith("_date") or name.endswith("_day"):
        return "2026-03-05"
    if name.endswith("days") or name.endswith("_minutes"):
        return 3
    return 1.5


#: Attribute/state sets a financial markdown card is rendered with.
_FIN_SOURCES = {
    "filled": (lambda e: "1.5", _fin_attr),
    "empty": (lambda e: "unknown", lambda e, n: None),
}

_FIN_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@pytest.mark.parametrize("mode", sorted(_FIN_SOURCES))
def test_dutch_financial_view_text_has_no_english_units_or_raw_text(mode):
    """#5548: no 'EUR', 'cycles', ISO date, friendly_name or None in nl cards."""
    from jinja2 import Environment

    config = build_dashboard(FULL, registry_resolver(_all_present(), ENTRY_ID), "nl")
    cards = [c for c in _view_cards(config, "financial") if "content" in c]
    assert len(cards) >= 7
    state, attr = _FIN_SOURCES[mode]
    env = Environment()
    env.globals["states"] = state
    env.globals["state_attr"] = attr
    for card in cards:
        text = env.from_string(card["content"]).render()
        where = card.get("title") or text[:30]
        for bad in (" EUR", "EUR ", "cycles", "friendly_name", "None", " years"):
            assert bad not in text, (where, bad)
        assert not _FIN_ISO_DATE.search(text), where
        assert not re.search(r"\d\.\d", text), (where, "decimal dot")


def test_payback_row_dutch_decimal_comma_english_keeps_the_dot():
    boiler = "sensor.reg_payback_boiler"
    for lang, expected in (("nl", "4,2 jaar"), ("en", "4.2 years")):
        config = build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), lang
        )
        title = TITLES[lang]["card_payback"]
        card = next(
            c for c in _view_cards(config, "financial") if c.get("title") == title
        )
        assert expected in _render(card["content"], {boiler: "4.2"}, {boiler: {}})


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_comparison_rows_have_no_bar_and_unbreakable_amounts(lang):
    attrs = {
        "month_net_return_eur": 7.5,
        "last_month_net_return_eur": 5,
        "month_solar_benefit_eur": 1,
        "last_month_solar_benefit_eur": 3,
        "month_battery_benefit_eur": 2,
        "last_month_battery_benefit_eur": 2,
        "month_feed_in_revenue_eur": None,
        "last_month_feed_in_revenue_eur": 4,
        "year_net_return_eur": -1234.5,
        "last_year_net_return_eur": 10,
    }
    text = _cmp_text(attrs, lang)
    assert "█" not in text and "▒" not in text
    amount = re.compile(r"[+\u2212]?€\u00a0[\d.,]+")
    seen = set()
    for line in text.splitlines():
        if not line.startswith("|") or "€" not in line:
            continue
        for cell in _cmp_cells(line)[1:]:
            if cell == DASH:
                continue
            assert amount.fullmatch(cell), cell
            assert not re.search(r"[ \t-]", cell), cell
            seen.add(cell[0])
    assert {"+", "\u2212", "€"} <= seen
    # a missing side keeps the en dash in the difference cell
    label = "Feed-in revenue" if lang == "en" else None
    if label:
        assert _cmp_cells(_cmp_rows(text, label)[0])[3] == DASH
