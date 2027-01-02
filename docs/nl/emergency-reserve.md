🇳🇱 **Nederlands** | 🇬🇧 [English](../en/emergency-reserve.md)

# Noodreserve voor back-up

Een optionele functie voor woningen waar de batterij het huis tijdens een stroomstoring van
stroom kan voorzien. Wanneer ingeschakeld houdt Alpha EMS een deel van de batterij vast als
**noodreserve**. Die groeit mee met het risico op een stroomuitval en wordt weer
vrijgegeven als het risico voorbij is.

De functie staat **standaard uit**. Niets op deze pagina verandert het gedrag totdat je haar
inschakelt in de opties (pagina **Noodreserve voor back-up**, menu-item *Noodstroom: reserve*).

## Drie verschillende grenzen

| Grens | Wat het is | Wie het bepaalt |
|---|---|---|
| **Fysieke ondergrens** | De laagste laadtoestand die batterij of omvormer toestaat | De hardware en je veiligheidsinstellingen |
| **Economische reserve** | Energie die je bewaart voor de komende avond omdat die meer waard is dan nu verkopen ([de reserve](how-it-works.md#de-reserve)) | De planner, uit prijzen en voorspellingen |
| **Noodreserve** | Energie die je bewaart zodat het huis een stroomstoring kan overbruggen | Deze functie, uit het risiconiveau |

Ze zijn bewust gescheiden. De planner gaat nooit onder de fysieke ondergrens en houdt de
grootste van economische reserve en noodreserve aan; ze worden niet opgeteld.

Als de noodreserve is ingeschakeld, **vervangt ze de handmatige minimumreserve** (de
minimale laadtoestand op de pagina Batterijplanning). De **fysieke veiligheidsgrenzen van de
batterij blijven altijd gelden**.

## Risiconiveaus en standaarddoelen

Het risiconiveau bepaalt de doel-laadtoestand. Standaardwaarden (allemaal instelbaar):

| Niveau | Wanneer | Standaarddoel |
|---|---|---|
| Normaal | Geen verhoogd risico | 30 % |
| Winter | Gemiddelde voorspelde buitentemperatuur onder 5 °C | 40 % |
| Verhoogd | Waarschuwing voor wind, storm, onweer of ijzel, of een lopende ongeplande storing | 60 % |
| Storm | Ernstige weerswaarschuwing | 80 % |
| Aangekondigd | Een geplande onderbreking van het net die binnen 48 uur begint of loopt | 100 % |

Het hoogste geldende niveau wint. Verhogen gaat direct; verlagen wacht tot het risicovenster
voorbij is plus een minimale wachttijd van twee uur, zodat de reserve niet heen en weer
springt.

### Hoeveel er echt wordt vastgehouden

Het doel is een ondergrens, geen plafond. Het EMS bepaalt de reserve uit de energie die het
huis naar verwachting nodig heeft in het risicovenster (standaard ongeveer 4 uur als er geen
venster bekend is), begrensd door je kritieke belasting en het maximale back-upvermogen als
je die hebt ingevuld. Het houdt **nooit minder vast dan het doel van het huidige niveau**: de verwachte belasting
kan de reserve boven dat doel tillen (tot je maximale SoC), nooit eronder.

Eén expliciete eigenaarsoptie verandert dit: **Reserve onder niveaudoel bij lage last**
(standaard uit, ook voor bestaande installaties). Staat die aan, dan volgt de reserve de verwachte
last, ook als die lager is dan het niveaudoel; dat verlaagt de noodstroomreserve onder het niveaudoel.
Nooit onder de fysieke ondergrens of de eigen ontlaadgrens van je omvormer; het EMS wijzigt die niet.
Diagnostics tonen `emergency_reserve.load_below_target_allowed`.

### Geschreven waarden en de daggrens

Het EMS schrijft de back-upreserve van de omvormer (de instelling "UPS Reserve", schaal 1 %)
alleen via de beheerde schrijver. Noodstroom- en herstelwrites gebruiken het bepaalde niveau
(30, 40, 60, 80 of 100 %, verhoogd tot de ontlaadgrens van je omvormer als die hoger is).
Financiële hold-writes gebruiken `floor(min(doel, SoC))`, dus waarden zoals 72, 92, 98 of 99 %
zijn **bedoeld**: de reserve wordt naar beneden afgerond zodat die nooit boven de laadtoestand
ligt en de omvormer nooit van het net laat laden. Met de optie `financial_cap_reserve_at_soc`
(standaard aan) wordt het niveau op het moment van schrijven nogmaals begrensd op `floor(SoC)`
met de SoC van dat moment, zodat een wachtende of herstelde verhoging die bij een hogere SoC
is bepaald nooit boven de accu staat; een geplande laadrij die dat niveau als doel heeft
behoudt haar beschermschrijfactie en het niveau komt nooit onder het noodniveau. Er wordt
nooit een waarde onder 10 % geschreven. Het noodpad doet maximaal 6 writes per dag (de teller overleeft herstarts), minstens
15 minuten uit elkaar. Financiële planwrites hebben een eigen budget van 16 per dag (15 planslots,
één gereserveerd voor het herstel) en financiële verhogingen en herbevestigingen blijven samen binnen 16 per dag.

### Zonder back-up

Zet je **Batterij heeft back-up (EPS)-uitgang** uit, dan kan de batterij het huis bij een
storing niet voeden en is er niets om voor vast te houden. De sensoren tonen het risico nog
wel, maar er wordt geen noodreserve toegepast en de back-upduur is niet beschikbaar.

## Bronnen

| Bron | Wat het levert | Wat je huis verlaat |
|---|---|---|
| KNMI / MeteoAlarm-waarschuwingsfeed (zonder sleutel) | Weerswaarschuwingen | Niets persoonlijks; je locatie wordt **lokaal** vergeleken met de waarschuwingsgebieden |
| KNMI Open Data (optionele persoonlijke sleutel) | Terugval voor de weerswaarschuwingen | Alleen het verzoek met je eigen sleutel |
| Open storingsfeed van Liander | Geplande en ongeplande storingen | Alleen de postcode van 4 cijfers |
| Home Assistant-agenda | Aangekondigde onderbrekingen die je zelf toevoegt | Niets |

Andere netbeheerders publiceren geen machineleesbare storingsfeed. Kies voor die gevallen de
netbeheerder in de opties en zet de aankondiging als afspraak in een Home Assistant-agenda;
kies die agenda in hetzelfde formulier.

### Verouderde of onbereikbare bronnen

Elke bron meldt een status, het laatste ophaalmoment en een detailtekst, zichtbaar op de
sensor **Emergency sources healthy**. Een verouderde of onbereikbare bron blijft nog twee
keer zijn normale versheidsvenster meetellen. Daarna wordt hij genegeerd en de reden noemt de
bron (bijvoorbeeld `stale_source:<naam>`, of `source_unavailable:<naam>` als hij nooit gelukt is), zodat een falende feed nooit stilletjes als
"geen risico" overkomt. Het seizoensniveau (normaal of winter) blijft altijd als ondergrens
van het risico gelden: ook voor en na een risicovenster geldt het seizoensdoel (winter
bij een gemiddelde voorspelling onder 5 °C), niet het normale doel. Het seizoen wordt per LP-stap bepaald: elk kwartier gebruikt de gemiddelde voorspelde temperatuur van de 24 uur vanaf het eigen begin, zodat een koude nacht na een zachte dag de wintertarget krijgt voor de stappen die erdoor geraakt worden. Een stap zonder temperatuurdata gebruikt het gemiddelde van de horizon; zonder voorspelling blijft het seizoen normaal. Binnen een risicovenster geldt de hoogste ondergrens van het risiconiveau en het stapseizoen.


Als het seizoensniveau van de huidige stap afwijkt van het niveau waarmee het gebruikte plan is opgelost, plant de planner direct opnieuw in plaats van op de volgende gewone planronde te wachten (trigger `season`). Dat gebeurt hoogstens één keer per wachttijd (2 uur), zodat een temperatuur die rond 5 °C schommelt geen stroom aan oplossingen veroorzaakt. Het gebruikte plan blijft geldig tot de nieuwe oplossing er is, en bij een uitgeschakelde reserve gebeurt er niets.

Een bron die niet beschikbaar, verouderd of verlopen is, staat in de redencode en in `unavailable_sources`. Dat is een gezondheidslabel. Het verhoogt het niveau nooit en het percentage ook niet; het percentage wordt verklaard door `percent_basis`.

De diagnostieksectie `emergency_reserve` heeft hiervoor drie sleutels:

| Sleutel | Betekenis |
|---|---|
| `percent_basis` | Waarom `percent` (de ondergrens van de eerste planningsstap) die waarde heeft: `target` (het doel van het niveau), `load` (de verwachte belasting in het risicovenster vraagt meer dan het doel), `floor` (de fysieke ondergrens) of `cap` (je maximale SoC). `null` voor een besluit van voor dit veld. |
| `reason_kind` | `source_status` als de redencode `source_unavailable:*` of `stale_source:*` is, anders `risk`. |
| `unavailable_sources` | Gesorteerde namen van de bronnen die verouderd, niet beschikbaar of in fout zijn (alleen namen). |
| `soc_below_step_floor` | `true` als de SoC onder de huidige stapondergrens zit (de ondergrens van de eerste planningsstap, `percent`), `false` als hij er op of boven zit. `null` zonder meting (reserve uit, of een besluit zonder meting). |
| `soc_below_level_target` | Hetzelfde ten opzichte van het doel van het huidige risiconiveau. De stapondergrens is gelijk aan het doel, tenzij de verwachte belasting die verhoogt; onder het doel is dus onder de ondergrens. |
| `minutes_below` | Minuten dat de SoC onder de stapondergrens zit. Afgeleid uit de verschillen tussen opeenvolgende tickmomenten; teruggezet op 0 zodra de SoC op of boven de ondergrens zit. `null` zonder meting. |
| `minutes_below_level_target` | Dezelfde teller ten opzichte van het doel van het niveau. |
| `last_at_or_above_step_floor` | Tickmoment (ISO) van de laatste tick op of boven de stapondergrens; `null` als die er niet was of zonder meting. |

## Configuratievelden

Alle velden staan op de optiepagina **Noodreserve voor back-up** (menu-item *Noodstroom: reserve*); zie ook
[Configuratie](configuration.md#noodreserve-voor-back-up).

| Veld | Betekenis |
|---|---|
| Noodreserve inschakelen | Hoofdschakelaar (standaard uit) |
| Batterij heeft back-up (EPS)-uitgang | Of de batterij het huis bij een storing kan voeden |
| Maximaal back-upvermogen | Optioneel, kW; begrenst de energie waarvoor de reserve wordt bepaald |
| Kritieke belasting | Optioneel, kW; de belasting die je wilt blijven voeden |
| Breedtegraad / Lengtegraad | Standaard de thuislocatie van Home Assistant; blijven op deze installatie |
| Postcode (PC4) | Optioneel, alleen 4 cijfers; gebruikt voor de storingsfeed |
| Netbeheerder | Geen, Liander, Stedin, Enexis, Westland, Coteq, Rendo of anders |
| KNMI API-sleutel | Optionele terugvalsleutel; alleen op deze installatie opgeslagen |
| Agenda | Optionele Home Assistant-agenda met aangekondigde onderbrekingen |
| Doelen (normaal, winter, verhoogd, storm, aangekondigd) | Hele procenten, standaard 30 / 40 / 60 / 80 / 100 |

De doelen mogen van normaal tot aangekondigd niet dalen; anders toont het formulier een fout.

### Een verhoging vasthouden bij een aansluitende hold

Met de optie `financial_keep_adjacent_hold` (standaard uit) wordt een financiële verhoging niet beëindigd als de planrij van nu geen hold is maar het plan binnen het volgende kwartier weer houdt. De verhoging blijft op haar niveau, zodat er geen eindwrite wordt besteed en geen wacht van 15 minuten de volgende verhoging vertraagt. De vastgehouden verhoging eindigt nog steeds bij de grens van 12 uur, als de SoC onder het verhoogde niveau zakt of als eerst een ontlaadrij komt. Een volgende hold die meer dan een kwartier weg ligt beëindigt de verhoging zoals voorheen. De writerpoorten (15 minuten tussenruimte, daggrens, laatste-slotregel) en de omvormergrens van 10 % blijven ongemoeid.

## Sensoren

Acht optionele sensoren tonen de toestand van de functie. De entiteit-ids hieronder gebruiken
de plaatsaanduiding `sensor.<device>_<key>`; zie
[Je entiteit-ids vinden](dashboard.md#je-entiteit-ids-vinden).

| Sleutel | Wat het toont |
|---|---|
| `emergency_reserve_percent` | Huidige reserve, % |
| `emergency_reserve_kwh` | Huidige reserve, kWh |
| `emergency_backup_hours` | Uren dat de energie in de reserve (`emergency_reserve_kwh`) de verwachte belasting voedt, ongeacht de huidige lading. Attribuut `usable_reserve_hours` telt alleen het deel boven de 10 % beschermingsgrens van de eigenaar |
| `emergency_reserve_reason` | Risiconiveau en reden (attributen: niveau, redencode, venster, tijd en reden van de volgende wijziging) |
| `emergency_weather_warnings` | Aantal actieve waarschuwingen (attributen noemen ze) |
| `emergency_interruptions` | Aantal bekende onderbrekingen (attributen noemen ze) |
| `emergency_reserve_cost` | Geschatte kosten van het vasthouden van de reserve, euro |
| `emergency_sources` | Aantal gezonde bronnen (attributen: status en leeftijd per bron) |

## Dashboardkaarten

Voorbeelden om te kopiëren, met standaardkaarten. Vervang `<device>` door het voorvoegsel van je apparaat.

```yaml
type: entities
title: Noodreserve
entities:
  - entity: sensor.<device>_emergency_reserve_reason
  - entity: sensor.<device>_emergency_sources
```

```yaml
type: horizontal-stack
cards:
  - type: gauge
    entity: sensor.<device>_emergency_reserve_percent
    min: 0
    max: 100
  - type: statistic
    entity: sensor.<device>_emergency_reserve_kwh
    stat_type: state
  - type: statistic
    entity: sensor.<device>_emergency_backup_hours
    stat_type: state
```

```yaml
type: entities
title: Waarschuwingen en storingen
entities:
  - entity: sensor.<device>_emergency_weather_warnings
  - entity: sensor.<device>_emergency_interruptions
  - entity: sensor.<device>_emergency_reserve_cost
```

```yaml
type: markdown
title: Bronstatus
content: >-
  {% for id, s in (state_attr('sensor.<device>_emergency_sources', 'sources') or {}).items() %}
  - {{ id }}: {{ s.status }}, {{ s.age_s }} s oud
  {% endfor %}
```

## Financiële impact en back-uptijd

Energie vasthouden betekent dat ze niet verkocht of voor verschuiving van verbruik gebruikt
kan worden. **Emergency reserve cost** schat die gemiste opbrengst in euro; het is een
schatting op basis van de huidige prijzen, geen rekening. Een hoger risiconiveau kost meestal
meer, en dat is de prijs van de extra bescherming.

**Back-uptijd** is de reserve-energie gedeeld door je kritieke belasting (of het verwachte
huisverbruik als je geen waarde invulde), begrensd door het maximale back-upvermogen. Het is
een schatting: het echte verbruik tijdens een storing kan afwijken.

De laatste dagelijkse slot voor een financiële verhoging blijft gereserveerd voor een hold van
minstens 0,10 euro en minstens 60 minuten (of een hold die een geplande lading beschermt). Een
hold die daarom wordt geweigerd, telt één keer per venster mee onder de sleutel
`hold_last_slot_reserved` van `hold_skips`. Een hold die voor een herstart liep en uit de opslag
wordt hersteld, wordt in de eerste planronde na de herstart niet door deze regel en niet door de
minimumvoordeel-regel geweigerd. Met de geavanceerde optie `release_last_slot_without_night_charge`
aan (standaard uit) staat het laatste slot ook open voor een hold die niet de moeite waard is als
er geen netgevoede lading voorligt en geen daglange hold gepland is; het dagbudget blijft 4 en de
diagnostics-sleutel `last_slot_released_no_night_charge` is dan waar.

## Privacy

- Locatie, postcode en API-sleutel blijven op deze installatie en komen niet in
  diagnostiek of logs.
- De weerfeeds worden lokaal vergeleken; er worden geen coördinaten verstuurd.
- De storingsfeed krijgt alleen de postcode van 4 cijfers, verder niets.
- De agenda wordt lokaal uit Home Assistant gelezen.

## De reservebewaking: eerst de omvormer, de EMS-hold als terugval

Er draagt op elk moment precies één bewaker de reserve.

- **Bewaking door de omvormer.** Met de optie "Beheerde back-upreserve" aan schrijft Alpha EMS
  het bepaalde reserveniveau naar de back-upreserve van de omvormer (register 0x0850). Zolang
  de teruglezing vers is en gelijk aan dat niveau, zonder `mismatch` en zonder openstaande
  schrijfactie, bewaakt de omvormer de reserve zelf en schrijft Alpha EMS geen hold. Zie
  [Noodstroom](emergency-power.md).
- **EMS-hold (terugval).** In alle andere gevallen (optie uit, nog geen teruglezing, een oude of
  afwijkende teruglezing, een mismatch, of de noodschakelaar `inverter_guards_reserve` uit) wordt
  de reserve gedragen door een vluchtige ondergrens-hold: een dispatch op 0 kW met als
  afkapwaarde het hoogste van de reservegrens en de eigen ontlaadgrens van de omvormer. Die hold
  heeft alleen zin dicht bij de ondergrens. Zolang de batterij meer dan 5 procentpunt boven de
  ondergrens zit, laat Alpha EMS zijn eigen hold los (stop, daarna de rustwaarden), zodat de
  omvormer het huis zelf voedt. De hold wordt opnieuw geschreven zodra de batterij op of binnen
  2 punten boven de ondergrens zit; ertussen verandert er niets, zodat een laadtoestand die rond
  een drempel schommelt geen herhaalde writes veroorzaakt.

De eigen afkapinstelling van de omvormer wordt nooit geschreven. Het `backup_reserve`-blok in de
diagnostiek toont de actieve bewaker (`reserve_guard`: `inverter` of `ems_fallback`).

De looptijd van een dispatch (de dead-man) is één eenvoudige timer voor elke run en de
terugval-hold: 3 en 2,5 minuut, elke minuut vernieuwd. Zie
[Besturing en veiligheid](control-and-safety.md#de-dodemansknop).

### Tijdens een stroomuitval

Zolang de netstatus vermoed, gedeeltelijk, bevestigd of herstellend is, schrijft de EMS geen
dispatch-commando's. De ondergrens-hold en runs worden niet geschreven of vernieuwd, en een
lopende hold of run wordt één keer gestopt. Alleen de stop en de opruiming naar rustwaarden
worden nog verstuurd; die opruiming schrijft alleen de teruggelezen afslagwaarde van de omvormer
(niets als die onleesbaar is). De eigen ontlaadgrens van je omvormer blijft gelden. Zonder
netstatus verandert er niets.
