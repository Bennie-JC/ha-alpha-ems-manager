🇳🇱 **Nederlands** | 🇬🇧 [English](../en/entities.md)

# Sensoren en entiteiten

**In één zin:** Alpha EMS maakt **57 sensoren, twee binaire sensoren, één keuze-entiteit en één schakelaar** aan — samen 61 (plus maximaal drie optionele verwachtingssensoren, de tariefupdate-sensor, alleen als je contract ooit een automatisch bevestigde periode kan krijgen, de COP-prognosefoutentrend-sensor, alleen met airco-planning, en de startadvies-sensor, alleen met een uitstelbaar apparaat, en de EV-planningssensoren (de twee plansensoren, de verwachte EV-behoefte en de twee verwachte EV-laadsensoren voor vandaag en morgen, alleen met EV-planning) en de bestemmingstoelichting-sensor (alleen met de optie EV-schaduw gezamenlijk)).

<!-- entity-count: 61 -->

## Waarom dit belangrijk is

Alle detailinformatie zit in *attributen*, niet in losse entiteiten. Zesennegentig
kwartiersensoren zouden technisch makkelijk zijn en in de praktijk onbruikbaar. Wat je
op een dashboard wilt tonen, staat dus bijna altijd in een attribuut.

---

## Drie dingen om vooraf te weten

**1. De entiteit-ID's volgen je instantienaam.** De naam die je bij het installeren
opgaf, is de apparaatnaam, en Home Assistant leidt daar de ID's uit af. Met de standaard
`Alpha EMS` krijg je `sensor.alpha_ems_economic_action`. Noemde je het `Thuis`, dan is het
`sensor.thuis_economic_action`. Alle ID's op deze pagina gaan uit van de standaardnaam.

**2. Keuzesensoren tonen ruwe waarden.** Je ziet `charge`, `mixed_buy`, `eligible` en
`not_executed` — niet een nette Nederlandse of Engelse omschrijving. Dat is expres: de
namen worden niet vertaald, omdat Home Assistant de entiteit-ID uit de vertaalde naam
afleidt en je anders bij elke taalwissel andere ID's zou krijgen. Wil je nette labels op
je dashboard, dan maak je die zelf in de kaart.

**3. Bijna alles is een gewone entiteit** (de uitzonderingen staan hieronder). En bij gebrek
aan gegevens worden ze `unknown`, niet `unavailable` — `unavailable` zie je alleen als de
integratie zelf niet geladen is.

**Categorie Diagnostisch.** Deze 14 interne statussensoren staan in de categorie Diagnostisch, dus Home Assistant toont ze in het onderdeel Diagnostisch van de apparaatpagina: `battery_owner`, `campaign_starts_today`, `control_state`, `ng_plan_horizon`, `ng_plan_net_cost`, `ng_solve_time`, `ng_active_strategy`, `ng_fallback_reason`, `emergency_weather_warnings`, `emergency_interruptions`, `emergency_reserve_cost`, `emergency_sources`, `measured_load_so_far`, `expected_remaining_load`. Er wordt niets verwijderd of hernoemd, en standen en attributen blijven gelijk. Een categorie die je zelf in het entiteitenregister instelt, blijft behouden.

