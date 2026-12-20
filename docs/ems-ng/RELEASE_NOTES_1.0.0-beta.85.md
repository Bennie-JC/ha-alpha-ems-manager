# Release notes 1.0.0-beta.85

Release on 1.0.0-beta.84 that updates the tariff catalogue: the 2027 energy tax is 0.08802 EUR/kWh excl. VAT (still announced) and an unconfirmed Zonneplan fixed monthly fee is recorded but never priced.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The full CI follows on the release PR, so the gates are listed
as evidence with a test reference, not as pass.

- Gate 7: evidence (financial correctness, tariff data changed in this release, so nothing is carried over: new tests in tests/test_supplier_catalogue.py for the unconfirmed, unpriced Zonneplan 2027 `fixed_monthly`; updated tests tests/ems/test_tariffs_statutory.py, tests/ems/test_tariffs_registry.py, tests/ems/test_tariffs_registry_fields.py, tests/ems/test_tariffs_rules.py, tests/ems/test_tariffs_rule_status.py, tests/ems/test_tariffs_automatic_rules.py, tests/ems/test_tariffs_from_options.py, tests/test_registry_notice.py, tests/test_statutory_wiring.py and tests/year_transition_helpers.py for 0.08802 and data_version 16; the full CI on the release PR decides pass)
- Gate 8: evidence carried over from 1.0.0-beta.83 ([`RELEASE_NOTES_1.0.0-beta.83.md`](RELEASE_NOTES_1.0.0-beta.83.md)); no backup reserve code changed in this release
- Gate 9: evidence carried over from 1.0.0-beta.84 ([`RELEASE_NOTES_1.0.0-beta.84.md`](RELEASE_NOTES_1.0.0-beta.84.md)); no diagnostics code changed in this release
- Gate 10: evidence (regression: tests/test_release_regressions.py and the tariff tests listed under gate 7; the full CI on the release PR decides pass)
- Gate 11: evidence carried over from 1.0.0-beta.81.2 ([`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this release yet (pass or fail is set by the release step only)

## What changed

### Tariff catalogue

- The 2027 statutory energy tax is 0.08802 EUR/kWh excl. VAT (was 0.088). The status stays `announced`; the source is Rijksoverheid, table 35. The built-in rules fallback carries the same value. (#3188)
- The Zonneplan 2027 profile (version 2) gains a `fixed_monthly` component of 6.25 EUR. It is unconfirmed (`assumed`): the source states neither a VAT basis nor a year. It is never priced, and confirming the other components does not confirm it. (#3188)
- The catalogue `data_version` is 16. (#3188)
- `docs/en/economics.md` and `docs/nl/economics.md` show the new value and source. (#3188)

## How to verify after installation

- The statutory energy tax for dates from 2027-01-01 shows 0.08802 EUR/kWh with status `announced`.
- The Zonneplan cost figures do not include a fixed monthly fee.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings change. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
