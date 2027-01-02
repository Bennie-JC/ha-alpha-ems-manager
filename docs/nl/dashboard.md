🇳🇱 **Nederlands** | 🇬🇧 [English](../en/dashboard.md)

# Dashboardvoorbeeld

Een Lovelace-voorbeeld om te kopiëren voor de [inzichtsensoren](entities.md#inzichtsensoren).
Het gebruikt alleen standaardkaarten van Home Assistant; er is geen aangepaste frontend-build
nodig. Eén optioneel onderdeel aan het eind gebruikt de community-kaart
`custom:apexcharts-card`.

## Je entiteit-id's vinden

De voorbeelden schrijven entiteit-id's als `sensor.<device>_<slug>`, waarbij `<slug>` de
Engelse sensornaam is in kleine letters met underscores (bijvoorbeeld
`sensor.<device>_next_action`). Vervang `<device>` door het voorvoegsel van jouw installatie.
Het echte id vind je onder **Instellingen > Apparaten en diensten**: kies het Alpha
EMS-apparaat en klik op de entiteit; het id staat bij de instellingen (tandwiel) van die
entiteit. De entiteit kan hernoemd zijn, kopieer het id dus altijd vanaf die plek.

## Gebruikte standaardkaarten

`entities`, `statistic` en `history-graph`.

## Status

```yaml
type: entities
title: Alpha EMS beslissingen
entities:
  - entity: sensor.<device>_next_action
  - entity: sensor.<device>_decision_reason
  - entity: sensor.<device>_active_strategy
  - entity: sensor.<device>_fallback_reason
```

## EV laden

```yaml
type: entities
title: EV laden
entities:
  - entity: sensor.<device>_ev_status
  - entity: sensor.<device>_ev_charge_plan
  - entity: sensor.<device>_ev_expected_soc_at_departure
  - entity: sensor.<device>_ev_decision_reason
  - entity: switch.<device>_ev_charge_now
```

## Reservegrens en reden van de beslissing

De weergave "Reserve en storingen" begint met de reservegrens en de regel die deze bepaalt (het reserveniveau en de bron van het niveau uit de beslissingsuitleg), gevolgd door de sensoren van de noodreserve. De kaart "Huidige beslissing" op de planweergave eindigt met de reden van de beslissing. Meldt de beslissing nog geen waarde, dan toont de kaart een uitleg in plaats van een onbekende status. De kaart "Status noodreserve" toont ook de reservebewaking (`inverter` of `ems_fallback`) en de dispatchmodus die de omvormer meldt. Beide komen uit attributen van de redensensor van de noodreserve (`reserve_guard`, `dispatch_mode`) en zijn alleen-lezen.

De kaart "Huidige beslissing" op de planweergave toont de state van de beslissingsuitleg (de korte vorm), daarna de actie in de dashboardtaal (bijvoorbeeld "Vasthouden" of "Laden"; een onbekende waarde wordt ongewijzigd getoond), (wijkt de uitgevoerde actie af van de geplande, dan is het sensorattribuut `plan_differs` waar: de getoonde actie is `executed_action`, bijvoorbeeld "Batterij dekt huisverbruik: vasthouden kan nu niet, omdat de reserve onder de huidige lading staat", met de code uit `executed_reason` vertaald uit een gesloten set (`hold_not_executable`, `charge_tail_running`, `hold_by_reserve`, `hold_readback_unconfirmed` ("de reserve nog niet is teruggelezen", getoond zolang de terugleeswaarde van de reserve verouderd is of ontbreekt); een onbekende code wordt getoond als "geen reden gemeld (code)"), gevolgd door een tweede regel "Gepland: Vasthouden" uit `planned_action`; gelijke acties en een hold door de reserve tonen alleen de ene actieregel; `action`, `reason`, `benefit_eur` en `reasons` blijven ongewijzigd), daarna de volledige uitleg uit `text_full_nl` (`text_full_en` in een Engels dashboard) als die niet leeg is en afwijkt van de state; een oudere sensor zonder dat attribuut toont geen extra regel. De kaart heeft ook een regel "Nu (dit kwartier)": de actie en het batterijvermogen van het plankwartier dat het huidige tijdstip dekt (vasthouden toont "Vasthouden (geen actie)"), of "-" als geen kwartier dit dekt. De kaart "Volgende geplande acties" toont alleen latere kwartieren met laden, ontladen of terugleveren (en blokken waarin de batterij het huis dekt), elk met de lokale starttijd als UU:MM; het lopende kwartier staat daar nooit in, zodat een latere teruglevering niet voor de huidige actie wordt aangezien.

Als het plan de batterij vandaag vasthoudt voor een betere prijs morgen, eindigt de beslisuitleg met één schattingsregel: de beste prijs die vandaag nog rest tegenover morgen, de verschoven kWh en de nettowaarde na rendement en slijtage. Dit is alleen weergave: er gaat geen melding uit en er verandert geen instelling. De regel ontbreekt als morgen geen betere prijs heeft of een invoer ontbreekt.

## Boilerkaart

De weergave "Verwarmen, koelen en warm water" toont een boilerkaart zodra er een boiler is ingesteld: de boilertemperatuur (de temperatuursensor uit de boileropties) en de volgende legionellarun. Staat boilerplanning aan, dan komt er een plankaart bij voor vandaag en morgen: wanneer de boiler verwarmt, van-tot temperatuur, kWh, prijs en de reden (zon, goedkoop uur of legionellarun), met de verwachte vraag naast de vandaag tot nu toe gemeten energie. Zonder boiler is er geen kaart.

## Apparaten per ruimte

De weergave "Apparaten per ruimte" toont de apparaten van je energiedashboard, met één sectie per ruimte (op naam gesorteerd, apparaten zonder ruimte onderaan onder "Geen ruimte"). Elk apparaat heeft een eigen kaart met de naam van het apparaat, de functie (bijvoorbeeld wasmachine of boiler) en de entiteiten. Dat zijn de entiteiten die Alpha EMS in het entiteitenregister heeft bevestigd; er wordt er niet één uit een naam afgeleid. Weet Alpha EMS niet zeker wat een apparaat is, dan toont de kaart de apparaatnaam met de opmerking "Functie onbekend of onzeker". Kies de rol in het herstelbericht *Apparaat … heeft een functie nodig* (*Instellingen → Systeem → Herstellen*); je keuze blijft bewaard en de weergave volgt na de volgende dashboardupdate. Zonder apparaten wordt de weergave niet gemaakt. De voorbeeld-YAML gebruikt algemene namen zoals "Washing machine" en "Living room".

## Herstelmodus, niveau en bron

De reserveregels van het dashboard tonen het niveau dat de omvormer afdwingt, nooit het ruwe dispatchregister (`dispatch_soc` wordt door geen enkele kaart gelezen). De uitlegsensor publiceert `reserve_readback_pct` (de actuele terugleeswaarde van de omvormerreserve; leeg als die verouderd of onbekend is, dus zonder terugval op het laatst geschreven niveau) en `write_floor_pct` (de schrijfondergrens van het plan, `write_floor_percent`). De kaart met de reservegrens toont "Reserve (omvormer)" uit `reserve_readback_pct`, "Noodreserve" uit de sensor voor het noodreservepercentage en "Schrijfondergrens" uit `write_floor_pct`; een waarde die geen getal is, blijft weg. De kaart "Volgende geplande acties" toont "Reserve (omvormer)" op dezelfde manier (verborgen zonder actuele terugleeswaarde) en de `reserve_pct` van de planreeks alleen onder het label "Planondergrens". Alleen weergave: er wordt niets geschreven.

De weergave "Reserve en storingen" heeft ook een kaart "Herstel en reserve" met de herstelmodus, het reserveniveau en de bron van het niveau uit de beslissingsuitleg, en één regel over de stand van de noodreserve: uit (er wordt geen reserve aangehouden), aan maar niet verhoogd (klaar, niveau Normaal of Winter) of verhoogd (het getoonde niveau is de hogere reservegrens en de bron noemt de reserve). Bekende codes (bijvoorbeeld `elevated_risk`, `storm`, `fresh`, `last_good`) worden op deze kaart, de reservegrenskaart en de beslissingskaart als Nederlandse woorden getoond; een onbekende waarde blijft ongewijzigd en een ontbrekende waarde wordt `-`.

## Nettorendement, besparing en terugverdientijd

De financiële weergave toont naast de kaarten met het nettoresultaat een kaart met het nettorendement na slijtage en de besparing ten opzichte van geen batterij en van eigen verbruik. Elk van de drie cijfers toont zijn venster en aantal dagen (`period` en `sealed_days` voor het nettorendement, `window` en `days` voor de twee besparingscijfers), en een tekst "geen waarde" als de status onbekend of niet beschikbaar is of een van die attributen ontbreekt. De rijen hebben korte labels ("Netto na slijtage", "Besparing t.o.v. geen batterij (bruto)", "Besparing t.o.v. eigen verbruik"), het bedrag in euro's (`€ 17,04`) en het venster als datums met aantal dagen (`15-12-2026 t/m 31-12-2026, 17 dagen`); de Engelse kaart toont `€ 17.04` en `2026-12-15 to 2026-12-31, 17 days`. De kaart "Terugverdientijd" toont de terugverdientijd in jaren, totaal en per apparaat met een investeringsbedrag. Alleen de batterij heeft een gemeten rendement, dus een terugverdientijd die niet te berekenen is (bijvoorbeeld `no_realised_benefit` of `no_investment_configured`) toont de reden, nooit een kale onbekende status. De vijf bekende redencodes (`no_investment_configured`, `no_realised_benefit`, `battery_investment_not_configured`, `no_realised_source`, `insufficient_history`) tonen een kaarttekst in de taal van het dashboard (Nederlands op de Nederlandse kaart), gekozen uit de code `unavailable_reason`; elke andere code valt terug op het attribuut `unavailable_reason_text` van de sensor, daarna op de kale code. Per aanwezig onderdeel (zonnepanelen, batterij, boiler) toont een kaart "Investering" de investering, een gelabeld blok "Gerealiseerd" (netto besparing, terugverdiend, jaarlijks rendement) en een gelabeld blok "Prognose" (resterende terugverdientijd, jaarlijks rendement). Elke waarde komt uit de attributen van de terugverdiensensor; meldt de sensor niets, dan staat de reden erbij, nooit een eigen bedrag. De code in `annual_return_reason` of `forecast_reason` (anders `unavailable_reason`) wordt als tekst in de taal van het dashboard getoond als het een van de vijf bekende codes is; een onbekende code toont de `unavailable_reason_text` van de sensor in plaats van de kale code. De attributen en hun Engelse teksten zijn ongewijzigd. De kaart "Nettorendement dit jaar" is een markdownkaart zoals de dag- en maandkaart: de volledige titel, het kasresultaat, de opgeslagen waarde en het totaal in euro's (`-€ 1,57`), gelezen uit de attributen van de jaarsensor voor nettorendement, met één regel die die bron noemt. Ze vervangt de standaard statistiekkaart die de naam afkapte en `EUR` toonde; een automatisering of dashboard dat naar dat kaarttype verwees, moet de nieuwe markdownkaart gebruiken.

De financiële weergave toont ook één regel onder de zes cijfers met de dagen zonder dagrij, bijvoorbeeld "Geen dagcijfers voor 16-12 en 20-12". De regel leest `missing_days` en `missing_days_total` (geen rij) en `unfigured_days` en `unfigured_days_total` (een rij zonder nettokostencijfer) van de sensor voor nettorendement na slijtage, voegt beide lijsten samen tot één gesorteerde lijst zonder dubbelen, voegt "en N andere" toe als er meer dagen betrokken zijn dan genoemd (geteld uit beide totalen), en de kaart is verborgen (een voorwaardelijke kaart: `missing_days_total` of `unfigured_days_total` boven 0) als beide totalen 0 zijn.

Het besparingscijfer ten opzichte van eigen verbruik wordt alleen getoond als het is afgestemd: het sensorattribuut `reconciliation_status` moet `ok` zijn, dan staat het bedrag met zijn venster en aantal dagen. Bij `mismatch` of `unavailable` toont de kaart geen bedrag, alleen een streepje en een korte regel: "Geen dagcijfers voor 20-12" als de reden (`reconciliation_reason`, dezelfde controle als `savings_reconciliation` in de diagnostiek) zegt dat de dagrijen voor die datums ontbreken, anders "Niet afgestemd met de dagrijen". De Engelse redentekst van de sensor staat nooit op de kaart.

De financiële weergave heeft ook een financiekaart met elk cijfer voor zeven perioden (vandaag, gisteren, deze maand, vorige maand, dit jaar, vorig jaar, sinds start), in twee secties die nooit een totaal delen, elk met per periode een kleine tabel van twee kolommen (cijfer en waarde) onder een vetgedrukte periodekop, zodat de kaart op een telefoon past zonder zijwaarts scrollen: "Gerealiseerd" (gemeten cash: besparing op de rekening, terugleververgoeding, slijtagekosten, nettorendement, plus het batterijverlies als informatierij) en "Theoretisch" (zonnevoordeel, batterijvoordeel, EMS-extra; elk vergeleken met een referentiescenario). De perioden vorige maand, vorig jaar en sinds start tonen de waarde van één regime, met het regime in de periodekop (bijvoorbeeld "Vorige maand (salderen 2026)" of "na salderen"; uit `<periode>_regime`), nooit in een cel, zodat 2026 na 1 januari zichtbaar blijft; "sinds start" toont het laatste regime en regimes worden niet samengeteld (de legenda onder de tabel zegt dat). Een waarde waarvan het cijfer minder dagen beslaat dan de periode toont de dagenset achter het bedrag, bijvoorbeeld "€ 0,39 (1 van 15 dagen)" (uit `<periode>_<cijfer>_days_used` en `<periode>_days_total`); een waarde met volledige dekking toont niets extra. De periodekop "Sinds start" noemt de echte eerste datadag, bijvoorbeeld "Sinds start (15-12-2026)" (uit `lifetime_first_day`), niet de installatiedatum. Het blok vandaag is nog niet definitief, omdat de dag nog niet verzegeld is; een bedrag van vandaag krijgt de korte markering "(voorlopig)". Een ontbrekende waarde staat als "–" in de cel; onder elke tabel legt een korte Nederlandse legenda elke reden uit die in die tabel voorkomt (bijvoorbeeld "Vandaag: nog niet afgesloten, geen waarde geraden"). Eurobedragen tonen twee decimalen met de scheidingstekens van de taal (Nederlands `€ 14,80`, Engels `€ 14.80`). Een tweede kaart, "Vergelijking maand en jaar", zet deze maand naast vorige maand en dit jaar naast vorig jaar met het verschil (een bedrag in euro met teken, geschreven met het minteken U+2212), in vier korte kolommen (cijfer, deze periode, vorige periode en verschil) zodat de kaart op een telefoon past zonder zijwaarts scrollen. Beide kaarten lezen alleen de financiële cijfers; ze wijzigen het plan nooit. Definities en de afstemming staan op de pagina economie, sectie "De zes gescheiden cijfers".

De kaart "Zes cijfers apart" toont per periode een kleine tabel met echte kolomkoppen (cijfer, bedrag en, behalve voor vandaag, dagen). Een bedrag staat altijd op één regel (na het euroteken volgt een vaste spatie, bijvoorbeeld `€ 0,28`) en is rechts uitgelijnd. Dekt een cijfer minder dagen dan de periode, dan staat de opmerking (bijvoorbeeld `17 van 131 dagen`) in de kolom dagen, nooit in de bedragcel. De markdownkaart van Home Assistant verwijdert breedtestijlen, dus de verhouding tussen de label- en bedragkolom ligt niet vast; de rechtse uitlijning en korte labels houden haar stabiel. Onder de tabel krijgt een cijfer met weggelaten dagen één gewone regel met de invoer in alledaagse woorden en de eerste en laatste getroffen dag (dd-mm), bijvoorbeeld "Zonnegegevens niet beschikbaar van 23-08 tot 14-12"; de regel leest de platte attributen `<scope>_<figure>_missing_first` en `<scope>_<figure>_missing_last` (ISO-dagen, `null` als geen dag wordt weggelaten) en toont nooit een veldnaam. Elke weggelaten dag heeft één vaste reden (`field_not_recorded`, `measurement_gap` of `source_missing`), en een ontbrekend `net_result_eur` wordt alleen-lezen herberekend uit kasbesparing, slijtage en opgeslagen waarde als alle drie zijn opgeslagen.

De kaart "Vergelijking maand en jaar" heeft vier kolommen: cijfer, deze periode, vorige periode en verschil. Het verschil is een bedrag met teken als beide periodes een waarde hebben en anders een streepje; de legenda onder de tabel noemt de reden van de ontbrekende kant.

## Nettoresultaat

De gegenereerde financiële weergave toont ook een kaart voor batterijrendement en slijtage in gewone taal: "Terugverdiend" (procent van de investering), "Doorvoer vandaag" (kWh) en "Cycli vandaag" (cycli), met het decimaalteken van de dashboardtaal. Een onbekende of niet beschikbare waarde toont een streepje en een korte reden uit `unavailable_reason` (bijvoorbeeld geen investeringsbedrag ingesteld), nooit een ruwe entiteitsnaam; een echte 0 toont als 0,000. De kaart ontbreekt zonder batterij.

De gegenereerde financiële weergave toont het nettorendement van vandaag en deze maand als twee markdownkaarten (kasresultaat, opgeslagen waarde, totaal), met het euroteken voorop en de markering "(voorlopig)" omdat beide perioden nog open zijn. Een waarde van precies 0 terwijl `incomplete_minutes` boven 0 ligt toont een streepje en "nog geen gemeten cijfers"; een ontbrekend attribuut toont een streepje. Het nettorendement van dit jaar is een derde markdownkaart van dezelfde soort, weggelaten als de sensor ontbreekt. Het kasresultaat en het totaal lezen dezelfde attributen `today_`, `month_` en `year_net_return_eur` van de sensor nettorendement na slijtage als de tabellen van "Zes cijfers apart", dus hetzelfde cijfer is op beide plekken hetzelfde getal (in januari is Deze maand gelijk aan Dit jaar). De opgeslagen waarde (`soc_revaluation_eur` van de periodesensor) is een theoretische waarde en geen geld, dus die houdt een eigen regel met label; het totaal is het kasresultaat plus die opgeslagen waarde. Handmatig voorbeeld:

```yaml
type: horizontal-stack
cards:
  - type: statistic
    entity: sensor.<device>_net_return_today
    stat_type: state
    name: Nettoresultaat vandaag
  - type: statistic
    entity: sensor.<device>_net_return_this_month
    stat_type: state
    name: Nettoresultaat deze maand
```

De integratie heeft ook de sensoren `sensor.<device>_net_return_this_week` (vanaf maandag) en `sensor.<device>_net_return_this_year` (vanaf 1 januari). Ze gebruiken dezelfde definitie van gerealiseerd geld als de maandsensor en zijn toe te voegen met dezelfde `statistic`-kaart (de jaarsensor staat al op het gegenereerde dashboard). Zie `docs/ems-ng/FINANCIAL_DEFINITIONS.md` voor de opbrengst per dag, week, maand en jaar.

De weergave "Verwacht vandaag en morgen" heeft ook een kaart "Verwacht laden van de auto". Zolang er geen auto is aangesloten of het laadpatroon nog niet betrouwbaar is, blijven de sensoren bewust onbekend en toont de kaart de reden (`unavailable_reason_text`, met `unavailable_reason` als terugval) in plaats van een kale onbekend.

## Entiteiten die geen deel van de integratie zijn

Deze integratie maakt `sensor.alpha_ems_battery_savings_today`, `sensor.alpha_ems_trade_result`, `input_number.alpha_ems_trade_result` en `automation.alpha_ems_daily_battery_accounting` niet aan. Gebruik in plaats daarvan de sensor voor het nettoresultaat van vandaag en het attribuut `last_campaign_trade_result_eur`. Bestaan deze entiteiten op jouw systeem, dan komen ze waarschijnlijk uit je eigen Home Assistant-package (niet bevestigd). Zulke entiteiten zijn bewust verouderd en je kunt ze met de hand van je dashboard halen. De integratie schrijft er nooit naar.

## Rekentijd en plankosten

```yaml
type: history-graph
title: Planner
hours_to_show: 48
entities:
  - entity: sensor.<device>_solve_time
  - entity: sensor.<device>_plan_net_cost
```

## Optioneel: nettoresultaat per dag (ApexCharts)

Dit onderdeel vraagt de community-kaart `custom:apexcharts-card`, apart te installeren
(bijvoorbeeld via HACS). De opties van die kaart veranderen na verloop van tijd; raadpleeg
zijn eigen documentatie als de kaart niet verschijnt. Sla dit over als je alleen
standaardkaarten wilt.

```yaml optional
type: custom:apexcharts-card
header:
  show: true
  title: Nettoresultaat per dag
graph_span: 14d
span:
  end: day
series:
  - entity: sensor.<device>_net_return_today
    type: column
    group_by:
      func: max
      duration: 1d
```

## Optioneel: batterijverwachting 48 uur (ApexCharts)

De planreeks bevat elk geplande kwartier. Deze kaart telt een kwartier als ontladen wanneer
de actie `discharge` is, of wanneer die `self_consume` is en `battery_kw` negatief is (de
batterij dekt het huisverbruik). Ze vraagt de community-kaart `custom:apexcharts-card`, apart
te installeren. De kWh in de tooltip is een schatting: kW maal een kwartier.

```yaml optional
type: custom:apexcharts-card
header:
  show: true
  title: Batterijverwachting, 48 uur
graph_span: 48h
span:
  start: hour
apex_config:
  tooltip:
    y:
      formatter: |
        EVAL:function(v) { return v.toFixed(2) + ' kW, ~' + (v * 0.25).toFixed(2) + ' kWh'; }
series:
  - entity: sensor.<device>_lp_plan_series
    name: Eigen verbruik uit batterij
    type: column
    data_generator: |
      return entity.attributes.quarters
        .filter((q) => q.action === 'discharge' || (q.action === 'self_consume' && q.battery_kw < 0))
        .map((q) => [new Date(q.start).getTime(), -q.battery_kw]);
```

## Volledig dashboardbestand

Alpha EMS maakt en werkt zijn eigen dashboard automatisch bij (optie `auto_dashboard`,
standaard aan, zie [configuratie](configuration.md)). Het dashboard toont alleen de
apparatuur die je hebt ingesteld en wordt niet overschreven als je het zelf aanpast.

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is een **handmatige export**
van dat dashboard voor een installatie met alle apparatuur (PV, batterij, EV,
verwarmen/koelen, boiler, uitvalbeheer). De aanbevolen route is het automatische dashboard (`auto_dashboard`):
dat zoekt entiteiten op via het entiteitenregister en heeft dus geen last van de
apparaatnaam of vertaalde entiteit-id's. Gebruik de handmatige export alleen als je
`auto_dashboard` uitzet. Plak het in een dashboard in de ruwe configuratiemodus.

De export gebruikt het voorvoegsel `sensor.alpha_ems_` van een standaardinstallatie
(apparaatnaam "Alpha EMS"), maar het echte voorvoegsel volgt de apparaatnaam: een apparaat met de naam "Alpha EMS Manager" geeft `sensor.alpha_ems_manager_*`.
Oudere sensoren kunnen ook vertaalde object-id's hebben (bijvoorbeeld in het Nederlands).
Tonen kaarten "entiteit niet gevonden", zoek dan je echte id's via Instellingen > Apparaten en
diensten > Alpha EMS > entiteiten, of via Ontwikkelaarstools > Statussen gefilterd op de
apparaatnaam. Heet je apparaat anders, genereer dan een passend bestand in plaats van de YAML
aan te passen:
`python scripts/export_dashboard.py --prefix alpha_ems_manager_ --output mijn-dashboard.yaml`
(`--prefix` vereist `--output`, het vastgelegde bestand blijft ongemoeid en `--check` kan niet
met een van beide worden gecombineerd). Met `--json <pad>` krijg je hetzelfde dashboard als
JSON. Haal de kaarten weg voor
apparatuur die je niet hebt.

Het bestand wordt gegenereerd: pas het niet met de hand aan. Draai
`python scripts/export_dashboard.py` om het opnieuw te schrijven nadat de generator is
veranderd; een test controleert dat het vastgelegde bestand gelijk is aan de uitvoer van de
generator en dat elk entiteit-id erin in de integratie bestaat.

### Vereisten

- Het bestand gebruikt alleen standaard Lovelace-kaarten (entities, statistic,
  history-graph, gauge) en werkt dus zonder custom kaart.
- Het dashboard is niet met de hand getest in een draaiende Home Assistant; het beheerde
  dashboard is de ondersteunde route.

## Hoe het beheerde dashboard wordt gemaakt en bijgewerkt

- **Aanmaken.** Als `auto_dashboard` aan staat en er nog geen Alpha EMS-dashboard is,
  bouwt de integratie er een uit je entiteitenregister, zodat het alleen de apparatuur
  toont die je hebt ingesteld, en slaat het op.
- **Bijwerken.** Na een wijziging in je apparatuur of in de integratie genereert de
  integratie het dashboard opnieuw en vervangt het opgeslagen dashboard.
- **Bescherming tegen overschrijven (eigenaarschap via hash).** Elke keer dat de integratie
  het dashboard schrijft, slaat ze een hash van die configuratie op. Voor het vervangen
  berekent ze de hash van de actuele configuratie. Alleen als beide hashes gelijk zijn, is
  het dashboard nog van de integratie en wordt het bijgewerkt. Heb je het aangepast, dan
  verschillen de hashes en laat de integratie jouw versie ongemoeid. Een dashboard met
  inhoud maar zonder opgeslagen hash wordt nooit vervangen.

## De YAML-export opnieuw genereren

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) wordt gegenereerd en mag
nooit met de hand worden aangepast. Pas de generator aan en draai daarna
`python scripts/export_dashboard.py` om het bestand te herschrijven (`--check` meldt alleen
of het actueel is). Een test faalt als het vastgelegde bestand afwijkt van de uitvoer van
de generator.

