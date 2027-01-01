🇳🇱 **Nederlands** | 🇬🇧 [English](../en/learning-limits.md)

# Leerlimieten

De volledige lijst met grenzen en terugvalwaarden van elke leerder staat op de
[Engelse pagina](../en/learning-limits.md). Deze pagina beschrijft de optie die bepaalt welke
dagen als leerbewijs tellen.

### Dagen overslaan waarvan het opgeslagen plan onhaalbaar was

Optie `learning_skip_infeasible_plan_days` (pagina geavanceerde opties, standaard **uit**).
Indien aan slaat een leerder die de opgeslagen regret-verdeling van een dag leest die dag over
als de beslisdagrij van dezelfde datum `planned_over_feasible` waar heeft. Een ontbrekende rij,
een rij met schema lager dan 6 of een vlag die niet precies waar is sluit nooit een dag uit;
opgeslagen rijen worden niet herberekend. Alleen de keuze van het leerbewijs verandert: het
uitgevoerde plan en alle omvormerschrijfacties blijven ongewijzigd.
`tests/test_learning_infeasible_plan_gate.py` legt vast welke dagrecordsleutels elk
ingangspunt leest:

- `_advance_bias` (`ems_runtime/learned.py`): leest `regret`. Met poort.
- `_collect_flex_evidence` (`ems_runtime/learned.py`): leest `regret`. Met poort.
- `flex_shadow.promotion_status` (`ems/forecast/flex_shadow.py`): leest geen dagrecordsleutels (alleen de schaduwrijen). Zonder poort.
- `load_promotion.promotion_status` (`ems/forecast/load_promotion.py`): leest geen dagrecordsleutels (alleen de scores van champion en challenger). Zonder poort.

De teller `days_without_regret` verandert niet door een overgeslagen dag, en `attribution`
wordt door geen enkel ingangspunt gelezen.

## Omgevingstemperatuur van de boiler en COP per watertemperatuurband

Het boilermodel neemt de omgevingstemperatuur rond het vat uit één helper
(`boiler_ambient_c` in `ems_runner.py`). Een eindige `coordinator.boiler_ambient_c` tussen
-30 en 45 °C wint; alles anders valt terug op de vaste 15 °C (`BOILER_AMBIENT_C`). Nog geen
optie of sensor zet die waarde, dus nu geldt de vaste waarde. Een warmere omgeving verlaagt
het geplande stilstandsverlies.

Bevat `boiler_heatup_bands` voor de band van de planningsreferentietemperatuur (het midden
van de boilerband) een waarde met betrouwbaarheid van minstens 0,5, dan gebruikt de LP per
stap een effectieve COP: warmtecapaciteit per K gedeeld door de geleerde elektrische kWh per
K, begrensd tussen 1,0 en 4,5. Een warmere band leert meer kWh per K en krijgt dus een
lagere COP. Zonder zulke data geldt de COP van de omgevingstemperatuur en blijft het plan
gelijk. De grenzen zijn bewust behoudend: het COP-onderzoek achter de standaardwaarden was
gesimuleerd, niet gemeten. Mode: shadow.
