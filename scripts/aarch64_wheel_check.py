#!/usr/bin/env python3
"""Static aarch64 musl wheel check for every native dependency.

Proves the aarch64 install path without executing aarch64 code: for each Python
version the ``musllinux_1_2_aarch64`` wheel of every checked requirement is
downloaded with ``pip download`` and inspected (WHEEL tag, ELF machine,
DT_NEEDED). Checked: the pinned ``highspy`` (full check), ``numpy`` (shipped by
the Home Assistant image, so unpinned: any wheel must exist) and every other
requirement in the integration manifest (generic check: tag and ELF machine).
A requirement without a matching aarch64 musl wheel fails hard. It does NOT
prove that a shared object loads, that ``libz`` exists in the Home Assistant
image, or that the solver computes correctly.

Standard library only. Exit 0 only when every check passes for every version.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

MANIFEST = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "alpha_ems_manager"
    / "manifest.json"
)
DEFAULT_VERSIONS = ("3.13", "3.14")
PLATFORM = "musllinux_1_2_aarch64"
PACKAGE = "highspy"
#: Compiled dependencies that are not manifest requirements (HA core ships them).
EXTRA_NATIVE = ("numpy",)
EM_AARCH64 = 183
MUSL_LIBC = "libc.musl-aarch64.so.1"
GLIBC = "libc.so.6"
#: Libraries that may stay unbundled (expected in the Alpine based HA image).
ALLOWED_UNBUNDLED = frozenset({"libz.so.1"})
MAIN_MODULE_PREFIXES = ("_core", "_highs")
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 2.0

PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_NEEDED = 1
DT_STRTAB = 5


class MissingWheelError(RuntimeError):
    """pip found no matching wheel for the pin (never retried)."""


class DownloadError(RuntimeError):
    """pip failed for another reason (network); retried, then raised."""


def read_pin(manifest: Path = MANIFEST) -> str:
    """Return the ``highspy==`` requirement from the integration manifest."""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for req in data.get("requirements", []):
        if isinstance(req, str) and re.match(rf"{PACKAGE}\s*==", req):
            return req.replace(" ", "")
    raise ValueError(f"no {PACKAGE}== pin in {manifest}")


def requirement_name(req: str) -> str:
    """Return the normalised project name of a requirement string."""
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", req)
    if not match:
        raise ValueError(f"cannot parse requirement {req!r}")
    return re.sub(r"[-_.]+", "-", match.group(1)).lower()


def read_requirements(manifest: Path = MANIFEST) -> list[str]:
    """Return every requirement of the manifest, then the extra native ones.

    The ``highspy`` pin comes first. A requirement is never listed twice.
    """
    data = json.loads(manifest.read_text(encoding="utf-8"))
    reqs = [
        r.replace(" ", "")
        for r in data.get("requirements", [])
        if isinstance(r, str) and r.strip()
    ]
    reqs.sort(key=lambda r: requirement_name(r) != PACKAGE)
    seen = {requirement_name(r) for r in reqs}
    reqs += [e for e in EXTRA_NATIVE if requirement_name(e) not in seen]
    return reqs


# --- ELF parsing (ELF64 little-endian) ---------------------------------------


def _check_elf(data: bytes) -> None:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    if data[4] != 2 or data[5] != 1:
        raise ValueError("not ELF64 little-endian")


def elf_machine(data: bytes) -> int:
    """Return e_machine of an ELF64 little-endian file."""
    _check_elf(data)
    return struct.unpack_from("<H", data, 18)[0]


def elf_needed(data: bytes) -> list[str]:
    """Return the DT_NEEDED names of an ELF64 little-endian file."""
    _check_elf(data)
    phoff = struct.unpack_from("<Q", data, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", data, 54)
    loads: list[tuple[int, int, int]] = []
    dynamic: tuple[int, int] | None = None
    for i in range(phnum):
        off = phoff + i * phentsize
        if off + 56 > len(data):
            raise ValueError("truncated program headers")
        p_type, _flags, p_off, p_vaddr, _pa, p_filesz, _memsz, _al = struct.unpack_from(
            "<IIQQQQQQ", data, off
        )
        if p_type == PT_LOAD:
            loads.append((p_vaddr, p_off, p_filesz))
        elif p_type == PT_DYNAMIC:
            dynamic = (p_off, p_filesz)
    if dynamic is None:
        return []
    dyn_off, dyn_size = dynamic
    needed: list[int] = []
    strtab: int | None = None
    for pos in range(dyn_off, min(dyn_off + dyn_size, len(data) - 15), 16):
        tag, val = struct.unpack_from("<qQ", data, pos)
        if tag == DT_NULL:
            break
        if tag == DT_NEEDED:
            needed.append(val)
        elif tag == DT_STRTAB:
            strtab = val
    if not needed:
        return []
    if strtab is None:
        raise ValueError("DT_NEEDED without DT_STRTAB")
    base = next((o + (strtab - v) for v, o, sz in loads if v <= strtab < v + sz), None)
    if base is None:
        raise ValueError("DT_STRTAB outside any PT_LOAD segment")
    names = []
    for idx in needed:
        start = base + idx
        end = data.find(b"\0", start)
        if start >= len(data) or end < 0:
            raise ValueError("DT_NEEDED string out of range")
        names.append(data[start:end].decode("ascii", "replace"))
    return names


# --- wheel inspection ---------------------------------------------------------


def expected_tag(python_version: str) -> str:
    """Return the WHEEL tag expected for a Python version such as ``3.14``."""
    major, minor = python_version.split(".")
    abi = f"cp{major}{minor}"
    return f"{abi}-{abi}-{PLATFORM}"


def _is_so(name: str) -> bool:
    base = PurePosixPath(name).name
    return base.endswith(".so") or ".so." in base


def check_wheel(wheel: Path, python_version: str) -> dict[str, Any]:
    """Statically check one wheel; return ``{"ok", "errors", ...}``."""
    errors: list[str] = []
    result: dict[str, Any] = {
        "wheel": wheel.name,
        "main_modules": [],
        "bundled_libs": [],
        "needed": {},
    }
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        wheel_files = [n for n in names if n.endswith(".dist-info/WHEEL")]
        tags: list[str] = []
        for n in wheel_files:
            tags += [
                line.split(":", 1)[1].strip()
                for line in zf.read(n).decode("utf-8", "replace").splitlines()
                if line.startswith("Tag:")
            ]
        want = expected_tag(python_version)
        if not tags:
            errors.append("WHEEL file has no Tag line")
        elif set(tags) != {want}:
            errors.append(f"WHEEL tag {sorted(set(tags))} != {want}")

        mains = [
            n
            for n in names
            if _is_so(n)
            and len(PurePosixPath(n).parts) == 2
            and PurePosixPath(n).parts[0] == PACKAGE
            and PurePosixPath(n).name.startswith(MAIN_MODULE_PREFIXES)
        ]
        libs = [
            n
            for n in names
            if _is_so(n)
            and any(p.endswith(".libs") for p in PurePosixPath(n).parts[:-1])
        ]
        result["main_modules"] = mains
        result["bundled_libs"] = libs
        if not mains:
            errors.append(f"no main extension module (_core*/_highs*.so) in {PACKAGE}/")
        bundled_names = {PurePosixPath(n).name for n in libs}

        for kind, members in (("main", mains), ("lib", libs)):
            for member in members:
                try:
                    data = zf.read(member)
                    machine = elf_machine(data)
                    needed = elf_needed(data)
                except ValueError as exc:
                    errors.append(f"{member}: {exc}")
                    continue
                result["needed"][member] = needed
                if machine != EM_AARCH64:
                    errors.append(f"{member}: e_machine {machine} != {EM_AARCH64}")
                if GLIBC in needed:
                    errors.append(f"{member}: NEEDED {GLIBC} (glibc)")
                if kind == "main" and MUSL_LIBC not in needed:
                    errors.append(f"{member}: NEEDED lacks {MUSL_LIBC}")
                for lib in needed:
                    if lib in (MUSL_LIBC, GLIBC) or lib in bundled_names:
                        continue
                    if lib not in ALLOWED_UNBUNDLED:
                        errors.append(f"{member}: unexpected unbundled library {lib}")
    result["errors"] = errors
    result["ok"] = not errors
    return result


def check_generic_wheel(wheel: Path, python_version: str) -> dict[str, Any]:
    """Statically check a non-highspy wheel: tags and ELF machine of every .so.

    A pure Python wheel (``none-any``) passes; a compiled one must carry only
    ``musllinux_*_aarch64`` tags for this Python and only aarch64, non-glibc ELF.
    """
    errors: list[str] = []
    result: dict[str, Any] = {"wheel": wheel.name, "native": [], "needed": {}}
    major, minor = python_version.split(".")
    py_tags = {f"cp{major}{minor}", f"py{major}", f"py{major}{minor}"}
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        tags: list[str] = []
        for n in names:
            if n.endswith(".dist-info/WHEEL"):
                tags += [
                    line.split(":", 1)[1].strip()
                    for line in zf.read(n).decode("utf-8", "replace").splitlines()
                    if line.startswith("Tag:")
                ]
        sos = [n for n in names if _is_so(n)]
        result["native"] = sos
        if not tags:
            errors.append("WHEEL file has no Tag line")
        for tag in sorted(set(tags)):
            parts = tag.split("-")
            if len(parts) != 3:
                errors.append(f"unparsable WHEEL tag {tag}")
            elif sos:
                py, abi, plat = parts
                if not (
                    py in py_tags
                    and abi in (f"cp{major}{minor}", "abi3", "none")
                    and plat.startswith("musllinux_")
                    and plat.endswith("_aarch64")
                ):
                    errors.append(
                        f"WHEEL tag {tag} is not musllinux aarch64 for {python_version}"
                    )
        for member in sos:
            try:
                data = zf.read(member)
                machine = elf_machine(data)
                needed = elf_needed(data)
            except ValueError as exc:
                errors.append(f"{member}: {exc}")
                continue
            result["needed"][member] = needed
            if machine != EM_AARCH64:
                errors.append(f"{member}: e_machine {machine} != {EM_AARCH64}")
            if GLIBC in needed:
                errors.append(f"{member}: NEEDED {GLIBC} (glibc)")
    result["errors"] = errors
    result["ok"] = not errors
    return result


# --- download -----------------------------------------------------------------


def download_wheel(
    pin: str,
    python_version: str,
    dest: Path,
    runner: Callable[..., Any] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> Path:
    """Download the aarch64 musl wheel for ``pin``; retry network errors only."""
    major, minor = python_version.split(".")
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--no-deps",
        "--only-binary=:all:",
        "--platform",
        PLATFORM,
        "--implementation",
        "cp",
        "--python-version",
        python_version,
        "--abi",
        f"cp{major}{minor}",
        "-d",
        str(dest),
        pin,
    ]
    last = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        proc = runner(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            wheels = sorted(dest.glob("*.whl"))
            if not wheels:
                raise DownloadError(f"pip reported success but no wheel in {dest}")
            return wheels[0]
        last = ((proc.stderr or "") + (proc.stdout or "")).strip()
        if "No matching distribution" in last or "Could not find a version" in last:
            raise MissingWheelError(
                f"no {PLATFORM} wheel for {pin} on Python {python_version}"
            )
        if attempt < MAX_ATTEMPTS:
            sleep(BACKOFF_SECONDS * attempt)
    raise DownloadError(
        f"pip download failed for {pin} on Python {python_version} "
        f"after {MAX_ATTEMPTS} attempts: {last[-300:]}"
    )


def run_version(pin: str, python_version: str, **kwargs: Any) -> dict[str, Any]:
    """Download and check one Python version; never raises for expected failures."""
    entry: dict[str, Any] = {"pin": pin, "python": python_version}
    with tempfile.TemporaryDirectory() as tmp:
        try:
            wheel = download_wheel(pin, python_version, Path(tmp), **kwargs)
            checker = (
                check_wheel if requirement_name(pin) == PACKAGE else check_generic_wheel
            )
            entry.update(checker(wheel, python_version))
        except (MissingWheelError, DownloadError) as exc:
            entry.update(ok=False, errors=[str(exc)])
        except (zipfile.BadZipFile, OSError) as exc:
            entry.update(
                ok=False,
                errors=[
                    f"cannot read wheel for {pin} on Python {python_version}: {exc}"
                ],
            )
    return entry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pin", help="highspy requirement (default: manifest pin)")
    parser.add_argument("--versions", nargs="+", default=list(DEFAULT_VERSIONS))
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    pin = args.pin or read_pin(args.manifest)
    others = [
        r for r in read_requirements(args.manifest) if requirement_name(r) != PACKAGE
    ]
    failed = False
    for version in args.versions:
        for req in [pin, *others]:
            entry = run_version(req, version)
            print(json.dumps(entry, sort_keys=True))
            if not entry["ok"]:
                failed = True
                print(
                    f"FAIL {req} (Python {version}): {'; '.join(entry['errors'])}",
                    file=sys.stderr,
                )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
