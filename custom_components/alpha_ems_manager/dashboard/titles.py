"""Card, view and dashboard titles of the generated dashboard (NL and EN).

Pure code, no Home Assistant imports: the generator also runs outside Home
Assistant (test harness, export), so the Home Assistant translation files are
not used. The language is ``hass.config.language``; anything other than
``nl`` falls back to ``en``.
"""

from __future__ import annotations

from collections.abc import Callable

DEFAULT_LANGUAGE = "en"

#: Looks up the title for a key.
TitleLookup = Callable[[str], str]

TITLES: dict[str, dict[str, str]] = {
    "nl": {
        "dashboard": "Alpha EMS",
        "view_plan": "Plan en beslissingen",
        "card_plan_decision": "Huidige beslissing",
        "card_plan_upcoming": "Volgende geplande acties",
        "plan_label_now": "Nu (dit kwartier)",
        "plan_action_hold": "Vasthouden (geen actie)",
        "card_plan_vs_executed": "Gepland en uitgevoerd per kwartier",
        "plan_vs_executed_quarter": "Kwartier",
        "plan_vs_executed_planned": "Gepland (kWh)",
        "plan_vs_executed_executed": "Uitgevoerd (kWh)",
        "plan_vs_executed_none": "Nog geen afgesloten kwartieren.",
        "plan_label_soc_expected": "verwachte SoC",
        "plan_label_reserve_floor": "Reserve",
        "card_plan_blocked": "Handel geblokkeerd",
        "card_plan_prices": "Prijzen en batterijvermogen",
        "plan_label_action": "Actie",
        "plan_label_alternative": "Beste alternatief",
        "plan_label_benefit": "Voordeel (schatting)",
        "plan_label_recovery_mode": "Herstelmodus",
        "plan_label_reserve_level": "Reserveniveau",
        "plan_label_level_source": "Bron van het niveau",
        "plan_label_decision_reason": "Reden van de beslissing",
        "plan_label_reserve_rule": "Regel die het niveau bepaalt",
        "card_reserve_floor": "Reservegrens en regel",
        "card_emergency_reserve": "Noodreserve",
        "card_reserve_status": "Status noodreserve",
        "reserve_row_level": "Niveau",
        "reserve_row_reason": "Reden",
        "reserve_row_guard": "Reservebewaking",
        "reserve_row_dispatch_mode": "Dispatchmodus",
        "reserve_floor_unavailable": (
            "**Geen reservegrens gemeld:** de beslissing heeft nog geen "
            "reserveniveau doorgegeven. Er is nu niets om te tonen."
        ),
        "plan_action_charge_grid": "Laden van het net",
        "plan_action_charge_pv": "Laden met zonnestroom",
        "plan_action_discharge": "Ontladen naar het huis",
        "plan_action_export": "Terugleveren",
        "plan_action_self_consume": "Batterij dekt huisverbruik",
        "plan_no_actions": "Geen acties gepland.",
        "plan_blocked_warning": (
            "**Geen handel:** de tarieven zijn niet bevestigd. De batterij "
            "koopt en verkoopt niet tot u de tarieven bevestigt. Zie de "
            "reparatiemelding van Alpha EMS Manager."
        ),
        "card_fallback_active": "Veilige terugvalstand actief",
        "fallback_active_text": (
            "**Tarieven niet bevestigd:** de veilige terugvalstand is actief. "
            "Bevestig de tarieven op de economie-opties pagina van Alpha EMS "
            "Manager."
        ),
        "fallback_label_status": "Tariefstatus",
        "fallback_label_reasons": "Redenen",
        "fallback_label_behaviour": "Veilig gedrag",
        "view_flows": "Energiestromen",
        "view_expectations": "Verwachtingen",
        "view_solar": "Zon",
        "view_battery": "Batterijplan",
        "view_ev": "EV's en laadplan",
        "view_thermal": "Verwarmen, koelen en warm water",
        "view_prices": "Koop- en verkoopmomenten",
        "view_financial": "Financieel resultaat",
        "view_reserve": "Reserve en storingen",
        "view_learning": "Leren en voorspelkwaliteit",
        "view_devices": "Apparaten per ruimte",
        "devices_no_area": "Geen ruimte",
        "device_function_unknown": "Functie onbekend of onzeker",
        "function_boiler": "Boiler",
        "function_ev_charger": "Laadpaal",
        "function_air_conditioner": "Airco",
        "function_heat_pump": "Warmtepomp",
        "function_washing_machine": "Wasmachine",
        "function_dryer": "Droger",
        "function_dishwasher": "Vaatwasser",
        "view_status": "Systeemstatus",
        "card_power_flows": "Gemeten: vermogensstromen",
        "card_battery": "Gemeten: batterijlading",
        "card_expected_today_tomorrow": "Verwacht vandaag en morgen",
        "card_energy_expectation": "Energieverwachting",
        "energy_col_rest_of_today": "Rest van vandaag",
        "energy_col_tomorrow": "Morgen",
        "energy_col_horizon": "Horizon",
        "energy_row_pv": "Zon (kWh)",
        "energy_row_house": "Huis (kWh)",
        "energy_row_charge": "Laden (kWh)",
        "energy_row_discharge": "Ontladen (kWh)",
        "energy_row_import": "Import (kWh)",
        "energy_row_export": "Export (kWh)",
        "energy_row_cost": "Kosten (EUR)",
        "energy_horizon_start": "Horizon start",
        "energy_horizon_end": "Horizon einde",
        "energy_prices_estimated_from": "Prijzen geschat vanaf",
        "card_solar_production": "Gemeten: zonneproductie",
        "card_solar_forecast": "Verwacht: zonneproductie",
        "note_source_unavailable": (
            "**Geen gegevens:** de bron voor dit onderdeel meldt "
            "'onbekend' of 'niet beschikbaar'. Er is nu niets om te tonen."
        ),
        "card_battery_plan": "Gepland: batterijplan",
        "card_battery_soc_measured": "Gemeten: batterijlading (SoC)",
        "card_battery_power_planned": "Gepland: batterijvermogen",
        "card_ev_status": "Status: EV laden",
        "card_ev_charge_plan": "Gepland: EV-laadplan",
        "card_ev_expected_cost": "Verwacht: EV-laadkosten",
        "card_expected_demand": "Verwachte vraag",
        "card_boiler": "Boiler: temperatuur en volgende legionellarun",
        "card_boiler_plan": "Gepland: boilerplan",
        "boiler_day_today": "Vandaag",
        "boiler_day_tomorrow": "Morgen",
        "boiler_reason_sun": "zon",
        "boiler_reason_cheap_hour": "goedkoop uur",
        "boiler_reason_legionella": "legionellarun",
        "boiler_no_heating": "geen verwarming gepland",
        "boiler_label_planned": "Verwachte vraag vandaag",
        "boiler_label_actual": "werkelijk tot nu toe",
        "card_prices_start_advice": "Prijzen en startadvies",
        "card_prices": "Prijzen",
        "card_price_source_note": (
            "**Let op:** een deel van de prijzen is een lokale prognose en "
            "geen bevestigde handelsprijs."
        ),
        "card_net_return_today": "Nettorendement vandaag",
        "card_net_return_month": "Nettorendement deze maand",
        "card_battery_return_wear": "Batterijrendement en slijtage",
        "card_recovery": "Herstel en reserve",
        "recovery_reserve_off": "**Noodreserve uit:** er is geen reserve gereserveerd.",
        "recovery_reserve_armed": (
            "**Noodreserve aan, niet verhoogd:** de reserve staat klaar maar is "
            "nu niet opgehoogd."
        ),
        "recovery_reserve_raised": (
            "**Noodreserve verhoogd:** het getoonde niveau is de hogere "
            "reservegrens en de bron noemt de reserve."
        ),
        "card_net_return_savings": "Nettorendement na slijtage en besparing",
        "card_payback": "Terugverdientijd",
        "payback_total": "Totaal",
        "payback_battery": "Batterij",
        "payback_boiler": "Boiler",
        "payback_pv": "Zonnepanelen",
        "payback_heat_pump": "Warmtepomp",
        "payback_years": "jaar",
        "payback_no_reason": "Niet te berekenen (geen reden gemeld)",
        "card_outage_management": "Storingsbeheer",
        "card_learning": "Leren",
        "learning_reliability": "Betrouwbaarheid voorspelling",
        "learning_no_reason": "Nog geen waarde (geen reden gemeld)",
        "card_system_status": "Systeemstatus en problemen",
    },
    "en": {
        "dashboard": "Alpha EMS",
        "view_plan": "Plan and decisions",
        "card_plan_decision": "Current decision",
        "card_plan_upcoming": "Next planned actions",
        "plan_label_now": "Now (this quarter)",
        "plan_action_hold": "Hold (no action)",
        "card_plan_vs_executed": "Planned and executed per quarter",
        "plan_vs_executed_quarter": "Quarter",
        "plan_vs_executed_planned": "Planned (kWh)",
        "plan_vs_executed_executed": "Executed (kWh)",
        "plan_vs_executed_none": "No closed quarters yet.",
        "plan_label_soc_expected": "expected SoC",
        "plan_label_reserve_floor": "Reserve",
        "card_plan_blocked": "Trading blocked",
        "card_plan_prices": "Prices and battery power",
        "plan_label_action": "Action",
        "plan_label_alternative": "Best alternative",
        "plan_label_benefit": "Benefit (estimate)",
        "plan_label_recovery_mode": "Recovery mode",
        "plan_label_reserve_level": "Reserve level",
        "plan_label_level_source": "Level source",
        "plan_label_decision_reason": "Decision reason",
        "plan_label_reserve_rule": "Rule that set the level",
        "card_reserve_floor": "Reserve floor and rule",
        "card_emergency_reserve": "Emergency reserve",
        "card_reserve_status": "Emergency reserve status",
        "reserve_row_level": "Level",
        "reserve_row_reason": "Reason",
        "reserve_row_guard": "Reserve guard",
        "reserve_row_dispatch_mode": "Dispatch mode",
        "reserve_floor_unavailable": (
            "**No reserve floor reported:** the decision has not passed on a "
            "reserve level yet. There is nothing to show now."
        ),
        "plan_action_charge_grid": "Charge from grid",
        "plan_action_charge_pv": "Charge from solar",
        "plan_action_discharge": "Discharge to the house",
        "plan_action_export": "Export",
        "plan_action_self_consume": "Battery covers house load",
        "plan_no_actions": "No actions planned.",
        "plan_blocked_warning": (
            "**Not trading:** the tariffs are not confirmed. The battery will "
            "not buy or sell until you confirm the tariffs. See the repair "
            "notice of Alpha EMS Manager."
        ),
        "card_fallback_active": "Safe fallback active",
        "fallback_active_text": (
            "**Tariffs not confirmed:** the safe fallback is active. Confirm "
            "the tariffs on the economics options page of Alpha EMS Manager."
        ),
        "fallback_label_status": "Tariff status",
        "fallback_label_reasons": "Reasons",
        "fallback_label_behaviour": "Safe behaviour",
        "view_flows": "Energy flows",
        "view_expectations": "Expectations",
        "view_solar": "Solar",
        "view_battery": "Battery plan",
        "view_ev": "EVs and charge plan",
        "view_thermal": "Heating, cooling and hot water",
        "view_prices": "Buy and sell moments",
        "view_financial": "Financial result",
        "view_reserve": "Reserve and outages",
        "view_learning": "Learning and forecast quality",
        "view_devices": "Devices by area",
        "devices_no_area": "No area",
        "device_function_unknown": "Function unknown or uncertain",
        "function_boiler": "Boiler",
        "function_ev_charger": "EV charger",
        "function_air_conditioner": "Air conditioner",
        "function_heat_pump": "Heat pump",
        "function_washing_machine": "Washing machine",
        "function_dryer": "Dryer",
        "function_dishwasher": "Dishwasher",
        "view_status": "System status",
        "card_power_flows": "Measured: power flows",
        "card_battery": "Measured: battery charge",
        "card_expected_today_tomorrow": "Expected today and tomorrow",
        "card_energy_expectation": "Energy expectation",
        "energy_col_rest_of_today": "Rest of today",
        "energy_col_tomorrow": "Tomorrow",
        "energy_col_horizon": "Horizon",
        "energy_row_pv": "PV (kWh)",
        "energy_row_house": "House (kWh)",
        "energy_row_charge": "Charge (kWh)",
        "energy_row_discharge": "Discharge (kWh)",
        "energy_row_import": "Import (kWh)",
        "energy_row_export": "Export (kWh)",
        "energy_row_cost": "Cost (EUR)",
        "energy_horizon_start": "Horizon start",
        "energy_horizon_end": "Horizon end",
        "energy_prices_estimated_from": "Prices estimated from",
        "card_solar_production": "Measured: solar production",
        "card_solar_forecast": "Forecast: solar production",
        "note_source_unavailable": (
            "**No data:** the source for this part reports 'unknown' or "
            "'unavailable'. There is nothing to show right now."
        ),
        "card_battery_plan": "Planned: battery plan",
        "card_battery_soc_measured": "Measured: battery charge (SoC)",
        "card_battery_power_planned": "Planned: battery power",
        "card_ev_status": "Status: EV charging",
        "card_ev_charge_plan": "Planned: EV charge plan",
        "card_ev_expected_cost": "Expected: EV charging cost",
        "card_expected_demand": "Expected demand",
        "card_boiler": "Boiler: temperature and next legionella run",
        "card_boiler_plan": "Planned: boiler plan",
        "boiler_day_today": "Today",
        "boiler_day_tomorrow": "Tomorrow",
        "boiler_reason_sun": "sun",
        "boiler_reason_cheap_hour": "cheap hour",
        "boiler_reason_legionella": "legionella run",
        "boiler_no_heating": "no heating planned",
        "boiler_label_planned": "Expected demand today",
        "boiler_label_actual": "actual so far",
        "card_prices_start_advice": "Prices and start advice",
        "card_prices": "Prices",
        "card_price_source_note": (
            "**Note:** some of the prices are a local forecast, not a "
            "confirmed trading price."
        ),
        "card_net_return_today": "Net return today",
        "card_net_return_month": "Net return this month",
        "card_battery_return_wear": "Battery return and wear",
        "card_recovery": "Recovery and reserve",
        "recovery_reserve_off": "**Emergency reserve off:** no reserve is held back.",
        "recovery_reserve_armed": (
            "**Emergency reserve on, not raised:** the reserve is armed but "
            "not raised right now."
        ),
        "recovery_reserve_raised": (
            "**Emergency reserve raised:** the level shown is the higher "
            "reserve floor and the source names the reserve."
        ),
        "card_net_return_savings": "Net return after wear and savings",
        "card_payback": "Payback",
        "payback_total": "Total",
        "payback_battery": "Battery",
        "payback_boiler": "Boiler",
        "payback_pv": "Solar panels",
        "payback_heat_pump": "Heat pump",
        "payback_years": "years",
        "payback_no_reason": "Cannot be computed (no reason reported)",
        "card_outage_management": "Outage management",
        "card_learning": "Learning",
        "learning_reliability": "Forecast reliability",
        "learning_no_reason": "No value yet (no reason reported)",
        "card_system_status": "System status and problems",
    },
}


def normalize_language(language: str | None) -> str:
    """Return ``nl`` or ``en`` for a Home Assistant language code (``nl-BE`` too)."""
    base = (language or "").strip().lower().replace("_", "-").split("-")[0]
    return base if base in TITLES else DEFAULT_LANGUAGE


def title_lookup(language: str | None) -> TitleLookup:
    """Return the title lookup for ``language`` (unknown language: English)."""
    table = TITLES[normalize_language(language)]
    return table.__getitem__
