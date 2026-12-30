🇳🇱 **Nederlands** | 🇬🇧 [English](../en/ev-charging.md)

# EV-laden

Alpha EMS kan het laden van één elektrische auto samen met de thuisbatterij plannen en
(alleen als jij dat toestaat) de lader schakelen. Deze pagina legt de instelling uit, hoe het
plan wordt gemaakt, hoe laden samenhangt met een stroomstoring, de schakelaar Nu laden en de
veiligheidspoorten. Alle entiteit-id's hieronder zijn voorbeelden.

---

## Overzicht

EV-laden is een flexibele belasting: de planner schuift het naar de goedkoopste kwartieren
vóór het vertrektijdstip, gebruikt zonne-overschot waar dat kan en laat het nooit de reserve
leegtrekken die de batterij voor een storing vasthoudt. Alles staat **standaard uit**.
Plannen is een aparte toestemming naast sturen, en geen van beide impliceert de ander.

---

## Configuratie

Open de opties van de integratie en ga naar de EV-pagina's. Er wordt niets opgeslagen tot je
een pagina bewaart, dus bestaande installaties blijven ongewijzigd werken.

| Instelling | Sleutel | Betekenis |
|---|---|---|
| EV-laden plannen | `ev_planning_enabled` | Zet plannen aan. Standaard uit. |
| Kabel-aangesloten-entiteit | `ev_charger_entity` | Vertelt Alpha EMS of de auto aangesloten is. |
| Laadvermogensensor | `ev_power_entity` | Gemeten laadvermogen, bijvoorbeeld `sensor.charger_power`. |
| SoC-sensor van de auto | `ev_soc_entity` | Laadtoestand van de auto, in procenten. |
| Netto accugrootte | `ev_battery_kwh` | Bruikbare accucapaciteit in kWh. |
| Minimale SoC | `ev_min_soc` | De lading die je bij vertrek altijd wilt (harde ondergrens, standaard 20 %). |
| Doel-SoC | `ev_target_soc` | De lading die je bij vertrek graag wilt (zacht doel, standaard 80 %). |
| Laadlimiet-sensor auto | `ev_charge_limit_entity` | Optionele number of sensor van de auto-integratie met de eigen laadlimiet van de auto (procent; een waarde van 1 of lager zonder `%`-eenheid geldt als fractie; boven 100 wordt 100). Als die leesbaar is, is dit het doel-laadniveau, dus per sessie hoef je niets in te stellen. Is hij ingesteld maar onleesbaar, dan geldt `ev_target_soc` en is de planreden `car_limit_unavailable`. Alleen lezen: er wordt nooit iets naar de auto geschreven. |
| Doel gebruiken i.p.v. autolimiet | `ev_target_soc_override` | Standaard uit. Als dit aan staat, wint `ev_target_soc` van de autolimiet. |
| Laadvenster | `ev_window_start`, `ev_window_end` | Optionele lokale tijden. Zijn beide ingesteld, dan plant het schaduwplan laadstappen alleen binnen het venster (ook over middernacht heen). Zonder of met slechts één grens is er geen venster. De `ev_shadow`-diagnostiek toont `window_source` (`option` of `none`). Een venster met te weinig ruimte geeft de reden `capped`. |
| Stoptijd laden | `ev_charge_stop_enabled`, `ev_charge_stop_time` | De grens staat standaard uit (`ev_charge_stop_enabled`, zodat plannen gelijk blijven); zet hem aan om hem toe te passen. Lokale tijd waarop de auto zelf stopt met laden (standaard `02:30`; een instelling van de auto of lader, er wordt niets naar geschreven). Het plan en het gezamenlijke schaduwplan staan vanaf dit moment geen laadstap toe tot de start van het laadvenster (als dat is ingesteld), anders tot de vertrektijd, of het einde van de horizon zonder vertrektijd; kwartieren vóór de stoptijd blijven toegestaan. Het werkt samen met het laadvenster (beide maskers gelden). Wis het veld om de grens uit te zetten. De `ev_shadow_joint`-diagnostiek toont `stop_time_local` en `stop_shortfall_kwh` (de kWh die de grens van de haalbare behoefte afhaalt). |
| Vertrektijden | `ev_departure_mon` … `ev_departure_sun` | Eén optionele tijd per weekdag. Een dag zonder tijd valt terug op `ev_departure_time`, en zonder die is er geen vertrek. |
| Vermogenslimieten | `ev_power_min_w`, `ev_power_max_w` | Laagste en hoogste laadvermogen dat de lader accepteert. |
| Fasen | `ev_phases` | Eén of drie fasen (standaard 1). |
| Laadrendement | `ev_charge_efficiency` | Deel van de netenergie dat de accu bereikt (standaard 0,9). |
| Sessie-energiesensor | `ev_energy_added_entity` | Optionele sensor met de energie van de huidige laadsessie in kWh, bijvoorbeeld de eigen sessie-energiesensor van de lader. Het moet een teller per sessie zijn die aan het begin van elke sessie op nul terugvalt: een levenslang totaal werkt niet met de SoC-schatting. De gebruikte entiteit staat als `soc_energy_entity` in de `ev_shadow`-diagnostiek (`None` als niet ingesteld of als de entiteit een thuisbatterij-teller is). Een ingestelde entiteit die als thuisbatterij-teller wordt herkend, wordt tijdens het draaien genegeerd, alsof de optie niet was ingesteld: de lader-teller of de vermogensintegratie wordt dan gebruikt. |
| Netimportlimiet | `ev_grid_import_limit_kw` | Optioneel plafond voor het hele huis; het plan blijft eronder. |
| Minimumdoel bij onbekend laadniveau | `ev_unknown_soc_min_target` | Optioneel, standaard uit. Zie hieronder. |
| Wachttijd op vers laadniveau | `ev_unknown_soc_wait_min` | Minuten na aansluiten voordat de terugval hieronder geldt (standaard 30). |

