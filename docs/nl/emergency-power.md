🇳🇱 **Nederlands** | 🇬🇧 [English](../en/emergency-power.md)

# Noodstroombeheer en veiligheidsvalidatie

Een optionele functie die tijdens een stroomstoring bepaalt welke apparaten op batterijstroom
blijven draaien. Deze pagina legt de standen, de balansprofielen, de schaduwstand als
standaard, de validatiepoort en de veilige validatie uit voordat je de functie laat ingrijpen.
Dit is iets anders dan de [noodreserve voor back-up](emergency-reserve.md), die alleen
batterij-energie vasthoudt vóór een storing.

## Standen

Tijdens een storing kiest de planner één stand op basis van de energie die in de batterij over is:

| Stand | Betekenis |
|---|---|
| Normaal | Het net is in orde, er verandert niets |
| Comfort | Ruim voldoende energie: alle apparaten blijven aan |
| Besparen | Minder energie: zware apparaten worden beperkt of gepauzeerd |
| Overleven | Weinig energie: alleen essentiële apparaten blijven aan |
| Vitaal | Bijna leeg: alleen de beschermde set blijft aan |

## Balansprofielen

Het balansprofiel bepaalt hoe vroeg de planner naar een zuinigere stand gaat:

- **Maximaal comfort** houdt comfort zo lang mogelijk vast.
- **Slim** (standaard) weegt comfort en de verwachte duur van de storing af.
- **Maximale autonomie** bespaart vroeg om zo lang mogelijk door te kunnen.

## Automatische fasespanningsbron

Zonder instelling zoekt Alpha EMS zelf de fasespanningen van je omvormer. Het gebruikt de
ingeschakelde, zichtbare spanningssensoren (device class voltage, eenheid V) van het herkende
omvormerapparaat en de onderliggende apparaten, gesorteerd op entiteits-id, hooguit drie. Een
meter of ander apparaat wordt nooit gebruikt. Na een wijziging in het entiteiten- of
apparatenregister wordt opnieuw gezocht, en elke vijf minuten zolang er niets is gevonden.

Heeft de laadtoestandsensor van de batterij geen entiteitenregister-item (bijvoorbeeld een sensor in YAML zonder unieke id) of wel een item maar zonder apparaat en zonder config-entry (bijvoorbeeld een YAML-platformsensor met unieke id), dan valt de zoektocht terug op de toestanden: de spanningssensoren waarvan het entiteits-id met hetzelfde voorvoegsel begint als die sensor, en de diagnose meldt de scope `states`.

- **Bevestigingstijd.** Een uitval wordt pas bevestigd als alle fasen de bevestigingstijd lang
  slecht blijven: de optie `outage_confirm_seconds`, standaard 30 seconden. Een kortere dip
  gaat terug naar normaal en is nooit een uitval.
- **Over apparaten heen gevonden.** De fasespanningen worden eerst op het apparaat van de
  batterij-entiteit gezocht, daarna op alle apparaten van dezelfde integratie-ingang. De
  diagnose-ingang `outage.discovery` vat de zoektocht samen, zonder entiteits-id's. De optie
  `outage_detect_phase_voltages` kun je kiezen op de optiepagina voor stroomuitval (Noodstroom:
  prioriteiten): kies alle drie de fasespanningssensoren, want alle drie zijn nodig. Een
  handmatige keuze gaat boven automatisch vinden. Laat je alle drie leeg, dan ga je terug naar
  automatisch vinden.
- **Onbekend is nooit een uitval.** Een onleesbare, onbeschikbare of verouderde bron geeft
  onbekend. De status blijft normaal, de reservevloer blijft zoals hij is en de diagnose-ingang
  `outage.source_unknown` is true.

Alpha EMS leest deze sensoren alleen. De eigen ontlaadgrens van de omvormer wordt nooit gewijzigd.

## Binaire sensor netuitval

`binary_sensor.alpha_ems_grid_outage` (diagnostisch, device class problem) bestaat op elke
installatie, ook als er geen uitvalbron is ingesteld of gevonden. Hij staat aan zolang de
uitvalstatus bevestigd of gedeeltelijk is, en uit zolang het net goed, verdacht, flakkerend of
herstellend is.

