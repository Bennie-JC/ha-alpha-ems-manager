🇳🇱 **Nederlands** | 🇬🇧 [English](../en/diagnostics.md)

# Diagnostiek

**In één zin:** de diagnostiek beantwoordt "waarom deed Alpha EMS dit?" — deze pagina
vertelt waar je per vraag moet kijken.

## Waarom begon een kwartier ca. 30 s te laat? (`quarter_start_same_tick`)

Op 27-12 begon het eerste exportkwartier van 16:45 UTC pas om 16:45:30 met dispatchen. Oorzaak: vanaf een kwartierstart geeft de fysieke tick `skipped_awaiting_refresh` terug tot de grensvernieuwing klaar is (#4400); die duurt ca. 30 s, dus ook een rij die al in het bevroren schema staat wordt pas bij de volgende tick van 30 s uitgevoerd. Optie `quarter_start_same_tick` (standaard uit) laat de grenstick direct handelen als een vóór de grens toegelaten schema een uitvoerbare rij bevat die daar begint. Een rij die niet in het bevroren schema staat wordt nog steeds door de vernieuwing zelf toegelaten en kan pas starten als die geschreven heeft; dat verandert niet. De 10 %-grens en de registers van de omvormer blijven onaangeroerd.

## Waarom dit belangrijk is

Bijna elke beslissing van Alpha EMS is te herleiden. De download bevat het hele plan, de
redenen, de tussenstappen en de gemeten uitkomst. Dit is geen lijst van alle velden — het
is een lijst van vragen.

## De download maken

**Instellingen → Apparaten en diensten → Alpha EMS Manager → Diagnostiek downloaden**

Je krijgt een JSON-bestand. Er staan geen inloggegevens in (geheime opties zijn geredigeerd)
en geen volledige geschiedenis.

---

## Krijgt Alpha EMS alle bronnen binnen?

**Kijk in:** `sources`

Per bron staat er of hij gevonden is, wat zijn huidige waarde is en welke eenheid hij
publiceert. Ontbreekt er iets, dan zie je hier welke.

**Kijk ook in:** het blok met de bedieningsentiteiten. Daar staat welke van de
AlphaESS-entiteiten ontbreken of onbereikbaar zijn — inclusief
`input_boolean.alpha_ems_dispatch_owner` en `automation.alphaess_dispatch_reset_full`.

---

## Is de voorspelling gezond?

**Kijk in:** `learning` en `confidence`

- De grenzen en terugvalwaarden van elke leerder staan in [Leerlimieten](learning-limits.md) (de Engelse pagina: [Learning limits](../en/learning-limits.md)).
- `measured_valid_intervals` loopt op → je huisverbruikssensor levert bruikbare gegevens
- `measured_coverage` hoog maar `baseline_coverage` laag → je EV-sensor is het probleem,
  niet je huisverbruikssensor
- `confidence` toont de losse onderdelen: dekking, actualiteit, stabiliteit, balans

**Kijk in:** `forecast_history` voor hoe goed de voorspellingen tot nu toe waren,
uitgesplitst naar hoe ver vooruit ze werden gemaakt en naar tijdstip van de dag.

`forecast_history.quality.rolling` (huislast min EV) is inclusief flexibele verbruikers: airco en boiler zitten in zowel de voorspelde als de gemeten kant. De sleutels en waarden zijn ongewijzigd; `forecast_history.quality.rolling_label` (`en`, `nl`) zegt dat. Ernaast geeft `forecast_history.quality.base_basis` de bias over 7 dagen op basislast-basis, met airco en boiler van beide kanten afgehaald: `bias_pct`, `days_used`, `days_excluded_no_role_samples`, `roles`, `window_days`, `basis` en `explanation` (`en`, `nl`). Dagen zonder rolmonsters worden uitgesloten en geteld, nooit met nul aangevuld; bij `days_used` 0 is het cijfer leeg en wordt er niets beweerd. Feestdagen worden als weekend getypeerd; de periode kerst-nieuwjaar wordt niet apart getypeerd, wat in die dagen extra bias kan geven. Alleen rapportage: geen voorspelling, plan of batterijgedrag gebruikt het.

`forecast_history.quality.error_by_driver` (`7_days`, `14_days`) splitst de voorspelfout van het verbruik per oorzaak: per vlag (`airco_active`, `absent`, `holiday`, `weekend`, `heating_day`) de bias % en WAPE % van de dagen waarop de vlag waar of onwaar is, met dagaantallen (`true`, `false`, `unknown_days` tellen op tot de beoordeelde dagen). De invoer per dag staat in het veld `load_error_drivers` van de beslisdagrij (`error_kwh`, `actual_kwh`, `airco_kwh`, `ev_kwh`, `boiler_kwh`, `deferrable_kwh` uit het leerdagrecord, `weekday`, `holiday`, `absent`, `outdoor_mean_c`; onbekende delen zijn `null` met een reden in `reasons`). De splitsing is beschrijvend, geen causaal model: een dag kan in meerdere groepen vallen. Alleen vastleggen: geen voorspelling, plan of batterijgedrag gebruikt het. De beslisdagrij legt ook `pv_error_day_parts` vast (PV-voorspellingsbias % en WAPE % per dagdeel `morning`, `midday`, `afternoon`) en `pv_error_eur` (de `missed_forecast_eur` van de dag als `sum_eur` met aantallen dagen met en zonder waarde); beide zijn `null` met `no_source` in `reasons` voor een dag zonder PV-snapshot, en oudere rijen decoderen met `null`. Alleen vastleggen: geen voorspelling, plan of batterijgedrag gebruikt ze.

---

## Zit airco-energie in de geleerde basis? (`learned_base_airco_shadow`, `load_double_count_check.airco_in_base`)

**Kijk in:** `learned_base_airco_shadow` en `load_double_count_check.airco_in_base`

De geleerde basislast haalt standaard alleen de EV eraf. Gemeten airco-energie blijft er dus in zitten.
De optie `learned_base_subtract_airco` (standaard uit, geavanceerde opties) haalt de airco er ook af,
zoals de EV; de `baseline_definition` in de diagnostiek eindigt dan op `+airco` (alleen-EV-tellers blijven alleen-EV).
`learned_base_airco_shadow` toont het verschil per gesloten dag, alleen-lezen; niets wat het
plan leest verandert:

- `mean_kwh_per_day_ev_only`: de geleerde basis per dag zoals nu gebruikt (EV eraf).
- `mean_kwh_per_day_without_airco`: dezelfde basis met ook de gemeten airco-energie eraf.
- `airco_kwh_per_day_mean`: de gemeten airco-energie per dag.
- `per_day`: één item per geldige dag met `day`, `ev_only`, `without_airco` en `airco` (kWh).
- `days_valid`, `days_requested`: een dag is alleen geldig als elk kwartier een huis-, EV- (indien
  verwacht) en airco-meting heeft; een gat sluit de hele dag uit, er wordt niets met nul gevuld.
- `reason`: `no_airco_role` (geen airco-rol ingesteld), `no_valid_days` of `null`.

`load_double_count_check.airco_in_base` zegt met een benoemde regel of airco-energie in de
geleerde basis zit: aandeel = `airco_kwh_per_day_mean` / `mean_kwh_per_day_ev_only`. Met minstens
`days_needed` (3) geldige dagen geeft een aandeel van `min_share` (0,05, constante
`AIRCO_IN_BASE_MIN_SHARE`) of meer `verdict: in_base` (`reason: airco_in_base`), een lager aandeel
`not_in_base` (`reason: airco_not_in_base`). Anders `verdict: unknown` met `reason`
`insufficient_days`, `no_airco_role` of `no_airco_data` (geen blok beschikbaar). De sleutels
`share`, `days_valid`, `days_needed` en `min_share` worden getoond. Het bestaande uitlijningsoordeel
verandert niet.

`load_double_count_check.rejected_detail` toont de laatste 7 afgewezen dagen, nieuwste laatst,
elk met `day`, `reason` en, bij `no_actual` en `no_plan`, `quarters_planned`, `quarters_actual`
(`null` bij een oude accumulator), `quarters_overlap`, `needed` en `n_expected`. Een dag met
`quarters_overlap` onder `needed` laat zien of de plan-kant of de meetkant tekortschiet. De
tellers, `verdict` en `reason` veranderen niet.

`role_backfill` en `heating_fit_backfill_shadow` (alleen diagnostiek, niets wat het plan leest
verandert): bij het opstarten worden, op de achtergrond, de airco-/boilerkwartieren die een herstart
leeg liet in de opgeslagen rolreeksen teruggelezen uit de recorderstatistieken. `role_backfill` toont
elk aangevuld kwartier (`role`, `start_utc`, `kwh`, `provenance: recorder_backfill`). Een kwartier
zonder volledige statistiek blijft leeg en wordt niet getoond. Het resultaat is een overlay in het
geheugen die bij elke start opnieuw wordt berekend; de opgeslagen reeksen en het geleerde
`thermal`-model krijgen haar nooit. Alleen `learned_base_airco_shadow`, `load_double_count_check`
(via het airco-blok) en `heating_fit_backfill_shadow` (een tweede `fit_heating`-aanroep op de
samengevoegde dagen, `null` zonder aangevulde kwartieren) gebruiken haar.

`role_gap_report` (alleen registratie, niets wat het plan leest verandert) toont per gesloten dag
(vandaag uitgesloten, nieuwste 30 dagen, nieuwste laatst) hoeveel kwartieren een rolmeting missen, voor
`airco` en `boiler`:

- `per_day`: `day`, `interval_count`, `household_missing_quarters` (kwartieren waarin de
  huismeting zelf ontbreekt), `base_valid` (dezelfde regel als de geleerde basis: onwaar zodra een
  kwartier een meting mist) en `roles.<airco|boiler>` met `missing_quarters`, `reason`,
  `first_missing_slot` en `last_missing_slot` (kwartierindex van de dag, `null` zonder gat).
- `reason`, alleen afgeleid uit het opgeslagen record: `role_absent` (die dag geen reeks voor de rol,
  dus niet vastgelegd), `quarters_not_recorded` (reeks aanwezig met minstens één leeg kwartier) of
  `none`. Een herstart wordt nooit als reden genoemd: vergelijk het eerste en laatste ontbrekende slot
  met een bekende herstarttijd met de hand.
- Samenvatting: `days_total`, `days_base_invalid`, `days_invalid_by_role_gaps_only` (ongeldig terwijl
  `household_missing_quarters` 0 is) en `missing_quarters_histogram` (ontbrekende rolkwartieren van de
  dag, de grootste van de twee rollen, naar het aantal dagen).

`tolerant_shadow` (alleen schaduw en weergave; niets wat het plan, de leerder of `LearnedState` leest
verandert) bestaat alleen met de optie `tolerate_role_gaps` aan; met de optie uit is de sleutel `null`. Het
toont hoe de geleerde dagen eruit zouden zien als tot 4 ontbrekende airco-/boilerrolkwartieren per dag werden
getolereerd (elk aangevuld met het gemiddelde van de naaste buren), naast de live waarden:

- `extra_valid_days`: dagen die live ongeldig zijn maar met tolerantie geldig (`day`,
  `filled_role_quarters`). Een dag met meer dan 4 ontbrekende rolkwartieren staat in geen van beide.
- `heating_fit_live` en `heating_fit_tolerant`: `status` en `days` van `fit_heating` op de live dagen en
  op de tolerante dagen (een tweede aanroep alleen voor diagnostiek op een lokale lijst; de opgeslagen
  `thermal`-fit verandert nooit). `too_few_days` betekent minder dan 14 dagen met een temperatuur.
- `learned_base_airco_live_days_valid` en `learned_base_airco_tolerant` (de sleutels van
  `learned_base_airco_shadow`, berekend met tolerantie) en `double_count_tolerant`, het oordeel van
  `load_double_count_check` op dezelfde uitlijnrijen met dat tolerante airco-blok. Het oordeel kan
  `unknown` blijven: dagen afgewezen als `no_actual` worden door tolerantie niet hersteld.
- `max_missing_role_quarters`: de tolerantie (4).

---

## Waarom is de weer-backtest leeg? (`load_backtest.weather_diagnosis`)

Het blok `load_backtest` scoort de weerbron op opgeslagen gesloten dagen. Staat de weerbron op `no_temperature_history`, dan staat er ook een `zero_reason` (`no_day_temperatures`, `fewer_than_7_prior_days_with_temperature` of `no_usable_temperature_fit`). Het blok `weather_diagnosis` ernaast toont alleen aantallen, leeftijden en vlaggen (geen temperaturen, geen entiteit-id's):

- `obs_hours_closed`, `obs_hours_with_value`: gesloten uren in de buitentemperatuurbuffer en hoeveel daarvan een waarde hebben.
- `obs_last_sample_age_min`: minuten sinds de nieuwste leesbare kwartiersample (`null` zonder).
- `obs_open_hour_samples`: samples in het nog open uur.
- `outdoor_entity_readable`: of de buitentemperatuurbron (de airco-buitensensor, anders de weerentiteit) nu een geldige meting geeft.
- `heating_status`: status van de verwarmingsfit; de airco-terugtelling vraagt `ok`.
- `backtest_rows`, `days_with_temperature`, `backtest_scored_quarters`, `backtest_status`, `backtest_zero_reason`: gesloten dagen, dagen met een gemiddelde temperatuur en het 28-dagenresultaat van de weerbron.

## Hoeveel kwartieren werden door een herstart verstoord? (`bias_evidence.external_quarters`)

`bias_evidence.external_quarters` telt de dagen (`days`, de laatste 30 gezien) en kwartieren (`quarters`) met de tag `external_installation` die de leerders en de modelfoutstatistieken tegenkwamen. `enabled` is de optie `learning_skip_external` (standaard uit); `mode` is `shadow_would_skip` als die uit staat (alleen geteld, niets overgeslagen) en `skipped` als die aan staat. Het blok stuurt niets aan.

## Waarom kocht Alpha EMS *niet*?

**Kijk in:** `sensor.alpha_ems_economic_action` → `execution_blocked_reason`

Meestal is het één van deze:

| Reden | Wat je doet |
|---|---|
| `execution_not_enabled` | Zet *Allow Alpha EMS to send commands* aan |
| `mode_not_active` | Zet Control Mode op Live |
| `action_not_executable` | Deze actie heeft geen aansturing (`serve_load`) |
| `no_primitive_curtail` | Terugregelen van zon bestaat hier niet |
| `none` | Er staat niets in de weg |

Staat er niets in de weg en gebeurt er tóch niets, kijk dan naar het plan zelf: mogelijk
haalde de aankoop je drempels niet. Dan is `minimum_trade_gain_eur` of
`grid_charge_margin_eur_per_kwh` de verklaring.

---

## Waarom verkocht Alpha EMS *niet*?

Dit is de meest gestelde vraag bij een hoge avondprijs, en meestal is het antwoord dat het
klopt. Zie [voorbeeld 8](how-it-works.md#8-hoge-prijs-en-toch-niet-verkopen).

**Kijk in:** `execution_blocked_reason` voor `battery_export_not_permitted` — dan staat
*Allow selling from the battery* uit.

**Kijk anders in:** het plan. Verkopen wordt geweigerd als de opbrengst niet opweegt tegen
wat die energie je huis later bespaart, of als de reserve erdoor onveilig zou worden. Dat
laatste is absoluut: geen prijs koopt een reserveovertreding af.

**Kijk ook naar:** `retention_gate`. Staat daar `refused_export_superior`, dan won
verkopen juist wél van bewaren.

---

## Heeft de campagne zijn doel gehaald?

**Kijk in:** het lifecycle-event `removed` van de campagne (de sensor is vervallen in 2.4)

| Veld | Betekenis |
|---|---|
| `planned_kwh` | Het bevroren doel |
| `realised_kwh` | Wat er werkelijk is geleverd |
| `shortfall_kwh` | Het verschil |
| `result` | `success`, `partial`, `canceled`, `failed`, `not_executed`, `superseded` |
| `completion_reason` | Waarom hij eindigde |

`campaign_objective_reached` betekent dat het doel echt gehaald is; `window_ended`
betekent dat de tijd op was. Sinds beta.40 spreken die twee elkaar niet meer tegen.

⚠️ Een geleverde hoeveelheid is op zichzelf geen succes. Alleen het bevroren doel, binnen
`success_tolerance_kwh`, telt.

---

## Kwam de uitvoering overeen met het plan?

**Kijk in:** het `execution`-blok

Daar staat naast elkaar wat Stage A verwachtte van productie, huisverbruik en het net, en
wat er werkelijk gebeurde. Verder hoeveel energie de batterij heeft bereikt, welk vermogen
de regelaar vroeg, en waarom hij niet méér vroeg.

**Op het uitvoerende kwartier:**

| Veld | Betekenis |
|---|---|
| `battery_objective_realized_this_quarter_kwh` | Wat het plan vroeg en kreeg |
| `battery_absorbed_extra_this_quarter_kwh` | Gratis zon die er bovenop is bewaard |
| `battery_realized_this_quarter_kwh` | De twee bij elkaar |
| `retention_authorised_this_quarter` | Of gratis zon bewaren de moeite waard was |
| `absorption_gate` | Waarom, in één woord |

**Loopt het `run_id` elk kwartier op** of telt de revisie bij elke verversing? Dat is een
fout die het melden waard is. Het `plan_id` van Stage A hoort wél elke vijftien minuten te
veranderen — dat is de schuivende horizon.

**Staat de optie enkele plan-autoriteit aan?** Het controlerapport bevat
`execution_single_authority` (`true` standaard volgens D-0513; `false` alleen als je het in de opties uitzet, pagina
*Regelmodus en toestemmingen*). Staat de optie uit, dan zijn het uitgevoerde plan en de
schrijfacties die van het bevroren plan. Staat de optie aan, dan vervangt een nieuwere publicatie die de lopende run bevestigt het
bevroren schema vanaf de volgende kwartiergrens, en `execution_splice` meldt of die splice liep, vanuit welke
publicatie (`from_plan_id`, `from_revision`, `at`) en of er een rij veranderde (`rows_changed`). Het is `null` zolang
de optie uit staat. Staat de optie aan, dan neemt een nieuwere publicatie van een *andere* intentie (bijvoorbeeld een `grid_charge`-nacht na een bevroren `net_export`-plan) ook een lopende run over die geen open rij en geen actieve dispatch heeft, zodra de eerste uitvoerbare rij van de publicatie binnen één planningsinterval begint; de run eindigt dan als `plan_replaced`. De optie `execution_open_row_refresh` (zelfde pagina; Mode: off by default (option execution_open_row_refresh)) werkt alleen als ook `execution_single_authority` aan staat. Staat ze aan en is er voor het lopende kwartier nog geen dispatchvermogen geschreven, dan wordt de schemarij die nu geldt vervangen door de rij van het huidige LP-planbeeld voor dat kwartier (`lp_plan_view()` en daarna `plan_to_quarter_rows`); `run_id`, `plan_id` en `admitted_at` blijven. `execution_splice.open_row_refresh` legt dan `ran`, `at`, `quarter_start`, `from_kwh`, `to_kwh` en `refused_reason` vast (`power_written`, `no_open_row`, `no_lp_row`, `not_executable`, `intent_mismatch`, `not_better`, `quarter_decision_hold`, of `no_affirmed_run` als geen bevestigde run is gesplitst; `null` bij een overname). De sleutel ontbreekt zolang de optie uit staat, en ook zolang `execution_single_authority` uit staat (lees `execution_single_authority` in hetzelfde rapport om te zien waarom).

**Is het plan onder een lopende lading naar hold gedraaid?** De optie `execution_stop_on_live_hold` (pagina *Regelmodus en toestemmingen*) staat standaard uit. Indien aan stopt een live hold-besluit (`hold`, of `self_consume` met `hold_not_executable`) een lopende eigen laad- of exportrij met stopreden `quarter_decision_hold` (rij-scope), ook na de eerste twee minuten van het kwartier; de refresh start of herschakelt dan niets meer voor dat kwartier en het kwartier wordt als afgebroken gemarkeerd, zodat een terugval naar laden niets start. Een herstellading onder de reserve blijft doorlopen. Los daarvan toont `execution.live_hold_conflicts` elk kwartier waarin de live beslissing een hold is (`hold`, of `self_consume` met `hold_not_executable`) terwijl een eigen laadrun open staat. Vermeldingen hebben een `kind`. `live_hold_flip` (de live beslissing is een hold onder een gelatchte lading) heeft `quarter_start`, `detected_at`, `latched_action`, `live_decision`, `hold_reason` en `would_stop` (altijd `true`: wat de optie doet als ze aan staat). `reserve_hold_during_charge` (een hold-verhoging van de back-upreserve terwijl een eigen laadrun open staat) heeft `quarter_start`, `detected_at`, `reserve_pct` en `written_at`. De lijst is alleen een schaduwregistratie, bevat één vermelding per kwartier en bewaart de nieuwste 64. `live_hold_flip`-vermeldingen hebben ook `stop_route` (`live_hold_stop` als `execution_stop_on_live_hold` aan staat, anders `none`) en `post_stop_peak_ref` (leeg tot een stop in dat kwartier landt, daarna de `stop_at` van het bijbehorende `execution.post_stop_peak`-record). De optie `execution_post_stop_peak_shadow` (pagina *Regelmodus en toestemmingen*, standaard aan sinds D-0497) laat de coordinator na elke eigen stop 30 s lang elke seconde batterij- en netvermogen meten en publiceren als `execution.post_stop_peak`, een lijst van de nieuwste 32 records. Een record heeft `stop_at`, `reason`, `scope`, `applied_kw_before`, `window_s`, `max_battery_discharge_w`, `max_grid_export_w`, `t_max_discharge_s`, `t_max_export_s` (seconden na de stop), `samples`, `discharge_wh_over_load` (energie die de batterij boven de huisbelasting ontlaadde), `export_wh` en `sign_convention` (`battery: negative_is_charge`, `grid: positive_is_import`). Alle waarden zijn positieve watts of wattuur; de energiecijfers zijn sample-and-hold-integralen en slechts indicatief. `flag` is `post_stop_discharge_spike` als de batterij na een stop die een lading beëindigde (`applied_kw_before` onder 0) boven 2000 W ontlaadde, of het net boven 2000 W exporteerde. Dezelfde optie legt ook de 30 s na elke eigen rijstart vast: het record heeft `kind: start` en `start_at` (in plaats van `stop_at`), `applied_kw` (het vermogen van de gestarte rij) en dezelfde meetvelden; elk record heeft `kind` (`stop` of `start`, een record zonder `kind` geldt als `stop`). Een startrecord krijgt de vlag `post_start_discharge_spike` als de batterij boven 2000 W ontlaadde of het net boven 2000 W exporteerde terwijl het eigen vermogen van de gestarte rij onder 2000 W ligt. Een start en een stop binnen 30 s houden elk hun eigen record. **Uitgevoerde versus geabsorbeerde export.** De uitgevoerde export is wat de batterij opdracht kreeg te leveren (de eigen rij); de geabsorbeerde export is wat werkelijk over de netmeter ging, inclusief een transiënt die de omvormer bij een modewissel toevoegt. De records meten het tweede: vergelijk `max_grid_export_w` en `export_wh` met het opgedragen rijvermogen om te zien hoeveel export de rij niet had opgedragen. Het is alleen een schaduwregistratie: ze schrijft niets en wijzigt geen beslissing. `execution.planner_flaps` toont elk moment waarop een kwartier dat in het vorige plan uit het net laadde niet meer laadt terwijl ongeveer dezelfde energie (binnen 10 % of 0,05 kWh) in een goedkoper kwartier verschijnt dat eerder niet laadde. Vermeldingen hebben `quarter_from`, `quarter_to`, `price_from`, `price_to`, `advantage_eur_kwh`, `energy_kwh` en `detected_at` (het anker van het plan). Het is alleen een schaduwregistratie (geen gedragswijziging), bevat één vermelding per kwartierpaar en bewaart de nieuwste 64. De optie `execution_stop_wait_dispatch_inactive` (zelfde pagina) staat standaard aan (Mode: on by default, correctie, D-0497); met de optie uit gedraagt de stop zich als voorheen. Indien aan wordt een eigen stop via het stoppad tweefasig: de enable-uit blijft gelijk en de opruiming wacht tot Dispatch Start 0 meldt in een meting die nieuwer is dan de stop. Tijdens het wachten wordt geen vermogens- of cutoff-waarde geschreven en blijft de eigenaarsmarker aan. Meldt het register na 2 polls (circa 10 s, gecontroleerd bij de volgende fysieke tick) nog geen 0, dan volgt een beperkte opruiming (duur, PV aan, marker uit; geen vermogen, geen cutoff). `execution.last_stop.cleanup_reason` toont hoe de opruiming eindigde: `start_register_inactive` (volledige opruiming nadat het register 0 meldde) of `start_register_timeout` (beperkte opruiming). De sleutel ontbreekt zolang de optie uit staat. De wachtende opruiming staat alleen in het geheugen en vervalt zonder schrijfactie als een nieuwe dispatch wordt gestart of de dispatch niet meer van ons is; na een herstart geldt de vrijgave van een verouderde marker. De noodstop is niet geraakt. `execution.readback_mismatches` toont de nieuwste 20 gefaseerde dispatch-schrijfacties die niet terug te lezen waren, elk met `at`, `attempt` (1 of 2), `fields` (de afwijkende van `mode`, `power`, `cutoff`, `duration`, `pv`), `expected` en `got` per veld, `delta` (got min expected, `null` bij een niet-numerieke of ontbrekende waarde), `tolerance` (de toegepaste tolerantie, `null` voor `mode` en `pv`), `retry_landed` (`true` op een attempt-1-vermelding als attempt 2 wel terug te lezen was) en `kind` (`unavailable` als een waarde ontbrak, anders `mismatch`). `execution.readback_mismatch_counts` telt elk afwijkend veld en wordt niet door die lijngrens beperkt; `execution.readback_mismatch_max_abs_delta` bevat de grootste absolute `delta` per numeriek veld. De waarschuwing in het log noemt de afwijkende velden als `veld expected->read`. Beide zijn leeg als er niets is vastgelegd; het is een passieve registratie en wijzigt geen schrijfactie, herpoging of beslissing. `execution.readback_alternation_accepted_count` telt de dispatch-veld-uitlezingen die als geland zijn aanvaard terwijl alleen de duur afweek, en `execution.readback_alternation_accepted` toont de nieuwste 20 (`at`, `attempt`, `expected_duration`, `got_duration`, `run_id`). Alleen aanvaard als de uitgelezen duur de andere waarde van het dead-man-paar (3,0/2,5 min) is (dus ook bij de eerste schrijfactie van een run en als de uitlezing één stap achterloopt), terwijl alle andere velden kloppen (modus 1 vraagt nog steeds negatief vermogen). Nooit aanvaard: een duur van 5 min of een andere waarde, het 5/10-minuten-terugvalpaar, of een duurafwijking samen met een ander veld. Die blijven gewone mismatches. Aanvaarde gevallen staan niet in `readback_mismatches`. Een uitlezing van modus, vermogen, afsluitpercentage of reserve die na de herpoging nog afwijkt beëindigt de campagne met stopreden `readback_mismatch` (gelezen één refresh na de mislukte verzending) (getoond als *Read-Back Mismatch*), nooit `safety`; echte gevaren houden `safety`.

**Staat de omvormer in zelfverbruik tussen een laadstop en de volgende hold?** De optie `execution_hold_after_charge_stop` (pagina *Regelmodus en toestemmingen*, standaard uit) zet de vluchtige dispatch-hold direct nadat een eigen laadrij is gestopt en het volgende kwartier een hold is: na de geverifieerde stop en de volledige opruiming één dispatch-arm in modus 2 met vermogen 0 en een cutoff van minstens de floor-hold, de actuele SoC en de teruggelezen omvormer-cutoff (eerst de marker-claim, met geverifieerde terugkoppeling). Er wordt geen backupreserve of persistent register geschreven en de omvormer-cutoff blijft onaangeroerd. Bij een campagne- of abortstop, tijdens een uitval, na de timeout-opruiming (beperkt), zonder bevestigde korte dead-man, bij een onleesbare SoC of cutoff, of bij verloren eigenaarschap wordt niets geschreven. Of zelfverbruik in zo'n gat financieel beter is, is een beslissing van de planner en niet van deze optie. Met `execution_post_stop_peak_shadow` aan legt `execution.stop_hold_gap` elk zo'n gat vast (met de optie aan of uit): een lijst van de nieuwste 20 records met de sleutels `stop_at`, `quarter_start`, `reason`, `option_on`, `gap_s`, `hold_written` (onwaar als het kwartier eerder eindigde), `discharge_wh_over_load`, `export_wh`, `grid_import_wh`, `price_eur_per_kwh` en `cost_eur`. De energieën zijn sample-and-hold-integralen over het hele gat en dus indicatief; beide EUR-velden zijn `None` zonder bevestigde tarieven.

**Beweegt een hold die het EMS bewust niet uitvoert toch de batterij?** `execution.hold_execution` (niet het blok `hold_execution` uit de paragraaf over een gemodelleerd holdkwartier, dat andere velden heeft) is een klein, stabiel blok voor externe bewaking, alleen-lezen en afgeleid van de getoonde kwartierbeslissing en de actuele stromen (het wijzigt geen plan, commando of write). `hold_deliberately_not_executed` is waar als de toegelaten hold de reden `hold_not_executable`, `hold_not_executed_no_benefit` of `hold_not_executed_write_budget` heeft (de omvormer blijft dan in zelfverbruik); `hold_skip_reason` is de holdreden van een toegelaten hold, anders `null`; `battery_covers_load_only` is waar als de batterijontlading hoogstens de huislast plus 300 W is en het netladen (de laagste van batterijlading en netimport) hoogstens 300 W; `hold_deviation` is waar als een hold is toegelaten en de batterij meer doet dan dat, dus een overgeslagen hold waarbij de batterij alleen het huis dekt is geen afwijking. Bij onbekende stromen zijn `battery_covers_load_only` en `hold_deviation` onwaar. `reserve_not_binding` is waar als de toegelaten hold de reden `hold_not_executable` heeft en de uitgelezen omvormerreserve onder `floor(SoC)` ligt, zodat de reserve de batterij niet vasthoudt en die vrij kan ontladen; onwaar bij onbekende uitlezing of SoC, of bij een andere reden (alleen meting: geen reserve-write verandert).

**Ontlaadde de batterij uit zichzelf terwijl er niets liep?** Met dezelfde optie `execution_post_stop_peak_shadow` (standaard aan) krijgt `execution.post_stop_peak` ook records met `kind: mid`: een batterijontlading boven het plafond van het plan terwijl er geen eigen dispatch actief is, ook als er recent een eigen schrijfactie was. Elk record bevat `started_at`, `max_battery_discharge_w`, `max_grid_export_w`, `export_wh`, `soc_before`, `soc_after`, `soc_crossed_reserve`, `reserve_readback_pct`, `last_own_write_kind` (`reserve_raise`, `reserve_lower`, `dispatch_start`, `dispatch_stop`, `helper` of `none`), `seconds_since_last_own_write` en de vlag `mid_discharge_spike`. Een record sluit na 10 s onder het plafond of na 30 s. `execution.mid_peak_day` telt `count`, `export_kwh` en `eur` per lokale dag. Alleen waarnemen: geen schrijfactie, geen gedragswijziging; een piek korter dan de 1 s-bemonstering kan gemist worden.

**Schrijft een eigen start zijn registers in een veilige volgorde?** De optie `execution_safe_start_order` (pagina *Regelmodus en toestemmingen*) staat standaard uit. In deze stap is het alleen bedrading: niets leest de optie nog, dus het uitgevoerde plan en de omvormerschrijfacties zijn hetzelfde, aan of uit.

**Houdt een laadkwartier zijn lading bij een klein prijsverschil?** De optie `plan_charge_keep_min_price_advantage` (EUR/kWh, pagina *Regelmodus en toestemmingen*) staat standaard uit (0,0); de voorgestelde waarde bij inschakelen is 0,005. Boven 0 behoudt een netlaadkwartier dat in het vorige plan al laadde zijn lading, en wordt het kwartier waarheen de planner de lading verplaatste een hold, als het prijsvoordeel van verhuizen kleiner is dan de waarde. Dit draait pas na de planner, die zelf ongewijzigd blijft. De totale geladen energie blijft gelijk, en een verhuizing die de laadgrens, de maximale SoC, de importgrens of de SoC-vloer (de verhoogde vloer bij een verhoogde noodreserve) zou schenden wordt overgeslagen, zodat het plan blijft zoals gepland. Een iets duurder kwartier behouden kost hooguit de waarde maal de verplaatste energie.

---

## Het geplande batterijvermogen toont export terwijl de LP-rij zelfverbruik zegt

Zolang de uitvoeringsstatus `prepared` of `running` is met een kwartierintentie
`grid_charge` of `net_export`, tonen `battery_planned_power`, `next_action` en
`decision_explanation` het uitvoeringsdoel en niet de LP-kwartierrij. Kijk naar de
attributen `display_source` (`execution_target`), `target_intent` en `target_power_kw` op
`battery_planned_power`; de LP-rij blijft in `planned_power_kw` en `decision` staan.
Het doel blijft ook na een vroege stop (bijvoorbeeld `target_reached`) staan tot het einde
van dat kwartier. Wijkt het toegelaten vermogen af van de LP-waarde zonder doel, dan is
`display_source` gelijk aan `admitted_plan`. Zonder `target_intent` is er geen actief doel
en wordt de LP-rij getoond. Alleen weergave.

## Batterijpiek zonder eigen schrijfactie

Deze sectie verbindt de piekrecords van `execution.post_stop_peak`, de dagsamenvatting `execution.mid_peak_day` en het veld `post_write_peak` van het blok `backup_reserve`. De optie `execution_post_stop_peak_shadow` (pagina *Regelmodus en toestemmingen*) stuurt dit alles aan. Ze staat standaard aan (Mode: on by default, als meting) en niets hier verandert gedrag: geen schrijfactie, geen planwijziging, geen poort.

**Hoe lees ik de records van `execution.post_stop_peak`?** Elk record heeft `kind`. `stop` is een piek na een eigen stop, `start` is een piek na een eigen dispatchstart en `mid` is een batterijontlading boven het plafond van het plan terwijl er geen eigen dispatch actief is en geen stop- of startrecord de piek bezit. Een record zonder `kind` telt als `stop`.

**Welke extra velden heeft een `stop`-record?** Zeven velden, alleen meten (geen write, geen service-aanroep). `stop_kind` is `own_enable_off`, `deadman_expiry` (reden `deadman_not_refreshed`) of `quarter_decision` (een reden die met `quarter_decision` begint). `battery_w_at_stop` en `grid_w_at_stop` (W) zijn de vermogens met teken op het moment van de stop, in de tekenconventie van het record (accu negatief is laden, net positief is import, dus export is negatief); elk is `null` als de meting ontbreekt. `seconds_stop_to_peak` (s) is een benoemde alias van `t_max_discharge_s` en wordt gevuld bij het sluiten van het record. `seconds_stop_to_cleanup` (s) is de tijd van de stop tot de `cleanup_complete` van die stop, en `cleanup_kind` is `full` of `reduced` (de opruiming na de deadline-timeout); beide worden later gevuld, ook nadat het venster van 30 s gesloten is, en `null` betekent "geen opruiming vastgelegd (nog)": een lezer kan "nog niet" niet van "nooit" onderscheiden. Op het dead-man-resetpad is `seconds_stop_to_cleanup` 0,0. `battery_covers_load` is `true` als het plan van het kwartier met de stop zelfverbruik of een hold is, `false` bij laden, ontladen of export, en `null` als het plan onbekend is (niet de LP-bron, of geen besluit dekt de stop). Een `start`-record heeft deze velden niet.

**Welke velden heeft een `mid`-record?** `started_at` (lokale tijdstempel), `window_s` (s, 30), `max_battery_discharge_w` (W), `max_grid_export_w` (W), `export_wh` (Wh, sample-and-hold-integraal van de export), `samples` (aantal), `soc_before` en `soc_after` (%), `soc_crossed_reserve` (true of false), `reserve_readback_pct` (%), `ceiling_w` (W, het plafond van het plan), `last_own_write_kind` (`reserve_raise`, `reserve_lower`, `dispatch_start`, `dispatch_stop`, `helper` of `none`), `seconds_since_last_own_write` (s, `null` als die er niet was), `sign_convention` (batterij: negatief is laden; net: positief is import) en de vlag `mid_discharge_spike`. Een record sluit na 10 s op of onder het plafond, of na 30 s. Elk `mid`-, `stop`- en `start`-record bevat ook `margin_pct` (SoC aan het begin van het record min de teruggelezen geschreven back-upreserve, in procentpunten, afgerond op 2 decimalen) en `reserve_pct` (de gebruikte reservewaarde, %). Beide zijn `null` als de SoC of de uitlezing onbekend is. De SoC van sommige sensoren heeft een resolutie van 1 %, dus de marge is in dezelfde stappen gekwantiseerd.

**Welke velden heeft `execution.mid_peak_day`?** `day` (lokale datum), `count` (gesloten `mid`-records die dag), `export_kwh` (kWh) en `eur` (euro; alleen records met een bekende prijs tellen mee). Het begint op een nieuwe lokale dag weer bij nul. `min_margin_pct` is de kleinste `margin_pct` van de `mid`-records van die dag (`null` als er geen bekend is). `margin_bins` heeft de vaste sleutels `lt1` (marge onder 1 pp), `1to5` (1 tot 5 pp) en `ge5` (5 pp of meer), elk met `seconds` (bemonsteringstijd in die klasse) en `peaks` (in die klasse geopende `mid`-records). Alleen samples zonder actieve eigen dispatch tellen mee, en samples met een onbekende marge tellen in geen klasse. Zo zijn pieken per uur bij kleine en grote marge vergelijkbaar. Alleen waarnemen.


**Wat zijn `execution.hold_peak` en `execution.hold_peak_summary`?** Ze leggen de korte ontlaadpieken vast van een batterij die vlak boven de reserve wordt vastgehouden, met een vaste drempel van 2 kW (niet het plafond van het plan zoals bij `mid`). Een hold betekent: er loopt geen eigen dispatch en de marge (SoC min de geschreven reserve-uitlezing, in procentpunt) is bekend en hoogstens 5 pp. Gewone stilstand met een grotere marge, of met een onbekende marge, is geen hold: dat wordt niet vastgelegd en telt geen holdtijd. Een record heeft `kind: hold`, `started_at`, `window_s` (30), `threshold_w` (2000), `max_battery_discharge_w` (W), `soc_reserve_margin_pp`, `margin_bucket`, `pv_w` (W bij de start), `discharge_wh`, `charged_back_wh` (Wh die de batterij tijdens de piek terugnam), `export_wh`, `charge_pulses`, `samples`, `duration_s`, `sign_convention` en de vlag `hold_discharge_peak`. Een record sluit na 10 s op of onder 2 kW, of na 30 s; de lijst bewaart de laatste 32. `hold_peak_summary` heeft `hours` (de laatste 48 lokale uren, sleutel `YYYY-MM-DDTHH`) en `days` (de laatste 14 lokale dagen). Elke ingang heeft `hold_seconds_pv_gt_50w` (s holdtijd met PV boven 50 W), `peak_count`, `gross_discharge_kwh` en `net_export_kwh`, en dezelfde vier waarden gesplitst in `by_bucket`. De buckets zijn `lt_1_0` (marge onder 1,0 pp), `mid` (1,0 tot 1,2 pp), `ge_1_2` (1,2 pp tot de holdgrens van 5 pp) en `unknown`. Deze indeling staat bewust los van de `margin_bins` van `mid_peak_day`: deze vergelijking zet onder 1,0 pp tegenover 1,2 pp of meer. Dezelfde optie `execution_post_stop_peak_shadow`; alleen waarnemen, geen schrijfactie en geen gedragswijziging; een piek korter dan de bemonstering van 1 s kan gemist worden.

**Wat zegt `post_write_peak`?** In het blok `backup_reserve` bewaakt het de 60 s na elke echte schrijfactie op de back-upreserve: `write_level` (%), `previous_level` (% vóór de schrijfactie, `null` als onbekend), `direction`, `peak_kw` en `peak_export_kw` (kW), `ceiling_kw` (kW), `above_ceiling`, `samples_above_ceiling` (aantal), `seconds_above_ceiling` (s), `window_closed` en `first_above_ceiling_after_s` (s na de schrijfactie waarop de ontlading het plafond voor het eerst overschreed, `null` als dat nooit gebeurde). `direction` is `lowering` als het nieuwe niveau onder `previous_level` ligt, `raising` als het erboven ligt, `same` als het gelijk is en `null` als `previous_level` onbekend is.

**Volgde de piek op een reserveverlaging of op een dispatchstart?** Een piek met `direction: lowering` en een kleine `first_above_ceiling_after_s` is een piek *na reserveverlaging*. Vergelijk met een `start`-record van `execution.post_stop_peak` (een piek *na dispatchstart*, met `start_at`): komt het `start`-record eerst en is `direction` `raising` of `same`, dan hoort de piek bij de dispatchstart en niet bij de reserveschrijfactie.

**Wat betekent een `mid`-record met `last_own_write_kind: none`?** De batterij ontlaadde boven het plafond zonder dat wij een eigen schrijfactie kennen. Dat wijst op omvormergedrag dat wij niet veroorzaakt hebben. Een andere waarde dan `none` samen met een kleine `seconds_since_last_own_write` wijst op de daar genoemde schrijfactie.

**Waarom werd een piek van 6,2 kW en 3 s (type 09:20:59Z) niet als `mid` vastgelegd?** De detector opent alleen een record als de batterijontlading boven `ceiling_w` ligt, het ingestelde maximale ontlaadvermogen van de batterij. Een piek van 6,2 kW bij een plafond van 6,2 kW of hoger ligt op of onder het plafond en is bewust geen `mid`-record (regel `discharge <= ceiling_w` opent niet). De andere regels verbergen hem niet: de bemonstering is 1 s, dus 3 s geeft ongeveer drie samples, en de poorten `blocked` (een `stop`- of `start`-record is open) en de eigen-dispatchpoort (`_applied_setpoint_kw` niet 0) werken alleen tijdens of vlak na een eigen dispatch. Dit is een regel, geen bug, dus er is geen drempel gewijzigd; de margevelden en `margin_bins` laten nu zien of pieken bij een kleine marge samenklonteren.

## Is een run gestopt voordat zijn rij afliep? (`early_stop`-records)

**Kijk in:** het dispatch-gaprapport (`kind: early_stop`)

Elke eigen stop die voor het einde van de open planrij landt, schrijft één `early_stop`-record,
op elke runleeftijd, met `plan_id`, `row_start`, `row_end`, `age_seconds` (seconden sinds de
start van de run; elke start van uit naar aan van de eigen dispatch telt, ook een herstart op
lager vermogen), `prevented` en `stop_reason` (bijvoorbeeld `quarter_decision_hold`). Een stop
omdat het rij-, venster- of campagnedoel bereikt is, is een afronding en schrijft niets, net
als een stop op of na het einde van de rij. Een run jonger dan 120 s houdt zijn extra records
voor een voorkomen of uitgevoerde `quarter_expired`-stop. Eén stop schrijft één record. Het
record bevat ook dezelfde vier triggervelden als `execution.last_stop` (`inhibit_reason`,
`last_deadman_refresh_at`, `last_readback_duration_min`, `remaining_objective_kwh`).

## Startte een netladen-kwartier op een campagnegrens? (blok `campaign_boundary_quarters`)

`campaign_boundary_quarters.days` telt per lokale dag (de laatste 14 dagen) de netladen-kwartieren die op een campagnegrens zijn gepubliceerd. Een kwartier geldt als grenskwartier als er binnen 75 seconden van de kwartierstart een campagne-stop was. Velden per dag: `day`, `published`, `started` (de rij startte), `not_started` met `not_started_reasons` (de reden-code van `charge_not_started`, bijvoorbeeld `no_schedule_row`) en `quarters_option_active` (getelde kwartieren waarvoor de optie `open_row_after_campaign_boundary` aan stond). Elk kwartier telt eenmaal, dus `published` is gelijk aan `started` plus `not_started`; kwartieren buiten een grens worden nooit geteld. De registratie staat alleen in het geheugen: ze begint opnieuw na een herstart en het eerste grenskwartier na een herstart wordt niet herkend. Ze observeert alleen en wijzigt geen gedrag.

## Is een start geweigerd? (`start_refused`-records)

**Kijk in:** het dispatch-gaprapport (`kind: start_refused`)

Als de startstap van de uitvoering niets inschakelt voor een uitvoerbare planrij, schrijft hij
één `start_refused`-record met `at`, `reason` (bijvoorbeeld `deadman_not_short`, `sign_mismatch`,
`zero_setpoint`, `no_setpoint`, `cutoff_below_inverter`, of de weigering van de Mode 1-drempel),
`explanation` (één gewone zin bij de reden) en `quarter_start` (UTC-start van het kwartier van de
weigering). Het schrijft één record per kwartier en reden: een herhaalde weigering met dezelfde
reden in hetzelfde kwartier voegt niets toe. Het record meldt alleen; het wijzigt geen schrijfactie
en geen planrij. Dezelfde weigering blijft ook in `control.events` (`branch: start`).

**Uitgesteld, niet geweigerd (`reserve_readback_pending`).** Direct nadat het EMS zelf de
back-upreserve schrijft, kan de uitlezing van de ontlaadgrens van de omvormer nog enkele seconden de
oude waarde tonen. Maximaal 60 s na het schrijven, of tot de uitlezing gelijk is aan de geschreven
waarde, wordt een start die alleen op die vergelijking faalt uitgesteld: er wordt niets ingeschakeld
of geschreven, er komt geen `start_refused`-record, `control.events` toont
`start_pending_reserve_readback` en de volgende 60 s-tik probeert opnieuw. De topniveausleutel
`reserve_readback_pending` bevat `pending`, `since` (UTC-tijd van het eigen schrijven),
`written_level`, `readback` en `delay_seconds` (seconden van het schrijven tot de start, gevuld
zodra de start doorgaat, anders `null`). Na 60 s wordt een nog te hoge uitlezing geweigerd zoals
voorheen; de vergelijking blijft strikt.

## Waarom toont een rijgrootte nog de grootte van een eerdere rij? (`completed_quarters`)

**Kijk in:** `execution.quarter.completed_quarters[].planned_battery_kwh`

Deze lijst is historie: één regel per rij die gestart en afgesloten is, met de geplande
batterij-energie van de rij op dat moment (`planned_battery_kwh`) en wat gemeten is
(`realized_battery_kwh`). Een geweigerde start (zie de `start_refused`-records) opent geen nieuwe
rij, dus zolang starts geweigerd worden blijft de nieuwste regel de laatst gestarte rij, bijvoorbeeld
2,5 kWh, naast latere toegelaten rijen van 1,74 en 2,0 kWh. Dat is juist, geen verouderd cijfer.
De cijfers van het open kwartier (`quarter.battery_target_this_quarter_kwh`,
`battery_realized_this_quarter_kwh`) volgen de toegelaten rij van het huidige kwartier. De cijfers
van de hele run (`execution.target`, `execution.progress`, `carried.run.battery_target_kwh`)
gelden voor het runvenster, niet voor één rij.

---

## Welke dispatchmodus liep en is de dead-man toegepast?

Elk dispatch-record heeft vijf velden: in het blok `execution`, in de `write_boundary`
ervan en in `safety`.

- `dispatch_mode`: de modus die de omvormer meldt (register 0x0880).
- `eps_safe` (bool) en `eps_safe_source`: of de modus bewezen veilig is voor
  noodstroom. Voor elke modus is dit `false` met bron `unproven:
  docs/ems-ng/ALPHAESS_DISPATCH.md`, want onbewezen geldt als onveilig.
- `deadman_s`: de dead-man-duur die de omvormer echt toepast, in seconden, teruggelezen
  uit het dispatch-tijdregister of het timer-einde. `null` zonder terugleesactie; er
  wordt niets verzonnen. Verwacht 180 of 150 op de korte timer en 300 of 600 in de
  terugval.
- `deadman_applied`: `true` als de geschreven korte waarde als passend is teruggelezen,
  `false` bij een afwijking of zolang de terugval van 5/10 minuten actief is, `null`
  als nog niets is teruggelezen.

Extra velden tonen de laatst beoordeelde dead-man-write (issue #4512, alleen weergave):

- `written_duration_min`, `readback_duration_min` en `delta_s`: de geschreven duur
  (3,0 of 2,5 minuten, of 5/10 in de terugval), de teruggelezen duur en het verschil in
  seconden (met teken). Bij twee terugleesbronnen wordt de bron getoond die het verst van
  de write ligt.
- `delta_within_tolerance`: `true` als het verschil binnen de tolerantie van 60 s viel.
  Een verschil van 30 s (3,0 teruggelezen bij 2,5 geschreven) valt erbinnen en bewijst
  dus niet dat 150 s is toegepast. `null` voor alle vier tot een write is beoordeeld.
- `dispatch_writes_last_hour`: het aantal dispatch-duurwrites in het laatste uur.

`write_boundary.deadman_minutes` is de live Dispatch-dead-man (3 of 2,5, of 5/10 in de
terugval), `null` bij een adviserend commando; de duur van het adviserende
helper-commando staat in `advisory_command_minutes`.

---

## Van wie was de opdracht?

**Kijk in:** `execution` → `ownership` → `state`

`owned` is van ons, `foreign` is niet van ons en wordt met rust gelaten, `unproven`
betekent dat de markering aan staat maar het verslag niet klopt. Zie
[Veiligheid en bediening](control-and-safety.md#van-wie-is-deze-opdracht).

**Waarom stopte de vorige opdracht?** `execution.carried.last_ended` bewaart de laatste
afgelopen opdracht met reden, doel, geleverde energie en wat er overbleef — zodat je het
uren later nog kunt nakijken.

**Hoe eindigde de laatste campagne, ook na een herstart?** `execution.completed_campaign` bevat
het afsluitrecord van de laatste campagne (`null` als er nog geen was). Het wordt bij het sluiten
van de campagne met de diagnostiekteller bewaard en bij de volgende start hersteld, zodat een
herstart van Home Assistant het niet meer leegmaakt. Een bewaard record dat misvormd of te groot
is, wordt weggegooid (`null`). `execution.completed_campaign_is_current` blijft alleen `true` als
het record tijdens de huidige verversingscyclus is vastgelegd, dus een hersteld record meldt
`false` tot er opnieuw een campagne sluit. Alleen diagnostiek: geen gedrag van batterij of
omvormer verandert.

**Waarom stopte de laatste uitvoering?** `execution.last_stop` bevat de laatste geverifieerde
stop van een dispatch die van ons is (`null` vóór een stop) en `execution.recent_stops` de
laatste tien, oudste eerst (`[]` vóór een stop). Er wordt niets vastgelegd als de dispatch niet
van ons was of de stop niet te verifiëren was.

| Veld | Betekenis |
|---|---|
| `at` | ISO-tijd van de stop |
| `reason` | De stopreden; nooit leeg (`timer_expired_no_extension` als de dead-man-timer zonder verlenging afliep, `unspecified` als er geen reden was opgegeven) |
| `scope` | `row`, `campaign` of `abort` |
| `authority` | Hoe ver we mochten schrijven (`full` of `stop_only`) |
| `cadence` | `physical_tick` of `quarter_refresh` |
| `quarter_start` | Start van het open kwartier, of `null` |
| `applied_kw` | Het setpoint vóór de stop, of `null` |
| `house_load_kw`, `pv_kw` | Live metingen bij de stop, of `null` als onleesbaar |
| `limited_by` | Gesorteerde begrenzingen van het kwartier, `[]` zonder |
| `inhibit_reason` | Wat de stop veroorzaakte: bij een `safety`-stop de inhibit van het laatste veiligheidsoordeel, bij elke andere abort-stop (`deadman_not_refreshed`, `readback_mismatch`, ...) de eigen stopreden; nooit leeg bij een abort-stop, `null` bij andere stops |
| `last_deadman_refresh_at` | ISO-tijd van de laatste dead-man-herinschakeling, of `null` |
| `last_readback_duration_min` | De laatste dead-man-duur die van de omvormer is teruggelezen, in minuten, of `null` |
| `remaining_objective_kwh` | Wat het doel van het open kwartier bij de stop nog tegoed had, of `null` |

De vier triggervelden worden met de stop opgeslagen en hersteld. Een stop in de laatste 90 s
van een kwartier waarvan de run op koers ligt, telt nooit als `deadman_not_refreshed`, en een
timerstand die minder dan 45 s na een dead-man-schrijfactie is gelezen ook niet: de
leveranciersautomatisering herstart de timer pas als ze de gewijzigde duur ziet, dus zo'n stand
kan nog het vorige einde tonen.

De stop-tick staat ook in `stage_b.physical_decisions` met `stop_reason` gelijk aan dezelfde
reden, die nooit leeg is (`timer_expired_no_extension` voor een verlopen dead-man-timer zonder
verlenging, `unspecified` als er geen reden was opgegeven); andere regels houden `stop_reason: null`.

⚠️ Dit is **per sessie**. Een herstart wist het, met opzet: een bewaarde bewering over een
sessie die niet meer draait, zou een verouderd feit zijn dat zich voordoet als een actueel
feit.

---

## Lijkt de installatie op de standaard AlphaESS-opzet?

`control.recognition` is een alleen-lezen rapport: `recognised` plus een lijst benoemde controles (dispatch-helpers aanwezig, de dispatch-modus-select biedt alleen genummerde modi uit de gedocumenteerde set (1-7 en 19, 8 getolereerd) en bevat de modi die het EMS gebruikt (1, 2, 6, 7); versiesensoren en registeridentiteit worden alleen als informatie getoond en laten herkenning nooit falen). Het schrijft niets en verandert geen poort; een onleesbare invoer is een gefaalde controle.


`control.skipped_overlapping_writes` telt stuurschrijfacties die niet direct zijn verstuurd omdat een eerdere schrijfactie naar dezelfde entiteit, of de automatisering die daardoor startte, nog liep (optie `serialize_control_writes`, standaard aan). Een vastgehouden schrijfactie gaat zodra de automatisering rust. Het is `0` zolang de optie uit staat. Zie [Already running-regels](troubleshooting.md#already-running-regels-in-het-home-assistant-log).

## Is de energiebalans gezond?

**Kijk in:** `energy_balance`

De controle test of dit ongeveer klopt:

```
zon + netinkoop + ontlading  ≈  huisverbruik + lading + teruglevering
```

| Veld | Waar je op let |
|---|---|
| `last_coherent_sample` | `residual_w` tegenover `allowed_residual_w` |
| `tolerance_reason` | Waarom de toegestane marge zo groot is |
| `failed_samples` vs `skipped_incoherent_samples` | Veel overgeslagen = een trage bron, geen fout |
| `source_time_skew_seconds` | Zit dit tegen de 90 seconden aan, dan polt één bron veel langzamer |
| `load_transition_failures` | Mislukte controles vlak na een sprong in het huisverbruik (meer dan 150 W sinds de vorige controle): meterverschil, hier geteld en niet meegeteld voor de waarschuwing. Een grof verschil telt wel mee. Ze staan onder `load_transition` in `failed_samples_by_regime` |

De gezondheidscontrole `energy_balance` (los van de live-steekproefcontrole hierboven) vergelijkt per kwartier het huishoudtotaal met de stromen. Een verschil boven 0,05 kWh maar binnen 3 % van het totaal van dat kwartier geldt als OK met `reason: metering_tolerance`, `residual_kwh` en `band_kwh`, omdat een P1-meter een paar procent anders meet dan de omvormer. Een groter verschil, of een dubbel getelde stroom, blijft `health.balance_open`.

**Een omgekeerd teken valt meteen op:** het verschil is dan tien tot twintig keer de
toegestane marge. Een matige overschrijding wijst eerder op verschillende meetgrenzen in
je installatie dan op een fout van jou.

**Deze controle kan nooit een geleerd interval afkeuren.** Het is een kwaliteitssignaal en
telt mee in de betrouwbaarheidsscore; het beïnvloedt geen enkele beslissing over je
batterij.

## Is een stroommonster aannemelijk?

**Kijk in:** `normalized_flows_now`

Naast de ruwe stroomwaarden staat een markering voor een monster dat waarschijnlijk een sensorpiek is:

| Veld | Betekenis |
|---|---|
| `plausible` | `true` tenzij het monster onaannemelijk is. Ontbrekende data maakt een monster nooit onaannemelijk |
| `implausible_reason` | `null` als het monster aannemelijk is, anders `balance_mismatch` (de stromen schenden de energiebalans met meer dan een ruime marge) of `exceeds_inverter_rating` (batterij, net of huisverbruik boven 1,2 keer het nominale AC-vermogen van de omvormer; overgeslagen als het vermogen onbekend is) |

De balans wordt eerst gecontroleerd, dus een monster dat beide faalt toont `balance_mismatch`. De ruwe waarden blijven ongewijzigd. **De markering is alleen diagnostiek:** ze beïnvloedt geen beslissing over planner, aansturing, reserve of registerschrijven.

---

## Waarom staat Battery Return stil?

**Kijk in:** de attributen van `sensor.alpha_ems_battery_return`

| Veld | Betekenis |
|---|---|
| `sealed_through` | Tot welke dag alles is afgesloten |
| `unsealed_past_days` | Hoeveel voorbije dagen nog niet zijn afgesloten |
| `unsealed_by_reason` | Waarom die dagen nog openstaan |
| `terminally_unsealable_days` | Dagen die nooit meer afgesloten kunnen worden |
| `seal_pass_blocked_reason` | Waarom de laatste poging niets deed |

Een dag telt pas mee als hij is afgesloten. Zijn dat er nog geen, dan staat de sensor op
`unknown` met `no_finalised_days` — dat is geen storing, alleen geduld.

---

## Wat is het insight-blok?

`insight` vat het plan en de resultaten samen: `active_strategy`, `fallback_reason`,
`solve_time_ms`, `plan_horizon_h`, `plan_net_cost_eur`, `plan_terminal_value_eur`,
`net_today_eur`, `net_month_eur`, `cash_result_today_eur`, `stored_value_today_eur`, `net_incl_stored_value_today_eur` (kasresultaat, waarde van de opgeslagen energie en hun som; de som is null zonder waarde), een `comparison` (afrekening van de laatste gesloten dag in EUR: `day`,
`realised_cost_eur`, `baseline_cost_eur`, `hindsight_cost_eur`, `regret_eur`,
`issued_plan_cost_eur`, `saving_vs_baseline_eur`, de eind-SoC van gerealiseerd en baseline,
`baseline_reserve_respected` en `baseline_end_soc_below_reserve_kwh` (de baseline heeft geen reservevloer: zij ontlaadt tot de fysieke ondergrens en kan dus onder de noodreserve eindigen; deze twee vergelijken haar eind-SoC met de *huidige* reserve, niet met de reserve van de gesloten dag, gemarkeerd met `baseline_reserve_is_current_reserve`; `null` als de reserve of de eind-SoC van de baseline onbekend is; geen eurobedrag),
`labels`, één `assumptions`-blok (het rendement en de slijtage met hun bronnen waarmee de bedragen
zijn berekend: `round_trip_percent`, `round_trip_source`, `wear_eur_per_dc_kwh`, `wear_source`;
`null` als de opgeslagen dag er geen heeft), `sections` (per bedrag een `assumptions_ref` naar dat
blok en een eigen mismatch-vlag), `assumptions_mismatch` met `assumptions_mismatch_fields` (een
bedrag legde een ander rendement of een andere slijtage vast dan het blok), `flags`
(`assumptions_unrecorded` bij een oud record) en een `reason` als er niets is opgeslagen en een `planning_regret_drivers`-blok (alleen diagnostisch, nooit een haalbare besparing; de dagwaarde is de KPI): de top 5 kwartieren van de dag naar `forecast + model_threshold` als `quarter`, `forecast_eur`, `model_threshold_eur`, `planning_eur`, plus `top_share`, `quarters_total` en `planning_total_eur`; `null` als de split niet berekend is), `forecast_quality`
(`coverage`, `bias`, `n`, `calibrated`) en `missed` (`lost_eur`, `bound_label`).
Onbekende waarden zijn `null`. Alleen getallen en vaste labels: geen entiteits-id's en geen reeksen.

De shadow-blokken `plan_terminal_detail` (`soc_end_kwh`, `soc_lo_kwh`, `x_kwh`, `usable_kwh`, `breakpoints_kwh`, `slopes_eur_kwh`, `intercepts_eur`, `binding_segment`, `terminal_basis`, `outlook_price_eur_kwh`, `outlook_p25_eur_kwh`, `trailing_mean_eur_kwh`, `clamp_eur_kwh`, `clamp_binding`, `daytype_proxy`, `daytype_target`, `shadow_slope_eur_kwh`, `shadow_slope_delta_eur_kwh`, `shadow_value_delta_eur`, `shadow_reason`: `plan_terminal_value_eur` is het minimum over de segmenten van `intercepts_eur[i] + slopes_eur_kwh[i] * x_kwh`, en `binding_segment` is de index van dat minimum; de laatste vijf sleutels zijn alleen gevuld op het pad `conservative_outlook` en anders `null`: het gemiddelde en het 25e percentiel van de latere importprijzen, de gemiddelde importprijs van de laatste 24 uur, de klem `min(p25, trailing mean)` die de bovenste helling begrenst (helling = `clamp_eur_kwh` x eta - slijtage) en welke grens gold: `p25`, `mean` of `tie`) en `plan_objective_breakdown` (`import_eur`, `export_eur`, `wear_eur`, `margin_eur`, `spill_eur`, `terminal_eur`, `penalty_eur`, `slack_penalty_units_c`, `slack_<load>_total_c` / `_max_c` / `_steps` / `_first_step` (per load met slack), `discharge_dc_kwh`, `wear_eur_per_dc_kwh`, `eta_discharge`; `plan_net_cost_eur` is import + export + slijtage) laten een externe controle die bedragen narekenen. `penalty_eur` is geen geld: het is de comfortband-slack in graden C opgeteld over de stappen maal de slackprijs (`slack_penalty_eur_per_c`); `slack_penalty_units_c` is die som in graadstappen en de per-lastsleutels (lastnaam in kleine letters, overige tekens `_`) geven welke last, hoe groot, hoeveel stappen en vanaf welke stap; comfortdoelkolommen tellen niet mee. Alleen diagnostiek (shadow): niets werkt terug op het plan. Beide zijn `null` zonder plan, het terminalblok ook zonder terminale waarde. `plan_terminal_slope_eur_kwh` en `plan_terminal_basis` zijn ongewijzigd. De zes dagtypesleutels (`daytype_proxy` ... `shadow_reason`) zijn alleen gevuld met de optie `terminal_daytype_shadow` (standaard uit) op het pad `conservative_outlook`, anders `null`: de vooruitblikkwartieren staan in voor de dag na de horizon, dus de importprijs van elk kwartier wordt geschaald met het gemiddelde van de marktprijs van de volledige lokale dagen (96 kwartieren, laatste 14 dagen) van het dagtype van de volgende dag gedeeld door dat van het eigen dagtype (werkdag/weekend, feestdagen tellen als weekend; per kwartier, dus een venster over middernacht kan beide bevatten; `daytype_proxy` / `daytype_target` noemen het type of `mixed`). `shadow_slope_eur_kwh` is de bovenste helling herberekend uit die prijzen, `shadow_slope_delta_eur_kwh` het verschil met `slopes_eur_kwh[0]` en `shadow_value_delta_eur` dat verschil maal `x_kwh`. Minder dan 2 volledige dagen van een betrokken type geeft `null`-waarden met `shadow_reason` = `insufficient_history` (`invalid_history` bij een niet-positief prijsgemiddelde, `no_start` zonder venstersstart). Alleen shadow: het plan verandert niet.

Het geneste blok `insight.year_totals` verklaart de jaar-tot-nu netafname- en teruglevertotalen
achter de saldeerruimte: `source` (`statistics` of `ledger`), `partial_year`, `import_kwh`,
`export_kwh` en per meter `import_reason` en `export_reason`. Een reden geeft aan waarom
recorderstatistieken wel of niet zijn gebruikt: `ok`, `not_configured` (geen energie-entiteit
ingesteld), `no_statistics` (helemaal geen rijen; dit omvat ook geen recorder en een leesfout,
die niet te onderscheiden zijn) of `no_row_at_year_start` (er zijn rijen, maar geen op of voor
de lokale start van 1 januari). Het blok is `null` tot de eerste planrun.

Het geneste blok `insight.netting_headroom` toont waar de saldeerruimte vandaan komt.
Het heeft altijd deze sleutels: `headroom_source` (`statistics`, `manual`,
`statistics_lower_bound`, `ledger` of `none`), `period_start`, `period_end` (ISO UTC),
`period_start_source` (`default_calendar_year` of `option`), `headroom_kwh`,
`lower_bound_kwh`, `reliability` (`complete`, `partial_lower_bound` of `unreliable`),
`covered_from`, `uncovered_days`, `gap_days`, `reset_events`, `last_row_age_h`,
`fallback_active` (waar als `fallback_reason` gezet is of de bron geen volledige
statistieken is) en `fallback_reason` (bijvoorbeeld `no_row_at_period_start`, `too_short`,
`stale`, `negative`, `manual_differs`, `period_ended`). Alle waarden zijn `null` tot de
runner een saldeerruimte heeft bepaald. De basis per kwartier blijft in `price.netting`.

---

## Wat zegt het dashboard-blok?

**Kijk in:** `dashboard`

`state` is `managed` (Alpha EMS houdt het dashboard bij), `user_modified` (je hebt het
aangepast, dus Alpha EMS laat jouw versie staan), `unavailable` (Lovelace was niet
bereikbaar) of `disabled` (de optie staat uit); `not_synced` vóór de eerste sync.
`action` is de laatste beslissing. Voor een aangepast dashboard wordt geen reparatie
gemaakt.

Waarom het `user_modified` is zie je door `stored_hash` (de config die Alpha EMS het
laatst schreef) te vergelijken met `live_hash` (wat het dashboard nu bevat): ze
verschillen als het is aangepast. `stored_version` en `generated_version` zijn de
integratieversies van de laatste schrijfactie en van de huidige opbouw, `language` is
de dashboardtaal. `backup_present`, `backup_version` en `backup_saved_at` beschrijven
de kopie van je dashboard die wordt bewaard voordat **Geavanceerd > Dashboard opnieuw
opbouwen** het overschrijft. Alleen hashes en versies worden getoond, nooit de inhoud.

---

## Wat is het installation-profile-blok?

**Kijk in:** `installation_profile`

Het geanonimiseerde ontdekkingsprofiel: categorieën, betrouwbaarheid, brontypes en
openstaande bevestigingen, waarbij entiteit-id's, namen, serienummers en waarden
zijn vervangen door plaatshouders (`entity_1`, ...). Het is `null` zolang er geen
profiel is ontdekt, en als de entry niet geladen is.

---

## Waarom is de integratie voor het laatst herladen? (blok `last_reload_reason`)

**Kijk in:** `last_reload_reason`

`reason` zegt waarom de entry voor het laatst is afgebroken en opnieuw opgezet:
`options_update` (een wijziging van opties of data), `entry_reload` (een handmatige
herlaadactie of een andere unload), `ha_stop` (Home Assistant stopte) of `startup`
(niets vastgelegd). `changed_keys` somt de gesorteerde namen, nooit de waarden, van de
gewijzigde instellingen op en is leeg tenzij de reden `options_update` is. `at` is de
UTC-tijd van die setup. `start` is `warm` als de unload in hetzelfde Home
Assistant-proces gebeurde en `cold` na een volledige herstart. De reden staat in de
herstartmarker, dus na een volledige herstart toont hij nog `ha_stop` met `start: cold`.
Hij wordt alleen hier getoond en geeft geen melding.

---

## Wat is het health-blok?

Het `health`-blok vat de installatiecontroles samen: `status` (`ok`, `warning` of
`problem`, het slechtste resultaat, dezelfde waarde als de sensor Systeemstatus), de
aantallen per ernst en `failing`: groep, controle-id, ernst, reden (berichtsleutel) en parameters van elk
controleresultaat dat niet ok is (zie `docs/ems-ng/HEALTH_DIAGNOSTICS_FIELDS.md`). Het is `null` tot de eerste run. De controles draaien bij het opstarten (dus ook na
een wijziging van de opties) en elk heel uur. Het bevat geen entiteits-id's en geen
foutteksten.

---

## Welk tariefregime is actief?

Het `price`-blok bevat een `tariff_gate`-blok naast `tariff_rules` en `tariff_registry`.
Het toont welk tariefregime geldt en wat het laatste plan deed met onbevestigde tarieven.
Het bevat alleen id's, statussen, aantallen en redenen. Zolang er nog geen plan is gedraaid,
is elke waarde behalve `regime_today` `null`.

| Sleutel | Betekenis |
|---|---|
| `regime_today` | Regime op de lokale datum van vandaag: `netting_2026` of `post_netting_2027`. |
| `regime_window_start` | Regime van het eerste kwartier van het laatste planvenster (dezelfde twee waarden). |
| `regime_window_end` | Regime van het laatste kwartier van het laatste planvenster (dezelfde twee waarden). |
| `supplier_id` | Het ingestelde leverancier-id, of `null`. |
| `contract_id` | Het ingestelde contract-id, of `null`. |
| `tariff_status` | Slechtste status over het venster: `confirmed`, `assumed`, `announced` of `missing`. Een eigen override telt als `confirmed`. |
| `blocked_steps` | Aantal kwartieren van het venster dat niet betrouwbaar is om op te handelen. |
| `reasons` | Gesorteerde lijst met redencodes, bijvoorbeeld `missing_energy_tax`. |
| `safe_behaviour` | `none`, `truncate_horizon` (alleen de bevestigde kwartieren plannen) of `block_arbitrage`. |
| `planning_basis` | Welke kwartieren het laatste plan gebruikte: `confirmed` (hele venster), `confirmed_quarters_only` (alleen de bevestigde eerste kwartieren; de rest krijgt geen tariefgebaseerde planning) of `none_arbitrage_blocked` (geen tariefgebaseerde planning). Het profiel van een ander jaar wordt nooit ingezet. |
| `confirmed_quarters` | Aantal bevestigde eerste kwartieren dat het plan gebruikte, of `null`. |
| `awaiting_components` | Gesorteerde componentsoorten (bijvoorbeeld `purchase_markup`, `energy_tax`) waarop de poort nog wacht; `[]` zonder, `null` voor een plan. Alleen soorten, nooit een waarde. |
| `blocked_from` | Lokale datum (ISO) van de eerste geblokkeerde planstap, of `null` zonder blokkade of voor een plan. |
| `next_year_missing_kinds` | Gesorteerde profielvelden van volgend jaar die ontbreken voor het gekozen contract, uit de dagelijkse controle; `null` vóór de eerste run. |
| `next_year_unconfirmed_kinds` | Gesorteerde profielvelden van volgend jaar die aangekondigd maar niet bevestigd zijn; `null` vóór de eerste run. |
| `next_year_ready` | `true` alleen als het profiel van volgend jaar bevestigd is (door de gebruiker of de catalogus), geen veld ontbreekt of onbevestigd is en de wettelijke velden bevestigd zijn; `null` vóór de eerste run. |
| `next_year_block_reason` | Waarom volgend jaar niet gereed is: `none`, `kind_missing`, `kind_unconfirmed` of `profile_unconfirmed` (in die volgorde van voorrang); `null` vóór de eerste run. |

## Waaruit bestaat de inkoopprijs?

Het `price`-blok bevat een `import_price_breakdown`-blok naast `tariff_gate`. Het splitst
de inkoopprijs van het huidige kwartier in zijn delen. Het is alleen-lezen en wijzigt geen
prijs. De delen volgen de formule van de prijssensor
`(markt + inkoopopslag + energiebelasting) * (1 + btw)`. Zonder geprijsd huidig kwartier of
leveranciersprofiel zijn de waarden `null` en geeft `reason` de reden.

| Sleutel | Betekenis |
|---|---|
| `market` | Marktprijs van het huidige kwartier (EUR/kWh, excl. btw). |
| `purchase_markup_excl_vat` | De inkoopopslag van de leverancier excl. btw; een opslag incl. btw ingevoerd wordt gedeeld door 1 + btw. |
| `purchase_markup_basis` | Hoe de opslag in het profiel is ingevoerd: `excl_vat`, `incl_vat`, `mixed` of `null`. |
| `energy_tax_excl_vat` | Energiebelasting van de lokale datum, excl. btw. |
| `vat_rate` | Het btw-tarief dat één keer over de som wordt gelegd, bijvoorbeeld `0.21`. |
| `import_price` | Inkoopprijs van het huidige kwartier, de waarde van de prijssensor. |
| `reason` | `null` bij een volledig blok, anders `no_priced_current_quarter`, `no_import_price_current_quarter`, `no_supplier_profile` of `error:<Uitzonderingsnaam>`. |

---

## Welk salderingsbudget gebruikte het plan?

Het `price`-blok bevat een `netting`-blok naast `tariff_gate`. Het toont het
salderingsbudget achter de exportprijzen van het laatste plan. Het is `null` tot een plan
een salderingsvenster heeft geprijsd (en als er geen jaartotalen of terugleverprijzen waren).

| Sleutel | Betekenis |
| --- | --- |
| `source` | Herkomst van de jaartotalen: `statistics`, `ledger` of `manual`. |
| `headroom_kwh` | Eigen jaarlijks afnamevolume waartegen nog gesaldeerd kan worden bij de start van de horizon. 0 bij `partial_year`. |
| `partial_year` | `true` als de totalen maar een deel van het jaar dekken; het budget is dan 0. |
| `quarters_at_import` | Salderingskwartieren gewaardeerd op de afnameprijs. |
| `quarters_at_feed_in` | Salderingskwartieren onder afnameniveau (terugleverprijs). |
| `price_basis` | Per kwartier: `import`, `feed_in`, of `null` buiten saldering. |

## Welke seizoen gebruikt de EMS?

Het `price`-blok bevat een `strategy_season`-sleutel naast `tariff_gate`: `winter` of
`summer`, zoals bepaald in de laatste run. Winter loopt van 1 oktober tot 31 maart. In de
overgangsmaanden (maart, april, september, oktober) telt een dag ook als winter wanneer het
PV-totaal van de volgende dag onder 0,4 van het beste dagtotaal in de bekende
voorspellingsdagen ligt. Is die voorspelling er niet, dan beslist alleen de datum. Verder
schaalt het seizoen de netlaadmarge in de ene LP met een winter- en een zomerfactor; beide
factoren zijn voorlopig 1,0, dus plannen veranderen niet. Het seizoen verlaagt nooit een
ondergrens. Voor de eerste run is de sleutel `null`.

Het blok `parameter_provenance` heeft de sleutels `wear`, `minimum_trade_gain`,
`grid_charge_margin` en `season`. Elk bevat `value`, `unit`, `source` en `confidence`. Bij
`season` is de waarde de factor per seizoen (`winter`, `summer`), de eenheid
`factor on grid_charge_margin` en de bron `default_unconfirmed`.
`wear` bevat ook `bounds` (het slijtagebereik bij een stressfactor van 1,0 tot 2,0) en
`stress_factor`. Zonder blootstellingsdata staat de factor op `not computed` met een reden en
blijft de waarde de standaard; een override wint altijd en meldt `override`.

Het blok `plan_meta` zegt wanneer het huidige LP-plan is berekend: `generated_at` (ISO-tijd met UTC-offset, het moment van de solve), `anchor` (start van het eerste planinterval) en `step_h`. Zonder plan is `generated_at` `null` en zegt `reason` waarom.

Het blok `plan_residual_explain` zegt wat de laadtoestand 's nachts boven de reserve kan houden (alleen diagnostiek, het plan verandert niet): `effective_hurdle_eur_per_kwh` en `binding_margin` (uit `wear_cost.trade_hurdle`), `hold_threshold_eur_per_kwh`, `terminal_basis` (`plan_terminal_basis`), `night_min_soc_kwh` en `unused_above_reserve_kwh_dc` (laagste geplande SoC van het komende nachtvenster, lokaal 22:00-07:00, en de energie boven de planreserve die overblijft, in DC kWh), en `smoothing_delta` (`abs_kwh`, `abs_kw_sum`, `changed_quarters`: de som van de absolute verschillen tussen de ruwe LP-batterij-energie en de dwell-gladgestreken). `series_battery_kw_basis` is `post_smoothing`: `lp_plan_series.battery_kw` is het gladgestreken vermogen. Ontbrekende invoer geeft `null`-velden. Met de optie `dwell_run_shift` (standaard uit) behouden de gepubliceerde rijen van `dwell_smoothing` en van dit blok de energie van een ingekort laadblok (een laadblok na een hold mag een kwartier eerder starten), zodat `published_charge_kwh` gelijk is aan `lp_charge_kwh` en `smoothed_rows` 0 is; de ruwe LP-rijen worden nooit verschoven.

Het blok `missed_night_charge` zegt wat meer laden in de goedkope nachtkwartieren echt had bespaard (alleen diagnostiek, alleen-lezen, geen optie, het plan verandert niet). Het leest dezelfde rijen die de sensor `lp_plan_series` publiceert en koppelt de duurste latere importkwartieren aan de goedkoopste nachtkwartieren binnen het laadvermogen en de ruimte. Velden: `missed_kwh_ac` (de gekoppelde AC-energie), `value_eur` (alleen het prijsverschil dat echt is vermeden, `eta` keer de latere importprijs min de nachtprijs, opgeteld), `basis` (`no_rows`, `no_night_rows`, `no_later_import` of `matched`), `naive_top_quarter_eur` (de oude vergelijking: het gemiddelde van de vier hoogste latere prijzen, alleen ter vergelijking) en `series_basis`: `lp_plan_series` (de rijen kwamen uit de reeks `lp_plan_series`) of `none` (geen planweergave, geen rijen of een fout; alle andere velden zijn dan `null`). Monitorregel Q moet `value_eur` lezen; het veld is niet het oude gemiddelde van de hoogste kwartieren, dat het verlies overschat.

Het blok `finance_days` toont de opgeslagen financiële dagrijen (maximaal `retention_days`, 400) en hun sommen. `rows` heeft één item per afgesloten dag: `date`, `version`, de geldvelden, `cycles`, `efficiency_source` en `reasons` (waarom een veld `null` is). `aggregates` heeft vier groepen, `week` (ISO), `month`, `year` en `version`, elk per periode of versie met opgetelde velden plus `days` (elke rij, ook lege), `days_with_data`, `days_empty` (dagen zonder enige eurowaarde, reden `no_input`) en `complete_days`. `periods.months` en `periods.years` bevatten de maand- en jaarrecords. `status` is alleen `closed` voor een maand vóór de lopende maand (een jaar vóór het lopende jaar); de lopende maand en het lopende jaar zijn `open`, ook als een bijgevulde record is opgeslagen. Een jaarrecord heeft ook `days_with_value` (dagen met minstens één eurowaarde) en `days_total` (kalenderdagen van het jaar t/m gisteren). De status en `days_total` worden bij het lezen afgeleid en nooit opgeslagen. Twee informatievelden, `meter_basis_diff_kwh` en `meter_basis_diff_eur` (de daggetallen van het kwartierverschil P1 min netregister omvormer), zitten in geen enkele som; ze zijn `null` zonder kwartierwaarden en tellerparen. `meter_basis_source` zegt waar ze vandaan komen: `quarters` (de kwartiersom, die altijd voorgaat) of `counters` (de vier cumulatieve nettellers van de dag, als geen kwartier een waarde heeft; de EUR is dan de kWh maal de gemiddelde importprijs van de dag, `null` zonder bekende prijs). Zijn ze `null`, dan noemt `meter_basis_day_reason` waarom (`no_counter` bij een ontbrekende teller, `counter_reset` bij een teller die terugviel), nooit 0; beide zijn `null` op oudere rijen. Twee informatievelden meer, `battery_standby_kwh` en `battery_standby_eur` (het daggetal van de ruwe batterij-energie in kwartieren zonder EMS-commando; positieve EUR = kosten), zitten ook in geen enkele som en zijn `null` zonder ruwe waarden; het netto is nooit negatief (een negatief netto wordt `0.0` en blijft bewaard in `battery_standby_negative_net_kwh`, met de ruwe EUR in `battery_standby_negative_net_eur`), en kwartieren zonder commando en zonder batterij-stroomdata worden geteld in `battery_standby_unknown_quarters` (met `battery_standby_unknown_kwh` en `battery_standby_unknown_reason`, bijvoorbeeld `no_flow_data`) in plaats van in de som. `conversion_loss_gap_kwh` (alleen informatie) is de gemodelleerde `conversion_loss_kwh` min de gemeten `loss_dc_kwh_measured`, en `efficiency_above_100` is `true` als dat gemeten DC-verlies negatief is (de batterij gaf meer terug dan erin ging); beide zijn `null`, nooit 0, als een invoer ontbreekt. Nog drie informatievelden, `discharge_value_eur` (de ontladen DC-energie van die dag tegen de importprijzen van zijn kwartieren), `discharge_wear_eur` (het vastgelegde slijtagetarief maal die ontladen energie, een positieve kost) en `discharge_saving_eur` (waarde min slijtage), zitten in geen enkele som en worden niet bij `net_result_eur` opgeteld, dat die slijtage al bevat; ze zijn `null` (met reden `no_input`) bij een dag zonder gemeten ontlading, een oudere rij of een onbekend slijtagetarief, nooit 0. Het opgeslagen veld `cost_no_solar_no_battery_eur` is de kost van de hele AC-belasting kopen van het net tegen de importprijs van elk kwartier zonder zonnepanelen en zonder batterij (de AC-belastingbasis van `cost_without_battery_eur`); het zit in geen enkele som, is `null` met een reden (`no_prices` of `incomplete_quarters`) bij een kwartier zonder prijs of belasting, nooit 0, en `null` op een rij die van vóór het veld dateert. Vier informatievelden vergelijken het hindsight-optimum met de gerealiseerde dag bij de eindvoorraad: `end_soc_hindsight_kwh` (de eind-SoC van het optimum, uit het evaluatierecord), `end_inventory_gap_kwh` (`soc_end_kwh` min `end_soc_hindsight_kwh`; positief als de batterij voller eindigde dan het optimum), `end_inventory_unequal` (waar als het absolute verschil boven de tolerantie `END_INVENTORY_TOLERANCE_KWH` van 0,05 kWh ligt) en `regret_equal_inventory_eur` (`missed_eur` min `(soc_end_kwh` min de eigen gerealiseerde eind-SoC van de evaluatie`)` maal `stored_value_rate_eur_kwh`; gelijk aan `missed_eur` als beide gerealiseerde metingen overeenkomen). De gerealiseerde eind-SoC blijft `soc_end_kwh` en `missed_eur` is ongewijzigd. Elk veld is `null` (met reden `no_input`, of `no_soc` van de evaluatie) bij een onbekende invoer, nooit 0; rijen van dagen afgesloten voor deze velden hebben `null` zonder reden. Ze zitten in geen enkele som. `planned_net_cost_eur` (het haalbare niveau, de regret-stap `issued`) is `null` met een benoemde reden in plaats van het algemene `no_input`: `regret_not_stored` (de dag is afgesloten voor zijn regret-record; het wordt aangevuld zodra dat record er is), `issued_step_missing` (het regret-record heeft geen stap `issued`) of de opgeslagen reden van die stap, bijvoorbeeld `no_issued_plan`. `return_levels.reason` noemt deze redenen. Nooit 0. Rijen bevatten geen entiteits-id's of adressen. Zonder store of zonder afgesloten dagen is `rows` leeg en zegt `reason` waarom. `load_basis_offset_eur` is geen meterverschil; zie `meter_basis_diff_*`. De meterbasis komt uit de kwartierwaarden (`meter_basis_source` = `quarters`) of, zonder die, uit de vier cumulatieve nettellers (`counters`); zonder waarde noemt `meter_basis_day_reason` de reden (`no_counter`, `counter_reset`, `no_alt_source`, `low_coverage`).

`finance_days.unfigured_days` somt de dagen (ISO-datums, oplopend) op met een opgeslagen rij zonder `actual_net_cost_eur`-cijfer; de sensor netto-opbrengst-na-slijtage toont dit als `unfigured_days` (maximaal de 8 meest recente) en `unfigured_days_total`. `finance_days.missing_days` somt de kalenderdagen op tussen de eerste en de laatste opgeslagen rij die geen rij hebben (ISO-datums, oplopend). De sensor netto-opbrengst-na-slijtage toont dezelfde lijst als attributen `missing_days` (maximaal de 8 meest recente) en `missing_days_total` (het volledige aantal); beide zijn leeg / 0 zonder gaten. Eén keer per lokale dag probeert de financiële backfill elke zo'n dag binnen het venster van 400 dagen te herbouwen, alleen uit opgeslagen recorderstatistieken: een herbouwde rij houdt `data_source = reconstructed` (geschat, nooit gemeten), een dag die niet te bouwen is blijft ontbreken (geen verzonnen waarde) en wordt die lokale dag niet opnieuw geprobeerd, en een opgeslagen rij wordt nooit overschreven.


Het blok `decision_days` toont de compacte beslisrijen van de nieuwste afgesloten dagen, één per dag, geschreven bij dagafsluiting en later aangevuld als er meer gegevens zijn (een gevuld veld wordt nooit overschreven). Velden: `schema` (nummer van de rij-indeling), `retention_days` (120, de store bewaart minstens `min_retention_days`, 90), `max_bytes` (maximale documentgrootte), `rows_stored`, `bytes_estimate`, `read_only` (het opgeslagen bestand was onleesbaar en blijft onaangeroerd), `refused_rows` (rijen geweigerd om de grootte), `rows` (de nieuwste 90 rijen) en `reason`. Elke rij heeft `date`, `schema`, `planned_charge_kwh`, `executed_charge_kwh`, `planned_discharge_kwh`, `executed_discharge_kwh` (kWh), `planned_charge_raw_kwh`, `planned_discharge_raw_kwh` (de gewone sommen van de geplande kwartieren, bewaard voor controle), `planned_basis` (`rolling_first_row`: de geplande waarde van elk kwartier is de eerste rij van het plan dat toen gold) en `planned_over_feasible` (true als de ruwe som meer is dan de laadtoestand toelaat, false als het past, `null` als dat onbekend is). Vanaf rijschema 6 zijn `planned_charge_kwh` en `planned_discharge_kwh` per richting begrensd vanuit het laadtoestandspad (een herplanning telt niet-uitgevoerde energie opnieuw mee); ontbreekt de batterijspecificatie of de laadtoestand, dan blijft de ruwe som staan, is `planned_over_feasible` `null` en meldt `reasons` `cap_unknown`; een opgeslagen schema 5-rij wordt gelezen met de vier nieuwe velden `null` en ongewijzigde geplande waarden. De ontladingsblokken van `practice_evidence` passen dezelfde begrenzing toe: `planned_kwh` is het begrensde totaal, naast `planned_raw_kwh`, `planned_over_feasible` en `planned_cap_unknown`., `deviation_quarters`, `minutes_below_reserve`, `lowest_soc_pct`, `missed_eur`, `unnecessary_eur`, `unnecessary_cycle_count`, `unnecessary_cycle_kwh`, `unnecessary_cycle_eur` (schema 7, oudere rijen lezen `null`; cycli gemarkeerd als onnodig: binnen 6 uur niet ontladen boven laadprijs plus marge plus slijtage, of eindigend onder het voorraadaandeel; alleen een signaal, `no_source` op een dag zonder cyclusgegevens), `cycles`, `wear_eur`, `net_result_eur`, `load_forecast_bias_pct`, `load_forecast_wape_pct`, `pv_forecast_bias_pct`, `pv_forecast_wape_pct` (bias en WAPE van verbruiks- en PV-voorspelling), `regime`, `tariff`, `signals`, `regret_categories`, `holds` (de afgerekende vasthoudbeslissingen van de dag: kwartiersleutels, SoC aan beide kanten, vastgehouden kWh, `realised_eur`, `counterfactual_eur`, `settlement_eur`, `settled_kwh`, `cash` en een `reason`; `null` zonder) en `reasons`. Een waarde zonder bron is `null` en `reasons` noemt de redencode; nooit 0. Rijen bevatten alleen datums, getallen en korte codes. Zonder store is `rows` leeg en zegt `reason` waarom. De beslisrijen bevatten ook `negative_import_quarters`, `negative_export_quarters` en `negative_price_actions` (schema 3; oudere rijen lezen `null`): kwartieren met een prijs onder 0 (precies 0 telt nergens) en per klasse `quarters`, `kwh` en `eur`. Bij `estimated_only_not_executed` is `kwh` het geplande totaal begrensd vanuit het SoC-pad (de vensterenergie-helper) en `eur` die kWh maal de prijs van de kwartieren; beide zijn `null` met reden `cap_unknown` als de batterij of start-SoC onbekend is. De `plan_execution`-samenvatting benoemt haar gemiddelden per kwartier met `mean_basis: "per_quarter"`; ze worden nooit tot een venstertotaal vermenigvuldigd. Het blok bevat `negative_prices` met de 7- en 30-daagse sommen per regime. Zie `docs/ems-ng/NEGATIVE_PRICE_FIELDS.md`. De beslisrijen bevatten ook `battery_charged_total_kwh` (schema 4; oudere rijen lezen `null`): de stijging van de laadteller over de lokale dag (teller bij de eerste meting van de volgende dag min de eerste meting van de dag), alle kwartieren inbegrepen. `executed_charge_kwh` is de som van de positieve gemeten batterijcellen van alleen de getraceerde kwartieren; `reasons.unmeasured_quarters` is het aantal kwartieren zonder meting en verklaart waarom `executed_charge_kwh` lager kan zijn dan `battery_charged_total_kwh`. `executed_discharge_kwh` heeft dezelfde getraceerde-kwartierbasis. De twee cijfers verschillen ook door conversieverlies ten opzichte van een SoC-delta maal capaciteit. Zonder teller of dagstartmeting is `battery_charged_total_kwh` `null` en `reasons.battery_charged_total_kwh` is `counter_missing` (of `counter_reset`); nooit 0. Dagen van voor schema 4 hebben geen dagstartmeting. Schema 5 voegt twee velden toe die alleen worden vastgelegd (planning en uitvoering lezen ze niet). `gap_counts` is `{soort: {reden: n}}`, het werkelijke aantal verzendgat-records van die lokale dag (de lijst `dispatch_gap_records` houdt zelf alleen de nieuwste 16); maximaal 16 redenen per soort, de rest telt onder `other`; het blijft na een herstart bestaan en is `null` voor dagen van voor schema 5 en wordt daarna nooit gevuld. `error_register` heeft de categorieën `a` tot en met `f`, elk `{count, eur, source}`: `a` vroege-stop-gaten en `b` alle andere gatsoorten (bron `gap_counts`), `c` regret van `non_executable` plus `model` en `e` regret van `forecast_load` plus `forecast_pv` (bron `regret_attribution`), `d` onnodige cycli (`unnecessary_eur`, anders de gemarkeerde cycli met bron `cycle_settlements`) en `f` herhaling. Een categorie zonder bron toont `source` `no_source` met `count` en `eur` `null`; nooit 0.

Het blok `learning_journal` toont de nieuwste regels van het leerjournaal (alleen registratie, buiten diagnostics leest niets het). Velden: `max_lines`, `max_bytes` (grenzen van de store), `lines_stored`, `read_only` (een document met nieuwere versie of een onleesbaar document blijft onaangeroerd), `refused_lines`, `counts` (`by_category`, `by_status`), `lines` (nieuwste 20, oudste eerst) en `reason` (null als er regels zijn). Een regel bevat `time` (Europe/Amsterdam), `category`, `item`, `old_value`, `new_value`, `evidence_days`, `error_24h_before`, `error_24h_after`, `error_7d_before`, `error_7d_after`, `eur_effect`, `would_change_strategy` en `status` (shadow, active of reverted). Regels van categorie `deviation` leggen één afwijking van een afgesloten dag vast (gemiste export, vroege stop, vermogen boven de haalbare band, dubbel geteld herplannen, besparingsverschil of een andere opgeslagen foutoorzaak): `item` is `<dag>:<soort>:<oorzaak>` (één regel per sleutel, een dag opnieuw afsluiten voegt niets toe), `new_value` bevat `class` (`planning_error`, `execution_error` of `external`), `cause`, `kind` en `correction_ref` (`issue` en `version` uit het fixregister, null als die ontbreekt) en `eur_effect` is null, nooit 0, als het niet te berekenen is. Alleen registratie: niets stuurt op deze regels.

Het blok `shadow_log` vat het blijvende schaduwlogboek per kwartier samen (bewaartermijn 14 dagen, groottegrens 384 KB; de oudste rijen gaan eerst en `retention_days_effective` zakt dan onder 14). Velden: `entries`, `days_covered`, `unknown` (redencode naar aantal rijen; een onbekend plan, onbekende meting of prijs is `null` met een reden zoals `no_plan`, `no_measured_series` of `no_prices`, nooit 0), `retention_days_effective`, `boiler_days` en `recent` (de laatste 8 rijen met `would_kwh`, `actual_kwh`, `price_eur_per_kwh`, de afgeleide kosten en verschillen en `reason`; boilerrijen bevatten ook `ev_charging`, `battery_grid_charging`, `grid_peak_kw` (netimport van het kwartier in kW) en `over_connection_limit`, dat `null` is zolang de optie `grid_connection_a_per_phase` leeg is; eerder opgeslagen rijen lezen deze als `null`). `boiler_days` wordt opgebouwd uit de opgeslagen boilerrijen en heeft `days` (per UTC-datum: `on_quarters`, `kwh`, `windows` en `windows_dropped`) en `days_dropped`. Elk venster voegt opeenvolgende kwartieren met boiler-kWh boven 0 samen en heeft `start` (UTC UU:MM), `quarters`, `kwh`, de met kWh gewogen `price` en, indien bekend, de vlaggen `ev`, `bgc` en `ocl` (waar als een kwartier ze had). Grenzen: 14 dagen (de bewaartermijn), 12 vensters per dag (nieuwste blijven) en in totaal 24576 bytes (oudste dagen vallen eerst af). Alleen schaduw. Voorlopig wordt alleen de boilercomponent geschreven; EV- en klimaatrijen volgen.

Het blok `cycle_settlements` toont de meest recente laadcycli uit de opgeslagen financiele dagrijen (alleen weergave, er wordt niets geschreven): `recent_cap` (20), `cycles_stored`, `cycles` (nieuwste eerst: `date` plus de cyclusvelden `start`, `end`, `charged_kwh`, `discharged_kwh`, `hold_hours`, `net_yield_eur`, `net_yield_reason`; een niet afgerekende cyclus heeft `net_yield_eur` `null` met reden, nooit 0 EUR) en `reason`. De 7/14/30-dagenvensters van `performance_windows` tonen `cycles`: `value` is `{count, total_net_yield_eur, average_net_yield_eur, yield_reason}` over de dagen met cyclusdata; met minder dan 3 van zulke dagen is het `unknown` (`insufficient_days` of `not_recorded`), en bij niet afgerekende cycli blijft het aantal staan en zijn de opbrengstcijfers `null` (`yield_reason` `cycles_unsettled`).

Het blok `hold_settlements` vat de afgerekende vasthoudbeslissingen in de opgeslagen beslisrijen samen (alleen weergave, er wordt niets geschreven). Velden: `schema` (nummer van de indeling), `rows_stored`, `days_with_holds`, `holds` (alle beslissingen), `settled` (met afrekenwaarde), `unknown` (zonder afrekenwaarde, met een reden in de rij; nooit als 0 EUR geteld en nooit in het gemiddelde), `mean_settlement_eur` en `total_settlement_eur` (alleen over de afgerekende beslissingen, `null` zonder), `recent` (de nieuwste 30 beslissingen: `date` plus de velden van `decision_days`) en `reason` (waarom er geen cijfers zijn). Elke beslissing heeft `basis` (`price_comparison`: `settlement_eur` vergelijkt de prijs van het eind- met het beginkwartier en meet geen verloren energie; een negatieve waarde betekent alleen dat de eindprijs lager was) en daarnaast het gemeten lek van het vasthoudvenster: `leak_kwh` (verloren DC-kWh, 0 als geen kwartier lekte) en `leak_eur_indicative` (kWh van elk lekkend kwartier tegen de exportprijs, zonder rendementsomrekening, alleen indicatief). Beide zijn `null` met `leak_reason` (`window_unresolved`, `window_unmeasured` of `no_price`) als ze onbekend zijn, nooit 0; `window_unresolved` blijft staan als het laatste kwartier na een herstart pas bekend werd. De afrekening is een waardering, geen kasstroom: `cash` is altijd `false`. `settlement_eur` wordt berekend over `settled_kwh`, de gewaardeerde DC-kWh: `hold_kwh` begrensd tot wat in het vasthoudvenster fysiek ontladen kon worden (de som over de kwartieren van het kleinste van het maximale ontlaadvermogen en het huisverbruik plus de exportlimiet, maal de kwartierduur, boven de actieve ondergrens); `settled_kwh` kan dus lager zijn dan `hold_kwh`. Is het verbruik, het ontlaadvermogen of de exportlimiet onbekend, dan is er geen begrenzing en is `settled_kwh` gelijk aan `hold_kwh`. Schema 4 voegt `missed_hold_kwh` en `missed_hold_eur_indicative` toe: de gemeten ontlading van kwartieren in het venster waarin vasthouden gepland was maar wel een commando is geschreven (het record `plan_execution.hold_discharge_commanded`; `leak_kwh` en `leak_eur_indicative` tellen deze kwartieren, elk één keer, bij het lek zonder commando op, zodat een vasthouden met commando dat toch ontlaadde nooit als 0 wordt afgerekend), en de indicatieve waarde per kwartier `kWh * (herlaadprijs - kwartierprijs * round trip / 100)`, met als herlaadprijs de exportprijs van het eindkwartier van de beslissing. De waarde gebruikt alleen prijzen en sluit batterijslijtage uit. Beide zijn `null` met `missed_hold_reason` (`window_unresolved`, `window_unmeasured`, `no_price`, `no_end_price` of `no_efficiency`) als ze onbekend zijn, nooit 0 (`no_price`, `no_end_price` en `no_efficiency` houden de kWh). Beslissingen gebruiken schema 4; rijen van schema 3 houden hun cijfers en tonen de missed-hold-velden als `null`; rijen van schema 1 en 2 zijn onbegrensd en tonen `settled_kwh` en `cash` als `null`. Alleen weergave. De 7/14/30-dagenvensters van `performance_windows` tonen dezelfde cijfers als `hold_settlement`: `value` is `{mean_eur, holds, unknown}`, `unknown` met reden `no_reference_day` als het venster geen beslissing heeft.

Elke opgeslagen vasthoudbeslissing bevat ook `planned_end` (het einde van de aaneengesloten HOLD-rijen van het uitgegeven plan vanaf het openingskwartier; `None` als de planrijen niet beschikbaar waren), `actual_end` (het kwartier waarin de beslissing sloot), `early_end_missed_eur` en `early_end_reason`. Bij een beslissing die voor `planned_end` eindigde is `early_end_missed_eur` een schatting: de afrekening alsof de beslissing tot `planned_end` had geduurd (zelfde prijzen, slijtage, rendement en plafond) min de afgerekende waarde. Een beslissing die tot het geplande einde liep, slaat 0,0 op met `not_early`; een ontbrekend gepland einde `None` met `no_planned_end`; een onbekende prijs op het geplande einde `None` met de prijsreden van de afrekening. Oudere opgeslagen beslissingen lezen deze velden als `None`. Alleen registratie. Het beslisrij-veld `minutes_below_reserve` is een dagtotaal van de minuten waarin het SoC onder de schrijfondergrens van de omvormer lag (`write_floor_percent`, nooit het beleidsminimum); elke ronde telt de tijd sinds de vorige ronde erbij, begrensd op 15 minuten, dus een refresh-gat maakt het een ondergrens. Zonder SoC- of ondergrens-waarde blijft het `None` met `no_source`.

Het blok `flex_bias_shadow` (alleen schaduw, `applied` is altijd false) toont onder `promotion.indicative_eur` twee eurobenaderingen van de belastingbias-correctie per afgesloten dag: `saving_eur` (label `indicative, apportioned`, vraagt de regretverdeling van de dag) en `saving_eur_price_based` (label `indicative, price-weighted`: de absolute dagfout in kWh van de basisbelasting van het plan min die van de gecorrigeerde reeks, maal de gemiddelde importprijs `mean_price_eur_per_kwh` van de dag; geen regretverdeling nodig). De prijsgebaseerde waarde negeert wanneer in de dag de fout viel en is dus een grove indicator. Een dag zonder opgeslagen prijzen toont null; het totaal is `total_saving_eur_price_based`. `promotion` bevat ook `price_based_saving_eur` (hetzelfde totaal) en `days_without_regret` (vensterdagen met een prijsgebaseerde waarde maar zonder regretgebaseerde). In de bewijstabel van de belastingbias toont een dag waarvan de regretverdeling `unavailable` is de reden `regret_unavailable` (toerekening mislukt), los van `split_not_computed` en `forecast_not_dominant`; de geschiktheid verandert niet. Elke dag heeft ook `saving_eur_per_quarter` (label `indicative`): hetzelfde kWh-foutverschil per kwartier, elk gewogen met de eigen koopprijs van dat kwartier, en `quarters_priced`. Het is null op een zomertijd-/wintertijddag (92 of 100 kwartieren), als de opgeslagen rij `base_quarter_idx` mist, of als minder dan 90 % van de kwartieren een eindige prijs heeft. Het blok toont `total_saving_eur_per_quarter` en `annualised_eur_per_quarter` (totaal / geprijsde dagen * 365); beide zijn null zonder geprijsde dag. Niets hiervan voedt het plan.

Het blok `flex_bias_shadow` bevat ook `live_vs_shadow`: over de laatste 7 afgesloten flexdagen vergelijkt het de live-equivalente voorspelling (`raw`) met de schaduwvarianten `ratio`, `ratio2` en `intraday`. Per variant is `bias_pct` het gemiddelde van de getekende dagbias (positief = overvoorspeld), `wape_pct` de gemiddelde dag-WAPE, `mae_bias_pct` de gemiddelde absolute dagbias en `days_used` het aantal dagen met waarden (een dag zonder een variant wordt alleen voor die variant overgeslagen); zonder dagen is de waarde null. Met minder dan 7 bruikbare dagen is `status` `collecting` (zie `days_found`) en zijn alle variantwaarden null, anders `ready`. De standaardroute toont altijd `collecting`. Alleen lezen; niets wordt opgeslagen of toegepast.

Het blok `flex_bias_shadow` bevat ook `promotion_robust`, de promotie-uitlezing (zelfde opbouw als `promotion_fast`) van de schaduwvariant `robust`: de gepoolde verhouding werkelijk/LP-basis over de voorgaande 7 dagen met uitschieterdagen weggelaten (kandidaat-EV- of boilerdagen, maar ook dagen met lage last). Een dag valt af als zijn eigen verhouding buiten 0,67 tot 1,5 keer de mediaan van de dagverhoudingen in het venster ligt. De overige dagen worden gepoold en begrensd zoals `ratio_factor` (ondergrens 0,5, bovengrens 1,0). Blijven er minder dan 3 dagen over, dan is de factor gelijk aan `ratio_factor` en is `robust_fallback` true. Elke opgeslagen dag heeft `robust_factor`, `robust_shadow_kwh` (`robust_factor` keer `lp_base_kwh` plus `addback_kwh`), `robust_excluded_days` (de weggelaten datums), `robust_fallback` en, op dagen met kwartierdata, `robust_bias_corrected_pct`, `robust_wape_corrected_pct` en `robust_under_corrected_pct`. De band is symmetrisch en onafhankelijk van `absence_flag`. Alleen schaduw: `applied` blijft false en er wordt live niets gecorrigeerd.

Het blok `flex_bias_shadow` bevat ook `outlier_rule`, een uitlezing die alleen in de schaduw draait; niets voedt het live geleerde profiel of het plan. Per afgesloten dag staan er `outlier` (de verhouding werkelijk/LP-basis van de dag is lager dan 0,5 of hoger dan 2,0 keer de mediaan van de vorige 14 dagen, minimaal 3 eerdere dagen nodig), `change_point` (de nieuwste 3 opeenvolgende dagen wijken alle minstens 20 % af van de eerdere mediaan, in dezelfde richting), `would_adopt` (onwaar bij een uitschieter) en de basisfout in kWh met en zonder de regel over een venster van 24 u en van 7 d: `err_24h_without_rule_kwh`, `err_24h_with_rule_kwh`, `err_7d_without_rule_kwh`, `err_7d_with_rule_kwh`. Met de regel blijven uitschieters buiten de gepoolde verhouding; bij een omslagpunt worden de recente dagen overgenomen met het snelle venster van 2 dagen in plaats van 7. Het blok heeft ook `days_with_rule`, `outlier_days`, `change_point_days`, `evaluated_days` en de `mean_err_*`-cijfers, die gemarkeerde uitschieters weglaten. De drempels zijn niet afgestemd.

Het blok `flex_bias_shadow` bevat ook `attribution`: het verdeelt de basislast-voorspelfout (LP-basis min werkelijke basis) over `immature` kwartieren (leerbucket onvolwassen, add-back overgeslagen) en `mature` kwartieren (add-back behouden), totaal en per `day_type` (`workday`, `weekend`). Per deel staan `lp_base_kwh`, `actual_base_kwh`, `n_quarters`, de gepoolde `bias_pct` ((som lp-basis - som werkelijk) / som werkelijk) en `error_share_pct` (aandeel in de som van de absolute gepoolde fouten van beide delen; samen 100, null als het totaal 0 is). Dagen van voor dit veld worden overgeslagen (`days_used` telt de overige). Alleen diagnostiek; `applied` blijft false.

De 7/14/30-dagenvensters van `performance_windows` tonen ook `ev_sessions` (naast `kpis`, niet erin): `sessions` (gestart in de gesloten dagen van het venster, op lokale startdatum), `with_plan` en `kpis` met de gemiddelden van werkelijk min gepland per sessie (`kwh_delta_mean`, `max_kw_delta_mean`, `cost_eur_delta_mean`, `kwh_per_pct_delta_mean`, `kwh_per_pct_delta_pct_mean`). Een KPI is bekend vanaf 3 vergeleken sessies (`n_days` telt sessies); anders is hij `unknown` met reden `no_sessions_in_window`, `no_plan_in_window` of `insufficient_sessions`. Alleen weergave.

De financiele KPI's van een `performance_windows`-venster gebruiken alleen dagen met dezelfde aannames als de referentiedag (`efficiency_source` en de slijtagebasis `wear_cpy_known`; het dagelijkse slijtagetarief en opgeslagen-waardetarief worden niet vergeleken en een dag zonder een van beide blijft meetellen). Een afgesloten dag heeft altijd een `efficiency_source`: `unresolved` als de rendementsbepaling bij het afsluiten faalde. Een dag die zonder bron is afgesloten (oudere rijen) krijgt bij een latere ronde eenmalig het label `backfill:<bron>` (`last_trusted`, `learned` of `override`; nooit `default` en nooit een verlopen `last_trusted`, ouder dan 30 dagen), op basis van de huidige bepaling; anders blijft hij `null` met `reasons.efficiency_source`. Een aangevulde dag wordt vergeleken op de onderliggende bron (zonder het voorvoegsel `backfill:`): hij blijft in het venster als die gelijk is aan de bron van de referentiedag en valt af (`assumption_tuple_mismatch`) als ze verschilt; `reason_detail` noemt het afwijkende veld als `assumption_tuple_mismatch:<veld>` (`missing_assumption:<veld>` zonder referentiedag) en `exclusion_causes` krijgt `missing_wear_cpy_known`; een `unresolved`-dag telt als een eigen bron. Elk venster meldt `backfilled_days` (meegetelde dagen met een aangevuld label) en hetzelfde aantal in `exclusion_causes.backfilled_days`, zodat een aangevulde dag nooit als van nature betrouwbaar wordt voorgesteld.

De `kpis` van elk `performance_windows`-venster bevatten ook `net_saving_after_wear_eur_current`, een schatting van de nettobesparing na slijtage herberekend op de huidige aannames. Het referentietuple en het slijtagetarief komen van de nieuwste dag met een volledig tuple. Een dag met een andere `wear_cpy_known` maar dezelfde `efficiency_source` wordt lineair in het slijtagetarief herberekend (`net + wear - wear * referentietarief / dagtarief`, vereist `wear_rate_eur_per_dc_kwh` > 0, `wear_eur` en `net_result_eur`); een dag met een andere `efficiency_source` boekte andere stromen en valt af als `efficiency_source_not_restatable`; een dag zonder invoer valt af als `missing_<veld>`. Velden: de gebruikelijke `value`, `n_days`, `status`, `reason` (minder dan 3 bruikbare dagen geeft `insufficient_days_with_value`; ook `no_reference_day`, `no_reference_wear_rate`) plus `estimate` (altijd `true`), `tuple` (`efficiency_source`, `wear_cpy_known`), `wear_rate_eur_per_dc_kwh` (het referentietarief), `restated_days` en `excluded` (lijst van `[reden, aantal]`). De overige KPI's, `days_with_data` en de uitsluitingen blijven gelijk en opgeslagen waarden worden nooit aangepast.

Het blok `purchase_value` toont wat de energie in de batterij oorspronkelijk kostte (een sunk cost, alleen weergave: het voedt geen beslissing, geen reserve en geen omvormerschrijfactie). De voorraad wordt één keer per afgesloten kwartier gevoed uit de gemeten DC-lading en -ontlading en de kwartierprijzen: uit het net geladen energie tegen de importprijs, met PV geladen energie tegen de exportprijs begrensd op nul. Een ontlading haalt kWh weg tegen het lopende gemiddelde, dus de gemiddelde prijs verandert er nooit door. De voorraad staat in een eigen opslag en blijft bestaan na een herstart en een update. Velden: `average_price_eur_kwh` (gemiddelde oorspronkelijke prijs per DC-kWh), `total_value_eur` (kWh maal de gemiddelde prijs), `cost_per_available_kwh_eur` (gemiddelde prijs gedeeld door het enkelvoudige rendement, plus het slijtagetarief), `kwh` (DC-kWh in de voorraad) en `reason`. Een onbekend cijfer is `null` en `reason` noemt de code (bijvoorbeeld `unknown_price`, `unknown_flow`, `empty_stock`, `unknown_efficiency`, `unknown_wear`), nooit 0. Na een herstart wordt de opgeslagen laadtoestand vergeleken met de gemeten; verschillen ze meer dan 10 % van de batterijcapaciteit, dan is de voorraad onbekend met `reason` `soc_mismatch`. Zonder store is `reason` `not_available`. Dezelfde weergave is het attribuut `purchase_value` van de beslissingsuitleg-sensor.

Het blok `battery_flow_register` is het jaar-tot-nu-register van hoe de batterij is geladen en ontladen (alleen registratie: het voedt geen plan, beslissing of omvormerschrijfactie, label `estimated`). `year` is het lokale kalenderjaar. `grid_charge_kwh` en `pv_charge_kwh` zijn de DC-lading van het net en van eigen PV, `battery_to_grid_kwh` en `battery_to_house_kwh` de ontlading naar het net en naar het huis, elk opgeteld uit de kwartierrecords van de evidence-sectie `battery_allocation` van 1 januari tot vandaag. Alleen kwartieren met een bekende waarde tellen mee; een onbekend kwartier is een dekkingsgat, nooit 0. `quarters_recorded` is het aantal kwartieren met minstens één bekende waarde, `quarters_expected` het aantal kwartieren vanaf de latere van 1 januari 00:00 lokaal en het eerste geregistreerde kwartier tot het laatst afgesloten kwartier, en `coverage_ratio` is `quarters_recorded / quarters_expected` (`None` als er niets verwacht wordt). Een onbekend totaal is `None` met `reason` (`no_evidence_store`, `no_quarters`, `no_known_figures`, `read_failed`) of een regel in `field_reasons`. `loss_dc_kwh` is het gemeten round-trip-verlies aan de batterijzijde (DC), `lading - ontlading - (SoC einde - SoC begin)` per kwartier, opgeteld over het jaar. Het geldt alleen voor de batterij (DC)-kant: omvormerverlies is NIET inbegrepen. Anders dan de vier geschatte velden is het gemeten (`field_labels` is `{"loss_dc_kwh": "measured"}`; het blok-`label` geldt nog voor de vier geschatte velden), het wordt niet afgekapt, dus een kwartier of het totaal kan door meetruis licht negatief zijn, en het is alleen zinvol per dag of per jaar. Het heeft een eigen dekking: `loss_quarters_recorded` telt de kwartieren met een bekend verlies en `loss_coverage_ratio` is `loss_quarters_recorded / quarters_expected`; een kwartier met bekende stromen maar onbekend verlies (geen SoC-meting op een kwartiergrens) telt mee in `quarters_recorded` maar is een verliesgat, nooit als 0 opgeteld. `loss_dc_kwh` is `None` met `field_reasons` als er geen verlies bekend is. De `conversion_loss_kwh` en `conversion_loss_eur` van de financiële dagrij blijven een modelschatting; de dagrij draagt het gemeten cijfer als `loss_dc_kwh_measured` met `loss_quarters_recorded`. `quarters_unrecorded` is het aantal verwachte kwartieren zonder bekende waarde (normaal `quarters_expected - quarters_recorded`). `unrecorded_reasons` telt die kwartieren per redencode: de kommagescheiden `reason` van het record wordt gesplitst, een kwartier met meerdere codes telt bij elke code één keer, een kwartier waarvan het record een ontbrekende of lege `reason` heeft telt onder `legacy_record` (geen `schema` en geen `loss_dc_kwh`-sleutel) of anders `unspecified`; een opgeslagen `reason` wint altijd, en een verwacht kwartier zonder enig record telt onder `no_record`; de codetellingen kunnen dus meer opleveren dan `quarters_unrecorded`. De redencodes staan bij de redencodes van het batterijstroomregister hierboven. `loss_unrecorded_reasons` doet hetzelfde voor de kwartieren met onbekend `loss_dc_kwh`. `unrecorded_quarter_list` benoemt die kwartieren: elk verwacht kwartier zonder bekend stroomcijfer of zonder bekend verlies, oudste eerst, alleen de nieuwste 48 (`unrecorded_quarter_list_total` is het volledige aantal, `unrecorded_quarter_list_truncated` is waar als oudere zijn weggelaten). Elke invoer heeft `quarter_start` (UTC ISO-tijdstempel), `flows_recorded`, `loss_recorded`, `reasons` (dezelfde codes, `no_record` voor een kwartier zonder enig record) en `raw_charge_kwh` (de `raw_battery_charge_kwh`-referentie van dat kwartier, `null` als onbekend). Er is geen aparte herstartreden: herstart- en installatiekwartieren zijn te zien via codes zoals `low_coverage` en `unknown_flow`. Alleen registratie en diagnostiek. `energy_coverage_ratio` is de energiegewogen dekking: `(grid_charge_kwh + pv_charge_kwh) / energy_reference_kwh`, en `energy_gap_kwh` is `energy_reference_kwh - (grid_charge_kwh + pv_charge_kwh)`. Het gat wordt per kwartier verklaard: `energy_gap_quarters` somt maximaal 48 kwartieren met bekende referentie en een gat boven 0,001 kWh op (`quarter_start` UTC, `reason` als de opgeslagen codes kommagescheiden, `no_record` zonder post of `unexplained` met cijfers maar zonder codes, `reference_kwh`, `registered_kwh`, `gap_kwh`); bij meer kwartieren blijven de grootste gaten (gelijk: vroegste eerst) en wordt de lijst op `quarter_start` gesorteerd. `energy_gap_other_kwh` is het niet-getoonde positieve gat, `energy_overbooked_kwh` de (positieve) som van kwartieren die boven hun referentie zijn geboekt, `energy_gap_unreferenced_kwh` de (nul of negatieve) energie geboekt in kwartieren zonder bekende referentie of buiten het verwachte bereik. Identiteit: som van de getoonde `gap_kwh` + `energy_gap_other_kwh` - `energy_overbooked_kwh` + `energy_gap_unreferenced_kwh` = `energy_gap_kwh` (exact op ongeronde waarden; de uitgegeven velden zijn op 4 decimalen afgerond). Deze vier sleutels zijn `None` met een regel in `field_reasons` zonder referentie. `energy_reference_kwh` is de som van `raw_battery_charge_kwh` (de ruwe DC-lading van de batterij, een andere definitie dan het register) van de `quarter_history`-rijen over dezelfde kwartieren als `quarters_expected`; er wordt geen aparte omvormer-netlaadteller gelezen, dus deze ruwe lading is de referentie. Kwartieren zonder bekende referentie blijven buiten beschouwing en tellen mee in `energy_reference_quarters_unknown`. Heeft geen kwartier een referentie, dan zijn `energy_gap_kwh` en `energy_coverage_ratio` `None` met een regel in `field_reasons` (`no_reference`), nooit 0. `coverage_ratio` blijft kwartiergebaseerd en is dekking op elk veld: een kwartier telt mee als minstens een van de vier stroomcijfers bekend is, dus bekende lading kan onbekende ontlading verbergen. `charge_quarters_recorded` en `discharge_quarters_recorded` tellen de kwartieren met een bekend laad- of ontlaadcijfer. De ontlading wordt op dezelfde manier op energie gewogen: `discharge_energy_reference_kwh` somt per verwacht kwartier de ruwe ontlading van de `quarter_history`-rij, anders `counter_battery_discharge_kwh` van het registerrecord; de geregistreerde ontlading is `battery_to_grid_kwh` plus `battery_to_house_kwh`. `discharge_energy_gap_kwh`, `discharge_energy_coverage_ratio`, `discharge_energy_gap_quarters`, `discharge_energy_gap_other_kwh`, `discharge_energy_overbooked_kwh`, `discharge_energy_gap_unreferenced_kwh` en `discharge_energy_reference_quarters_unknown` spiegelen de ladingcijfers; zonder ontlaadreferentie zijn ze `None` met een regel in `field_reasons`, nooit 0. Het blok faalt nooit en schrijft nooit. `days` splitst dezelfde posten per lokale dag, oudste eerst, met één rij voor elke lokale dag met een allocatiepost: `date`, `grid_charge_kwh`, `pv_charge_kwh`, `discharge_kwh` (batterij naar net plus batterij naar huis, de registerbasis), `battery_to_grid_kwh`, `battery_to_house_kwh`, `discharge_quarters_recorded` (kwartieren met een bekend ontlaadcijfer; de drie ontlaadcijfers zijn null, nooit 0, als er geen bekend is), `quarters_recorded`, `quarters_expected`, `coverage_ratio`, `loss_quarters_recorded` en `loss_coverage_ratio`. `quarters_expected` van een dag telt de kwartieren van zijn lokale middernacht-periode (23 of 25 uur op een DST-dag), begrensd tot het venster van het jaarblok (eerste geregistreerde kwartier tot het laatste gesloten kwartier); een dag buiten dat venster heeft 0 verwachte kwartieren en `None`-ratio's. Onbekende dagwaarden zijn `None`, nooit 0. `days` bevat hooguit de laatste 31 dagen; `days_truncated` is `true` als oudere dagen zijn weggelaten, anders tellen de rijen op tot de jaartotalen. Zolang er geen kwartier is geregistreerd is `days` `[]` en `days_truncated` `false`. `counter_samples` toont, voor de batterijenergietellers `charge` en `discharge`, de grootte van de bewaarde monsterbuffer: `count`, en het `oldest` en `newest` monstertijdstip (ISO, UTC); een lege of ontbrekende buffer geeft `count` 0 en `null`-tijdstippen, en er worden geen ruwe tellerwaarden getoond. Een kwartier waarvan een richting op `counter_unavailable` eindigde, heeft `counter_detail` in zijn batterij-allocatierecord, per richting (`charge`, `discharge`) de deelreden `counter_missing`, `counter_gap` of `counter_reset`; het `reason`-token zelf blijft ongewijzigd.

Redencodes van de batterij-allocatierecords (`reason` van een kwartier, meerdere codes komma-gescheiden; een veld met reden is `null`, nooit 0):

- `unknown_flow`: het gesloten kwartier is niet gemeten terwijl deze run actief was.
- `catchup_window_exceeded`: de verversingslus stond meer dan vier kwartieren stil; het kwartier valt buiten het inhaalvenster en is niet in de aankoopwaarde-voorraad geboekt. Heeft de meter het kwartier nog, dan houdt het register de gemeten lading en het netaandeel (`grid_charge_kwh`, `pv_charge_kwh`); ontlading, export en SoC blijven `null`.
- `soc_unverified`: de gemeten SoC was na een herstart nog niet geldig, dus het kwartier is niet in de voorraad geboekt. Het register houdt de gemeten lading van het kwartier zolang de meter het heeft (ontlading blijft `null`); een geboekt record wordt nooit door dit herstel vervangen, dus een tweede run verandert niets.
- `not_fed`: de aankoopwaarde-opslag weigerde het kwartier (al geboekt).
- `no_meter_coverage`: de meter zag niets van het kwartier, dus de lading is onbekend.
- `unknown_grid_share`: de lading is bekend maar het netaandeel niet.
- `unknown_soc_start` / `unknown_soc_end`: er is geen SoC bekend op de start- / eindgrens van het kwartier, dus `loss_dc_kwh` is `null` (nooit 0). De grens-SoC is het eerste monster binnen 2 minuten na de grens; zonder dat wordt het dichtstbijzijnde monster aan weerszijden binnen 5 minuten (`_ALLOC_SOC_NEAREST_BOUND`) gebruikt; anders wordt de code geschreven. De oude code `unknown_soc` wordt niet meer geschreven; eerder opgeslagen records houden hem.
- `legacy_record`: alleen diagnostiek, nooit in een record geschreven. De opgeslagen regel heeft geen bruikbare `reason` en heeft geen `schema`- en geen `loss_dc_kwh`-sleutel (een record van een oudere versie). Een opgeslagen niet-lege `reason` wint altijd van dit label.
- `unspecified`: alleen diagnostiek, nooit in een record geschreven. Een regel in het huidige formaat (met een `schema`- of `loss_dc_kwh`-sleutel) zonder enige redencode. De recordbewaker maakt dit onbereikbaar, dus een telling hier is een regressiesignaal.
- `reason_missing`: geschreven door de recordbewaker als een kwartier met onbekend verlies zonder `reason` in de opslag komt. Dit hoort niet voor te komen; het wijst op een schrijfpad dat zijn reden kwijtraakte.
- `idle_noise`: de batterij bewoog hooguit `BATTERY_IDLE_QUARTER_NOISE_KWH` (0,03 kWh, lading plus ontlading) in het kwartier, dus een onbekende export wordt als 0 vastgelegd in plaats van onbekend. De gemeten cijfers blijven in het record. Alleen registratie, geen optie.
- `counter_pending`: het kwartier is geschat uit de cumulatieve batterij-energietellers, maar de tellermonsters reiken nog niet tot het kwartiereinde (de teller loopt achter). De richting krijgt deze reden en geen waarde. Een latere aanvulling maakt het af zodra de teller bijgekomen is, binnen de laatste 4 gesloten kwartieren.
- `counter_unavailable`: de richting heeft geen bruikbare teller, of was na die 4 kwartieren nog `counter_pending`. Ze krijgt deze reden en geen waarde, nooit 0. Een `counter_unavailable`-kwartier wordt binnen die 4 kwartieren net als een wachtend kwartier opnieuw geprobeerd: een latere meting kan het alsnog aanvullen. Oudere blijven ongemoeid.

Tellervulling: een kwartier waarvan de metingdekking verloren ging (bijvoorbeeld rond een herstart) kan worden geschat uit de twee cumulatieve energietellers van de omvormer (batterij totaal geladen en ontladen). Zo'n record heeft `source` `counter_delta` (`meter` als de meter de stroom leverde) en de schatting in `counter_battery_charge_kwh` en `counter_battery_discharge_kwh` (elk `null` met een reden als het niet te schatten is, nooit tegelijk een waarde en een reden). De tellers hebben maar ongeveer 0,1 kWh resolutie, dus deze vulling is een schatting, geen meting. De tellers worden alleen gelezen: geen omvormerschrijfactie, en het register blijft alleen registratie. Het voedt geen plan, beslissing of sturing, en de vulling voedt de aankoopwaarde niet. Voorbeeld met verzonnen getallen: een kwartier met `counter_battery_charge_kwh` 0,3, `counter_battery_discharge_kwh` 0,1 en `source` `counter_delta`. De evidence-`quarter_history`-rij van dat kwartier heeft `raw_battery_source`: `meter` als de ruwe velden van de meter komen, `counter_delta` als alleen de tellerschatting bestaat (de tellervelden zijn dan gevuld en de ruwe velden blijven `null`), `null` als geen van beide bekend is. Die rij toont wat bij het sluiten bekend was en wordt niet herschreven door de aanvulling. De ontlaaddekking gebruikt het tellercijfer als referentie als de `quarter_history`-rij geen ruwe ontlading heeft, zie `discharge_energy_reference_kwh` hierboven.

Elk record bevat ook `soc_source`: `boundary` (beide SoC-waarden zijn grensmonsters), `nearest` (minstens één is het dichtstbijzijnde monster binnen 5 minuten, dus het verlies is ruisiger) of `null` (een SoC is onbekend). Een `quarter_history`-SoC is geen bron: die wordt in dezelfde verversing gelezen als het monster van de runner en geeft geen onafhankelijk monster. Alleen registratie.

Een record met alleen een reden (alle vier registervelden `null`) vervangt nooit een kwartier dat al registercijfers heeft; een echt record vervangt een record met alleen een reden.


Rijen hebben schema 2. Twee opgeslagen rijvelden voeden de onderstaande blokken: `hindsight_cost_eur` (de theoretische kosten van de dag) en `fault_causes` (uitvoeringskosten in EUR per foutoorzaak: `not_commanded`, `not_executed`, `discharged_instead`, `hold_leak`, `external_installation`). Rijen van vóór schema 2 hebben `null` (of een lege `fault_causes`) met een reden in `reasons`; ze worden nooit als 0 gelezen. Een rij die is verzegeld voordat de regret-splitsing bestond (`fault_causes` leeg met reden `split_unavailable`) krijgt de oorzaken achteraf, en de reden vervalt, zodra de splitsing is opgeslagen; zolang de splitsing ontbreekt blijft de rij ongewijzigd.

Een kwartier dat overlapt met een herstart, installatie, update of herlading van de integratie (vanaf het setup-tijdstip van `last_reload_reason` tot het einde van een open herstelperiode van de herstartpoort) krijgt `external_installation: true` in `quarter_history` en `execution`. De uitvoeringskosten in EUR komen onder de oorzaak `external_installation` in plaats van onder de uitvoeringsgat-code, zodat ze niet met de andere oorzaken worden vermengd. De sleutel ontbreekt in `fault_causes` op een dag zonder zo'n kwartier (nooit een verzonnen 0). Alleen registratie: er wordt niets op aangestuurd en er wordt geen register geschreven.

De gemarkeerde hold-lekkwartieren achter `ems_shadow.plan_execution.hold_leak.days` (en de `hold_leak`-kosten hierboven) staan in een eigen kleine opslag, zodat het lekbewijs een herstart overleeft; de nieuwste 7 dagen blijven bewaard. Dit is alleen registratie: er wordt niets op aangestuurd en er wordt geen register geschreven.

`finance_days.utilisation` bevat de benutting van het perfect-foresight-optimum over 7 en 30 dagen, `(plain_self_consumption_cost_eur - actual_net_cost_eur) / (plain_self_consumption_cost_eur - hindsight_cost_eur)` opgeteld over het venster (som/som) per regime (`netting_2026` en `post_netting_2027`, nooit gemengd): `{"7d": {regime: cel}, "30d": {...}}`, elke cel met `numerator_eur`, `denominator_eur`, `ratio` (`null` met `reason` `denominator_too_small` onder 0,05 EUR), `days`, `days_end_inventory_unequal` en `end_soc_basis` (`minimum_equal`). De netting-ratio van 2026 is niet vergelijkbaar met 2027. De beslisrijen bevatten `utilisation_ratio`, `utilisation_numerator_eur` en `utilisation_denominator_eur` (schema 2; oudere rijen lezen `null`). Zie `docs/ems-ng/UTILISATION_FIELDS.md`.

`finance_days.six_figures` bevat zes gescheiden cijfers voor de bereiken `day`, `month` en `year` (de lokale datum van vandaag, kalendermaand en kalenderjaar, tot en met vandaag; leeg met een reden zoals `no sealed day yet` zolang er in die periode geen verzegelde dag is, bijvoorbeeld op 1-1), `yesterday` (de echte vorige kalenderdag, leeg als die nog niet verzegeld is), `last_month` en `last_year` (de echte vorige kalendermaand en het vorige kalenderjaar van de lokale datum) en `lifetime` (elke verzegelde dag); elke periode volgt de lokale datum, nooit de nieuwste verzegelde dag; een bereik zonder verzegelde dag is `{value: null, reason}`, nooit 0. Elk bereik is per tariefregime onder `by_regime` (nooit één gemengde som). Elk cijfer is `{value, unit, basis, reason, days_used}`; `value` is `null` (nooit 0) met een `reason` die de ontbrekende invoer noemt als geen enkele dag het cijfer kan geven. De cijfers zijn `bill_saving_eur` (`cash_saving_eur`), `wear_cost_eur` (`wear_eur`, een kost als positief getal), `net_return_eur` (`cash_saving_eur - wear_eur`), `solar_benefit_eur` (`cost_no_solar_no_battery_eur - cost_without_battery_eur`), `battery_benefit_eur` (`net_result_eur`, netto na slijtage, inclusief de verandering in opgeslagen energie) en `ems_extra_eur` (`plain_self_consumption_cost_eur - actual_net_cost_eur`). Twee informatieve cijfers volgen: `feed_in_revenue_eur` (`export_revenue_eur`, de gemeten terugleveropbrengst van de verzegelde dag; `null` met een reden bij rijen zonder die waarde, en `null` voor een dag die niet volledig geprijsd was) en `battery_loss_eur` (`conversion_loss_eur + battery_standby_eur + wear_eur`, `basis: informational`). Het verliescijfer toont zijn onderdelen onder `components`, elk met de tag `inside_cash` (`conversion_loss_eur`, `battery_standby_eur`: al verwerkt in `cash_saving_eur`) of `outside_cash` (`wear_eur`: wordt ervan afgetrokken), en `partial` is `true` als een onderdeel op een dag ontbreekt (een ontbrekend onderdeel telt nooit als 0). Het verliescijfer overlapt `bill_saving_eur` en wordt er nooit nogmaals van afgetrokken: netto rendement = rekeningbesparing - slijtage (+ opgeslagen). `stored_value_eur` staat ernaast en nooit in `net_return_eur`. Dezelfde waarden staan als platte attributen op de sensor `net_return_after_wear`: `<scope>_<figure>` (bijvoorbeeld `month_solar_benefit_eur`), een `<scope>_<figure>_reason` als de waarde `null` is, voor het verliescijfer ook `<scope>_battery_loss_eur_partial`, `<scope>_battery_loss_eur_basis` en per onderdeel een `<scope>_<component>_<inside_cash|outside_cash>`-waarde (bijvoorbeeld `month_wear_eur_outside_cash`), en `six_figures_regime` (het regime van het eerste bereik met een verzegelde dag, behouden voor compatibiliteit). De ongeprefixte `<scope>_<figure>`-sleutels van elk bereik komen uit het eigen regime van dat bereik, gepubliceerd als `<scope>_regime`: het regime dat de dagen van de periode bevat (`last_year` blijft op `netting_2026` na 1-1), en voor `lifetime` het laatste regime met een verzegelde dag (`<scope>_regime` is `null` voor een bereik zonder verzegelde dag). Elk bereik publiceert ook elk regime dat zijn periode dekt als `<scope>_<regime>_<figure>` (met `<scope>_<regime>_<figure>_reason` als het leeg is, bijvoorbeeld `last_year_netting_2026_net_return_eur`) en somt ze gesorteerd op in `<scope>_regimes`; regimes worden nooit tot één totaal opgeteld. De lopende dag is nog niet verzegeld. `today_<figure>` bevat een voorlopige waarde (`today_kind` = `provisional`, `today_incomplete_minutes` = de onvolledige minuten van de lopende dag) voor `bill_saving_eur`, `wear_cost_eur` en `net_return_eur`, alleen-lezen uit het netto rendement van de lopende dag, alleen als `net_today` bestaat, de reset op de lokale datum valt, er een SoC-bron is, hooguit 30 minuten onvolledig zijn en de lopende dag een eigen regime heeft (`today_regime`, bijvoorbeeld `post_netting_2027` op 1-1 terwijl de verzegelde periodes nog `netting_2026` zijn; regimes worden nooit opgeteld). `net_return_eur` is het kasresultaat na slijtage, zonder waardering van de opgeslagen energie. Anders, en voor elk ander cijfer, is `today_<figure>` `null` met een `today_<figure>_reason` (`not_sealed_yet` in `cells`; nooit een gok). Een voorlopige waarde komt nooit in maand, jaar, last_month, last_year of lifetime. De `today`-rijen van `cells` dragen dan `incomplete_minutes`. Het attribuut `cells` somt één platte rij per bereik en cijfer op (plus de lopende dag) als `{scope, figure, value, source, kind, reason_code}`: `source` is `day report` (`day`, `yesterday`), `stored period` (de andere verzegelde bereiken) of `sensor` (`today`); `kind` is `realised`, `theoretical` (een theoretisch regime, nu geen) of `provisional` (`today`); `reason_code` is `null` bij een waarde, anders `not_sealed_yet`, `no_sealed_day`, `no_value`, `unmapped` of `missing_input:<figure>`. Alleen weergave: niets werkt terug op het plan. Elk bereik publiceert ook `<scope>_<figure>_days_used` (het aantal verzegelde dagen dat dat cijfer optelde; `null` als het cijfer geen waarde heeft), `<scope>_days_total` (de verzegelde dagen van het eigen regimeblok van het bereik) en eenmalig `lifetime_first_day` (de eerste verzegelde dag met data, niet de installatiedatum; `null` met `lifetime_first_day_reason` als lifetime leeg is). Een cijfer met minder `_days_used` dan `_days_total` is een gedeeltelijke som.

`finance_days.return_levels` zet drie niveaus van dezelfde dag naast elkaar, voor de bereiken `day`, `last_7_days` en `month`:

- THEORETICAL (theoretisch): het optimum achteraf met perfecte prijzen en voorspellingen (`hindsight_cost_eur`).
- ACHIEVABLE (haalbaar): `planned_net_cost_eur`, het uitgegeven plan doorgerekend op de werkelijke belasting en PV (de regret-stap `issued`), niet op de voorspelling ten tijde van het plan.
- REALISED (gerealiseerd): de gemeten, afgerekende dag (`actual_net_cost_eur`).

Besparingen worden altijd gemeten tegen `plain_self_consumption_cost_eur`. Elk bereik bevat deze velden:

| Veld | Betekenis |
| --- | --- |
| `theoretical_cost_eur`, `achievable_cost_eur`, `realised_cost_eur` | Opgetelde kosten van dat niveau over de dagen van het bereik. |
| `theoretical_saving_eur`, `achievable_saving_eur`, `realised_saving_eur` | Basislijn min die kosten, opgeteld over de dagen die beide hebben. |
| `saving_vs_no_battery_eur`, `saving_vs_plain_self_consumption_eur` | Twee aparte besparingen over dezelfde dagen: de opgeslagen `cash_saving_eur` (tegen geen batterij, een geldbesparing op de huisbelasting) en de besparing uit de verzegelde grootboekdag tegen gewoon eigen verbruik (een rendement): per verzegelde grootboekdag `total_eur` (anders `realized_eur`) min `self_consumption_total_eur`, opgeteld over de datums van de scope die die baseline hebben (`ems/insight/self_consumption_saving.py`, één definitie). Een geldniveau wordt nooit van een rendement afgetrokken. `null` (nooit 0) als geen dag meetelt. |
| `evaluation_saving_eur` | Het cijfer uit de financiële dagrijen van dezelfde scope (`plain_self_consumption_cost_eur` min `actual_net_cost_eur`), naast de kop bewaard; beide kunnen verschillen (zie `savings_reconciliation`). |
| `saving_days_used`, `saving_days_excluded` | Datums die in `saving_vs_plain_self_consumption_eur` zijn opgeteld, en de uitgesloten dagen als `{date, reasons}` (bijvoorbeeld `self_consumption_total_eur missing` of `no sealed ledger day`). `saving_vs_no_battery_eur` telt nog steeds de dagen met `cash_saving_eur`. |
| `plan_gap_eur` | Gerealiseerde min haalbare kosten: wat de uitvoering verloor tegenover het uitgegeven plan. |
| `baseline` | Basis-id van de besparing per periode: `plain_self_consumption`. |
| `level` | Besparingsniveau van `realised_saving_eur`: `realised_incl_stored_value`. |
| `wear_included` | `true`: slijtage zit in de besparing van de periode. |
| `stored_value_included` | `true`: waarde van opgeslagen energie zit in de besparing. |
| `days` | Afgesloten dagen in het bereik. |
| `complete_days` | Dagen met alle drie de kosten en de basislijn. |
| `reason` | Wat ontbreekt, of `null` als niets ontbreekt. |

`last_7_days` is een venster van 7 KALENDERdata dat eindigt op de nieuwste afgesloten dag: een datum zonder rij is een gat en telt niet mee. Een waarde die geen enkele dag kan geven is `null`, nooit 0. `last_7_days` omvat alleen de dagen van het regime van de nieuwste verzegelde dag (het noemt het in `regime` en telt de dagen van het andere regime in het venster in `excluded_other_regime_days`), zodat dagen van twee tariefregimes nooit worden opgeteld (bijvoorbeeld de dagen voor en na 1-1-2027). `last_7_days_by_regime` heeft zo'n scope per regime in het venster; hun `days` tellen op tot de verzegelde dagen van het venster.

Elk bereik heeft ook `window`: de eerste en laatste getelde datum, als `JJJJ-MM-DD/JJJJ-MM-DD` (`null` zonder dagen).

Het blok `insight.valuation_basis` benoemt de waardering achter elk financieel cijfer: `figures` koppelt een cijfer aan `stored_value_rate` (gerealiseerde boekhouding, leidend voor gerealiseerde cijfers) of `inventory_average_cost` (schaduw-inkoopwaarde, alleen weergave). Verder de booleans `inventory_in_realised_sum` en `valuations_added_together` (altijd false) en `conversion_loss_counted_once` en `wear_counted_once` (true). Alleen id's en booleans.

Het bovenliggende blok `savings_definitions` toont elk besparingscijfer van de sensoren en van `finance_days` in `figures`, elk met `level` (een van `realised_cash`, `realised_incl_stored_value`, `after_wear`, ook vermeld in `levels`), `days`, `window` en `value`. Het leest de bestaande bronnen en rekent niets nieuws; zie [Economie](economics.md).

`finance_days.correction_overlay` toont de dagen die het correctie-overlay wijzigt: `overlaid_days` (gesorteerde ISO-datums), `entries` (aantal gecorrigeerde of ingetrokken velden), `reasons` (waarom het private overlay-bestand leeg is of deels is overgeslagen) en `learner_trace` (per dag de overlay-velden die de leerders zouden lezen; met `learning_skip_infeasible_plan_days` uit lezen ze nog de ruwe rijen, met aan lezen ze het overlay). `six_figures`, `return_levels` en de prestatievensters lezen elke dag via het overlay; een ingetrokken waarde telt nooit mee en de ruwe rijen blijven ongewijzigd. Alleen registratie en diagnostiek: niets stuurt de batterij.

Het bovenliggende blok `savings_reconciliation` maakt een verschil tussen de sensor `savings_vs_self_consumption` en `finance_days.return_levels.*.realised_saving_eur` per datum meetbaar. `rows` heeft een regel per datum die in beide bronnen staat: `ledger_saving_eur` (`total_eur` minus `self_consumption_total_eur` van de afgesloten grootboekdag), `evaluation_saving_eur` (`plain_self_consumption_cost_eur` minus `actual_net_cost_eur`), `difference_eur` en een `reason` als een cijfer ontbreekt (het cijfer is dan `null`, nooit 0). Elke regel bevat ook de opgeslagen termcijfers van beide dagen, elk `null` (nooit 0) als het ontbreekt: `ledger_stored_value_rate_eur_kwh`, `ledger_soc_start_kwh`, `ledger_soc_end_kwh`, `ledger_soc_adjust_eur`, `evaluation_stored_value_rate_eur_kwh`, `evaluation_soc_start_kwh`, `evaluation_soc_end_kwh`, `evaluation_stored_value_eur`, `load_basis_offset_eur` en `day_path_gap_eur`, plus `stored_value_rate_diff_eur_kwh` en `soc_end_diff_kwh` (ledger min evaluatie, `null` als een kant ontbreekt). Elke regel heeft ook `terms` (`ledger_soc_adjust_eur`, `load_basis_offset_eur` en `baseline_soc_value_eur`, het grootboek-`self_consumption_total_eur` min `self_consumption_realized_eur`), `explained_eur` (de opgeslagen-termensom van alle drie, `null` als er een ontbreekt, nooit 0) en `unexplained_eur` (`difference_eur` min `explained_eur`, `null` als er een ontbreekt); de totalen `common_total_explained_eur` en `common_total_unexplained_eur` tellen alleen dagen waar alle drie de termen bestaan. `baseline_soc_value_eur` is een hypothese voor een deel van de rest, nog te bevestigen op live data; het wordt niet als oorzaak gesteld. Ze noemen geen oorzaak. Elke regel heeft ook `components` (`ledger` en `evaluation`, de opgeslagen kasvelden van beide dagen zoals opgeslagen, `null` en genoemd in `components.missing` met reden `not_stored` als ze ontbreken; `components.diff` met `wear_eur`, `stored_value_vs_soc_adjust_eur` en `baseline_total_vs_plain_cost_eur`, ledger min evaluatie, `null` als een kant ontbreekt). `only_in_ledger` en `only_in_evaluation` noemen datums die in één bron staan. `common_days`, `common_total_ledger_eur`, `common_total_evaluation_eur` en `common_total_difference_eur` tellen alleen datums waar beide besparingen bestaan. `ledger_headline` en `evaluation_headline` bevatten het cijfer dat elk pad nu meldt (`value_eur`, `days`, `window`; de evaluatie is `last_7_days`). De sensor `savings_vs_self_consumption` zelf gebruikt de gedeelde besparingsfunctie over de afgesloten grootboekdagen (attributen `days_used`, `date_from`, `date_to`, `excluded_count`, `dates`, `excluded_dates`, `window`), dus gelijk aan `ledger_headline`, ook gepubliceerd als attribuut `ledger_basis_saving_eur`. `headline_gap_split` verdeelt het verschil tussen de twee headlines in `common_days_difference_eur` (nogmaals `common_total_difference_eur`), `ledger_only_eur` (grootboekbesparing over `only_in_ledger`) en `evaluation_only_eur` (evaluatiebesparing over `only_in_evaluation`), naast `headline_gap_eur` (`ledger_headline.value_eur` min `evaluation_headline.value_eur`) en `headline_gap_residual_eur` = `headline_gap_eur` - `common_days_difference_eur` - `ledger_only_eur` + `evaluation_only_eur`. Een deel is `null` (nooit 0) als een datum in zijn set een cijfer mist, met de datums in `reason`; de rest is `null` tenzij het verschil en alle drie de delen getallen zijn, en is niet nul als een headline andere dagen dekt dan de rijen. `windows.ledger`, `windows.last_7_days` en `windows.month` bevatten elk `window` en `dates` (gesorteerde ISO-datums; `[]` als niets telt): grootboekdatums met een opgeslagen `self_consumption_total_eur`, en financedatums binnen de venstergrenzen, dus de 7-dagenlijst kan andere-regimedagen bevatten die de headline uitsluit. Deze sleutels zijn een leesinstrument en noemen geen oorzaak. Het trekt alleen opgeslagen cijfers van elkaar af en faalt nooit. Elke rij heeft ook een informatief `bridge`-blok, alleen uit opgeslagen cijfers, in deze volgorde: `cash_minus_wear_plus_stored_eur` = `cash_saving_eur - wear_eur + stored_value_eur` (evaluatiedag), daarna `cash_to_ledger_remainder_eur` = `ledger_saving_eur` min dat cijfer (negatief: de grootboekbesparing ligt onder het cijfer van de evaluatiekant), daarna `ledger_to_evaluation_difference_eur` (= `difference_eur`, grootboek min evaluatie) met de `unexplained_eur` die na de bestaande termen overblijft. `bridge.inputs` toont ook de eigen `wear_eur` en `soc_adjust_eur` van de grootboekdag, alleen ter lezing; ze tellen niet mee in de rest. Een ontbrekende invoer geeft `None` (nooit 0) en `bridge.reasons` noemt die. `common_total_cash_to_ledger_remainder_eur` telt alleen dagen met alle bridge-invoer op. Het blok is een leesinstrument: de baseline-SoC-term blijft een hypothese en er wordt geen oorzaak genoemd. Een item `ledger_rows` vergelijkt het netto grootboektotaal met de som van de afgesloten financiële dagrijen: `status` is `ok` of `mismatch` (verschil boven EUR 0,01, of een grootboekdag zonder rij, genoemd in `missing_rows_for_days`), met `difference_eur`. Een grootboekdag zonder afgesloten rij wordt uit het grootboek aangevuld met `data_source: ledger_backfill`, vermeld in `backfilled_days`; het is geen gemeten dag.

Het blok `savings_reconciliation` bevat ook een dagelijkse runtimecontrole: één keer per dag na de verzegelronde vergelijkt de coordinator het cijfer van de sensor `savings_vs_self_consumption` met de som van de besparing uit de financiële dagrijen (`plain_self_consumption_cost_eur` min `actual_net_cost_eur`) over precies de dagen die de sensor optelt. `status` is `ok` (verschil binnen EUR 0,01 over de dagenset), `mismatch` (daarboven) of `unavailable` (geen sensorwaarde, geen dag, of een dag zonder rijcijfer). `runtime` bevat `sensor_eur`, `rows_eur`, `difference_eur`, `dates`, `days`, `tolerance_eur`, `reason`, `checked_on`, `excluded_dates` en `excluded_count`; tot de eerste controle is het `null`. Dagen zonder bruikbaar rijcijfer blijven buiten de vergelijking: het blok herhaalt ze als `excluded_dates` (ISO-data, oplopend, zonder limiet) en `excluded_count` (`[]` / 0 zonder controle of zonder uitgesloten dagen). `status_reason` geeft de reden: de `reason` van het runtimeresultaat, anders `runtime_check_not_run` (nog geen controle opgeslagen), `no_finance_day_rows` (de dagrijen waren niet beschikbaar) of `check_failed:<ExceptionType>` (de controle gaf een fout; alleen de typenaam); `null` bij `status` `ok`. Het resultaat wordt één keer per dag ververst, dus een later op dezelfde dag verzegelde dag verschijnt pas bij de volgende controle in de cijfers. Alleen weergave; geen regelpad leest het.

`finance_days.baseline_meter_basis_by_day` koppelt elke verzegelde dag aan de meterbasis van de baseline zonder batterij: `p1` (de P1-meter) voor dagen die na de wijziging zijn verzegeld, `null` voor eerdere dagen.

`finance_days.import_energy_check` is een meting en noemt geen oorzaak. Per laatste 7 afgesloten dagen staan er `row_import_kwh` (de `import_kwh` van de financiele dagrij), `p1_counter_delta_kwh` (de P1-importteller, uurstatistieken), `difference_kwh` (rij min teller), `ev_kwh` (de EV-energie van de rij, alleen als getal), de kwartiertellingen `quarters_total`, `quarters_sampled` en `quarters_below_coverage` (kwartieren zonder P1-integraal) en `largest_gap_quarter_index` (alleen de positie van het kwartier waar P1-integraal en steekproefgemiddelde het meest verschillen, met `largest_gap_quarter_kwh`). Een ontbrekende waarde is `null` met een reden (`p1_counter_reason`, `row_import_reason`, `difference_reason`, `quarters_reason`), nooit 0. Elke dag heeft ook `independent_check` (`true` alleen als minstens één kwartier metingen had en minstens één kwartier een P1-integraal heeft, dus het verschil een controle is; anders `false`, omdat de rij-import dan van de P1-teller is afgeleid), `independent_check_reason` (`no_quarter_history`, `no_sampled_quarters`, `no_p1_integral`, of `null` bij onafhankelijk) en `difference_minus_ev_kwh` (`difference_kwh` min `ev_kwh`, `null` als er een ontbreekt, nooit 0). De EV-waarde staat alleen als getal naast het verschil: geen van deze sleutels noemt of suggereert een oorzaak. De exportkant komt uit dezelfde tellerlezing: `p1_export_delta_kwh` (de P1-exportteller), `row_export_kwh` (de `export_kwh` van de financiele dagrij) en `export_difference_kwh` (rij min teller), met `export_reason` als er een ontbreekt (`no_row_value`, `no_sensor`, `statistics_gap`, `counter_reset`, `no_counter` of `counter_read_failed`), `null` en nooit 0. Alleen registratie (shadow). Er staan geen entiteit-id's of adressen in.

`finance_days.quarter_history_vs_day_row` (alleen registratie, niets opgeslagen verandert) zet twee exportcijfers van een afgesloten dag naast elkaar, per dag van de laatste 7: `row_export_kwh` (de `export_kwh` van de financerij; de leidende dagexport, daarmee wordt de dag afgesloten) en `quarter_export_kwh` (de som over de `quarter_history`-kwartieren van het negatieve deel van `grid_net_kwh`). `quarters_covered` is het aantal kwartieren met een `grid_net_kwh`, `basis` noemt hun bron (`p1_integral`, `sample_mean` of `p1_integral+sample_mean`) en `difference_kwh` is rij min kwartieren. Ze verschillen doordat een kwartier met zowel import als export tot één getal wegsaldeert, doordat kwartieren zonder netcijfer niets bijdragen en doordat een `sample_mean`-kwartier een benaderend gemiddelde van momentmetingen is. Met P1-integralen ligt de kwartiersom dus op of onder de rij-export. Een ontbrekende waarde is `null` met een reden (`quarters_reason`, `row_export_reason`), nooit 0.

Elke financiele dagrij bewaart ook de P1-tellerdeltas, eenmalig gelezen bij het afsluiten, als registratiekolommen `p1_import_delta_kwh` en `p1_export_delta_kwh` (rijschema 3; een eerder afgesloten rij heeft `null`, er wordt niets aangevuld). De lezing loopt via de recorder-executor. Een teller die niet te lezen was is `null` met een reden in de `reasons` van de rij (`no_sensor`, `statistics_gap`, `counter_reset`, `no_counter` of `counter_read_failed`), nooit 0. De kolommen zitten in geen enkele som, kost, besparing of plan.

**EV-laden zit in de EMS-dagimport.** De `import_kwh` van de rij is de som van de gemeten netimport van de kwartieren (de netmeter, waarachter de EV-lader hangt); de EV-energie wordt er niet af getrokken. `ev_kwh` is een apart, informatief getal en een deel van de import, geen toevoeging. Een verschil tussen `row_import_kwh` en de P1-teller op een EV-dag komt dus niet doordat EV-laden uit de rij zou ontbreken. Test: `test_ev_energy_is_inside_the_ems_day_import`.

Een afgesloten dag met een gat in de kwartieren heeft `import_kwh` `null` (reden `no_input`); de eenmalige statistiekherstelstap vult die uit de uurstatistieken, of vervangt `no_input` door de statistiekreden (bijvoorbeeld `statistics_gap`) als ook de statistieken een gat hebben, en markeert de rij als hersteld. Een rij die al hersteld was voordat deze reden bestond (marker gezet, `no_input` nog op de flow) wordt nog één keer opgepakt: de herstelstap schrijft dan alleen de reden (de statistiekreden, of `cause_unknown` als de statistieken er geen noemen), nooit een waarde.


`finance_days.month_figures` toont de twee maandcijfers naast elkaar voor de lopende maand: `insight_net_month_eur` (het netto rendement van de lopende maand uit de insight-snapshot, met `insight_days_covered`, de dagen met stromen) en `aggregate_net_result_eur` (de som van `net_result_eur` van de opgeslagen dagrijen, met `aggregate_days_with_value` van `aggregate_days_total` dagen), plus `difference_eur` (aggregaat min insight). `field_days` geeft het aantal dagen dat meetelde voor `actual`, `without_battery` en `net_result`, zodat een gemengde dagenset zichtbaar is. `definitions` bevat per cijfer een vaste zin. De twee cijfers hebben een andere definitie en dagenset: vergelijk ze niet zonder de dagenset. Een ontbrekende kant is `null` met een reden (`insight_reason`, `aggregate_reason`, `difference_reason`), nooit 0. Als beide cijfers er zijn en verschillen, is `difference_reason` ook gevuld: bij een verschil in aantal dagen staan beide aantallen erin (`insight_days_covered` en `aggregate_days_with_value`), bij onbekende dagaantallen staat dat de dagensets niet vergelijkbaar zijn, en bij gelijke dagensets staat er "stored-value revaluation and gap correction (not split further)" (herwaardering van opgeslagen waarde en gapcorrectie, niet verder gesplitst); er wordt geen verdeling berekend. Bij een exact nulverschil blijft hij `null`. `ledger_days_without_row` toont de dagen van de maand die het netto-rendementsgrootboek wel heeft maar waarvoor geen dagrij bestaat, elk als `{date, net_result_eur}` (het dagrootboektotaal); een lege lijst betekent dat elke grootboekdag een rij heeft, en `difference_reason` noemt die dagen dan met hun bedragen. De grootboek-aanvulling schrijft zo'n dag normaal als rij met `data_source = ledger_backfill` en `reasons.row = ledger_backfill` (alleen grootboekwaarden, een bestaande verzegelde rij wordt nooit overschreven); een dag die hier staat is er een die de aanvulling (nog) niet heeft geschreven. Alleen-lezen: er verandert geen waarde. `finance_days.cash_saving_reproduction` herbouwt het opgeslagen `cash_saving_eur` van elk van de laatste 7 gesloten dagen uit de kwartiergeschiedenis en de gedocumenteerde brug (`cost_without_battery_eur` min de gerealiseerde cashkosten uit de kwartieren plus `load_basis_offset_eur`) en toont `reproduced_cash_saving_eur`, `stored_cash_saving_eur`, `difference_eur` (opgeslagen min herbouwd), de invoer, `quarters_used` van `quarters_expected` en de `ev_kwh` van de dag alleen als informatief veld. Een ontbrekend kwartiercijfer, ontbrekende prijs of opgeslagen invoer geeft `null` met een `reason`, nooit 0. Het kwartiernetto saldeert gelijktijdige import en export en kan een steekproefgemiddelde zijn, dus een verschil wordt gemeld, niet verklaard. Om te tonen welke term een verschil draagt heeft elke dag ook `quarters_by_net_source` (`p1_integral`, `sample_mean`, `unknown`: gebruikte kwartieren en hun kosten) en `price_estimated_quarters` (beide `null` op een dag zonder strikt cijfer); `gap_quarters` en `netting_quarters` zijn altijd `null` met een `*_reason`, omdat de kwartierrijen geen gat-markering en geen import/export-splitsing hebben. Ontbreekt bij kwartieren een netto of prijs, dan blijft het strikte cijfer `null`, maar `quarters_missing_net`, `quarters_missing_price`, `partial_quarter_cash_cost_eur` en `partial_quarters_used` tonen de deelsom over de bruikbare kwartieren; die vult nooit `reproduced_cash_saving_eur` of `difference_eur`. Alleen-lezen.

`finance_days.planned_cost_by_day` toont per verzegelde dag `planned_net_cost_eur`, `planned_cost_reason` (`null` als de dag een waarde heeft, anders de opgeslagen reden, bijvoorbeeld `regret_not_stored`, `no_issued_plan` of de naam van een uitzonderingstype zoals `RuntimeError`; `unrecorded` als de rij geen reden heeft) en `issued_plan` (`state`: `present`, `no_quarters`, `no_plans_section`, `no_evidence_day` of `evidence_store_unavailable`, het aantal `quarters` met een geplande accuwaarde, `quarters_expected` (de kwartieren van de lokale dag: 96, 92 of 100 op een klokwisseldag) en `quarters_missing` (verwacht min aanwezig, nooit onder 0; beide `null` zodra `quarters` `null` is)). Elke dag heeft ook `issued_filled_quarters` en `issued_coverage` (uit de opgeslagen regret; `null` tenzij de optie `regret_gap_tolerant_issued` aan stond bij het afsluiten van de dag). Met die alleen-rapportage-optie aan (standaard uit) krijgt een dag met genoeg opgeslagen kwartieren (`regret_issued_min_coverage`, standaard 0,8, bereik 0,5-1,0; ontbrekende kwartieren tellen als 0 kWh) een berekende split en geplande kosten; onder het minimum is de reden `issued_coverage_below_min`. Elke dag heeft ook `missing_input` (`null` bij een dag met een waarde; anders `regret_record_absent`, `issued_step_failed`, `split_not_computed`, `window_mismatch`, `row_not_completed` of `unknown`, alleen benoemd op basis van wat is opgeslagen: een regret waarvan de issued-stap een waarde heeft maar een rij die leeg bleef geeft `row_not_completed`; `unknown` alleen als het lezen van de opslag faalt of geen regel past), `issued_failure_reason` (de opgeslagen foutreden van de issued-stap, anders `null`) en, als de herstelpas er een bewaarde, `previous_reason`. Met `regret_gap_tolerant_issued` aan herhaalt elke start de dagafsluiting van de laatste 7 verzegelde dagen met reden `no_input`, `no_issued_plan` of `issued_coverage_below_min`, een dag tegelijk op de achtergrond (dat slaat ook prijsdekking, evaluatie, attributie, bevindingen en beslisrij van die dag opnieuw op, elk ter plekke vervangen); een berekende waarde wordt opgeslagen (nooit 0) en de eerste reden blijft in `reasons.planned_net_cost_eur_previous` van de rij. Met de optie uit draait er niets. `finance_days.planned_cost_reason_counts` telt de dagen per reden (`has_value` voor dagen met een waarde). De diagnose wijzigt geen opgeslagen waarde.

`finance_days.recurring_faults` markeert uitvoeringsfouten die terugkomen:

| Veld | Betekenis |
| --- | --- |
| `window_days` | Lengte van het kalendervenster (7). |
| `min_days` | Aantal dagen dat een oorzaak gezien moet zijn om gemarkeerd te worden (2). |
| `days_in_window` | Afgesloten dagen in het venster. |
| `days_unknown` | Dagen met onbekende oorzaken (geen oorzaken opgeslagen, met een reden); ze tellen als onbekend, nooit als 0. |
| `causes` | Eén item per geziene oorzaak, met `cause`, `days_with_cause`, `total_eur`, `mean_eur_per_day`, `annualised_eur` en `flagged`. |
| `reason` | Waarom er geen oorzaken zijn, of `null`. |

`annualised_eur` is het gemiddelde in EUR per dag met de oorzaak maal 365: een extrapolatie van het venster, geen gemeten jaarcijfer. Een oorzaak is `flagged` als hij op minstens 2 dagen is gezien; voor de markering geldt geen EUR-drempel.

De oorzaak `unclassified` is een niet-toegewezen restant, geen vastgestelde fout: per dag is het `missed_execution_eur` min de som van de opgeslagen foutoorzaken van die dag, alleen geteld als het boven 0 ligt en alleen als `missed_execution_eur` van die dag bekend is. Het wordt vermeld, gemarkeerd en geannualiseerd zoals de andere oorzaken en kan ook voorkomen in de waarde `recurring_cause` van `performance_windows`. `reason` is `null` zodra `causes` niet leeg is. De `unclassified`-vermelding bevat ook `reason_codes`, een dict van code naar aantal dagen (alleen aantallen boven 0, samen gelijk aan `days_with_cause`) die zegt waarom elke dag niet is ingedeeld: `fault_causes_unavailable` (geen opgeslagen foutoorzaken en wel een vastgelegde reden daarvoor), `no_cause_recorded` (geen opgeslagen foutoorzaken en geen reden), `partly_attributed` (opgeslagen foutoorzaken die minder verklaren dan `missed_execution_eur`) of `charge_while_plan_hold` (vervangt `no_cause_recorded` en `partly_attributed` als het opgeslagen bewijs van die dag minstens één kwartier toont waarvan de laatste planactie `hold` was en waarin de batterij aantoonbaar laadde, minstens 0,25 kWh; het betekent die overeenkomst, geen bewezen oorzaak, want de lading kan een native of handmatige actie zijn; dagen zonder opgeslagen bewijs houden hun code en `fault_causes_unavailable` houdt voorrang). De vermelding `unclassified` heeft ook `gap_code_counts` als de opgeslagen uitvoeringssectie van haar restdagen gapcodes per kwartier bevat: een map van code (`hold_leak`, `discharged_instead`, `not_commanded`, `not_executed`) naar het aantal kwartieren, opgeteld over die dagen; het telt kwartieren, geen EUR, en verklaart het EUR-restant niet; het ontbreekt als geen dag opgeslagen codes heeft of het bewijs is opgeruimd. De vermeldingen van de bekende oorzaken hebben geen `reason_codes` of `gap_code_counts`. Alleen meting: er wordt niets door opgeslagen of gepland.

Het blok `regret_attribution` toont waar de dagelijkse regret-euro's naartoe gingen, voor de laatste 7 afgesloten dagen. `days` heeft één item per dag met `date`, `regret_eur`, `forecast_load_eur`, `forecast_pv_eur`, `price_eur`, `non_executable_eur`, `execution_eur`, `model_eur`, `unknown_eur`, `unknown_share`, `status` (`computed` of `unavailable`) en `reason`. Een categorie die niet berekend is (bijvoorbeeld `non_executable` zonder signaal) en elk cijfer van een onbeschikbare dag is `null`, nooit 0. `unknown_share` is `unknown_eur` gedeeld door `regret_eur`. Zonder evidence-store of zonder data is `days` leeg en zegt `regret_attribution.reason` waarom.

`finance_days.recurring_faults.fix_register` en `finance_days.recurring_faults.unmapped_gaps` koppelen een fix aan een foutoorzaak (alleen signaal). `fix_register` heeft één item per met de hand bijgehouden registeritem (`fix_id`, `version`, `cause`, `start_day`); het register is standaard leeg, dus de lijst is standaard leeg. Elk item toont `before` en `after` (`days_with_cause` van `days_known` in de 14 dagen voor en vanaf de startdag), een `verdict` (`reduced`, `unchanged`, `increased`, of `insufficient_days` als een kant minder dan 7 bekende dagen heeft) en `return`: `true` als dezelfde oorzaak op minstens 2 van de eerste 7 dagen na de fix voorkomt (`null` zonder verdict). Een dag heeft de oorzaak als een opgeslagen foutoorzaak boven 0 ligt of een gekoppelde dispatch-gap is vastgelegd (`charge_not_started`, `start_refused`, `export_not_armed`, `quarter_not_opened` horen bij `not_commanded`; `early_stop` bij `not_executed`). Elke andere gap-soort wordt geteld in `unmapped_gaps` en wordt nooit een oorzaak. Bestaande sleutels blijven ongewijzigd; hier wordt niets op gepland.

Het blok `pv.pv_site_shadow` (alleen schaduw: het voedt geen plan, besluit of omvormerschrijfactie en verandert de live PV-reeks nooit) toont de prognose per Solcast-site voor vandaag. `site_split_per_roof` is `yes` als minstens twee sites met bekende azimut minstens 60 graden uit elkaar liggen (cirkelverschil), `no` als alle bekende azimuts binnen 60 graden liggen en `unknown` als er minder dan twee azimuts bekend zijn. `sites` heeft per site een item met `site_id`, `azimuth`, `tilt`, `capacity_kw` en `day_parts` (`morning`, `midday`, `afternoon`, elk met `kwh` en `share`, het aandeel van de site in dat dagdeel over alle sites; `share` is `null` als het dagdeeltotaal 0 is). `status` is `ok`, of `unavailable` met een `reden` in `reason` als een uitlezing per site mislukte of er geen sites bekend zijn (het blok geeft nooit een fout). `note` herhaalt dat het alleen schaduw is. Er wordt geen correctie per site geleerd: alleen de werkelijkheid van alle sites samen bestaat.

Het blok `pv.pv_cloud_shadow` (alleen schaduw: het voedt geen plan, besluit of omvormerschrijfactie, voegt geen optie, entiteit of opgeslagen data toe en verandert de live PV-reeks en de `ArrayCorrection`-status nooit) leert een begrensde verhouding werkelijk/prognose per dagklasse (`clear` of `cloudy`, met dezelfde classificatie als het offline foutenrapport) en dagdeel (`morning`, `midday`, `afternoon`), met dezelfde grenzen 0,5-1,5 en alfa als de live correctie. Het wordt op aanvraag opnieuw opgebouwd uit de opgeslagen PV-snapshots en uitkomsten; dagen van klasse `unknown` werken een verhouding nooit bij. `classes` bevat per klasse en dagdeel `status`, `days` en `ratio`; een cel met minder dan 5 dagen meldt `status: insufficient_days` en geen `ratio`. `yesterday` toont per dagdeel `live_kwh` (de opgeslagen uitgegeven reeks, vóór de live correcties), `actual_kwh`, `live_error_kwh` en, als de cel genoeg dagen heeft (alleen geleerd van eerdere dagen), `ratio`, `would_be_kwh` en `would_be_error_kwh`. `yesterday` is `null` als de laatste gesloten dag ouder is. `status` is `ok` of `unavailable` (met `reason`; het blok geeft nooit een fout).

De opgeslagen plan-invoerrecords (evidence-store-sectie `plan_inputs`, schema `v` 2; geen onderdeel van de diagnostics-payload) bevatten per planrun `v`, `t`, `trigger`, `start` (UTC-start van stap 0, het huidige kwartier), `columns`, `steps`, `step_h`, `soc0_kwh`, `wear_eur_per_dc_kwh`, `hurdle_eur_kwh`, `hold_threshold_eur_kwh`, `min_charge_net_benefit_eur`, `export_margin_eur_kwh`, `temperature_reason`, `temperature_source` en `rows`. Elke rij heeft 10 kolommen in de volgorde van `columns`: `load`, `pv`, `import`, `export`, `charge`, `discharge`, `soc` (de eerste 7 zijn de v1-indeling), daarna `market_price` (gepubliceerde marktprijs van dat kwartier; `null` als onbekend), `price_estimated` (1 als de prijs een lokale voorspelling is, 0 als hij gepubliceerd is, `null` als onbekend) en `temperature_c` (voorspelde buitentemperatuur; `null` als niet beschikbaar, met `temperature_reason` `no_weather`, `no_selection` of `length_mismatch`). Een v1-record heeft rijen van 7 kolommen en geen `start`; lezers behandelen de drie nieuwe kolommen daar als onbekend. Onbekende of niet-eindige getallen zijn `null`, nooit 0.


De `quarter_history`-rij van de evidence-store (één per afgesloten kwartier) bevat ook de velden voor negatieve prijzen, altijd aanwezig en `null` als onbekend: `export_price_eur_kwh` en `market_price_eur_kwh` (uit de geprijsde kwartieren, opgezocht op kwartierstart), `grid_net_kwh` (de P1-kwartierintegraal, import min export kWh, bij voldoende P1-dekking, anders `measured_grid_kw * 0.25`), `grid_net_source` (`p1_integral` of `sample_mean`), `grid_net_sample_mean_kwh` (altijd het oude gelijkgewogen gemiddelde van momentmetingen, `measured_grid_kw * 0.25`) en `grid_net_samples` (het aantal metingen); het negatieve-prijzenrapport leest `grid_net_sample_mean_kwh`, niet de P1-integraal. Alleen diagnose (shadow). Import is positief, export negatief. Een `no_plan`-rij (een kwartier met metingen maar zonder plan) draagt bij geaccepteerde P1-dekking ook `grid_net_kwh` met `grid_net_source` `p1_integral`, anders blijven beide `null` (nooit 0, en geen meetgemiddelde zonder trace); `no_trace`-rijen houden `null`. De importcontrole (`finance_days.import_energy_check`) leest de opgeslagen kwartieren als lijst of als dict. `price_estimated` (1 lokale voorspelling, 0 gepubliceerd; uit het plan-invoerrecord dat het kwartier dekte) en `price_estimated_reason` (`no_plan_input_record`, `plan_input_v1` of `no_flag` als de vlag onbekend is; een `null` geldt nooit als gepubliceerd). Rijen van vóór deze wijziging missen de sleutels en gelden als onbekend. De rij bevat ook drie extra sleutels, alleen voor diagnose: `dispatch_path` (`quarter` als het kwartierpad besliste, `fallback` als het fallback-pad op runniveau draaide), `dispatch_fallback_reason` (`no_quarter`, `no_progress`, `no_live_kw` of `no_decision` bij de fallback, anders `null`) en `direction_gate_on_planned_export` (`true` als de richtingspoort van de fallback een kwartier met geplande export op nul zette, `false` als er een planrij is en dat niet gebeurde, `null` als onbekend). Een geweigerde of overgeslagen verversing van de open kwartierrij staat al met `refused_reason` in `open_row_refresh`. Oudere rijen missen deze sleutels en gelden als onbekend.


`quarter_history` bevat ook `field_notes` en `window_totals` (alleen diagnostiek, er verandert niets opgeslagen). `field_notes.planned_battery_kwh` zegt dat de waarde meelopend is: de eerste planrij van het plan dat op dat kwartier gold, dus niet op te tellen als één plan, en de basis is AC (de gemeten waarde is DC). `window_totals` telt de rijen met beide waarden op: `quarters`, `planned_sum_kwh`, `measured_sum_kwh`, `quarters_without_value` (rijen overgeslagen door een ontbrekende waarde) en `planned_sum_not_a_plan`, dat altijd `true` is (de geplande som telt meelopende eerste rijen op en is dus nooit een plantotaal, ongeacht de batterijcapaciteit) samen met `planned_sum_basis` `rolling_first_rows`. Vergelijk gepland en gemeten per kwartier. Leeg of zonder store geeft nulsommen.

De `quarter_history`-rij bevat ook `first_planned_action`, `plan_solve_count`, `lp_row_action` en `lp_row_kwh` (alleen diagnostiek): de actie van de eerste plansolve van het kwartier, het aantal solves dat voor het kwartier is vastgelegd, en de actie en AC-batterij-energie van de laatste LP-rij die voor het kwartier is opgelost. Zolang een toegelaten doel voor het kwartier voorbereid is of loopt (uitvoeringsstatus `prepared` of `running`, intentie `grid_charge` of `net_export`, een uitvoerbare toegelaten rij die op de kwartierstart begint), zijn `planned_action` en `planned_battery_kwh` dat toegelaten doel (met teken: laden positief, export negatief) in plaats van de LP-rij die een late herplanning opnieuw heeft opgelost; de LP-rij staat dan alleen in `lp_row_action` en `lp_row_kwh`. Zonder toegelaten doel (idle, armed, stopping, of geen uitvoerbare rij voor het kwartier) blijft `planned_action` de actie van de laatste solve en zijn `lp_row_action` en `lp_row_kwh` gelijk aan diezelfde LP-rij. Een herplanning binnen het kwartier blijkt uit een andere eerste actie of een aantal boven 1. Alle vier zijn `null` als het kwartier geen planrecord heeft (ook voor de rijen zonder plan en rijen die zijn opgeslagen voordat deze velden bestonden). Omdat hold-lekbewijs, de holdcorrectie en de gepland-versus-gemeten-sommen `planned_action` en `planned_battery_kwh` lezen, volgen ze voor zo'n kwartier het toegelaten doel.

Dezelfde rij bevat ook vier velden, alleen voor diagnose, over de dispatch van het kwartier, `null` als onbekend: `grid_export_target_kwh` en `battery_kwh` (het export-doel op de meter en de batterij-energie van de geplande uitvoerbare rij), `dispatch_limit_reason` (de `DISPATCH_LIMIT_*`-waarde die het setpoint in het kwartier het laatst begrensde, `null` als er geen begrenzing was) en `dispatch_pre_clamp_kw` (het berekende setpoint vóór die begrenzing). Ze wijzigen geen setpoint en geen schrijfactie. Rijen van vóór deze wijziging missen de sleutels en gelden als onbekend.

`ems_runtime_store.forecast_archive` vat dat plan-invoerarchief samen (alleen in HA-opslag, nooit in git): `retention_days`, `max_records_per_day`, `max_bytes_per_day` (het bytebudget per dag: de oudste records van een dag vallen eerst weg, het nieuwste blijft altijd, en een enkel record boven het budget wordt geweigerd en geteld in `refused_over_budget`), `days`, `records`, `approx_bytes`, `oldest`, `newest`, `schema_counts` (records per schema `v`, bijvoorbeeld `{"1": 3, "2": 12}`; v1- en v2-records blijven beide bewaard na een herstart of upgrade), `price_estimated_quarters`, `price_published_quarters`, `price_unknown_quarters` (v1-rijen), `temperature_known_quarters` en `temperature_missing_quarters` (beide van het nieuwste record). De enige reeks is `latest_quarters`: maximaal 96 rijen `{start, price, market, estimated, temperature_c}` van het nieuwste record. Zonder evidence-store is het blok `{"reason": ...}`.

`regret_attribution.recurring` markeert categorieën die terugkomen, over de laatste 7 kalenderdagen eindigend op de nieuwste dag:

| Veld | Betekenis |
| --- | --- |
| `window_days` | Lengte van het kalendervenster (7). |
| `min_days` | Aantal dagen dat een categorie gezien moet zijn om gemarkeerd te worden (2). |
| `days_in_window` | Dagen met een opgeslagen attributie in het venster. |
| `days_unknown` | Dagen met een onbeschikbare attributie of een `unknown`-aandeel boven 50%; ze tellen als onbekend, nooit als 0. |
| `categories` | Eén item per categorie met een positief bedrag: `category`, `days_with_category`, `total_eur`, `mean_eur_per_day`, `annualised_eur` en `flagged`. |
| `reason` | Waarom er geen categorieën zijn, of `null`. |

Alleen `forecast_load`, `forecast_pv`, `price`, `non_executable` en `execution` kunnen gemarkeerd worden; `model` en `unknown` worden getoond maar nooit gemarkeerd. `annualised_eur` is een extrapolatie van het venstersgemiddelde maal 365, geen gemeten jaarcijfer.

Het blok `wear_cost` onderbouwt zijn waarde. Naast `value`, `source` (`derived`, `floor` of
`fallback`), `inputs`, `warranty_basis`, `formula` en `time_bound` bevat het:
`base_value` (de basiswaarde van de slijtage, gelijk aan `wear_basis_eur_per_dc_kwh`; `null` zonder afgeleide waarde),
`marginal_factor` (begrensde `cpy_est` over verwachte levensduurcycli / `calendar_life_years`, tussen
`marginal_wear_floor` en 1), `cpy_est` (equivalente volle cycli per jaar over het voortschrijdende
venster, gemengd met een aanname van 1 cyclus per dag zolang er minder dan 14 dagen zijn: 365 zonder
data), `days_of_data`, `evidence_breakdown` (alleen aantallen: `window_days`, `counted_days`, `below_min_step_quarters` voor dagen onder 72 gemeten stapkwartieren, `no_step_data`, `min_step_quarters`, `dropped_on_restore`; null zonder venster), `calendar_life_years` en `calendar_life_years_source`, `marginal_wear_floor`
en `marginal_wear_floor_source`, `expected_life_cycles`, `capacity_kwh` (met `capacity_source`),
`value_per_kwh_throughput` (`value` / 2), `cost_per_full_cycle` (`value` x `capacity_kwh`),
`average_eur_per_dc_kwh` (de gemiddelde slijtage voor de marginale factor), `floor_from_option` (`true` als een opgeslagen doorvoerkost boven 0 bestaat),
`floor_eur_per_ac_kwh`, `floor_eur_per_dc_kwh` en `floor_binding` (`true` als de
ondergrens de waarde is), `soh_percent` (schatting: geleerde capaciteit, een mediaan van geleerde swings, gedeeld door de nominale capaciteit; `null` zonder geleerde waarde), `wear_eur_per_dc_kwh_at_nominal_capacity` (dezelfde slijtage op nominale capaciteit, alleen weergave; `null` bij onbekende nominale capaciteit of de terugvalwaarde), `nominal_floor_binding` en `warranty_terms`. `warranty_terms` heeft
`warranty_years`, `guaranteed_throughput_cycles`, `end_of_warranty_capacity_percent`,
`residual_value_percent` en `product_family`, elk met `value`, `source` en `status`
(`confirmed` of `assumption`). Een in de opties ingesteld aantal cycli toont bron
`user option` en status `assumption`. `parameter_provenance.wear` heeft ook
`investment_basis` (`full_installation_upper_bound`): de standaardinvestering (11.000 bruto, 9.750 netto) is
alleen de thuisbatterij-installatie, zonder de hybride boiler. De labelwaarde blijft
behouden voor compatibiliteit; ze betekent niet de hele installatie.

`wear_cost` benoemt zijn eenheden: `unit` (`eur_per_kwh_discharged_dc`, de eenheid van `value`),
`eur_per_dc_kwh_discharged` (gelijk aan `value`), `eur_per_kwh_throughput` (dezelfde slijtage
per kWh doorvoer, zoals in `parameter_provenance.wear`), `eur_per_equivalent_full_cycle` (`value` x `inputs.used_capacity_kwh`: de kosten van één volle cyclus van de gebruikte capaciteit, `null` als de slijtagewaarde of de gebruikte capaciteit onbekend is; gelijk aan netto investering / garantiecycli alleen bij marginale factor 1 en restwaarde 0; alleen ter weergave; `eur_per_equivalent_full_cycle_note` vermeldt dat het uitgaat van een gelijke verdeling tussen laden en ontladen), `throughput_unit` en
`throughput_factor` (2: doorvoerwaarde = ontlaadwaarde / 2). `wear_cost.inputs` toont
`nominal_capacity_kwh` (de optie), `learned_capacity_kwh` (`null` zonder geleerde waarde),
`used_capacity_kwh` (de capaciteit die de slijtage gebruikt) en `capacity_range_frac`
(`[0.7, 1.05]`: de geleerde capaciteit geldt alleen binnen deze fractie van de nominale).
`wear_cost.trade_hurdle` heeft `effective_hurdle_eur_per_kwh`, `binding_margin` (`none`,
`wear`, `trade_gain` of `grid_charge_margin`) en `inputs` (minimale handelswinst, bruikbare
kWh, netlaadmarge, slijtage, laadrendement); de velden zijn `null` als de accuspecificatie
niet te bouwen is.

Het blok `wear_cost.time_bound` toont of de garantie tijdgebonden is. De garantie eindigt
bij de doorvoerlimiet of na de garantiejaren (10), wat eerst komt. Het blok heeft
`efc_per_year_rolling` (geannualiseerde volledige equivalente cycli: DC-doorvoer /
(2 x nominale capaciteit), over dagen met minstens 72 gemeten kwartieren), `efc_definition`,
`time_bound_efc_per_year` (de gebronde garantiecycli, 3110, over de 10 garantiejaren,
ongeveer 311; niet de optie voor verwachte levensduur), `ratio` (lopende waarde gedeeld door de
limiet), `days_of_data` en `below_time_bound`. De vlag is alleen waar bij minstens 30
getelde dagen en een lopende waarde onder de limiet; dan eindigt de tijd de garantie eerder
en kan de slijtage per kWh te hoog zijn. Onbekende waarden zijn `null`. Dit is alleen
weergave: de slijtagewaarde verandert nooit. De doorvoer komt uit SoC-stappen en is dus een
benadering.

Hetzelfde blok bevat ook `lifetime_throughput_kwh` en `lifetime_days_observed` (totalen sinds
de eerste start; dagen die uit het venster van 90 dagen vallen worden eenmalig in een
bewaarde teller opgenomen, zodat het totaal niet daalt) en de verwachte levensduur:
`expected_life_years` (het kleinste van de garantiejaren en de cycli van de verwachte
levensduur, de optie voor technische levensduur, gedeeld door de lopende cycli per jaar),
`expected_life_binding_limit` (`time` of `throughput`) en `expected_life_status` (`ok`,
`insufficient_data` onder 30 getelde dagen, of `no_limit`). De jaren zijn `null` tenzij de
status `ok` is. Dit is alleen weergave.

Het blok `wear_cost.calendar_ageing` modelleert veroudering die niet van cycli afhangt. De
sleutels zijn `expected_remaining_years` (het kleinste van de garantiejaren en de
garantiecycli gedeeld door de lopende cycli per jaar, waarbij de garantiecycli de gebronde 3110 zijn en niet de optie voor verwachte levensduur; `null` onder 30 getelde dagen),
`binding_limit` (`time` of `throughput`), `calendar_eur_per_day` (netto investering x
(1 - restwaarde) x kalenderaandeel / (garantiejaren x 365)), `calendar_share`, `source` en
`status` (`confirmed` of `aanname`; het aandeel is een aanname, dus `aanname`). Dit is alleen
weergave: de kalenderkosten komen nooit in de slijtagewaarde per kWh of in de LP.

Het blok `wear_cost.wear_derivation_chain` toont elk cijfer achter de toegepaste slijtage (EUR per
DC-kWh ontladen) met precies een bron. Elk veld is `{value, source, confirmed}`. `source` is
`option` (expliciete optiewaarde), `default` (standaardwaarde in de code), `learned` (geschat uit
metingen) of `derived` (berekend uit andere velden van het blok). `confirmed` is alleen `true`
voor `option`-waarden; `default` en `derived` zijn `confirmed: false` tenzij elke invoer bevestigd
is; `learned` is altijd `false`. Het blok is alleen weergave: het verandert de toegepaste
slijtage, het plan en de opties niet. De 17 velden:

- `battery_investment_eur`, `battery_subsidy_eur`: `option` of `default`.
- `residual_value_percent`: `option` of `default`.
- `net_investment_eur`: `derived`; vóór het restwaardeaandeel, dat binnen het gemiddelde wordt toegepast.
- `learned_capacity_kwh`: `learned`, altijd `confirmed: false` (een schatting, geen feit).
- `usable_fraction`: `derived`; gebruikte capaciteit gedeeld door geleerde capaciteit.
- `used_capacity_kwh`: `derived`; het capaciteitsvenster dat de slijtage gebruikt.
- `expected_life_cycles`: alleen `option` of `default`.
- `wear_basis`: `current`, `marginal` of `throughput_bound`; `option` of `default`.
- `average_eur_per_dc_kwh`: `derived`; netto investering x (1 - restwaarde) / (cycli x capaciteit).
- `marginal_factor`: `derived`; `null` voor de bases `marginal` en `throughput_bound`.
- `marginal_factor_binding`: `floor`, `calendar`, `cycles` of `not_applicable`
  (`not_applicable` voor de bases `marginal` en `throughput_bound`, die de kalenderfactor negeren).
- `wear_basis_eur_per_dc_kwh`: `derived`; bij basis `current` is het `average_eur_per_dc_kwh` x `marginal_factor`.
- `capacity_raise_factor`: `learned`; `null` zonder verhoging.
- `floor_eur_per_dc_kwh`: de opgeslagen doorvoerkosten-optie omgerekend naar DC (`option`; `null` zonder optie).
- `floor_binding`: `derived`; `true` als de ondergrens de toegepaste waarde is.
- `applied_eur_per_dc_kwh`: `derived`; `max(floor, wear_basis_eur_per_dc_kwh x capacity_raise_factor)`.

Het blok `wear_cost.wear_rate_audit` controleert het slijtagetarief achter de financiële cijfers.
Het heeft `applied_now` (gelijk aan `wear_cost.value`), `sealed_days` en `evaluation_days` (elk
een lijst `{date, rate}` voor maximaal de nieuwste 31 dagen; `rate` is `null` als een dag er
geen opslaat, nooit 0) en `mismatch_days` (dagen waarop beide tarieven bestaan en meer dan 1e-6
verschillen). `applied_now_mismatch_days` toont de verzegelde dagen waarvan het opgeslagen tarief meer dan
1e-6 afwijkt van `average` x `marginal_factor` uit de eigen opgeslagen `wear_inputs` van die dag, en
`applied_now_mismatch` is `true` als er zo'n dag is. Het live `applied_now` beweegt continu, dus een
verzegelde dag wordt er nooit mee vergeleken. `reference_unknown_days` toont de verzegelde dagen
zonder bruikbare opgeslagen invoer (geen `wear_inputs`, of geen numeriek gemiddelde of factor); die
tellen nooit als afwijking. `sealed_cpy_unknown_days` toont de verzegelde dagen waarvan de opgeslagen
invoer zegt dat de schatting van cycli per jaar onbekend was. Een onleesbare bron geeft een lege lijst en een `reason`.
Dit is alleen weergave.

## Wordt PV-curtailment gepland?

Het `price`-blok bevat een `curtailment`-blok naast `tariff_gate`. Het toont of het laatste
plan PV mocht afknijpen bij negatieve terugleverprijzen, en waarom. Onder `ems_lp`-sturing
staat curtailment altijd uit, wat de PV-schakelaarvlag ook zegt, met de reden
`no_executable_curtail_path`: er wordt geen PV-uit-commando geschreven, dus een gepland
curtail zou niet uitgevoerd kunnen worden. Het plan vermijdt export tegen een negatieve
prijs door de batterij te laden en belasting te verschuiven. Een PV-uit-claim die uit een
eerdere versie is overgebleven, wordt nog wel opgeheven door PV aan te zetten. Voordat het eerste plan gedraaid heeft zijn beide waarden `null`.

| Sleutel | Betekenis |
|---|---|
| `allowed` | `true` als het plan PV mag afknijpen, anders `false`. |
| `reason` | `allowed`, `pv_curtail_not_supported` (de optie staat uit) of `no_executable_curtail_path` (sturing is `ems_lp`). |

## Zou een exportlimiet hebben gegolden?

Het `price`-blok bevat een `export_limit_shadow`-blok naast `curtailment`. Het is alleen
bewijsmateriaal: er wordt niets naar de omvormer geschreven. Elk geplande kwartier kijkt het
EMS of een limiet op netexport zou hebben gegolden: de exportwaarde is negatief (inclusief
exportkosten van de leverancier), er is een PV-overschot en de batterij kan dat niet opnemen.
De tellers gelden voor de huidige dag en worden bij een dagwissel gereset; opnieuw plannen van
hetzelfde kwartier telt het niet dubbel.
Voordat het eerste plan gedraaid heeft zijn de oordeelwaarden `null` en de tellers 0.

| Sleutel | Betekenis |
|---|---|
| `would_apply` | `true` als in het huidige kwartier een limiet zou gelden, anders `false`. |
| `reason` | `negative_export_value_battery_full`, `export_value_not_negative`, `battery_can_absorb`, `no_surplus` of `unknown_input`. |
| `day` | De lokale datum (`YYYY-MM-DD`) waar de tellers bij horen. |
| `quarters` | Aantal kwartieren van die dag dat beperkt zou zijn. |
| `kwh` | Geschat PV-overschot (kWh) in die kwartieren, de export die een limiet had vermeden. |
| `eur` | Geschatte vermeden EUR: dat overschot maal de negatieve exportwaarde. |

---

## Wat is het entry-blok?

Het `entry`-blok toont de `version` en `minor_version` van de config entry en de huidige
`options` en `data`, zoals opgeslagen. Zo kan een verifier de huidige waarden zien
(bijvoorbeeld de investeringsbedragen, `max_export_kw` of de netladen-schakelaars) voordat
die een opties-stap verstuurt, en wist die geen waarde door blind te versturen.
Inloggegevens, e-mailadressen en coördinaten zijn geredigeerd: zo'n sleutel houdt zijn
naam, maar de waarde staat op `**REDACTED**`. De migratieback-up zit er nooit in.
Entiteit-id's staan er zoals ingesteld.

De optie `control_horizon_minutes` is vervallen (config entry minor-versie 2.13): niets leest
hem, de commandoduur ligt vast op 20 minuten. Een opgeslagen waarde wordt niet gewist maar
verplaatst naar `options._retired_options.control_horizon_minutes`, en staat dus in dit blok
onder die sleutel en niet meer op het hoogste niveau.

---

## Welke vloer gebruikt de reserve? (`emergency_reserve` vloervelden)

Het blok `emergency_reserve` meldt het ingestelde minimum, de eigen cutoff van de omvormer en de bepalende waarde apart. De vloer komt nooit uit de cutoff: met de reserve uit is het het handmatige minimum, nooit onder de vaste 10 % bescherming (`OWNER_PROTECTION_FLOOR_PERCENT`), en met de reserve aan precies die bescherming.

- `manual_min_soc_stored_percent`: de opgeslagen EMS-optie `battery_min_soc_percent` (het handmatige minimum). De bepalende vloer staat in het plan-blok als `resolved_floor_percent`.
- `inverter_cutoff_percent`: blijft bestaan voor compatibiliteit; het percentage dat is teruggelezen uit de ontlaadcutoff-number of -sensor van de omvormer, of null als dat niet te lezen is. Met de beheerde back-upreserve is dit de door de EMS zelf geschreven back-upreserve, niet de fysieke ontlaadcutoff van de eigenaar. Gebruik `backup_reserve_readback_percent`.
- `backup_reserve_readback_percent`: dezelfde waarde als `inverter_cutoff_percent` (één uitlezing voedt beide), onder de naam die past: de terugmelding van de back-upreserve. De fysieke batterijbeveiliging van 10 % van de eigenaar is een andere instelling, staat hier niet en wordt nooit door de EMS gewijzigd.
- `inverter_cutoff_entity_class`: `number`, `sensor` of null. Nooit een entiteit-id.
- `binding`: welke waarde `protection_floor_percent` bepaalt: `configured_min` of `hard_minimum`.
- `floor_source`: `configured_minimum` als de optie bepaalt; `hard_minimum` als de vaste bescherming bepaalt; `default` als de cutoff niet te lezen was. `inverter_register` wordt niet meer gemeld: de cutoff staat alleen in `inverter_cutoff_percent` en is nooit een vloer (met de beheerde back-upreserve is het de eigen schrijfactie van de EMS).
- `floor_confirmed`: true als de cutoff leesbaar was.

Met c het ingestelde minimum en H de vaste 10 % bescherming (de cutoff is geen invoer):

| Reserve | Cutoff | Binding | `floor_source` | Bevestigd | Percentage |
|---|---|---|---|---|---|
| uit | onleesbaar | `configured_min` | `default` | false | max(c, H) |
| uit | leesbaar, H boven c | `hard_minimum` | `hard_minimum` | true | H |
| uit | leesbaar, H hoogstens c | `configured_min` | `configured_minimum` | true | c |
| aan | onleesbaar | `hard_minimum` | `default` | false | H |
| aan | leesbaar | `hard_minimum` | `hard_minimum` | true | H |

Met de reserve aan voedt het ingestelde minimum de vloer niet, dus `configured_min` kan alleen bepalen met de reserve uit. Verhoogd of niet verhoogd geeft dezelfde binding en bron.

## Welke beslissing is uitgevoerd? (blok `battery_plan`)

Het blok `battery_plan` bevat geen batterijadvies: er staan geen actie, gevraagd vermogen
of gepubliceerd vermogen in. `quarter_decision` is de enige beslissing van het huidige
kwartier, en `executed_decision_key` (`quarter_decision`) noemt die diagnostiek-sleutel.
Het blok houdt de reserve, het model, de toestand, de prognose en de bruikbare energie
onder `published`. De beslissingsweergave (`quarter_decision`, en het attribuut `decision`
van de sensoren voor gepland vermogen en beslissingsuitleg) bevat ook `effective_hold`:
`hold_by_reserve` als `hold_reason` gelijk is aan `hold_not_executable` en de verse
terugleeswaarde van de back-upreserve (procent) op of boven de SoC van de batterij (procent)
ligt, anders `null`. Het is alleen een label voor wat de reserve al doet; `action` blijft
ongewijzigd en er wordt niets geschreven. `effective_hold` is in plaats daarvan `charge_tail_running` ("laden loopt uit") als `hold_reason` gelijk is aan `hold_not_executable` en de batterij nog laadt (minstens 0,1 kW): de vorige laadopdracht is nog niet verlopen (dodemanstimer). Dit gaat voor `hold_by_reserve`, is alleen ter weergave en wijzigt geen actie, aansturing of stop. In het `hold_by_reserve`-geval bevat de weergave ook `display_action` (`hold`) en `display_reason` (`hold_by_reserve`), alleen ter weergave; ze ontbreken anders, en `action` en `reason` blijven de waarden van de bevroren beslissing. Het attribuut `reserve_pct` van de LP-plansensor toont de ondergrens die plan en schrijver gebruiken
(`write_floor_percent`), niet het beleidsdoel.

`quarter_plan_mismatch` staat naast `quarter_decision` en markeert een verschil voor het
lopende kwartier: `mismatch` is `true` als de gepubliceerde planrij met dezelfde `start`
actie `export` of `discharge` heeft terwijl de bevroren beslissing `self_consume` of `hold`
is. Het blok bevat `plan_action`, `decision_action` en een `reason`: `decision_refusal` (de
beslissing heeft een weigering), `decision_hold` (er is een `hold_reason`), `unknown` (elk
ander verschil) of `no_plan_row` (geen planrij past bij de start van de beslissing, of het
publicatielogboek ontbreekt). Het is alleen-lezen; er wordt niets anders uitgevoerd of geschreven.

## Is de ondergrensvasthouding actief? (guardblok `backup_reserve`)

Er is één guardblok, `backup_reserve`. Het noemt de actieve guard (`reserve_guard`: `inverter` of `ems_fallback`), de reden (`reserve_guard_reason`) en de teruglezing (`readback_pct`, `mismatch`). De aparte blokken `emergency_reserve.floor_hold` en `emergency_reserve.enforcement` bestaan niet meer. Is de guard `ems_fallback`, dan is de eigen 0 kW-vasthouding de guard, en drie sleutels in hetzelfde blok tonen die, zodat een ontbrekende of geblokkeerde vasthouding te onderscheiden is van een gezonde:

**Levensduurteller voor register 0x0850 (blok `backup_reserve`).** Elke geslaagde beheerde schrijfactie op het back-upreserveregister (0x0850) wordt geteld in een kleine opslag per invoer, zodat de flashslijtage te volgen is (#5656). Het blok bevat vier extra velden: `lifetime_writes_total` (geheel getal, alle geslaagde schrijfacties sinds de eerste, blijft na een herstart bewaard), `writes_per_day_30d` (getal, schrijfacties per dag over de 30 dagen tot en met vandaag: de som van de dagtellers van die 30 dagen gedeeld door 30; een dag zonder schrijfacties telt als 0 en dagen ouder dan 30 tellen niet mee) en `lifetime_warning` (boolean, `true` als `lifetime_writes_total` boven 6000 ligt of `writes_per_day_30d` boven 20; precies 6000 en precies 20 zijn geen waarschuwing). Bij het overschrijden van een grens komt één WARNING in het log (niet bij elke cyclus); er is geen Home Assistant-melding. De teller schrijft nooit naar de omvormer en een fout bij het tellen blokkeert een schrijfactie nooit. De uurlijkse controle leest `lifetime_warning`. `writes_total` is de tel van het grootboek van beheerde schrijfacties sinds de schrijver bestaat, hersteld uit een eigen opslag; `lifetime_writes_total` is de aparte flashslijtagetel sinds `lifetime_counting_since` (ISO-dag, `null` voor de eerste getelde dag). Bestond er geen levensduurdocument, dan wordt de teller eenmalig gevuld met het grootboektotaal, zodat beide na de eerste start met deze teller normaal gelijk zijn; `writes_per_day_30d` telt alleen echte dagen en verandert door het vullen niet.

- `fallback_hold_armed`: waar zolang een vasthouding is vastgelegd.
- `fallback_hold_last_write_at`: ISO-tijd waarop de actieve vasthouding voor het laatst is geschreven, of `null`.
- `fallback_hold_last_reason`: resultaat van de laatste handhavingspoging (bijvoorbeeld `written` of een blokkeerreden), of `null`.

## Wordt een hold tussen twee laadbeurten geschreven? (blok `execution.hold_between_charges`)

`execution.hold_between_charges.option` is de stand van de optie `financial_hold_between_charges` (standaard aan). `execution.hold_between_charges.slot_protection` is de stand van `financial_hold_slot_protection` (standaard aan): zolang die aan staat wordt de vastgehouden SoC niet tussen twee laadbeurten geschreven (`held_applies` blijft false en `written_floor` blijft de onthouden vloer); dezelfde sleutel staat in `current`. `execution.hold_between_charges.current` is `null` tenzij de laatste reservestap een verhoging door een latere laadbeurt heen aanhield. Anders staan naast elkaar: `remembered_floor` (het oude gedrag, het niveau dat blijft staan omdat er nog een laadbeurt volgt), `held_floor` (het nieuwe gedrag, de floor van de SoC begrensd op de werkelijke SoC), `held_applies` (waar als de optie aan staat, het holdvenster minstens twee kwartier duurt en de SoC-floor boven het onthouden niveau ligt), `written_floor` (het niveau dat naar de gewone poorten ging: budget, laatste slot en waardepoort, die het schrijven nog kunnen weigeren) en `at` (ISO-tijd van die stap). `execution.hold_between_charges.keep_adjacent_hold` is de stand van de optie `financial_keep_adjacent_hold` (standaard uit): zolang die aan staat blijft een verhoging staan door één kwartier zonder hold heen als het plan binnen het volgende kwartier weer houdt, zodat er geen `financial_end` wordt geschreven; alleen registratie, geen extra sleutel in `current`. De aparte optie `financial_cap_reserve_at_soc` (standaard aan) begrenst een financieel reserveniveau opnieuw op de live SoC van het moment van de registerwrite (geen diagnosticssleutel; ze verlaagt alleen een niveau dat boven floor(SoC) ligt).

## Kon de batterij het plan wel uitvoeren? (blok `planned_vs_feasible`)

Alleen lezen: het blok stuurt niets aan en schrijft geen register. Het vergelijkt de geplande batterij-energie van vandaag per kwartier met het vermogensplafond dat de planner op de start-SoC van dat kwartier toepast (`min(ingesteld, geleerd)`, met de laadmarge). `available` is `false` (alle tellers nul) zolang er nog geen plantrace is. `day` is de lokale dag. `quarters_observed` telt de kwartieren van vandaag; `quarters_above_ceiling` telt de kwartieren waarin het plan boven het plafond lag. `planned_kwh_above_ceiling` is het geplande totaal van die kwartieren, per richting begrensd vanuit het SoC-pad (de vensterenergie-helper; opeenvolgende kwartieren in dezelfde richting vormen een segment dat vanaf zijn start-SoC wordt begrensd) en `planned_kwh_above_ceiling_raw` is de gewone som; `ceiling_kwh_of_those` en `excess_kwh` zijn de totalen per kwartier van die kwartieren, `measured_kwh` is de gemeten batterij-energie van alle gevolgde kwartieren en `hold_leak_kwh` is het lek in hold-kwartieren (zelfde regel als `plan_execution`, met batterij-energie boven de limiet uitgesloten op de geïntegreerde basis) en `hold_leak_kwh_excluded` is die uitgesloten energie boven de limiet. `quarters` toont per zo'n kwartier `slot_start`, `direction`, `planned_kwh`, `ceiling_kwh`, `excess_kwh` en `measured_kwh`.

`quarters_above_ceiling` telt de rijen boven het plafond van twee verzamelingen: de gesloten kwartieren van vandaag en de rijen van het nu gepubliceerde plan (gelezen op de verwachte start-SoC van elke rij uit het eigen SoC-verloop van het plan). `published_rows_checked` is het aantal gepubliceerde rijen van vandaag dat is getoetst en nog geen gesloten kwartier is. Met de optie `planner_cap_rows_on_achievable_power` aan heeft het gepubliceerde plan geen rij boven zijn band, dus de gepubliceerde rijen tellen 0.

Het blok `achievable_power` toont de ruwe geleerde laadtabel. De LP krijgt een voorzichtige versie: niet-stijgend gemaakt van laag naar hoog SoC (een band komt nooit boven een geleerde waarde bij lager SoC), begrensd op de scalaire laadlimiet, en een enkele rij die op 0 % begint wordt tot de volgende band verlengd zodat ze actief blijft. Een hogere geleerde limiet bij hoog SoC gebruikt de planner dus niet.

`hold_skips` geeft de overgeslagen holds van de dag door uit het blok `backup_reserve`: `total` en `by_reason` (tellingen per aanwezige reden, bijvoorbeeld `hold_budget_spent`, `hold_last_slot_reserved`, `hold_below_min_benefit`, `hold_too_short`, `hold_benefit_unknown`; volledig voor de dag) en `last` (de laatste 10 regels met `reason`, `window_until`, `estimated_loss_eur` en `estimated_loss_reason`; eerdere regels staan alleen in de tellingen). Na de daggrens zijn de skips leeg. `basis` is `estimate`: de EUR-bedragen zijn schattingen van de writer, geen gemeten kasgeld. Met de optie `financial_raise_min_benefit_floor` aan (standaard uit) omvat `hold_below_min_benefit` ook een verhoging met een bekend voordeel onder EUR 0,10 die geen geplande lading beschermt; zo'n skip schrijft geen register en gebruikt geen planslot.

`backup_reserve.unprotected_valuable_hold` (altijd aanwezig) toont `active`, `hold_value_eur`, `reason`, `since` en `valuable_windows`. Het is `active` als een nog lopende hold (zijn `window_until` ligt na het moment van de diagnostiek) van minstens EUR 0,10 is geweigerd bij gebrek aan een schrijfslot, dus met reden `hold_budget_spent`, `hold_last_slot_reserved` of `pending_daily_cap`; de waarde van een entry is het geschatte verlies geschaald met het resterende deel van zijn venster (vanaf het moment van de weigering tot `window_until`), dus ze daalt naarmate het venster verloopt en het minimum van EUR 0,10 geldt voor die resterende waarde; een entry van een eerdere versie zonder notitietijd houdt het volle verlies. Bij meerdere levert de grootste resterende waarde `hold_value_eur` en `reason`; waarden worden nooit opgeteld en `valuable_windows` telt de verschillende venstereinden daarvan (entries met hetzelfde einde zijn één venster, geen aparte bedragen). `pending_interval` (een korte wachttijd voor een write die nog komt) en de bewuste skips `hold_below_min_benefit`, `hold_too_short` en `hold_benefit_unknown` maken het nooit actief. `since` is het moment waarop de weigering het eerst is gezien, `null` als dat moment onbekend is. Is niets actief, dan is het veld `false` en blijven `hold_value_eur`, `since` en `valuable_windows` `null`/`null`/0, ook na de daggrens en na een herstart; `reason` is dan `readback_covers_hold` of `window_value_unknown` (hieronder) en anders `null`. `hold_value_eur` is alleen gevuld zolang het blok actief is: een gewaardeerd venster onder EUR 0,10 houdt het niet actief met `hold_value_eur` `null`, en de waarde blijft zichtbaar op de regel in `unprotected_holds`. Een hold die bij gebrek aan een schrijfslot is geweigerd, neemt altijd het planvoordeel van dat venster zelf, nooit een ouder opgeslagen holdvoordeel. Is dat planvoordeel er niet, dan heeft de regel `estimated_loss_reason` `benefit_unknown`, en zolang niets EUR 0,10 haalt is het blok niet actief met `reason` `window_value_unknown` (een lopend venster met onbekende waarde); een bekend voordeel van 0 of lager (`benefit_not_positive`) is niet onbekend. Een dekkende uitlezing verbergt `window_value_unknown` niet. Alleen weergave: het stuurt niets aan en geeft geen melding. Als een verse register-uitlezing (nooit het beoogde doel) de batterij al vasthoudt, dus op of boven `floor(SoC)`, blijft het blok niet actief met `reason` `readback_covers_hold` (en `hold_value_eur` en `since` leeg): de hold is fysiek beschermd. Een verouderde of ontbrekende uitlezing verandert niets, en de regel blijft zichtbaar in `financial_write_summary.unprotected_holds`.

`financial_charge_slots_reserved` is de grootte van de laadreserve (het vaste aantal dagelijkse financiële slots dat achterblijft zolang er een lading voor ligt), niet de huidige toestand. Vier sleutels tonen de toestand die de writer nu gebruikt: `financial_charge_ahead` (er ligt een lading voor), `financial_protects_charge` (de verhoging beschermt die lading), `last_slot_released_no_night_charge` (alleen waar als optie `release_last_slot_without_night_charge` het laatste-slot-oordeel deze cyclus veranderde, naast `hold_last_slot_reserved` en `hold_budget_spent`; onwaar met de optie uit of afwezig en zonder writer) en `financial_plan_slots` (de effectieve dagelijkse financiële slots: het budget min het herstelslot, min de laadreserve alleen als er een lading voor ligt en de verhoging die niet beschermt). Alleen registratie: geen write-, plan- of poortwijziging. Zonder writer toont het blok `false`, `false`, `false` en het volledige budget min het herstelslot. `slot_protection` weerspiegelt de optie `financial_hold_slot_protection` en `day_hold_planned` is waar zolang een daghold (minstens 4 kwartier, plan-baat minstens EUR 0,10) gepland staat; beide waar: het laatste planslot blijft voor die hold gereserveerd en een verhoging die alleen waardig is omdat ze een laadbeurt beschermt wordt daarop geweigerd (elke cyclus opnieuw gezet).

## Kon de writer de geplande holds uitvoeren? (blok `write_feasibility`)

Alleen schaduw: het blok stuurt niets aan en schrijft geen register; het plan, de dagbudgetten en elke write blijven zoals ze zijn. Na elke planevaluatie speelt de integratie de poort van de backup-reserve-writer na over de hold-vensters van het plan tot de volgende lokale middernacht: het financiële budget van 16 writes min het slot dat achterblijft voor een herstel (en voor een laadmoment verderop dat de hold niet beschermt), het laatste slot alleen voor een waardige hold (inclusief de optie "Houdwaarde telt mee"), het minimale voordeel, het minimum van twee kwartieren en de afstand van 15 minuten tussen writes. Een hold die de al lopende verhoging dekt, kost geen write en geen budgetslot: hij is haalbaar en telt niet mee in `writes_needed`, ook als het budget op is. Hij begint vóór het einde van die verhoging, er ligt geen waardeontlading tussen, en zijn niveau (het onthouden niveau zolang er nog een laadmoment volgt vóór de volgende waardeontlading, daarna de SoC-begrenzing en de hysterese-regel van de writer) vraagt geen write. De SoC aan het begin van de hold is de geplande (beginenergie van de plan-stap en de accucapaciteit), dus het blijft een schatting; een onbekende SoC, capaciteit of onbekend niveau telt als write. Een geaccepteerde write wordt het verhoogde niveau voor de latere holds van de replay. Alle grenzen worden uit de writer gelezen, geen enkele is gekopieerd. Sleutels: `available` (`false` met alle tellers nul vóór de eerste evaluatie of zonder plan), `holds_planned`, `writes_needed` (holds die passen), `writes_used_today` (al gedane financiële verhoog-writes), `feasible` (`true` als elke geplande hold past), `infeasible_total`, `infeasible_by_reason` (`hold_budget_spent`, `hold_last_slot_reserved`, `hold_below_min_benefit`, `hold_too_short`, `hold_benefit_unknown`, `hold_interval_blocked`; een hold met een onbekend voordeel (geen planvoordeel en geen houdwaarde) is niet haalbaar, omdat de writer dan dicht blijft) en `infeasible` (per hold: `start_ts`, een UTC-epoch in seconden, `reason`, `lost_value_eur` en `estimate_basis`) en `lost_value_eur_total` (de holds delen één energiebudget: de geplande SoC nu min de huidige noodreserve, nooit onder 0; de onuitvoerbare holds komen in volgorde van starttijd aan bod en elk neemt de nog overgebleven energie-in-gevaar tegen zijn eigen waarde per kWh, zodat een kWh nooit dubbel telt; zonder bekende reserve is het de gewone som van de niet-lege `lost_value_eur`-waarden; `0.0` zonder onuitvoerbare holds). `lost_value_eur` is een ruwe schatting per hold van de waarde die verloren gaat als die hold niet geschreven wordt: de energie die de batterij tijdens de hold voor het huis zou dekken (begrensd door de geplande SoC boven de ondergrens: de hoogste van de laagste SoC van het plan en de huidige noodreserve, dus energie onder de reserve telt niet mee; zonder bekende reserve, bij een uitgeschakelde functie, zolang er nog geen beslissing is of bij een bevestigde storing is de laagste SoC van het plan de ondergrens) maal het verschil tussen de prijs van de eerstvolgende geplande waarde-ontlading (na het ontlaadrendement) en de prijs tijdens de hold, nooit onder 0; `null` als de planrijen de SoC, het huisverbruik, een prijs of een latere waarde-ontlading missen. `estimate_basis` noemt de methode (`plan_rows_import_price_spread_shared_budget_v2`). Het is een spreadschatting, niet de doelwaarde van het plan, en verschilt van `hold_skips` in het `backup_reserve`-blok, dat live overgeslagen holds toont met het voordeel van het hele plan. Er wordt niets op aangestuurd. Het plan heeft één totaalvoordeel en één houdwaarde, dus elk venster wordt met die twee waarden beoordeeld. Het blok staat alleen in het geheugen en wordt bij een herstart gewist.

Sleutel `lp_constraint` is het record van de optionele schrijfbudget-voorronde (optie "Schrijfbudget in plan", `write_budget_constraint`, standaard uit): `enabled` (de optie), `solves` (1 als het eerste plan blijft staan, 2 als een tweede berekening draaide; nooit meer; `0` vóór het eerste plan), `cost_without` (de doelwaarde van het eerste plan in EUR) en `cost_with` (de doelwaarde van de tweede berekening in EUR, `null` zolang de optie uit staat of er geen tweede berekening draaide). Met de optie uit blijft het plan ongewijzigd en is `solves` 1. Een tweede plan wordt alleen gebruikt als het minder onhaalbare holds overlaat; anders blijft het eerste plan en toont `cost_with` nog steeds wat de tweede berekening kostte. De voorronde verbiedt alleen holds: geen reservevloer, omvormergrens of register wordt aangeraakt.

Sleutel `hold_gate_benefit_shadow` (alleen lezen) toont wat de hold-poort zou beoordelen als een plan-voordeel van nul voor een hogere houdwaarde moet wijken: `available`, `plan_benefit_eur`, `holding_value_eur`, `chosen_eur` en `would_change_outcome` (waar als de keuze aan de andere kant van de drempel van 0,02 EUR uitkomt). De poortbeslissing verandert alleen als de optie `hold_value_worthy` aan staat (standaard uit).
Sleutel `lp_shadow` meet het beperkte plan terwijl de optie uit staat; het plan in gebruik verandert nooit. Hij is `null` als de optie aan staat, als er in de laatste planner-ronde geen schaduwrun was en vóór het eerste plan. De schaduwrun draait alleen als de replay holds vindt die het schrijfbudget niet kan uitvoeren; anders staat er `solves` 1, `forbidden_hold_quarters` 0, de `without`-cijfers en `null` voor de `with`-cijfers en het verschil. Velden: `solves` (1 of 2), `forbidden_hold_quarters` (hold-kwartieren die in de tweede berekening verboden zijn; `null` als de controle van het eerste plan mislukte), `cost_without` en `cost_with` (doelwaarde in EUR van het eerste en het tweede plan), `cost_difference` (`cost_with` min `cost_without`), `cost_without_excl_penalty`, `cost_with_excl_penalty` en `cost_difference_excl_penalty` (dezelfde cijfers min de comfort-slack-straf, met `penalty_without` en `penalty_with` als straf van elk plan; de ruwe `cost_*`-cijfers bevatten die straf, de comfort-slack in graden maal 1000, dus de excl-cijfers zijn de leesbare euro-kosten; elk is `null` als het plan geen bruikbare straf heeft), `energy_without` en `energy_with` (geplande `charge_kwh` en `discharge_kwh` van elk plan). Een mislukte of verlopen tweede berekening laat `cost_with`, `cost_difference` en `energy_with` op `null`; een tweede plan dat de onhaalbare holds niet vermindert wordt wel getoond. Het verschil in doelwaarde is niet de besparing: het eerste plan gaat uit van holds die de schrijver niet uitvoert, dus de kosten zijn te laag en het verschil mengt die kloof met de echte kosten van de beperking. Alleen de hold-beperking wordt gemeten; de afvoermarge van de optie wordt niet toegepast.

Sleutel `evening_hold_probe` (optie "Avondhold-meting", `evening_hold_probe`, standaard uit) is `null` zolang de optie uit staat en vóór het eerste plan. Met de optie aan bevat hij alleen getallen: `solves` (4), `envelope_already_off` (`true` als de basis al geen laadplafond-envelop heeft, bijvoorbeeld in herstel; die variant is dan gelijk aan de basis), `terminal_slope_available` (`false` zonder eindwaarde; die variant is dan gelijk aan de basis), `baseline` en `variants` (`envelope_off`, `hold_threshold_zero`, `terminal_constant`, `combined`). Elke heeft `plan_cost_eur`, `cost_difference_eur` (t.o.v. de basis), `evening_hold_kwh` (hoogste SoC boven de reserve die na het laatste ontlaadkwartier wordt vastgehouden, tot het volgende laadkwartier; 0 zonder zo'n hold) en `end_soc_kwh`. Een variant waarvan de berekening mislukte is `null`. Er wordt niets op het plan toegepast.

Sleutel `planner_variant_shadow` (optie "Planner-varianten", `planner_variant_shadow`, standaard uit) is `null` zolang de optie uit staat en vóór het eerste plan. Met de optie aan bevat hij `pricing_basis` (de vlakke prijsbasis van de euroschatting) en `variants`, één item per geregistreerde variant met `status` (`ok`, `skipped` of `error`; een variant die faalde of de tijdslimiet overschreed is `error`), `solve_s`, `euro` (het geschatte verschil met het gebruikte plan, een schatting op vlakke prijs, `null` bij een fout), `quarters_differing` en `differing_quarters` (maximaal 96 rijen met stap, netto kWh van het plan, netto kWh van de variant). Alleen getallen; er wordt niets op het plan toegepast. Variant `margin_0_02` (minimale handelswinst 0,02 EUR per kWh bruikbare capaciteit in plaats van de live winst per run) voegt `min_trade_gain_per_kwh`, `min_trade_gain_per_run_eur`, `live_min_trade_gain_per_run_eur`, `binding_margin` (de bindende marge van de netlaad-drempel) en `charge_quarters_gained` / `charge_quarters_lost` ten opzichte van het gebruikte plan toe; zijn `euro` komt uit de LP-doelfunctie, na verliezen en slijtage. Varianten `season_margin_winter` en `season_margin_summer` draaien elke keer allebei: ze rekenen opnieuw met de live geschaalde netlaadmarge plus een extra experimentmarge per seizoen (geen installatiedata; de live seizoensfactor wordt alleen gelezen) en voegen `season` (het live seizoen), `is_live_season`, `additive_margin_eur_per_kwh`, `applied_margin_eur_per_kwh` en `binding_margin` toe, zodat een marge die niet bindt zichtbaar niets doet. Variant `horizon_48h` rekent het 192-staps (48 uur) probleem door dat de bridge al naast een langere live horizon bouwt (optie verlengde horizon); hij is `skipped` met reden `live_horizon_not_longer` als het live plan hoogstens 192 kwartieren heeft. Plannen van verschillende lengte hebben geen vergelijkbaar eurobedrag: `euro` is `null` met `euro_basis` `not_comparable_different_horizon`; de vermelding bevat in plaats daarvan `quarters_differing` over de eerste 192 kwartieren, `steps_live`, `steps_variant`, `end_soc_live_kwh` (live plan op kwartier 192), `end_soc_variant_kwh` en `fallback_differs` (velden die op het live probleem staan maar niet op het 192-staps probleem). Variant `grid_margin_single_count` rekent het live probleem opnieuw door met de winstdrempel één keer geteld (`Problem.grid_margin_single_count`); hij is `skipped` met reden `already_on` als het live probleem die schakelaar al aan heeft. Naast `euro`, `quarters_differing` en `differing_quarters` bevat de vermelding `night_charge_kwh_ac_live` en `night_charge_kwh_ac_variant`: de AC-lading in kWh van het gebruikte plan en van de variant over de stappen waarvan het lokale uur in het nachtvenster 22:00-07:00 valt; beide zijn `null` als de lokale uren van de stappen onbekend zijn. Het blok bevat ook `daily`: een lijst per lokale dag (oudste eerst, hoogstens 14 dagen) met `{day, pricing_basis, variants}`; per variant `runs`, `euro_sum` (som van de eigen LP-schatting na verliezen en slijtage, alleen over runs met een eurobedrag), `euro_missing_runs` (runs zonder eurobedrag: fout, overgeslagen of andere horizon), `quarters_differing`, `failures`, `skipped`, `solve_s_total`, `solve_s_max`, `euro_last`, `night_charge_kwh_ac_live_last` en `night_charge_kwh_ac_variant_last` (de laatste cijfers van de dag: de laatste run met een eindig getal wint, een run zonder cijfer laat de eerdere waarde staan, `null` tot een run er een had). De samenvatting staat alleen in het geheugen en begint na elke herstart leeg; zij is leeg zolang de optie uit staat. Sommen van schattingen op vlakke prijzen zijn een indicatie, geen bewijs: lees ze naast `pricing_basis`.

Optie `hold_value_cumulative` (geavanceerde opties, standaard uit): de houdwaarde van een holdreeks telde de energie die de batterij kan leveren in elk vlak holdkwartier opnieuw. Met de optie aan stuurt `what_if.holding.benefit_cumulative_eur` (één budget leverbare energie `(SoC - ondergrens) x ontlaadrendement` voor de hele reeks, eerst besteed aan de grootste prijsspreiding) de schrijfpoort en de worthy-test aan, en wordt `hold_not_executed_no_benefit` alleen vastgelegd als de hold echt niet wordt geschreven. `what_if.holding.benefit_eur` blijft de oude waarde. `hold_value_eur_old`, `hold_value_eur_corrected` en `option_on` staan altijd in het `hold_value_shadow`-blok en in de would-be-worthy-observatie, in beide optiestanden.

Optie `tolerate_role_gaps` (geavanceerde opties, standaard uit): de leerder vult maximaal vier ontbrekende airco- of boilerrolkwartieren per dag aan voor de basislast van de verwarmingsfit, en een dag met minstens 72 gedekte kwartieren van 96 telt mee voor de controle op dubbeltelling van de belasting (88 als de optie uit staat).

Optie `release_last_slot_without_night_charge` (geavanceerde opties, standaard uit) is een aparte optie: ze laat een hold die op zichzelf niet de moeite waard is het laatste financiële slot nemen als er geen netgevoede lading voorligt en geen daglange hold gepland is; het dagbudget blijft 4 en `last_slot_released_no_night_charge` is alleen waar in de cycli waarin ze het oordeel veranderde. Optie `reserve_slot_requires_grid_charge` (geavanceerde opties, standaard uit): geeft het laatste financiële reserve-schrijfslot vrij als er geen netgevoede lading voorligt in het plan. Met de optie uit verandert er niets. Met de optie aan volgt `financial_charge_ahead` alleen netgevoede laadrijen (een rij telt als netgevoed als `min(battery_kw, import_kw - max(0, house_load_kw - pv_kw))` boven de hold-epsilon ligt; een rij met onbekende import-, last- of PV-waarde telt nog steeds mee), en `financial_plan_slots` stijgt met één als alleen PV-gevoede lading gepland is.

## Wat zou de laatste-slotregel zeggen met de houdwaarde? (`hold_value_shadow`-blok)

Alleen schaduw: dit blok stuurt niets aan en schrijft niets, en beschrijft altijd de echte regel, ongeacht de optie "Houdwaarde telt mee" (`hold_value_worthy`, geavanceerde opties, standaard uit). De echte laatste-slotregel van de back-upreserve laat een hold alleen door via `protects`, omdat het beslissingsvoordeel van een hold altijd leeg is. Het blok toont wat dezelfde regel had besloten als de houdwaarde (`what_if.holding.benefit_eur`) als voordeel was gebruikt. Sleutels: `hold_value_eur_shadow` (EUR, of `null` als er geen houdvoordeel beschikbaar is, nooit 0), `hold_value_reason` (`no_hold_benefit`, `not_evaluated` vóór de eerste beoordeling, anders `null`), `worthy_with_hold_value_shadow` (de schaduwbeslissing), `worthy_real` (de beslissing van de echte regel; met de optie aan kan de writer toch `true` krijgen als de schaduwbeslissing `true` is), `differs` (beide verschillen), `protects`, `window_seconds`, `min_benefit_eur`, `min_quarters` en `steers_nothing` (altijd `true`). Het blok wordt ververst telkens de financiële reserve-overdracht draait.

Dezelfde schaduw staat ook in het `backup_reserve`-blok als `would_be_worthy`: `worthy` (de echte regel), `would_be_worthy` (de regel met de houdwaarde meegeteld), `reason` (`no_hold_value` als de houdwaarde onbekend is, `not_evaluated` vóór de eerste beoordeling, anders `null`), `hold_value_eur` en `steers_nothing` (altijd `true`, een vaste markering van het record zelf). Het record is een waarneming. Alleen met de optie "Houdwaarde telt mee" aan gebruikt de laatste-slotregel de waarde `would_be_worthy`: dan mag een hold met een houdwaarde boven de drempel over een lang genoeg venster het laatste verhoogslot van de dag nemen. Het dagbudget voor schrijfacties, de 15 minuten tussentijd en de flashgrenzen blijven gelijk, en het record toont in `worthy` nog steeds de echte regel.

Waar de actiewoorden bewust verschillen (alleen weergave en diagnostiek, er wordt niets anders gepland, uitgevoerd of geschreven; #5172): (1) `quarter_history.planned_action` is het label dat is opgeslagen toen het kwartier werd gepland. Een hold die de planweergave als eigen verbruik modelleert, houdt `hold` naast een niet-nul `planned_battery_kwh` zolang de optie `planned_action_follows_model` uit staat (zie hieronder); `hold` met een geplande ontlading is dus bewust, geen ontbrekende export. (2) `quarter_decision.action` is de bevroren beslissing van het lopende kwartier; een niet uitgevoerde hold wordt getoond als `self_consume` met de reden `hold_not_executed_no_benefit` (de hold is niets waard) of, als de schrijfpoort een waardevolle hold weigerde omdat het dagbudget voor schrijfacties op is (`hold_last_slot_reserved` of `hold_budget_spent`), `hold_not_executed_write_budget`, en `quarter_plan_mismatch` benoemt een resterend verschil met de planrij. (3) `economic_action` toont wat nu wordt uitgevoerd: zolang een eigen commando echt draait (vermogen niet nul) toont het die actie, bijvoorbeeld `discharge`, ook als de planrij van het kwartier `self_consume` zegt; anders volgt het de planrij. (4) In het skiprapport is `estimated_loss_eur` de baatschatting in vier decimalen; het is `null` met `estimated_loss_reason` (`benefit_unknown` of `benefit_not_positive`) als geen positieve baat bekend is, nooit een naar 0 afgerond bedrag.

Optie `planned_action_follows_model` (standaard uit): een holdkwartier dat als eigen verbruik is gemodelleerd, wordt in `quarter_history` opgeslagen met `planned_action` `self_consume` in plaats van `hold`, zodat het label bij `planned_battery_kwh` past. Uit houdt de rij `hold` naast de gemodelleerde ontlading. Lezers van het label (`raw_command_flag`, `execution_gap`, `hold_leak_kwh`, `hold_adjustment`) behandelen een gemodelleerde hold dan niet meer als hold. `negative_prices` en `practice_evidence` zijn ongewijzigd: ze lezen het opgeslagen label en volgen het.

`practice_evidence`: een gesloten `discharge`- of `export`-kwartier met een gemeten ontlading van minstens 0,1 kWh telt als `planned_discharge_executed` wanneer het 50 % van de geplande ontlaadenergie haalt (`ratio`, `min_ratio`); zonder geplande kWh geldt alleen de ondergrens van 0,1 kWh. Onder 50 % is het een `planned_discharge_partial`-event met `planned_kwh`, `measured_kwh`, `ratio` en `shortfall_kwh` (gepland min gemeten, kWh). Een geplande ontlading met een gemeten ontlading van nul of gemeten laden is ook `planned_discharge_partial`, met `ratio` 0 en de volle geplande kWh als `shortfall_kwh` (D-0558); een ontlading tussen 0 en 0,1 kWh wordt niet vastgelegd. Beide soorten staan in `counts_today` en `last_by_kind`; events zijn beperkt tot 50, de nieuwste blijven. Alleen diagnostiek, geen planwijziging. `discharge_blocks` voegt één regel toe per blok opeenvolgende geplande `discharge`/`export`-kwartieren (uit de plan-uitvoeringsring van 24 uur, de nieuwste 8): `day` (lokale datum van het eerste kwartier), `start`, `end`, `quarters`, `planned_kwh`, `executed_kwh`, `shortfall_kwh`, `ratio`, `passed` (ratio minstens 0,5), `partial_quarters` (kwartieren geboekt als `planned_discharge_partial`) en `shortfall_eur_indicative` (tekort per kwartier maal de exportprijs `export_price_eur_kwh` van de bijbehorende `quarter_history`-rij; indicatief, geen boekhoudcijfer). Een kwartier zonder bekende exportprijs maakt het `null` met `price_basis` `export_price_unknown`. De andere sleutels zijn ongewijzigd.

## Welke holdbedragen spelen mee? (`hold_amounts`-blok)

Alleen weergave: dit blok stuurt niets aan. Eén holdbeslissing kan meerdere bedragen tonen die uit aparte berekeningen komen. Het blok zet ze naast elkaar. `hold_value_gate_eur` is het hoofdbedrag: de waarde die de reservepoort gebruikt, zoals die is op het moment van schrijven (niet per se uit dezelfde holdrun als de andere). `gate_source` zegt welke invoer won: `plan_benefit`, `holding_value_cumulative` of `holding_value_legacy`, of `null` als er geen waarde is. `display_multiday_net_eur` is het bedrag in de tekst van de beslissingsuitleg (na rendement en slijtage). `hold_value_cumulative_eur` is de houdwaarde met één budget en `hold_value_uncapped_eur` de oude waarde met de limiet per kwartier. Een ontbrekende invoer geeft `null`; het blok geeft nooit een fout.

## Hoeveel extra financiële schrijfacties zou het schrijfbudget toelaten? (`write_budget_shadow`-blok)

Alleen schaduw: dit blok stuurt niets aan en schrijft niets. Zonder schaduwopslag is het `{"available": false}`. Anders heeft het `available` (`true`), `today` (de cijfers van de huidige lokale dag, of `null` vóór de eerste hold-beslissing van de dag), `recent_days` (de cijfers per eerdere bewaarde lokale dag, sleutel `YYYY-MM-DD`), `options` en `steers_nothing` (altijd `true`). `options` toont de stand van de twee opties waar de cijfers van afhangen: `financial_raise_min_benefit_floor` en `release_last_slot_without_night_charge`. `today` en elk item van `recent_days` hebben precies deze sleutels, in deze volgorde: `extra_financial_writes` (financiële schrijfacties boven het dagbudget die de schaduwregel had gedaan), `within_budget` (`true` als de schaduwregel binnen het budget blijft), `extra_value_eur` (waarde in EUR van die extra schrijfacties), `reserve_or_floor_violations` (kwartieren onder de reserve of de omvormer-ondergrens; verwachte waarde 0), `hold_discharge_violations` (ontladen tijdens een hold; verwachte waarde 0) en `night_charge_or_emergency_conflicts` (conflicten met een nachtelijke netlading of de noodreserve; verwachte waarde 0). Elk van die items heeft ook `scenarios`, met één vaste vermelding `limit_16`: dezelfde zes cijfers berekend met een vast dagbudget van 16 writes (zelfde herstelreserve), los van de live budgetconstante, zodat het blijft tonen wat een budget van 16 writes had toegestaan. Een leeg resultaat (alles nul) betekent dat het record niet gelezen kon worden. De cijfers worden bij elke hold-poortbeslissing ververst.

## Wat las de register-probe? (`register_probe`-blok)

Alleen-lezen probe van de omvormerregisters (alleen Modbus-functiecode 03, nooit een schrijfactie). Eén ronde bij het opstarten, daarna hooguit één per interval (optie `probe_interval`, 60 tot 900 s, standaard 900 s; `interval_seconds` meldt de ingestelde waarde). Stel een laag interval in terwijl je omvormerinstellingen vergelijkt. Sleutels: `enabled`, `last_read_at`, `interval_seconds`, `registers` en `blocks`.

`blocks` bevat per configuratieblok één regel (elf, belangrijkste blokken eerst), elk in zijn geheel met één lezing gelezen. Wijzig één instelling in de leveranciersapp, wacht op de volgende ronde en kijk naar `changed`:

- `name`, `start` (hex), `count`: het blok en het aantal registers.
- `status`: `ok` of `unavailable`; `reason`: `timeout`, `hub_error`, `illegal_address` of `no_source` bij unavailable, anders `null`.
- `values`: de ruwe registerwaarden, of `null` als de lezing mislukte.
- `changed`: een lijst `{address, previous, current}` voor elk adres waarvan de ruwe waarde afwijkt van de vorige geslaagde lezing van dat blok. `null` tot het blok twee geslaagde lezingen heeft, en `null` bij een mislukte lezing (de eerdere waarden blijven bewaard voor de volgende ronde). `[]` betekent: niets veranderd.
- `read_at`: ISO-tijd van de proberonde.

Een falend blok stopt de andere niet. De probestatus staat alleen in het geheugen en wordt bij een herstart gewist.

## Wat deed de beheerde back-upreserve? (`backup_reserve`-blok)

Sleutels: `resolved_level` (het reservepercentage dat het reservesysteem bepaalde), `target_pct` (dat niveau als geheel getal 10..100), `target_source` (`normal`, `override`, `season`, `weather`, `outage` of `agenda`), `last_written_pct`, `pending_pct` (een door de schrijfregels vertraagde wijziging), `intended_write_pct` (het niveau dat deze cyclus zou schrijven, anders `null`), `readback_pct`, `readback_age_s` (seconden sinds de laatste uitlezing; zolang de schrijver actief is wordt die minstens elke 5 minuten en direct na elke schrijfactie ververst, alleen lezen), `readback_target_differs` (waar zolang een verse uitlezing afwijkt van `target_pct`; anders dan `mismatch`, dat alleen de controle van de laatste schrijfactie meldt) en `readback_target_differs_since_s` (seconden dat dit verschil duurt, `null` als het onwaar is), `last_write_at`, `writes_today`, `writes_total`, `mismatch`, `armed`, `reason` en `time_period_flag` (ruwe waarde, alleen gelezen). Financiële laag: `financial_target`, `financial_until` (eindtijd), `raised_reserve_active` (een verhoogde reserve is echt naar de omvormer geschreven en nog niet teruggekeerd; een hersteld maar nog niet bevestigd verhoogd niveau telt niet mee), `raised_reserve_until` (de eindtijd, anders leeg), `raised_reserve_stays_if_ha_down` (zelfde waarde: het verhoogde niveau blijft in de omvormer staan als Home Assistant stopt), `emergency_level`, `effective_level`, `last_decision_reason` (`written`, `held_back:<reden>`, `capped_by_soc`, `unchanged`, `restored_hold_waiting` of `none`), `restored_hold_state` (een na een herstart herstelde hold: `none`, `waiting` zolang de SoC onbekend is, dan wordt niets geschreven of geteld, `kept` zolang hij blijft tot zijn opgeslagen einde of een plan hem vrijgeeft, `ended` als hij voorbij is), `writes_today_emergency`, `writes_today_financial` en `last_return_to_emergency_at`. `eps_safe` is een constante, geen meting: altijd `false`, en `eps_safe_state` is `unproven`, omdat niets bewijst dat de verhoogde reserve de noodstroomlevering veilig houdt.

`reason` is `option_off`, `no_hub`, `armed`, of na een mislukte controle `readback_mismatch` (de uitlezing wijkt af van het geschreven niveau) of `pending_interval`, `pending_daily_cap`, `pending_budget_for_increase` of `pending_outage` (een wijziging wacht), `readback_mismatch_flag_off` (hetzelfde, met de tijdperiode-vlag uit: de omvormer negeerde de schrijfactie waarschijnlijk). Bij een mismatch wordt niets meer geschreven tot het doel verandert. De tellers overleven een herstart. `financial_write_summary` bevat ook `unprotected_holds`: de geplande financiële holds van vandaag die niet zijn geschreven (de laatste 10, elk één keer per reden en venster), elk met `reason` (bijvoorbeeld `pending_daily_cap`, `pending_interval`, `hold_budget_spent`), `window_until`, `estimated_loss_eur` (de baatschatting in vier decimalen, nooit een naar 0 afgeronde waarde: `null` als onbekend of niet positief) en `estimated_loss_reason` (`null`, `benefit_unknown` of `benefit_not_positive`). De lijst is leeg na de dagwissel en wordt niet over een herstart bewaard.

## Wat zou de cap op geschatte prijzen doen? (`insight.price_fill.estimated_cap_shadow`)

`insight.price_fill.estimated_cap_shadow` is een alleen-lezen schaduw van de cap op geschatte prijzen. Hij wordt altijd berekend, of de optie `estimated_price_cap` nu aan of uit staat, en stuurt niets aan. Hij wordt berekend uit de ongecapte prijsreeks, nooit uit de reeks die het plan gebruikt. Hij bevat alleen scalars: `estimated_quarters` (lokaal geschatte kwartieren in de horizon), `estimated_mean_eur_kwh` (hun gemiddelde prijs), `capped_mean_eur_kwh` (het gemiddelde na de cap, hoogstens het geschatte gemiddelde), `reference_mean_eur_kwh` (het gemiddelde van de gepubliceerde prijzen van een dag eerder die de cap als referentie gebruikt; `null` als geen geschat kwartier er een heeft) en `quarters_lowered` (hoeveel kwartieren de cap zou verlagen). Prijzen zijn afgerond op 4 decimalen. Het hele blok is `null` zonder geschatte kwartieren.

## Hoe ver zaten geschatte prijzen ernaast? (`price_estimate_check`)

`price_estimate_check` is een alleen-lezen diagnostiekblok over de laatste 14 lokale dagen. Het vergelijkt per kwartier de marktprijs die het plan gebruikte toen het kwartier als geschat was gemarkeerd (`price_estimated` in het plan-invoerarchief, vroegste record) met de latere gepubliceerde prijs voor hetzelfde kwartier (laatste archiefrecord dat het als gepubliceerd markeert). Het stuurt niets aan. Sleutels: `days` (teruggegeven rijen, hooguit 14), `mean_bias_eur_kwh` (schatting min gepubliceerd, over alle vergeleken kwartieren), `estimated_quarters`, `grid_import_kwh_on_estimated`, `reason` en `rows`. Elke rij bevat `date`, `estimated_quarters`, `compared_quarters`, `unpublished_quarters`, `mean_estimated_eur_kwh`, `mean_published_eur_kwh`, `mean_bias_eur_kwh`, `grid_import_kwh_on_estimated`, `missing_net` en `reason`. Een kwartier zonder latere gepubliceerde prijs valt buiten de bias en wordt geteld in `unpublished_quarters`; het wordt nooit als gepubliceerd behandeld. `grid_import_kwh_on_estimated` is de gerealiseerde netafname (`grid_net_kwh` boven nul) in de kwartieren die bij het plannen als geschat waren gemarkeerd; teruglevering, nul en onbekende waarden tellen niet mee en onbekende kwartieren staan in `missing_net`. Gepland accu-kWh wordt nooit opgeteld. Ontbrekende gegevens geven `null` met een `reason` (`no_plan_input_record`, `plan_input_v1`, `no_estimated_quarters`, `no_later_published_price`). Het archief bewaart 28 dagen en kan na een herstart leeg zijn, dus `days` zegt hoeveel dagen de cijfers beslaan.

## Is de prijs-kruiscontrole uitgevoerd? (`price.provenance`)

Het huidige kwartier van de prijsreeks wordt vergeleken met de twee live
waarden van de leveranciersbron (huidige inkoopprijs en huidige terugleverprijs).
Dit gebeurt elke planronde, ook op een dag die de eigen prijsopslag leidt. Een
afwijking wordt vastgelegd en wijzigt nooit een prijs of beslissing. Het blok
`price.provenance` bevat: `import_cross_check` en `export_cross_check` (`agrees`,
`disagrees` of `not_comparable`), `cross_check_status` (`ran` of `not_run`),
`cross_check_reason` (`null` als hij liep; anders `no_supplier_source`,
`source_unreadable`, `no_current_interval` of `no_all_in_price`),
`cross_check_max_deviation_eur_kwh` (grootste absolute afwijking van de
vergeleken paren, `null` als niets is vergeleken) en `cross_check_compared`
(aantal vergeleken waarden: 0, 1 of 2).

## Is de boiler klaar om shadow te verlaten? (`boiler_shadow_exit_checks`-blok)

Altijd aanwezig: een lijst van zes checks, elk `{name, status, source, evidence}` met `status` `ok`, `missing` of `unknown`. Alleen-lezen: het geeft de boiler nooit vrij en wijzigt geen optie of toestemming. `settled_days`: `ok` bij 7 of meer afgerekende dagen. `plan_accuracy`: `ok` als minstens 7 dagen zijn afgerekend en elke gemeten dag binnen 20 % van het plan ligt. `setpoint_readback`: `ok` als het laatste schrijfresultaat een geverifieerde schrijfactie is (`written` of `unchanged`), `missing` als de writer nooit draaide of de laatste schrijfactie de read-back miste. `other_writer`: `missing` zolang een yield-venster (een andere schrijver wijzigde de setpoint) open is; anders `ok` zonder yield-venster in de laatste 7 dagen en `missing` bij een of meer (bewijs `yield_windows_7d`); de vensters (maximaal 50, laatste 7 dagen) blijven over herstarts bewaard in de boiler-schrijfopslag, en `unknown` (`no_window_history`) alleen als dat aantal niet te lezen is. Het altijd aanwezige blok `boiler_other_writer` toont `yield_windows_7d` en `other_writer_seen` (een venster in de laatste 7 dagen of nu open). `legionella_under_ems`: `ok` als het plan bij de start van de laatste cyclus een legionella-opwarming bevatte (`planned_by_ems` true), `missing` als dat niet zo was (false), `unknown` (`attribution_not_recorded`) als dit niet is vastgelegd (planstatus niet beschikbaar, of een cyclus bewaard vóór de attributie); de attributie volgt de planinhoud bij de start van de cyclus, geen bewijs van oorzaak; `no_cycle_in_window` of `no_cycle_completed` zonder recente cyclus. `comfort_minutes_below_t_min`: geteld uit de geaccepteerde (sprongfilter-)metingen van de boilertemperatuur-entiteit, per dag opgeslagen als seconden gedekt en seconden onder `boiler_t_min_c`; `unknown` (`no_source`) zonder die entiteit, `unknown` (`insufficient_coverage`) als de afgerekende dagen minder dan 80 % gedekt zijn door geaccepteerde metingen, anders `ok` zonder minuten onder `t_min` en `missing` met; het bewijs noemt `coverage` en `minutes_below_t_min`. Alleen tellen: er wordt niets op gestuurd.

## Is de EV klaar om shadow te verlaten? (`ev_shadow_exit_checks`-blok)

Altijd aanwezig: een lijst van drie checks, elk `{name, status, evidence}` met `status` `ok`, `missing` of `unknown`. Alleen-lezen: het schakelt geen stage en wijzigt `ev_control_stage` niet. `ok` komt altijd met bewijs; een bron die niet bewaard of niet beschikbaar is geeft `unknown` met een `reason`. `charger_write_readback`: `ok` als de bewaarde schrijfstatus een schrijfactie met overeenkomende read-back bevat, `missing` zonder schrijfactie of zonder overeenkomende read-back, `unknown` als die niet te lezen is of geen read-back-oordeel bevat (de bewaarde momentopname bevat dat nu niet, dus voorlopig `unknown`). `plan_restore_after_restart`: `ok` als het plan na een herstart is hersteld, `missing` bij uitkomst `empty` of `rejected:...`, `unknown` zonder gemeten herstart. `import_limit_known`: `ok` voor een eindige positieve `ev_grid_import_limit_kw`, `missing` als die niet is ingesteld, `unknown` bij een ongeldige waarde.

## Welke EV-sessies zijn vastgelegd? (`ev_sessions`-blok)

Altijd aanwezig, ook zonder sessies of als de coordinator er geen heeft (dan zijn de tellers 0 en is `newest` leeg). Velden: `total` (bewaarde sessies), `window_known` en `window_unknown` (sessies met en zonder bekend aansluitvenster) en `newest` (hoogstens 5 sessies, nieuwste eerst). Elke genoemde sessie heeft `start`, `plug_in`, `unplug`, `available_min` (minuten van aansluiten tot loskoppelen), `charging_min` (minuten dat er echt geladen is binnen dat venster), `kwh` en `window_known`. `start_plan` toont `entries` en `total_kwh` van het per kwartier vastgelegde plan bij de start van de open aansluitsessie (hoogstens 96 kwartieren; beide `null` zonder plan). Is het venster onbekend, dan is `window_known` `false` en zijn de velden voor aansluiten, loskoppelen en minuten `null`, nooit 0: onbekend blijft onbekend.

## Wat zou de EV-lader doen? (`ev_shadow`-blok)

Aanwezig zolang EV-planning aan staat. Naast de planvelden (`intent`, `planned_kw`, `would_be_limit_w`, `would_be_limit_a`, `reason_off`, `cycles`, `plan_reason`, `need_source`, `conflict`) bevat het: `mode` (het regelstadium, `shadow` of `live`), `limit_readback` (`readback_ok` of `readback_unavailable` zodra de stage live is en het laderapparaat-pad gebruikt wordt, anders `null`; unavailable houdt de live-poort dicht), `write_attempts_blocked` (cycli waarin de schaduwpoort een schrijfactie naar de lader tegenhield), `soc_age_min` (leeftijd van de SoC-meting van de auto in minuten), `soc_age_source` (`car` als `ev_soc_age_entity` de leeftijd gaf, anders `last_changed`), `soc_unchanged_min` (minuten sinds de SoC-entiteit voor het laatst veranderde, altijd uit `last_changed`), `soc_source` (`measured`, `estimated_from_session` zolang de SoC van de auto bevroren is en het plan de sessieschatting gebruikt, `null` als de SoC onbekend is) en `car_limit_pct` en `planned_target_pct` (de eigen laadlimiet van de auto en het doel dat het plan gebruikt, in procent; `null` als onbekend), `plan_car_limit_pct` en `plan_target_source` (de autolimiet en doelbron waarmee het huidige plan is gemaakt; `null` voor het eerste plan; elke wijziging van de autolimiet vraagt een herplanning), `target_mismatch` en `target_mismatch_reason` (waar met `car_limit_above_plan` of `car_limit_below_plan` als ze meer dan 0,5 punt verschillen), `shadow_note` (`shadow_car_may_exceed_target` alleen in stadium `shadow` met `car_limit_above_plan`, anders `null`), `session_kwh`, `session_cost_eur` en `session_coverage` (de bewaarde lopende sessie: kWh sinds de start, kosten tegen de kwartierprijs en het aandeel van die kWh met een bekende prijs; een onbekende prijs verlaagt de dekking en telt nooit als kosten 0; `null` zonder lopende sessie, en bewaard over herstarts), `plan_restore` (wat er na een herstart met het opgeslagen plan gebeurde: `restored`, `rejected:<reden>` met `version`, `malformed`, `clock_back`, `plan_exhausted`, `key`, `departure_step`, `not_connected`, `target_changed` of `need_delta`, of `empty`; `null` tot de eerste planevaluatie; een opgeslagen plan blijft behouden als het geplande doel hooguit 0,5 punt verschoof, een SoC-stap van de auto alleen verwerpt het niet), `soc_energy_entity` (de energie-entiteit die de SoC-schatting voedt, de ingestelde `ev_energy_added_entity`; `null` als niet ingesteld), `soc_reason` (waarom de SoC niet wordt gebruikt, bv. `soc_stale`, of de reden van de schatter zoals `ok`, `not_frozen`, `no_energy`), `power_cap_source` (`option` of `measured`: welk maximumvermogen het plan gebruikt) en `power_cap_w` (dat maximum in W; tijdens een sessie begrenst de mediaan van de laatste 5 gemeten autovermogens de optie, nooit onder `ev_power_min_w`; de mediaan wordt genegeerd, en `power_cap_source` is `option`, zolang de laatste door de EMS geschreven limiet onder `ev_max_current_a` ligt, en wordt opnieuw gemeten zodra de limiet weer is verhoogd), `window_source` (`option` als het laadvenster `ev_window_start`/`ev_window_end` het plan beperkte, anders `none`), `need_kwh_per_pct` (net-kWh per SoC-punt achter een SoC-behoefte: de mediaan van de nieuwste 7 geldige afgeronde sessies als er minstens 3 geldig zijn en die tussen 0,5x en 1,5x van de ingestelde `ev_battery_kwh` / 100 / `ev_charge_efficiency` ligt, met `need_source` `learned_efficiency`; anders de ingestelde modelwaarde; `null` zonder SoC-behoefte; alleen schaduw, nooit het uitgevoerde plan), `connected_source` (de optie die de verbonden-status bepaalde: `ev_state_entity` of `ev_charger_entity`), `connection_mismatch_s` (seconden dat de laderstatus en de `ev_plug_entity` van de auto zonder onderbreking verschillen; `null` zonder die optie; de laderstatus wint als beide bekend zijn; de autostekker beslist alleen als de lader onbekend is), `source_disagreement` (waar zolang ze verschillen; `null` zonder de optie), `connection_disagreement_s` (dezelfde seconden), `connection_disagreement_flag` (waar boven 1800 s onafgebroken verschil; verdwijnt bij overeenstemming of een onbekende waarde; `null` zonder de optie), `expected_cost_eur` (verwachte kosten van het geplande laden), `registered_kwh_today` (vandaag uit het laadvermogen geïntegreerde energie), `counter_delta_kwh_today` (verandering van de energieteller van de lader vandaag, nooit negatief) en `counter_delta_reason` (waarom die delta `null` is: `energy_entity_unset` of `no_reading_today`; `null` als de delta bekend is). Een onbekende waarde is `null`, nooit 0. In `steering.devices.ev` legt de code `ev.shadow` uit dat de lader toestemming heeft maar de schaduwpoort dicht is. `ev_write` bevat `contract`, een alleen-lezen controle van het Easee-schrijfpad die nooit een service aanroept: `checked`, `service_found` (`easee.set_charger_dynamic_limit` bestaat), `payload_keys_ok` (het schema bevat `device_id`, `current`, `time_to_live`; `null` als het schema onleesbaar is), `missing_keys`, `device_found` (`ev_charger_device` bestaat in het apparaatregister; `false` als niet ingesteld) en `device_is_easee` (`null` zonder apparaat). Een interne fout geeft `checked: false` met `error` (het uitzonderingstype). Het blok is aanwezig zonder laatste schrijfresultaat; `status`, `detail` en `restored_at` verschijnen pas na een schrijfresultaat. `ev_write.evidence` is alleen-lezen en stuurt nooit een schrijfactie: `max_written_a` (hoogste limiet die het EMS schreef), `writes_over_16a` (schrijfacties boven 16 A; blijft 0 met de standaard `ev_max_current_a`, omdat de schrijver op die optie begrenst), `last_written_a`, `last_readback_a` met `readback_at` en `readback_matches_write` (`null` zolang een van beide onbekend is), `ttl_age_min` (minuten sinds de laatste schrijfactie; `null` zonder) en `ttl_min`. De twee tellers overleven een herstart; de terugmelding staat alleen in het geheugen. De integratie noemt alleen de service op laderniveau `easee.set_charger_dynamic_limit`: een permanente test scant elke module op Easee-circuit- of max-current-servicenamen en faalt bij elke treffer. Het `ev_write`-blok bevat altijd `planned_release_failure`: `null`, of `authorization_required` wanneer een vrijgave van een gepland kwartier (de `start`-actie) in de `live`-fase is verstuurd maar de lader 300 seconden later nog `awaiting_authorization` meldde. Het is een blijvende markering (ze blijft staan na latere schrijfacties) en er wordt geen tweede commando verstuurd; ze wordt gewist bij een uit-schrijfactie van de limiet, bij loskoppelen van de kabel, wanneer handmatig laden nu het overneemt of wanneer de fase `live` verlaat.

## Waarom is het boilerplan leeg? (blok `boiler_plan`)

De sensor voor de verwachte boiler leest de rij `boiler_buffer` van het plan. Toont die niets terwijl boilerplanning aan staat, dan zegt het blok `boiler_plan` waarom. `state` is de planningstoestand (`off`, `invalid_options`, `no_temperature_signal`, `legionella_unreachable` of `active`). `reason` is precies een van `planning_off`, `invalid_options`, `no_temperature_signal`, `legionella_unreachable`, `no_solve_yet` (planning is actief maar er is nog geen berekening geweest), `solver_failed` (de laatste berekening eindigde niet met status `ok`), `boiler_not_modelled` (de berekening was ok maar de boiler zit niet in het plan, dus de LP heeft er niets over besloten), `zero_rows` (de boiler zit in het plan maar heeft geen verwarmingskwartier) of `planned`. Alleen bij `planned` zijn `rows` (verwarmingskwartieren), `first_quarter`, `last_quarter` (ISO-starttijden) en `planned_kwh` (elektrische kWh) gevuld; anders zijn ze `null`, nooit nul. `solver_status` is de status van de laatste berekening, of `null` ervoor. Het blok bevat geen entiteits-id's en is alleen-lezen. `boiler_dropped` is `true` als de LP met de boiler onhaalbaar was en de planner nog één keer zonder boiler heeft gerekend, zodat het batterijplan blijft bestaan: `reason` blijft dan `solver_failed`, `solver_status` is `infeasible` (de boilerberekening is niet ok afgerond), het boilerplan van die ronde is leeg en `boiler_dropped_reason` is `boiler_infeasible`; anders is `boiler_dropped` `false` en `boiler_dropped_reason` `null`. `element_peak_cap_dropped` is `true` (met `element_peak_cap_dropped_reason` `legionella_unreachable`) als het legionelladoel bij de gemeten elementpiek onbereikbaar was en het ingestelde vermogen is gebruikt. `input_build_failed` toont de apparaten (`airco`, `boiler`, `ev`, gesorteerd) waarvan de belasting in de laatst opgeloste ronde niet kon worden opgebouwd: een fout bij het bouwen van één apparaat laat alleen dat apparaat uit het plan, de rest (tot en met alleen batterij) wordt gewoon gepland, en er wordt niets naar een apparaat geschreven; het is een lege lijst als niets mislukte of vóór een berekening. Een timeout start deze nieuwe poging nooit, en een probleem dat ook zonder boiler onhaalbaar is blijft onhaalbaar. `settlement_7d` is een samenvatting GEPLAND tegenover GEMETEN van de laatste 7 opgeslagen financedagen, uit de `boiler_settlement` van elke dagrij: `planned_kwh_avg`, `measured_kwh_avg`, `planned_eur_avg`, `measured_eur_avg`, `delta_eur_avg` (gemeten min gepland) en `overlap_kwh_avg`, alleen gemiddeld over de `days_with_coverage` dagen met genoeg kwartieren met plan, meting en prijs (anders allemaal `null`, nooit nul). Elke regel in `days` heeft ook drie alleen-waarnemen-velden over het plan dat die dag opleverde: `ratio` (geplande kWh gedeeld door gemeten kWh, 2 decimalen; `null` als gemeten nul is of ontbreekt of gepland ontbreekt), `dominant_component` (de grootste bewaarde component: `draw`, `losses`, `heat_up` of `legionella_extra`; `null` als de opsplitsing van die dag niet meer bewaard wordt) en `draw_basis` (`basis`, `basis_days`, `confident`, `conversion` van dat plan; eveneens `null`). `ratio_mean` is het rekenkundig gemiddelde van de ratio's per dag over de dagen die er een hebben, niet de som gepland gedeeld door de som gemeten (gepland 5,0/gemeten 2,0 en 3,0/3,0 geven 1,75, gepoold zou 1,6 zijn); `null` zonder zo'n dag. `reasons` telt per redencode de dagen in het venster waarvan de `boiler_settlement` geen dekking heeft (`no_prices`, `no_measured_series`, `no_plan`, `no_coverage` of `error`), en `last_reason` is de reden van de nieuwste zulke dag (`null` zonder); beide zijn labels en komen nooit in een gemiddelde. GEPLAND is het bevroren schaduwplan, GEMETEN de boilermeter, beide tegen de eigen importprijzen van de dag. De referentie is de draaiende automatisering van de eigenaar (`reference`): de cijfers zijn een vergelijking en nooit een besparingsclaim. `days` toont elke dag in het venster, oudste eerst (maximaal 7), met `day` (ISO-datum), `planned_kwh`, `measured_kwh`, `planned_eur`, `measured_eur`, `delta_eur`, `coverage` en `reason`; een waarde die de afrekening mist is `null`, nooit nul, en een dag zonder `boiler_settlement` heeft `reason` `not_settled`. `days` is een lege lijst zonder financedagopslag. Elke dag heeft ook `components`: de energieverdeling van het plan van die dag, bewaard op het dagrecord zodra het plan wordt bevroren, als vaste set getallen (kWh elektriciteit): `draw`, `losses`, `heat_up`, `legionella_extra` en het aandeel `element` en `heat_pump` van de geplande energie. Het is `null` voor een dag die vóór dit veld is opgeslagen of zonder opgeslagen planverdeling, nooit nul. Het is alleen een uitsplitsing voor diagnose en telt nooit mee in een totaal of gemiddelde. Kwartieren waarvan de prijs alleen gemodelleerd is (niet gepubliceerd, bijvoorbeeld morgen voordat de day-ahead-prijzen er zijn) blijven buiten het boilercijfer: hun boilerenergie zit niet in de status, `tomorrow_kwh`, `plan_rows` of de totalen en aandelen van het verwachte huisverbruik (totaal = basis + componenten blijft gelden). De attributen `modelled_price_quarters` en `boiler_kwh_excluded_modelled` (elk met `today` en `tomorrow`) tonen hoeveel kwartieren en hoeveel kWh zijn weggelaten; een volledig gemodelleerde dag toont 0,0, terwijl `null` geen plan betekent. `cost_eur`, `import_kwh` en `export_kwh` zijn de netcijfers van het plan en blijven ongewijzigd, dus bevatten die boilerenergie nog wel. Alleen weergave en verwachting: het boilerschrijfpad en de planner zijn ongewijzigd. `energy_decomposition` splitst de geplande boilerelektriciteit in `draw`, `losses`, `heat_up` en `legionella_extra` (kWh elektriciteit; samen `planned_kwh`) voor `next_24h` (`null` tenzij gepland) en voor `last_settled_day` (`components` is `null` als het plan van die dag niet meer in het geheugen staat). Gewone stappen gebruiken de geleerde warmtepompfactor of de COP; legionella-opwarmstappen en de legionella-extra gebruiken altijd het weerstandselement (rendement 1,0). `draw_basis` noemt de herkomst van de dagelijkse tapping (`override`, `learned`, `median` van de volledige boilerdagen of `default`) en of die `confident` is. Dezelfde lijst `days` bevat `kwh_by_kind`: de gemeten boiler-kWh van de dag, verdeeld in `heat_pump`, `element`, `legionella` en `unknown` (standby), uit de sleutel `boiler_kwh_by_kind` van het financiele dagrecord. Een kwartier binnen een legionella-run telt als `legionella`; de vier samen zijn de gemeten boiler-kWh van de dag en zijn `None` voor dagen van voor deze sleutel. Het is schaduwinformatie: de planner leest het niet.

`boiler_plan.comfort` is `null`, behalve wanneer `plan_reason` `zero_rows` is. Dan legt het het lege plan uit met de zachte comfortinstellingen van de laatste berekening: `comfort_penalty_eur_per_c` (EUR per graad C comforttekort) en `t_comfort_c` (de comfortdoeltemperatuur). `slack_per_quarter` is `null` omdat de planssamenvatting de geplande speling per kwartier niet opslaat. Het blok is alleen-lezen en verandert niets aan het plan.

`boiler_plan.state` en `reason` melden de regelstatus vanuit het resultaat van de schrijver, niet alleen vanuit het plan. Bevat het plan verwarmingsrijen maar heeft de schrijver niets geschreven of geverifieerd, dan is `state` `not_executed` en is `reason` de schrijverstatus (`skipped`, `invalid`, `yield`, `failed`, `timeout` of `verify_failed`), `writer_never_ran` (geen schrijfpoging sinds de start en geen opgeslagen setpoint) of `restored_no_run` (een setpoint is uit de opslag hersteld maar er is sinds de start geen cyclus geweest). Een gesloten toestemming of een modus die niet actief is geeft `skipped` met `writer_detail` `gate_closed` of `mode_not_active`: dat is geen storing. Na een geverifieerde of ongewijzigde schrijfactie is `state` `active` en `reason` `planned`. `plan_reason` bevat altijd de uit het plan afgeleide reden zoals hierboven beschreven (de oude `reason`), en `writer_detail` het detail van het laatste schrijfresultaat, of `null`. De planningstoestanden `off`, `invalid_options`, `no_temperature_signal` en `legionella_unreachable`, en elke planreden anders dan `planned`, blijven ongewijzigd doorgegeven.

Het blok `draw_basis` van de boiler-energieopbouw bevat ook `learned_draw_kwh_el` (de gemeten of geleerde elektrische kWh per dag waar de trek op rust, `null` bij de basis `default`), `planned_draw_kwh_el` (de elektrische energie die de LP aan de dagelijkse trek plus het standverlies besteedt met de gebruikte factor) en `conversion` (`lp_consistent` of `reference_cop`, zie optie `boiler_draw_lp_consistent`). Zonder legionelladag ligt de geplande waarde binnen 5 % van de geleerde waarde.

Het blok `draw_basis` bevat ook `error_feedback`: de gedempte correctie die uit de vastgelegde boilerplanfouten is geleerd. `draw` bevat een fractie per dagtype (`workday`, `weekend`) en per kwartierband van de dag (vier banden), `draw_samples` de dagen achter elke waarde, `heat` de fractie voor de opwarmsnelheid en `heat_samples` de bijbehorende dagen. Een fractie is nul onder `min_samples` dagen; anders is het het voortschrijdend gemiddelde van de relatieve fout maal `gain`, begrensd op `max_correction`. `mode` is `shadow` en `applied` is `false`: de correctie wordt alleen gemeld en het plan gebruikt het ongecorrigeerde trekprofiel en de ongecorrigeerde opwarmsnelheid.

`boiler_plan.readback_capability` toont, los van elke schrijfactie, `service_available`, `temperature_attribute_readable`, `last_read_c` en `last_verify_status` (alles `null` als het niet te lezen is). Alleen lezen. De service is nog niet op hardware bevestigd: zie [Boiler: hardwarebevestiging](boiler-hardware-confirmation.md).

## Wat kost het verwarmen van de boiler per kelvin, per temperatuur? (blok `boiler_heatup_bands`)

Binnen `learning.device_demand`, naast `boiler_thermal`. Het leert de elektrische kWh per kelvin opwarming apart voor verwarmingsruns die helemaal op of onder `split_c` (55 C, band `low`) blijven en runs die erboven beginnen (band `high`). Elke band heeft `heat_kwh_el_per_k`, `episodes` en `confidence` (0 tot 1). Een bandwaarde blijft `null` tot er genoeg runs zijn. Een run die 55 C overschrijdt valt buiten beide banden; hij telt wel mee in de enkele waarde van `boiler_thermal`, die ongewijzigd is. De tanksensor meet de bovenste laag, dus de waarden zijn ruw en het vertrouwen blijft laag. Het boilerplan gebruikt de twee bandwaarden ook: als beide banden een waarde en een vertrouwen van minstens 0,5 hebben, is de extra elektriciteit die het per kelvin boven 55 C rekent `high / low - 1`, begrensd op 0 tot 1. Zonder beide waarden, of bij lager vertrouwen, blijft de standaard van 0,03 per kelvin gelden. De enkele `boiler_thermal`-waarde bepaalt nog steeds de opwarmsnelheid onder de band.

### `boiler_power_levels` (ingesteld tegenover gemeten maximum)

Naast `learning.device_demand` staat `boiler_power_levels`: de geleerde `heat_pump_kw`, `element_kw`, de kwartiertellingen en `element_peak_kw`, plus `quarters_seen`, `quarters_above_split` en `days_seen` (de boilerkwartieren en dagen waaruit de piek is geleerd, de lopende dag meegerekend) en `element_peak_reason` (`learned`, `no_quarter_above_split` bij minder dan 3 kwartieren boven 1,2 kW, of `no_boiler_series`; de opgeslagen piek wordt nooit verlaagd), plus `configured_max_kw` (de instelling voor het boilervermogen), `measured_max_kw` (de gemeten elementpiek, `null` als onbekend), `effective_kw` (het boilervermogen dat de planner hieruit afleidt, vóór de legionellafallback hieronder), `source` (`learned_peak` als `effective_kw` de gemeten piek is, `option` als het de instelling is) en een tekstregel `advice` die `source` volgt. De planning gebruikt het laagste van de instelling en de gemeten piek, maar alleen als die piek boven het warmtepompniveau ligt. Wordt het legionelladoel daardoor onbereikbaar, dan geldt het ingestelde vermogen en blijft de planning actief. De instelling zelf wordt nooit gewijzigd; het advies is alleen tekst. Bij `learned_peak` zegt het dat de gemeten waarde een kwartiergemiddelde is, dat het ogenblikkelijke elementvermogen hoger kan zijn en dat de instelling er niet naar verlaagd moet worden.

Elke vermelding in `learning.device_demand` `devices.<role>` en `resolved.<role>` heeft `kwh_per_day` (de geleerde of bepaalde energie per dag) en `unit` (altijd `kWh/day`, ook als `kwh_per_day` `null` is). `value` blijft bestaan als verouderde alias van `kwh_per_day`; het is een dagenergie in kWh, geen vermogen in kW.


## Wat zouden EV, boiler en batterij samen doen? (`ev_shadow_joint`-blok)

Alleen aanwezig als de optie `ev_shadow_joint_enabled` aan staat. `status` is `ok`, `skipped` (met een `reason`, bijvoorbeeld `not_run` vóór de eerste berekening; bij `reason` `no_ev_spec` noemt de optionele sleutel `ev_reason` de echte EV-oorzaak, bijvoorbeeld `not_connected`, `disabled`, `state_unknown` of `soc_stale`, en ontbreekt die zonder oorzaak) of `failed` (met de foutklasse als `reason` en zonder waarden). Bij `ok` bevat het `shadow_net_cost_eur`, `ev_kwh`, `boiler_kwh`, `battery_charge_kwh`, `battery_discharge_kwh`, `export_kwh`, `dead_band_count`, `battery_to_car_kwh` en `battery_to_car_quarters` (de ontlading boven het huisverbruik zonder EV in EV-kwartieren, kWh en kwartieren; het plan begrenst dit, dus het is 0 tenzij de grens wordt overschreden), `need_source`, `import_limit_kw` en `import_limit_source`. `import_limit_kw` is de netafname-limiet die de berekening kreeg via de optie `ev_grid_import_limit_kw` (`import_limit_source` is dan `option`); zonder die optie is het `null` en de bron `unknown`, en wordt er geen limiet aangenomen. De ontdekte `connection_limit_kw` wordt niet gebruikt. `phase_limit_binding_quarters` is het aantal kwartieren waarin een faserij van het schaduwprobleem bindt; de rijen worden gevuld uit de optie `grid_connection_a_per_phase` (A x 230 V / 1000 kW per fase, drie fasen); zonder die optie is de waarde `null` en wordt er geen fasegrens aangenomen. Boiler en airco tellen volledig mee op elke fase (een expliciete aanname, er is geen fase-optie voor), en het uitgevoerde plan krijgt de fasegrens nooit. `negative_price` telt over de planhorizon `negative_bare_quarters` (marktprijs onder nul), `negative_all_in_quarters` (all-in inkoopprijs onder nul) en `exception_quarters_used` (negatieve all-in kwartieren waarin twee of meer van netlading, EV en boiler het kwartier delen); een teller is `null` als de prijsinvoer niet bekend is. Verder `joint` en `side`: het gezamenlijke plan en het zijplan (goedkoopste kwartieren, zonder batterij en PV) geprijsd op dezelfde prijsreeks, horizon en stap: elk heeft `cost_eur`, `kwh` (netzijde) en `quarters` (laadkwartieren), of `null` met een `unknown_reason` (`no_plan`, `no_price` of `not_computed`), nooit een gok. `assumptions` toont de gedeelde getallen: `charger_efficiency`, `wear_eur_per_dc_kwh`, `stored_energy_value_eur_kwh` en `reserve_floor_pct` (`null` als niet ingesteld). `actual` is de werkelijke lading van de huidige of laatst geregistreerde EV-sessie: `kwh`, `cost_eur`, `quarters` (laadkwartieren) en `cost_basis`. De kWh komen van de energieteller-rol als die leesbaar is, anders van het geïntegreerde vermogen van de sessie als de vermogenssensor vers is. `cost_eur` weegt de marktprijs van elk sessiekwartier met de kWh die in dat kwartier zijn geladen, uit de energie per kwartier die de sessie heeft opgeslagen (`quarter_kwh`); komen de kWh van de energieteller, dan schaalt het tellertotaal die gewichten per kwartier. `cost_basis` zegt hoe de kosten zijn bepaald: `weighted` voor die naar kWh gewogen som, of `average_fallback` voor oudere sessies zonder opgeslagen energie per kwartier (en laadruns langer dan 96 kwartieren), waarbij `cost_eur` die kWh maal de gemiddelde marktprijs van de sessiekwartieren is. `cost_eur` is `null` als een kwartier geen prijs heeft, en `cost_basis` is dan ook `null`. Zijn de kWh niet te weten, dan zijn de cijfers `null` en is `unknown_reason` een van `no_energy_counter` (geen teller en geen vers vermogen), `power_sensor_stale` (geen teller en de vermogenssensor is verouderd; de verouderingsregel zelf is ongewijzigd), `no_session`, `no_ev_spec` of `recognition_not_ok` (de gezamenlijke berekening is om die reden overgeslagen en het lezen van de gemeten lading mislukte; is de lading leesbaar, dan meldt een `skipped`-blok de gemeten sessielading net als een `ok`-blok) of `joint_not_run` (het blok ontbreekt of is `failed`, dus `actual` wordt niet berekend). `actual` is alleen-lezen. Elke afgesloten EV-sessie zet ook één rij gepland-versus-gemeten (`ev`, kWh en prijs, één rij per sessie, op het kwartier van de start, redenen `no_plan` / `no_actual`) in het schaduwlogboek. De twee plannen verschillen bewust (het zijplan negeert PV en batterij): lees de cijfers als twee prijzen voor dezelfde lading, niet als besparing. Het is een tweede, alleen-lezen berekening naast het uitgevoerde plan: het verandert `planned_net_cost` en alle regelwaarden nooit. Staat de stoptijd laden aan (`ev_charge_stop_enabled`, standaard uit; tijd standaard `02:30`, optie `ev_charge_stop_time`), dan bevat een `ok`-blok ook `stop_time_local` (`HH:MM`) en `stop_shortfall_kwh` (kWh die de stoptijd van de haalbare behoefte afhaalt; beide `null` als de grens uit staat). Het `ok`-blok bevat ook `boiler_ordering_extra_eur` (EUR per nacht: kosten van het plan met de boiler vóór het eerste autokwartier minus hetzelfde probleem zonder die volgorde; `null` zonder boiler of als die tweede berekening mislukt) en `boiler_ordering_relaxed` (`true` als de volgorde onhaalbaar was en is losgelaten terwijl de regel één verbruiker per kwartier blijft; `null` zonder volgorde). Alleen schaduw: het uitgevoerde plan gebruikt de volgorde nooit.


### Overschrijdt het uitgevoerde plan de afnamelimiet? (`ev_executed_import`-blok)

Een zusterblok van `ev_shadow_joint`, aanwezig zodra er een plan is berekend (ook als `ev_shadow_joint_enabled` uit staat). Alleen-lezen en schrijft niets. Het uitgevoerde probleem draagt de effectieve importlimiet als plafond in elke EV-stage; `cap_applied` is `true` als dat zo is `ev_load_deducted_kw` is het gemeten autovermogen dat van het plafond af gaat zolang de EV buiten het plan valt (stage uit of schaduw, auto laadt, recente meting; anders 0). `cap_dropped` is `true` als het plan alleen via een laatste-redmiddel-poging zonder plafond kon worden opgelost (weggelaten apparaat `import_limit`). `series` is de netafname van het uitgevoerde plan per kwartierstap in kW (`series_unit` is `kW per quarter-step`, `source` is `executed_plan`). In schaduwmodus bevat die afname het huis en het netladen van de batterij, maar niet de EV; `binding` betekent dus niet dat de EV de overschrijding veroorzaakt. `limit_kw` is de effectieve importlimiet (de kleinste van `ev_grid_import_limit_kw` en de limiet afgeleid van `grid_connection_a_per_phase`); `quarters_over` en `max_excess_kw` tellen de kwartieren erboven. `status` is, de eerste die past: `no_limit` (geen limiet), `no_shadow` (de schaduwberekening is niet gebouwd; `cause` is `option_off`, `recognition_not_ok` of `no_ev_spec`; de uitgevoerde cijfers staan er wel), `infeasible` (de schaduwberekening faalde met de limiet; de `reason` wordt ongewijzigd doorgegeven en kan ook van een faserij komen), `binding` (de limiet zou het uitgevoerde plan begrenzen) of `ok`.

## Overgeslagen flex-terugtelling bij onvolwassen leerbuckets (`load_components`)

Als flexibele submeters (airco, boiler) zijn geclassificeerd, leert de leerder op basislast
en telt de planner de rolgemiddelden er weer bij op. Een leerbucket met minder dan 8
samples (zowel de dag-van-de-week- als de werkdag/weekend-bucket) geeft nog het
ongecorrigeerde totaal terug, dat die rollen al bevat; voor zulke kwartieren wordt de
terugtelling overgeslagen. Volwassen buckets behouden de terugtelling ongewijzigd.

`forecast_history.provenance.load_components.addback_skipped_immature` toont hoe vaak dat
gebeurt: `quarters` en `kwh` voor het huidige plan (de terugtelling die niet is opgeteld) en
`per_day`, een blijvende teller per lokale dag met de unieke kwartieren en kWh (een later
plan overschrijft hetzelfde kwartier, dus een dag telt nooit dubbel). De teller overleeft
een herstart en een wissel van de lastbasis en bewaart de laatste 7 dagen.

## Verbruiksvoorspelling sinds installatie (`load_forecast_metric.since_install`)

Altijd aanwezig in `load_forecast_metric`, alleen-lezen. Het beoordeelt de verbruiksvoorspelling vanaf een vaste start, 2027-01-02 00:00 in de tijdzone van Home Assistant, zonder eerdere kwartieren mee te tellen (de feestdagen vertekenen het verbruik). Velden: `installed_version` (de `version` uit `manifest.json`), `started_at` (die vaste start als UTC-moment), `quarters` (gescoorde kwartieren uitgegeven op of na `started_at`), `bias_pct` (100 x (som champion - som werkelijk) / som werkelijk; `null` als de werkelijke som 0 is), `mae_kwh` (gemiddelde absolute fout per kwartier), `mae_pct_of_mean` (die fout als percentage van het gemiddelde werkelijke kwartier) en `status`. Het werkelijke verbruik is de basislast (EV en flexibele rollen eruit), ook bij installaties met flexibele rollen. `status` is `insufficient` onder 24 kwartieren (6 uur; de cijfers worden nog getoond), `ok` vanaf 24 kwartieren en `unknown` (alle cijfers `null`) als `started_at` ontbreekt.

Herstartregel: de gescoorde kwartieren worden opgeslagen in de runtime-opslag (sectie `load_since_install`) en overleven een herstart; `started_at` verschuift niet. Kwartieren vóór de vaste start worden nooit meegeteld. Er worden hooguit 672 kwartieren (7 dagen) bewaard.

## Welke lastbron gebruikte het plan? (`load_components.load_source`)

`forecast_history.provenance.load_components.load_source` noemt de lastreeks waarop het laatste plan is gebouwd. Het veld is altijd aanwezig en alleen-lezen. De veldnamen en waarden zijn stabiel. Sleutels:

- `source`: `weather` (weergestuurde last), `learned` (het geleerde lastmodel) of `legacy` (de oude basisprognose). Vóór de eerste planverversing is het `null`.
- `fallback_reason`: dezelfde waarde als `load_components.fallback_reason` (de laatste samenstellingsterugval).
- `promotion_gate_switched`: of de weerpromotiepoort is omgeschakeld (`true` of `false`); `null` als de geleerde staat of de poort niet gelezen kan worden.

De `source` en `plan_source` van de plannersensoren noemen de planner (`lp`), niet de lastbron: gebruik dit veld daarvoor.

Daarnaast koppelt `load_components.weather_addback_shadow_kwh_per_day` elke lokale dag (ISO-datum) aan de kWh die het weerverbruik zou terugtellen voor de gemeten maar niet gemodelleerde airco- en uitstelbare rollen. Dit wordt altijd in de schaduw berekend, ook als de optie `weather_load_add_back_flex` (standaard uit) uit staat. Vóór de eerste weerverbruiksrun is het een leeg object.

Daarnaast splitst `load_components.weather_addback_shadow_by_role_kwh_per_day` dezelfde schaduw per rol als `{rol: {dag: kWh}}` voor `airco` en `deferrable`; per dag tellen de rollen op tot `weather_addback_shadow_kwh_per_day`, dat zijn vorm behoudt. Vóór de eerste run is het een leeg object. `load_components.deferrable_expectation` geeft de verwachte uitstelbare kWh voor de rest van vandaag en voor morgen (`today_kwh`, `tomorrow_kwh`, `null` zonder uitstelbare historie) en het aantal geleerde dagen (`sample_days`), uit hetzelfde historiegemiddelde als de verwachte-airco-sensor. Alleen ter weergave en geen onderdeel van een totaal.

## Wat er níet in de diagnostiek staat

Geen inloggegevens (geredigeerd in het `entry`-blok), geen volledige leergeschiedenis, en geen prijsreeksen. Het `price`-blok
bevat de aantallen, de dekking, de horizon en waarom de volgende dag eventueel ontbreekt —
maar nooit de reeks zelf.

---

## Verder lezen

[Problemen oplossen](troubleshooting.md) · [Sensoren en entiteiten](entities.md) ·
[Hoe werkt Alpha EMS?](how-it-works.md)

## Is het tarief van volgend jaar gereed?

Het `price`-blok bevat een `tariff_status_check`-blok naast `tariff_gate`. Eén keer per
lokale dag (en één keer bij het opstarten) controleert de integratie in de meegeleverde
registry het profiel van de actieve leverancier voor het volgende kalenderjaar (lokaal
jaar + 1; op 1 januari schuift het naar het jaar erna). Er is geen netwerk nodig, het
werkt ook met de optie voor het bijwerken van de registry op afstand uit, en het maakt
geen reparatiemelding of notificatie aan. Het blok bevat `checked_local_date`, `year`,
`supplier_id`, `contract_id`, `profile_status` (`ready`, `no_profile` of `no_supplier`),
`missing_kinds`, `unconfirmed_kinds`, `condition_pending_kinds`, `statutory_status` (status per
wettelijk veld), `next_year_ready` en `next_year_block_reason` (`none`, `kind_missing`,
`kind_unconfirmed` of `profile_unconfirmed`; de eerste die geldt wint; alleen onbevestigde wettelijke velden laten het `none`).
`next_year_ready` is onwaar zolang het profiel van volgend jaar zelf onbevestigd is. `condition_pending_kinds` is het deel van
`unconfirmed_kinds` waarvan de cataloguswaarde bevestigd is maar de gebruikersvoorwaarde (bijv. een
terugleverbonus) niet; bevestig je de voorwaarde, dan verdwijnt de soort uit beide lijsten. Het toont alleen namen, nooit bedragen. Voordat de eerste controle
gedraaid heeft is het hele blok `null`.

Het `price`-blok bevat ook `tariff_status_check_all`: dezelfde controle voor elk
leverancierscontract in de catalogus, niet alleen het actieve, berekend samen met
`tariff_status_check`. Het is een lijst met per contract `supplier_id`, `contract_id`,
`profile_status` (`ready` of `no_profile`), `missing_kinds`, `unconfirmed_kinds`, `condition_pending_kinds`,
`next_year_ready` en `next_year_block_reason` (zelfde waarden). Een contract zonder profiel voor volgend jaar is `no_profile` en nooit
gereed. Alleen namen, nooit bedragen; vóór de eerste controle is het `null`.

### Prijsbewaking en laatste herplanning

Het `price`-blok bevat een `watch`-blok naast `tariff_gate`. Het toont of Alpha EMS een
prijsupdate zag en wat het ermee deed: `last_price_update_seen_at` (tijdzonebewust moment
van de laatste prijsgebeurtenis), `last_signature` (een controlegetal van de bewaakte
prijsdagen, nooit een prijs), `watched_entities`, `events_seen` en
`events_ignored_identical` (gebeurtenissen zonder prijswijziging). Vóór de eerste
gebeurtenis zijn de tijden `null` en de tellers `0`.

Het `ems_shadow`-blok bevat een `last_replan`-blok naast `last_trigger`: `trigger` en
`reason` (de planneroorzaak, bijvoorbeeld `price_set`, `quarter`, `initial` of `season`),
`at` (wanneer de herplanning liep) en `price_event_to_replan_seconds` (seconden van de
prijsgebeurtenis tot de herplanning; alleen gezet bij een `price_set`-herplanning, anders
`null`). Alleen diagnostiek: geen entiteit en geen notificatie. Het blok bevat ook een
`last_failure`-blok met de laatste ronde zonder plan: `at`, `status` (`skipped`, `timeout`,
`infeasible`, `error` of `no_solver`), `reason` en `input_reason`, plus `price_state` (`none`) bij een `no_prices`-skip. Het is `null` als sinds de
start geen ronde mislukte en blijft staan als latere rondes slagen.

`ems_shadow.shadow_evidence` bevat ook `recognition_evaluated` (`false` tot de eerste
AlphaESS-herkenningsrun; daarna `true`) en, zodra beoordeeld, `recognition_failed_checks`:
een lijst `{name, detail}` per mislukte herkenningscontrole (bijvoorbeeld `helpers_present`
met het aantal ontbrekende helpers, of `select_options` met de reden). De lijst is leeg als
geen enkele controle mislukte. Alleen diagnose: `recognition_ok`, de teller en de poorten
blijven ongewijzigd.

### Boilereigenaarschap in `steering.devices.boiler`

Naast de algemene apparaatvelden heeft het `boiler`-item een `ownership`-object (alleen lezen, er wordt niets geschreven): `owner` (`ems`, of `external` zolang een toegevingsvenster open staat omdat een andere schrijver de setpoint wijzigde), `yield_until` (ISO-tijdstip waarop het toegevingsvenster eindigt; `null` zonder venster; een verlopen venster toont nog zijn tijd maar `owner` is `ems`) en `last_status` en `last_reason` (status en reden van de laatste boilerschrijfactie, bijvoorbeeld `skipped` en `external_change`; `null` vóór de eerste schrijfactie). Andere apparaten hebben geen `ownership`-object.

## Wordt de batterijlading tegengehouden door de netimportlimiet? (`grid_import_guard`)

Alleen aanwezig zolang er een effectieve netimportlimiet bestaat (de aansluitgrootte of `ev_grid_import_limit_kw`, de kleinste van de twee). Sleutels: `limit_kw`, `non_battery_import_kw` (huisverbruik min PV, dus auto en boiler tellen alleen mee als je huisverbruiksensor ze bevat), `measured_import_kw` (de netmeting), `allowed_charge_kw` (limiet min de import zonder batterij, nooit onder 0), `reduction_kw` (hoeveel van de gevraagde lading de bewaker afsneed; `null` als hij niet bond) en `limited` (waar als de laatste laadbeslissing is afgesneden). Met de optionele fasesensoren toont het ook `phase_limit_kw`, `phase_import_kw` en, als een fase de strengste is, `binding_phase` (1 tot 3). Een afsnijding staat als `limited_by: grid_import_limit`; de exportgrens houdt `grid_limit`. De bewaker leest de momentane meter, dus een last die halverwege een cyclus aanslaat wordt in de volgende tick opgevangen. Hij schrijft geen omvormerinstelling.

## Wat heeft Alpha EMS recent gepubliceerd? (`plan_publications`)

Het topniveau-blok `plan_publications` toont de nieuwste gepubliceerde plandoelen en de planrijen van de laatste publicatie, zodat een replay uit één download gevoed kan worden. Het is een begrensd logboek in het geheugen (alleen opnemen): na een herstart leeg tot de volgende publicatie, en het verandert niets aan planning of aansturing. Kan het niet gelezen worden, dan toont het `available: false` met een `reason`. Het blok meldt ook `totals` (laad- en ontlaad-kWh van de doelen en van de planrijen, en hun verschil) en elke planrij heeft `clamp_reason` en `battery_kwh_unclamped`, die aangeven wat de rij na de LP-berekening herschreef (`max_soc`, `dwell_shift`, `floor_hold`, `reserve_hold`, `financial_cap`); beide zijn null voor een ongewijzigde rij en geen van beide telt mee in de digest. Vaste veldnamen: [`docs/ems-ng/PLAN_PUBLICATIONS_FIELDS.md`](../ems-ng/PLAN_PUBLICATIONS_FIELDS.md).

`window_plans` bewaart per UTC-venster van 4 uur (start op uur 0, 4, 8, ...) het eerste plan dat in dat venster is gepubliceerd: `window_start`, `at`, `digest`, `basis` (`ac`; de gemeten batterijwaarde is DC), `quarters_kwh` (geplande batterij-kWh van de volgende 16 kwartieren, positief = laden) en `sum_kwh`. Een latere herplanning in hetzelfde venster overschrijft dit niet, en een venster zonder publicatie met planrijen ontbreekt. Er blijven maximaal 12 vensters bewaard; `persisted` is `false`, dus een herstart leegt de lijst. Het is een vastlegging om gepland met uitgevoerd over een venster te vergelijken en wordt nooit teruggelezen in de planning.

## Waarom heeft de terugverdiensensor nog te weinig historie? (`payback_window`)

Het blok `payback_window` somt elke meegetelde verzegelde batterijdag in het terugverdienvenster op (alleen diagnostiek; het terugverdiencijfer, het verzegelen en het plan veranderen niet). Het volgt hetzelfde batterijapparaat, hetzelfde aankoopdatumfilter en hetzelfde meelopende venster als `sensor.alpha_ems_manager_payback_battery`. Blokvelden: `days`, `sample_days`, `complete_days` (gelijk aan `sample_days`, de dagen die voor de terugverdientijd tellen, hooguit het meelopende venster van 90 dagen: minstens 95% meetdekking, `1 - incomplete_minutes / 1440`, en geen `unpriced_quarter`-minuut; een zomertijddag wordt benaderd met 1440 minuten), `needed_days` en `invested_on` (de gebruikte aankoopdatum, of `null`). Elk item van `days` heeft `date`, `complete`, `incomplete_minutes`, `covered_share` (gemeten deel van de dag), `counts_for_payback` en `reasons`. Het ontbrekende deel van een meegetelde dag wordt niet aangevuld: het meelopende gemiddelde is de som van de gerealiseerde euro's van de meegetelde dagen gedeeld door de som van hun `covered_share`, dus een dag van 96% weegt 0,96 dag. De gerealiseerde euro's van een dag met gat bevatten de gemeten besparing en slijtage inclusief de geschatte ontlading in het gat. `reasons` zijn minuten per oorzaak en is `{}` voor een volledige dag: `measurement_gap` (verloren stromen of ouder dan de maximale stroomkloof, herstarts inbegrepen), `before_first_refresh` (het deel van de eerste lokale dag vóór de eerste verversing van een verse installatie), `unpriced_quarter` (een kwartier zonder bekende prijs) en `unattributed` (minuten zonder vastgelegde oorzaak, bijvoorbeeld een dag die vóór dit veld is verzegeld, of het restant als de vastgelegde oorzaken lager zijn dan `incomplete_minutes`). Kan het blok niet gebouwd worden, dan staat er een `error`-item.

De top-level sleutel `export_row_trace` is een schaduwrecord (het wijzigt nooit een gepubliceerd doel of een beslissing). Exporteert de plan-stap van het lopende kwartier, dan staat erin wat er met de rij van dat kwartier gebeurde: `row_class` is `absent` (geen rij voor het kwartier), `modelled_price` (rij niet uitvoerbaar gemarkeerd omdat de prijs gemodelleerd is), `leading_run` (uitvoerbare exportrij afgekapt omdat ze niet in het eerste aaneengesloten blok zit), `not_executable` (andere reden, zie `hold_reason`) of `none` (als uitvoerbare exportrij gepubliceerd). De overige velden zijn `not_executable`, `hold_reason`, `quarter_decision` (de reden van de bevroren kwartierbeslissing), `commanded_battery_kw` en `quarter_start`. De sleutel is `null` als het plan in het lopende kwartier niet exporteert of er geen live plan draait.

## Is een lege sensor verwacht of een storing? (`sensor_states`-blok)

Het `sensor_states`-blok somt elke sensor van deze integratie op waarvan de status onbekend (`None`) of niet beschikbaar is. Het is alleen-lezen: het verandert geen sensor en geen gedrag. `sensors` koppelt de sensorsleutel aan `reason` (dezelfde code als het platte attribuut `unavailable_reason` van de sensor, of `null` zonder code) en `classification`. `counts` bevat het aantal vermeldingen per klasse (`expected_empty` en `fault`). Het blok bevat alleen sensorsleutels, redencodes en klassen: geen entiteits-id's en geen waarden. Sleutels van de standaard uitgeschakelde dubbele sensoren (`measured_load_so_far`, `economic_value`, `ng_destination_explanation`, #5314) worden overgeslagen, zodat een uitgeschakelde entiteit nooit wordt gemeld (de `ng_destination_explanation`-rijen hieronder blijven ter referentie).

| Sensoren | Redencode | Klasse |
|---|---|---|
| Terugverdiensensoren (batterij, boiler, PV, warmtepomp, totaal) | `insufficient_history` | `expected_empty` |
| Terugverdiensensoren | elke andere code | `fault` |
| EV-plansensoren en de verwachte EV-sensoren | `not_connected`, `ev_shadow_only`, `pattern_unreliable`, `too_few_sessions` | `expected_empty` |
| Verwachte airco-sensoren | `no_airco_history` | `expected_empty` |
| EV-plansensoren | `not_configured` | `expected_empty` |
| EV-plansensoren en de verwachte EV-sensoren | `charger_no_data` | `fault` |
| EV-plansensoren | `not_planned` | `expected_empty` zolang de EV niet is aangesloten of de EV-regelfase `shadow` is, anders `fault` |
| `ng_destination_explanation` | `shadow_joint_pending`, `recognition_not_ok`, `no_ev_spec` | `expected_empty` |
| `ng_destination_explanation` | `destination_explanation_missing`, `shadow_joint_failed` | `fault` |
| Boilerplansensor (`expected_boiler`) | `not_planned`, `not_configured` | `expected_empty` |
| Betrouwbaarheidssensor verwachting (`forecast_reliability`) | `too_few_samples`, `no_challenger_forecast` | `expected_empty` |
| Boilerplansensor | `invalid_options`, `no_temperature_signal`, `legionella_unreachable`, elke andere code, of geen code | `fault` |
| Elke andere sensor (ook `boiler_legionella_next`) | elke code, of geen code | `fault` |
| Elke sensor | status `unavailable` | `fault` |

Elke andere reden bij de betrouwbaarheidssensor verwachting blijft een `fault`. Een code die niet in de lijst staat is een `fault`. Een boilerplansensor met een mislukte statuslezing meldt ook `not_planned` en valt dus onder `expected_empty`; de leesfout wordt elders gelogd en de boiler blijft in shadow. De drie `input_button.alphaess_helper_*`-knoppen zijn geen sensoren van deze integratie en staan er niet in.

Heeft een terugverdiensensor geen waarde door te weinig historie, dan blijft de status onbekend (een numerieke sensor met eenheid kan geen tekst tonen) en heeft hij `history_status: insufficient_history`, `history_days_collected` (de getelde volledige dagen, gelijk aan `sample_days`) en `history_days_needed` (het minimum, gelijk aan `needed_days`). Dezelfde attributen staan er als alleen `payback_seasonal_reason` gelijk is aan `insufficient_history`. Een terugverdiensensor met een getal heeft ze niet. Dezelfde status voegt `complete_days` (gelijk aan `sample_days`) en `incomplete_day_details` toe: maximaal de laatste 31 verzegelde dagen met ontbrekende minuten, elk `{date, incomplete_minutes, reason, counts_for_payback}`. `reason` is de hoofdoorzaak (`measurement_gap`, `before_first_refresh`, `unpriced_quarter` of `unattributed`) en `counts_for_payback` is voor elke genoemde dag onwaar. De beleggingskaart toont "x van 30 volledige dagen" en het aantal per oorzaak (alleen weergave).

## Hoe beoordeel ik de oude tegenover de nieuwe hold-regel? (`hold_gate_comparison`-blok)

Het blok vergelijkt, alleen lezen, de oude hold-waarde (som van de per-kwartier-begrenzing) met de nieuwe cumulatieve (optie `hold_value_cumulative`). Met de optie uit meldt het `available: false` en legt het niets vast. Met de optie aan toont `latest_decisions` de laatste hold-poortbeslissingen: `ts`, `old_value_eur`, `new_value_eur`, `threshold_eur` (de schrijfdrempel van 0,02 EUR), `old` en `new` (elk met `write`, `worthy` en `worthy_hypothetical`), `worthy_real`, `differs`, `driver`, `outcome` en `reason` en het fysieke resultaat `reserve_readback_pct`, `discharge_w_max` en `soc_pct_min`. Elk besluit heeft ook `hold_level_pct` (het reserveniveau dat de hold schreef, `null` bij dagen van vóór dit veld) en `discharge_kwh` (ontlading die voor die hold is geteld). `driver` is `none` als er niets is geschreven, `old` als de oude regel ook had geschreven en `new` als alleen de nieuwe regel de schrijfactie doorlaat. `outcome` is `written` (de poort liet door en de reserve is geschreven), `refused` (de poort weigerde de hold: `reason` is `hold_last_slot_reserved` of `hold_budget_spent`), `skipped` (de schrijfpoort sloeg hem over: `reason` is `hold_too_short`, `hold_below_min_benefit` of `hold_benefit_unknown`) of `no_write_needed` (de hold staat al: `reason` is `null`). Geweigerde en no-write-rijen worden één keer per venster en reden vastgelegd, niet bij elke verversing, en krijgen geen fysieke samples. Dagen die vóór deze sleutels zijn opgeslagen hebben geen `outcome` en `reason`. Elk besluit heeft ook `hysteresis_held`: `true` als de hold alleen door de hysterese van de optie `financial_hold_hysteresis` waardig was voor de laatste planslot (het voordeel bleef op EUR 0,05 of meer nadat de hold in hetzelfde venster EUR 0,10 had bereikt), anders `false` (altijd `false` met die optie uit). De fysieke velden komen van de 1 s-sampler (optie `execution_post_stop_peak_shadow`); zonder die blijven ze `null`, nooit 0. `today` en `recent_days` bevatten één record per lokale dag: `decisions`, `differing` (oude en nieuwe uitkomst verschillen), `settled_old_eur` en `settled_new_eur` (de afgerekende holds van de dag uit de hold-afrekening, door `settle_hold` gewaardeerd met dezelfde prijzen, slijtage en rendement: de oude regel op de hele holdhoeveelheid, de nieuwe regel op de hoeveelheid die het cumulatieve budget overlaat; `null` zolang geen hold van de dag is afgerekend, met `settled_holds` en `unsettled_holds` als aantallen), `discharge_kwh_hold` (ontlading terwijl een uitgevoerde hold open staat, de reserve-uitlezing op of boven het holdniveau min 1 pp ligt en de reserve bindt, dus op of boven de SoC min 1 pp; onbekende uitlezing of SoC en de eerste 60 s van een hold tellen als hold), `discharge_kwh_above_reserve` (ontlading in een open holdvenster terwijl de reserve meer dan 1 pp onder de SoC ligt, dus de reserve bond niet; telt niet mee voor de vlag; `0` bij dagen van vóór dit veld), `discharge_kwh_gap` (ontlading in een nog open venster nadat de reserve was vrijgegeven, dus geen holdontlading), `discharge_kwh_hold_peak` (de grootste ontlading van één hold van de dag; `null` bij dagen van vóór dit veld) en `flags`. Het venster sluit zodra een financiële hold eindigt. De vlaggen zijn `below_reserve` (een minuut met SoC onder de actieve reserve), `soc_at_or_below_protection` (SoC op of onder 10 %), `hold_discharge_above_leak` (ontlading van één enkele uitgevoerde hold, `discharge_kwh_hold_peak`, boven de lekdrempel van 0,1 kWh; de dagsom `discharge_kwh_hold` is alleen informatief en is de terugval voor dagen van vóór de piek) en `new_rule_worse` (de nieuwe regel kwam meer dan EUR 0,10 lager uit dan de oude). Een vlag is `null` als de invoer onbekend is. De dagrecords blijven 60 dagen bewaard en overleven een herstart. Alleen diagnose: geen schrijfactie, geen melding en geen entiteit.

## Terugdraaicriteria voor `hold_value_cumulative` (D-0552)

De optie `hold_value_cumulative` gaat direct uit bij ÉÉN van de vijf onderstaande criteria. Elke rij noemt het diagnosticaveld dat het laat zien. Een afwijking van ±20 % in de verbruiksvoorspelling op 31-12 en 1-1 is geen trigger (D-0579).

| # | Criterium: de optie gaat direct uit bij | Diagnosticaveld |
| --- | --- | --- |
| 1 | Eén minuut onder de noodreserve of de 10 %-grens | `hold_gate_comparison`-vlaggen `below_reserve` en `soc_at_or_below_protection` (`today` en `recent_days`); het `write_budget_shadow`-cijfer `reserve_or_floor_violations` (verwacht 0) |
| 2 | Ontlading tijdens een uitgevoerde hold die aan het nieuwe cumulatieve pad is toe te schrijven | `hold_gate_comparison`-vlag `hold_discharge_above_leak` (per hold beoordeeld: `discharge_kwh_hold_peak`; `discharge_kwh_hold`, `discharge_kwh_gap` en `discharge_kwh_above_reserve` zijn informatief), en het `write_budget_shadow`-cijfer `hold_discharge_violations` (verwacht 0) |
| 3 | Een dagresultaat van de nieuwe regel meer dan EUR 0,10 slechter dan de oude regel, of een foute hold-beslissing | `hold_gate_comparison`-vlag `new_rule_worse` (`settled_old_eur` min `settled_new_eur` boven EUR 0,10), de teller `differing` en `latest_decisions` (`differs`, `driver`, `outcome`, `reason`), en het blok `hold_value_shadow` |
| 4 | Een gemiste laad- of ontlaadactie | `dispatch_gap_records` en de `missed_execution_eur` van de dag met `finance_days.recurring_faults`; er is geen aparte vlag voor een gemiste actie, dus dit wordt beoordeeld uit het plan- en uitvoeringsbewijs |
| 5 | Een nieuwe fout- of waarschuwingsregel van het nieuwe pad | `log_summary` (aantallen en de laatste gemaskeerde meldingen van het log van de integratie) |

Criteria 1 tot en met 3 zijn vlaggen en tellers van de dagrecords; lees `null` als onbekend, niet als in orde. Criteria 4 en 5 vragen een vergelijking met de dagen voordat de optie aanging.

## Geen kwartier geopend voor een gepubliceerde netlading

**Waarom startte een geplande netlading niets?** Als een gepubliceerd, uitvoerbaar grid_charge-doel het huidige tijdstip dekt maar er geen kwartier open is, dragen de controlegebeurtenissen (`branch: refresh`) en de dispatch-gaprecords (`kind: quarter_not_opened`) de benoemde reden `quarter_not_opened`, met plan-id, venster en SoC. Het kale token `legacy_charge_arm_not_executable` (en `no_commands` in het veiligheidsbesluit) wordt nog steeds vastgelegd; de nieuwe reden komt erbij, zodat bestaande lezers blijven werken. De optie `named_refusal_no_open_quarter` (pagina *Handel en accu-economie*) zet het extra record uit. Mode: on by default, als diagnose; niets hier verandert een schrijfactie.

## Waarom is een kleine netlading bij een bijna volle accu niet gepland?

**Waarom staat een geplande netlaadkwartier als hold met `grid_charge_below_headroom`?** Met de optie `plan_rows_suppress_charge_near_full` aan (pagina *Regelmodus en toestemmingen*; Mode: off by default) maken de planreeks (`lp_series`-rijen, veld `reason`) en de gepubliceerde rijen van een grid_charge-rij van hoogstens 0,5 kWh, of met meer netenergie dan de ruimte, een hold zolang de ruimte in de accu 1,0 kWh of minder is, en houden dat vol tot 1,25 kWh. Met de optie uit komt deze reden nooit voor.

## Welke invoer gebruikte het EV-plan? (`ev_plan_inputs`-blok)

`ev_plan_inputs.days` toont, nieuwste eerst, per plandag een record (de laatste 7 dagen, in het geheugen): `audi_soc_pct`, `plugged_in`, `wanted_soc_pct`, `available_min` en `learned_avg_kwh`. Elk heeft `value`, `source` en `reason`. Ontbrekende invoer heeft `value` null, `source` `none` en een benoemde `reason` (bijvoorbeeld `soc_unavailable`, `no_soc_entity`, `plug_state_unknown`, `no_learned_sessions` of de planreden); nooit 0. `learned_avg_kwh` (bron `ev_sessions`) is het geleerde gemiddelde dagverbruik, alleen ter vergelijking vastgelegd: het bepaalt nooit de geplande EV-lading (`learned_average_leads` is in het uitgevoerde plan altijd false). `days_recorded` telt de dagen. Alleen rapportage: geen plan-, batterij- of laadpaalgedrag gebruikt het.