De lader zelf wordt bediend via maximaal vier entiteiten, allemaal optioneel: een
laadschakelaar (`ev_charge_switch_entity`), een stroom-number (`ev_current_number_entity`),
een vermogens-number (`ev_power_number_entity`) en een modus-select (`ev_mode_select_entity`).
Alpha EMS kiest de fijnste sturing die de entiteiten toelaten: stroom, dan vermogen, dan
alleen aan/uit. Het formulier doet suggesties voor deze entiteiten; je kunt ze altijd wijzigen. De entiteiten voor de laadlimiet van de auto, de stekkerstatus, de leeftijd van de SoC en de sessie-energie worden voorgesteld op basis van hun naam (bijvoorbeeld `charge_target`, `plug_state`, `vehicle_data_age`, `sessie_energie`). Een suggestie vult alleen het formulier vooraf in: er wordt niets opgeslagen tot je het formulier verstuurt, en een veld dat je hebt leeggemaakt wordt nooit opnieuw voorgesteld.

Voor een laderapparaat (`ev_charger_device`, zonder generieke entiteiten) controleert de EMS
elke schrijfactie door de huidige limiet per fase van de lader terug te lezen.
`ev_limit_readback_entity` (optioneel, op de pagina met stuurdoelen) wijst de entiteit aan:
attributen `current_p1`, `current_p2` en `current_p3` in A, of een numerieke status in A die
voor alle fasen geldt. Zonder deze optie worden de attributen van `ev_charger_entity`
gebruikt. Levert geen van beide een limiet, dan tonen de `ev_shadow`-diagnostics
`limit_readback: readback_unavailable` en blijft de live-poort dicht (de stage gedraagt zich
als shadow); het shadowplan wordt nog steeds berekend.

### Zonder SoC-sensor

Niet elke auto toont zijn lading. Zonder `ev_soc_entity` geef je in plaats daarvan de
benodigde energie: `ev_manual_kwh` (kWh aan netzijde om bij te laden) of `ev_manual_km`
samen met `ev_kwh_per_100km`. Het plan gebruikt die energie dan als behoefte. Bestaat de
SoC-sensor wel maar is hij verouderd, onwaarschijnlijk of niet beschikbaar, dan meldt het
plan dat (reden `soc_stale`, `soc_implausible` of `soc_unavailable`) en valt het terug op de
handmatige behoefte als die er is.

