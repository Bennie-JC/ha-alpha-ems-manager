🇳🇱 **Nederlands** | 🇬🇧 [English](../en/contract-comparison.md)

# Contractvergelijking

**In één zin:** een indicatieve jaarkostenbandbreedte per energiecontract, op basis van
je eigen kwartierprofiel, met een status voor elk prijsonderdeel.

> **Huidige beperking.** In deze release geeft de service `compare_contracts` op een
> echte installatie `unavailable_reason: no_flow_data` terug, omdat er nog geen
> kwartierstromenbron aan gekoppeld is. De methode hieronder beschrijft wat het rapport
> bevat zodra die bron er is; nu zie je een lege lijst `contracts`.

## Wat het is, en wat niet

De vergelijking geeft bandbreedtes, geen oordeel. Ze zet contracten nooit op volgorde,
noemt geen "beste" en zegt nooit dat je moet overstappen. Elk rapport bevat dezelfde
vaste disclaimer. Je gegevens blijven lokaal: er gaat niets naar een leverancier of een
externe dienst.

## Methode

1. **Prijzen per kwartier.** Elk kwartier van je profiel krijgt de marktprijs van dat
   kwartier plus de onderdelen van het contract (opslag, energiebelasting, vaste
   kosten, btw).
2. **Jaarsimulatie.** De kwartieren tellen op tot jaarkosten, per contract.
3. **Batterij opnieuw doorrekenen per contract.** Het batterijplan wordt onder de
   prijzen van elk contract opnieuw berekend, zodat een contract wordt beoordeeld met
   het batterijgedrag dat erbij past.
4. **Gevoeligheid.** Het resultaat wordt herhaald met een meer en een minder
   volatiele markt en met elke gepubliceerde tegenstrijdige waarde van een onderdeel;
   de uiterste uitkomsten vormen de bandbreedte.

## De service en het rapport

`compare_contracts` is een Home Assistant-service die een antwoord teruggeeft (hij
wijzigt niets). Het optionele veld `entry_id` kiest de integratie-entry. Hetzelfde
rapport staat in de diagnostiek onder `contract_comparison`.

Velden op het hoogste niveau:

| Veld | Betekenis |
|---|---|
| `report_version` | Versie van de rapportindeling |
| `rules_reference_date` | De lokale datum waarvan de belasting- en heffingsregels zijn gebruikt |
| `disclaimer` | De vaste disclaimer, als tekst `en` en `nl` |
| `contracts` | Eén item per contract |
| `truncated` | `true` als er meer contracten waren dan het rapport bevat |
| `unavailable_reason` | Alleen bij een lege `contracts`: `no_flow_data` of `no_supplier_selected` |

Velden per contract:

| Veld | Betekenis |
|---|---|
| `contract`, `own` | De naam van het contract, en of het jouw gekozen contract is |
| `annual_cost_eur` | `low` en `high`: de jaarkostenbandbreedte (positief = betaald) |
| `provisional` | `true` als een onderdeel onbevestigd is |
| `source_date` | Datum van de gepubliceerde gegevens waarop het contract rust |
| `components` | Per onderdeel: `name`, `status`, `source_date`, `provisional` |
| `volatility` | Eén bandbreedte per volatiliteitsfactor (label zoals `x1.5`) |
| `conflicts` | Eén bandbreedte per onderdeel met tegenstrijdige gepubliceerde waarden |
| `summary` | Een neutrale zin in `en` en `nl` |

Voorbeeld (verzonnen huishouden: 3.500 kWh per jaar, 4 kWp zonnepanelen, 10 kWh
batterij). Een contract kan tonen: jaarkosten `low` 610, `high` 690, `provisional`
waar. De zin zegt dan dat het contract EUR 610 tot 690 per jaar zou kosten. Dat is een
bandbreedte voor dit verzonnen huishouden, geen voorspelling voor het jouwe.

## Een bandbreedte en een status lezen

- De bandbreedte is een lage en een hoge waarde. Een bredere bandbreedte betekent meer
  onzekerheid: een onbevestigd onderdeel, een volatiele markt of tegenstrijdige
  gepubliceerde waarden.
- De status van een onderdeel zegt hoe zeker de gegevens zijn. **Onbevestigd** betekent
  dat de waarde uit een bron komt die nog niemand met jouw contract heeft vergeleken.
  Ze geldt als voorlopig en vergroot de bandbreedte. Ze wordt nooit stilzwijgend
  toegepast.
- `rules_reference_date` is de lokale datum waarop het rapport is gemaakt. De regels
  die op die datum gelden worden gebruikt.

## Beperkingen

- **Salderingskorting 2026.** De korting voor teruggeleverde energie hangt af van je
  jaarvolume, dat pas aan het eind van het jaar bekend is. Het batterijplan onder de
  regels van 2026 is daarom een benadering.
- **Energiebelasting 2027.** Het niveau voor 2027 is onbevestigd tot de stemming in de
  Eerste Kamer op 2026-12-15. Het wordt als onbevestigd getoond; volg de status in de
  tariefregels en niet deze pagina.
- **Bonussen hebben voorwaarden.** Een bonus telt alleen mee als je de voorwaarde hebt
  bevestigd (zie hieronder). Anders blijft hij buiten de bandbreedte.
- **Resultaten per contract zijn bandbreedtes.** Ze zijn geen aanbeveling.
- **Gepubliceerde gegevens.** Contractgegevens komen uit de gepubliceerde voorwaarden
  van de leverancier en kunnen verouderd zijn; controleer de voorwaarden van de
  leverancier zelf.

## Je persoonlijke voorwaarden corrigeren

Persoonlijke kortingen, ledenkortingen en bonusvoorwaarden staan niet in gepubliceerde
gegevens. Die voer je zelf in:

1. Open de opties van de integratie en ga naar de economiepagina.
2. Kies je leverancier en open de stap waarin je de leveranciersvoorwaarden bevestigt.
3. Bevestig per onderdeel het profiel zoals getoond, of voer je eigen waarde in. Een
   eigen waarde geldt als bevestigd.
4. Vink de bonusvoorwaarden aan die echt voor jou gelden.

Deze voorwaarden worden bewaard in de opties van je eigen Home Assistant-installatie.
Ze maken geen deel uit van het rapport en worden nooit geëxporteerd of ergens heen
gestuurd.

## Verder lezen

[Economie](economics.md) · [Diagnostiek](diagnostics.md) · [Configuratie](configuration.md)