Is er geen bron gevonden, of is geen bron leesbaar, dan is de status **onbekend**, niet uit: lees
onbekend niet als "het net is in orde". Het attribuut `reason` zegt waarom ("no outage source
found" of "source unreadable"). Een onleesbare bron wordt nooit als uitval getoond.

| Attribuut | Waarden |
| --- | --- |
| `source` | `phase_voltage`, `work_mode` of `none` |
| `detection_state` | `good`, `suspect`, `partial`, `confirmed`, `recovering` of `unknown` |
| `since` | ISO-tijd waarop de huidige uitvalstatus begon, of leeg |
| `reason` | Alleen zolang de status onbekend is |

De entiteit maakt geen melding en geen reparatiemelding; hij toont alleen het detectieresultaat.

### De werkstand van de omvormer geeft een hold vrij

De werkstand van de omvormer is een live bron die alleen **vrijgeeft**. Alpha EMS vindt de
werkstand-entiteit van je omvormer zelf (zelfde apparaat of integratie als de SoC-entiteit van
de batterij); een entiteit die je in de opties instelt wint. Meldt hij UPS-modus (tekst `ups`,
`UPS Mode` of de numerieke code `2`), dan wordt elke lopende dispatch meteen vrijgegeven, zonder
op de volgende verversing te wachten, en er wordt niets geschreven tot de werkstand weer Online
is en het net het gebruikelijke venster stabiel is. Wait, Bypass en Fault gelden niet als storing.

De numerieke code `2` telt standaard mee zodra er een werkstand-entiteit is. Zet "Numerieke
UPS-code 2 gebruiken" uit in de opties om dit uit te zetten. De werkstand wordt nooit gebruikt om
ontladen te beperken en de omvormer-afschakelgrens wordt nooit geschreven.

## Beheerde back-upreserve (optie, standaard uit)

Met de optie "Beheerde back-upreserve" (`managed_backup_reserve`, geavanceerde opties) aan en een
probe-hub ingesteld, houdt Alpha EMS de eigen back-upreserve van de omvormer gelijk aan zijn
noodreserve, zodat de omvormer het laatst gekregen reservepercentage vasthoudt, ook als Home
Assistant uit is. De
reserve-dispatchhold wordt alleen automatisch losgelaten zolang de omvormer de reserve beheert: de
schrijver is actief, de laatste uitlezing is gelijk aan het bepaalde niveau en hoogstens twee
probe-intervallen oud, er is geen `mismatch` en er staat geen schrijfactie open. In alle andere
gevallen (ook direct na een herstart, vóór de eerste uitlezing) blijft de hold als terugvaloptie
staan, zodat precies één bewaker actief is. De geavanceerde optie "Hold los als omvormer reserve
bewaakt" (`inverter_guards_reserve`, standaard aan) is de noodschakelaar: uit blijft de hold altijd
staan. De uitvalafhandeling blijft ongewijzigd. Het `backup_reserve`-blok in de diagnostiek toont
`reserve_guard` (`inverter` of `ems_fallback`) en `reserve_guard_reason`.

- Het enige register dat wordt geschreven is de AlphaESS-back-upreserve, met precies het niveau
  dat de noodreserve al bepaalt (seizoen, weerwaarschuwingen, aangekondigde uitval, agenda,
  override en je eigen doelen), afgerond op een heel percentage tussen 10 en 100 en nooit onder de
  eigen afschakelgrens van de omvormer. De schrijver heeft geen eigen niveaulogica. De twee andere
  reserve- en tijdperiode-registers worden nooit geschreven.
- Er wordt alleen geschreven als het niveau verandert ten opzichte van een verse uitlezing, hoogstens
  6 keer per dag en minstens 15 minuten uit elkaar, nooit tijdens een uitval of zolang de
  uitvalbron onbekend is. Na een herstart leest het eerst en schrijft het niet vanwege de herstart.
- Een verhoging gaat voor een verlaging. Een door deze regels vertraagde wijziging blijft in
  behandeling en wordt op het eerste toegestane moment geschreven. De laatste schrijfactie van de
  dag is voor verhogingen, dus een verlaging gebruikt die nooit; bij het dagmaximum blijft de
  reserve-dispatchhold het vangnet tot het register klopt.
- Na een schrijfactie wordt het register eenmaal teruggelezen. Staat de oude waarde er nog (sommige
  omvormers negeren de schrijfactie zolang de tijdperiode-vlag uit staat), dan is de status
  `mismatch`: geen nieuwe poging en geen schrijfactie tot het niveau weer verandert. Alpha EMS
  schrijft de vlag nooit om dit te omzeilen. Zie het `backup_reserve`-blok in de diagnostiek.

**Terwijl Home Assistant uit is.** De omvormer houdt het laatst geschreven niveau vast. Het
noodniveau blijft in de omvormer staan. Een financieel verhoogd niveau blijft ook staan tot Home
Assistant weer draait: het einde van een financiële verhoging (hoogstens 12 uur) wordt alleen door
Alpha EMS in Home Assistant afgedwongen en er is geen timer in de omvormer bekend. Dat is veilig
voor back-upstroom, maar de batterij kan in die tijd niet onder het verhoogde niveau ontladen, dus
die opbrengst gaat verloren. Lees het niet als garantie dat het niveau eeuwig blijft: het blijft
staan tot Alpha EMS een nieuwe waarde schrijft.

- Bij een nette unload of herlaad van de integratie zet Alpha EMS een verhoogd niveau terug naar
  het noodniveau (best effort, begrensde wachttijd; mislukt het schrijven, dan vangen de opgeslagen
  eindtijd en de startcontrole dat op).
- Stopt Home Assistant zonder nette unload, of laadt de integratie niet, dan wordt er niets
  geschreven en blijft de verhoging staan tot Alpha EMS weer draait en het niveau schrijft.

## Boilersetpoint tijdens een netuitval

Terwijl de planner tijdens een netuitval is opgeschort, krijgt de boiler geen nieuwe geplande setpoints. Als de EMS het laatst een setpoint boven het basissetpoint schreef, draait de gebruikelijke terugval na een uur nog steeds: één schrijfactie terug naar het basissetpoint, nooit hoger en nooit boven 60 °C. Dezelfde poorten gelden als bij elke boilerschrijfactie (toestemming, regelmodus, eigenaarschap, capaciteit). Er wordt niets geschreven als de EMS niets schreef of het uur nog niet voorbij is.

## Standaard schaduw

De schaduwstand staat standaard aan. In de schaduwstand herkent Alpha EMS een storing,
berekent het het energiebudget, de stand en een plan per apparaat, en bewaart het resultaat
zodat je het kunt lezen. Het **schakelt nooit een apparaat**. Automatische bediening blijft
inactief totdat de validatiepoort open is.

## De validatiepoort

Automatische bediening mag alleen ingrijpen als beide bewijsstukken bestaan:

1. Er is een schaduwexport van het plan.
2. De eigenaar heeft de uitkomst van de validatie expliciet goedgekeurd.

Ontbreekt er één, dan blijft de poort dicht en werkt de functie als schaduw, ook als
automatische bediening aanstaat.

## De beschermde set

Sommige apparaten worden door deze functie nooit beperkt, gepauzeerd of uitgezet, bijvoorbeeld
een medisch apparaat of een vriezer in het synthetische voorbeeld `switch.example_freezer`. Je
kiest de beschermde set in de opties. De fysieke veiligheidslimieten van de batterij blijven
in alle gevallen gelden.

## Gids voor veiligheidsvalidatie

Volg deze stappen op volgorde:

1. Laat de functie in de schaduwstand staan en laat hem gewone dagen doorlopen.
2. Exporteer de schaduwresultaten en controleer dat het plan de beschermde set aan houdt.
3. Het team draait de private simulatie op de echte historie via de alleen-lezen route; de directeur keurt alleen de uitkomst goed.
4. Open de validatiepoort pas na de goedkeuring en zet dan automatische bediening aan.
5. Blijf het plan lezen na de wijziging en ga terug naar schaduw als iets niet klopt.

## Hoe de private run werkt

De private simulatie leest je eigen historie uit een map die alleen-lezen is gekoppeld onder
`/inputs/<map>/`. De run is geïsoleerd en schrijft alleen aggregaten: geen entiteitsnamen,
geen ruwe waarden en geen bestandsinhoud. Het resultaat wordt buiten de repository bewaard en
de run legt een controlesom van elke invoer vast, zodat je ziet welke data is gebruikt. De
historie zelf wordt nooit onderdeel van het openbare project.