Zonder handmatige behoefte geeft een verouderd of niet beschikbaar laadniveau geen plan (en
dus geen laden in live-modus). Is `ev_unknown_soc_min_target` ingesteld, dan wacht het plan
eerst `ev_unknown_soc_wait_min` minuten na aansluiten op een vers laadniveau. Is die tijd
voorbij en het laadniveau nog steeds verouderd of niet beschikbaar, dan plant het naar dat
minimumdoel, uitgaand van een lege accu (het kan dus meer laden dan nodig, nooit boven het
doel-SoC) en met `ev_battery_kwh` nodig. De schaduwdiagnose toont dan `plan_reason`
`soc_fallback_min_target` en `need_source` `unknown_soc_min_target`. Een vers laadniveau wint
altijd; met de optie uit verandert er niets.

---

## Hoe de LP beslist

De EV is één extra belasting in hetzelfde lineaire programma (LP) dat de batterij plant.
Voor elk kwartier tot vertrek weegt de LP:

1. **Prijzen.** De importprijs per kwartier en de exportprijs voor zon die anders verkocht
   zou worden. Vanaf 2027 verschillen de import- en exportcomponenten van het tarief, en
   beide tellen mee in de kosten.
2. **Zon.** Verwacht overschot is de goedkoopste energie, dus het laden verschuift ernaartoe.
3. **Verliezen.** Het laadrendement rekent energie in de accu om naar energie van het net.
4. **Reserve eerst.** De noodreserve van de thuisbatterij gaat voor de auto.
5. **Vertrek.** De minimale SoC moet bij vertrek gehaald worden als de vermogenslimieten en
   de netimportlimiet dat toelaten.
6. **Zacht doel.** Energie boven het minimum, tot de doel-SoC, wordt alleen geladen als dat
   goedkoper is dan de tekortprijs. De auto wordt niet tegen elke prijs geladen om het doel
   te halen.

Maken de limieten het minimum onmogelijk, dan levert het plan zoveel als past en zegt dat in
de beslisreden.

---

## Nu laden

`switch.alpha_ems_ev_charge_now` is een handmatige overrule. Zolang hij aan staat, eist het
plan het doel zo vroeg als het past, of zoveel ervan als leverbaar is (reden
`charge_now_partial`). Hij is het enige handmatige pad dat de Easee-laadlimiet schrijft, ook
als `ev_control_stage` op `shadow` staat: zolang hij aan staat en de kabel verbonden is,
schrijft de EMS de ingestelde maximale stroom; bij uitgaan (door jou, doel bereikt, kabel eruit
of schrijffout) schrijft hij limiet 0 en probeert een niet bevestigde stop opnieuw. Dit werkt
met het plan en met plannen uit. Alle andere poorten blijven gelden (regelmodus actief,
EV-toestemming, batterij-eigenaar automatisch, laaddevice) en laden blijft geblokkeerd zolang de
storingsstatus niet `normal` is. Automatische EV-planning, boiler, airco en laderautomatisering
blijven in shadow. Hij gaat uit bij de doel-SoC (alleen beoordeeld als EV-planning aan staat) of
als de kabel eruit gaat (altijd); een herstelde aan-stand na een herstart schrijft pas als de
kabel verbonden is. Met EV-planning uit loopt het laden door tot je uitzet, de kabel eruit gaat
of de limiet niet meer wordt verlengd (time to live).

**Hervatten en bevestiging.** Staat de Easee-laderstatus op `paused` of `awaiting_start`, dan
stuurt de schakelaar eerst de Easee-`action_command` met actie `resume` (door dezelfde poorten
als het schrijven van de limiet, nooit vanuit het automatische plan) en daarna de limiet. De
status komt van de Easee-statussensor van het laaddevice (via het entiteitenregister). Binnen
300 seconden moet de lader echt laden (status `charging` en vermogen boven 0). Anders schrijft
de EMS limiet 0 en gaat de schakelaar uit. Het schakelaarattribuut `takeover_failure` en het
laatste EV-schrijfresultaat tonen de reden: `takeover_failed` (laden startte niet, of het
schrijven van de limiet mislukte na het hervatten), `authorization_required` (de lader wachtte op de deadline nog
op autorisatie; autoriseer met de RFID-pas of de app) of `status_unavailable` (de status was op
de deadline niet leesbaar). Is de status bij het aanzetten onbekend, dan volgt geen hervatten
en wordt alleen de limiet geschreven. Is de status `awaiting_authorization`, dan volgt in plaats
daarvan een `start`-actie (eenmaal per aan-uit-aan-schrijfcyclus, ook voor het automatische plan
in de `live`-fase), zie *Wachten op autorisatie* hieronder. Voor het automatische plan is geen schakelaar betrokken: meldt de lader 300 seconden na die vrijgave nog `awaiting_authorization`, dan toont `ev_write.planned_release_failure` in de diagnose `authorization_required` (er wordt geen tweede commando verstuurd).