**Standaard uitgeschakeld bij nieuwe installaties (#5322).** Tien van deze technische sensoren worden bij een nieuwe installatie uitgeschakeld aangemaakt: `emergency_weather_warnings`, `emergency_interruptions`, `emergency_reserve_cost`, `emergency_sources`, `measured_load_so_far`, `expected_remaining_load`, `ng_solve_time`, `forecast_error_trend_load`, `forecast_error_trend_pv` en `outage_shadow_decision`. Bestaande installaties houden ze ingeschakeld (Home Assistant past de standaardwaarde alleen toe als een entiteit voor het eerst wordt aangemaakt), en niets leest hun standen, dus dashboard, bewaking en diagnostics merken er niets van. Om er een te zien: Instellingen > Apparaten en diensten > Alpha EMS > entiteiten, zet "uitgeschakelde entiteiten tonen" aan, kies de sensor en schakel hem in.

---

## Overzicht

| Entiteit | Eenheid | Soort |
|---|---|---|
| [Expected House Load Today](#expected-house-load-today) | kWh | voorspelling |
| [Expected House Load Tomorrow](#expected-house-load-tomorrow) | kWh | voorspelling |
| [Learning Days](#learning-days) | — | meting |
| [Forecast Error Yesterday](#forecast-error-yesterday) | kWh | meting |
| [Campaign Starts Today](#campaign-starts-today) | — | uitvoering |
| [Battery Owner](#battery-owner) | — | uitvoering |
| [EV Charge Plan](#ev-sensoren) | tijdstip | plan |
| [EV Expected SoC at Departure](#ev-sensoren) | % | plan |
| [EV Decision Reason](#ev-sensoren) | — | plan |
| [Planned Battery Power](#planned-battery-power) | kW | advies |
| [Usable Battery Energy](#usable-battery-energy) | kWh | meting |
| [Economic Action](#economic-action) | — | uitvoering |
| [Next Planned Action](#next-planned-action) | — | planning |
| [Control State](#control-state) | — | bediening |
| [Steering Status](#steering-status) | — | diagnostisch |
| [Economic Value](#economic-value) | EUR | gemengd |
| [Battery Return](#battery-return) | % | meting |
| [Minimum SoC Forecast](#plansensoren-en-plan_source) | tijdstip | plan |
| [LP Plan Series](#plansensoren-en-plan_source) | kwartieren | plan |
| [Import Price](#prijssensoren) | valuta/kWh | prijs |
| [Export Price](#prijssensoren) | valuta/kWh | prijs |
| [House Load Power](#gemeten-spiegelsensoren) | kW | gemeten |
| [Solar Power](#gemeten-spiegelsensoren) | kW | gemeten |
| [Grid Power](#gemeten-spiegelsensoren) | kW | gemeten |
| [Battery Power](#gemeten-spiegelsensoren) | kW | gemeten |
| [Battery SoC](#gemeten-spiegelsensoren) | % | gemeten |
| [Battery Throughput](#battery-throughput) | kWh | diagnostisch |
| [Problem](#probleem-binaire-sensor) | — | **binaire sensor** |
| [Grid Outage](#netuitval-binaire-sensor) | — | **binaire sensor** |
| Inzichtsensoren (12, zie [hieronder](#inzichtsensoren)) | diverse | inzicht |
| [Control Mode](#control-mode) | — | **bediening (schrijfbaar)** |
| [EV Charge Now](#ev-nu-laden-schakelaar) | — | **schakelaar (schrijfbaar)** |

De tabel telt 35 rijen. De inzichtsensoren tellen als één rij maar zijn twaalf entiteiten,
samen 44 sensoren, twee binaire sensoren, één keuze-entiteit en één schakelaar.

Verouderd: [Learning Days](#learning-days), [Forecast Error Yesterday](#forecast-error-yesterday)
en *Throughput today* bestaan nog. Zie de [migratietabel](#migratie--en-vervangingstabel).

---

## Leren en voorspellen

### Expected House Load Today

`sensor.alpha_ems_expected_house_load_today` — **kWh**

Je voorspelde huisverbruik voor de hele dag. Dit is het *baseline*-verbruik: heb je een
EV-sensor ingesteld, dan is het laden van je auto er al afgetrokken.

**Belangrijkste attributen:** `actual_so_far_kwh` (al gemeten vandaag),
`forecast_remaining_kwh` (nog verwacht), `measured_so_far_kwh` (ruw, vóór aftrek),
`flexible_load_so_far_kwh` (afgetrokken EV-energie), `model_days`,
`confidence_percent`, `adaptation_applied` en `adaptation_ratio` (of en hoeveel de
voorspelling is bijgesteld op wat er vandaag echt gebeurde), `day_type`,
`intervals_today`.

**Drie basislijn-totalen voor de hele dag (zonder EV; allemaal leeg zolang de
voorspelling wordt achtergehouden of niet beschikbaar is):**
`unadapted_baseline_total_kwh` is de geleerde basislijn vóór de bijstelling van vandaag
(het `baseline_total_kwh` in `battery_plan.forecast.today`). `adapted_forecast_total_kwh`
is dezelfde voorspelling na bijstelling (tot nu toe gemeten plus de bijgestelde rest;
`adapted_total_kwh` in de diagnostics). `baseline_forecast_total_kwh` is een verouderde
alias met dezelfde waarde als `adapted_forecast_total_kwh`, ondanks de naam: het is niet de
onbijgestelde basislijn. Hij blijft ongewijzigd zodat bestaande dashboards blijven werken.

Bij de LP-bron toont `includes` ook `ev` zodra EV-energie in de waarde zit (de gemeten
totaal bevat die). `measured_ev_so_far_kwh` is het EV-deel van het tot nu toe gemeten
totaal. `state_actual_so_far_kwh + plan_remaining_kwh = waarde`. De variant zonder EV is
`expected_base_today`.

**Wanneer `unknown`?** Als er nog te weinig geleerde dagen zijn. Geen voorspelling is
eerlijker dan een verzonnen getal.

**Geen langetermijnstatistiek.** Een voorspelling hoort niet naast je gemeten verbruik op
het energiedashboard te staan.

### Expected House Load Tomorrow

`sensor.alpha_ems_expected_house_load_tomorrow` — **kWh**

Hetzelfde, voor morgen.

**Attributen:** `forecast_total_kwh` (altijd gelijk aan de status: het huisverbruik
van de hele dag zoals de planner het gebruikt, tot nu toe gemeten plus de rest van het
plan, inclusief EV), `baseline_forecast_total_kwh` (alleen de geleerde basislijn,
zonder EV; leeg zolang de voorspelling wordt achtergehouden), `model_days`, `day_type`, `day_type_pooled` (of
werkdagen en weekenddagen nog samengenomen worden bij gebrek aan gegevens),
`windows_used_days`, `intervals_tomorrow`, `confidence_percent`.


---

## De batterij

### Battery Owner

`sensor.alpha_ems_battery_owner` — enum

Wie de batterij op dit moment bestuurt: de integratie, jij of een andere schrijver. Zie
[Battery owner](../ems-ng/BATTERY_OWNER.md) voor de soorten en de uitkomsttabel.

### Battery Grid Charged Today

`sensor.alpha_ems_battery_grid_charged_today` — kWh

De batterijlading van vandaag die van het net kwam, uit het batterijstroomregister
(AC-zijde). De energie is aan de AC-zijde gemeten, dus inclusief omzettingsverliezen en
niet gelijk aan de energie die in de cellen wordt opgeslagen. Het is een schatting
(attribuut `label: estimated`). Het attribuut `coverage_ratio` (0 tot 1) geeft aan welk
deel van de kwartieren van vandaag is vastgelegd; `quarters_recorded` en
`quarters_expected` geven de aantallen erachter. Een lage verhouding betekent dat de
waarde de dag te laag inschat. Zolang er nog geen kwartier van vandaag is vastgelegd blijft de
waarde onbekend, nooit 0, met één uitzondering: bij de dagwissel, als het nieuwste
registeritem precies dat van gisteren is (of het item van vandaag nog geen vastgelegd
kwartier heeft), is de waarde 0 tot het eerste kwartier van de nieuwe dag is vastgelegd.
Een register met een ouder nieuwste item, een leeg register of een onleesbaar register
blijft onbekend.

### Battery PV Charged Today

`sensor.alpha_ems_battery_pv_charged_today` — kWh

De batterijlading van vandaag die van PV kwam, ook aan de AC-zijde gemeten. Ook dit is
een schatting, met dezelfde attributen (`label: estimated`, `coverage_ratio` van 0 tot 1,
`quarters_recorded`, `quarters_expected`) en dezelfde regel: onbekend, niet 0, met dezelfde dagwissel-uitzondering van 0 tot het eerste kwartier van de nieuwe dag.

### Campaign Starts Today

`sensor.alpha_ems_campaign_starts_today` — aantal

Hoeveel laadcampagnes er vandaag (lokale dag) zijn gestart, zodat pulseren zichtbaar
wordt. Opeenvolgende laadkwartieren tellen als één start; de teller springt om
middernacht terug naar nul. De stand van de huidige dag blijft behouden na een
herstart van Home Assistant; een herstart zet hem niet terug. De diagnosetellers (deze
stand, de recente regelgebeurtenissen en dispatch-gap-records, en een levenslange
herstarttelling) worden in de opslag van de integratie bewaard.

### Planned Battery Power

`sensor.alpha_ems_planned_battery_power` — **kW**

Het gemiddelde vermogen over het kwartier dat bij dat advies hoort. **Positief is de
batterij in.**

⚠️ Dit is de eigen conventie van het plan en staat los van je ingestelde
*battery power sign convention*. Het is bovendien een *gemiddelde*, geen setpoint.

De waarde is het vermogen van het uitgevoerde besluit: 0,0 in een `hold`- en in een
`self_consume`-kwartier (de eigen ontlading van de omvormer voor het huisverbruik,
zonder commando). De gemodelleerde omvormer-eigen ontlading van een `self_consume`-kwartier
staat niet in de waarde, maar in het attribuut `estimated_self_consume_kw` (negatief,
`None` in elk ander kwartier); dat is een modelschatting, niet het plan en geen commando.
`estimated_self_consume_basis` zegt dat. `basis` is ongewijzigd en benoemt het plan.

**Attributen:** `requested_mode`, `requested_power_kw`, `allowed_energy_kwh`,
`limiting_constraints`, `policy`, `policy_version`, `sign_convention`, `basis`,
`estimated_self_consume_kw`, `estimated_self_consume_basis`.

### Usable Battery Energy

`sensor.alpha_ems_usable_battery_energy` — **kWh**

Hoeveel AC-energie de batterij nog kan leveren boven de **schrijfvloer**
(`resolved_floor_percent`, de hoogste van je minimum-SoC en de noodreserve, een
stap naar boven afgerond: het niveau waarop de omvormer echt stopt met
ontladen). De waarde kan daarom iets lager zijn dan in de diagnostics, en 0,0
zolang de laadtoestand op of onder de afgeronde vloer ligt.
`usable_above_resolved_floor_kwh` is de AC-energie boven de vloer zelf, vóór die
afrondingsstap. `rounded_write_floor_percent` is die afgeronde vloer, het niveau
waarboven de waarde wordt gemeten; die komt overeen met `deliverable_energy_ac_kwh` in de
diagnostics.

Als de reserve-terugmelding van de omvormer vers is en hoger dan die beleidsvloer,
worden de waarde en `coverage_hours` daarboven gemeten: de **operationele vloer**
waarop de omvormer echt stopt. Een verouderde terugmelding wordt genegeerd en een
terugmelding onder de beleidsvloer verlaagt de vloer nooit.
`operational_floor_percent` is de gebruikte vloer, `operational_floor_source` is
`readback` of `policy`, en `policy_floor_percent` is de afgeronde schrijfvloer.
Alleen weergave: planning en uitvoering blijven ongewijzigd.

**Attributen:** `battery_soc_percent`, `capacity_kwh`, `stored_energy_kwh`,
`resolved_floor_percent` (de vloer die plan en schrijver gebruiken),
`rounded_write_floor_percent` (de afgeronde vloer van het beleid), `policy_floor_percent`,
`operational_floor_percent`, `operational_floor_source`, `effective_min_soc_percent`, `reserve_source`,
`usable_above_resolved_floor_kwh`, `coverage_hours`, `basis`.

⚠️ **Dit is een bovengrens.** Er wordt één rendementsgetal gebruikt en het eigen
verbruik van de omvormer zit er niet in, dus het cijfer is iets optimistisch.

---

## Plan en uitvoering

### Waar elke planningswaarde vandaan komt

Het LP-plan (`ems_lp`) is de enige optimizer. Elke planningssensor hieronder komt uit
het LP-plan of uit het LP-grootboek. Twee attributen zeggen welke:

- `plan_source` — altijd `lp`.
- `basis` — `lp_plan` als de waarde uit het huidige LP-plan komt, `lp_ledger` als ze uit
  het LP-grootboek met gerealiseerde resultaten komt.

De vroegere waarden `dp`, `dp_plan` en `dp_ledger` zijn in beta.60 vervallen.

| Sensorsleutel | Attributen | Bron |
|---|---|---|
| `next_planned_action` | `plan_source`, `basis` (`lp` / `lp_plan`), `starts_at`, `ends_at` | LP-plan |
| `battery_planned_power` | `plan_source`, `basis`, `sign_convention` (`lp` / `lp_plan`), `admitted_power_kw` | LP-plan, huidige stap; `admitted_power_kw` uit het toegelaten plan |
| `economic_action` | `plan_source`, `basis` (`lp` / `lp_plan`) | LP-plan |
| `economic_value` | `plan_source`, `basis` (`lp` / `lp_ledger`), `realised_export_value_eur`, `realised_self_consumption_value_eur`, `realised_energy_value_eur` | LP-grootboek |
| `battery_roi` (entiteit `battery_return`) | `plan_source`, `basis` (`lp` / `lp_ledger`), `lp_sealed_days`, `lp_incomplete_days`, `daily_delta_eur` | LP-grootboek, alleen afgesloten dagen |
| `minimum_soc_forecast` | `plan_source`, `basis` (`lp` / `lp_plan`), `reason`, `minutes_until` | LP-plan; `reason` is de reden voor de reservegrens van het plan |
| `lp_plan_series` | `plan_source`, `basis` (`lp` / `lp_plan`), `quarters`, `step_minutes`, `reserve_pct` (reservevloer van het plan, `null` zonder plan), `not_executed_today` (geplande maar niet uitgevoerde kwartieren en kWh-verschil van vandaag per richting: `gap_kwh` is het geplande totaal, begrensd vanuit het SoC-pad, min de gemeten energie en niet onder 0, of `null` met `gap_reason` `cap_unknown` als de grens onbekend is; `gap_raw_kwh` houdt het onbegrensde verschil; `null` zonder tracegegevens; zie `plan_execution.daily_not_executed`), `plan_vs_executed` (afgesloten kwartieren van vandaag: gelijke lijsten `quarter_start`, `planned_kwh`, `executed_kwh`, maximaal 96, `executed_kwh` `null` zonder meting; nooit opgeslagen; `null` zonder tracegegevens), `battery_kw_sign`, `series_quantities` (wat `battery_kw` batterijvermogen AC, `pv_kw`, `house_load_kw`, `import_kw` en `export_kw` netto netimport en netexport betekenen) | LP-plan, hele horizon |
| `expected_house_load_today` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP-plan, verbruiksreeks |
| `expected_house_load_tomorrow` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP-plan, verbruiksreeks |

Toelichting:

- **Alternatief en voordeel per kwartier.** Elke rij van `quarters` bevat ook
  `best_alternative`, `best_alternative_benefit_eur` (afgerond op 2 decimalen, schatting) en
  `benefit_reason`, berekend uit de planstap zelf met dezelfde logica als de beslisuitleg
  (voor de eerste rij gelijk aan `best_alternative`, `best_alternative_benefit_eur` en
  `best_alternative_reason` van die sensor). `benefit_reason` is `null` als er een getal is;
  anders staat er waarom er geen is (bijvoorbeeld de tariefreden van een onbevestigde
  beoordeling, of `no_cost_input` als de planweergave de batterijslijtage of de
  tariefbeoordeling mist). De slijtage en de beoordeling zijn die van de berekening die het
  plan maakte: tussen twee berekeningen blijven de cijfers die van de laatste. Rijen die de
  weergave tot `hold` of `self_consume` herschrijft houden de getoonde actie, maar worden
  uit de planstap verklaard. Alleen weergave; er wordt niets herberekend of geschreven.
- **LP-vermogen en toegelaten vermogen.** Op `battery_planned_power` zijn de waarde en
  `planned_power_kw` het LP-vermogen: wat de laatste doorrekening in het huidige kwartier
  wil. De uitvoering volgt het toegelaten plan, dat vastligt vanaf het moment dat de run is
  toegelaten; na een nieuwe doorrekening kunnen die twee dus verschillen.
  `admitted_power_kw` is het gemiddelde vermogen van de rij van het toegelaten plan voor
  hetzelfde kwartier: de batterij-energie van de rij gedeeld door haar duur, positief bij
  `grid_charge` en negatief bij `net_export`. Het is een gepland getal, geen meting. Het is
  `null` zonder toegelaten plan, zonder rij voor dit kwartier, als die rij niet uitvoerbaar
  is of bij een andere intentie, en het kan op een kwartiergrens even `null` zijn. Wordt een
  plan halverwege een kwartier hervat, dan bevat die rij alleen de energie voor de
  resterende tijd; het getal is dan lager dan het vermogen voor de rest van het kwartier.
  Zonder LP-beslissing voor het kwartier ontbreekt het attribuut.
- **Actief uitvoeringsdoel gaat voor op de weergave.** Zolang `execution.state` `prepared`
  of `running` is en de kwartierintentie `grid_charge` of `net_export`, tonen de waarde van
  `battery_planned_power`, `next_action` en `decision_explanation` dat doel (richting en
  batterijvermogen met teken, laden positief en export negatief) in plaats van de
  LP-kwartierrij. Het vermogen komt uit de toegelaten rij van het kwartier, anders uit de
  grootte van `power.applied_kw` met het teken van de intentie, anders blijft de LP-waarde
  staan. Op `battery_planned_power` komen de attributen `display_source`
  (`execution_target`), `target_intent` en `target_power_kw` er alleen bij zolang een doel
  actief is (na een vroege stop tot het einde van het kwartier); `display_source` is
  `admitted_plan` als het toegelaten vermogen afwijkt van `planned_power_kw` zonder doel; `planned_power_kw`, `decision` en `plan_source` blijven de LP-rij beschrijven,
  dus dan kunnen de waarde en `planned_power_kw` verschillen. Elke andere uitvoeringsstatus
  (idle, armed, stopping, inhibited, unproven) houdt de LP-weergave. Alleen weergave; er
  wordt niets geschreven.
- **Teken van `battery_kw`.** In de `quarters` van `lp_plan_series` is `battery_kw`
  positief als de batterij laadt en negatief als ze ontlaadt. Het is de AC-energie van de
  stap (laden min ontladen, kWh) gedeeld door de staplengte in uren. Dezelfde afspraak
  geldt voor `planned_power_kw` op `battery_planned_power`; die is van het plan zelf en
  staat los van de ingestelde `battery_power_sign`. Een kwartier met `action` `hold`
  toont altijd `battery_kw` 0, ook als het plan een kleine beweging tot hold heeft
  afgevlakt; een kwartier `self_consume` houdt zijn negatieve waarde (de batterij dekt
  het huisverbruik).
- **`quarters`** is een lijst met één item per LP-stap over de hele rekenhorizon, met
  `start`, `soc_start_pct`, `soc_start_kwh`, `soc_pct`, `soc_kwh`, `battery_kw`, `house_load_kw`, `pv_kw`, `import_kw`,
  `export_kw`, `import_price`, `export_price`, `action` en `reason`. `soc_pct` en `soc_kwh` zijn de DC-stand aan het EINDE van het kwartier (attribuut `soc_basis` is `end_of_quarter_dc`); `soc_start_pct` en `soc_start_kwh` zijn de stand aan het begin (de gemeten SoC voor de eerste rij, anders het einde van de vorige rij). `reason` is null bij een uitvoerbaar kwartier; een
  export onder de minimale levering staat als `self_consume` met reden
  `below_minimum_delivery`, omdat er niets wordt verkocht. De lijst wordt niet in de
  geschiedenisdatabase vastgelegd.
- **Tijdstippen** zoals `start` hebben één ISO-8601-UTC-notatie.
- **`reason`** op `minimum_soc_forecast` is de reden voor de reservegrens in de
  planprojectie.
- **`minimum_soc_forecast`** meldt het moment waarop het LP-plan de effectieve
  ondergrens bereikt: het maximum van de harde minimum-SoC en de reservegrens van
  het plan (noodreserve). Met een actieve reserve is dat dus het moment waarop je
  de reserve bereikt. De reservegrens is per doel en kan in de loop van het plan
  veranderen; de waarde van het actieve doel is een benadering voor latere stappen.
  Wordt de grens niet binnen de horizon bereikt, dan blijft `reason`
  `not_reached_within_horizon`. De harde ondergrens en de omvormer-afsnijding
  blijven ongewijzigd.
- **`incomplete_minutes`** op de nettorendementsensoren telt de minuten van een dag
  waarvoor het grootboek gegevens mist.
- **`daily_delta_eur`** somt de nieuwste afgesloten dagen op als `date`, `delta_eur`,
  `sealed`, `soc_adjust_eur` en `total_eur`. `delta_eur` bevat de SoC-herwaardering
  niet (`daily_delta_basis` is `realised_excluding_soc_revaluation`); `total_eur` is
  `delta_eur` plus `soc_adjust_eur`. Beide zijn `null` als de bron geen SoC-term heeft.
  Het `comparison`-blok van het insight-rapport heeft `basis`
  (`baseline_cost_minus_realised_cost`) naast `saving_vs_baseline_eur`.

### Economic Action

`sensor.alpha_ems_economic_action` — `charge` · `export` · `mixed_buy` ·
`idle` (en `hold`, `discharge`, `curtail_pv` als mogelijke waarden)

Wat er **op dit moment** economisch gebeurt.

**Attributen:** `owned` (is deze opdracht van ons?), `mode` (`off`/`shadow`/`active`),
`purpose`, `campaign_id`, `run_id`, `planned_kwh`, `realised_kwh`, `power_kw`,
`started_at`, `capability_action`, `grid_export_kw`, `battery_discharge_kw`,
`execution_blocked_reason`. Zonder uitvoeringsweergave volgt de status het huidige
plankwartier; export onder de batterijontlading geeft `idle` (een deel ging naar het huis).
Het huidige plankwartier wint van de uitvoeringsweergave, behalve als een eigen opdracht met vermogen ongelijk aan nul draait.

**`execution_blocked_reason` is het attribuut dat je het vaakst nodig hebt.** Het zegt
waarom er niets verstuurd wordt: `execution_not_enabled`, `mode_not_active`,
`battery_export_not_permitted`, `no_primitive_curtail`, `action_not_executable`, of
`none` als er niets in de weg staat.

`idle` en `unknown` zijn verschillend: `idle` betekent "er gebeurt niets", `unknown`
betekent "er kon niets worden uitgerekend".

**Deze sensor voedt ook het logboek.** Zie [Trading Log](../TRADING_LOG.md).

### Next Planned Action

`sensor.alpha_ems_next_planned_action` — zelfde waarden

Wat er hierna gepland staat, mét volledige tijdstippen. Deze sensor bestaat juist omdat
*Economic Action* alleen over het heden gaat.

Heeft het plan geen eerdere commando-campagne, dan toont de sensor de eerstvolgende
`self_consume`-reeks (de batterij ontlaadt voor eigen verbruik, geen commando) als
`discharge` met `starts_at`, `ends_at` en `planned_kwh`; opeenvolgende kwartieren worden
samengevoegd. Er wordt geen commando of uitvoerdoel voor aangemaakt. *Economic Action*
blijft `idle` tonen voor zo'n kwartier.

Een geplande lading die het plan alleen uit PV haalt (`pv_charge_not_steerable`: de
import dient alleen het huis en er wordt niets van het net gekocht) toont deze sensor
als `hold` (PV-overschot), net als *Next Action*, *Economic Action* (`idle`) en de
beslisuitleg, dus niet als `charge`. Dit is alleen weergave: de opgeslagen planrij en de
commando's die ervan worden afgeleid blijven ongewijzigd. Echte netlading blijft
`charge` tonen.

De reeks meldt ook `price_eur_kwh` (de kWh-gewogen gemiddelde invoerprijs over de
kwartieren die ontladen), `expected_value_eur` (de ontladen energie tegen de invoerprijs
die zo niet hoeft te worden ingekocht) en `net_value_eur` (die waarde min batterijslijtage
over de DC-energie; gelijk aan de verwachte waarde als er geen slijtagetarief is), met
`net_value_basis` als uitleg. Dit zijn alleen waarden voor eigen verbruik, zonder
eind- of houdwaarde. `planned_kwh` en de waarden gelden alleen voor de eerste aaneengesloten
reeks. Is de volgende actie `idle`, dan blijven ze leeg.

**Over de eerstvolgende campagne:** `starts_at`, `ends_at`, `planned_kwh`, `power_kw`,
`purpose`, `campaign_id`, `run_id`, `price_eur_kwh`, `expected_value_eur`, `net_value_eur`, `net_value_basis`, `energy_basis`, `battery_kwh_dc`, `reason`. `planned_kwh` is de AC-energie van het net (laden) of naar het net (export) over de eigen geplande kwartieren van de actie, zonder houdkwartieren; `expected_value_eur` is die energie tegen de bruto invoerprijs (negatieve kosten) of exportprijs; `battery_kwh_dc` is de DC-energieverandering van de batterij over dezelfde kwartieren; `energy_basis` legt dit uit. Het is nooit de ruimte tot vol: dragen die kwartieren geen netenergie (bijvoorbeeld laden alleen uit PV, dat dus niet als geplande energie getoond wordt terwijl de batterij wel laadt), dan is het `null` en zegt `planned_kwh_reason` `no_planned_energy_in_window`.

**Over de grens waarop gemeten wordt:** `objective_boundary` — `battery` bij kopen,
`meter` bij verkopen — en `objective_boundary_rule`, dat uitlegt dat élk gepubliceerd
doel AC is en je er dus geen rendementsfactor overheen moet halen.

**De twee laadvensters** — zie [voorbeeld 10](how-it-works.md#10-brede-laadperiode-smalle-inkoopblokken):

| Attribuut | Betekenis |
|---|---|
| `next_charge_projection_at` / `next_charge_projection_end_at` | Wanneer de batterij laadt |
| `next_grid_purchase_at` / `next_grid_purchase_end_at` | Het eerstvolgende blok waarin écht van het net gekocht wordt |
| `charge_window_rule` | Eén zin die het verschil uitlegt |

**Projectie van de laadtoestand:** `battery_before_next_charge_soc_percent` en
`battery_before_next_charge_dc_kwh` (wat er in de accu zit vlak vóór de volgende
laadsessie), plus dezelfde twee voor `..._export_...`. Verder
`minutes_until_reserve_floor`, `reserve_floor_reached_at`, `projection_basis` en
`projection_unavailable_reason`.

**`upcoming` — de komende campagnes,** maximaal acht, elk met:

| Sleutel | Betekenis |
|---|---|
| `objective_kwh` | Het doel van de campagne |
| `objective_boundary` | `battery` of `meter` |
| `grid_purchase_kwh` | Hoeveel daarvan echt gekocht wordt |
| `production_charge_kwh` | Hoeveel er gratis binnenkomt |
| `grid_purchase_blocks` | Het aantal losse inkoopblokken |
| `charge_source` | `production`, `grid` of `mixed` |
| `will_execute` / `skip_reason` | Of het uitvoerbaar is, en zo niet waarom |
| `expected_value_eur` | Wat het naar verwachting oplevert (bruto) |
| `net_value_eur` | De brutowaarde minus de netinkoopkosten van de energie die ervoor is ingekocht |

⚠️ **`grid_purchase_kwh` en de drie buren staan hier, op `upcoming`, en niet op de
campagnesensoren hieronder.** Die publiceren een andere woordenschat. Bij een
verkoopcampagne zijn deze vier `null` — niet nul, want een verkoop koopt niets.

Staat er niets gepland, dan is de attributenset kleiner: `starts_at`, `ends_at`,
`planned_kwh` en `objective_boundary` zijn dan `null`, en `charge_window_rule`,
`upcoming` en de campagnevelden ontbreken.

### Control State

`sensor.alpha_ems_control_state` — `off` · `inhibited` · `eligible` · `idle` ·
`executing` · `error`

Wat de bedieningsketen van het advies vond.

**Attributen:** `inhibit_reason`, `authorization_refusal`, `action`, `device_power_kw`,
`commands_planned`, `capability_ready`, `dispatch_active`, `basis`.

**Dit is een andere vraag dan *Economic Action*, en ze mogen verschillen.** *Economic
Action* vraagt "wat is economisch het beste?", *Control State* vraagt "zou er nu
überhaupt een commando mogen?". `export` naast `inhibited` is dus geen tegenspraak.

### Steering Status

`sensor.alpha_ems_steering_status` — diagnostisch. De status is de voornaamste reden dat de
besturing niet stuurt (bijvoorbeeld `battery_mode_not_active`), of `steering` als niets
blokkeert.

**Attributen:** `reason` en `next_step` (de voornaamste blokkade, in jouw taal),
`blocker_count` en `blockers`: alle echte blokkades, de voornaamste eerst, elk met
`code`, `component`, `reason` en de concrete `step` die het oplost. Alleen blokkades
die het sturen echt tegenhouden tellen mee. `informational` toont in dezelfde vorm wat
alleen een feit is: een apparaat dat via een optie uit staat, een apparaat in shadow
of in een goedkeuringstraject, of een planstap die geen batterijcommando vraagt. Deze
veranderen de status en `blocker_count` nooit, dus een rustig plan toont `steering` en
0. Dezelfde lijsten staan in de
diagnose-download onder `steering`. Met de standaardopties is de eerste stap meestal
"Zet de entiteit Control Mode op Live". De teksten worden bij het starten van de
integratie geladen, dus een taalwissel zie je na een herstart van de integratie.

## Plan, prijzen en gemeten waarden

### EV-sensoren

Deze drie sensoren tonen wat het EV-plan doet. Ze zijn onbekend zolang EV-planning uit staat.

`sensor.alpha_ems_ev_charge_plan` — tijdstip

Wanneer het volgende geplande laadblok begint. **Attributen:** `next_start`, `next_kwh`
(netenergie van dat blok) en `planned_total_kwh` (netenergie van het plan tot vertrek). Zolang de lader `charging` meldt, is `next_start` leeg en toont `running_since` sinds wanneer de sessie loopt. `last_session` vergelijkt de nieuwste geregistreerde EV-sessie met het plan (alleen weergave): `session_start` plus per grootheid (`kwh`, `avg_kw`, `max_kw`, `start`, `end`, `duration_min`, `cost_eur`, `kwh_per_pct`) `planned`, `actual` en `delta` (werkelijk min gepland). Een sessie zonder plan of zonder werkelijke waarde heeft `delta` `null` met een `reason`, nooit 0; `last_session` is `null` zonder sessie. De 7/14/30-dagenvensters van `performance_windows` tonen de gemiddelden per venster als `ev_sessions` (zie de diagnostiekpagina).

`sensor.alpha_ems_ev_expected_soc_at_departure` — **%**

De laadtoestand die het plan bij vertrek bereikt. Onbekend, niet 0, als de SoC van de auto
of de accugrootte niet bekend is.

**Onbekend-redenen.** De vier EV-plansensoren (`ev_charge_plan`, `ev_expected_cost`, `ev_expected_soc_at_departure` en `expected_ev_need`) blijven onbekend, nooit 0, en noemen de reden in het attribuut `unavailable_reason`: `not_connected` (er is geen auto verbonden, dus geen EV-plan), `not_planned` (er is een auto verbonden maar voor deze periode is niets gepland) of `ev_shadow_only` (EV draait in de schaduwfase en er is een schaduwtotaal boven 0, dus het live plan bevat geen EV-behoefte; het attribuut `shadow_planned_kwh` bevat dat totaal). `not_configured` betekent dat er geen EV-lader is ingesteld. Zolang de reden `not_connected` is, dragen deze vier sensoren, en `expected_ev_today` en `expected_ev_tomorrow` wanneer ze leeg zijn (reden `too_few_sessions`: geen auto en minder dan 3 opgeslagen sessies), ook `applicable: false` en `not_applicable_reason: ev_not_connected`; de status blijft onbekend en de attributen ontbreken zolang er een auto verbonden is.

**Verwachte EV-lading vandaag en morgen.** `expected_ev_today` en `expected_ev_tomorrow` (alleen weergave; niets voedt het live plan) dragen naast `source`, `reason` en `reliability_percent` het attribuut `source_kind`: `plan` (gepland door de EMS), `user_set` (het plan is gemaakt met een handmatige overschrijving van het laaddoel) of `history` (een prognose uit het geleerde laadpatroon van dezelfde weekdag). Met een verbonden auto komt de waarde uit het plan. Zonder auto wordt een verouderd plan genegeerd: een betrouwbaar patroon publiceert nog steeds zijn kWh met `source: pattern`, `source_kind: history` en `reason: reliable_pattern` (geen `applicable: false`); is het patroon onbetrouwbaar, dan antwoorden de opgeslagen laadsessies (lage zekerheid): met minstens 3 sessies tonen de sensoren een kWh met `source: sessions`, `source_kind: history`, `reason` `few_sessions_low_confidence` (3 tot 5 sessies) of `session_pattern` (6 of meer), `sessions_used`, `confidence_percent` (`round(100 * sessies / 24)` bij 3 tot 5 sessies, dus 12, 17 en 21) en `day_parts_kwh` (nacht 00-06, ochtend 06-12, middag 12-18, avond 18-24, opgebouwd uit de starturen van de sessies; de delen tellen binnen afronding op tot de status), en geen `applicable: false`. Alleen sessies die vóór zowel de dag als vandaag begonnen tellen mee. Met minder dan 3 sessies blijft de sensor onbekend met de reden `too_few_sessions` (tekst "te weinig sessies") en `sessions_used`, nooit een verzonnen kWh; bij een lader zonder gegevens is het `charger_no_data`. De dashboardkaart toont de bron als tekst achter de waarde.

**Verwacht airco-verbruik vandaag en morgen.** `expected_airco_today` en `expected_airco_tomorrow` (kWh, alleen weergave; niets voedt het live plan) bestaan wanneer de rol `airco` is ingesteld in de optie apparaatrollen of airco-planning aan staat, en werken ook met airco-sturing en airco-planning uit. Vandaag telt de kwartieren vanaf de volgende kwartiergrens tot middernacht, morgen de hele lokale dag (92, 96 of 100 kwartieren). Zit de airco in het plan, dan is de waarde die plancomponent (`source: plan`, nooit plan plus historie). Anders komt de waarde uit de gemeten airco-historie van de laatste 14 afgesloten dagen: `source: history` met het vlakke kwartiergemiddelde, of `source: history_temperature` wanneer een verwarmingshelling, een temperatuurverwachting en geleerde daggemiddelde temperaturen het schalen. Het attribuut `reason` is `insufficient_history` (minder dan 14 dagen, met `sample_days`), `no_temperature_forecast` (vlak gemiddelde, geen bruikbare temperatuurcorrectie) of `no_airco_history` (geen gemeten airco-energie: de status is onbekend en `unavailable_reason` is `no_airco_history`). Een falende weerlaag laat de vlakke historiewaarde staan. Het attribuut `reason` behoudt deze waarden voor andere gebruikers. Het nieuwe attribuut `display_reason` is wat de kaart toont: het is gelijk aan `reason`, behalve dat `no_temperature_forecast` wordt vervangen door `heating_fit_too_few_days` of `heating_fit_no_slope` als dat de echte oorzaak is, zodat `no_temperature_forecast` alleen verschijnt als de verwachting echt ontbreekt. Elke sensor die een waarde toont (ook met `insufficient_history`) heeft ook `temperature_correction` (`on` of `off`) en `temperature_correction_reason`, die leeg is zolang het `on` is en anders een van `no_weather_entity` (geen weerentiteit ingesteld), `heating_fit_too_few_days` (de verwarmingsfit heeft minder dan 14 bruikbare dagen; `temperature_days` en `temperature_days_required` tonen dan het huidige en het benodigde aantal), `heating_fit_no_slope` (geen verwarmingshelling gevonden) of `no_forecast_available` (de temperatuurverwachting mislukte of is leeg). Deze attributen ontbreken zolang de status onbekend is (`no_airco_history`). Ze beschrijven alleen de situatie: de waarde en het live plan veranderen er niet door.

**Niet aangesloten.** Zolang er geen auto is aangesloten, dragen de zes EV-sensoren hierboven ook `status: not_connected` en een vertaalde `status_text` ("Niet aangesloten"), en `ng_destination_explanation` (standaard uitgeschakeld, #5314; `ev_status` en `ev_connection_status` blijven ingeschakeld omdat het dashboard ze leest) toont die tekst als status. Levert de lader geen bruikbare gegevens (EV-planweergave met reden `input_problem`), dan dragen de lege sensoren de reden `charger_no_data` (een storing, geen verwachte leegte), `status: no_data` en de tekst "Lader levert geen gegevens". `sensor.alpha_ems_ev_connection_status` (enum: `connected`, `not_connected`, `no_data`) toont dezelfde status op één plek; de sensor bestaat met EV-planning en een EV-lader, en de EV-kaarten op het dashboard tonen `status_text` bij een lege waarde.

`sensor.alpha_ems_ev_decision_reason` — enum

Waarom de lader nu aan of uit staat: `charging`, `waiting`, `after_departure`,
`not_connected`, `disabled`, `at_target`, `capped` of `input_problem`. Het attribuut
`detail` bevat de ruwe redencode.

`sensor.alpha_ems_ev_status` — enum

Eén gecombineerde status van het laden van de auto: `no_car`, `waiting` (wacht op een
goedkoop moment), `planned` (laden gepland, de lader is nog niet gestart), `charging` (de
lader meldt een lopende sessie), `target_reached`, `awaiting_authorization` (de lader wacht op autorisatie), `fault` (een blokkade of storing),
`not_configured` (EV-plannen staat uit) of `no_plan` (plannen staat aan maar er is nog geen plan: de eerste ronde na een
herstart, of een mislukte EV-planronde). De sensor bestaat altijd en is nooit onbekend.
**Attributen:** `reason` (de ruwe redencode; `not_configured` of `no_ev_plan` zonder plan;
bij `fault` de blokkade of de mislukte schrijfactie, bijvoorbeeld
`capped` of `soc_unavailable`; bij `awaiting_authorization` dezelfde code), `soc_fallback` (waar als de reden
een onleesbare, verouderde of onbruikbare SoC is en het plan het minimumdoel gebruikt),
`planned_start`, `expected_end` (beide op een kwartiergrens: :00, :15, :30, :45), `energy_needed_kwh` (netenergie van het plan tot vertrek),
`expected_cost_eur` (dezelfde waarde als `sensor.alpha_ems_ev_expected_cost`, leeg als een
prijs onbekend is), `running_since`, `target_source` (waar het doel-SoC vandaan komt:
`car_limit`, `option` of `override`; leeg als onbekend) en `need_source` (waar de energiebehoefte
vandaan komt: `soc`, `learned_efficiency`, `manual_kwh`, `manual_km`, `unknown_soc_min_target`, of
`energy_option` voor de vaste energie-optie; leeg zonder EV-plan), `soc_source` (`measured`,
`estimated_from_session` of leeg als de SoC onbekend is), `soc_reason`, `car_limit_pct` en
`planned_target_pct` (de eigen laadlimiet van de auto en het doel dat het plan gebruikt, in procent;
leeg als onbekend), `plan_car_limit_pct` en `plan_target_source` (de autolimiet en doelbron waarmee het huidige plan is gemaakt), `target_mismatch` (waar als ze meer dan 0,5 punt verschillen) en
`target_mismatch_reason` (`car_limit_above_plan` of `car_limit_below_plan`; leeg zonder mismatch). Zolang `ev_control_stage` op `shadow` staat (de
standaard) toont de sensor alleen het plan en schrijft hij niets.

### Verwachtingssensoren

Deze sensoren lezen alleen de centrale energieverwachting van het plan; ze rekenen niets uit.
Elke waarde is het deel van **vandaag** dat het plan nog moet dekken (van nu tot
middernacht), in kWh. Het attribuut `tomorrow_kwh` geeft dezelfde waarde voor morgen.
Ze dekken alleen het resterende plan van vandaag, nooit de hele dag: basis +
verwarmen/koelen + boiler + EV is `expected_remaining_load`, niet
`expected_house_load_today`.

**Eén bron.** Elke verwachtingssensor leest één centrale verwachting, opgebouwd uit het
LP-plan en de geleerde modellen. Geen sensor of dashboardkaart rekent die opnieuw uit.

**Stroominvariant.** `expected_house_load_today` (hele dag) = `measured_load_so_far`
(gemeten, inclusief EV) + `expected_remaining_load` (plan van nu tot middernacht).
Bij nieuwe installaties staan `measured_load_so_far` en `expected_remaining_load` standaard uitgeschakeld
(#5322); schakel ze in het entiteitenregister in om de invariant live te zien.

**Definities van het huisverbruik.** Drie sensoren beschrijven het huisverbruik en hebben
dezelfde scope-attributen (`covers`, `includes`, `excludes`, `flexible_kwh`; de twee
totaalsensoren ook `residual_kwh`). De componentnamen zijn de sleutels van `components_kwh`:
`base`, `ev`, `boiler`, `airco` (verwarmen/koelen komt alleen als `airco` voor) en `other`
(niet toegewezen planbelastingen). `includes` en `excludes` sluiten elkaar uit en bevatten
samen alle vijf.

| Sensor | `covers` | `includes` | `excludes` | Status |
|---|---|---|---|---|
| `expected_house_load_today` (totaal) | `plan_remaining_today` | `base` plus de geplande flexibele belastingen | de overige namen | `base_kwh + flexible_kwh + residual_kwh` |
| `expected_house_load_tomorrow` (totaal) | `whole_day` | `base` plus de geplande flexibele belastingen | de overige namen | `base_kwh + flexible_kwh + residual_kwh` |
| `expected_base_load` (alleen basis) | `learned_baseline` | `base` | `ev`, `boiler`, `airco`, `other` | `base_kwh` |

`flexible_kwh` is de som van de niet-basiscomponenten (EV, boiler, airco, other) in de
status, 0,0 als er geen zijn. `residual_kwh` is normaal 0,0 en een kleine negatieve waarde
als de basislast-clamp meetruis opving; bij de legacy-terugval is het 0,0. Het totaal is dus
de basislast plus het flexibele verbruik.

`sensor.alpha_ems_expected_base_load` — kWh

De last die geen gepland flexibel apparaat is.

`sensor.alpha_ems_expected_base_load_today_without_ev` — kWh

De verwachte basislast van vandaag zonder EV-laden.

`sensor.alpha_ems_expected_base_load_tomorrow_without_ev` — kWh

De verwachte basislast van morgen zonder EV-laden.

`sensor.alpha_ems_tariffs_updated` — tijdstempel (diagnostisch)

Wanneer de laatste leveranciersperiode automatisch is toegepast of door jou in de instellingen is bevestigd (de `source` is `auto_confirmed` of `user_confirmed`); leeg tot een van die twee gebeurt, met de reden `no_period_applied`. De attributen noemen de geldende periode en id's, nooit een bedrag. Alleen aangemaakt als je contract ooit een automatisch bevestigde periode kan krijgen (er is een bevestigde eerdere periode); de keuze wordt bij het opstarten gemaakt, dus een contractwijziging geldt na de volgende herlaadbeurt.

`sensor.alpha_ems_expected_pv` — kWh

De PV-energie die het plan verwacht voor de rest van vandaag, opgeteld uit dezelfde actieve planreeks die `sensor.alpha_ems_lp_plan_series` toont (kwartieren vanaf nu). Zonder planreeks valt hij terug op de planverwachting.

`sensor.alpha_ems_expected_heating_cooling`, `sensor.alpha_ems_expected_boiler` en
`sensor.alpha_ems_expected_ev_need` — kWh Kwartieren waarvan de prijs alleen gemodelleerd is (niet gepubliceerd, bijvoorbeeld morgen voordat de day-ahead-prijzen er zijn) blijven buiten het boilercijfer: hun boilerenergie zit niet in de status, `tomorrow_kwh`, `plan_rows` of de totalen en aandelen van het verwachte huisverbruik (totaal = basis + componenten blijft gelden). De attributen `modelled_price_quarters` en `boiler_kwh_excluded_modelled` (elk met `today` en `tomorrow`) tonen hoeveel kwartieren en hoeveel kWh zijn weggelaten; een volledig gemodelleerde dag toont 0,0, terwijl `null` geen plan betekent. `cost_eur`, `import_kwh` en `export_kwh` zijn de netcijfers van het plan en blijven ongewijzigd, dus bevatten die boilerenergie nog wel. Alleen weergave en verwachting: het boilerschrijfpad en de planner zijn ongewijzigd.

Alleen aangemaakt als airco-/warmtepompplanning of boilerplanning is ingesteld. De EV-behoeftesensor vraagt een EV-lader en EV-planning (bij uitgeschakelde EV-planning wordt hij niet aangemaakt). Hetzelfde geldt voor `sensor.alpha_ems_expected_ev_charging_today` en `sensor.alpha_ems_expected_ev_charging_tomorrow`: ze worden bij uitgeschakelde EV-planning niet aangemaakt en het gegenereerde dashboard toont dan geen EV-verwachtingskaarten. Staat boilerplanning aan maar kan de boiler niet worden gepland, dan geeft de verwachte-boilersensor de reden in `unavailable_reason`: `invalid_options`, `no_temperature_signal` of `legionella_unreachable` (anders `not_planned`). Het dashboard toont de plankaart alleen als boilerplanning aan staat. De verwachte-boilersensor heeft ook `plan_rows` (per opwarmronde vandaag en morgen: `day`, `start`, `end`, `from_c`, `to_c`, `kwh`, `price_eur_kwh`, `reason` met `sun`, `cheap_hour` of `legionella`; de temperaturen zijn gemodelleerd vanaf de huidige meting) en `actual_kwh_today` (vandaag gemeten boilerenergie; leeg zonder boilerapparaatrol).

**Betrouwbaarheid van het patroon.** `sensor.alpha_ems_expected_ev_charging_today` en `sensor.alpha_ems_expected_ev_charging_tomorrow` gebruiken het geleerde weekdagpatroon zodra dat betrouwbaar is (anders antwoorden zonder auto de opgeslagen sessies vanaf 3 sessies, zie hierboven; met een verbonden auto blijven ze onbekend met `unavailable_reason` `pattern_unreliable`): minimaal 6 laaddagen van dezelfde weekdag binnen de laatste 56 dagen, met een spreiding van hoogstens 0,35.

`sensor.alpha_ems_boiler_legionella_next` — tijdstip

De volgende wekelijkse legionellarun: de laatste run plus 7 dagen. Aangemaakt bij elke boiler (boilerplanning, boilerprognose of een boilerapparaat), ook zonder boilerplanning. Attributen `last_cycle` en `peak_c`. Onbekend met `unavailable_reason` `learning_in_progress` tot een run is gezien.

`sensor.alpha_ems_measured_load_so_far` — kWh

Het verbruik van het hele huis dat vandaag tot nu toe is gemeten, **inclusief EV** (attribuut
`includes_ev: true`; `base_kwh` en `ev_kwh` geven de verdeling). De EV zit al in de
huismeter en wordt nooit opgeteld.

**Standaard uitgeschakeld (#5314).** Deze sensor dubbelt `actual_load_so_far`, die ingeschakeld blijft; schakel hem in het entiteitenregister in als je hem nog nodig hebt.

`sensor.alpha_ems_actual_load_so_far` ("Basisverbruik tot nu toe") — kWh

Het basisverbruik van vandaag tot nu toe, zonder EV en flexibele rollen (attribuut
`excludes`). Sleutel en unieke id zijn ongewijzigd; alleen de naam is anders, dus een nieuwe
installatie krijgt de entiteit-id `sensor.alpha_ems_base_load_so_far`.

`sensor.alpha_ems_expected_remaining_load` — kWh

Wat het plan van nu tot middernacht nog aan verbruik verwacht; nooit negatief.
`sensor.alpha_ems_expected_house_load_today` is gelijk aan `measured_load_so_far` plus
`expected_remaining_load`.

Bij nieuwe installaties standaard uitgeschakeld (#5322), net als `measured_load_so_far`; schakel hem in het entiteitenregister in om hem te zien.

`sensor.alpha_ems_expected_net_import` en `sensor.alpha_ems_expected_net_export` — kWh

Het netto-import- of netto-exportoverschot van het plan voor de rest van vandaag (nooit
negatief). Zonder PV staan ze op onbekend: er wordt dan geen import of export beweerd.
Beide komen uit dezelfde actieve planreeks als `sensor.alpha_ems_lp_plan_series` (import min
export over de kwartieren vanaf nu) en vallen terug op de planverwachting als er geen
planreeks is.

`sensor.alpha_ems_expected_net_import` heeft ook de attributen `plan_totals`,
`horizon_start`, `horizon_end` en `prices_estimated_from` (alleen weergave). `plan_totals`
koppelt elke periode (`rest_of_today`, `tomorrow`, `after_tomorrow` en `horizon`) aan de kWh
van `pv`, `house`, `charge`, `discharge`, `import` en `export`; `rest_of_today` +
`tomorrow` + `after_tomorrow` zijn samen gelijk aan `horizon`. Laden en ontladen zijn het
positieve en negatieve deel van het geplande batterijvermogen. `horizon_start` en
`horizon_end` begrenzen de reeks; `prices_estimated_from` is het begin van het eerste
kwartier waarvan de prijs gemodelleerd is (`null` als dat er geen is).

`sensor.alpha_ems_expected_energy_cost` — EUR

De verwachte energiekosten van het plan voor de rest van vandaag: import kWh maal de
all-in importprijs min export kWh maal de exportwaarde, opgeteld over de resterende
kwartieren van de actieve planreeks (dezelfde rijen als `sensor.alpha_ems_lp_plan_series`).
Accuslijtage en de eindwaarde zitten nooit in de status. Onbekend zonder prijzen.
**Attributen:** `tomorrow_eur` en `horizon_eur` (dezelfde energiekosten voor morgen en voor
de hele planhorizon), `wear_eur` (per periode `rest_of_today`, `tomorrow`, `horizon`:
slijtage in EUR per DC-kWh x ontladen kWh / ontlaadrendement) en `terminal_value_eur` (de
waarde die het plan geeft aan de energie die aan het einde van de horizon in de accu zit:
een getal, dus alleen `horizon` is gevuld en `rest_of_today` en `tomorrow` zijn `null`).

`ng_plan_net_cost` is een ander getal: de kosten van de solver over de hele horizon,
import + export + slijtage (negatieve export is opbrengst), zonder de eindwaarde. Voor de
horizon is `import + export` van de reeks van deze sensor plus `wear_eur.horizon` gelijk
aan `ng_plan_net_cost` binnen de afronding van de rijen. De twee verschillen in bereik
(rest van vandaag tegenover de horizon) en in slijtage; vergelijk ze via `horizon_eur` en
`wear_eur`.

`sensor.alpha_ems_forecast_reliability` — %

100 min de absolute 7-daagse afwijking (bias, %) van de actieve verbruiksverwachting, uit
`forecast_error_trend_load`. Onbekend bij te weinig data (minder dan 96 metingen in het 7d-
en 30d-venster). **Attributen:** `samples`, `window`, `bias_pct` (zolang bekend), `basis` (`100 - |load forecast bias %|`; niet de `confidence.percent` van de diagnostiek, die rijpheid × kwaliteit is), `samples_7d`,
`samples_30d` en `reason` (`too_few_samples`, `trend_bias_missing` of
`active_predictor_missing` zolang onbekend). Dit is niet de op WAPE gebaseerde
nauwkeurigheid in het kwaliteitsrapport van de diagnostiek, dus de twee cijfers verschillen. Het is ook niet het voorspellingsvertrouwen van de diagnostiek (`confidence.percent`): de sensor volgt het venster van geleerde dagen en verandert dus alleen als een dag sluit (niet gedurende de dag) en houdt, omdat de trend wordt bewaard, zijn waarde na een herstart. Tot er een challenger-voorspelling is uitgegeven blijft de sensor onbekend met `unavailable_reason` `no_challenger_forecast` (`comparison_disabled` als de vergelijking bewust uit staat).

### Plansensoren en plan_source

`sensor.alpha_ems_minimum_soc_forecast` — tijdstip

Wanneer de batterij naar verwachting de reservedrempel bereikt. **Attributen:**
`minutes_until`, `reason`, `plan_source`, `basis`.

`sensor.alpha_ems_lp_plan_series` — aantal kwartieren

Het plan per kwartier van de lineaire-programmeerplanner (LP). De toestand is het aantal
kwartieren; de gegevens staan in het attribuut `quarters`, met `step_minutes` en
`battery_kw_sign` (positief = laden, negatief = ontladen). De sensor wordt niet in de
historie bewaard.

**`plan_source` zegt welke planner een entiteit beschrijft.** De van het plan afgeleide
sensoren hebben het attribuut samen met `basis`. De waarde is `lp` (basis `lp_plan`)
precies wanneer er een LP-plan is. Zonder plan valt de code terug op de verouderde waarde
`dp` (basis `dp_plan`). Dat pad wordt verwijderd en is geen strategie om te kiezen. De
LP-planner is de enige optimizer.

### Prijssensoren

`sensor.alpha_ems_import_price` en `sensor.alpha_ems_export_price` — **valuta/kWh**

De all-in prijs van het huidige kwartier, in de valuta van Home Assistant per kWh.
`unknown` als het huidige kwartier geen bekende prijs heeft.

**Attributen:** `known_until` en `prices` (`start`, `step_minutes` = 15, `known_until`,
`values` — één waarde per kwartier vanaf het huidige). De importprijs heeft ook
`market_eur_kwh`.

Ze worden niet in de historie bewaard. **Gebruik als prijsentiteit op het Energiedashboard
is niet geverifieerd.** Reken er niet op.

### Gemeten spiegelsensoren

`sensor.alpha_ems_house_load_power`, `sensor.alpha_ems_solar_power`,
`sensor.alpha_ems_grid_power`, `sensor.alpha_ems_battery_power` (**kW**) en
`sensor.alpha_ems_battery_soc` (**%**)

Spiegels van de entiteiten die je hebt ingesteld, genormaliseerd naar één tekenconventie.
Attributen: `source_entity` en `sign_convention`.

| Sensor | Tekenconventie |
|---|---|
| House Load Power, Solar Power, Battery SoC | altijd nul of positief |
| Grid Power | positief = import, negatief = export |
| Battery Power | positief = laden, negatief = ontladen |

Deze conventie is die van de spiegel zelf en staat los van je ingestelde tekenconventie
voor batterijvermogen.

### Battery Throughput

`sensor.alpha_ems_battery_throughput` — **kWh**, diagnostisch

De energiedoorvoer van de batterij van vandaag. Hij heeft **geen device class en geen state
class**, dus is nooit een bron voor het Energiedashboard en wordt nooit langetermijnstatistiek.
Hij reset met de accumulator in het geheugen. **Attributen:** `equivalent_cycles`,
`nominal_capacity_kwh`.
De waarde is alleen `0.000` voor een dag met gemeten minuten en zonder batterijstroom. Hij is
**onbekend** (reden `no_day_data`) als geen enkele minuut van de lokale dag tot nu toe is
gemeten, dus als elke verstreken minuut onvolledig is of de dag net begonnen is. Dezelfde regel
geldt voor Equivalent cycles today.

## Probleem (binaire sensor)

`binary_sensor.alpha_ems_problem` — device class *problem*

Aan zolang er een probleem is. Het attribuut `issues` lijst korte codes: `repair_open`
(een open reparatie van een probleemfamilie), `fallback_active` en `stale_data` (verouderde
prijzen of PV-voorspelling). Uit met een lege lijst. De informatieve verouderingsmeldingen
hieronder tellen niet mee.

## Netuitval (binaire sensor)

`binary_sensor.alpha_ems_grid_outage` — device class *problem*, diagnostisch

Bestaat op elke installatie. Aan zolang de storingsstatus bevestigd of gedeeltelijk is, uit
zolang het net goed, verdacht, flikkerend of herstellend is, en **onbekend** als er geen
storingsbron gevonden of leesbaar is. Zie [Binaire sensor netuitval](emergency-power.md#binaire-sensor-netuitval)
voor de bronnen en attributen.

---

## EV nu laden (schakelaar)

`switch.alpha_ems_ev_charge_now` — zet een handmatige "nu laden" aan

Zolang de schakelaar aan staat, vraagt het plan de EV-doelstelling zo vroeg mogelijk, of zoveel
als haalbaar is (reden `charge_now_partial`). De schakelaar verandert de invoer van het
plan en schrijft ook de Easee-laadlimiet op de ingestelde maximale stroom zolang de kabel
verbonden is, zelfs als `ev_control_stage` op `shadow` staat (het enige handmatige pad langs de
shadow-fase); uitzetten schrijft limiet 0. De andere schrijfpoorten blijven gelden en laden blijft
geblokkeerd zolang de storingstoestand niet `normal` is. Hij gaat zelf uit bij de doel-SoC (alleen
met EV-planning aan) of als de kabel wordt losgekoppeld; een herstelde aan-stand na een herstart
schrijft pas als de kabel verbonden is.

---

## Verwijderde configuratie-entiteiten

De instellingen die als configuratie-entiteit dubbel bestonden, staan nu alleen nog in de
opties. Deze entiteiten bestaan dus niet meer en hun registervermeldingen worden bij de
volgende start verwijderd:

| Verwijderde entiteit | Uniek id | Waar de instelling nu staat |
| --- | --- | --- |
| `switch.alpha_ems_automatic_climate_control` | `<entry_id>_climate_auto` | Opties, pagina Klimaatautomatisering (`climate_central_on`) |
| `switch.alpha_ems_<ruimte>_auto_control` (één per airco) | `<entry_id>_room_auto_<room_id>` | Opties, pagina Klimaatautomatisering (`climate_excluded_rooms`) |
| `time.alpha_ems_ev_departure_time` | `<entry_id>_ev_departure_time` | Opties, EV-pagina (`ev_departure_time`) |

Pas dashboards en automatiseringen aan die ze gebruikten. De pagina Klimaatautomatisering
werkt de lopende en de opgeslagen status samen bij en zet nooit live airco-regeling aan. Een
handmatige blokkade en de waarnemer blijven ongemoeid.

---

## Inzichtsensoren

Dertien sensoren die uitleggen wat de EMS-planner van plan is en wat het opleverde. Ze lezen de
laatste inzichtmomentopname en zijn `unknown` zolang die er niet is; een onbekende waarde is
nooit `0`.

| Sensor | Entiteit | Eenheid | Toelichting |
|---|---|---|---|
| Next action | `sensor.alpha_ems_next_action` | — | `charge`, `discharge`, `hold`, `curtail`, `export` (an executing net-export target) |
| Decision reason | `sensor.alpha_ems_decision_reason` | — | redensleutel; attributen `binding` en de uitlegparameters |
| Decision explanation | `sensor.alpha_ems_decision_explanation` | — | één zin (NL of EN, volgens de Home Assistant-taal, maximaal 255 tekens) over wat het plan nu doet, met het geschatte eurovoordeel ten opzichte van de batterij ongebruikt laten; toont geen eurobedrag bij onbevestigde tarieven. Een hold noemt precies één eurobedrag (het meerdaagse nettobedrag als die afweging geldt, anders het vasthoudvoordeel) en één alternatief (`discharge_now`, "nu ontladen"); `benefit_eur`, `alternative`, `alternative_cost_eur` en `reasons` (zonder `no_alternative`) tonen datzelfde bedrag en alternatief (alleen weergave; het plan en de schrijfpoorten lezen andere waarden). Een geplande hold die niet wordt uitgevoerd noemt geen bedrag, het alternatief `self_consume` en `benefit_eur` `null`; de reden is `hold_not_executed_no_benefit` (niets waard) of `hold_not_executed_write_budget` (waardevol, maar het dagbudget voor schrijfacties is op). De state en `text_en`/`text_nl` zijn een korte vorm van hele zinnen (maximaal 255 tekens); `text_full_en` en `text_full_nl` bevatten de volledige uitleg, inclusief notities die de korte vorm liet vallen (alleen weergave). Attributen: `action`, `benefit_eur`, `alternative`, `estimate`, `tariffs_confirmed`, `reasons`, `chosen_cost_eur`, `alternative_cost_eur`, `text_en`, `text_nl`, `text_full_en`, `text_full_nl`, `held_at_reserve`, `executed_action`, `executed_reason`, `planned_action`, `plan_differs` (alleen weergave: wat de kwartierbeslissing echt doet tegenover de `action` van het plan, die ongewijzigd blijft), `purchase_value` (wat de batterij-inhoud oorspronkelijk kostte, alleen weergave; `null`-cijfers met een `reason` als onbekend, zie `purchase_value` in de diagnostics). Zolang de batterij op de noodreserve staat, melden deze sensor, de volgende actie en de volgende geplande actie `hold` in plaats van ontladen (`held_at_reserve` is dan waar). Als de uitvoering een geplande lading weigerde (een kleine bijlading terwijl de reserve op peil is, of een bevroren hold met reden `below_reserve`: de batterij zit onder de reserve), melden de volgende actie en deze sensor `hold`, de economische actie `idle` en noemt de beslisreden de weigering; de ruwe planrij blijft zichtbaar in de attributen `lp_row_action` en `planned_top_up_kwh`. Een geplande hold die niet wordt uitgevoerd (de schrijfpoort weigerde hem, of hij levert niets op en beschermt geen lading) wordt over het hele venster als `self_consume` getoond, ook in de rijen van `lp_plan_series`, met de reden `hold_not_executed_no_benefit` ("vasthouden levert niets op; de batterij dekt het huis"); een waardevolle hold die wordt geschreven blijft `hold`. Het besluit in het attribuut `decision` en in de diagnostics `quarter_decision` toont `self_consume` met dezelfde reden; de uitvoering leest nog steeds het bevroren besluit. Het attribuut `decision` heeft ook `floor_pct` (de afgeronde schrijfvloer in procenten, waar de omvormer stopt) en `floor_basis` (`rounded_write_floor`): `below_reserve` vergelijkt de SoC met die vloer en kan dus boven de beleidsreserve verschijnen (alleen weergave). De diagnostics-sectie `battery_plan.lp_intent` bewaart de oorspronkelijke LP-actie in de extra sleutel `lp_intent_raw` Zolang de live-selector in een herstelpoort na een herstart zit (`lp_gate_pending`, `lp_recovering`, `recovery_timeout`) en de reserve-uitlezing ontbreekt of verouderd is, toont de volgende actie de laatst bekende intentie (anders de LP-rijactie, anders `native`) in plaats van `native`, met `recovery` waar en `recovery_reason` gevuld; anders zijn die `false`/`null`. De volgende actie heeft ook `readback_age_s` (leeftijd van de reserve-uitlezing in seconden, `null` als onbekend). Alleen weergave. |
| Destination explanation | `sensor.alpha_ems_destination_explanation` | — | de gekozen bestemming van de volgende kWh (`battery`, `boiler`, `ev` of `export`) uit de EV-schaduwberekening; alleen aangemaakt met de optie EV-schaduw gezamenlijk, en onbekend (nooit 0) met de attributen `unavailable_reason` en `unavailable_reason_text` tenzij het schaduwresultaat `ok` is. Attributen: `reason_en`, `reason_nl`, `runner_up`, een waarde per kWh voor elk alternatief (de boilerwaarde is de ongestuurde boilerkosten per kWh van de nieuwste financiële dag, en `null` zonder boilerplanning of een geschikte dag) en de totalen van het schaduwplan; alle velden staan in `docs/ems-ng/DESTINATION_EXPLANATION_FIELDS.md`. Geeft geen melding |
| Plan horizon | `sensor.alpha_ems_plan_horizon` | h | lengte van het huidige plan |
| Plan net cost | `sensor.alpha_ems_plan_net_cost` | EUR | prognose over een schuivende horizon, geen state class |
| Solve time | `sensor.alpha_ems_solve_time` | ms | meting |
| Active strategy | `sensor.alpha_ems_active_strategy` | — | `lp`, `native`, `off` (`dp` is een verouderde waarde die verdwijnt) |
| System status | `sensor.alpha_ems_system_status` | — | `ok`, `warning`, `problem`: het slechtste resultaat van de installatiecontroles; attributen bevatten de aantallen en de mislukte controle-id's |
| Battery efficiency | `sensor.alpha_ems_battery_efficiency` | % | De round-trip-efficiëntie van de batterij die het plan toepast (geleerd, ingesteld of standaard; attribuut `applied_source` noemt de bron); attributen `configured`, `learned` en `gap_pct` (geleerd min ingesteld). Alleen onbekend als er niets wordt toegepast, met `unavailable_reason` als uitleg |
| Fallback reason | `sensor.alpha_ems_fallback_reason` | — | `unknown` als er geen terugval is |
| Net return today | `sensor.alpha_ems_net_return_today` | EUR | totaal, reset om lokale middernacht |
| Net return this month | `sensor.alpha_ems_net_return_this_month` | EUR | totaal, reset op de eerste van de maand om lokale middernacht; attributes `wear_basis` (`sealed_per_day+current_rate_open_days`: each sealed day keeps its stored wear, only open days use the current wear rate), `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated): the figure is the saving against a house without a battery, not a cash balance, and `soc_adjust_eur` / `soc_revaluation_eur` are a theoretical stored-energy value |
| Net return this week | `sensor.alpha_ems_net_return_this_week` | EUR | totaal, reset op maandag om lokale middernacht; het gerealiseerde geld (zonder herwaardering van opgeslagen energie, zelfde definitie als de maandsensor) van de afgesloten dagen van de week plus vandaag; attributen `incomplete_minutes`, `soc_revaluation_eur`, `wear_basis` (`sealed_per_day+open_day_cash`), `baseline` (`house_without_battery`) en `basis` (`sealed_days+open_day`); categorie diagnostisch, standaard ingeschakeld |
| Net return this year | `sensor.alpha_ems_net_return_this_year` | EUR | totaal, reset op 1 januari om lokale middernacht; het gerealiseerde geld van de afgesloten dagen van het jaar plus vandaag, dezelfde attributen als de weeksensor; afgesloten dagen ouder dan de bewaartermijn zijn niet beschikbaar, de waarde dekt dan minder dagen; categorie diagnostisch, standaard ingeschakeld |
| Start advice | `sensor.alpha_ems_start_advice` | tijdstip | het geadviseerde starttijdstip van een flexibele last; attributen `end`, `cost_eur`, `saving_eur`; niet beschikbaar zonder advies; alleen aangemaakt als een apparaat de rol uitstelbaar heeft |
| Equivalent cycles today | `sensor.alpha_ems_equivalent_cycles_today` | cycles | doorvoer gedeeld door tweemaal de geconfigureerde nominale capaciteit (het plan alleen als terugval); een benadering, geen maat voor batterijgezondheid |
| Forecastfouttrend (load, PV, COP) | `sensor.alpha_ems_load_forecast_error_trend`, `sensor.alpha_ems_pv_forecast_error_trend`, `sensor.alpha_ems_cop_forecast_error_trend` | kWh | 7-daagse MAE van de actieve voorspeller; attributen bevatten MAE en bias over 24 u / 7 d / 30 d, de weektrend (max 12 weken) en aantallen; onbekend bij te weinig data. Elke dag wordt met een basislabel opgeslagen (oudere dagen zonder label tellen als `legacy`) en de vensters 24 u / 7 d / 30 d gebruiken alleen dagen op de huidige basis (het label van de nieuwste opgeslagen dag); `days_excluded_other_basis` telt de dagen die uit een venster zijn gelaten. De weeklijst wordt niet gefilterd: weekemmers hebben geen basis, dus ze bevat alle bases. De load- en COP-sensor blijven onbekend met `unavailable_reason` `no_challenger_forecast` tot er een challenger-voorspelling is uitgegeven (`comparison_disabled` als de vergelijking bewust uit staat); de PV-sensor blijft onbekend met `no_pv_forecast_issued` tot er een PV-voorspelling is uitgegeven |

De twee netto-rendementsensoren hebben de componenten als attributen: `import_saving_eur`,
`export_gain_eur`, `wear_eur`, `soc_adjust_eur`, `total_eur`, plus `discharge_dc_kwh` (de DC-ontlading achter `wear_eur`), `throughput_dc_kwh` en `wear_basis_note` (kosten per cyclus gaan uit van een gelijke verdeling tussen laden en ontladen).

Voor een Lovelace-voorbeeld om te kopiëren, zie [Dashboardvoorbeeld](dashboard.md).

---

## Geld

### Economic Value

`sensor.alpha_ems_economic_value` — **EUR**

**Standaard uitgeschakeld (#5314).** Hij dubbelt `net_return_after_wear`, die ingeschakeld blijft; de diagnostics-sleutel `economic_value` is ongewijzigd.

De gerealiseerde nettowaarde van het LP-grootboek: de som van de afgesloten dagen sinds de
boekhoudstart, hetzelfde cijfer dat `battery_return` deelt door je netto-investering (zie
[Economie](economics.md#één-grootboek-achter-de-financiële-sensoren)).

`0.00` en `unknown` zijn verschillend: `0.00` is een geldige uitkomst. `unknown` draagt
`unavailable_reason` (`no_finalised_days`, `no_finalised_days_in_accounting_period`).

**De vier termen die optellen tot vandaag** — zie [Economie](economics.md):
`realised_today_eur`, `in_progress_interval_eur`, `remaining_expected_today_eur`,
`forecast_revaluation_eur`, samen `total_economic_value_today_eur`.

**De energiewaarde-opsplitsing:** `realised_self_consumption_value_eur`,
`realised_export_value_eur`, `realised_load_shifting_value_eur`,
`realised_energy_value_eur`.

**Verder:** `decision_advantage_eur` (hetzelfde getal als de toestand — een vergelijking
vanaf nu, die je **niet** bij de vier termen mag optellen), `accounting_basis`,
`accounting_unavailable_reason`, `stored_energy_marginal_value_eur_kwh`,
`current_import_price_eur_kwh`, `current_export_price_eur_kwh`, `horizon_from`,
`horizon_to`, `tomorrow_prices_known`.

**`figure_basis` is het nuttigste attribuut op deze sensor.** Het is een lijst die van elk
bedrag zegt of het `measured`, `attributed`, `estimated` of `unclassified` is — en dus
welke getallen je bij elkaar mág optellen.

**Wanneer `unknown`?** `no_finalised_days` (nog geen afgesloten dag), `no_finalised_days_in_accounting_period`,
of `plan_unavailable` buiten LP-sturing.

### Battery Return

`sensor.alpha_ems_battery_return` — **%**

Hoeveel procent van je netto-investering is terugverdiend met werkelijk gerealiseerd
voordeel. Alleen gemeten geld; geen voorspelling.

**Investering:** `gross_investment_eur`, `subsidy_eur`, `other_one_time_credit_eur`,
`net_investment_eur`.

**Resultaat:** `cumulative_realised_benefit_eur`, `remaining_to_recover_eur`,
`recovered_percent`, `average_realised_benefit_per_day_eur`, `sample_days`,
`trailing_30d_eur`, `trailing_90d_eur`.

**Terugverdientijd:** `estimated_payback_date`, `estimated_payback_years`,
`payback_unavailable_reason`. Zolang een terugverdientijd-sensor per apparaat `unknown` is
wegens `insufficient_history`, heeft die ook `sample_days`, `needed_days`, `complete_days` en
`incomplete_day_details`.

**Herkomst:** `investment_date`, `accounting_start_date`, `sealed_through`,
`unsealed_past_days`, `unsealed_by_reason`, `lifetime_history_complete` en meer — die
vertellen welke dagen zijn meegeteld en welke nog niet, en waarom.

**Wanneer `unknown`?** `battery_investment_not_configured` (optie `battery_investment_require_configured` staat aan en er is geen batterijbedrag ingesteld), `no_investment_configured` (de netto investering is nul of negatief, of er is geen aankoopdatum),
`no_finalised_days` (er is nog geen dag afgesloten) of
`no_finalised_days_in_accounting_period`.

### Gerealiseerde besparing en terugverdientijd

`sensor.alpha_ems_savings_versus_no_battery` — **EUR**

Importbesparing plus exportopbrengst ten opzichte van geen batterij en geen slimme boiler,
vóór slijtage. Gerealiseerde waarde over de bewaarde afgesloten dagen; zie
[Financiële definities](../ems-ng/FINANCIAL_DEFINITIONS.md). Attribuut `level` is `realised_cash`, naast `sealed_days` en `period` (ook als `days` en `window`), plus `sealed_dates` (de ISO-datums die echt zijn opgeteld), `system_total_sum_eur` en `baseline_total_sum_eur` (de twee sommen over die dagen; de sensorwaarde is hun verschil; de basissom is `null` bij de sensor zonder batterij en beide sommen zijn `null` zonder opgeslagen dagen). De vergelijkingsbasis staat in `baseline` (`no_battery`), `wear_included` (`false`) en `stored_value_included` (`false`).

`sensor.alpha_ems_savings_versus_self_consumption` — **EUR**

Het totaal van het systeem (nettorendement na slijtage plus de waarde van de verandering in
opgeslagen energie) min het totaal van gewone eigenverbruikssturing over dezelfde stromen.
Opgeslagen dagen zonder basistotaal worden weggelaten en geteld in
`legacy_baseline_days_excluded`. Attribuut `level` is `realised_incl_stored_value`, naast `sealed_days` en `period` (ook als `days` en `window`). De vergelijkingsbasis staat in `baseline` (`plain_self_consumption`), `wear_included` (`true`) en `stored_value_included` (`true`). De dagelijkse afstemming met de financiële dagrijen laat dagen zonder bruikbaar rijcijfer weg en meldt ze in `reconciliation_excluded_dates` (ISO-data, oplopend, hoogstens de 8 meest recente) en `reconciliation_excluded_count` (het volledige aantal); `[]` / 0 zonder of vóór de eerste controle.

`sensor.alpha_ems_net_return_after_wear` — **EUR**

Importbesparing plus exportopbrengst min slijtage. Over de bewaarde afgesloten dagen, dus
de waarde kan dalen wanneer de oudste dag eruit schuift. The attributes `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated) name the baseline: the saving against a house without a battery, wear included, no stored-energy value, not a cash balance. De `baseline` van deze sensor is een ander attribuut dan de basis-id's `no_battery` en `plain_self_consumption` van de twee besparingssensoren hierboven. Attribuut `level` is `after_wear`, naast `sealed_days` en `period`. Zie "Vier besparingscijfers" in [Economie](economics.md).

Kerncijfer voor besparing per periode: dag `ng_net_return_today`, maand `ng_net_return_month`, totaal `net_return_after_wear`. Alle andere besparingscijfers zijn een ander niveau of een andere dagenset. Het diagnostiekblok `savings_definitions` toont dezelfde indeling als `headline_per_period`; de tabel staat in `docs/ems-ng/FINANCIAL_DEFINITIONS.md`.

De attributen `<scope>_<figure>_reason`, `<scope>_<regime>_<figure>_reason`, `<scope>_<regime>_<figure>_reason_code`, `<scope>_<figure>_missing_first` en `<scope>_<figure>_missing_last` (en `today_<figure>_reason`) zijn alleen live: ze staan op de status maar worden niet opgeslagen in de recorder, zodat de opgeslagen attributen onder de recorderlimiet van 16384 bytes blijven. Ze ontbreken in geschiedenisgrafieken en het langetermijnarchief; cijferwaarden, `_days_used` en `<scope>_<figure>_reason_code` blijven wel opgeslagen.

De attributen `missing_days` (ISO-datums, oplopend, maximaal de 8 meest recente) en `missing_days_total` noemen de kalenderdagen binnen het opgeslagen bereik zonder financiële dagrij; leeg / 0 zonder gaten. De attributen `unfigured_days` (ISO-datums, oplopend, maximaal de 8 meest recente) en `unfigured_days_total` noemen de dagen met een rij maar zonder `actual_net_cost_eur`-cijfer; leeg / 0 zonder zulke rijen. Zo'n ontbrekende dag wordt, als het kan, één keer per lokale dag uit recorderstatistieken herbouwd (label `reconstructed`, een schatting); zie [Diagnostics](diagnostics.md).

`sensor.alpha_ems_payback_total` — **dagen**

De investering min het cumulatieve afgesloten nettorendement, gedeeld door het gemiddelde
dagelijkse nettorendement over de laatste 90 volledige afgesloten dagen, opgeteld over alle
apparaten. Er zijn minstens 30 van zulke dagen nodig, anders `unknown` met
`insufficient_history`. Ook `unknown` met een reden als een apparaat geen bekende
investering heeft.

De terugverdientijd-sensoren per apparaat (bijvoorbeeld `payback_battery`) blijven
`unknown` met `insufficient_history` onder 30 volledige dagen en tonen dan `sample_days`
(de volledige dagen in het meelopende venster, de teller die met het minimum wordt
vergeleken) en `needed_days` (30) in hun attributen, zodat je de voortgang ziet. `complete_days` herhaalt
`sample_days`; `incomplete_day_details` somt maximaal de laatste 31 verzegelde dagen met ontbrekende
minuten op (`date`, `incomplete_minutes`, `reason`, `covered_share`, `counts_for_payback`; een dag met minstens 95% dekking en zonder kwartier zonder prijs telt mee). Er wordt
geen vroege schatting getoond.

De terugverdientijd-sensoren hebben ook `payback_seasonal_days`, `payback_seasonal_reason` en
`payback_seasonal_basis`: dezelfde terugverdientijd met het meelopende gemiddelde
vermenigvuldigd met een seizoensfactor uit een vast, openbaar PV-opbrengstprofiel, zodat
metingen van alleen de winter niet de hele voorspelling bepalen (alleen winterdagen geven een
factor boven 1, alleen zomerdagen eronder). De waarde is alleen een getal bij minstens 3
kalendermaanden (elk 10 of meer volledige dagen); anders `null` met `insufficient_history`.
De basis noemt `factor_source` (`static_pv_yield_profile`), `label` (`estimate`), `factor`,
`days_covered` en `months_covered`. Het is een schatting voor weergave; de sensorwaarde zelf
blijft ongewijzigd en geen sturingsbeslissing gebruikt hem.

Elke terugverdientijd-sensor, ook het totaal, heeft een aparte **gerealiseerde** groep naast
de prognosegroep hieronder. Die leest alleen de verzegelde historie en nooit de prognose:

| Attribuut | Groep | Betekenis | Redencodes |
|---|---|---|---|
| `investment_eur` | gerealiseerd | Het bedrag waartegen de sensor meet; niet ingesteld is `null` | |
| `realised_net_saving_eur` | gerealiseerd | Cumulatieve verzegelde nettobesparing na slijtage | |
| `recovered_pct` | gerealiseerd | Terugverdiend deel van de investering, afgerond op twee decimalen (de kaart toont dezelfde waarde) | |
| `annual_return_pct_realised` | gerealiseerd | Gerealiseerde besparing per jaar als percentage van de investering, uit de getelde volledige dagen | |
| `annual_return_reason` | gerealiseerd | Waarom het jaarrendement `null` is | `insufficient_history` (onder 30 getelde dagen), `no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured` |
| `forecast` | prognose | Altijd `true`; markeert de prognosegroep | |
| `forecast_remaining_payback_years` | prognose | Resterende terugverdientijd uit het meelopende gemiddelde | |
| `forecast_annual_return_pct` | prognose | Jaarrendement uit het meelopende gemiddelde | |
| `forecast_basis` | prognose | `trailing_mean` | |
| `forecast_reason` | prognose | Waarom de prognosewaarden `null` zijn | `insufficient_history`, `no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured` |

Een bedrag dat niet is ingesteld is onbekend, nooit nul: de waarden blijven `null` met
`no_investment_configured`. Er wordt geen prijs voor zonnepanelen aangenomen. Het
batterijbedrag (`battery_investment_eur`) voedt ook de slijtagekosten; de bedragen voor
zonnepanelen, warmtepomp en boiler zijn alleen rapportage en veranderen geen plan. Staat de optie `battery_investment_require_configured` aan (standaard uit), dan is een niet ingesteld batterijbedrag hier ook onbekend (`battery_investment_not_configured`) in plaats van de standaard 9.750 EUR netto; slijtagekosten en plan houden de standaard. Zonder gerealiseerde bron zijn de boiler- en
warmtepompsensoren enum-sensoren met als status de vertaalde tekst "Niet van toepassing (… in schaduwmodus)" (statussleutel `not_applicable_shadow`, in de taal van Home Assistant); ze dragen `status: not_applicable_shadow` en `unavailable_reason: no_realised_source` (met `unavailable_reason_text`) totdat er een gerealiseerde bron is geregistreerd
(de boiler draait in schaduwmodus); PV toont `no_realised_benefit` alleen totdat er gemeten dagen zijn.

Elke terugverdientijd-sensor, ook het totaal, heeft daarnaast een aparte, duidelijk gemarkeerde
prognosegroep van precies vijf attributen: `forecast` (altijd `true`), `forecast_remaining_payback_years`,
`forecast_annual_return_pct`, `forecast_basis` (`trailing_mean`) en `forecast_reason`. Die wordt
berekend uit het meelopende gemiddelde van de laatste 30 volledige dagen (het totaal uit de
opgetelde investering, besparing en gemiddelden), anders dan de gerealiseerde attributen die alleen
de verzegelde historie lezen. Onder 30 volledige dagen zijn beide waarden `null` met
`insufficient_history`; een niet-positief gemiddelde geeft `no_realised_benefit`; een onbekend
bedrag geeft `no_investment_configured`. Het verschilt van `payback_seasonal_*` (een seizoensgecorrigeerde
terugverdientijd in dagen). Alleen rapportage (shadow): geen plan of sturingsbeslissing leest het.

Deze sensor wordt alleen aangemaakt als minstens twee apparaten zowel een investeringsbedrag
als een gemeten-opbrengstbron hebben (anders zou hij gelijk zijn aan de ene apparaatsensor, of
onbekend blijven). Wanneer hij niet wordt aangemaakt, wordt een bestaande entiteit stil
verwijderd; er komt geen reparatiemelding.

---

## Bediening

De bediening bestaat uit de regelmodus en de EV-nu-laden-schakelaar. De klimaatinstellingen, het
EV-doelladingsniveau en de EV-vertrektijd zijn opties (zie *Verwijderde configuratie-entiteiten*).

### Control Mode

`select.alpha_ems_control_mode` — **de enige schrijfbare entiteit**

| Getoond | Opgeslagen | Betekenis |
|---|---|---|
| Off | `off` | Kijkt mee, stuurt niets |
| Shadow | `shadow` | Beslist volledig, verstuurt niets |
| Live | `active` | Toegestane acties mogen worden verstuurd |

De opgeslagen waarde `active` en het label "Live" verschillen met opzet: `active` is wat
elk opgeslagen document al zegt, "Live" is het duidelijkere woord.

Wisselen van stand vernieuwt het plan direct, zonder vertraging.

Zie [Veiligheid en bediening](control-and-safety.md).

---

## Noodreserve (optioneel)

Deze acht sensoren bestaan alleen als de noodreserve in de opties aan staat. Staat die uit, dan worden ze niet aangemaakt en verandert het aantal hierboven niet. Een sensor is niet beschikbaar (nooit 0) tot de eerste reservebeslissing er is. Geen postcode, coördinaten of API-sleutel staat in een attribuut.

| Naam | Entiteit | Eenheid | Attributen |
|---|---|---|---|
| Noodreserve | `sensor.alpha_ems_emergency_reserve_percent` | % | — |
| Noodreserve energie | `sensor.alpha_ems_emergency_reserve_kwh` | kWh | — |
| Noodstroomduur | `sensor.alpha_ems_emergency_backup_hours` | h | — |
| Reden noodreserve | `sensor.alpha_ems_emergency_reserve_reason` | text | level, reason_code, window_start, window_end, next_change_at, next_change_reason |
| Weerwaarschuwingen | `sensor.alpha_ems_emergency_weather_warnings` | count | warnings (phenomenon, level, valid_from, valid_to) |
| Stroomonderbrekingen | `sensor.alpha_ems_emergency_interruptions` | count | interruptions (start, end, planned, source) |
| Kosten noodreserve | `sensor.alpha_ems_emergency_reserve_cost` | EUR | — |
| Gezonde bronnen | `sensor.alpha_ems_emergency_sources` | count | sources (status, fetched_at, age_s, detail) |

---

## Migratie- en vervangingstabel

**Alleen de als *vervallen* gemarkeerde entiteiten zijn weg.** Elke andere entiteit op deze pagina bestaat nog. Verouderde
entiteiten krijgen een reparatiemelding en een attribuut `deprecated_use`, en verdwijnen in
een latere release.

| Oude entiteit | Nieuwe plek | Gedrag van de historie |
|---|---|---|
| `sensor.alpha_ems_learning_days` | `sensor.alpha_ems_load_forecast_error_trend` | Zelfde `unique_id`: historie blijft tot verwijdering |
| `sensor.alpha_ems_forecast_error_yesterday` | `sensor.alpha_ems_forecast_reliability` | Zelfde `unique_id`: historie blijft tot verwijdering |
| `sensor.alpha_ems_throughput_today` (ng_throughput_today, vervallen) | `sensor.alpha_ems_battery_throughput` (geen energiesensor) | **Verwijderd.** De entiteit wordt niet meer aangemaakt; Battery Throughput is dezelfde waarde. De registervermelding wordt bij het opstarten verwijderd; de recorder-historie blijft. Een reparatiemelding noemt de vervanger zolang de vermelding bestaat |
| `sensor.alpha_ems_learning_confidence` (vervallen) | `sensor.alpha_ems_load_forecast_error_trend` | **Verwijderd.** De entiteit wordt niet meer aangemaakt. Registerregel en historie blijven; een reparatiemelding noemt de vervanger zolang de regel bestaat |
| `sensor.alpha_ems_forecast_error_7_days` (vervallen) | `sensor.alpha_ems_forecast_reliability` | **Verwijderd.** De entiteit wordt niet meer aangemaakt. Registerregel en historie blijven; een reparatiemelding noemt de vervanger zolang de regel bestaat |
| Prijssensoren van Frank Quarter Prices | `sensor.alpha_ems_import_price` / `sensor.alpha_ems_export_price` | Zie [Migreren van Frank Quarter Prices](migration-frank-quarter-prices.md) |

- Een entiteit met dezelfde `unique_id` behoudt zijn historie.
- Na verwijdering van een verouderde entiteit blijven de langetermijnstatistieken in Home
  Assistant staan als wezen. Niets ruimt ze op.
- **Migratie naar beta.61.** De vervallen sensoren hierboven worden vervangen door de
  verwachtingssensoren (`expected_remaining_load`, `actual_load_so_far`,
  `forecast_reliability`). Pas dashboards en automatiseringen aan die ze gebruikten; de
  reparatiemelding noemt de vervanger.
- De nieuwe entiteiten van deze release (prijzen, spiegels, planreeks, probleem,
  doorvoer) zijn toevoegingen en vervangen niets anders.

---

## En het logboek?

**"Trading Log" is geen entiteit.** Er is geen `sensor.alpha_ems_trading_log`. Het is een
weergave in het Home Assistant-logboek, gevoed door gebeurtenissen die *Economic Action*
afvuurt bij elke overgang in de levensloop van een campagne.

[docs/TRADING_LOG.md](../TRADING_LOG.md) bevat een uitgewerkt voorbeeld met YAML dat je
kunt overnemen.

---

## Verder lezen

[Economie](economics.md) · [Hoe werkt Alpha EMS?](how-it-works.md) ·
[Diagnostiek](diagnostics.md)
