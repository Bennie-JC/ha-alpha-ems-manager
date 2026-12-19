# Release notes 1.0.0-beta.81.1

Hotfix on 1.0.0-beta.81 for the financial backup reserve raise. The proof is synthetic only.

## What changed

- After a financial raise of the inverter backup reserve, the integration returns to the resolved emergency reserve (season, weather, outage risk). Before, it kept its own written raised level as the floor and so stayed too high. The floor stays the inverter's fixed 10 % protection. (#3083; PR #3153)
- The financial raise end is capped at 12 h from the start of a continuous raise. Before, it rolled forward every planning round.
- New tests: `tests/test_reserve_return_to_emergency.py`.

## How to verify after installation

Open the diagnostics and look at the backup reserve block:

- `emergency_level` equals `resolved_level`.
- After the hold ends, the read-back returns to the emergency level.
- `financial_until` no longer moves every round.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings or stored data change. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