---

## Vertrektijdentiteit en het doel

`time.alpha_ems_ev_departure_time` toont en wijzigt dezelfde optie als het EV-optieformulier
(`ev_departure_time`). Een wijziging via de entiteit wordt via de optie-update geschreven, dus
het formulier toont de nieuwe waarde en de entry herlaadt eenmaal om hem toe te passen. Er is
geen number-entiteit voor het doel meer: de eigen laadlimiet van de auto is de enige limiet en
`ev_target_soc` is alleen het terugvaldoel in het optieformulier.

Het doel dat het plan gebruikt volgt deze volgorde: (1) `ev_target_soc` als
`ev_target_soc_override` aan staat, (2) de eigen laadlimiet van de auto als die leesbaar is,
(3) `ev_target_soc`. Daarna begrenst niets het doel meer. Wijkt de
limiet van de auto meer dan 0,5 punt af van dat einddoel, dan tonen de `ev_status`-attributen
en de `ev_shadow`-diagnostiek `car_limit_pct`, `planned_target_pct`, `target_mismatch` en
`target_mismatch_reason` (`car_limit_above_plan` of `car_limit_below_plan`). In schaduwmodus
bepaalt het eigen schema van de lader wanneer de auto stopt, dus bij `car_limit_above_plan`
kan de auto verder laden dan het plan; `shadow_note` meldt dan `shadow_car_may_exceed_target`.
Dit is alleen-lezen en verandert niets aan wat er wordt geschreven.

---

## Samenhang met stroomstoringen

Storingsbeheer gaat voor de auto. EV-laden mag alleen als de storingsstatus `normal` is. In
elke andere status (`suspected`, `partial`, `confirmed`, `recovering`, `flickering`) wordt een
start geblokkeerd, een lopende lading gestopt (ook als het plan is opgeschort) en ziet het plan
een EV-belasting van nul. Een onbekende status telt als niet toegestaan. Keert de status terug
naar `normal`, dan hervat het plan vanzelf bij de volgende berekening. De status loopt één
cyclus achter, wat het bevestigingsvenster en de schrijfpoorten opvangen. Zonder
storingsdetectie verandert er niets.

---

## Dashboardsensoren

Drie sensoren tonen wat het plan doet (zie [Sensoren en entiteiten](entities.md)):

- `sensor.alpha_ems_ev_charge_plan`: wanneer het volgende laadblok begint.
- `sensor.alpha_ems_ev_expected_soc_at_departure`: de SoC die het plan bij vertrek haalt.
- `sensor.alpha_ems_ev_decision_reason`: waarom de lader nu aan of uit staat.

Eén extra sensor combineert ze: `sensor.alpha_ems_ev_status` toont `no_car`, `waiting`,
`planned`, `charging`, `target_reached` of `fault`, met geplande start, verwacht einde,
benodigde energie en verwachte kosten als attributen. Een storing toont haar reden, ook de
terugval op het minimumdoel als de SoC van de auto niet te lezen is. In de modus `shadow`
toont de sensor alleen het plan en doet hij geen serviceaanroep. Hij is nooit onbekend: hij
toont `not_configured` zolang plannen uit staat en `no_plan` zolang plannen aan staat maar
er nog geen plan is (de eerste ronde na een herstart, of een mislukte EV-planronde).

Twee leeftijden beschrijven hoe vers de SoC van de auto is. `soc_age_min` is de leeftijd van de
meting: die komt van de eigen leeftijdsentiteit van de auto (`ev_soc_age_entity`) als die is
ingesteld en bruikbaar is, anders van de `last_changed` van de SoC-entiteit (`soc_age_source`
zegt welke). De leeftijdsentiteit van de auto geeft aan wanneer de auto voor het laatst wakker
was, niet wanneer de SoC-waarde voor het laatst veranderde. `soc_unchanged_min` is altijd het
aantal minuten sinds de `last_changed` van de SoC-entiteit, zodat een bevroren SoC zichtbaar
blijft terwijl de auto een verse leeftijd meldt; het is `None` als dat onbekend is. Het is een
attribuut van `ev_status` en een sleutel van het `ev_shadow`-diagnostiekblok.

