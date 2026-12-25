"""Unit tests for scripts/aarch64_wheel_check.py (no network, synthetic wheels)."""

from __future__ import annotations

import importlib.util
import json
import struct
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "aarch64_wheel_check",
    Path(__file__).resolve().parent.parent / "scripts" / "aarch64_wheel_check.py",
)
chk = importlib.util.module_from_spec(_SPEC)
sys.modules["aarch64_wheel_check"] = chk
_SPEC.loader.exec_module(chk)

MUSL = "libc.musl-aarch64.so.1"


def make_elf(needed: list[str], machine: int = 183) -> bytes:
    """Build a minimal ELF64 LE file with PT_LOAD + PT_DYNAMIC and DT_NEEDED."""
    strtab = b"\0"
    offsets = []
    for name in needed:
        offsets.append(len(strtab))
        strtab += name.encode() + b"\0"
    dyn = b"".join(struct.pack("<qQ", 1, o) for o in offsets)
    hdr_size = 64 + 2 * 56
    str_off = hdr_size
    dyn_off = str_off + len(strtab)
    dyn += struct.pack("<qQ", 5, 0x1000 + str_off) + struct.pack("<qQ", 0, 0)
    total = dyn_off + len(dyn)
    ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8)
    ehdr = ident + struct.pack(
        "<HHIQQQIHHHHHH", 3, machine, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0
    )
    load = struct.pack("<IIQQQQQQ", 1, 5, 0, 0x1000, 0x1000, total, total, 0x1000)
    dynh = struct.pack(
        "<IIQQQQQQ",
        2,
        6,
        dyn_off,
        0x1000 + dyn_off,
        0x1000 + dyn_off,
        len(dyn),
        len(dyn),
        8,
    )
    return ehdr + load + dynh + strtab + dyn


def make_wheel(
    tmp_path: Path,
    members: dict[str, bytes],
    tag: str = "cp314-cp314-musllinux_1_2_aarch64",
) -> Path:
    path = tmp_path / "highspy-1.16.1.whl"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "highspy-1.16.1.dist-info/WHEEL", f"Wheel-Version: 1.0\nTag: {tag}\n"
        )
        for name, data in members.items():
            zf.writestr(name, data)
    return path


MAIN = "highspy/_core.cpython-314-aarch64-linux-musl.so"


def good_members() -> dict[str, bytes]:
    return {
        MAIN: make_elf([MUSL, "libstdc++-abc.so.6", "libz.so.1"]),
        "highspy.libs/libstdc++-abc.so.6": make_elf([MUSL]),
    }


def test_elf_parser_roundtrip() -> None:
    data = make_elf(["a.so", "b.so"])
    assert chk.elf_machine(data) == 183
    assert chk.elf_needed(data) == ["a.so", "b.so"]


def test_elf_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="not an ELF"):
        chk.elf_machine(b"nope")
    with pytest.raises(ValueError, match="ELF64"):
        chk.elf_needed(b"\x7fELF" + bytes(100))


def test_good_wheel_accepts_allowlisted_libz(tmp_path: Path) -> None:
    res = chk.check_wheel(make_wheel(tmp_path, good_members()), "3.14")
    assert res["errors"] == []
    assert res["ok"] is True


def test_rejects_wrong_machine(tmp_path: Path) -> None:
    members = good_members()
    members[MAIN] = make_elf([MUSL, "libstdc++-abc.so.6"], machine=62)
    res = chk.check_wheel(make_wheel(tmp_path, members), "3.14")
    assert not res["ok"]
    assert any("e_machine 62" in e for e in res["errors"])


def test_rejects_glibc_needed(tmp_path: Path) -> None:
    members = good_members()
    members[MAIN] = make_elf([MUSL, "libc.so.6"])
    res = chk.check_wheel(make_wheel(tmp_path, members), "3.14")
    assert any("libc.so.6" in e for e in res["errors"])


def test_rejects_missing_musl(tmp_path: Path) -> None:
    members = good_members()
    members[MAIN] = make_elf(["libz.so.1"])
    res = chk.check_wheel(make_wheel(tmp_path, members), "3.14")
    assert any("lacks libc.musl" in e for e in res["errors"])


def test_rejects_wrong_wheel_tag(tmp_path: Path) -> None:
    wheel = make_wheel(
        tmp_path, good_members(), tag="cp314-cp314-manylinux2014_aarch64"
    )
    res = chk.check_wheel(wheel, "3.14")
    assert any("WHEEL tag" in e for e in res["errors"])
    # tag for another Python version is wrong as well
    assert not chk.check_wheel(make_wheel(tmp_path, good_members()), "3.13")["ok"]


def test_rejects_unexpected_unbundled_library(tmp_path: Path) -> None:
    members = good_members()
    members[MAIN] = make_elf([MUSL, "libfoo.so.2"])
    res = chk.check_wheel(make_wheel(tmp_path, members), "3.14")
    assert any("unexpected unbundled library libfoo.so.2" in e for e in res["errors"])


