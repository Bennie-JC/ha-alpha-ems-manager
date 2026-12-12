# 1.0.0-beta.60: LP only, own price engine

The full release notes are in
[`docs/ems-beta60/RELEASE_NOTES.md`](../ems-beta60/RELEASE_NOTES.md).

The LP is the only optimizer and the own price engine leads the price path. Anything
that writes to a device is still off by default. The config entry migrates to minor 2.5.
The new storage layout is passive in this release.
