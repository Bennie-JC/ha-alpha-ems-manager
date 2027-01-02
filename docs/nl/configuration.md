🇳🇱 **Nederlands** | 🇬🇧 [English](../en/configuration.md)

# Configuratie

**In één zin:** elk veld dat je in Alpha EMS Manager ziet, uitgelegd in de volgorde
waarin Home Assistant het je voorschotelt.

## Hoe je deze pagina gebruikt

Zet dit venster naast Home Assistant en werk van boven naar beneden mee. Eerst de
installatiestappen, daarna de vier optiepagina's — in precies dezelfde volgorde als het
scherm.

Achteraf iets wijzigen kan altijd via **Instellingen → Apparaten en diensten → Alpha EMS
Manager → Configureren**. De integratie herstart dan even; je geleerde geschiedenis
blijft behouden.

Een veld dat je leeg laat op de pagina Batterij, Net, Zon of EV behoudt zijn opgeslagen
waarde. Om een optionele waarde te verwijderen vink je het vakje **Wissen: …** aan en sla je
op.

---

## De vier meetpunten

Voordat je sensoren gaat kiezen: Alpha EMS vraagt om vier **verschillende** elektrische
meetpunten. Ze meten niet hetzelfde en je mag ze niet verwisselen.

```
        Net  ↔  Huis  ↔  Batterij
                  ↑
                 Zon
```

| Meetpunt | Wat het meet |
|---|---|
| **Net** | Wat er over je netaansluiting gaat, in of uit |
| **Huis** | Wat je woning verbruikt, ongeacht waar het vandaan komt |
| **Batterij** | Wat er in of uit de accu gaat |
| **Zon** | Wat je panelen opwekken |

Op een zonnige middag kan je huis 2 kW verbruiken terwijl de meter 0 kW aanwijst. Kies
je daar de netsensor als huisverbruik, dan leert Alpha EMS dat je huis niets gebruikt.

⚠️ **Let op:** de meest gemaakte fout is de netsensor of de PV-sensor kiezen als
huisverbruik. Zie [Problemen oplossen](troubleshooting.md).

---

# Deel 1 — De installatiestappen

## Stap 1: Alpha EMS Manager

### Instance name

`name`
**Wat is dit?** De naam van deze installatie.

**Wat kies ik?** `Alpha EMS` als je maar één batterijsysteem hebt.

**Verplicht:** ja. **Standaard:** `Alpha EMS`.

⚠️ **Let op:** deze naam bepaalt de entiteit-ID's. Bij `Alpha EMS` krijg je
`sensor.alpha_ems_economic_action`; noem je het `Thuis`, dan wordt het
`sensor.thuis_economic_action`. Kies hem dus meteen goed — achteraf hernoemen betekent
al je dashboards aanpassen.

### House load power

`house_load_entity`
**Wat is dit?** De sensor die vertelt hoeveel je woning op dit moment verbruikt.

**Wat kies ik?** Op AlphaESS heet deze meestal *Current House Load*. Níet je netsensor.

**Eenheid:** W, kW of MW. **Verplicht:** ja.

**Waarvoor?** Dit is de meting waar het hele leermodel op draait.

**Leeg laten?** Kan niet — het formulier weigert, en zonder deze sensor kan de
integratie niet starten.

### Daily house load (validation, optional)

`daily_house_load_entity`
**Waar?** Op de pagina Geavanceerd van de opties, niet op de netpagina.
**Wat is dit?** Een dagteller van je huisverbruik in kWh.

**Wat kies ik?** Heb je zo'n sensor, kies hem; anders laat je het leeg.

**Eenheid:** Wh, kWh of MWh. **Verplicht:** nee.

**Waarvoor?** Puur als controle aan het eind van de dag: klopt wat Alpha EMS heeft
opgeteld met wat de teller zegt?

**Leeg laten?** Prima. Die controle wordt dan niet uitgevoerd, verder verandert er niets.

### EV charger power (optional)

`ev_power_entity`
**Wat is dit?** Het vermogen van je laadpaal.

**Wat kies ik?** De vermogenssensor van je laadpaal, of leeg als je er geen hebt.

**Eenheid:** W, kW of MW. **Verplicht:** nee.

**Waarvoor?** Om het laden van je auto van je huisverbruik af te trekken, zodat een
laadsessie niet als normaal verbruik wordt geleerd.

**Leeg laten?** Dan is het geleerde verbruik gelijk aan het gemeten verbruik.

**Fout ingesteld?** Deze sensor mag niet dezelfde zijn als *House load power*; dat wordt
geweigerd.

⚠️ **Let op:** kies een sensor die `0` publiceert als er niet geladen wordt. Een lader
die `unavailable` meldt bij stilstand maakt bijna elk kwartier onbruikbaar om te leren.

### This system has solar panels

`has_pv`
**Wat is dit?** Of er zonnepanelen bij dit systeem horen.

**Verplicht:** ja. **Standaard: aan.**

**Waarvoor?** Staat dit aan, dan komt er een extra stap waarin je je PV-sensor kiest.

**Uit zetten?** Doe dat als je geen panelen hebt; de zonnestap wordt dan overgeslagen.

### Use a PV forecast source

`use_pv_forecast`
**Wat is dit?** Of Alpha EMS *verwachte* zonneproductie mag meenemen.

**Verplicht:** ja. **Standaard: uit.**

**Waarvoor?** Aan betekent: vraag Solcast wat er vandaag en morgen aan zon komt, en
gebruik dat in het plan.

**Aanzetten zonder Solcast?** Dat geeft direct een foutmelding bij het veld. Configureer
eerst [Solcast](solar.md).

**Normale keuze:** aan, als je panelen hebt en Solcast draait.

---

### Schrijven zonder uitlezing (optioneel)

`ev_write_without_readback`
**Wat is dit?** Standaard uit. Alleen voor een lader zonder uitleesentiteit voor de laderlimiet
(`ev_limit_readback_entity` leeg en geen limiet in de attributen van de laderentiteit). Staat de optie
aan en de EV-fase op `live`, dan geldt een limietwrite als gelukt zodra de service-aanroep slaagt.
De write wordt dan niet teruggelezen en niet gecontroleerd; de diagnostiek toont `readback: none`.

**Uit laten?** Dan blijven live EV-writes zonder uitleesbron geblokkeerd. Een geschreven
laderlimiet valt na zijn time to live vanzelf terug.

## Stap 2: Battery

### Battery state of charge

`battery_soc_entity`
**Wat is dit?** De laadtoestand van je batterij, in procenten.

**Wat kies ik?** De SoC-sensor van je AlphaESS-systeem.

**Eenheid:** exact `%`. **Verplicht:** ja.

**Waarvoor?** Alles: hoeveel er in zit, hoeveel ruimte er is, of de reserve gehaald wordt.

### Battery power

`battery_power_entity`
**Wat is dit?** Het vermogen dat op dit moment in of uit de batterij gaat.

**Eenheid:** W, kW of MW. **Verplicht:** ja.

**Waarvoor?** Om te meten wat er werkelijk geladen of ontladen is.

### Battery power sign convention

`battery_power_sign`
**Wat is dit?** Of een *negatief* getal laden betekent, of juist ontladen.

**Opties:** *Negative means charging (AlphaESS default)* · *Positive means charging*.

**Standaard:** negatief is laden — dat is wat AlphaESS doet.

