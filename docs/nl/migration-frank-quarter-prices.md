# Migreren van Frank Quarter Prices naar de eigen prijssensoren

**Geldt voor beta.60 en later.** Alpha EMS bouwt nu zelf all-in prijzen per kwartier. De
losse integratie Frank Quarter Prices (FQP) is niet meer nodig. De entiteit-id's hieronder
zijn voorbeelden; controleer de jouwe onder **Instellingen → Apparaten en diensten**.

## Wat verandert in beta.60

- De eigen prijsmotor staat **standaard aan en leidt**. Frank Quarter Prices is alleen nog
  een terugval.
- Een bestaande beta.59-entry wordt **automatisch gemigreerd** (config-entry-versie
  tot en met 2.5; de Frank-stap is 2.3 → 2.4 en 2.4 → 2.5 ruimt alleen vervallen sensoren in het entiteitenregister op):
  - De eigen prijsservice staat altijd aan; er is geen optie om hem uit te zetten.
  - Had de entry een `frank_entry_id`, dan wordt de leverancier `frank-energie` met
    contract `dynamic`.
  - Een reparatiemelding `fqp_no_longer_needed` meldt dat de oude integratie weg kan.
- Het veld Frank Quarter Prices bij installatie en opties is **optioneel**. Het wordt alleen
  getoond zolang er een FQP-entry bestaat, en je kunt het leegmaken.

## Wat vervangt wat

| Oud (Frank Quarter Prices) | Nieuw (Alpha EMS) |
|---|---|
| FQP-sensor huidige all-in inkoopprijs (bijvoorbeeld `sensor.example_fqp_buy_price`) | `sensor.alpha_ems_import_price` |
| FQP-sensor huidige terugleverprijs (bijvoorbeeld `sensor.example_fqp_sell_price`) | `sensor.alpha_ems_export_price` |
| FQP-attributen met prijslijst per kwartier | De attributen `prices` en `known_until` van de twee sensoren hierboven |
| Optie `frank_entry_id` (Frank Quarter Prices-instantie) | Eigen prijsbronopties (leverancier, contract); maak het Frank-veld leeg |

Zie ook de [entiteitendocs](entities.md#migratie--en-vervangingstabel).

## Stappen, op volgorde

1. **Werk** Alpha EMS bij naar beta.60. De migratie draait vanzelf; je hoeft niets in te
   stellen.
2. **Controleer** dat `sensor.alpha_ems_import_price` en `sensor.alpha_ems_export_price`
   een waarde hebben en dat `known_until` in de komende kwartieren reikt.
3. **Vergelijk enkele dagen.** Zet de oude FQP-sensoren en de nieuwe sensoren naast elkaar
   in een historiegrafiek. Kleine afrondingsverschillen zijn normaal; grote, vaste
   verschillen niet. Controleer leverancier en contract in de opties als ze afwijken.
4. **Schakel** automatiseringen, templates en dashboards over van de FQP-sensoren naar
   `sensor.alpha_ems_import_price` en `sensor.alpha_ems_export_price`.
5. **Maak het Frank-veld leeg** in de opties van Alpha EMS (**Configureren**). Alpha EMS
   blijft werken met eigen prijzen.
6. **Verwijder** de integratie Frank Quarter Prices. De reparatiemelding
   `fqp_no_longer_needed` verdwijnt dan.

## Terugdraaien

Kloppen de eigen prijzen niet, dan kun je tot en met stap 5 terug:

1. Open de opties van Alpha EMS en kies je Frank Quarter Prices-instantie opnieuw in het
   Frank-veld.
2. Zet automatiseringen en dashboards terug naar de FQP-sensoren.
3. Let op: de eigen prijsbron kun je niet uitzetten; Frank blijft een bron aan de
   leverancierskant naast de eigen bron.

Na stap 6 installeer je eerst Frank Quarter Prices opnieuw en volg je daarna het
terugdraaien hierboven.

## Er gaat geen data verloren

- De historie van de sensoren van de oude integratie blijft in de recorder van Home
  Assistant staan. Alpha EMS verwijdert die niet.
- De eigen prijsopslag vult vooruit vanaf het moment dat de eigen bron draait. Het
  verleden wordt niet herschreven.
- De nieuwe prijssensoren beginnen hun eigen historie; oude en nieuwe grafiek kunnen naast
  elkaar staan.