def test_no_main_module_fails(tmp_path: Path) -> None:
    res = chk.check_wheel(
        make_wheel(tmp_path, {"highspy.libs/libx.so": make_elf([MUSL])}), "3.14"
    )
    assert any("no main extension module" in e for e in res["errors"])


def test_multi_so_roles(tmp_path: Path) -> None:
    """Main module: machine + musl check; bundled libs: NEEDED check (and machine)."""
    # bundled lib without musl is fine (only main needs it)
    members = good_members()
    members["highspy.libs/libstdc++-abc.so.6"] = make_elf([])
    assert chk.check_wheel(make_wheel(tmp_path, members), "3.14")["ok"]
    # bundled lib with an unexpected NEEDED fails on the lib, not the main module
    members["highspy.libs/libstdc++-abc.so.6"] = make_elf([MUSL, "libbar.so.1"])
    res = chk.check_wheel(make_wheel(tmp_path, members), "3.14")
    assert [e.split(":")[0] for e in res["errors"]] == [
        "highspy.libs/libstdc++-abc.so.6"
    ]
    # bundled lib with the wrong machine fails
    members["highspy.libs/libstdc++-abc.so.6"] = make_elf([MUSL], machine=40)
    assert any(
        "e_machine 40" in e
        for e in chk.check_wheel(make_wheel(tmp_path, members), "3.14")["errors"]
    )
    # a lib outside the main module slot does not need musl nor count as main module
    res = chk.check_wheel(make_wheel(tmp_path, good_members()), "3.14")
    assert res["main_modules"] == [MAIN]
    assert res["bundled_libs"] == ["highspy.libs/libstdc++-abc.so.6"]


def test_pin_read_from_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"requirements": ["other==1", "highspy==9.9.9"]}))
    assert chk.read_pin(manifest) == "highspy==9.9.9"
    manifest.write_text(json.dumps({"requirements": ["other==1"]}))
    with pytest.raises(ValueError, match="no highspy"):
        chk.read_pin(manifest)
    assert chk.read_pin() == json.loads(chk.MANIFEST.read_text())["requirements"][0]


def test_main_uses_manifest_pin(tmp_path: Path, monkeypatch, capsys) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"requirements": ["highspy==9.9.9"]}))
    seen = []

    def fake_run(pin, version, **_kw):
        seen.append((pin, version))
        return {"ok": True, "errors": [], "pin": pin, "python": version}

    monkeypatch.setattr(chk, "run_version", fake_run)
    assert chk.main(["--manifest", str(manifest)]) == 0
    assert seen == [
        ("highspy==9.9.9", "3.13"),
        ("numpy", "3.13"),
        ("highspy==9.9.9", "3.14"),
        ("numpy", "3.14"),
    ]
    assert len(capsys.readouterr().out.strip().splitlines()) == 4


def test_main_exit_1_names_pin_and_version(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        chk,
        "download_wheel",
        lambda *a, **k: (_ for _ in ()).throw(
            chk.MissingWheelError(
                "no musllinux_1_2_aarch64 wheel for highspy==1.11.0 on Python 3.14"
            )
        ),
    )
    assert chk.main(["--pin", "highspy==1.11.0", "--versions", "3.14"]) == 1
    err = capsys.readouterr().err
    assert "highspy==1.11.0" in err and "3.14" in err


def _proc(code: int, err: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout="", stderr=err)


def test_download_retries_network_errors_at_most_three_times(tmp_path: Path) -> None:
    calls, sleeps = [], []

    def runner(cmd, **_kw):
        calls.append(cmd)
        return _proc(1, "Connection reset by peer")

    with pytest.raises(chk.DownloadError):
        chk.download_wheel(
            "highspy==1.16.1", "3.14", tmp_path, runner=runner, sleep=sleeps.append
        )
    assert len(calls) == 3
    assert len(sleeps) == 2
    assert "musllinux_1_2_aarch64" in calls[0] and "cp314" in calls[0]


def test_download_recovers_after_transient_error(tmp_path: Path) -> None:
    calls = []

    def runner(cmd, **_kw):
        calls.append(1)
        if len(calls) < 2:
            return _proc(1, "timed out")
        (tmp_path / "x-1-cp314-cp314-musllinux_1_2_aarch64.whl").write_bytes(b"")
        return _proc(0)

    wheel = chk.download_wheel(
        "highspy==1.16.1", "3.14", tmp_path, runner=runner, sleep=lambda _s: None
    )
    assert wheel.suffix == ".whl" and len(calls) == 2


