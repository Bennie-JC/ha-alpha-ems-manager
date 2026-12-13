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
