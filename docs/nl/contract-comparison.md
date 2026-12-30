🇳🇱 **Nederlands** | 🇬🇧 [English](../en/contract-comparison.md)

# Contractvergelijking

**In één zin:** een indicatieve jaarkostenbandbreedte per energiecontract, op basis van
je eigen kwartierprofiel, met een status voor elk prijsonderdeel.

> **Huidige beperking.** De service prijst de stromen die je installatie heeft gemeten.
> Hij heeft kwartieren in de leeropslag nodig met een gemeten netafname, een gemeten
> teruglevering en een bijpassende marktprijs. Zonder zulke kwartieren (bijvoorbeeld
> bij een verse installatie, of als er nog geen prijsgeschiedenis is) geeft hij
> `unavailable_reason: no_flow_data` terug en een lege lijst `contracts`. Het resultaat
> is zo goed als de hoeveelheid gemeten gegevens erachter; zie `basis` hieronder.

## Wat het is, en wat niet

De vergelijking geeft bandbreedtes, geen oordeel. Ze zet contracten nooit op volgorde,
noemt geen "beste" en zegt nooit dat je moet overstappen. Elk rapport bevat dezelfde
vaste disclaimer. Je gegevens blijven lokaal: er gaat niets naar een leverancier of een
externe dienst.

## Methode

1. **Gemeten stromen.** De invoer is je eigen gemeten netafname en teruglevering per
   kwartier uit de leeropslag, samen met de marktprijs van elk kwartier. Kwartieren
   zonder afname, teruglevering of prijs worden overgeslagen.
2. **Prijzen per kwartier.** Elk bruikbaar kwartier krijgt de marktprijs van dat
   kwartier plus de onderdelen van het contract (opslag, energiebelasting, vaste
   kosten, btw).
3. **Geschaald naar één jaar.** De bruikbare kwartieren zijn een steekproef, geen vol
   jaar aan gegevens. Ze worden geschaald naar één jaar van 365 dagen voordat de
   jaarkosten worden opgeteld; hoe minder gemeten dagen, hoe minder de bandbreedte
   zegt.
4. **Dezelfde stromen voor elk contract.** Dezelfde gemeten stromen worden onder elk
   contract geprijsd. Het batterijplan wordt niet per contract opnieuw berekend, dus
   het resultaat laat niet zien hoe je gedrag onder een ander contract zou veranderen.
5. **Gevoeligheid.** Het resultaat wordt herhaald met een meer en een minder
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
| `basis` | Aanwezig als er kwartieren zijn gevonden: `days` (aantal gebruikte dagen) en `flows` (beschrijving van de invoer) |
| `contracts` | Eén item per contract |
| `truncated` | `true` als er meer contracten waren dan het rapport bevat |
| `unavailable_reason` | Alleen bij een lege `contracts`: `no_supplier_selected` (geen leverancier of contract gekozen), `terms_invalid` (je opgeslagen voorwaarden zijn onleesbaar), `own_profile_unavailable` (geen profiel van jouw contract geldt op de referentiedatum), `supplier_profile_unconfirmed` (de geldende profielversie is niet bevestigd en een component is onbekend of beslissingsrelevant; `unknown_kinds` noemt ze), `invalid_inputs` (de opgeslagen stromen waren onleesbaar) of `no_flow_data` |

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
  jaarvolume, dat pas aan het eind van het jaar bekend is. Het prijzen van gemeten
  stromen, geschaald naar één jaar, onder de regels van 2026 is daarom een benadering.
- **Alleen gemeten stromen.** Omdat de batterij niet per contract opnieuw wordt
  gepland, laat de vergelijking niet zien hoe je de batterij anders zou gebruiken.
- **Energiebelasting 2027.** Het niveau voor 2027 is onbevestigd tot de stemming in de
  Eerste Kamer op 2026-12-15. Het wordt als onbevestigd getoond; volg de status in de
  tariefregels en niet deze pagina.
- **Dubbele energiebelasting op de batterij.** De correctie voor een thuisbatterij die
  dubbel belast wordt is alleen een invoer van de vergelijking
  (`battery_double_tax_correction_eur`). De service geeft hem nog niet door, dus hij
  is hier 0, en het financiële dagresultaat bevat hem ook niet.
- **Bonussen hebben voorwaarden.** Een bonus telt alleen mee als je de voorwaarde hebt
  bevestigd (zie hieronder). Anders blijft hij buiten de bandbreedte.
- **Resultaten per contract zijn bandbreedtes.** Ze zijn geen aanbeveling.
- **Gepubliceerde gegevens.** Contractgegevens komen uit de gepubliceerde voorwaarden
  van de leverancier en kunnen verouderd zijn; controleer de voorwaarden van de
  leverancier zelf.

## Je persoonlijke voorwaarden corrigeren

Persoonlijke kortingen, ledenkortingen en bonusvoorwaarden staan niet in gepubliceerde
gegevens. Die voer je zelf in:

1. Open de opties van de integratie en ga naar het menu-item Leverancier en tarief (pagina Leverancier en prijzen).
2. Kies je leverancier en open de stap waarin je de leveranciersvoorwaarden bevestigt.
3. Bevestig per onderdeel het profiel zoals getoond, of voer je eigen waarde in. Een
   eigen waarde geldt als bevestigd.
4. Vink de bonusvoorwaarden aan die echt voor jou gelden.

Deze voorwaarden worden bewaard in de opties van je eigen Home Assistant-installatie.
Ze maken geen deel uit van het rapport of van het diagnostiekblok, en Alpha EMS stuurt
ze nergens heen.

## Verder lezen

[Economie](economics.md) · [Diagnostiek](diagnostics.md) · [Configuratie](configuration.md)