def test_download_missing_wheel_is_not_retried(tmp_path: Path) -> None:
    calls = []

    def runner(cmd, **_kw):
        calls.append(1)
        return _proc(1, "ERROR: No matching distribution found for highspy==1.11.0")

    with pytest.raises(chk.MissingWheelError, match=r"highspy==1\.11\.0.*3\.14"):
        chk.download_wheel(
            "highspy==1.11.0", "3.14", tmp_path, runner=runner, sleep=lambda _s: None
        )
    assert len(calls) == 1


def test_run_version_end_to_end_with_mocked_pip(tmp_path: Path, monkeypatch) -> None:
    wheel = make_wheel(tmp_path, good_members())
    monkeypatch.setattr(chk, "download_wheel", lambda *a, **k: wheel)
    entry = chk.run_version("highspy==1.16.1", "3.14")
    assert entry["ok"] is True and entry["pin"] == "highspy==1.16.1"


def test_script_has_no_scanner_prefix() -> None:
    text = Path(chk.__file__).read_text()
    assert "ghs" + "_" not in text
    assert subprocess is not None


def make_plain_wheel(tmp_path: Path, tag: str, members: dict[str, bytes]) -> Path:
    path = tmp_path / "pkg-1.0.whl"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("pkg-1.0.dist-info/WHEEL", f"Wheel-Version: 1.0\nTag: {tag}\n")
        for name, data in members.items():
            zf.writestr(name, data)
    return path


NUMPY_TAG = "cp314-cp314-musllinux_1_2_aarch64"
NUMPY_SO = "numpy/_core/_multiarray_umath.cpython-314-aarch64-linux-musl.so"


def test_requirements_cover_highspy_numpy_and_every_manifest_entry(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"requirements": ["scipy>=1.0", "highspy==1.2.3"]}))
    assert chk.read_requirements(manifest) == ["highspy==1.2.3", "scipy>=1.0", "numpy"]
    manifest.write_text(json.dumps({"requirements": ["NumPy==2.5.5", "highspy==1"]}))
    assert chk.read_requirements(manifest) == ["highspy==1", "NumPy==2.5.5"]
    real = chk.read_requirements()
    assert real[0] == chk.read_pin()
    assert "numpy" in {chk.requirement_name(r) for r in real}


def test_generic_wheel_good_and_pure_python(tmp_path: Path) -> None:
    good = make_plain_wheel(
        tmp_path, NUMPY_TAG, {NUMPY_SO: make_elf([MUSL, "libopenblas.so.0"])}
    )
    assert chk.check_generic_wheel(good, "3.14")["ok"] is True
    pure = make_plain_wheel(tmp_path, "py3-none-any", {"pkg/__init__.py": b""})
    assert chk.check_generic_wheel(pure, "3.14")["ok"] is True


def test_generic_wheel_rejects_wrong_arch_glibc_and_tag(tmp_path: Path) -> None:
    wrong_arch = make_plain_wheel(tmp_path, NUMPY_TAG, {NUMPY_SO: make_elf([MUSL], 62)})
    errs = chk.check_generic_wheel(wrong_arch, "3.14")["errors"]
    assert "e_machine" in "; ".join(errs)
    glibc = make_plain_wheel(tmp_path, NUMPY_TAG, {NUMPY_SO: make_elf(["libc.so.6"])})
    assert "glibc" in "; ".join(chk.check_generic_wheel(glibc, "3.14")["errors"])
    manylinux = make_plain_wheel(
        tmp_path, "cp314-cp314-manylinux_2_17_aarch64", {NUMPY_SO: make_elf([MUSL])}
    )
    assert not chk.check_generic_wheel(manylinux, "3.14")["ok"]
    other_py = make_plain_wheel(tmp_path, NUMPY_TAG, {NUMPY_SO: make_elf([MUSL])})
    assert not chk.check_generic_wheel(other_py, "3.13")["ok"]


def test_run_version_uses_generic_check_for_numpy(tmp_path: Path, monkeypatch) -> None:
    wheel = make_plain_wheel(tmp_path, NUMPY_TAG, {NUMPY_SO: make_elf([MUSL])})
    monkeypatch.setattr(chk, "download_wheel", lambda *a, **k: wheel)
    assert chk.run_version("numpy", "3.14")["ok"] is True
    # highspy keeps the strict check: this wheel has no highspy main module.
    assert chk.run_version("highspy==1.16.1", "3.14")["ok"] is False


def test_main_fails_hard_when_numpy_has_no_aarch64_wheel(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"requirements": ["highspy==1.16.1"]}))
    good = make_wheel(tmp_path, good_members())

    def fake_download(pin, version, dest, **_kw):
        if chk.requirement_name(pin) == "numpy":
            raise chk.MissingWheelError(f"no wheel for {pin} on Python {version}")
        return good

    monkeypatch.setattr(chk, "download_wheel", fake_download)
    assert chk.main(["--manifest", str(manifest), "--versions", "3.14"]) == 1
    err = capsys.readouterr().err
    assert "FAIL numpy" in err and "3.14" in err