Zie [De twee sign conventions](#de-twee-sign-conventions) hieronder voor een test.

### Usable battery capacity (DC)

`battery_capacity_kwh` — **Wat vul ik in?** De **bruikbare** capaciteit van je batterij in kWh, volgens de
specificatie van je fabrikant. Voorbeeld: een pakket met 21,6 kWh bruikbaar → `21.6`.

**Eenheid:** kWh. **Bereik:** 0,1 – 200,0, stap 0,1. **Verplicht:** ja (bij installatie).
**Standaard:** geen — er valt niets te raden.

**Fout ingesteld?**
- **Te hoog:** Alpha EMS denkt dat er meer energie beschikbaar is dan er werkelijk in
  zit, en plant te krap.
- **Te laag:** Alpha EMS wordt onnodig voorzichtig en laat kansen liggen.

⚠️ **Let op:** vul de *bruikbare* capaciteit in, niet de bruto capaciteit van het
typeplaatje.

### Minimum state of charge

`battery_min_soc_percent` — **Wat is dit?** De ondergrens die je zelf aanhoudt: hier gaat Alpha EMS nooit onder.

**Eenheid:** %. **Bereik:** 0,0 – 100,0, stap 1,0. **Standaard:** `20`.
**Verplicht:** ja (maar altijd ingevuld).

**Normale keuze:** de standaard `20`, of wat je omvormer zelf al aanhoudt.

**`0` invullen** mag en betekent: Alpha EMS houdt zelf geen reserve aan, alleen de
ondergrens van je omvormer geldt nog.

**Fout ingesteld?** Een waarde van 100 of hoger wordt geweigerd.

⚠️ **Belangrijk:** dit is de **harde vloer**, niet alles wat de batterij aanhoudt. De
[dynamische reserve](how-it-works.md#de-reserve) kan tijdelijk méér vragen dan deze
ondergrens, omdat het vooruitkijkt naar wat je vanavond nog nodig hebt. Dit veld op 15 %
zetten betekent dus niet dat de batterij altijd tot 15 % leeggaat.

### Maximum charge power (AC)

`battery_max_charge_kw` — **Wat vul ik in?** Het maximale laadvermogen van je omvormer, in kW, volgens de
specificatie.

**Eenheid:** kW. **Bereik:** 0,1 – 50,0, stap 0,1. **Verplicht:** ja (bij installatie).

**Fout ingesteld?** Te hoog en Alpha EMS plant laadsessies die je omvormer niet aankan —
die vallen dan korter uit dan bedoeld. Te laag en er wordt onnodig langzaam geladen.

### Maximum discharge power (AC)

`battery_max_discharge_kw`
Hetzelfde, voor ontladen. Zelfde eenheid, bereik en gevolgen.

### Round-trip efficiency

`battery_round_trip_efficiency_percent` — **Wat is dit?** Hoeveel procent van de energie die je erin stopt, er weer uit komt.

**Eenheid:** %. **Bereik:** 50,0 – 100,0, stap 1,0. **Standaard:** `90`.

**Normale keuze:** de standaard `90`, tenzij je de werkelijke waarde van je systeem kent.

**Waarvoor?** Om te bepalen of energie bewaren meer waard is dan verkopen: een kWh die
je opslaat, komt er niet volledig weer uit.

⚠️ **Let op:** vul `90` in, niet `0.90`. De ondergrens van 50 vangt die vergissing op.

---

## Stap 3: Solar production

*Je ziet deze stap alleen als je bij* This system has solar panels *ja hebt gezegd.*

### PV production power

`pv_power_entity`
**Wat is dit?** De sensor die meet hoeveel je panelen nu opwekken.

**Eenheid:** W, kW of MW. **Verplicht:** ja, in deze stap.

**Waarvoor?** Om te zien hoeveel zon er over is naast je huisverbruik, en of die in de
batterij past in plaats van naar het net.

---

## Stap 4: Grid meter

### Grid power

`grid_power_entity`
**Wat is dit?** De sensor die vertelt hoeveel stroom je woning op dit moment van het net
haalt of teruglevert.

**Wat kies ik?** De vermogenssensor van je P1/slimme meter — bijvoorbeeld HomeWizard P1,
DSMR of SlimmeLezer.

**Eenheid:** W, kW of MW. **Verplicht:** ja.

**Waarvoor?** Dit is het instrument dat *bepaalt* wat teruglevering is. Alpha EMS
gebruikt het om te voorkomen dat een ontlading ongewenst het net op gaat, en om te meten
wat er echt is verkocht.

### Grid power sign convention

`grid_power_sign`
**Wat is dit?** Of een *positief* getal betekent dat je van het net afneemt.

**Opties:** *Positive means importing from the grid* · *Negative means importing*.

**Standaard:** positief is afnemen — de gebruikelijke Nederlandse P1-conventie.

### Cumulative grid export counter (optional)

`grid_export_energy_entity`
**Waar?** Op de pagina Geavanceerd van de opties, niet op de netpagina.
**Wat is dit?** Een oplopende teller van wat je in totaal hebt teruggeleverd, in kWh.

**Eenheid:** Wh, kWh of MWh. **Verplicht:** nee.

**Waarvoor?** Een extra controle van de teruglever-boekhouding tegen je meterstand.

**Leeg laten?** Prima; die controle vervalt, verder verandert er niets.

### Netto-saldo sinds 1 januari (optioneel)

`netting_ytd_balance_kwh`
**Waar?** Op de pagina Geavanceerd van de opties.
**Wat is dit?** Je import min export in 2026 sinds 1 januari, in kWh, van de energiemeters.

**Eenheid:** kWh. **Bereik:** 0 of meer. **Verplicht:** nee.

**Waarvoor?** Een laatste redmiddel voor het salderingsbudget. Vaste volgorde: (1) recorder-statistieken van beide energiemeters; (2) een volledig grootboek van het huidige jaar; (3) deze waarde, alleen in 2026 en alleen als het grootboek gedeeltelijk is of bij een ander jaar hoort (diagnostiek noemt de bron `manual`); (4) het gedeeltelijke grootboek, dat budget 0 geeft. Statistieken winnen altijd. Geen omvormer- of acu-instelling.

**Leeg laten?** Prima; er verandert niets. Leeg behoudt de opgeslagen waarde; vink **Wissen** aan om hem te verwijderen.

---

## Stap 5: Prices and forecast

### Frank Quarter Prices instance

`frank_entry_id`
**Wat kies ik?** Je geconfigureerde Frank Quarter Prices-instantie.

**Verplicht:** nee. Laat leeg om alleen de ingebouwde prijsmotor te gebruiken.

**Waarom een instantie en geen entiteit?** Zo blijft de koppeling werken als je later een
entiteit hernoemt.

**Ontbreekt Frank?** Dan hoef je niets te doen: het veld verschijnt niet en Alpha EMS
is gewoon toe te voegen. [Frank Quarter Prices](requirements.md#3-frank-quarter-prices)
is alleen een optionele terugval.

### Solcast PV Forecast instance

`solcast_entry_id`
*Je ziet dit veld alleen als je* Use a PV forecast source *hebt aangezet.*

**Wat kies ik?** Je geconfigureerde Solcast-instantie. **Verplicht:** ja, als de
voorspelling aan staat.

---

# Deel 2 — De optiepagina's

**Instellingen → Apparaten en diensten → Alpha EMS Manager → Configureren** geeft een
menu met vier pagina's.

## Optiemenu

Het optiemenu is een skelet per apparaatcategorie, in deze volgorde: **Accu**, **Net en meter**,
**Zon**, **EV**, **Boiler**, **Airco**, **Leverancier en tarief** (met wettelijke waarden en
handelseconomie), **Noodstroom** (storing, prioriteiten en reserve), **Voorkeuren** en
**Geavanceerd** (besturing, energiedashboard en geleerde waarden). Boiler en Airco openen nu
dezelfde pagina, met zowel de boiler- als de aircoinstellingen. Een categorie verschijnt alleen als het installatieprofiel die
apparatuur bevat; leverancier, voorkeuren en geavanceerd zijn altijd zichtbaar. Airco-, boiler-
en weerinstellingen staan bij de items Boiler en Airco; de sturingskeuze, de
boilertemperaturen, de vertrektijd en de energie van de auto bij Voorkeuren (dezelfde velden als
de stap in de installatiewizard); de tarief-, leveranciers- en prijsbronvelden bij Leverancier en
tarief en Geavanceerd. Elke instelling
staat op precies één pagina. De vroegere pagina *Bronnen* is verdeeld over Net en meter, Zon,
Accu en EV; *Accuplanning* is onderdeel van Accu. Opgeslagen
waarden en sleutels blijven ongewijzigd.

Op de Boilerpagina kies je ook de boiler-energiesensor (`boiler_energy_entity`, apparaatklasse energie) en de boiler-vermogenssensor (`boiler_power_entity`, apparaatklasse vermogen). De sensoren worden alleen gelezen; er wordt niets naar de boiler gestuurd. Een vermogenssensor die ook de huis-, net-, zonne-, batterij-, EV- of een ander apparaat-vermogenssensor is, wordt geweigerd, omdat de boiler dan dubbel geteld zou worden. Zodra hier een sensor is ingesteld, is de boilerrij op de energiedashboardpagina alleen-lezen. Vink het wisvakje aan om een sensor te verwijderen.

## Bronnen (Sources)

Dezelfde sensoren als bij de installatie, plus drie velden die alleen hier staan. De
volgorde op het scherm is: house load, daily house load, battery SoC, battery power,
battery sign, has PV, PV power, grid power, grid sign, Frank, PV-voorspelling, Solcast,
EV-lader, Solcast-locaties, teruglever-teller.

Alles wat hierboven al is uitgelegd, geldt onveranderd. Drie aanvullingen:

### PV production power (op deze pagina)

Hier is het veld technisch optioneel, maar als *This system has solar panels* aan staat
en je het leegmaakt, krijg je een foutmelding. Wil je de PV-sensor echt weg, zet dan
eerst de schakelaar uit.

### Solcast sites that belong to this system

`selected_solcast_site_ids` — *Je ziet dit veld alleen als:* de PV-voorspelling aan staat, er een Solcast-instantie is
gekozen, Solcast bereikbaar is, én de locaties konden worden uitgelezen.

**Wat kies ik?** De daken die bij *dit* huis horen. Een Solcast-account kan ook daken van
een ander adres bevatten.

**Standaard:** alle gevonden locaties.

Een locatie die Solcast niet meer aanbiedt blijft in de lijst staan, gemarkeerd met
*(no longer offered by Solcast)*, zodat hij niet stilletjes verdwijnt.

### Velden leegmaken

Op deze pagina kun je *daily house load*, *EV charger power*, *cumulative grid export
counter*, *PV production power* en *Solcast instance* echt leegmaken; de eerdere waarde
wordt dan gewist.

De **instantienaam** kun je hier niet wijzigen. Dat doe je door de integratie zelf te
hernoemen in Home Assistant — en onthoud dat dat je entiteit-ID's niet meeverandert.

---

## Accuplanning (Battery planning)

Dezelfde vijf velden als installatiestap 2: capaciteit, minimum SoC, maximaal laden,
maximaal ontladen, rendement.

**Eén verschil, en het is belangrijk.** Capaciteit, maximaal laden en maximaal ontladen
zijn hier **optioneel**. Maak je er één leeg, dan gaat Alpha EMS niet gokken: de
accuplanning wordt *unavailable* met een reden erbij, en de entiteiten die daarvan
afhangen worden `unknown`. Leren en voorspellen gaan gewoon door.

Minimum SoC en rendement kun je niet leegmaken; die hebben altijd een waarde.

---

## Regeling (Control)

Drie instellingen.

### Export safety margin

`control_export_margin_percent` — **Wat is dit?** Een veiligheidsmarge op hoeveel je aansluiting nog kan opnemen voordat
er ongewenst wordt teruggeleverd.

**Eenheid:** %. **Bereik:** 0 – 50, stap 1. **Standaard:** `10`.

**Waarvoor?** Je huisverbruik kan veranderen tussen het moment van meten en het moment
van sturen. Deze marge vangt dat op.

**Wanneer aanpassen?** *Geavanceerd.* Hoger maakt Alpha EMS voorzichtiger en de
commando's kleiner.

### Grid energy budget per charge run

`grid_charge_budget_kwh` — **Wat is dit?** Een bovengrens op hoeveel kWh er per laadsessie van het net gekocht mag
worden.

**Eenheid:** kWh. **Bereik:** 0,0 – 50,0, stap 0,1. **Standaard:** `0.0`.

⚠️ **`0` betekent: geen limiet — niet: niet kopen.** Wil je niet van het net kopen, zet
dan *Allow buying from the grid* uit op de pagina Handel en accu-economie (menu-item *Leverancier: handel en economie*).

**Wanneer aanpassen?** *Alleen aanpassen als* je bewust een plafond per sessie wilt.

### Allow Alpha EMS to send commands

**Wat is dit?** De hoofdschakelaar voor het versturen van commando's
(`control_execution_enabled`).

**Standaard: uit.**

| | |
|---|---|
| **UIT** | Alpha EMS rekent alles uit en stuurt niets — ook niet in *Live*. |
| **AAN** | Commando's mogen verstuurd worden, **mits** Control Mode op *Live* staat. |

Dit is één van de twee toestemmingen. De andere is de entiteit **Control Mode**, en de
één impliceert de ander niet. Zie [Veiligheid en bediening](control-and-safety.md).

⚠️ **Let op:** zet dit pas aan nadat je in *Shadow* hebt gezien wat Alpha EMS zou doen.

### Alpha EMS-dashboard aanmaken en bijwerken

**Wat is dit?** Alpha EMS maakt een dashboard met de naam *Alpha EMS* (`/alpha-ems`)
en werkt het bij na een upgrade (`auto_dashboard`).

**Standaard: aan.**

| | |
|---|---|
| **UIT** | Alpha EMS maakt het dashboard niet aan en werkt het niet bij. Een bestaand dashboard blijft precies zoals het is. |
| **AAN** | Het dashboard wordt bij de eerste start aangemaakt en na een upgrade opnieuw opgebouwd, **alleen zolang je het niet hebt aangepast**. |

Heb je het dashboard aangepast, dan laat Alpha EMS jouw versie staan en toont het de
reparatiemelding *Alpha EMS-dashboard is aangepast*. Voor het nieuwe dashboard
verwijder je het onder *Instellingen → Dashboards* en laad je de integratie opnieuw.
Andere dashboards worden nooit aangeraakt, en het dashboard blijft staan als je de
integratie uitlaadt of verwijdert.

**Apparaten per ruimte.** Het dashboard heeft een weergave *Apparaten per ruimte* met de
apparaten van je energiedashboard: één sectie per ruimte, één kaart per apparaat, onder de echte
apparaatnaam en functie. Weet Alpha EMS niet zeker wat een apparaat is, dan zegt de kaart dat en
kun je in het herstelbericht *Apparaat … heeft een functie nodig* de rol kiezen. Zie
[Dashboardvoorbeeld](dashboard.md#apparaten-per-ruimte).

### Weerentiteiten (optioneel)

**Wat is dit?** Twee optionele `weather`-entiteiten (`weather_entity` en
`weather_fallback_entity`): de primaire en een tweede bron voor de weersvoorspelling.
**Standaard: leeg.** Maak een veld leeg om het te verwijderen.

### Primary and second weather source

De primaire entiteit (`weather_entity`) is de bron waaruit Alpha EMS de
temperatuurvoorspelling leest. De tweede entiteit (`weather_fallback_entity`) wordt
alleen gebruikt als de primaire geen bruikbare voorspelling heeft. Kies een entiteit
van een weerintegratie met een uurlijkse voorspelling, bijvoorbeeld
`weather.test_primary` en `weather.test_secondary`.

Geeft geen van beide een bruikbare voorspelling, dan doorloopt Alpha EMS een keten
van vijf stappen en gebruikt de eerste die werkt: (1) de primaire entiteit, (2) de
tweede entiteit, (3) de opgeslagen voorspelling (alleen het toekomstige deel,
hoogstens 12 uur oud), (4) een seizoensprofiel per maand en lokaal uur, (5) de
huidige temperatuur herhaald. Een voorspelling is verouderd, en wordt overgeslagen,
als hij ouder is dan 3 uur (uurlijks) of 12 uur (dagelijks). Vanaf stap 3 verschijnt
de melding **Weersverwachting verminderd**; die verdwijnt na 3 planningsrondes met
een live bron.

### Check the forecast with weather.get_forecasts

Controleer een bron voordat je erop vertrouwt: open **Ontwikkelhulpmiddelen → Acties**
en roep `weather.get_forecasts` aan met `type: hourly` voor je entiteit (bijvoorbeeld
`weather.test_primary`). Staat er in het antwoord een lijst met uurlijkse regels met
elk een temperatuur, dan werkt de entiteit. Een leeg antwoord betekent dat de entiteit
geen uurlijkse voorspelling levert; kies dan een andere.

### Solcast stays the PV source

De weerentiteiten voeden alleen de temperatuurgestuurde voorspellingen. De
zonneproductie wordt nog steeds door Solcast voorspeld; een weerentiteit vervangt
Solcast nooit.

### The 48 h planning horizon

De planner kijkt maximaal 48 uur vooruit (maximaal 96 uur met de optie uitgebreide
horizon), afhankelijk van hoe ver de prijzen reiken. De sensor Plan horizon toont de
geplande lengte; het attribuut `max_horizon_h` toont het maximum.
Temperatuurvoorspellingen voorbij de geplande horizon worden niet voor het plan
gebruikt. Hoe goed de temperatuurvoorspelling per
voorspeltermijn is, en hoeveel het weer het verbruiksmodel verbetert, staat als
`weather_quality` in het insight-blok van de diagnostiek-download (zie
[Diagnostiek](diagnostics.md)). De verbruiks-R² is een in-sample-getal en dus een
bovengrens.

---

## Leverancier en prijzen, economie en geavanceerd

De leveranciers- en prijsinstellingen staan op vijf optiestappen. Ze scheiden wat **jij
bevestigt** (je contractgegevens) van wat **automatisch** gaat (wettelijke waarden) en van de
technische instellingen, die nu onder **Geavanceerd** staan.

| Stap-id | Paginatitel | Velden |
|---|---|---|
| `supplier` | Leverancier en prijzen (menu-item: Leverancier en tarief) | `supplier_id`, `contract_id`, `clear_supplier_id`, `clear_contract_id` (aanvinken en opslaan wist de opgeslagen waarde; een leeg veld laat de waarde staan) |
| `supplier_terms` | Bevestig je leveranciersvoorwaarden | `confirm_profile`, `confirmed_conditions`, `confirm_*` en `override_*` per component |
| `supplier_terms_next` | Bevestig je volgende leveranciersvoorwaarden | Dezelfde velden (`confirm_profile`, `confirmed_conditions`, `confirm_*`, `override_*`) voor het aankomende profiel, zodat het vóór de ingangsdatum bevestigd is; elke inkoopopslag- en vast-bedrag-override heeft een incl. btw-schakelaar (ook op de leveranciersvoorwaarden-stap) |
| `supplier_advanced` | Wettelijke waarden - alleen overschrijven (menu-item: Leverancier: wettelijke waarden) | `energy_tax_eur_kwh`, `export_tax_refund_eur_kwh`, `export_floor_eur_kwh`, `feed_in_fee_eur_kwh`, `energy_tax_table`, `tax_reduction_eur_year`, `tax_reduction_from`, `registry_remote_update`, `clear_energy_tax_eur_kwh`, `clear_export_tax_refund_eur_kwh`, `clear_export_floor_eur_kwh`, `clear_feed_in_fee_eur_kwh` (aanvinken en opslaan wist de opgeslagen waarde; een leeg veld laat de waarde staan) |
| `economics` | Handel en accu-economie (menu-item: Leverancier: handel en economie) | `max_export_kw`, `grid_connection_a_per_phase`, `grid_phase_power_entity_l1`, `grid_phase_power_entity_l2`, `grid_phase_power_entity_l3`, `allow_grid_charging`, `allow_battery_export`, `battery_investment_eur`, `battery_subsidy_eur`, `other_one_time_credit_eur`, `battery_investment_date`, `pv_investment_eur`, `heat_pump_investment_eur`, `boiler_investment_eur`, `battery_investment_require_configured` (toon een niet ingestelde batterij-investering als onbekend in de financiële cijfers in plaats van 11.000 / 1.250 euro, standaard uit; geen invloed op het plan), `battery_residual_value_percent`, `battery_expected_life_cycles` (technische levensduur, slijtagedeler, standaard 10000; wint van de oude `battery_warranty_cycles`), `battery_warranty_cycles`, `calendar_life_years` (kalenderlevensduur, standaard 15), `marginal_wear_floor` (laagste marginale slijtagefactor, standaard 0.25), `battery_wear_basis` (slijtagebasis: current (standaard), marginal of throughput-bound), `dwell_run_shift` (laat een ingekort laadblok een kwartier eerder starten, standaard uit), `financial_hold_between_charges`, `named_refusal_no_open_quarter` (schrijf de vastgehouden SoC bij een hold van minstens twee kwartier tussen twee laadbeurten in plaats van het onthouden reserveniveau te houden, standaard aan; uit houdt het onthouden niveau), `financial_hold_slot_protection` (standaard aan: tijdens een laadblok blijft het onthouden reserveniveau staan en wordt de reserve eenmaal na de laatste laadbeurt geschreven, zodat een planslot vrij blijft voor een daghold; uit herstelt het stapsgewijze schrijven van `financial_hold_between_charges`), `financial_keep_adjacent_hold` (houd een financiële reserveverhoging vast door één kwartier zonder hold heen als het plan binnen het volgende kwartier weer houdt, zodat er geen eindwrite en geen wacht van 15 minuten voor de volgende verhoging komt, standaard uit), `financial_raise_min_benefit_floor` (standaard uit: een financiële reserveverhoging die geen geplande lading beschermt en een bekend voordeel onder EUR 0,10 heeft, wordt overgeslagen als hold_below_min_benefit en gebruikt geen planslot), `financial_cap_reserve_at_soc` (verlaag een financieel reserveniveau op het moment van schrijven naar de live SoC, standaard aan; uit schrijft het eerder bepaalde niveau), `clear_max_export_kw`, `clear_grid_connection_a_per_phase`, `clear_battery_investment_eur`, `clear_battery_subsidy_eur`, `clear_other_one_time_credit_eur`, `clear_battery_investment_date`, `clear_boiler_investment_eur`, `clear_pv_investment_eur`, `clear_heat_pump_investment_eur` (aanvinken en opslaan wist de opgeslagen waarde; een leeg veld laat de waarde staan), `clear_grid_phase_power_entity_l1`, `clear_grid_phase_power_entity_l2`, `clear_grid_phase_power_entity_l3` |
| `advanced` | Geavanceerd: geleerde waarden (menu-item: Geavanceerd: geleerd en overrides) | `battery_throughput_cost_eur_per_kwh`, `grid_charge_margin_eur_per_kwh`, `minimum_trade_gain_eur`, `own_price_source_order`, `entsoe_token`, `price_retention_days`, `netting_ytd_balance_kwh`, plus de bron- en overschrijfvelden van de besturing en sensoren |

**Jij bevestigt** je contractgegevens op `supplier` en `supplier_terms`. **Automatisch** zijn de
wettelijke waarden (energiebelasting, teruggave exportbelasting, ondergrens teruglevering,
terugleverkosten, heffingskorting): ze staan alleen om te overschrijven op `supplier_advanced`,
en een leeg veld betekent automatisch. De technische handelsinstellingen (slijtagekosten, extra
marge, minimale winst) en de prijsbronnen (eigen prijsbron, ENTSO-E-token, prijshistorie) staan
onder `advanced`.

De pagina `economics` heeft zeven velden. **Drie beïnvloeden het plan** (`max_export_kw`,
`allow_grid_charging`, `allow_battery_export`) en **vier alleen de rapportage**. `max_export_kw`
is de exportlimiet van je aansluiting in kW. `grid_connection_a_per_phase` is de hoofdzekering per fase in A (drie fasen, 230 V aangenomen, dus 25 A is 5,75 kW per fase). Leeg betekent geen fasegrens. Het bepaalt de effectieve importlimiet (de kleinste van deze waarde en `ev_grid_import_limit_kw`). Die limiet begrenst de netimport van het uitgevoerde plan en stuurt de laadbewaking van de accu aan (zie `grid_import_guard` in de diagnostiek); het voedt ook het EV-schaduw-gezamenlijke plan (`phase_limit_binding_quarters`). Zolang de EV buiten het plan valt (stage uit of schaduw) en laadt met een recente vermogenswaarde, wordt het gemeten autovermogen van het plafond afgetrokken. Boiler en airco belasten volgens de aanname alle drie de fasen. Met de drie optionele fasesensoren (`grid_phase_power_entity_l1`, `_l2`, `_l3`, P1-vermogen per fase) houdt de bewaking ook elke fase onder de waarde per fase: import is positief, export en negatieve waarden tellen als nul en de accu-lading wordt gelijk over de drie fasen verdeeld verondersteld. De huisverbruiksensor moet de auto bevatten, omdat de bewaking de auto alleen via het huisverbruik meetelt.

In de modus Actief plant het plan ook geen accu-export naar het net meer zolang een Live-export aantoonbaar om een blijvende reden wordt geweigerd (uitvoering uit, een ontbrekende entiteit, geen failsafe-automatisering of een conflicterende functie). Export van PV-overschot blijft gepland en `max_export_kw` verandert niet. Onbekende signalen sluiten deze poort nooit; Uit en Schaduw blijven ongewijzigd.

| Instelling | Sleutel | Pagina | Beïnvloedt |
|---|---|---|---|
| Site export limit (kW) | `max_export_kw` | `economics` | **het plan** |
| Aansluitwaarde per fase (A) | `grid_connection_a_per_phase` | `economics` | het uitgevoerde plan en de laadbewaking (en het EV-schaduw-gezamenlijke plan) |
| Netfase 1 vermogenssensor | `grid_phase_power_entity_l1` | `economics` | alleen de laadbewaking: import positief, export telt als nul, gelijke verdeling van de lading over de fasen |
| Netfase 2 vermogenssensor | `grid_phase_power_entity_l2` | `economics` | alleen de laadbewaking: import positief, export telt als nul, gelijke verdeling van de lading over de fasen |
| Netfase 3 vermogenssensor | `grid_phase_power_entity_l3` | `economics` | alleen de laadbewaking: import positief, export telt als nul, gelijke verdeling van de lading over de fasen |
| Allow buying from the grid | `allow_grid_charging` | `economics` | **het plan** |
| Allow selling from the battery | `allow_battery_export` | `economics` | **het plan** |
| Minimum gain per trade | `minimum_trade_gain_eur` | `advanced` | **het plan** |
| Extra margin per grid-charged kWh | `grid_charge_margin_eur_per_kwh` | `advanced` | **het plan** |
| Battery wear cost floor (EUR per AC kWh, optional) | `battery_throughput_cost_eur_per_kwh` | `advanced` | **het plan** |
| Battery investment (gross) | `battery_investment_eur` | `economics` | Battery Return en de slijtagekosten (leeg: 11.000 EUR; onbekend in de financiële cijfers als `battery_investment_require_configured` aan staat) |
| Subsidy received | `battery_subsidy_eur` | `economics` | Battery Return en de slijtagekosten (leeg: 1.250 EUR) |
| Other one-time credit | `other_one_time_credit_eur` | `economics` | Battery Return |
| Purchase date | `battery_investment_date` | `economics` | alleen rapportage |
| Solar panels investment | `pv_investment_eur` | `economics` | alleen rapportage |
| Heat pump or air conditioner investment | `heat_pump_investment_eur` | `economics` | alleen rapportage |
| Boiler investment | `boiler_investment_eur` | `economics` | alleen rapportage |

Dat onderscheid is belangrijk: je investeringsbedrag invullen verandert **niets** aan
wanneer je batterij handelt. Het bepaalt alleen wat de sensor *Battery Return* laat zien.

### Minimum gain per trade

**Wat is dit?** Het bedrag dat één handeling minimaal moet opleveren voordat hij de
moeite waard is.

**Eenheid:** EUR. **Bereik:** 0,00 – 5,00, stap 0,01. **Standaard:** `0.10`.

**Waarvoor?** Om te voorkomen dat je plan volloopt met handelingen van twee cent. Het
wordt één keer per aaneengesloten actie gerekend, niet per kWh — en alleen voor
handelingen die Alpha EMS zelf kiest, nooit voor opgevangen zon.

**Normale keuze:** de standaard.

**`0` invullen** betekent: neem elke handeling die iets oplevert.

### Extra margin per grid-charged kWh

**Wat is dit?** Een extra eis **per kWh** bovenop het vaste minimum, voor energie die je
echt van het net koopt.

**Eenheid:** EUR/kWh. **Bereik:** 0,00 – 2,00, stap 0,01. **Standaard:** `0.0` (uit).

**Waarom naast de vorige?** Een vast bedrag schaalt niet mee. Zodra één handeling die
drempel haalt, is het volume erachter onbegrensd. Met deze marge moet elke gekochte kWh
zichzelf terugverdienen.

**Wanneer aanpassen?** *Alleen aanpassen als* je vindt dat er te veel volume wordt
verhandeld voor te weinig marge.

Je eigen zon, het zonnedeel van een gemengd kwartier, ontladen naar je huis en kopen voor
de veiligheid vallen hier allemaal **buiten**.

### Battery wear cost floor

**Wat is dit?** Wat een kWh door de batterij je aan slijtage kost. Het plan leidt dit zelf af en gebruikt de afgeleide, gebruiksafhankelijke marginale waarde als bron. Dit veld is alleen een **ondergrens** daaronder: het plan gebruikt de hoogste van de afgeleide waarde en de ondergrens.

**Afgeleide waarde en invoer.** De standaard is een investering in de installatie van 11000 EUR min 1250 EUR subsidie, netto 9750 EUR (inclusief omvormer en installatie, dus een bovengrens voor de modulekosten; een hybride boiler zit er niet in) en een nominale levensduur van 10000 cycli bij 22,8 kWh. Dat geeft 9750 / (10000 x 22,8 x 2), ongeveer 0,0214 EUR per kWh doorvoer, waarbij laden en ontladen elk worden geteld en de slijtage één keer per cyclus. Dit zijn standaardwaarden: pas investering, subsidie, restwaarde en verwachte levensduur (`battery_expected_life_cycles`, de slijtagedeler; de oudere `battery_warranty_cycles` is een verouderde alias (alleen gelezen als de nieuwe sleutel leeg is; het is een technische levensduur, niet de garantie van 3.110 cycli of 10 jaar) en de nieuwe sleutel wint als beide zijn ingevuld) aan in de economiestap zodat ze bij jouw installatie passen. De marginale waarde volgt daarna de beperkende grens van de levensduur (kalender of cycli): de geschatte cycli per jaar tegen verwachte levensduurcycli gedeeld door `calendar_life_years`, met ondergrens `marginal_wear_floor` en de capaciteitstrend. Is er geen batterij-investering bekend, dan geldt de vaste terugval `0,06` EUR per DC-kWh. De eenheid is overal EUR per kWh doorvoer.

**Slijtagebasis (`battery_wear_basis`).** `current` (standaard) houdt de hierboven beschreven kalenderfactor. `marginal` vervangt die door de marginale doorvoerslijtage: de verwachte cycli over de garantie (geschatte cycli per jaar x de 10 garantiejaren, 3650 zolang er geen gebruiksgeschiedenis is) worden vergeleken met de garantiedoorvoer van 3.110 cycli. Tot de knik is de waarde een vast deel van de doorvoergrens-slijtage, daarna stijgt ze lineair ernaartoe. `throughput_bound` verdeelt de netto investering over alle 3.110 garantiecycli. Bij beide nieuwe bases geldt de capaciteitstrend nog steeds, wint een opgeslagen ondergrens (`battery_throughput_cost_eur_per_kwh`) als die hoger is, en blijft de terugvalwaarde gelijk. Een ontbrekende of ongeldige waarde telt als `current`. Het diagnostiekblok voor slijtage toont `wear_basis`, `expected_cycles_over_warranty` en `wear_basis_eur_per_dc_kwh`.

**Garantievoorwaarden en hun status** (AlphaESS, Warranty Conditions for the AlphaESS Residential Product SMILE-G3 Series, EU, systemen geïnstalleerd vanaf 2026-01-01; PDF 20260115044658444_1083101_685473):

| Voorwaarde | Waarde | Status |
|---|---|---|
| Garantiejaren | 10 | `confirmed` (document s1.1) |
| Gegarandeerde doorvoer | 3,11 MWh per kWh bruikbaar (3110 cycli) | `confirmed` (document s1.2) |
| Capaciteit aan het einde van de garantie | 70 % | `confirmed` (document s1.2) |
| Restwaarde | 40 % | `assumption` (economisch, niet uit het document) |
| Productfamilie | SMILE-G3 | `assumption` (de geïnstalleerde familie is niet geverifieerd) |

Restwaarde en capaciteit aan het einde van de garantie zijn verschillende dingen. De restwaarde is economisch: wat de batterij aan het einde van zijn leven nog in euro's waard is, en die verlaagt de slijtage per kWh. De capaciteit aan het einde van de garantie is fysiek: het deel van de oorspronkelijke capaciteit dat de leverancier garandeert, en dat komt nooit in de eurowaarde.

**Werking van de ondergrens.**

- Een waarde boven de afgeleide waarde wordt de ondergrens en het plan gebruikt die. Ze telt per AC-kWh door de batterij, in beide richtingen. In rustige perioden kan de ondergrens boven de afgeleide waarde liggen, dus een oude opgeslagen waarde blijft de slijtage verhogen tot je het veld leegmaakt.
- `0` (of een negatieve waarde) heeft geen effect: het resultaat is precies gelijk aan geen waarde.
- Om terug te gaan naar de afgeleide waarde maak je het veld leeg in de geavanceerde stap en sla je op.
- Er was geen migratie nodig: opgeslagen waarden zijn ongewijzigd. De oude onaangeroerde standaard `0,005` werd al verwijderd door de migratie 2.9 naar 2.10; `0,0`, `0,02`, `0,037` en `0,05` blijven staan en werken als ondergrens.

Het diagnostics-blok `wear_cost` toont de waarde, de `source` (`derived`, `fallback` of `floor`), de `capacity_source` (`system` of `option`), de garantiebasis en de invoer. Het toont ook de onderbouwde garantievoorwaarden en waar de ondergrens vandaan komt; de exacte velden staan in de diagnostics-documentatie. De `basis` is `dc_discharge`: de slijtage per dag en per afgesloten dag in het nettorendement is precies deze waarde maal de gemeten DC-ontlading, nooit laden plus ontladen.

**Eenheid:** EUR/kWh AC (de ondergrens), EUR per kWh doorvoer (de afgeleide waarde). **Bereik:** 0,000 – 1,000, stap 0,001. **Standaard:** geen (afgeleid).

**Normale keuze:** laat het leeg.

### Allow buying from the grid

**Standaard: uit.**

| | |
|---|---|
| **UIT** | Alpha EMS koopt geen stroom van het net om op te slaan. Je eigen zon opvangen mag nog steeds. |
| **AAN** | Inkopen mag onderdeel worden van het plan. |

⚠️ **Je eigen zon in de batterij is géén "kopen van het net".** Daar is deze schakelaar
niet voor nodig.

### Allow selling from the battery

**Standaard: uit.**

| | |
|---|---|
| **UIT** | Alpha EMS mag een verkoopkans wél berekenen en tonen, maar voert hem niet uit. |
| **AAN** | Verkopen mag onderdeel worden van het plan, en mag worden uitgevoerd zodra Control Mode op *Live* staat en het versturen van commando's aan staat. |

### Rij openen voor gepubliceerde netlading (`open_row_for_published_grid_charge`)

**Standaard: uit.** Geavanceerde opties. Mode: off by default (option open_row_for_published_grid_charge).

| | |
|---|---|
| **UIT** | Zoals voorheen: laat de grensverversing geen schemarij over voor het lopende kwartier, dan opent geen kwartier en wordt de geplande netlading als `no_schedule_row` vastgelegd, of als `no_soc_headroom` als de accu er geen ruimte voor heeft. |
| **AAN** | Is het gepubliceerde doel een uitvoerbare `grid_charge` die nu geldt en heeft het bevroren schema daarvoor geen uitvoerbare rij, dan wordt één rij toegelaten uit datzelfde doel. SoC-ruimte en de veiligheidsgrenzen beslissen nog of het start en benoemen een weigering zo niet. |

Reservevloer, de eigen 10 % ontlaadgrens van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Rij openen na een campagnegrens (`open_row_after_campaign_boundary`)

**Standaard: uit.** Geavanceerde opties. Mode: off by default (option open_row_after_campaign_boundary).

| | |
|---|---|
| **UIT** | Zoals voorheen: er verandert niets nadat een campagne op een kwartiergrens eindigt. |
| **AAN** | Eindigde een laadcampagne binnen de eerste 75 seconden van een kwartier, eindigde het vorige schema op die grens en heeft het bevroren schema geen uitvoerbare rij voor het lopende kwartier, dan wordt één rij geopend voor de geplande netlading. Het gepubliceerde netlaaddoel wordt gebruikt als dat er is; anders de rij die het LP-plan voor het lopende kwartier heeft. Nooit als het kwartier is afgebroken, als al een rij het kwartier dekt, of als de accu geen ruimte heeft (dan wordt `no_soc_headroom` vastgelegd). |

Reservevloer, de eigen 10 % ontlaadgrens van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Run behouden bij een herziening binnen één SoC-stap (`execution_carry_within_soc_step`)

**Standaard: uit.** Geavanceerde opties. Mode: off by default (option execution_carry_within_soc_step).

| | |
|---|---|
| **UIT** | Zoals voorheen: als de volgende publicatie een lopende laadrun niet meer bevestigt (bijvoorbeeld het doel wisselt van 0,387 naar 0,29 kWh en het venster verschuift), eindigt de run met `stage_a_hold`. |
| **AAN** | Een gepubliceerd doel met dezelfde intentie waarvan de energie minder dan één SoC-stap (0,4 % van de ingestelde accucapaciteit) afwijkt van die van de run, en waarvan het venster uiterlijk één kwartier na het einde van het runvenster begint, houdt de run in stand; de geaccepteerde waarden veranderen niet. Een grotere herziening, een richtingswissel, een ingetrokken doel en een onbekende accucapaciteit werken zoals voorheen. |

De eigen 10 % ontlaadgrens van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Geen kleine netlading bij een bijna volle accu (`plan_rows_suppress_charge_near_full`)

**Standaard: uit.** Geavanceerde opties. Mode: off by default (option plan_rows_suppress_charge_near_full).

| | |
|---|---|
| **UIT** | Zoals voorheen: de planrijen zijn precies wat de planner afleidde. |
| **AAN** | Een grid_charge-rij van hoogstens 0,5 kWh netenergie wordt een gewone houdrij (reden `grid_charge_below_headroom`) zolang de ruimte in de accu, (100 - SoC) / 100 x capaciteit, 1,0 kWh of minder is. Eenmaal onderdrukt blijft dat zo tot de ruimte 1,25 kWh bereikt, zodat SoC-stappen van 0,4 % de rij niet laten wisselen. Een onbekende accucapaciteit of SoC onderdrukt niets. |

De optimizer wordt niet gewijzigd; alleen de rijen die uit het afgeronde plan volgen. De eigen 10 % ontlaadgrens van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Herstart na plan-hold zonder afkoeltijd (`start_cooldown_after_stage_a_hold_exempt`)

**Standaard: uit.** Geavanceerde opties. Mode: off by default (option start_cooldown_after_stage_a_hold_exempt).

| | |
|---|---|
| **UIT** | Zoals voorheen: een start na een eigen stop wordt tot 900 s geweigerd met `cooldown`, behalve na een `window_ended`-stop in het volgende venster. |
| **AAN** | Een start in dezelfde richting binnen hetzelfde kwartier na een stop met reden `stage_a_hold` wordt niet door de afkoeltijd geweigerd. Een richtingswissel, een vermogensverhoging en elke andere stopreden blijven onder de afkoeltijd. |

De eigen 10 % ontlaadgrens van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Exportrij lopend kwartier (`export_running_quarter_row`)

**Standaard: aan (noodschakelaar).** Geavanceerde opties. Een opgeslagen configuratie zonder de sleutel telt als aan; een expliciete uit herstelt het gedrag van beta.117. Vereist `execution_single_authority`.

| | |
|---|---|
| **UIT** | Zoals voorheen (beta.117): een herplanning bereikt het bevroren schema een kwartier te laat, dus de exportrij voor het kwartier dat dan al loopt blijft een bevroren hold en er wordt niets geëxporteerd. |
| **AAN** | Exporteert het planbeeld in het lopende kwartier en is er nog geen vermogen in geschreven, dan volgt de rij van dat kwartier het planbeeld en wordt uitgevoerd. Blijft de rij bevroren (bijvoorbeeld door een live hold-besluit), dan staat de reden in `export_not_armed` (bron `open_row_refresh`). Een vermogensrest onder het apparaatminimum bij een exportkwartier dat zijn energie al leverde (binnen de meettolerantie van 0,01 kWh) wordt niet meer als `power_below_device_minimum` vastgelegd. |

Reservevloer, de eigen 10 %-afsluiting van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Laatste slot vrijgeven zonder nachtlading (`release_last_slot_without_night_charge`)

**Standaard: uit.** Geavanceerde opties. Wordt nooit door een migratie aangezet.

| | |
|---|---|
| **UIT** | Zoals voorheen: het laatste dagelijkse financiële reserve-schrijfslot blijft gereserveerd voor een hold van minstens 0,10 euro en minstens 60 minuten (of een hold die een geplande lading beschermt). Andere holds worden geweigerd en geteld onder `hold_last_slot_reserved`. |
| **AAN** | Het laatste slot staat ook open voor een hold die op zichzelf niet de moeite waard is, als er geen netgevoede lading voorligt in het plan en geen daglange hold gepland is. Het dagelijkse schrijfbudget blijft 4. |

Dit verschilt van `reserve_slot_requires_grid_charge`: die optie geeft het lading-vooruit-slot vrij (het slot dat achterblijft zolang er een lading voorligt) als alleen PV-gevoede lading gepland is, terwijl deze optie het laatste slot vrijgeeft voor een hold die niet de moeite waard is. Verandert de vrijgave het oordeel, dan is diagnostics `backup_reserve.last_slot_released_no_night_charge` waar. Het plan, de reservevloer, de eigen 10 %-afsluiting van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Kwartieroverdracht (`quarter_handover_continues`)

**Standaard: aan.** Geavanceerde opties. Een opgeslagen configuratie zonder de sleutel telt als aan; expliciet uit herstelt het gedrag van beta.113.

| | |
|---|---|
| **UIT** | Zoals voorheen (beta.113): eindigt een ontlaadrij en dekt geen uitvoerbare rij het volgende moment, dan stopt de dispatch met `quarter_expired`. |
| **AAN** | Volgt op de afgelopen ontlaadrij een rij die ook ontlaadt en precies op de grens begint, dan loopt de run door zonder stop of herstart-schrijfactie. Is die volgende rij kleiner dan de minimale levering van de actuator (niet uitvoerbaar), dan blijft de dispatch actief en vervangt één nul-vermogenschrijfactie het setpoint van de vorige rij. Een ontlaadrij gevolgd door een niet-ontlaadrij of een gat stopt nog steeds met `quarter_expired`. |

De eigen ontlaadgrens van 10 % van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Minimale exportcampagne-energie (`export_campaign_min_kwh`)

**Standaard: 0 (uit).** Geavanceerde opties, in kWh batterij-AC-energie. Een opgeslagen configuratie zonder de sleutel telt als 0. Het opslaan van het geavanceerde formulier slaat de standaard 0,0 op in de opties.

| | |
|---|---|
| **0 (UIT)** | Zoals voorheen: de exportcampagne loopt van het eerste exportkwartier tot het laatste uitvoerbare exportkwartier, dus eigenverbruikkwartieren ertussen blijven erin. |
| **Boven 0** | Exportkwartieren worden gesplitst in reeksen die in de tijd aaneensluiten (een kwartier met een andere actie beëindigt een reeks). De eerste reeks waarvan de batterij-AC-energie het minimum haalt wordt gepubliceerd; kleinere reeksen worden niet gepubliceerd, dus er volgt geen reservevrijgave en geen exportstart. Haalt geen enkele reeks het minimum, dan wordt geen exportcampagne gepubliceerd. |

Een te hoog minimum onderdrukt ook kleine, rendabele exports. Alleen het gepubliceerde exportdoel verandert: de reservevloer, de eigen ontlaadgrens van 10 % van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Geplande actie volgt het model (`planned_action_follows_model`)

**Standaard: uit.** Geavanceerde opties. Wordt nooit door een migratie ingeschakeld.

| | |
|---|---|
| **UIT** | Zoals voorheen: een hold die de planweergave als eigen verbruik modelleert, wordt in `quarter_history` vastgelegd met `planned_action` `hold`, naast de gemodelleerde (niet-nul) geplande batterij-energie. |
| **AAN** | Zo'n gemodelleerde hold wordt vastgelegd als `self_consume`, zodat label en gepland getal overeenkomen. Een echte hold (geen batterijstroom, niet gemodelleerd) blijft `hold` met geplande energie 0. De hold-lek- en hold-aanpassingsbewijzen tellen een gemodelleerde hold dan niet meer als hold. De oorspronkelijke beslissing blijft zichtbaar in `execution.hold_execution`. |

Er wordt in beide gevallen niets naar de omvormer geschreven.

### Kwartierstart in de grenstick (`quarter_start_same_tick`)

**Standaard: uit.** Geavanceerde opties.

| | |
|---|---|
| **UIT** | Zoals voorheen: vanaf de start van een kwartier tot de grensvernieuwing klaar is (ca. 30 s, hoogstens 120 s) stelt de fysieke tick niets bij en start hij niets. |
| **AAN** | Bevat het bevroren schema, vóór de grens toegelaten, al een uitvoerbare rij die precies op de grens begint, dan handelt de grenstick direct (geen extra stop- en startpaar). Zonder zo'n rij wacht de tick nog op de vernieuwing. |

De eigen ontlaadgrens van 10 % van de omvormer en de omvormerregisters worden nooit gewijzigd. Zie de diagnostiekpagina voor de oorzaak.

### Jaarwisseling als eigen dagtype (`holiday_period_day_type`)

**Standaard: uit** (`DEFAULT_HOLIDAY_PERIOD_DAY_TYPE = False`). Geavanceerde opties.

| | |
|---|---|
| **UIT** | Zoals voorheen: 25/26 december en 1 januari tellen als weekenddag, 24 en 27 tot en met 31 december als gewone werkdag. `baseline_definition` en de vingerafdruk van de voorspelling blijven ongewijzigd. |
| **AAN** | 24, 25, 26, 27, 28, 29, 30 en 31 december en 1 januari vormen een eigen dagtype `holiday_period`, dat boven weekend en feestdag gaat. Een doeldag in die periode wordt voorspeld uit eerdere dagen van hetzelfde type, en historiedagen op die data krijgen hetzelfde type. `day_type_reason` houdt de feestdagnaam voor 25/26 december en 1 januari en meldt `holiday_period` voor de overige dagen. |

Eerlijke beperking: een terugkijkvenster met minder dan `MIN_OBSERVATIONS_PER_WINDOW` (2) waarnemingen van het type valt af en valt terug op alle dagen, en met minder dan `MIN_DAYS_FOR_DAY_TYPE` (2) geleerde dagen van het type worden alle dagen gepoold. Zolang er geen jaarwisseling is geleerd, is het resultaat gelijk aan de huidige voorspelling. Het type volgt uit de datum; er wordt niets nieuws opgeslagen. Er wordt niets naar de omvormer geschreven.

### Geleerde basis zonder airco (`learned_base_subtract_airco`)

**Standaard: uit** (`DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO = False`). Geavanceerde opties.

| | |
|---|---|
| **UIT** | Zoals voorheen: de geleerde basislast (voorspelling, leerbuckets, gemeten basislijn) is de huismeting min alleen de EV, dus de airco-energie zit in de basis. |
| **AAN** | Met een apparaat in de rol `airco` wordt de airco-submeterenergie per kwartier ook afgetrokken, net als de EV. Een kwartier zonder airco-meting valt weg, nooit als nul geteld. De `baseline_definition` van voorspellingssnapshots krijgt het achtervoegsel `+airco`. |

De kwaliteitsteller (`baseline_valid_count`, `baseline_total_kwh`) blijft in beide standen alleen-EV. Er wordt niets naar de omvormer geschreven.

### Externe-installatiekwartieren overslaan (`learning_skip_external`)

**Standaard: uit** (`DEFAULT_LEARNING_SKIP_EXTERNAL = False`). Geavanceerde opties.

| | |
|---|---|
| **UIT** | Zoals voorheen: elke gesloten dag is leerbewijs. Het diagnostiekblok `bias_evidence.external_quarters` telt alleen de dagen en kwartieren die overgeslagen zouden zijn. |
| **AAN** | Een dag met minstens één kwartier met de tag `external_installation` (verstoord door een herstart, installatie, update of herlaad) wordt door de leerders en de modelfoutstatistieken overgeslagen, en de diagnostiek telt hem. |

Alleen de keuze van het leerbewijs verandert. Er wordt niets naar de omvormer geschreven en het plan blijft ongewijzigd. De gemiste EUR van zulke kwartieren blijft in een eigen `external_installation`-cijfer en zit niet in het totaal van uitvoeringsfouten.

### Boilertrek gelijk aan de LP (`boiler_draw_lp_consistent`)

**Standaard: aan.** Geavanceerde opties. Een ontbrekende sleutel telt als aan; alleen een expliciete uit herstelt het oude gedrag.

| | |
|---|---|
| **UIT** | Zoals voorheen: de gemeten elektrische boiler-kWh per dag wordt met de referentie-COP (circa 3,7) omgerekend naar de geplande warmtetrek. Met een geleerde warmteverhouding overschat dat de elektrische trek van het plan met een factor van circa 2,7. |
| **AAN** | Met een geleerde warmteverhouding gebruikt dezelfde omrekening de eigen kWh warmte per kWh elektriciteit van de LP, zodat de LP weer de gemeten elektrische kWh besteedt. Zonder geleerde waarde verandert er niets. Ondergrens en bovengrens van de trek blijven gelden. |

`draw_basis` in de boilerdiagnostiek toont `learned_draw_kwh_el`, `planned_draw_kwh_el` en `conversion`. De afschakeling van de omvormer, de registers en de noodreserve worden nooit aangepast.

### Stuurschrijfacties serialiseren (`serialize_control_writes`)

**Standaard: aan.** Geavanceerde opties. Een ontbrekende sleutel telt als aan; alleen een expliciete uit herstelt het oude gedrag.

| | |
|---|---|
| **UIT** | Zoals voorheen: elke stuurschrijfactie wordt in volgorde verstuurd, ook als een eerdere schrijfactie naar dezelfde entiteit, of de Home Assistant-automatisering die daardoor startte, nog loopt. |
| **AAN** | Een schrijfactie naar een entiteit waarvan de vorige schrijfactie nog wordt afgewacht, wordt overgeslagen (niet in de wachtrij gezet). Een schrijfactie naar de helper voor dispatchvermogen of dispatchduur terwijl de automatisering die de vorige schrijfactie startte (`automation.alphaess_update_dispatch_power`, `automation.alphaess_update_force_charging_duration_2`, modus `single`) nog loopt, wordt vastgehouden en verstuurd zodra die automatisering weer rust (hooguit ongeveer 10 seconden); van meerdere vastgehouden schrijfacties gaat alleen de laatste door, zodat het eindsetpoint altijd aankomt. Elke schrijfactie die niet direct wordt verstuurd, telt als `skipped_overlapping_writes` in het blok `control` van de diagnostiek. Schrijfacties naar andere entiteiten wachten niet. Een mislukte of geannuleerde schrijfactie geeft de entiteit vrij. Zonder die automatiseringen wordt niets vastgehouden. |

Bevestigde bron: het Home Assistant-systeemlog van de installatie toonde `Already running`-waarschuwingen voor die twee automatiseringen (10 en 1 keer in 30 uur). De integratie schreef de helper twee keer binnen 0,3 tot 2,7 seconden (bijvoorbeeld force-charging-duur 3,0 en daarna 2,5), waardoor de tweede statuswijziging de `single`-automatisering raakte terwijl die nog liep.

De eigen ontlaadgrens van 10 % van de omvormer en de omvormerregisters worden nooit gewijzigd.

### Schrijfbudget in plan (`write_budget_constraint`)

**Standaard: uit.** Geavanceerde opties. Zet de optie pas aan als er praktijkbewijs van de schrijfbudget-schaduw is.

| | |
|---|---|
| **UIT** | Het plan is zoals voorheen: één berekening. De planner kent het dagelijkse schrijfbudget niet, dus een geplande hold kan door de uitvoerlaag worden overgeslagen (de batterij dekt dan het huis). |
| **AAN** | Na de eerste berekening toetst de planner de geplande holds aan het schrijfbudget (de schaduw `write_feasibility`). Kon een hold niet worden uitgevoerd, dan mag die kwartieren niet meer vasthouden: ze worden self-consume-kwartieren en het plan wordt nog eens berekend. Hooguit 2 berekeningen; mislukt de tweede, of laat die niet minder onhaalbare holds over, dan blijft het eerste plan. |

Met de optie aan krijgt ook de ontlaadlimiet van het plan dezelfde marge van 5 % die laden al heeft (de limiet wordt met 0,95 vermenigvuldigd, bovenop een eventueel geleerde limiet). Ontwerpkeuze: alleen een marge, er is geen ontlaad-SoC-bandentabel. Met de optie uit blijft de ontlaadlimiet ongewijzigd.

De optie haalt alleen holds weg. De noodreservevloer, de eigen 10 %-afschakeling van de omvormer en de omvormerregisters worden nooit aangepast. De twee kosten staan in `write_feasibility.lp_constraint` van de diagnostiek.

### Planrijen begrenzen op haalbaar vermogen (`planner_cap_rows_on_achievable_power`)

**Standaard: aan** (sinds de #5234-replay). Geavanceerde opties.

Uitkomst van de synthetische aan/uit-replay (`scripts/benchmark_cap_rows_replay.py`, verzonnen avond zoals 30-12, 24 kwartieren, ontlaadband 7 kW bij 50-70 % SoC, slijtage 0,05 EUR per DC-kWh, plan open-loop uitgevoerd tegen de ware band; 15 gevallen, alleen totalen): rijen boven de band 30 uit tegenover 0 aan (2 van 24 kwartieren per geval); opgetelde nettokosten incl. slijtage uit -26,955, aan -35,920 (verschil -8,965, lager is beter), slijtage 16,960 uit tegenover 18,120 aan, verplaatste energie 334,7 kWh uit tegenover 357,2 kWh aan. Het netto resultaat met de begrenzing aan is niet slechter, dus de standaard is aan. Beperkingen: synthetische data, één bandvorm, open-loop uitvoering.

| | |
|---|---|
| **UIT** | Het plan is zoals voorheen: één geleerde limiet, gelezen bij de SoC aan het begin van de planning, begrenst elk kwartier. |
| **AAN** | Elke geplande laad- en ontlaadrij wordt begrensd op de geleerde limiet (`min(ingesteld, door de bewaker goedgekeurd geleerd)`) van de band van de SoC waarmee dat kwartier naar verwachting begint, per richting (7 kW betekent hooguit 1,75 kWh per kwartier). Het plan wordt opnieuw berekend met de verlaagde grens op de rijen boven hun grens (hooguit 6 rondes); energie boven de grens gaat naar een ander kwartier of vervalt. Mislukt een nieuwe berekening, dan blijft het vorige plan. |

De scalaire limiet bond niet omdat hij één keer wordt gelezen, bij de SoC aan het begin van de planning, en dan voor de hele horizon geldt: een plan dat boven een bandgrens begint houdt de hogere limiet voor kwartieren die in een lagere band vallen. De optie verlaagt alleen vermogen. De reservevloer, de eigen 10 %-afschakeling van de omvormer en de registers worden nooit aangepast.

### Netlaadmarge één keer tellen (`grid_margin_single_count`)

Standaard uit. Elke AC-kWh die de batterij laadt draagt de vasthouddrempel (`battery_hold_threshold_eur_per_kwh`); een van het net geladen kWh draagt daarnaast de netlaaddrempel, dus de marge telt dubbel.

| | |
|---|---|
| **UIT** | Het plan is zoals voorheen: een van het net geladen kWh draagt de netlaaddrempel en de vasthouddrempel. Er komt niets bij in het model. |
| **AAN** | De vasthouddrempel gaat per kWh netladen eraf, zodat een van het net geladen kWh alleen de netlaaddrempel draagt. PV-laden houdt de vasthouddrempel. Het model krijgt ook twee bovengrenzen per kwartier: netladen hooguit het batterijladen en hooguit de netimport; zonder die grenzen is de LP onbegrensd. De ingestelde vasthouddrempel zelf verandert niet, dus de hold-waardepoort blijft werken. |

Een replay van 21-30 december 2026 liet voor 2027 nog geen nettovoordeel zien (meer netladen, meer slijtage), daarom staat de optie uit.

### Alleen laden met PV-overschot (`pv_charge_surplus_only`)

Standaard uit. Optielabel: "Alleen laden met PV-overschot". Zonder de optie kan de optimizer PV die het huis op hetzelfde moment verbruikt als PV-laden van de batterij boeken, ook terwijl het huis van het net importeert.

| | |
|---|---|
| **UIT** | Het plan is zoals voorheen. Er komt niets bij in het model. |
| **AAN** | Per kwartier is het laden van de batterij uit PV begrensd op het PV-overschot boven het huisverbruik. De optimizer voegt per kwartier één rij toe: netladen is minstens het AC-laden min het PV-overschot (`max(0, pv - load)`). PV die naast netimport wordt verbruikt kan niet als PV-laden van de batterij worden geboekt. PV-overschot boven het huisverbruik laadt de batterij nog steeds zonder de netlaaddrempel, en netladen gaat nog steeds naar de goedkoopste kwartieren. |

Zet de optie aan als het plan alleen echt PV-overschot als PV-laden moet tonen en elke andere geladen kWh als netladen. Uit laat het plan precies zoals voorheen.

### Rolgaten tolereren (`tolerate_role_gaps`)

**Standaard in code: uit.** Geavanceerde opties. Release 1.0.0-beta.122 vraagt de installateur de optie bij de installatie **aan** te zetten, omdat het optieformulier de opgeslagen waarde bij opslaan bevriest en een gewijzigde codestandaard een installatie die het formulier al opsloeg niet bereikt. De codestandaard (`DEFAULT_TOLERATE_ROLE_GAPS`) blijft uit.

| | |
|---|---|
| **UIT** | De basislast van een dag wordt alleen uit volledige rolmetingen opgeteld, zoals voorheen. |
| **AAN** | Twee effecten. (1) Maximaal vier ontbrekende airco- of boilerrolkwartieren per dag worden aangevuld (gemiddelde van de naburige kwartieren) bij het optellen van de basislast van de verwarmingsfit. (2) Voor de controle op dubbeltelling van de belasting telt een dag mee met minstens 72 gedekte kwartieren van 96 (75 procent, geschaald voor dagen van 92 en 100 kwartieren) in plaats van 88; plan en werkelijk worden over dezelfde kwartieren vergeleken. |

Terugdraaien: zet de optie weer uit wanneer de controle op dubbeltelling van de belasting na 3 geldige dagen afwijkt (Engelse zin: Switch it off again when the load double-count check deviates after 3 valid days.).

### Avondhold-meting (`evening_hold_probe`)

**Standaard: uit.** Geavanceerde opties. Alleen schaduw: wat de meting berekent wordt nooit toegepast.

| | |
|---|---|
| **UIT** | Er draait geen extra berekening; plan en diagnostiek zijn zoals voorheen. |
| **AAN** | Na elke planner-run wordt hetzelfde probleem nog vier keer opgelost: met de laadplafond-envelop uit, met de holddrempel op 0, met de eindwaarde vervangen door een constante helling (de helling van het eerste segment van de echte) en met alle drie samen. Per variant legt de diagnostiek de plankosten, het kostenverschil met het gebruikte plan, de avondhold in kWh boven de reserve en de eind-SoC vast. Dit kost vier extra berekeningen per run. |

De meting laat zien waarom de batterij 's avonds boven de reserve kan blijven staan; ze bewijst geen oplossing. De reserve, de eigen 10 %-afschakeling van de omvormer en de registers worden nooit aangeraakt. Het record is `write_feasibility.evening_hold_probe` in de diagnostiek.

### Planner-varianten (`planner_variant_shadow`)

**Standaard: uit.** Geavanceerde opties. Modus: schaduw: niets wat een variant berekent wordt toegepast.

| | |
|---|---|
| **UIT** | Er gebeurt geen extra berekening; het plan en de diagnostiek zijn als voorheen. |
| **AAN** | Na elke geslaagde planner-run wordt hetzelfde probleem één keer per geregistreerde variant opgelost, in de executor met een tijdslimiet van 10 seconden. Per variant legt de diagnostiek de status, de rekentijd, een geschat euroverschil en het aantal kwartieren vast waarvan de netto batterij-energie afwijkt van het gebruikte plan. Zonder geregistreerde variant wordt niets opgelost. |

Het eurobedrag is een schatting op vlakke prijs, geen grens. De reserve, de eigen ontlaadgrens van 10 % van de omvormer en de registers worden nooit aangeraakt. Het record is `write_feasibility.planner_variant_shadow` in de diagnostiek en staat alleen in het geheugen.

### Cap op geschatte prijzen (`estimated_price_cap`)

**Standaard: uit.** Geavanceerde opties.

| | |
|---|---|
| **UIT** | Het plan is ongewijzigd: geschatte kwartieren houden hun eigen geschatte prijs. |
| **AAN** | Een kwartier met een geschatte prijs (nog niet gepubliceerd) wordt begrensd op de prijs van dezelfde positie een dag eerder, als die positie een gepubliceerd kwartier is. Gepubliceerde kwartieren worden nooit aangepast. De begrensde reeks voedt alleen de planner en de vooruitblik. |

De cap verlaagt een prijs alleen, nooit omhoog. De reserve, de eigen ontlaadgrens van 10 % van de omvormer en de registers worden nooit aangeraakt. Wat de cap zou doen is altijd zichtbaar, ook als de optie uit staat, in `insight.price_fill.estimated_cap_shadow` in de diagnostiek.

### Battery investment (gross)

**Wat vul ik in?** Wat je batterij heeft gekost, inclusief btw en installatie.

**Eenheid:** EUR. **Bereik:** 0 – 1.000.000, stap 1. **Verplicht:** nee.

**Waarvoor?** Voor de sensor *Battery Return*, die bijhoudt hoeveel je hebt
terugverdiend, en voor de afgeleide slijtagekosten van de batterij.

**Leeg laten?** Dan geldt de standaard van 11.000 EUR bruto, samen met de standaardsubsidie
van 1.250 EUR (netto 9.750 EUR, zonder boiler). Een bedrag dat je invult gaat altijd voor,
en een expliciete subsidie van 0 blijft 0. Staat de optie `battery_investment_require_configured` aan (standaard uit), dan toont een leeg bedrag in de financiële cijfers onbekend (`battery_investment_not_configured`); slijtagekosten en plan gebruiken nog steeds de standaard.

### Subsidy received · Other one-time credit

Bedragen die van je bruto-investering af gaan. Zelfde eenheid en bereik. Ze voeden *Battery Return* en de slijtagekosten. Een lege subsidie betekent de standaard van 1.250 EUR; vul 0 in voor geen subsidie. Een leeg overig tegoed betekent 0.

### Purchase date

**Wat is dit?** De aankoopdatum, om de terugverdienperiode vanaf het juiste moment te
rekenen.

**Leeg laten?** Dan wordt de periode niet vermeld; de rest van de sensor werkt gewoon.

⚠️ **Bekend gedrag:** deze vier optionele geldvelden kunnen op dit moment niet meer
worden *leeggemaakt* via de interface. Vul je er één in en maak je hem later leeg, dan
blijft de oude waarde bewaard. Een andere waarde invullen werkt wel gewoon.

### Tariefregels en leverancier (optioneel)

**Wat is dit?** De optionele wettelijke velden op de pagina "Wettelijke waarden - alleen overschrijven" (menu-item *Leverancier: wettelijke waarden*) (leeg betekent automatisch): de energiebelasting (`energy_tax_eur_kwh`, `energy_tax_table`), `export_tax_refund_eur_kwh`, `export_floor_eur_kwh`, `feed_in_fee_eur_kwh`, je eigen heffingskorting per jaar (`tax_reduction_eur_year` met `tax_reduction_from`: gebruikt door de contractvergelijking vanaf het kalenderjaar van die datum; leeg betekent de ingebouwde waarde). De leverancierskeuze (`supplier_id`, `contract_id`) blijft op de pagina Leverancier en prijzen.

**Leeg laten?** Dan worden de leveranciersvoorwaarden niet gebruikt. De tariefregeldatum is geen veld: de regels worden automatisch gekozen en de paginabeschrijving toont de geldende datum, de bron (automatisch of een opgeslagen overschrijving) en de velden die niet bevestigd zijn. Een datum die een oudere versie heeft opgeslagen blijft gelden als overschrijving; leverancier en contract kies je samen of laat je allebei leeg.

Nadat je een leverancier en contract kiest en opslaat, volgt de stap **Confirm your supplier terms**: controleer elk component, vul eventueel je eigen waarde in en bevestig. Waarden die als onbevestigd zijn gemarkeerd (ook de regels voor 2027, die nog niet definitief zijn) worden nooit stilzwijgend toegepast. Verandert het register je profiel, dan blijven de prijzen het laatst bevestigde profiel gebruiken en vraagt een reparatiemelding om opnieuw te bevestigen. Details: [Economie: leveranciersregister](economics.md#leveranciersregister-regels-voor-2027-en-bevestiging).

---

## Noodreserve voor back-up

Optionele optiepagina, standaard uit. Wanneer ingeschakeld vervangt een automatische reserve
die het risico op een stroomstoring volgt de handmatige minimumreserve; de fysieke
veiligheidsgrenzen blijven gelden. Locatie, postcode en API-sleutel blijven op deze
installatie. Alle velden, bronnen, standaardwaarden en dashboardkaarten staan beschreven in
[Noodreserve voor back-up](emergency-reserve.md).

---

## De twee sign conventions

Dit is de instelling waar het vaakst iets misgaat, en de gevolgen zijn groot: met een
verkeerde conventie leest Alpha EMS laden als ontladen, of afnemen als terugleveren.

### De batterij testen

1. Kijk naar je batterij op een moment dat hij **duidelijk aan het laden is**.
2. Kijk naar de waarde van je *Battery power*-sensor.
3. Staat er een **min** voor (`-1200 W`)? → kies *Negative means charging*.
4. Staat er **geen** min voor (`1200 W`)? → kies *Positive means charging*.

Voor AlphaESS is de eerste bijna altijd de juiste; die is dan ook de standaard.

### Het net testen

1. Kijk op een moment dat je **zeker weet dat je afneemt** — 's avonds, geen zon, geen
   batterij die ontlaadt.
2. Kijk naar je *Grid power*-sensor.
3. `+1200 W` → kies *Positive means importing from the grid*.
4. `-1200 W` → kies *Negative means importing*.

### Hoe zie je dat het fout staat?

Download de diagnostiek en kijk naar de energiebalans. Bij een omgekeerd teken is het
verschil tien tot twintig keer groter dan de toegestane marge — dat valt meteen op. Zie
[Diagnostiek](diagnostics.md#is-de-energiebalans-gezond).

---

## Volgende stap

[Hoe werkt Alpha EMS?](how-it-works.md) · [Veiligheid en bediening](control-and-safety.md)
