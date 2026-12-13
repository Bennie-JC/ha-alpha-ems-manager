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
  - entity: sensor.<device>_ev_charge_plan
  - entity: sensor.<device>_ev_expected_soc_at_departure
  - entity: sensor.<device>_ev_decision_reason
  - entity: switch.<device>_ev_charge_now
```

## Nettoresultaat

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

## Volledig dashboardbestand

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is een compleet dashboard met
zes weergaven: **Now**, **Plan**, **Financial**, **Learning**, **Diagnostics** en **Plan
(core cards only)**. Plak het in een dashboard in de ruwe configuratiemodus. Het gebruikt de
standaard entiteit-id's van de integratie (`sensor.alpha_ems_...`); heb je entiteiten
hernoemd, vervang dan de id's. Een test controleert dat elk entiteit-id in het bestand in de
integratie bestaat.

### Verwachtingskaarten

De weergave **Learning** toont de centrale verwachting zoals die is, zonder templaterekenwerk:
totaal vandaag en morgen, tot nu gemeten, resterend, netto import en export, kosten, PV,
betrouwbaarheid en de componenten (basis, verwarmen/koelen, boiler, EV). De kaarten voor
verwarmen/koelen, boiler en EV zijn **optioneel**: die sensoren bestaan alleen als de
apparatuur is ingesteld, dus haal de regels weg die je niet hebt. Totaal vandaag = tot nu
gemeten + resterend; de componenten dekken alleen het resterende plan.

### Lijnconventie

- **Gemeten** waarden zijn een dikke ononderbroken lijn.
- **Voorspelde** waarden zijn een gestippelde lijn.
- **Geplande** waarden (het batterijplan) zijn een doorschijnende vlakvulling.

### Vereisten

- Weergave 1 t/m 5 gebruiken `custom:apexcharts-card` voor grafieken met toekomstige data
  (plan, prijzen). Installeer die apart, bijvoorbeeld via HACS.
- Weergave 6 gebruikt alleen standaardkaarten en werkt dus zonder custom kaart.
- De apexcharts-opties in het bestand zijn niet geverifieerd tegen een specifieke
  kaartversie en het dashboard is niet getest in een draaiende Home Assistant. Rendert een
  grafiek niet, raadpleeg dan de documentatie van de kaart zelf.
