# Boilerstreefwaarde: eenmalige hardwarebevestiging

Alpha EMS kan de streefwaarde van de boiler schrijven via
`water_heater.set_temperature`. Die service is **nog niet op echte hardware
bevestigd**. Zolang je de onderstaande stappen niet hebt uitgevoerd, geldt het
schrijfpad als onbevestigd; deze pagina beweert niets anders.

## Wat diagnostiek laat zien

Het veld `readback_capability` in het blok `boiler_plan` (alleen lezen, geen
schrijfactie, geen service-aanroep) toont, los van of er ooit geschreven is:

| Veld | Betekenis |
| --- | --- |
| `service_available` | `water_heater.set_temperature` is geregistreerd in Home Assistant |
| `temperature_attribute_readable` | de boiler-entiteit heeft een numeriek attribuut `temperature` |
| `last_read_c` | de laatst gelezen waarde in °C |
| `last_verify_status` | status van de controle door terug te lezen na de laatste schrijfactie, `null` als er nog niet geschreven is |

Een veld dat niet te lezen is, is `null`. In de lijst `boiler_shadow_exit_checks`
betekent `writer_never_ran` alleen dat er nog geen schrijfactie is geprobeerd.

## Stappen (één schrijfactie, ongeveer tien minuten)

1. Zet je eigen boilerautomatisering uit, zodat niets anders de streefwaarde schrijft.
2. Zet buiten de dure uren `permit_boiler` aan.
3. Laat Alpha EMS één keer de basiswaarde schrijven (binnen de begrenzing 35–60 °C). Er is geen omvormerregister bij betrokken.
4. Lees het attribuut `temperature` van de boiler. Verwacht: gelijk aan de basiswaarde, binnen 0,5 °C. Diagnostiek toont dan `last_verify_status` `written`; `verify_failed` betekent dat het terugleesresultaat niet klopte.
5. Terugdraaien: zet `permit_boiler` uit en controleer dat de streefwaarde weer de basiswaarde is. Zet je eigen automatisering weer aan.

Wijkt een meting af, laat `permit_boiler` dan uit en meld het; het schrijfpad blijft onbevestigd.
