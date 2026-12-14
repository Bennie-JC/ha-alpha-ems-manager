# Installing or updating EMS Next Generation

EMS Next Generation is part of Alpha EMS Manager `1.0.0-beta.65`. It is a
pre-release, so HACS only offers it when beta versions are enabled.

## Install through HACS

1. In Home Assistant, open **HACS**.
2. Open the **⋮** menu (top right) → **Custom repositories**.
3. Enter:
   - **Repository:** `https://github.com/Bennie-JC/ha-alpha-ems-manager`
   - **Type:** `Integration`
4. Click **Add**, search HACS for **Alpha EMS Manager** and open it.
5. Enable **Show beta versions** (see below), pick `1.0.0-beta.65` and click
   **Download**.
6. **Restart Home Assistant.**
7. Add the integration under **Settings → Devices & services** and continue
   with [`CONFIGURATION.md`](CONFIGURATION.md).

## Update from an earlier beta

Before you update, make a backup: see
[`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).

1. Open **HACS** → **Alpha EMS Manager**.
2. Enable **Show beta versions**, then choose **Update information** or reload
   the page so HACS sees `1.0.0-beta.65`.
3. Click **Update** (or **Download** with that version selected) and restart
   Home Assistant.

Your existing options carry over. The config entry moves from version 2.1 to
2.2 automatically; nothing new is switched on (see
[`CONFIGURATION.md`](CONFIGURATION.md)).

## Enable beta versions

In HACS, open **Alpha EMS Manager**, use the **⋮** menu and enable
**Show beta versions** (on some HACS versions the toggle sits in the
**Redownload** dialog). Without it HACS offers only the latest stable release,
and none exists yet. When beta versions are hidden, HACS shows a commit sha as
the available update, so the update entity keeps offering an update after you
installed a release tag.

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
