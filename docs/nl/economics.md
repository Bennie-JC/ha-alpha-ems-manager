🇳🇱 **Nederlands** | 🇬🇧 [English](../en/economics.md)

# Economie

**In één zin:** wat je batterij je oplevert, opgesplitst in delen die elkaar niet
overlappen, zodat je ze bij elkaar mag optellen.

## Waarom dit belangrijk is

"Wat levert die batterij nou op?" is een lastige vraag, omdat er meerdere antwoorden zijn
die allemaal waar zijn en iets anders betekenen. Deze pagina begint bij het eenvoudige
antwoord en gaat pas daarna dieper.

---

## Het eenvoudige verhaal: energiewaarde

Er zijn drie manieren waarop je energie geld waard is:

| Wat er gebeurt | Hoe het telt |
|---|---|
| Zon → huis | **Zelfverbruik** |
| Zon → net | **Teruglevering** |
| Batterij verplaatst energie van goedkoop naar duur, of voorkomt dure inkoop | **Lastverschuiving** |

Bij elkaar vormen die de **energiewaarde**:

```
Zelfverbruik       € 0,60
Teruglevering      € 0,15
Lastverschuiving   € 1,25
---------------------------
Energiewaarde      € 2,00
```

**Waarom je deze mag optellen:** elke kilowattuur telt in precies één rij mee. Zon die je
huis in gaat is zelfverbruik en géén teruglevering. Zon die het net op gaat is
teruglevering en géén zelfverbruik. De batterij die energie in de tijd verschuift is
lastverschuiving en niets anders. Ze zijn met opzet zo gedefinieerd dat er geen kWh
dubbel geteld wordt.

### Zelfverbruik

Zon die rechtstreeks je huis voedt, hoef je niet in te kopen. Wat het waard is, is wat je
anders had moeten betalen — de inkoopprijs op dat moment.

### Teruglevering

Zon die je niet zelf gebruikt en die naar het net gaat. Wat het waard is, is wat je
ervoor krijgt: het terugleverbedrag.

⚠️ Inkopen en terugleveren zijn **geen twee kanten van hetzelfde getal**. Aan de
inkoopkant zit een vaste opslag van ongeveer € 0,129/kWh aan inkoopmarge en energiebelasting,
en aan de terugleverkant niet. Bij een negatieve marktprijs kost afnemen dus nog steeds
geld, terwijl terugleveren een negatief bedrag oplevert.

