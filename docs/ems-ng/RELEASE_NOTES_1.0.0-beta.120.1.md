# Release notes 1.0.0-beta.120.1

1.0.0-beta.120.1 is a re-release of 1.0.0-beta.120 with identical content. Only the version number changes; there is no functional change. For what the release contains, see [`RELEASE_NOTES_1.0.0-beta.120.md`](RELEASE_NOTES_1.0.0-beta.120.md).

1.0.0-beta.120.1 is a full release (Latest, prerelease false).

No register is written differently and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The code is identical to 1.0.0-beta.120, so the evidence of that release applies.

- Gate 7: evidence identical tree to 1.0.0-beta.120 (financial correctness: see the gate 7 line in `RELEASE_NOTES_1.0.0-beta.120.md`)
- Gate 8: evidence identical tree to 1.0.0-beta.120 (reserve protection: no cutoff or threshold is changed; see `RELEASE_NOTES_1.0.0-beta.120.md`)
- Gate 9: evidence identical tree to 1.0.0-beta.120 (entities: unchanged entity set, total 59)
- Gate 10: evidence identical tree to 1.0.0-beta.120 (regression: the diff to the tree of 2b653b3 is only the version bump)
- Gate 11: evidence Restart cycle run of 1.0.0-beta.120 on the identical tree; a new run on main is required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
