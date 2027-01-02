# Installing or updating EMS Next Generation

EMS Next Generation is part of Alpha EMS Manager `1.0.0-beta.130`. It is a
full release with a beta version name, so HACS offers it without any setting.

## Install through HACS

1. In Home Assistant, open **HACS**.
2. Open the **⋮** menu (top right) → **Custom repositories**.
3. Enter:
   - **Repository:** `https://github.com/Bennie-JC/ha-alpha-ems-manager`
   - **Type:** `Integration`
4. Click **Add**, search HACS for **Alpha EMS Manager** and open it.
5. Pick `1.0.0-beta.130` and click **Download**.
6. **Restart Home Assistant.**
7. Add the integration under **Settings → Devices & services** and continue
   with [`CONFIGURATION.md`](CONFIGURATION.md).

## Update from an earlier beta

Before you update, make a backup: see
[`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).

1. Open **HACS** → **Alpha EMS Manager**.
2. Choose **Update information** or reload the page so HACS sees `1.0.0-beta.130`.
3. Click **Update** (or **Download** with that version selected) and restart
   Home Assistant.

Your existing options carry over. The config entry moves from version 2.1 to
2.2 automatically; nothing new is switched on (see
[`CONFIGURATION.md`](CONFIGURATION.md)).

## Optional: register probe source

Release notes for this version: [`RELEASE_NOTES_1.0.0-beta.130.md`](RELEASE_NOTES_1.0.0-beta.130.md). Previous: [`RELEASE_NOTES_1.0.0-beta.129.md`](RELEASE_NOTES_1.0.0-beta.129.md), [`RELEASE_NOTES_1.0.0-beta.128.md`](RELEASE_NOTES_1.0.0-beta.128.md), [`RELEASE_NOTES_1.0.0-beta.127.md`](RELEASE_NOTES_1.0.0-beta.127.md), [`RELEASE_NOTES_1.0.0-beta.126.md`](RELEASE_NOTES_1.0.0-beta.126.md), [`RELEASE_NOTES_1.0.0-beta.125.md`](RELEASE_NOTES_1.0.0-beta.125.md), [`RELEASE_NOTES_1.0.0-beta.124.md`](RELEASE_NOTES_1.0.0-beta.124.md), [`RELEASE_NOTES_1.0.0-beta.123.md`](RELEASE_NOTES_1.0.0-beta.123.md), [`RELEASE_NOTES_1.0.0-beta.122.md`](RELEASE_NOTES_1.0.0-beta.122.md), [`RELEASE_NOTES_1.0.0-beta.121.md`](RELEASE_NOTES_1.0.0-beta.121.md), [`RELEASE_NOTES_1.0.0-beta.120.md`](RELEASE_NOTES_1.0.0-beta.120.md), [`RELEASE_NOTES_1.0.0-beta.119.md`](RELEASE_NOTES_1.0.0-beta.119.md), [`RELEASE_NOTES_1.0.0-beta.118.md`](RELEASE_NOTES_1.0.0-beta.118.md).

The advanced options step has two optional settings for a read-only register
probe: the name of a Home Assistant Modbus hub and the unit id (default 1).
Both are empty or default out of the box, and an empty hub means no reads and
no traffic. With a hub set, the probe reads with function code 03 only, once at
start-up and then every 900 s, with a 120 s budget per round. The result is in
the diagnostics. Nothing is ever written.

## Beta version names

Releases are full GitHub releases that keep a beta version name, so no HACS
setting is needed: the installed tag and the latest version are the same.

## The `highspy` requirement

The planner uses the HiGHS solver through the Python package `highspy`.
`manifest.json` pins it as a hard requirement: `highspy==1.16.1`.

- Home Assistant installs it by itself when it loads the integration; no
  manual step is needed on a normal installation.
- If the package cannot be installed (for example no network access to the
  Python package index, or no wheel for your platform), **Home Assistant
  refuses to load the integration**. The Home Assistant log then names
  `highspy==1.16.1` as the requirement that failed.
- Fix the cause (network, platform) and restart. Do not remove the requirement
  from `manifest.json`.

## Manual installation

Copy `custom_components/alpha_ems_manager/` into your `config/custom_components/`
folder and restart. The `highspy` requirement applies here too.