## Het dashboard toepassen na installatie en herstart

Elke release bevat het dashboard als twee bestanden: `alpha-ems.yaml` en `alpha-ems.json`
(hetzelfde dashboard als JSON). Ze bevatten alleen weergaven, kaarten en entiteit-id's,
geen standen en geen persoonsgegevens. Pas het dashboard toe direct nadat je een release
hebt geïnstalleerd en Home Assistant hebt herstart: plak de YAML in de ruwe
configuratie-editor van het dashboard, of laat je eigen script de JSON laden. De
herstartcyclus (`python -m scripts.restart_cycle.run`) schrijft dezelfde JSON naast zijn
resultaatbestand en de check `dashboard_export` faalt als de YAML niet actueel is.
`python scripts/export_dashboard.py --json <pad>` schrijft de JSON met de hand.

## Releasecontrole

Controleer het beheerde dashboard voor een release tegen een echte Home Assistant:

- `python -m scripts.dashboard_e2e.run` start een Home Assistant, opent het dashboard in
  een browser en meldt elke kaart die een fout toont. Het stopt alleen met 0 bij een schoon
  dashboard.
- `python scripts/dashboard_registry_check.py --export <export.json> --dashboard <dashboard>`
  vergelijkt het dashboard met een export van register en statussen. Het meldt elke
  dashboard-entiteit die ontbreekt of niet beschikbaar is en schrijft nooit iets weg.
- `python scripts/verify_dashboard_entities.py <states.json> --prefix <prefix>` is de
  controle na installatie en na herstart: elke dashboard-entiteit moet bestaan en mag niet
  `unknown` of `unavailable` zijn, tenzij er een toegestane `unavailable_reason` bij staat.
  Gebruik `--prefix` als de entiteit-id's niet met `alpha_ems_` beginnen. De
  restart-cycle-harnas (`python -m scripts.restart_cycle.run`) draait dezelfde controle na
  elke herstart en legt alleen de aantallen per klasse vast in zijn resultaat-JSON, nooit
  een entiteit-id of een status.

De export voor het tweede hulpmiddel komt uit een echte installatie en is privé: bewaar
hem buiten de repository en leg hem nooit vast.

De dashboardcijfers (de zes-cijferskaarten) lezen elke dag via het correctie-overlay: een gecorrigeerde dag toont de herberekende waarde, een ingetrokken waarde telt nooit mee. De ruwe records blijven ongewijzigd; de gecorrigeerde dagen staan in `finance_days.correction_overlay` van de diagnostics.