**Bevroren SoC.** Sommige auto's blijven de oude SoC melden terwijl ze laden. Als een sessie
loopt (`running_since` gezet, laadt nu), de SoC-entiteit voor de start van de sessie voor het
laatst veranderde, er minstens 10 minuten voorbij zijn en de energieteller van de lader voor deze
sessie minstens 0,5 kWh toont, gebruikt het plan een schatting: de SoC plus de tellerenergie
gedeeld door de net-kWh per SoC-punt (accugrootte en rendement), begrensd op 100 %. De oude SoC
mag ook ouder zijn dan `ev_soc_max_age_min`; zonder lopende sessie blijft zo'n SoC `soc_stale`.
Een onwaarschijnlijke of niet beschikbare SoC wordt nooit geschat. De schatting bevat de
sessie-energie al, dus de sinds de meting geleverde energie wordt in die cyclus niet nogmaals
afgetrokken. `soc_source` is `measured`, `estimated_from_session` of `None` als de SoC onbekend
is; `soc_reason` zegt waarom de SoC niet wordt gebruikt of waarom er geen schatting kwam.
`soc_age_source` beschrijft nog steeds de gemeten meting. De teller telt alleen mee als zijn
`last_changed` niet meer dan 60 seconden voor `running_since` ligt (anders bevat hij nog de vorige
sessie), en een daling van meer dan 0,5 kWh binnen één sessie is een tellerreset die de schatting
voor die sessie uitzet. Dit is alleen planinvoer: er wordt niets naar de auto of lader geschreven.

De andere EV-plansensoren zijn onbekend zolang plannen uit staat. Voorbeeldkaarten staan op de
[dashboardpagina](dashboard.md).

---

## Robuustheid

- **Verouderde of vreemde metingen.** Een meting ouder dan 30 minuten, een onmogelijke waarde
  of een niet-beschikbare entiteit wordt niet vertrouwd; het plan meldt de reden in plaats van
  te gokken.
- **Herstart.** Het EV-schaduwplan wordt opgeslagen en na een herstart van Home Assistant teruggezet, zodat `planned_start` en `expected_end` niet verschuiven. Het teruggezette plan blijft staan zolang de auto aangesloten blijft en er niets verandert. Het vervalt bij loskoppelen, een andere vertrektijd, andere laderlimieten of rendement, of een gepland doel dat meer dan 0,5 procentpunt verschuift (een SoC-stap van de auto alleen laat het plan staan; is het doel onbekend, dan moet de energiebehoefte binnen 1,5 kWh blijven); een behoefte die meer dan 0,5 kWh verschoof herplant het plan na het terugzetten. De uitkomst staat als `plan_restore` in het `ev_shadow`-blok; een gewijzigde prijsreeks herplant zoals gewoonlijk. De lopende sessie (start en geleverde energieteller) wordt ook opgeslagen (hoogstens elke 5 minuten, of als de energie 0,5 kWh bewoog): na een herstart wordt ze alleen toegepast als de lader nu laadt, de verse statuswijziging later is dan de opgeslagen start en de data hoogstens 15 minuten oud is; dan lopen sessiestart en geleverde energie door. Anders begint de sessie opnieuw. Een opslag met alleen een sessie telt als `empty` voor `plan_restore`.
- **Conflicten.** Laadt de lader terwijl er geen lading gepland was, of wijzigt iemand hem
  met de hand, dan schrijft Alpha EMS er niet overheen. Na een externe wijziging geeft het 4
  uur voorrang.
- **Een sessie die al loopt.** Laadt de auto al als Alpha EMS hem voor het eerst ziet (of na
  een herstart) en heeft Alpha EMS zelf geen limiet op de lader staan, dan wordt de sessie
  **ongemoeid gelaten** (`session_left_running`, er wordt niets geschreven). Pas als het plan
  een andere limiet wil dan de lader toont, en de eigenaarspoort een schrijfactie toestaat,
  wordt de sessie **overgenomen** (`session_adopted`) en wordt één schrijfactie verstuurd.
  Een sessie die Alpha EMS zelf startte wordt nooit als overgenomen gemeld. Kan de
  laderlimiet niet worden gelezen, dan blijft de sessie ongemoeid. De keuze staat in de
  diagnostiek als `ev_write.session` (`decision`: `none`, `left_running` of `adopted`, plus
  `since`); ze leeft alleen in het geheugen. In de schaduwfase wordt ze gemeld maar niets
  verstuurd.
