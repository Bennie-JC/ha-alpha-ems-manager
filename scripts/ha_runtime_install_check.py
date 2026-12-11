#!/usr/bin/env python3
"""Prove that highspy installs the way Home Assistant installs requirements.

Run inside the Home Assistant core image. The pin comes from the
``HIGHSPY_PIN`` environment variable or ``--pin``. Phases: ``import_before``
(highspy must not be importable yet), ``install`` (through
``homeassistant.util.package.install_package``) and ``import_after``.

Prints one JSON object with the keys ok, phase, pin, python, platform,
import_before, install_ok, import_after and error. The exit code is 0 only
when ``ok`` is true; any exception is reported as ``ok: false`` and exit 1.
``homeassistant`` is imported lazily, inside the install phase.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import sys


def _importable(name: str) -> bool:
    try:
        importlib.import_module(name)
    except ImportError:
        return False
    return True


def run(pin: str) -> dict:
    verdict: dict = {
        "ok": False,
        "phase": "start",
        "pin": pin,
        "python": sys.version.split()[0],
        "platform": platform.machine(),
        "import_before": None,
        "install_ok": None,
        "import_after": None,
        "error": None,
    }
    try:
        if not pin:
            verdict["error"] = "no highspy pin given (HIGHSPY_PIN or --pin)"
            return verdict
        verdict["phase"] = "import_before"
        verdict["import_before"] = _importable("highspy")
        if verdict["import_before"]:
            verdict["error"] = (
                "highspy is already importable; the image masks the install"
            )
            return verdict
        verdict["phase"] = "install"
        from homeassistant.util import package as ha_package

        verdict["install_ok"] = bool(ha_package.install_package(pin))
        if not verdict["install_ok"]:
            verdict["error"] = "install_package returned False"
            return verdict
        verdict["phase"] = "import_after"
        importlib.invalidate_caches()
        verdict["import_after"] = _importable("highspy")
        if not verdict["import_after"]:
            verdict["error"] = "highspy is not importable after the install"
            return verdict
        verdict["phase"] = "done"
        verdict["ok"] = True
    except BaseException as err:
        verdict["ok"] = False
        verdict["error"] = f"{type(err).__name__}: {err}"
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pin", default=os.environ.get("HIGHSPY_PIN", ""))
    try:
        args = parser.parse_args(argv)
        verdict = run(args.pin)
    except SystemExit:
        raise
    except BaseException as err:
        verdict = {
            "ok": False,
            "phase": "main",
            "error": f"{type(err).__name__}: {err}",
        }
    print(json.dumps(verdict))
    return 0 if verdict.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main())
