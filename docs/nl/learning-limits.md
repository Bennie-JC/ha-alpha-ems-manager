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