- **Wachten op autorisatie.** Een auto waarvan de lader `awaiting_authorization` meldt,
  telt als aangesloten maar niet ladend; de planreden is `awaiting_authorization`. In de schaduwfase lopen het zijplan en de gezamenlijke
  schaduwberekening wel door terwijl de lader wacht, zodat het plan (volgende start, energie,
  kosten) naast de ongewijzigde reden `awaiting_authorization` staat; in de `live`-fase en bij
  handmatig laden nu gaat voor een limietschrijfactie met laadintentie aan eerst één Easee-
  `action_command` met actie `start`, eenmaal per aan-uit-aan-schrijfcyclus (pas weer na een
  limiet-0-schrijfactie die de cyclus beëindigt). De `start` is alleen een verzoek om vrij te
  geven: een lader die een fysieke RFID-pas nodig heeft kan hem negeren, en Alpha EMS
  autoriseert de lader niet. Is de limiet ongewijzigd en niet aan verlenging toe, dan volgt
  geen `start`.
- **Importplafond terwijl de EV buiten het plan valt.** In de stages uit en schaduw zit de auto niet in het uitgevoerde plan; daarom gaat het gemeten autovermogen af van het uitgevoerde importplafond (de effectieve netimportlimiet), maar alleen als de auto laadt en de vermogensmeting recent is. Het bedrag staat als `ev_load_deducted_kw` in het diagnostiekblok `ev_executed_import`.
- **Min aan en min uit.** Een laadblok wordt binnen 5 minuten na de start niet weer uitgezet,
  en binnen 2 minuten na het stoppen niet weer aangezet, ter bescherming van auto en relais.
- **Alleen schrijven bij verandering.** Een waarde wordt alleen verstuurd als hij afwijkt van
  de vorige. Een mislukte aanroep wordt gelogd en nooit herhaald. Is de terugmelding niet
  beschikbaar, dan wordt er niets geschreven.
- **Uitladen wist de limiet (best effort).** Bij het uitladen van de integratie (stop,
  herstart van de integratie, upgrade) probeert Alpha EMS, als het een limiet naar de
  Easee-lader schreef, die eenmalig binnen 5 seconden te wissen, zodat de auto niet gedrosseld
  blijft tot de limiet verloopt. Alle gewone poorten gelden (live-stadium, regeling aan,
  actieve modus, automatische eigenaar) en het uitladen wordt nooit geblokkeerd of
  mislukt erdoor. Het generieke laderpad wordt zo niet gewist.
- **Na een crash of herstart.** Een geschreven limiet verloopt op de lader na 30 minuten.
  Een teruggezet item jonger dan 30 minuten blijft zonder schrijfactie bewaard; een ouder
  item wordt weggegooid. Een teruggezet item wordt nooit geschreven bij het opstarten.

---

## Veiligheid: uit tot jij het aanzet

Plannen en de controle van je entiteiten zijn **alleen-lezen**: ze lezen standen en schrijven
niets. Automatische sturing blijft uit tot je die zelf inschakelt. Een laadcommando wordt
alleen verstuurd als aan al het volgende voldaan is:

0. de harde EV-schaduwpoort is open: de optie `ev_control_stage` is precies `live`
   (standaard en gemigreerde waarde `shadow`: er wordt nooit iets naar de lader of auto gestuurd);
1. de optie **EV-lader sturen toestaan** (`ev_control_enabled`) staat aan (standaard uit);
2. de stuurmodus is `active`;
3. de batterij-eigenaar is `automatic`.

Het commando loopt via één generieke adapter die de ingestelde schakelaar-, number- of
select-entiteit aanroept met een vaste servicetabel; het servicedomein moet gelijk zijn aan
het entiteitsdomein. Zie [Veiligheid en bediening](control-and-safety.md) voor de modi.

