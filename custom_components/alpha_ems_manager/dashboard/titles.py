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

#: Closed codes of ``executed_reason`` the decision card translates when the
#: executed action differs from the planned one (display only).
DECISION_NOT_EXECUTABLE_CODES: tuple[str, ...] = (
    "hold_not_executable",
    "charge_tail_running",
    "hold_by_reserve",
    "hold_readback_unconfirmed",
)
#: Reason codes the decision card can show (``decision_reason_<code>`` titles).
#: Codes from ``decision_benefit.py`` and ``ems/tariffs/assessment.py``, plus
#: ``held_at_reserve`` (the boolean attribute, which wins over ``reasons``).
DECISION_REASON_CODES: tuple[str, ...] = (
    "held_at_reserve",
    "no_alternative",
    "chosen_worse_than_alternative",
    "clamped_solver_tolerance",
    "recovery_charge",
    "no_cost_input",
    "no_hold_run_value",
    "missing_energy_tax",
    "missing_vat",
    "unconfirmed_supplier_profile",
    "no_tariff_options",
    "import_equals_export",
    "no_profile_for_quarter",
    "no_profile_for_date",
    "no_supplier_profile",
    "profile_needs_confirmation",
)

TITLES: dict[str, dict[str, str]] = {
    "nl": {
        "dashboard": "Alpha EMS",
        "view_plan": "Plan en beslissingen",
        "card_plan_decision": "Huidige beslissing",
        "card_plan_upcoming": "Volgende geplande acties",
        "plan_label_now": "Nu (dit kwartier)",
        "plan_action_hold": "Vasthouden (geen actie)",
        "decision_action_hold": "Vasthouden",
        "decision_action_charge": "Laden",
        "decision_action_discharge": "Ontladen",
        "decision_action_curtail": "Zonnestroom begrenzen",
        "decision_action_self_consume": "Batterij dekt huisverbruik",
        "decision_action_native": "Eigen modus omvormer",
        "decision_action_export": "Terugleveren",
        "decision_full_attr": "text_full_nl",
        "card_plan_vs_executed": "Gepland en uitgevoerd per kwartier",
        "plan_vs_executed_quarter": "Kwartier",
        "plan_vs_executed_planned": "Gepland (kWh)",
        "plan_vs_executed_executed": "Uitgevoerd (kWh)",
        "plan_vs_executed_none": "Nog geen afgesloten kwartieren.",
        "plan_label_soc_expected": "verwachte SoC",
        "plan_label_reserve_floor": "Planondergrens",
        "card_plan_blocked": "Handel geblokkeerd",
        "card_plan_prices": "Prijzen en batterijvermogen",
        "plan_label_action": "Actie",
        "plan_label_alternative": "Beste alternatief",
        "plan_label_benefit": "Voordeel (schatting)",
        "plan_label_recovery_mode": "Herstelmodus",
        "plan_label_reserve_level": "Reserveniveau",
        "plan_label_level_source": "Bron van het niveau",
        "plan_label_decision_reason": "Reden van de beslissing",
        "decision_not_calculated": "niet berekend",
        "decision_reason_other": "geen reden gemeld",
        "decision_executed_prefix": "vasthouden kan nu niet, omdat",
        "decision_planned_line": "Gepland:",
        "decision_not_executable_reason_hold_not_executable": (
            "de reserve onder de huidige lading staat"
        ),
        "decision_not_executable_reason_charge_tail_running": (
            "de vorige laadopdracht nog loopt"
        ),
        "decision_not_executable_reason_hold_by_reserve": (
            "de reserve de batterij vasthoudt"
        ),
        "decision_not_executable_reason_hold_readback_unconfirmed": (
            "de reserve nog niet is teruggelezen"
        ),
        "decision_reason_held_at_reserve": "batterij op reserve gehouden",
        "decision_reason_no_alternative": "geen alternatief om mee te vergelijken",
        "decision_reason_chosen_worse_than_alternative": (
            "gekozen optie is duurder dan het alternatief"
        ),
        "decision_reason_clamped_solver_tolerance": "verschil binnen rekentolerantie",
        "decision_reason_recovery_charge": "herstellading",
        "decision_reason_no_cost_input": "geen kostengegevens",
        "decision_reason_no_hold_run_value": "geen waarde voor de wachtkwartieren",
        "decision_reason_missing_energy_tax": "energiebelasting ontbreekt",
        "decision_reason_missing_vat": "btw ontbreekt",
        "decision_reason_unconfirmed_supplier_profile": (
            "leverancierprofiel niet bevestigd"
        ),
        "decision_reason_no_tariff_options": "geen tariefopties",
        "decision_reason_import_equals_export": "invoer- en terugleverprijs gelijk",
        "decision_reason_no_profile_for_quarter": "geen profiel voor dit kwartier",
        "decision_reason_no_profile_for_date": "geen profiel voor deze datum",
        "decision_reason_no_supplier_profile": "geen leverancierprofiel",
        "decision_reason_profile_needs_confirmation": "profiel moet bevestigd worden",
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
        "plan_action_export": "Terugleveren (batterij-ontlading)",
        "plan_action_self_consume": "Batterij dekt huisverbruik",
        "plan_no_actions": "Geen acties gepland.",
        "plan_blocked_warning": (
            "**Geen handel:** de tarieven zijn niet bevestigd. De batterij "
            "koopt en verkoopt niet tot u de tarieven bevestigt. Zie de "
            "reparatiemelding van Alpha EMS Manager."
        ),
        "card_fallback_active": "Veilige terugvalstand",
        "fallback_active_text": (
            "**Tarieven niet bevestigd:** de veilige terugvalstand is actief. "
            "Bevestig de tarieven op de economie-opties pagina van Alpha EMS "
            "Manager."
        ),
        "fallback_label_status": "Tariefstatus",
        "fallback_label_reasons": "Redenen",
        "fallback_label_behaviour": "Veilig gedrag",
        "fallback_inactive_text": "Niet actief: de tarieven zijn bevestigd.",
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
        "card_expected_ev": "Verwachte EV-lading",
        "expected_ev_today": "EV-lading vandaag",
        "expected_ev_tomorrow": "EV-lading morgen",
        "expected_ev_no_reason": "Niet berekend (geen reden gemeld)",
        "expected_ev_source_plan": "EMS-planning",
        "expected_ev_source_user_set": "ingesteld door gebruiker",
        "expected_ev_source_history": "prognose uit eerder gedrag",
        "card_energy_expectation": "Energieverwachting",
        "energy_col_rest_of_today": "Rest van vandaag",
        "energy_col_tomorrow": "Morgen",
        "energy_col_horizon": "Horizon",
        "energy_row_pv": "Zon (kWh)",
        "energy_row_house": "Huis (kWh)",
        "energy_row_charge": "Laden (kWh)",
        "energy_row_discharge": "Ontladen (kWh)",
        "energy_row_import": "Import (kWh)",
        "energy_row_export": "Netto export (kWh)",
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
        "card_ev_plan_status": "Status: EV-plan",
        "ev_row_charge_plan": "Laadplan",
        "ev_row_soc": "Verwachte SoC bij vertrek",
        "ev_row_cost": "Verwachte kosten",
        "ev_row_need": "Verwachte EV-behoefte",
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
        "net_return_today_cash": "Gemeten geldstromen",
        "net_return_today_stored": "Waarde van de batterijlading",
        "net_return_today_total": "Totaal incl. opgeslagen waarde",
        "net_return_today_sentence": (
            "Opladen voor later is een kost vandaag, geen verlies."
        ),
        "card_net_return_month": "Nettorendement deze maand",
        "card_net_return_year": "Nettorendement dit jaar",
        "net_return_month_cash": "Gemeten geldstromen",
        "net_return_month_stored": "Waarde van de batterijlading",
        "net_return_month_total": "Totaal incl. opgeslagen waarde",
        "net_return_year_cash": "Gemeten geldstromen",
        "net_return_year_stored": "Waarde van de batterijlading",
        "net_return_year_total": "Totaal incl. opgeslagen waarde",
        "net_return_year_sentence": (
            "Jaartotaal van de afgesloten dagen plus de lopende dag, uit "
            "dezelfde bron als de kaart Nettorendement vandaag."
        ),
        "net_return_no_figures": "nog geen gemeten cijfers",
        "card_battery_return_wear": "Batterijrendement en slijtage",
        "bw_recovered": "Terugverdiend",
        "bw_throughput": "Doorvoer vandaag",
        "bw_cycles": "Cycli vandaag",
        "bw_unit_kwh": "kWh",
        "bw_unit_cycles": "cycli",
        "bw_no_reason": "geen reden gemeld",
        "bw_reason_no_day_data": "nog geen gegevens van vandaag",
        "bw_reason_no_usable_capacity": "geen bruikbare batterijcapaciteit bekend",
        "bw_reason_no_ledger_yet": "nog geen dagboek beschikbaar",
        "bw_reason_no_investment_configured": "geen investeringsbedrag ingesteld",
        "bw_reason_no_finalised_days": "nog geen afgesloten dagen",
        "bw_reason_no_finalised_days_in_accounting_period": "nog geen afgesloten dagen in deze boekperiode",  # noqa: E501
        "bw_reason_battery_investment_not_configured": "geen batterij-investering ingesteld",  # noqa: E501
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
        "card_six_figures": "Zes cijfers apart",
        "card_comparison": "Vergelijking maand en jaar",
        "cmp_difference": "Verschil",
        "six_period_today": "Vandaag",
        "six_period_yesterday": "Gisteren",
        "six_period_month": "Deze maand",
        "six_period_last_month": "Vorige maand",
        "six_period_year": "Dit jaar",
        "six_period_last_year": "Vorig jaar",
        "six_period_lifetime": "Sinds start",
        "six_not_final": "(voorlopig)",
        "six_days_of": "{n} van {m} dagen",
        "six_col_figure": "Cijfer",
        "six_col_amount": "Bedrag",
        "six_col_days": "Dagen",
        "six_regime_netting_2026": "salderen 2026",
        "six_regime_post_netting_2027": "na salderen",
        "six_today_definition": (
            "Vandaag is voorlopig en is het kasresultaat na slijtage, zonder "
            "waardering van de opgeslagen energie; de kaart Nettorendement "
            "vandaag toont die waardering apart."
        ),
        "six_regime_note": (
            "Vorige maand, vorig jaar en sinds start tonen de waarde van één "
            "regime, met het regime tussen haakjes; die perioden vallen onder één "
            "regeling en worden niet samengeteld."
        ),
        "six_reason_not_sealed_yet": (
            "Vandaag: nog niet afgesloten, geen waarde geraden"
        ),
        "six_reason_no_sealed_day": "Geen afgesloten dag in deze periode",
        "six_reason_no_value": "Geen waarde beschikbaar",
        "six_reason_unmapped": "Reden onbekend",
        "six_reason_missing_input": "Ontbrekende invoer: {label}",
        "six_gap_line": "{input} niet beschikbaar van {first} tot {last}",
        "six_gap_input_bill_saving_eur": "Gegevens over de rekening",
        "six_gap_input_wear_cost_eur": "Slijtagegegevens",
        "six_gap_input_net_return_eur": "Gegevens over rekening en slijtage",
        "six_gap_input_solar_benefit_eur": "Zonnegegevens",
        "six_gap_input_battery_benefit_eur": "Batterijgegevens",
        "six_gap_input_ems_extra_eur": "Gegevens voor de vergelijking met de EMS",
        "six_gap_input_feed_in_revenue_eur": "Terugleveringsgegevens",
        "six_gap_input_battery_loss_eur": "Gegevens over batterijverlies",
        "number_locale": "nl",
        "six_section_realised": "Gerealiseerd (gemeten, geld)",
        "six_section_realised_explain": (
            "Gemeten geld: besparing op de rekening, terugleververgoeding en "
            "slijtagekosten. Nettorendement = besparing op de rekening min "
            "slijtagekosten."
        ),
        "six_section_theoretical": "Theoretisch (berekend)",
        "six_section_theoretical_explain": (
            "Elk cijfer vergelijkt met een referentiescenario, dus geen ervan "
            "is gerealiseerd geld en ze worden niet opgeteld."
        ),
        "six_feed_in_revenue_eur": "Terugleververgoeding",
        "six_battery_loss_eur": (
            "Batterijverlies (al verwerkt in besparing, behalve slijtage)"
        ),
        "six_bill_saving_eur": "Besparing op de rekening",
        "six_wear_cost_eur": "Slijtagekosten",
        "six_net_return_eur": "Nettorendement",
        "six_solar_benefit_eur": "Voordeel zonnepanelen",
        "six_battery_benefit_eur": "Voordeel batterij",
        "six_ems_extra_eur": "Extra door EMS",
        "card_payback": "Terugverdientijd",
        "payback_total": "Totaal",
        "payback_battery": "Batterij",
        "payback_boiler": "Boiler",
        "payback_pv": "Zonnepanelen",
        "payback_heat_pump": "Warmtepomp",
        "payback_years": "jaar",
        "card_investment_pv": "Investering: Zonnepanelen",
        "card_investment_battery": "Investering: Batterij",
        "card_investment_boiler": "Investering: Boiler",
        "invest_total": "Totale investering",
        "invest_realised": "Gerealiseerd",
        "invest_forecast": "Prognose",
        "invest_net_saving": "Netto besparing",
        "invest_recovered": "Terugverdiend",
        "invest_annual_return": "Jaarlijks rendement",
        "invest_remaining": "Resterende terugverdientijd",
        "savings_window_days": "{from} t/m {to}, {days} dagen",
        "savings_label_net": "Netto na slijtage",
        "savings_label_no_battery": "Besparing t.o.v. geen batterij (bruto)",
        "savings_label_self_consumption": "Besparing t.o.v. eigen verbruik",
        "savings_missing_days": "Geen dagcijfers voor {dates}",
        "missing_days_and": "en",
        "missing_days_others": "andere",
        "savings_no_value": "Geen waarde of geen venster beschikbaar",
        "savings_not_reconciled": "Niet afgestemd met de dagrijen",
        "payback_no_reason": "Niet te berekenen (geen reden gemeld)",
        "payback_control": "Besturing boiler",
        "payback_control_active": "Aangestuurd",
        "payback_control_shadow": "Schaduwmodus",
        "payback_control_skipped_legionella": "Overgeslagen (legionellarun)",
        "payback_control_not_executed": "Niet uitgevoerd: de boilerregeling heeft nog niets geschreven",  # noqa: E501
        "payback_reason_no_investment_configured": "Er is geen investeringsbedrag ingesteld, dus er is geen rendement om te tonen.",  # noqa: E501
        "payback_reason_no_realised_benefit": "Er is nog geen voordeel gerealiseerd, dus er is geen terugverdientijd om te tonen.",  # noqa: E501
        "payback_reason_battery_investment_not_configured": "Er is geen batterij-investering ingesteld en de optie om die te eisen staat aan, dus er is geen rendement of terugverdientijd om te tonen.",  # noqa: E501
        "payback_reason_no_realised_source": "Nog geen gemeten besparing voor dit apparaat, dus er is nog geen terugverdientijd om te tonen.",  # noqa: E501
        "payback_reason_insufficient_history": "Er zijn minder dan 30 volledige dagen gemeten rendement, dus er is nog geen terugverdientijd om te tonen.",  # noqa: E501
        "payback_complete_days": "@CD@ van @ND@ dagen met minstens 95% dekking",
        "payback_incomplete_measurement_gap": "even geen meting (bijv. na herstart)",
        "payback_incomplete_before_first_refresh": "vóór de eerste meting",
        "payback_incomplete_unpriced_quarter": "kwartier zonder prijs",
        "payback_incomplete_unattributed": "reden niet bekend",
        "card_outage_management": "Storingsbeheer",
        "card_learning": "Leren",
        "learning_reliability": "Betrouwbaarheid voorspelling",
        "learning_no_reason": "Nog geen waarde (geen reden gemeld)",
        "card_system_status": "Systeemstatus en problemen",
        "value_normal": "Normaal",
        "value_winter": "Winter",
        "value_elevated": "Verhoogd",
        "value_storm": "Storm",
        "value_announced": "Aangekondigd",
        "value_elevated_risk": "Verhoogd risico",
        "value_outage_imminent": "Storing op komst",
        "value_fresh": "Actueel",
        "value_last_good": "Laatst bekende goede waarde",
        "value_fallback": "Terugvalwaarde",
        "value_hold": "Vasthouden",
        "value_charge_cheap_vs_future": "Laden: goedkoop nu, duur later",
        "plan_label_reserve_readback": "Reserve (omvormer)",
        "plan_label_reserve_emergency": "Noodreserve",
        "plan_label_write_floor": "Schrijfondergrens",
    },
    "en": {
        "dashboard": "Alpha EMS",
        "view_plan": "Plan and decisions",
        "card_plan_decision": "Current decision",
        "card_plan_upcoming": "Next planned actions",
        "plan_label_now": "Now (this quarter)",
        "plan_action_hold": "Hold (no action)",
        "decision_action_hold": "Hold",
        "decision_action_charge": "Charge",
        "decision_action_discharge": "Discharge",
        "decision_action_curtail": "Curtail solar",
        "decision_action_self_consume": "Battery covers house load",
        "decision_action_native": "Inverter own mode",
        "decision_action_export": "Export",
        "decision_full_attr": "text_full_en",
        "card_plan_vs_executed": "Planned and executed per quarter",
        "plan_vs_executed_quarter": "Quarter",
        "plan_vs_executed_planned": "Planned (kWh)",
        "plan_vs_executed_executed": "Executed (kWh)",
        "plan_vs_executed_none": "No closed quarters yet.",
        "plan_label_soc_expected": "expected SoC",
        "plan_label_reserve_floor": "Plan floor",
        "card_plan_blocked": "Trading blocked",
        "card_plan_prices": "Prices and battery power",
        "plan_label_action": "Action",
        "plan_label_alternative": "Best alternative",
        "plan_label_benefit": "Benefit (estimate)",
        "plan_label_recovery_mode": "Recovery mode",
        "plan_label_reserve_level": "Reserve level",
        "plan_label_level_source": "Level source",
        "plan_label_decision_reason": "Decision reason",
        "decision_not_calculated": "not calculated",
        "decision_reason_other": "no reason reported",
        "decision_executed_prefix": "holding is not possible now, because",
        "decision_planned_line": "Planned:",
        "decision_not_executable_reason_hold_not_executable": (
            "the reserve is below the current charge"
        ),
        "decision_not_executable_reason_charge_tail_running": (
            "the previous charge command is still running"
        ),
        "decision_not_executable_reason_hold_by_reserve": (
            "the reserve holds the battery"
        ),
        "decision_not_executable_reason_hold_readback_unconfirmed": (
            "the reserve read-back is not confirmed yet"
        ),
        "decision_reason_held_at_reserve": "battery held at the reserve",
        "decision_reason_no_alternative": "no alternative to compare with",
        "decision_reason_chosen_worse_than_alternative": (
            "chosen option is worse than the alternative"
        ),
        "decision_reason_clamped_solver_tolerance": (
            "difference within solver tolerance"
        ),
        "decision_reason_recovery_charge": "recovery charge",
        "decision_reason_no_cost_input": "no cost input",
        "decision_reason_no_hold_run_value": "no value for the hold quarters",
        "decision_reason_missing_energy_tax": "energy tax missing",
        "decision_reason_missing_vat": "VAT missing",
        "decision_reason_unconfirmed_supplier_profile": (
            "supplier profile not confirmed"
        ),
        "decision_reason_no_tariff_options": "no tariff options",
        "decision_reason_import_equals_export": "import price equals export price",
        "decision_reason_no_profile_for_quarter": "no profile for this quarter",
        "decision_reason_no_profile_for_date": "no profile for this date",
        "decision_reason_no_supplier_profile": "no supplier profile",
        "decision_reason_profile_needs_confirmation": "profile needs confirmation",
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
        "plan_action_export": "Export (battery discharge)",
        "plan_action_self_consume": "Battery covers house load",
        "plan_no_actions": "No actions planned.",
        "plan_blocked_warning": (
            "**Not trading:** the tariffs are not confirmed. The battery will "
            "not buy or sell until you confirm the tariffs. See the repair "
            "notice of Alpha EMS Manager."
        ),
        "card_fallback_active": "Safe fallback",
        "fallback_active_text": (
            "**Tariffs not confirmed:** the safe fallback is active. Confirm "
            "the tariffs on the economics options page of Alpha EMS Manager."
        ),
        "fallback_label_status": "Tariff status",
        "fallback_label_reasons": "Reasons",
        "fallback_label_behaviour": "Safe behaviour",
        "fallback_inactive_text": "Not active: the tariffs are confirmed.",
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
        "card_expected_ev": "Expected EV charging",
        "expected_ev_today": "EV charging today",
        "expected_ev_tomorrow": "EV charging tomorrow",
        "expected_ev_no_reason": "Not calculated (no reason reported)",
        "expected_ev_source_plan": "EMS plan",
        "expected_ev_source_user_set": "set by user",
        "expected_ev_source_history": "forecast from historic behaviour",
        "card_energy_expectation": "Energy expectation",
        "energy_col_rest_of_today": "Rest of today",
        "energy_col_tomorrow": "Tomorrow",
        "energy_col_horizon": "Horizon",
        "energy_row_pv": "PV (kWh)",
        "energy_row_house": "House (kWh)",
        "energy_row_charge": "Charge (kWh)",
        "energy_row_discharge": "Discharge (kWh)",
        "energy_row_import": "Import (kWh)",
        "energy_row_export": "Net export (kWh)",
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
        "card_ev_plan_status": "Status: EV plan",
        "ev_row_charge_plan": "Charge plan",
        "ev_row_soc": "Expected SoC at departure",
        "ev_row_cost": "Expected cost",
        "ev_row_need": "Expected EV need",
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
        "net_return_today_cash": "Measured cash flows",
        "net_return_today_stored": "Value of the battery charge",
        "net_return_today_total": "Total incl. stored value",
        "net_return_today_sentence": (
            "Charging for later is a cost today, not a loss."
        ),
        "card_net_return_month": "Net return this month",
        "card_net_return_year": "Net return this year",
        "net_return_month_cash": "Measured cash flows",
        "net_return_month_stored": "Value of the battery charge",
        "net_return_month_total": "Total incl. stored value",
        "net_return_year_cash": "Measured cash flows",
        "net_return_year_stored": "Value of the battery charge",
        "net_return_year_total": "Total incl. stored value",
        "net_return_year_sentence": (
            "Year total of the sealed days plus the running day, from the same "
            "source as the Net return today card."
        ),
        "net_return_no_figures": "no measured figures yet",
        "card_battery_return_wear": "Battery return and wear",
        "bw_recovered": "Recovered",
        "bw_throughput": "Throughput today",
        "bw_cycles": "Cycles today",
        "bw_unit_kwh": "kWh",
        "bw_unit_cycles": "cycles",
        "bw_no_reason": "no reason reported",
        "bw_reason_no_day_data": "no data for today yet",
        "bw_reason_no_usable_capacity": "no usable battery capacity known",
        "bw_reason_no_ledger_yet": "no ledger available yet",
        "bw_reason_no_investment_configured": "no investment amount set",
        "bw_reason_no_finalised_days": "no finalised days yet",
        "bw_reason_no_finalised_days_in_accounting_period": "no finalised days in this accounting period yet",  # noqa: E501
        "bw_reason_battery_investment_not_configured": "no battery investment set",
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
        "card_six_figures": "Six figures separated",
        "card_comparison": "Month and year comparison",
        "cmp_difference": "Difference",
        "six_period_today": "Today",
        "six_period_yesterday": "Yesterday",
        "six_period_month": "This month",
        "six_period_last_month": "Last month",
        "six_period_year": "This year",
        "six_period_last_year": "Last year",
        "six_period_lifetime": "Since start",
        "six_not_final": "(provisional)",
        "six_days_of": "{n} of {m} days",
        "six_col_figure": "Figure",
        "six_col_amount": "Amount",
        "six_col_days": "Days",
        "six_regime_netting_2026": "netting 2026",
        "six_regime_post_netting_2027": "post-netting",
        "six_today_definition": (
            "Today is provisional and is the cash result after wear, without the "
            "value of the stored energy; the Net return today card shows that "
            "value separately."
        ),
        "six_regime_note": (
            "Last month, last year and since start show the value of one regime, "
            "with the regime in brackets; those periods fall under one regime and "
            "are not added together."
        ),
        "six_reason_not_sealed_yet": "Today: not sealed yet, no value guessed",
        "six_reason_no_sealed_day": "No sealed day in this period",
        "six_reason_no_value": "No value available",
        "six_reason_unmapped": "Reason unknown",
        "six_reason_missing_input": "Missing input: {label}",
        "six_gap_line": "{input} not available from {first} to {last}",
        "six_gap_input_bill_saving_eur": "Bill data",
        "six_gap_input_wear_cost_eur": "Wear data",
        "six_gap_input_net_return_eur": "Bill and wear data",
        "six_gap_input_solar_benefit_eur": "Solar data",
        "six_gap_input_battery_benefit_eur": "Battery data",
        "six_gap_input_ems_extra_eur": "Data for the EMS comparison",
        "six_gap_input_feed_in_revenue_eur": "Feed-in data",
        "six_gap_input_battery_loss_eur": "Battery loss data",
        "number_locale": "en",
        "six_section_realised": "Realised (metered, cash)",
        "six_section_realised_explain": (
            "Metered money: bill saving, feed-in revenue and wear cost. Net "
            "return = bill saving minus wear cost."
        ),
        "six_section_theoretical": "Theoretical (modelled)",
        "six_section_theoretical_explain": (
            "Each figure compares with a reference scenario, so none is "
            "realised cash and they are not added up."
        ),
        "six_feed_in_revenue_eur": "Feed-in revenue",
        "six_battery_loss_eur": (
            "Battery loss (already inside bill saving, except wear)"
        ),
        "six_bill_saving_eur": "Bill saving",
        "six_wear_cost_eur": "Wear cost",
        "six_net_return_eur": "Net return",
        "six_solar_benefit_eur": "Solar benefit",
        "six_battery_benefit_eur": "Battery benefit",
        "six_ems_extra_eur": "EMS extra",
        "card_payback": "Payback",
        "payback_total": "Total",
        "payback_battery": "Battery",
        "payback_boiler": "Boiler",
        "payback_pv": "Solar panels",
        "payback_heat_pump": "Heat pump",
        "payback_years": "years",
        "card_investment_pv": "Investment: Solar panels",
        "card_investment_battery": "Investment: Battery",
        "card_investment_boiler": "Investment: Boiler",
        "invest_total": "Total investment",
        "invest_realised": "Realised",
        "invest_forecast": "Forecast",
        "invest_net_saving": "Net saving",
        "invest_recovered": "Paid back",
        "invest_annual_return": "Annual return",
        "invest_remaining": "Remaining payback time",
        "savings_window_days": "{from} to {to}, {days} days",
        "savings_label_net": "Net after wear",
        "savings_label_no_battery": "Savings vs no battery (gross)",
        "savings_label_self_consumption": "Savings vs self-consumption",
        "savings_missing_days": "No day figures for {dates}",
        "missing_days_and": "and",
        "missing_days_others": "others",
        "savings_no_value": "No value or no window available",
        "savings_not_reconciled": "Not reconciled with the day rows",
        "payback_no_reason": "Cannot be computed (no reason reported)",
        "payback_control": "Boiler control",
        "payback_control_active": "Controlled",
        "payback_control_shadow": "Shadow mode",
        "payback_control_skipped_legionella": "Skipped (legionella run)",
        "payback_control_not_executed": "Not executed: the boiler writer has not written yet",  # noqa: E501
        "payback_reason_no_investment_configured": "No investment amount is configured, so there is no return to show.",  # noqa: E501
        "payback_reason_no_realised_benefit": "No benefit has been realised yet, so there is no payback to show.",  # noqa: E501
        "payback_reason_battery_investment_not_configured": "No battery investment is set and the option to require one is on, so there is no return or payback to show.",  # noqa: E501
        "payback_reason_no_realised_source": "No measured saving for this device yet, so there is no payback to show yet.",  # noqa: E501
        "payback_reason_insufficient_history": "Fewer than 30 complete days of measured return are available, so there is no payback to show yet.",  # noqa: E501
        "payback_complete_days": "@CD@ of @ND@ days with at least 95% coverage",
        "payback_incomplete_measurement_gap": "no measurement (e.g. restart)",
        "payback_incomplete_before_first_refresh": "before the first refresh",
        "payback_incomplete_unpriced_quarter": "quarter without a price",
        "payback_incomplete_unattributed": "reason not known",
        "card_outage_management": "Outage management",
        "card_learning": "Learning",
        "learning_reliability": "Forecast reliability",
        "learning_no_reason": "No value yet (no reason reported)",
        "card_system_status": "System status and problems",
        "value_normal": "Normal",
        "value_winter": "Winter",
        "value_elevated": "Elevated",
        "value_storm": "Storm",
        "value_announced": "Announced",
        "value_elevated_risk": "Elevated risk",
        "value_outage_imminent": "Outage imminent",
        "value_fresh": "Fresh",
        "value_last_good": "Last known good value",
        "value_fallback": "Fallback value",
        "value_hold": "Hold",
        "value_charge_cheap_vs_future": "Charge: cheap now, expensive later",
        "plan_label_reserve_readback": "Reserve (inverter)",
        "plan_label_reserve_emergency": "Emergency reserve",
        "plan_label_write_floor": "Write floor",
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
