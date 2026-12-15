# Installing or updating EMS Next Generation

EMS Next Generation is part of Alpha EMS Manager `1.0.0-beta.67.5`. It is a
full release with a beta version name, so HACS offers it without any setting.

## Install through HACS

1. In Home Assistant, open **HACS**.
2. Open the **⋮** menu (top right) → **Custom repositories**.
3. Enter:
   - **Repository:** `https://github.com/Bennie-JC/ha-alpha-ems-manager`
   - **Type:** `Integration`
4. Click **Add**, search HACS for **Alpha EMS Manager** and open it.
5. Pick `1.0.0-beta.67.5` and click **Download**.
6. **Restart Home Assistant.**
7. Add the integration under **Settings → Devices & services** and continue
   with [`CONFIGURATION.md`](CONFIGURATION.md).

## Update from an earlier beta

Before you update, make a backup: see
[`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).

1. Open **HACS** → **Alpha EMS Manager**.
2. Choose **Update information** or reload the page so HACS sees `1.0.0-beta.67.5`.
3. Click **Update** (or **Download** with that version selected) and restart
   Home Assistant.

Your existing options carry over. The config entry moves from version 2.1 to
2.2 automatically; nothing new is switched on (see
[`CONFIGURATION.md`](CONFIGURATION.md)).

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