Zolang de poort dicht is, legt het `ev_shadow`-blok in de Diagnostiek vast wat er verstuurd zou
zijn (zie [Diagnostiek](diagnostics.md)): `mode`, `write_attempts_blocked`, `soc_age_min`, `soc_age_source`, `soc_unchanged_min`, `soc_source`, `soc_reason`, `soc_energy_entity`, `plan_restore`, `session_kwh`, `session_cost_eur`, `session_coverage`,
`car_limit_pct`, `planned_target_pct`, `plan_car_limit_pct`, `plan_target_source`, `target_mismatch`, `target_mismatch_reason`, `shadow_note`,
`power_cap_source`, `power_cap_w`, `window_source`, `need_kwh_per_pct`, `connected_source`, `connection_mismatch_s`, `source_disagreement`, `connection_disagreement_s`, `connection_disagreement_flag`, `expected_cost_eur`, `registered_kwh_today`, `counter_delta_kwh_today` en `counter_delta_reason`.
De sturingsstatus toont de blokkade `ev.shadow` als de lader toestemming heeft maar de poort dicht is.

---

Onbekende EV-plansensoren noemen de reden in `unavailable_reason` (`not_connected`, `not_planned`, `ev_shadow_only`); bij `not_connected` dragen ze ook `applicable: false` en `not_applicable_reason: ev_not_connected`; zie [Sensoren en entiteiten](entities.md#ev-sensoren). Zonder auto vallen `expected_ev_today` en `expected_ev_tomorrow` terug op de opgeslagen laadsessies als het weekdagpatroon onbetrouwbaar is: vanaf 3 sessies tonen ze een kWh met lage zekerheid (`source: sessions`, `reason` `few_sessions_low_confidence` of, vanaf 6 sessies, `session_pattern`, plus `sessions_used`, `confidence_percent` en de dagdeelverdeling `day_parts_kwh`); met minder dan 3 sessies blijven ze onbekend met de reden `too_few_sessions`. Dit is alleen weergave: het schaduwplan houdt zijn eigen sessieregel.

## Van shadow naar live: volgorde en terugval

Ga in deze volgorde live:

1. Elke controle van het Diagnostics-blok `ev_shadow_exit_checks` is `ok`. Het alleen-lezen blok `ev_switch_over` toont dit: `ready_for_live`, en zolang dat `false` is de naam en status van de eerste blokkerende controle in `blocking_check` en `blocking_status`. Het schakelt zelf nooit de stage om; jij zet `ev_control_stage` zelf op `live`. Met de optie `ev_require_exit_checks` (standaard uit) wordt ook de eerste live write van een reeks geweigerd (`skipped`, `exit_check_blocked`) zolang een controle niet `ok` is; `write_gate_enabled` en `write_gate_blocker` tonen dit. `charger_write_readback` is uitgezonderd, want die kan pas `ok` worden na een live write. Een limiet die de EMS al vasthoudt wordt ook bij een rode controle nog losgelaten of op 0 gezet. Met de optie uit verandert er niets.
2. De eerste live cyclus leest de laadpaalstatus voordat er iets wordt verstuurd (dezelfde statuslezing die de schrijver altijd gebruikt, geen tweede lezing). Pas daarna volgt het release-commando of de limietwrite.
3. Elke limietwrite draagt `time_to_live` (30 minuten) en wordt op de helft vernieuwd.

Terugval als Alpha EMS stopt (dead-man): de laadpaal laat de limiet zelf vallen als de time to live afloopt en keert terug naar zijn eigen gedrag. Een na een herstart teruggezette write die al voorbij de time to live is, geldt als verlopen en wordt gewist; een uit-intentie verstuurt dan niets. `ev_switch_over` toont ook `dead_man_ttl_min`.

## Verder lezen

[Configuratie](configuration.md) · [Veiligheid en bediening](control-and-safety.md) ·
[Sensoren en entiteiten](entities.md) · [Problemen oplossen](troubleshooting.md)

## Laadpaal vasthouden buiten geplande kwartieren

Met de optie `ev_hold_when_idle_enabled` (standaard uit) en de `live`-fase stuurt een uit-intentie voor een lader die `charging` meldt één limietwrite van 0 A, ook als de EMS nog nooit een limiet schreef (bijvoorbeeld direct na autorisatie). De write loopt via dezelfde ene schrijfplek, dezelfde drie poorten en dezelfde time to live; de bestaande limiet-uitlezing bevestigt hem en een afwijking wordt vastgelegd en niet in een lus herhaald. Een lader die niet laadt, of waarvan de status niet te lezen is, blijft met rust (`never_written`). Met de optie uit stuurt een uit-intentie voor een nooit beschreven lader niets, zoals voorheen. De status wordt pas gelezen nadat alle poorten zijn gepasseerd, nooit in de schaduwfase.