⚠️ **Deze regel is niet je meter.** Hij beantwoordt de vraag "wat zou deze installatie
*zonder* accu hebben verkocht". Dat moet ook zo: een deel van wat je meter het net op
stuurde kwam uit de accu, en die verkoop staat al onder lastverschuiving. Hem hier ook
meetellen zou één verkoop dubbel tellen. Wil je de meter zelf, zie
[Wat er echt is teruggeleverd](#wat-er-echt-is-teruggeleverd) hieronder.

### Lastverschuiving

Dit is het werk van de batterij zelf. Energie die 's middags goedkoop de accu in ging en
's avonds dure netinkoop voorkomt. Of energie die is ingekocht toen het goedkoop was in
plaats van op het dure moment waarop je hem nodig had.

Dit is meestal het grootste deel bij een batterij met een dynamisch contract.

---

## Wat je op de sensor ziet

Op `sensor.alpha_ems_economic_value` staan deze vier attributen, en ze tellen op:

```
realised_today_eur              wat het afgesloten deel van vandaag heeft opgeleverd
+ in_progress_interval_eur      wat het lopende kwartier tot nu toe opleverde
+ remaining_expected_today_eur  wat het plan nog verwacht vóór middernacht
+ forecast_revaluation_eur      hoeveel de energie waarmee de dag begon in waarde
                                is veranderd
= total_economic_value_today_eur
```

In één zin: **de cash van vandaag, plus wat de accu nu waard is, min wat hij waard was
toen de dag begon.**

Dit is een economische **positie**, geen geld op je rekening. De derde term is een
voorspelling en twee termen zijn waarderingen van de planner. De sensor zegt dat zelf ook,
in `accounting_basis`.

**Twee eigenschappen die je moet kennen:**

- Er wordt overal **dezelfde vergelijking** gebruikt: een huishouden zónder batterij. Niet
  "wat als de batterij dit kwartier niets deed".
- Het **lopende kwartier is een aparte term** en schuift pas naar de geschiedenis als de
  meting is afgesloten. Daardoor kan `realised_today_eur` nooit omlaag.

**Ontbreekt er één term, dan ontbreekt het totaal.** Er wordt nooit een nul ingevuld voor
iets wat onbekend is. `accounting_unavailable_reason` zegt welke term het was. De twee die
je het vaakst ziet:

- `no_opening_valuation` — de eerste dag na installeren, tot de volgende middernacht
- `horizon_short_of_midnight` — er is maar één prijsdag gepubliceerd, dus een deel van je
  dag heeft geen prijs. Los op door te wachten tot de prijzen van morgen er zijn.

---

## Wat er echt is teruggeleverd

Twee teruglevercijfers, die twee verschillende vragen beantwoorden. Beide zijn juist, en ze
door elkaar halen is de meest gemaakte fout bij het lezen van deze sensor.

| Attribuut | De vraag die het beantwoordt |
|---|---|
| `realised_export_value_eur` | Wat een installatie als de jouwe **zonder accu** verkocht zou hebben. Onderdeel van de energiewaarde-som hierboven. |
| `realised_metered_export_kwh` | Hoeveel energie er vandaag **echt je meter uit is gegaan**. |
| `realised_metered_export_revenue_eur` | Wat die energie heeft opgebracht. |

Een tegel met *Verkoop aan net — 0,49 kWh · € 0,11* wil het tweede paar.

**Wat er in het metercijfer zit:** alles wat de meter uit is gegaan, of het nu van je
panelen kwam of uit de accu. Je meter kan dat verschil niet zien, en dit cijfer is dat van
je meter.

⚠️ **De hoeveelheid is gemeten; de prijs kan gereconstrueerd zijn.** De kilowattuur komen
van je netsensor en er zit geen enkele rendementsfactor op. Het tarief waartegen ze
gewaardeerd worden is het terugleverbedrag dat per kwartier is vastgelegd, en dat leidt
Alpha EMS af uit de marktprijs en jouw ingestelde teruglevercorrectie. Het is een goed
getal om op te sturen, geen definitieve afrekening — de jaarnota van je leverancier is
bepalend voor wat je werkelijk hebt ontvangen.

**Tel het meterpaar niet op bij de energiewaarde-som.** Het staat er bewust buiten. De
drie onderdelen dekken elke kilowattuur al precies één keer, en de meteropbrengst is
dezelfde stroom onder een andere afspraak.

Een kwartier waarin is teruggeleverd zonder dat er een terugleverbedrag is vastgelegd,
wordt **overgeslagen** en niet op nul gezet. Het paar kan dus iets te laag uitvallen op
een dag met een prijsgat, en nooit te hoog.

---

## Vergelijken met de Alpha-app

De Alpha-app die bij je omvormer hoort toont zijn eigen Impact-cijfers, en die komen
**niet** regel voor regel overeen met deze attributen. Dat hoort ook zo: de twee apps
verdelen dezelfde dag langs andere lijnen. Slechts één regel is in beide op dezelfde
manier gemeten.

Deze tabel gebruikt een echte doorgemeten dag, zodat de ordes van grootte concreet zijn.

| Regel in Alpha | Vergelijk met | Wat je kunt verwachten |
|---|---|---|
| Verkopen aan net — **9,7 kWh** | `realised_metered_export_kwh` | **Zou goed moeten kloppen.** Beide zijn totalen aan de meterkant — de enige gelijkwaardige vergelijking hier. |
| Verkopen aan net — **€ 5,65** | `realised_metered_export_revenue_eur` | Dezelfde fysieke energie, maar de euro's kunnen verschillen: de twee apps kunnen het terugleverbedrag anders behandelen. |
| Zelfverbruik — **18,0 kWh** | *er wordt geen tegenhanger gepubliceerd* | **Niet direct vergelijkbaar** — zie hieronder. |
| Zelfverbruik — **€ 2,98** | `realised_self_consumption_value_eur` (**€ 2,668** op die dag) | Er is een verschil. De oorzaak staat **niet vast** — zie hieronder. |
| Lastverschuiving — **€ 2,77** | `realised_load_shifting_value_eur` | **Niet te verwachten dat dit klopt.** Andere verdelingsas. |
| Totaal — **€ 11,40** | `realised_energy_value_eur` | De dichtstbijzijnde gerealiseerde vergelijking, maar met een **ander vertrekpunt**. |
| — | `realised_export_value_eur` | **Komt met geen enkele Alpha-regel overeen.** |

### Verkopen aan net is de regel die wél moet kloppen

*Verkopen aan net* in Alpha is je **gemeten** teruglevering — alles wat eruit is gegaan,
of het van de panelen kwam of uit de accu, want een netmeter kan de herkomst niet zien.
Het is dus `realised_metered_export_kwh` die daarmee zou moeten kloppen.

⚠️ **Vergelijk hem niet met `realised_export_value_eur`.** Dat attribuut beantwoordt een
andere vraag: wat een installatie als de jouwe *zonder* accu verkocht zou hebben. Het is
het terugleveronderdeel van de energiewaarde-som, en het komt met **geen enkele regel in
de Alpha-app** overeen.

### Zelfverbruik is nog niet te vergelijken

Op de doorgemeten dag:

```
Alpha-app          zelfverbruik                          18,0 kWh   € 2,98
Alpha EMS Manager  realised_self_consumption_value_eur              € 2,668
```

Alpha EMS Manager **publiceert geen zelfverbruik in kWh**, dus er is niets om naast de
18,0 kWh van Alpha te zetten. Zonder dat cijfer valt niet aan te tonen dat de twee definities
dezelfde energie dekken — en dat doen ze misschien ook niet: het zelfverbruik van deze
integratie is zon die is gebruikt *op het moment dat hij werd gemaakt*, en laat productie
die eerst de accu in ging bewust buiten beschouwing; die zit één keer in de
lastverschuiving. Wat de 18,0 kWh van Alpha meet, is hier niet gedocumenteerd.

Twee dingen zouden elk een deel van het euroverschil kunnen verklaren — dat de twee apps
verschillende energie meetellen, en dat ze die tegen verschillende prijzen waarderen.
**Uit de cijfers die nu worden gepubliceerd zijn die twee niet te scheiden**, dus deze
pagina wijst het verschil aan geen van beide toe. Om dat vast te stellen is een
zelfverbruikvolume aan onze kant nodig, of een onafhankelijke opgave van wat de regel van
Alpha meet.

### Lastverschuiving en het totaal

Bij **lastverschuiving** lijken de twee het minst op elkaar. De drie onderdelen van deze
integratie zijn geen verdeling naar bestemming; het zijn twee opeenvolgende
vergelijkingen — eerst wat zonnepanelen hebben veranderd, en daarna wat een accu daar
bovenop verandert. Die accuvergelijking is `realised_load_shifting_value_eur`. Waar de
regel van de Alpha-app ook uit is opgebouwd, er is geen reden waarom die twee gelijk
zouden moeten zijn, en een verschil is hier geen fout in een van beide.

**Ook de totalen beantwoorden verschillende vragen.** `realised_energy_value_eur` wordt
gemeten tegen een huishouden met *geen* zonnepanelen en *geen* accu. Het totaal van Alpha
heeft zo'n vertrekpunt niet. Het is de dichtstbijzijnde gerealiseerde vergelijking, en
het is nog steeds niet dezelfde grootheid.

⚠️ `total_economic_value_today_eur` is **niet** het cijfer om met het totaal van Alpha te
vergelijken. Daar zit ook in wat het plan vóór middernacht nog verwacht en hoe opgeslagen
energie is geherwaardeerd, en dat is geen van beide gerealiseerd geld.

---

## Drie getallen die op elkaar lijken en dat niet zijn

Dit is de meest gemaakte denkfout, dus expliciet:

| Attribuut | Wat het is | Mag je optellen? |
|---|---|---|
| `realised_today_eur` | Werkelijk gerealiseerd geld in het afgesloten deel van vandaag | Ja, met de andere drie termen |
| `total_economic_value_today_eur` | De hele positie van vandaag: de som van de vier termen | Het ís de som |
| `decision_advantage_eur` | Wat het gekozen plan **vanaf nu** beter doet dan niets doen | **Nee** |

`decision_advantage_eur` is dezelfde waarde als de toestand van de sensor. Het is een
vergelijking vooruit, geen gerealiseerde hoeveelheid, en het optellen bij de vier
positietermen levert een getal op dat niets betekent.

Er is ook `net_cash_flow_eur` in de diagnostiek: inkoop min teruglevering. Een **negatieve**
waarde betekent daar dat er geld binnenkwam. Dat is geen winst en hoort niet in een
optelling met de rest.

De dagcijfers van de laatst afgesloten dag kunnen bewust in teken en grootte verschillen:
`daily_delta_eur` is het gerealiseerde bedrag zonder SoC-herwaardering, de sensor
`savings_vs_self_consumption` telt de afgesloten grootboekdagen met een baseline (`total_eur` min `self_consumption_total_eur`, dezelfde functie als `saving_vs_plain_self_consumption_eur`; `days_used`, `date_from`, `date_to` en `excluded_count` noemen de dagen), en `saving_vs_baseline_eur` is
basiskosten min gerealiseerde kosten. Ze verschillen in SoC-herwaardering, definitie van
de baseline en dagrand, dus vergelijk ze niet één op één.
De baseline eindigt op de fysieke ondergrens, niet op de noodreserve; zie `baseline_reserve_respected` in de `comparison` van het insight-blok.

### Van `saving_vs_baseline_eur` naar `net_result_eur`

Lees `saving_vs_baseline_eur` en `net_result_eur` niet als één keten. De
`saving_vs_baseline_eur` van het rapport is `baseline_cost_eur - realised_cost_eur`. In de
opgeslagen dagrij is `baseline_cost_eur` gelijk aan `plain_self_consumption_cost_eur`, een
gesimuleerde baseline zonder batterij, en `realised_cost_eur` is `actual_net_cost_eur`.
Geen enkel veld splitst het verschil tussen die gesimuleerde baseline en de gemeten
`cost_without_battery_eur`, dus de brug hieronder begint een stap later, bij de gemeten
besparing van de rij `cost_without_battery_eur - actual_net_cost_eur`.

Tekens: `wear_eur` en `conversion_loss_eur` zijn positieve kosten; elke andere term is een
opbrengst (positief is winst).

Teken en basis van de velden met 'cost' in de naam: `actual_net_cost_eur` en
`plain_self_consumption_cost_eur` zijn het **negatief van een nettoopbrengst** (besparing +
exportwinst - slijtage + verandering opgeslagen waarde), geen contante uitgave;
`cost_without_battery_eur` is puur contant op de AC-load. Vergelijk een contant bedrag niet
met een negatieve opbrengst.

`actual_net_cost_eur` is het NEGATIEF van de nettoopbrengst van het evaluatiepad. Elk veld is
een niveau (een contant bedrag) of een delta (een besparing of opbrengst ten opzichte van een
baseline); meng ze niet.

| Veld | Niveau of delta | Loadbasis | Basis | Teken |
|---|---|---|---|---|
| `cost_without_battery_eur` | niveau | AC-load | puur contant | contante kosten |
| `actual_net_cost_eur` | delta | evaluatiepad | inclusief slijtage en verandering opgeslagen waarde | negatief van een nettoopbrengst |
| `plain_self_consumption_cost_eur` | delta | evaluatiepad | gesimuleerde gewone eigenverbruik | negatief van een nettoopbrengst |
| `cash_saving_eur` | delta | P1-meter (dagen met `baseline_meter_basis` = `p1`); huisload voor eerdere dagen | besparing ten opzichte van de nettoopbrengstbaseline | opbrengst |
| `delta_basis_gap_eur` | delta | P1-ledger tegenover evaluatiepad op omvormerbasis; bevat het verschil tussen de meterbases | `cash_saving_eur + actual_net_cost_eur` | opbrengst |
| `battery_standby_kwh` / `battery_standby_eur` | informatie | ruwe batterij-energie in kwartieren zonder EMS-commando | netto laden min ontladen (kWh) en de EUR tegen de importprijs van elk kwartier; positief = kosten, zoals `conversion_loss_eur`; zit al in `cash_saving_eur`, getoond en nooit nogmaals afgetrokken; geen waarde zonder ruwe waarden (EUR ook geen waarde bij een kwartier zonder prijs) Nooit negatief: een negatief netto (elk kwartier zonder commando heeft stroomdata) wordt op `0.0` gezet, met de EUR, en het ruwe netto blijft in `battery_standby_negative_net_kwh` en de ruwe EUR ervan (elk kwartier tegen zijn eigen prijs, negatief; `null` bij een ontbrekende prijs) in `battery_standby_negative_net_eur`. Een kwartier zonder commando en zonder batterij-stroomdata (laden of ontladen ontbreekt of is niet eindig, of geen cijfer in het stroomregister) is onbekend en telt niet mee: `battery_standby_unknown_quarters` telt ze, `battery_standby_unknown_kwh` is het ruwe laden dat het register niet boekte (`null` als onbekend), `battery_standby_unknown_reason` is `no_flow_data`. | kWh / EUR |
| `conversion_loss_gap_kwh` / `efficiency_above_100` | informatie | gemodelleerd tegenover gemeten omzettingsverlies | `conversion_loss_kwh` min `loss_dc_kwh_measured` (kWh); de vlag is `true` als het gemeten DC-verlies negatief is (de batterij gaf meer terug dan erin ging) | in geen enkele som | `null` (nooit 0) als een invoer ontbreekt |
| `meter_basis_diff_kwh` / `meter_basis_diff_eur` | informatie | P1-meter min netregister omvormer | daggetal van de kwartierverschillen (kWh, geprijsd EUR); alleen informatie, in geen enkele som; verklaart `delta_basis_gap_eur` op dagen verzegeld op P1-basis; geen waarde zonder kwartierwaarden of tellerparen; zonder kwartierwaarde geven de vier cumulatieve nettellers het daggetal (`meter_basis_source` = `counters`) | kWh / EUR |
| `baseline_gap_eur` (legacy) | gemengd: delta min niveau | huisload en AC-load | alleen op rijen van vóór `delta_basis_gap_eur`; nieuwe rijen hebben geen waarde | opbrengst |
| `net_result_eur` | delta | verzegelde LP-dag | besparing + exportwinst - slijtage + opgeslagen waarde | opbrengst |

| Stap | Veld | Teken | Synthetisch voorbeeld (EUR) |
|---|---|---|---|
| Start: gerealiseerde nettoopbrengst van het evaluatiepad (de teken-omgekeerde `actual_net_cost_eur`) | `-actual_net_cost_eur` | opbrengst | 1,20 |
| plus het deltabasisverschil (contante besparing plus `actual_net_cost_eur`, beide delta's; bevat de slijtage-, opgeslagen-waarde- en loadbasistermen) | `delta_basis_gap_eur` | opbrengst | +0,35 |
| = gerealiseerde contante besparing, netto van het omzettingsverlies | `cash_saving_eur` | opbrengst | 1,55 |
| plus het omzettingsverlies (zit al in de netstromen) | `conversion_loss_eur` | positief bedrag | +0,10 |
| = bruto contante besparing | `gross_cash_saving_eur` | opbrengst | 1,65 |
| min het omzettingsverlies opnieuw | `conversion_loss_eur` | positief bedrag | -0,10 |
| min batterijslijtage | `wear_eur` | positieve kosten | -0,30 |
| plus de waarde van de opgeslagen energie | `stored_value_eur` | opbrengst | +0,45 |
| = netto resultaat | `net_result_eur` | opbrengst | **1,70** |

Korte vorm: `net_result_eur = (-actual_net_cost_eur) +
delta_basis_gap_eur - wear_eur + stored_value_eur` (1,20 + 0,35 - 0,30 + 0,45 = 1,70). Het
omzettingsverlies valt weg, het wordt dus niet dubbel afgetrokken. Rijen van vóór
`delta_basis_gap_eur` houden hun opgeslagen `baseline_gap_eur` (legacy, een gemengd
niveau-en-delta-getal) en gebruiken `(cost_without_battery_eur - actual_net_cost_eur) +
baseline_gap_eur` voor de eerste twee termen.

`cash_saving_eur` en `net_result_eur` zijn herbaseerd, niet geherdefinieerd: dagen die zijn verzegeld met `baseline_meter_basis` = `p1` prijzen de baseline zonder batterij op de P1-meter (`pv + import - export + ontlading - lading`) in plaats van op de huisload van de omvormer. Eerdere dagen houden hun opgeslagen waarden.

Twee verschillen worden door **geen** veld vastgelegd: het verschil tussen de
`saving_vs_baseline_eur` van het rapport (gesimuleerde baseline
`plain_self_consumption_cost_eur`) en de gemeten `cost_without_battery_eur -
actual_net_cost_eur` van de rij, en de daggrens. Het daggrensverschil komt uit de
documentatie en is niet in code geverifieerd.

`stored_value_eur` waardeert de verandering in opgeslagen energie, `soc_end_kwh -
soc_start_kwh`, tegen `stored_value_rate_eur_kwh`. `price_revaluation_eur` (de herwaardering
van de beginvoorraad) is alleen informatie en **geen** term van deze brug. De diagnostiek `savings_reconciliation` heeft een extra term `baseline_soc_value_eur` (`self_consumption_total_eur` min `self_consumption_realized_eur`, de waarde van de gesimuleerde SoC-verandering van de baseline). Dit is een hypothese voor een deel van de onverklaarde rest, nog te bevestigen op live data, en geen vastgestelde oorzaak. `load_basis_offset_eur` is geen meterverschil; zie `meter_basis_diff_*` voor P1-meter min netregister omvormer. Dat verschil heeft een bron in `meter_basis_source`: `quarters` (daggetal van de kwartierwaarden), `counters` (de vier cumulatieve nettellers, bij ontbrekende kwartierwaarden) of geen; `meter_basis_day_reason` noemt dan de reden (`no_counter`, `counter_reset`, `no_alt_source`, `low_coverage`). De getallen
hierboven zijn synthetisch, geen cijfers van een installatie.

### Welke bedragen mag je wél optellen?

Daar is een attribuut voor: **`figure_basis`**. Dat noemt van elk bedrag op de sensor de
grondslag:

| Grondslag | Betekenis |
|---|---|
| `measured` | Gemeten, uit echte metingen en gepubliceerde prijzen |
| `attributed` | Toegerekend volgens een vaste regel |
| `estimated` | Geschat, bijvoorbeeld een voorspelling |
| `unclassified` | Nog niet ingedeeld |

Bouw je een dashboard, kijk dan hier: bedragen met verschillende grondslag bij elkaar
optellen geeft een getal waar je niets aan hebt.

## Twee maandcijfers die verschillen

Het diagnostics-blok `finance_days.month_figures` toont het insight-maandcijfer (`net_month_eur`: gerealiseerde importbesparing plus exportopbrengst min slijtage, met gapcorrectie, zonder herwaardering van opgeslagen energie) naast de som van `net_result_eur` van de opgeslagen dagrijen (over de dagen met een waarde, inclusief herwaardering van opgeslagen energie). Het zijn verschillende definities over mogelijk verschillende dagenset, dus een verschil is op zich geen fout. Vergelijk ze alleen samen met hun dagaantallen. Er wordt niets anders berekend; welk cijfer blijft is een aparte beslissing.

## Vier besparingscijfers en wat elk bevat

De sensoren en de diagnostiek tonen meerdere besparingscijfers die verschillen **door definitie en periode**, niet door rekenwerk. Elk cijfer heeft naast de waarde een `level`, het aantal getelde dagen en de periode die het beslaat.

| Cijfer | `level` | Opgeslagen waarde | Slijtage | Periode |
|---|---|---|---|---|
| Sensor `savings_versus_no_battery` | `realised_cash` | nee | niet afgetrokken | bewaarde afgesloten dagen (`sealed_days`, `period`) |
| Sensor `savings_versus_self_consumption` | `realised_incl_stored_value` | ja | inbegrepen | afgesloten grootboekdagen met een `self_consumption_total_eur`, via de gedeelde besparingsfunctie die ook `return_levels` gebruikt (`days_used`, `date_from`, `date_to`, `excluded_count`, `dates`, `excluded_dates`; `ledger_basis_saving_eur` is gelijk aan de sensorwaarde) |
| Sensor `net_return_after_wear` | `after_wear` | nee | inbegrepen | bewaarde afgesloten dagen (`sealed_days`, `period`) |
| `finance_days`-aggregaat `net_result_eur` | `realised_incl_stored_value` | ja | inbegrepen | de aggregatieperiode (week, maand, jaar, versie) |
| `finance_days.return_levels` `realised_saving_eur` | `realised_incl_stored_value` | ja | inbegrepen (netto) | bereik `day`, `last_7_days` of `month` (`days`, `window`); `last_7_days` omvat alleen het regime van de nieuwste verzegelde dag, zie `last_7_days_by_regime` per regime |

Beide besparingssensoren tonen ook de attributen `baseline`, `wear_included`, `stored_value_included`, `days` en `window`.

De niveaus: `realised_cash` is geld dat werkelijk bewoog, `realised_incl_stored_value` voegt de waarde van de verandering in opgeslagen energie toe, en `after_wear` is importbesparing plus exportopbrengst min batterijslijtage. Een cijfer over 6 afgesloten dagen en een over 10 dagen zijn niet vergelijkbaar; vergelijk eerst `days` en `window`. Geen enkel cijfer wordt van een ander afgeleid.

Het diagnostiekblok `savings_definitions` toont elk cijfer met `level`, `days`, `window` en `value`, gelezen uit dezelfde bronnen als de sensoren.

### De zes gescheiden cijfers

Zes cijfers worden per dag, maand en jaar (en per tariefregime) apart gehouden, allemaal gelezen uit de opgeslagen financiële dagrijen:

| Cijfer | Formule | Basis |
|---|---|---|
| `bill_saving_eur` | `cash_saving_eur` | cash, zonder slijtage, zonder opgeslagen waarde |
| `wear_cost_eur` | `wear_eur` | kost (positief getal) |
| `net_return_eur` | `cash_saving_eur - wear_eur` | cash min slijtage |
| `solar_benefit_eur` | `cost_no_solar_no_battery_eur - cost_without_battery_eur` | cash |
| `battery_benefit_eur` | `net_result_eur` (cashbesparing - slijtage + opgeslagen waarde) | netto rendement |
| `ems_extra_eur` | `plain_self_consumption_cost_eur - actual_net_cost_eur` | netto rendement |

Het referentiescenario van `solar_benefit_eur` is een woning zonder zonnepanelen en zonder batterij (`cost_no_solar_no_battery_eur`, de kosten van de AC-belasting zonder beide). `cost_without_battery_eur` is dezelfde belasting met zonnepanelen maar zonder batterij, het verschil is dus wat de zonnepanelen alleen opleveren. `ems_extra_eur` vergelijkt met gewoon eigenverbruik (batterij zonder optimalisatie). `feed_in_revenue_eur` (`export_revenue_eur`) en `battery_loss_eur` (`conversion_loss_eur + battery_standby_eur + wear_eur`) zijn informatief: conversieverlies en standby zitten al in `cash_saving_eur`, slijtage zit erbuiten, en het verliescijfer wordt nooit nogmaals van het netto rendement afgetrokken. Cijfers 4 en 6 staan op verschillende bases en zijn onderling niet vergelijkbaar. Een cijfer met een ontbrekende invoer is `null` met een reden, nooit 0. Gepubliceerd als `finance_days.six_figures` en als platte attributen van de sensor `net_return_after_wear` (zie de diagnostiekpagina). Alleen weergave: het plan blijft ongewijzigd.

Waarom een opgeslagen dagrij een leeg `cost_no_solar_no_battery_eur` of `export_revenue_eur` kan hebben: beide hebben een prijs nodig voor elk kwartier van de dag. Een door de coordinator verzegelde rij legt de oorzaak vast in `reasons`. Voor `cost_no_solar_no_battery_eur` is dat `no_prices` (geen prijsreeks voor de dag) of `incomplete_quarters` (een kwartier zonder prijs of belasting), en `missing` als er geen reden is meegegeven. Voor `export_revenue_eur` is dat `no_prices` of `incomplete_quarters` (minder kwartieren geprijsd dan de dag heeft), en `no_input` alleen voor rijen van vóór deze reden. Rijen die uit recorderstatistieken zijn gereconstrueerd gebruiken `no_sensor`, `price_gap` of `statistics_gap` voor de referentiekosten en hebben geen reden voor de terugleveropbrengst (die wordt daar niet afgeleid). Voorgestelde backfill (niet uitgevoerd, er is niets herschreven): de reden van verzegelde rijen opnieuw afleiden uit de opgeslagen prijzen, en de terugleveropbrengst aan de statistiekenreconstructie toevoegen met dezelfde drie codes. Alleen redenen: geen plan-, planner- of dispatch-invoer verandert.

De dashboardkaart met de financiële cijfers toont elk cijfer voor zeven perioden (vandaag, gisteren, deze maand, vorige maand, dit jaar, vorig jaar, sinds start) in twee aparte secties die nooit een totaal delen, per periode een kleine tabel van twee kolommen (cijfer, waarde); de periodekoppen van vorige maand, vorig jaar en sinds start noemen het regime. **Gerealiseerd (gemeten, cash):** `bill_saving_eur`, `feed_in_revenue_eur`, `wear_cost_eur` en `net_return_eur`, plus `battery_loss_eur` als informatierij (al verwerkt in de besparing op de rekening, behalve slijtage). **Theoretisch (berekend):** `solar_benefit_eur`, `battery_benefit_eur` en `ems_extra_eur`, elk vergeleken met een referentiescenario, dus geen ervan is gerealiseerd geld. De kolom vandaag toont `–` zolang er geen betrouwbare waarde van de lopende dag is, anders een voorlopige waarde gevolgd door "(voorlopig)". Eurobedragen tonen twee decimalen met de scheidingstekens van de taal (Nederlands `€ 14,80`, Engels `€ 14.80`; negatief `-€ 3,46`). Een ontbrekende waarde toont `–` in de cel en een legendaregel onder de tabel legt elke reden uit die daar voorkomt (uit de attributen `<scope>_<figure>_reason_code`); een echte 0 toont `€ 0,00`.

Rond de jaarwisseling (31-12 naar 1-1) geldt: na 23:00Z verzegelt de rij van 31-12 de maandrecord 2026-12 en de jaarrecord 2026, het aantal rijen blijft gelijk en een tweede rij voor 31-12 wordt geweigerd. Een herstart op 23:30Z of 00:10 lokaal behoudt alle rijen en records. Op 1-1 staat `yesterday` op het cijfer van 31-12, zijn `day`, `month` en `year` leeg met een reden en toont `last_year` 2026 (ook per regime). ISO-week 2026-W53 wordt gesplitst in `2026-W53:netting_2026` en `2026-W53:post_netting_2027`. Het plan blijft ongewijzigd.

Een tweede kaart, "Vergelijking maand en jaar", zet deze maand naast vorige maand en dit jaar naast vorig jaar voor `net_return_eur`, `feed_in_revenue_eur`, `battery_loss_eur` (gerealiseerd) en `solar_benefit_eur`, `battery_benefit_eur`, `ems_extra_eur` (theoretisch), in drie korte kolommen (cijfer, `huidig / vorig` in één cel, en het verschil met een korte tekstbalk van de huidige periode erachter), geschaald op de grootste absolute waarde van het paar (een negatieve waarde krijgt een lichter blok). Bedragen staan in euro (`€ 14,80`) en het verschil heeft een teken (`+€ 4,80`, `-€ 1,20`). Een ontbrekende waarde toont "–" en krijgt geen balk of verschil; een korte legenda onder elke tabel noemt de reden. Alleen weergave; niets werkt terug op het plan.

---

---

## Voordeel van een beslissing: beste verworpen alternatief

*Alleen weergave.* Voor elk kwartier (één planstap) noemen de beslissingstekst en de
beslissingskaart het goedkoopste alternatief dat het plan heeft verworpen en wat de
gekozen stap daar tegenover bespaart.

- **Voordeel per kwartier** (`best_alternative_benefit_eur`) = kosten van het goedkoopste
  verworpen alternatief min kosten van de gekozen stap.
- **Kosten** = importkosten + slijtage van de batterij - exportopbrengst - waarde van de
  energie die in de batterij blijft (opgeslagen-energiewaarde).
- **`hold`**: de batterij blijft ongebruikt, dus er is geen slijtageterm en geen
  opgeslagen-waardeterm, omdat de laadtoestand niet verandert. Het huis importeert wat de
  gekozen stap uit de batterij dekte.
- **`self_consume`**: de batterij dekt alleen de importbehoefte van het huis, dus de
  ontlading is daartoe begrensd. Het alternatief telt niet mee als het huis niets van het
  net nodig heeft.
- De bijbehorende attributen zijn `best_alternative`, `best_alternative_cost_eur` en
  `best_alternative_reason` (waarom er geen voordeel getoond wordt, bijvoorbeeld
  `no_alternative` of `recovery_charge`). Zonder berekend voordeel toont de kaart
  "niet berekend" met die reden.

Dit cijfer is **niet** `benefit_eur`. `benefit_eur` (gebruikt door de schrijfpoorten)
vergelijkt alleen met het alternatief hold en blijft ongewijzigd.

## Waarom er geen winst per handel is

Je zou verwachten: "deze laadbeurt leverde € 0,43 op". Dat publiceert Alpha EMS bewust
niet.

Om dat te berekenen moet je weten wélke opgeslagen kilowattuur je nu verkoopt — die van
vanmorgen tegen 0,20, of die van gisteren tegen 0,31. **Een batterij houdt dat niet bij.**
Er zit geen etiket op een elektron. Elk antwoord berust dus op een afspraak die je zelf
kiest (eerst-in-eerst-uit, gemiddelde prijs, of iets anders), en verschillende afspraken
geven verschillende winsten voor exact dezelfde dag.

Een getal dat afhangt van een willekeurige keuze hoort niet naast getallen die dat niet
doen. Wat wél wordt gepubliceerd, is het gemeten resultaat over een periode — en dat is
niet van een afspraak afhankelijk.

---

## Eén grootboek achter de financiële sensoren

Met LP-sturing lezen de drie financiële sensoren hetzelfde grootboek, de afgesloten
LP-dagen (`realized_eur`: importbesparing + exportopbrengst − slijtage, zonder
SoC-herwaardering):

| Sensor | Toont | Periode |
|---|---|---|
| `sensor.alpha_ems_economic_value` | Gerealiseerde nettowaarde: de som van de afgesloten dagen | Vanaf de boekhoudstart (aankoopdatum, of alle historie) |
| `sensor.alpha_ems_battery_return` | Dezelfde som als percentage van de netto-investering | Dezelfde periode |
| Netto rendement vandaag / deze maand (`ng_net_return_*`) | Dezelfde cijfers voor de huidige dag of maand, ook met de lopende dag | Vandaag / deze maand |

`economic_value` gedeeld door de netto-investering is dus `battery_return`. Is er nog geen
dag afgesloten, dan is `economic_value` `unknown` met `unavailable_reason`
`no_finalised_days` (of `no_finalised_days_in_accounting_period`). Buiten LP-sturing is de
status `unknown`: de oude planverwachting bestaat niet meer.

**Een opgeslagen dagrij lezen.** De rij bevat `cash_saving_eur` (al netto van het omzettingsverlies, omdat het verlies in de gerealiseerde netstromen zit) en `gross_cash_saving_eur = cash_saving_eur + conversion_loss_eur`. `wear_eur` en `conversion_loss_eur` staan als positieve kosten opgeslagen; `cash_saving_eur`, `stored_value_eur` en `net_result_eur` zijn opbrengsten. Dus `net_result_eur = gross_cash_saving_eur - conversion_loss_eur - wear_eur + stored_value_eur`, hetzelfde als `cash_saving_eur - wear_eur + stored_value_eur`. Het verlies wordt niet dubbel afgetrokken en `net_result_eur` is ongewijzigd. Eerder geschreven rijen hebben geen brutocijfer (onbekend).

**Prijsherwaardering van de beginvoorraad.** Elke dag waardeert zijn verandering in opgeslagen energie tegen het eigen `stored_value_rate_eur_kwh`; de beginvoorraad wordt niet herwaardeerd. Dagsommen vormen dus alleen bij een constant tarief samen één slotwaardering. De rij bevat de informatieterm `price_revaluation_eur = soc_start_kwh * (stored_value_rate_eur_kwh - tarief van de vorige dag)`, met het verzegelde tarief van de vorige kalenderdag. Net als `stored_value_eur` is het een opbrengst: positief betekent dat de beginvoorraad meer waard werd. Over opeenvolgende dagen is dan `sum(stored_value_eur) + sum(price_revaluation_eur)` gelijk aan de slotwaardering min de beginwaardering. Het is een ontwerpkeuze, alleen informatie: het zit in geen enkele som en `net_result_eur` is ongewijzigd. Het is onbekend (niet 0) als de vorige dag, zijn tarief of `soc_start_kwh` ontbreekt, bijvoorbeeld bij dagen verzegeld voor die velden bestonden.

---

## Terugverdientijd: Battery Return

`sensor.alpha_ems_battery_return` beantwoordt de andere geldvraag: **hoeveel van mijn
batterij is inmiddels terugverdiend?**

```
netto-investering = bruto investering − subsidie − overige eenmalige creditering
```

Daartegenover staat het opgetelde, werkelijk gerealiseerde voordeel van alle **afgesloten**
dagen. De sensor toont welk percentage daarvan is terugverdiend.

**Alleen gemeten geld.** Geen voorspelling, geen plannerwaardering, geen lopende dag. Een
dag telt pas mee als hij is afgesloten, en dat gebeurt één keer — daarna verandert hij
niet meer.

**Dit is rapportage, geen sturing.** Je investeringsbedrag invullen verandert niets aan
wanneer je batterij handelt. Zie [Configuratie](configuration.md#economie-economics).

**Wanneer niet beschikbaar?**

| Reden | Betekenis |
|---|---|
| `no_investment_configured` | De netto investering is nul of negatief, of er is geen aankoopdatum. Een lege investering valt hier niet onder: dan geldt de standaard van 9.750 EUR netto, tenzij `battery_investment_require_configured` aan staat (zie de volgende rij). |
| `battery_investment_not_configured` | `battery_investment_require_configured` staat aan en er is geen batterij-investering ingesteld: de financiële cijfers tonen die als onbekend in plaats van het standaardbedrag. Alleen de financiële uitlezing verandert; het plan niet. |
| `no_finalised_days` | Er is nog geen enkele dag afgesloten. |
| `sealing_pending` | Er zijn afgesloten dagen, maar het netto rendement heeft er nog geen verzegeld; de volgende dag wordt verzegeld na de eerstvolgende dagwisseling. De laatste poging staat in de diagnostiek als `net_return_last_seal`. |
| `no_finalised_days_in_accounting_period` | Wel afgesloten dagen, maar geen binnen de periode sinds je aankoopdatum. |

De attributen `unsealed_past_days`, `unsealed_by_reason` en `sealed_through` vertellen
welke dagen nog niet zijn meegeteld en waarom — handig als het cijfer stil lijkt te staan.

**Slijtagetarief per verzegelde dag.** Elke verzegelde dag bewaart het slijtagetarief (EUR
per DC kWh) waarmee hij is verzegeld. Een som over dagen telt de slijtage van elke dag op
tegen zijn eigen vastgelegd tarief; opgeslagen dagen worden nooit opnieuw gewaardeerd als
het ingestelde tarief verandert. De attributen `wear_rate_min_eur_per_dc_kwh` en
`wear_rate_max_eur_per_dc_kwh` tonen het bereik van de tarieven over de opgetelde dagen,
zodat een som met gemengde tarieven zichtbaar is. Ze zijn leeg (onbekend, nooit 0) voor
dagen die zijn verzegeld voordat het tarief werd vastgelegd.
Verzegelde dagen worden bewust niet opnieuw gewaardeerd: de cijfers zijn de geschiedenis zoals
die is geboekt. Het attribuut `wear_rate_applied_now_eur_per_dc_kwh` toont het tarief dat nu
geldt (dezelfde waarde als `wear_cost.value` in de diagnostiek), zodat een verschil met het
verzegelde bereik zichtbaar is. Het diagnostiekblok `wear_cost.wear_rate_audit` toont per dag
het verzegelde tarief en het tarief in de opgeslagen evaluatie, en markeert een verschil.
Slijtage wordt maar één keer geteld, in het totaal.

---

### Gerealiseerde en prognose-attributen

De terugverdientijd-sensoren (per apparaat en het totaal) tonen twee aparte groepen. De
**gerealiseerde** groep (`investment_eur`, `realised_net_saving_eur`, `recovered_pct`,
`annual_return_pct_realised`, `annual_return_reason`) leest alleen verzegelde dagen. De
**prognose**groep (`forecast`, `forecast_remaining_payback_years`, `forecast_annual_return_pct`,
`forecast_basis`, `forecast_reason`) is een duidelijk gemarkeerde schatting uit het meelopende
gemiddelde van de laatste 30 volledige dagen. Redencodes: `insufficient_history`,
`no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured`. Beide groepen zijn alleen rapportage. Zie
[Sensoren en entiteiten](entities.md) voor de volledige tabel.

Een bedrag dat niet is ingesteld is onbekend, nooit nul, en er wordt geen prijs voor zonnepanelen
aangenomen. Alleen het batterijbedrag voedt de slijtagekosten; de andere bedragen zijn alleen
rapportage. De boiler- en warmtepompsensoren tonen de vertaalde status "Niet van toepassing (… in schaduwmodus)" (`not_applicable_shadow`, met `status` en `unavailable_reason: no_realised_source` als attributen) totdat er een gerealiseerde bron
is geregistreerd (de boiler draait in schaduwmodus); PV toont `no_realised_benefit` alleen
totdat er gemeten dagen zijn.

## Twee grenzen die je niet moet verwarren

Bij een verkoop gaat er meer uit de batterij dan er bij de meter aankomt, omdat je huis
zijn deel er eerst afhaalt.

```
Uit de batterij:  1,0 kW
Huis gebruikt:    0,3 kW
Bij de meter:     0,7 kW
```

Alpha EMS publiceert allebei, elk aan de eigen kant, en zegt er expliciet bij welke het
is: `objective_boundary` is `battery` bij een aankoop en `meter` bij een verkoop.

⚠️ **Elk gepubliceerd doel is AC.** `objective_boundary` zegt aan welke meterkant het
gemeten wordt, niet of het AC of DC is. Doe er dus **geen** rendementsfactor overheen.

---

## Ondergrens voor de terugleverprijs en terugleverkosten

Twee optionele aannames aan de terugleverkant, beide standaard uit:

- **Ondergrens terugleverprijs** (`export_floor_eur_kwh`): de laagste terugleverprijs die je verwacht te ontvangen. Leeg betekent geen ondergrens.
- **Terugleverkosten** (`feed_in_fee_eur_kwh`): een vergoeding aan de leverancier per teruggeleverde kWh. Standaard 0.

De volgorde is: `ruw = marktprijs + aanpassing teruglevering + teruggave belasting`, `netto = ruw - terugleverkosten`, en met een ondergrens `teruglevering = max(netto, ondergrens)`. De ondergrens geldt voor de eindprijs na de kosten. Voorbeeld (verzonnen waarden): markt 0,05, aanpassing 0,0182 en kosten 0,01 geven 0,0582; een ondergrens van 0,07 verhoogt dat naar 0,07.

**Beide opties volgen de regeldatum.** De regeldatum is automatisch: het wettelijke einde van salderen geldt, dus beide opties worden gelezen. Een datum die een oudere versie heeft opgeslagen (`tariff_rules_from`) blijft gelden als override; de leverancierspagina toont hem alleen-lezen. Vóór de regeldatum (salderen) is de terugleverprijs gelijk aan de inkoopprijs en gelden ondergrens en kosten niet.

Het attribuut `plan_export_basis` van de terugleverprijs-sensor volgt het regime van het getoonde kwartier: `marginal_netting_blend` tot en met 2026-12-31 en `supplier_feed_in` vanaf 2027-01-01 (lokale tijd).

Of je een ondergrens nodig hebt hangt af van je contract. De wet stelt een minimum van niet minder dan 50% van de afgesproken prijs voor geleverde elektriciteit; hoe dat voor jouw contract uitpakt, moet je zelf nagaan. De integratie gaat daar niet van uit, behalve voor Frank Energie dynamisch vanaf 2027 (zie hieronder).

**Frank Energie dynamisch vanaf 2027.** De terugleverprijs wordt gemodelleerd als de hoogste, per kwartier, van de marktprijs plus 0,01815 EUR/kWh (door Frank vermeld als 0,0182) en 50% van de kale leveringsprijs (marktprijs plus inkoopvergoeding, zonder energiebelasting en btw). Bij een nul of negatieve marktprijs geldt de ondergrens van 50% niet: de terugleverprijs is dan de marktprijs plus 0,01815. Bron: de kennisbankpagina van Frank Energie over terugleververgoeding.

---

## Prijsbronnen: gebruiksvoorwaarden en het ENTSO-E-token

De eigen prijsbron (altijd aan) haalt day-ahead-prijzen op bij openbare bronnen. De volgorde stel je in met `own_price_source_order`: eerst **Nord Pool**, daarna **Energy-Charts** als terugval. **ENTSO-E** is optioneel en wordt alleen gebruikt met je eigen token.

- **Bronvermelding:** de data van Energy-Charts komt van Fraunhofer ISE. Houd de vermelding "Energy-Charts (Fraunhofer ISE)" aan waar je die prijzen opnieuw publiceert.
- **Licentie:** Energy-Charts-data valt onder CC BY 4.0. Controleer de actuele voorwaarden van de aanbieder voor hergebruik: [Energy-Charts](https://www.energy-charts.info/). Nord Pool en ENTSO-E hebben eigen gebruiksvoorwaarden ([Nord Pool](https://www.nordpoolgroup.com/), [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/)); controleer de actuele voorwaarden van de aanbieder. Deze pagina doet geen juridische uitspraak.
- **Geen onnodige aanroepen:** day-ahead-prijzen veranderen één keer per dag. Alpha EMS vraagt geen data op die het al heeft, en jij hoort geen automatiseringen toe te voegen die deze bronnen vaker aanroepen.
- **Aanvraagbudget:** de planner vraagt de prijzen van morgen op vanaf 12:00 marktijd, hooguit één geslaagde aanvraag per bron per dag, met enkele gespreide pogingen als een bron nog niet gepubliceerd heeft. De exacte aantallen volgen de planner (issue #521); controleer de actuele voorwaarden van de aanbieder voor zijn eigen limieten.

### Waar je het ENTSO-E-token invoert

Open **Instellingen → Apparaten en diensten → Alpha EMS Manager → Configureren → Geavanceerd**. Het veld heet **ENTSO-E token (optional)** (`entsoe_token`, een wachtwoordveld). Laat het leeg om ENTSO-E niet te gebruiken. Het token vraag je zelf aan bij ENTSO-E; het is een geheim en komt nooit in logs of diagnostiek. Plak het niet in issues of schermafbeeldingen.

---

## Leveranciersregister, regels voor 2027 en bevestiging

Alpha EMS Manager bevat een klein register met tariefprofielen van leveranciers en een regelset voor de Nederlandse tariefregels van 2026 en 2027. Beide zijn optioneel. De regeldatum is automatisch (je vult hem niet in): de regelset kiest de regels op datum en je voert zelf nooit wettelijke waarden in.

**Wanneer het geldt.** Het leveranciersspoor draait als een leverancier en contract zijn gekozen (`supplier_id`, `contract_id`). De regeldatum is automatisch; een datum die een oudere versie heeft opgeslagen (`tariff_rules_from`) blijft behouden en het wettelijke einde van salderen overschrijft. Zonder leverancier worden prijzen nog steeds uit de wettelijke regels opgebouwd, nooit uit de kale marktprijs.

**Energiebelasting.** Zonder eigen instelling komt de energiebelasting per datum uit de wettelijke tabel: 0,09161 EUR/kWh excl. btw in 2026 en 0,08802 vanaf 2027-01-01. Een vast bedrag boven 0 of een energiebelastingtabel overschrijft dit. Een vaste 0,0 telt als niet ingesteld en zet de belasting dus niet uit. Ontbreekt de wettelijke waarde voor een datum, dan wordt de prijs nooit met belasting 0 berekend: die intervallen houden de door de leverancier afgewerkte prijs en worden als onbevestigd gemarkeerd. Gebruikers die de energiebelasting leeg lieten, zien de inkoopprijzen met de wettelijke belasting stijgen.

**Wat het register bevat.** Per leverancier en contract: gedateerde componenten zoals een inkoopopslag, een terugleveropslag, een vergoeding per kWh, een bonus of een vast maandbedrag, elk met een bron en een versie. Het register bevat geen persoonsgegevens. Het wordt met de integratie meegeleverd. Er staat geen remote update aan: de integratie haalt zelf geen registergegevens op, en een gedownload bestand wordt pas na strenge controles geaccepteerd en nooit toegepast zonder jouw bevestiging.

**Bevestigde en onbevestigde waarden.** Elk component is bevestigd of onbevestigd. Onbevestigde componenten (bijvoorbeeld een waarde uit een contractopname in plaats van een officiële pagina, of een ondergrens zoals "minimaal 50% van het leveringstarief") worden nooit stilzwijgend toegepast. De energiebelasting en belastingvermindering voor 2027 zijn ook onbevestigd: de regels zijn pas definitief als de Eerste Kamer heeft besloten en worden na die stemming opnieuw gecontroleerd. Controleer elke waarde aan de hand van je eigen contract. Het register stelt niet dat een waarde voor jou klopt.

**De stap bevestigen of corrigeren.** Nadat je een leverancier en contract kiest, toont de optiestap het profiel met alle componenten en de bron. Je kunt:

- het profiel bevestigen zoals getoond (`confirm_profile`);
- per component je eigen waarde invullen (een persoonlijke korting of een andere opslag); je eigen waarde telt als bevestigd;
- de bonusvoorwaarden aanvinken die voor jou gelden (`confirmed_conditions`).

Laat je "bevestigen" uit, dan blijft het profiel onbevestigd en wordt het niet toegepast.

**Als een profiel verandert.** Krijgt het register een nieuwe versie van je profiel, of is een component onbevestigd, dan toont Home Assistant een reparatiemelding "Supplier profile needs confirmation". Tot je de nieuwe versie bevestigt, **blijven de prijzen het laatst bevestigde profiel gebruiken** (of geen profiel als je nooit hebt bevestigd). Open de opties, ga naar de pagina Leverancier en prijzen en bevestig de leveranciersvoorwaarden om de nieuwe versie toe te passen.

**Onbevestigde tarieven: geen nethandel.** Zolang de tariefbeoordeling onbevestigd is (bijvoorbeeld energiebelasting of btw is niet bevestigd, of er is nog geen beoordeling direct na een herstart), plant Alpha EMS geen netladen of teruglevering, en weigert de dispatcher zo'n doel zelf als tweede beveiliging. De batterij blijft in eigen verbruik, de sensor voor de beslisreden toont `blocked_unconfirmed_tariffs` en Home Assistant toont de reparatiemelding `tariffs_unconfirmed`, die de ontbrekende onderdelen noemt (nooit bedragen). De melding verdwijnt vanzelf zodra de tarieven bevestigd zijn.

**Regelwaarden, status en bron.** Waarden zoals geleverd (bedragen in EUR, excl. btw). Een bronlink staat er alleen als een officiële pagina is gelezen; de overige hebben er geen.

| Waarde | Jaar | Status | Bron |
|---|---|---|---|
| Energiebelasting 0,09161 EUR/kWh (tot 10.000 kWh) | 2026 | bevestigd | [Wet belastingen op milieugrondslag, art. 59](https://wetten.overheid.nl/jci1.3:c:BWBR0007168&hoofdstuk=4&artikel=59&z=2026-01-01&g=2026-01-01) |
| Belastingvermindering 519,80 EUR/jaar per aansluiting | 2026 | bevestigd | [Wet belastingen op milieugrondslag, art. 63(1)](https://wetten.overheid.nl/BWBR0007168/2026-01-01) |
| Energiebelasting 0,08802 EUR/kWh | 2027 | bevestigd | [Ministerie van Financiën: Belangrijkste wijzigingen belastingen 2027, tabel 35](https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/069a9693-c0ec-4c94-ac6e-249532632171); [Staatscourant 2026, 41510 (Bijstellingsregeling indirecte belastingen 2027, art. 59 lid 1 onderdeel c Wbm)](https://zoek.officielebekendmakingen.nl/stcrt-2026-41510.html); wettekst op wetten.overheid.nl niet gelezen (#3390) |
| Belastingvermindering 519,58 EUR/jaar | 2027 | bevestigd | [Ministerie van Financiën: Belangrijkste wijzigingen belastingen 2027, tabel 35](https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/069a9693-c0ec-4c94-ac6e-249532632171); wettekst op wetten.overheid.nl niet gelezen (#3390) |
| Frank Energie dynamisch 2027: vaste vergoeding 7,25 EUR/maand, inkoop- en terugleveropslag 0,01815 EUR/kWh (incl. btw) | 2027 | bevestigd | [Frank compare page](https://www.frankenergie.nl/nl/dynamisch-energiecontract/dynamisch-energiecontract-vergelijken); btw-grondslag afgeleid (incl. btw) uit het rekenvoorbeeld van Frank; geen primaire bron met btw-grondslag of startdatum 2027 gevonden, gecontroleerd 28-12-2026 |
| Einde salderingsregeling 2027-01-01 | 2027 | bevestigd | [Rijksoverheid: Salderingsregeling stopt in 2027](https://www.rijksoverheid.nl/themas/klimaat-milieu-en-natuur/energie-thuis/salderingsregeling). Statussen: bevestigd, aangekondigd (nog niet definitief) of ontbreekt (niet gepubliceerd, nooit 0) |
| Btw 21% | alle | bevestigd | [business.gov.nl](https://business.gov.nl/finance-and-taxes/vat/vat-rates-and-exemptions/) |

**Energiebelasting en btw worden één keer toegepast.** Het profiel levert de opslag exclusief btw; energiebelasting en btw worden één keer door de prijsopbouw toegevoegd, niet nog eens bovenop de waarde van de leverancier. Aan de terugleverkant is er vanaf de ingangsdatum van de regels geen energiebelasting of btw op de teruglevering. Negatieve marktprijzen werken zoals beschreven onder [Export](#export) hierboven.

Voorbeeld (verzonnen waarden): een marktprijs van 0,10, een bevestigde opslag van 0,02 excl. btw en een energiebelasting van 0,09 geven een inkoopprijs van (0,10 + 0,02 + 0,09) x 1,21.

## Tarieven bijwerken

Tarieven veranderen. Dit hoofdstuk beschrijft hoe je ze zelf bijwerkt en wat de integratie doet bij ongeldige of onbevestigde gegevens. Er staan geen tariefbedragen in.

**Het overschrijfbestand.** Zet een bestand met de naam `registry_override.json` in de map `<config>/alpha_ems_manager/` (naast je `configuration.yaml`; maak de map aan als die ontbreekt). Het is een JSON-document in hetzelfde formaat als het meegeleverde register: `schema_version` (het geheel getal 1), `data_version`, `generated_at` en een lijst `profiles`. Elk profiel heeft een `supplier_id`, een `contract_id`, een `version`, een `source` (url, retrieved_at, doc_date) en een lijst `components`, elk met een `kind`, een `value`, een `unit` en een vlag `confirmed`. Het bestand wordt gelezen als de integratie laadt; herlaad de integratie na een wijziging.

**De geldigheidsdatum per tarief.** Elk profiel heeft een datum `valid_from` en optioneel een datum `valid_to` (exclusief; leeg betekent open). Een profiel geldt op dagen met `valid_from <= dag < valid_to`. Voor een nieuw tarief voeg je een nieuw profiel toe met een nieuwe `valid_from` en sluit je het oude af met `valid_to`. Geldigheidsperioden van dezelfde leverancier en hetzelfde contract mogen elkaar niet overlappen.

**Validatie.** Het bestand wordt streng gecontroleerd: het moet leesbare JSON zijn, elk veld moet het juiste type hebben, getallen moeten eindig zijn, datums moeten ISO-datums zijn en `valid_to` moet na `valid_from` liggen. Eén fout maakt het hele bestand ongeldig; het wordt nooit half toegepast.

**Terugvalvolgorde.** De integratie gebruikt, in deze volgorde:

1. het overschrijfbestand, als het de validatie doorstaat;
2. het register dat met de integratie wordt meegeleverd;
3. niets: kan zelfs het meegeleverde bestand niet worden gelezen, dan staat het leveranciersspoor uit en gelden de wettelijke regels met de standaardvoorwaarden.

Een ontbrekend overschrijfbestand is normaal en geen fout.

**Ongeldige gegevens: reparatiemelding en diagnostiek.** Is het overschrijfbestand onleesbaar of ongeldig, dan valt de integratie terug op het meegeleverde register en toont Home Assistant de reparatiemelding `tariff_registry_invalid` met een redencode (bijvoorbeeld `override_invalid` of `override_unreadable`). De melding komt één keer per wijziging en verdwijnt vanzelf als het register weer geldig is. De diagnostiekdownload heeft een blok `tariff_registry` met de sleutels `source` (`override`, `bundled` of `none`), `valid`, `expired`, `reason`, `uncertain` en `any_uncertain`. Het blok bevat alleen redencodes, geen bestandsinhoud.

**Geen netwerk bij het opstarten.** De integratie downloadt bij het opstarten nooit tariefgegevens. Zonder jouw actie leest ze alleen de twee lokale bestanden.

**Optionele remote update.** De schakelaar `registry_remote_update` (op de pagina Wettelijke waarden - alleen overschrijven, menu-item *Leverancier: wettelijke waarden*, `supplier_advanced`) staat **standaard uit**. Pas als je hem aanzet, controleert de integratie het openbare register van dit project. Een gedownload bestand doorstaat dezelfde strenge validatie en wordt nooit toegepast zonder jouw bevestiging.

**Belastingvermindering.** Wijkt je eigen belastingvermindering (heffingskorting) af van de meegeleverde waarde, stel die dan in bij de opties: `tax_reduction_eur_year` (EUR per jaar) en `tax_reduction_from` (een ISO-datum vanaf wanneer het geldt). Beide zijn standaard leeg; leeg betekent dat de meegeleverde waarde geldt. Alleen de contractvergelijking leest ze.

**Status onbevestigd.** Een component die niet bevestigd is (`confirmed` false in het bestand, of geen officiële bron) is **onbevestigd**. De integratie verzint er nooit een bedrag voor en vult nooit stilzwijgend een 0 in. Het wordt niet toegepast tot je het bevestigt of je eigen waarde invult (zie de stap bevestigen of corrigeren hierboven), en de diagnostiek vermeldt het onder `uncertain`; `any_uncertain` is true zolang er minstens één zo'n component is. Zie prijzen die van een onzeker component afhangen als een schatting.

---

---

## Bron van de batterijgarantie

De standaard verwachte levensduur (10.000 cycli, `battery_expected_life_cycles`) is een technisch
getal dat als slijtagedeler dient, geen garantie. De oude sleutel `battery_warranty_cycles` wordt
nog gelezen als de nieuwe sleutel leeg is; er is geen migratie en de opgeslagen waarde blijft staan.
De garantievoorwaarden (3.110 cycli, 10 jaar, 70% eindcapaciteit) komen uit het AlphaESS-document
"Warranty Conditions for the AlphaESS Residential Product SMILE-G3 Series (EU, systems installed
from 2026-01-01)":
<https://www.alphaess.com//Public/Uploads/files/20260115/20260115044658444_1083101_685473.pdf>

## Verder lezen

[Sensoren en entiteiten](entities.md) · [Hoe werkt Alpha EMS?](how-it-works.md) ·
[Contractvergelijking](contract-comparison.md) · [Diagnostiek](diagnostics.md) · [Trading Log](../TRADING_LOG.md)
