"""Repository metadata must not claim support we do not have.

`hacs.json` previously declared Home Assistant 2024.1.0 while the code used APIs
introduced well after it, so an installation on that core would have crashed
immediately. These tests keep the declared floor honest and consistent.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

COMPONENT = Path("custom_components/alpha_ems_manager")

#: The lowest Home Assistant release this project claims to support.
MINIMUM_HA = "2025.6.0"


def read_json(path: Path) -> dict:
    """Return a parsed JSON document."""
    return json.loads(path.read_text(encoding="utf-8"))


#: The single authoritative version. Home Assistant's manifest is the only place
#: the integration version is declared; every other reference is checked against
#: it rather than repeating it.
VERSION: str = read_json(COMPONENT / "manifest.json")["version"]


def test_hacs_declares_the_supported_minimum() -> None:
    """HACS blocks installation below this version."""
    assert read_json(Path("hacs.json"))["homeassistant"] == MINIMUM_HA


def test_the_readme_documents_the_same_minimum() -> None:
    """A user reading the README gets the same answer HACS enforces."""
    readme = Path("README.md").read_text(encoding="utf-8")

    assert f"Minimum Home Assistant version: {MINIMUM_HA}" in readme
    # The old, wrong floor must not linger anywhere in the document.
    assert "2024.1.0" not in readme


def test_the_architecture_notes_document_the_same_minimum() -> None:
    """The architecture reference agrees too."""
    notes = Path("docs/ARCHITECTURE.md").read_text(encoding="utf-8")

    assert MINIMUM_HA in notes
    assert "2024.1.0" not in notes


def test_the_minimum_is_at_least_as_new_as_the_apis_used() -> None:
    """The floor is justified by what the code actually calls.

    ``entry.runtime_data`` and generic ``ConfigEntry`` typing arrived in 2024.6
    and coordinator ``config_entry`` support in 2024.8, and the admin services use
    ``supports_response`` on ``async_register_admin_service`` (2025.6), so
    anything below 2025.6 would be optimistic at best.
    """
    sources = "\n".join(
        path.read_text(encoding="utf-8") for path in COMPONENT.glob("*.py")
    )
    assert "runtime_data" in sources
    assert "config_entry=entry" in sources

    major, minor, _patch = MINIMUM_HA.split(".")
    assert (int(major), int(minor)) >= (2025, 6)
    assert "supports_response=" in (COMPONENT / "services.py").read_text(
        encoding="utf-8"
    )


def highspy_pins(lines: list[str]) -> list[str]:
    """Return the highspy requirement lines from a list of requirement strings."""
    return [line.strip() for line in lines if line.strip().startswith("highspy")]


def assert_requirements_are_exact_pins(requirements: list[str]) -> None:
    """Every manifest requirement is an exact ``==`` pin, and highspy is present."""
    for requirement in requirements:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[A-Za-z0-9_.!+\-]+", requirement), (
            f"{requirement!r} is not an exact == pin"
        )
    assert highspy_pins(requirements), "highspy must be a manifest requirement"


def test_a_requirement_without_an_exact_pin_is_rejected() -> None:
    """The pin check itself fails on loose specifiers."""
    for loose in ("highspy", "highspy>=1.16.1", "highspy~=1.16"):
        with pytest.raises(AssertionError):
            assert_requirements_are_exact_pins([loose])


def test_the_highspy_pin_is_identical_everywhere() -> None:
    """Production, test tooling and the twin must solve with the same HiGHS."""
    manifest = read_json(COMPONENT / "manifest.json")
    sources = {
        "manifest.json": manifest["requirements"],
        "requirements-test.txt": Path("requirements-test.txt")
        .read_text(encoding="utf-8")
        .splitlines(),
        "experiments/twin/requirements.txt": Path("experiments/twin/requirements.txt")
        .read_text(encoding="utf-8")
        .splitlines(),
    }
    pins = {name: highspy_pins(lines) for name, lines in sources.items()}
    assert all(len(found) == 1 for found in pins.values()), pins
    assert len({found[0] for found in pins.values()}) == 1, pins


def test_the_manifest_is_internally_consistent() -> None:
    """Required keys are present and correctly ordered for hassfest."""
    manifest = read_json(COMPONENT / "manifest.json")

    required = {"domain", "name", "codeowners", "documentation", "iot_class"}
    assert required <= set(manifest)
    assert manifest["domain"] == "alpha_ems_manager"
    assert_requirements_are_exact_pins(manifest["requirements"])

    after_first_two = [key for key in manifest if key not in ("domain", "name")]
    assert after_first_two == sorted(after_first_two)


@pytest.mark.parametrize("language", ["en", "nl"])
def test_the_translation_files_parse(language: str) -> None:
    """Both bundles are valid JSON with the expected top-level sections."""
    payload = read_json(COMPONENT / "translations" / f"{language}.json")

    assert {"config", "options", "selector", "exceptions"} <= set(payload)


def test_the_changelog_preserves_the_historical_release() -> None:
    """The 0.1.0 entry is history and must not be rewritten or dropped."""
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")

    assert "## [0.1.0] - 2026-06-14" in changelog
    # Its original wording, describing the architecture that actually shipped.
    assert "1-minute interval" in changelog
    assert "Binary sensor: reserve satisfied." in changelog


def test_the_changelog_documents_the_current_release() -> None:
    """The version in the manifest has a matching changelog section."""
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")

    assert "## [Unreleased]" in changelog
    assert f"## [{VERSION}]" in changelog


def test_no_stable_release_is_claimed_anywhere() -> None:
    """The guard that matters most: this must not read as a stable 1.0.0.

    Learning and forecast behaviour has not been validated across enough real
    days. A stable section in the changelog, or a stable manifest version, would
    be a promise the project cannot currently keep.
    """
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")

    assert "## [1.0.0]" not in changelog
    assert "## [0.2.0]" not in changelog
    assert VERSION != "1.0.0"
    assert "-beta." in VERSION


def test_the_manifest_version_is_valid_semver_prerelease() -> None:
    """HACS and Home Assistant both parse this string; a typo breaks install."""
    match = re.fullmatch(
        r"(\d+)\.(\d+)\.(\d+)-(?:alpha|beta|rc)\.(\d+)(?:\.\d+)?", VERSION
    )

    assert match is not None, f"{VERSION!r} is not a SemVer pre-release"


def test_the_readme_states_the_current_version_and_beta_status() -> None:
    """A user landing on the repository must not mistake this for stable."""
    readme = Path("README.md").read_text(encoding="utf-8")

    assert VERSION in readme
    assert "public beta" in readme.lower()


def test_no_hacs_default_inclusion_is_claimed() -> None:
    """The project is not in the HACS default repository, and must not imply it.

    Claiming default inclusion would be false, and would send users looking for
    an entry in HACS that does not exist.
    """
    readme = Path("README.md").read_text(encoding="utf-8")

    assert "not in the HACS default repository" in readme
    assert "custom repositor" in readme.lower()


def test_the_private_development_notes_are_not_part_of_the_repository() -> None:
    """Local assistant/editor instruction files must never be committed.

    The public developer reference is ``docs/ARCHITECTURE.md``. Anything named
    below is a personal working aid, is listed in ``.gitignore``, and would leak
    local workflow into the published repository.
    """
    tracked = set(
        subprocess.run(
            ["git", "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    )

    for private in (
        "CLAUDE.md",
        "CLAUDE.local.md",
        "GEMINI.md",
        "AGENTS.md",
        ".cursorrules",
        "NOTES.md",
    ):
        assert private not in tracked, f"{private} must not be tracked"

    # Checked on disk rather than in the index, so this passes in a working tree
    # where the file is staged, committed or merely present.
    assert Path("docs/ARCHITECTURE.md").is_file()


#: Markers that would credit a tool rather than the author. Checked as
#: lower-case substrings against every tracked text file, because the risk is a
#: generated trailer or a stray "assisted by" line slipping into a commit
#: message template, a changelog entry or a docstring -- not deliberate prose.
_ATTRIBUTION_MARKERS = (
    "co-authored-by: claude",
    "co-authored-by: chatgpt",
    "co-authored-by: openai",
    "co-authored-by: gemini",
    "co-authored-by: copilot",
    "generated with claude",
    "generated by claude",
    "generated with chatgpt",
    "generated by chatgpt",
    "generated with ai",
    "generated by ai",
    "ai-generated",
    "ai generated",
    "ai-assisted",
    "ai assisted",
    "written by claude",
    "claude.ai/code",
    "anthropic",
    "openai",
)

#: Extensions worth scanning. Binary assets cannot carry a trailer.
_TEXT_SUFFIXES = {
    "",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}


def _tracked_files() -> list[Path]:
    """Return every file git is tracking, as paths."""
    output = subprocess.run(
        ["git", "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [Path(name) for name in output.split("\0") if name]


def test_no_tracked_file_credits_an_assistant_instead_of_the_author() -> None:
    """Bennie is the sole author, and the repository must say only that.

    The failure this guards against is mechanical rather than dishonest: a
    commit-message trailer, a release-note footer or a scaffolded docstring
    carrying a tool's name into a published repository. Scanning every tracked
    text file catches it wherever it lands.
    """
    # This file is the one legitimate place the markers appear: it has to name
    # them to search for them. Excluded by path rather than by obfuscating the
    # list, which would make the list itself unreadable.
    self_path = Path(__file__).resolve()
    offenders: list[str] = []
    for path in _tracked_files():
        if path.suffix.lower() not in _TEXT_SUFFIXES or not path.is_file():
            continue
        if path.resolve() == self_path:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        offenders.extend(
            f"{path}: {marker}" for marker in _ATTRIBUTION_MARKERS if marker in text
        )
    assert offenders == [], offenders


#: First-parent commits on the program branch that already carry an assistant
#: credit. They are existing public history that may not be rewritten; the
#: project owner's delegate decided to tolerate exactly these and nothing new.
#: Every other hit stays red.
LEGACY_ATTRIBUTION_SHAS: frozenset[str] = frozenset(
    {
        "0d2eec9ddf2c7b354e777e62a9b3467e6e87eb3a",
        "478da5af2eb863673da8fd75762d261241a067a5",
        "73d67482ba67feaf7c4cb7a93b7432925624e782",
        "5685af6052bfdfbd2209fab57db52ce85933e914",
        "171c91179507de3496ce1cad576925ac120f31a1",
        "52ac66793e459d45f47bde84862da37552fe2b71",
        "d51bce0deaea2f6d8cb0a1fa9fa6ce414a10e205",
        "5fb092fd8e6996919127dd86163aff6301df9840",
        "f47bb53006f05543d43d9fecfdab3bdf7a5c8b3b",
        "3c516d36c98fdb10c6ad92b9723e93c875445f34",
        "24da321d6c47e8ea03be33e4a454991fe260bd33",
        "13be979fe9652e5a918cd04efc97dfea86da89b8",
        "9f6b3fe0fa03195b9cb9124e5a2aa4908529acd3",
        "6e586eb561ffb0240a61558e464dddbe43caa0f9",
        "73ff51b64772d0061704c6af21b41958ba3a6082",
        "2119541e979cb1957919695f35f3f6e3cef88ba5",
        "9a9d9bad8c61c8237a1c4157cbe98e82d54ad2a3",
        "d82588e343a93717f7d9f363a2be1de5ba218d5b",
        "32cf0b1d82efb9c2e9a9f0f94929881b3060539d",
        "0e3dae1a84e3eea34e7b6ffd74bcf1967d80ceb4",
        "55c2d8c4016ddf382934577c7dd67ffcbed0ea45",
        # beta.59 release squash merge (#491): trailers copied from squashed
        # program-branch commits; published history, cannot be rewritten
        "3eab7b5fbb403093e0aab456aac3097660b241ae",
    }
)


def test_no_commit_message_credits_an_assistant_instead_of_the_author() -> None:
    """**The gap the tracked-file scan above could not see.**

    That test reads file *contents*. A ``Co-Authored-By`` trailer lives in the
    commit object, which no tracked file contains -- so a trailer could land in
    every commit of a release and the suite would stay green. It did: the first
    beta.39 commit carried one, and nothing failed.

    Scanned over the **whole published line** -- every commit reachable from the
    current branch or from any tag -- rather than the last few commits, because
    "we cleaned the ones we remembered" is how the next one gets missed. Author
    and committer identity are checked as well: the credit can be in the header as
    easily as in the body.

    ``--all`` is deliberately *not* used. This repository keeps local
    ``refs/backup/*``, ``refs/original/*`` and ``backup/pre-rewrite-*`` refs from
    an earlier history cleanup, whose entire purpose is to preserve the state
    before that cleanup. Six of those commits carry trailers; none is reachable
    from a tag or from ``main``, and none was ever pushed. Failing on them would
    only make the guard something a maintainer has to argue with, and the pressure
    would be to loosen the markers rather than to keep the published history
    clean.

    Only release tags (``v*``) are walked, not every tag. ``archive/*`` tags hold
    retired experiment histories that are not part of the published line (the
    cleanup after beta.115 archived 15 branches that way, and more will follow);
    their old trailers must not fail every PR.
    """
    log = subprocess.run(
        _attribution_log_command(),
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert _commit_log_offenders(log, LEGACY_ATTRIBUTION_SHAS) == []


def _attribution_log_command() -> list[str]:
    """The ``git log`` command the attribution guard runs."""
    return [
        "git",
        "log",
        "--first-parent",
        "HEAD",
        "--tags=v*",
        "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e",
    ]


def _commit_log_offenders(log: str, allowlist: frozenset[str]) -> list[str]:
    """Return the attribution hits in a ``git log`` record stream.

    Commits whose full 40-character sha is in ``allowlist`` are skipped; every
    other hit is reported, with the matcher unchanged.
    """
    offenders: list[str] = []
    for record in log.split("\x1e"):
        if not record.strip():
            continue
        sha, author, author_email, committer, committer_email, body = (
            record.strip().split("\x1f", 5)
        )
        if sha in allowlist:
            continue
        haystack = " ".join(
            (author, author_email, committer, committer_email, body)
        ).lower()
        offenders.extend(
            f"{sha[:12]}: {marker}"
            for marker in _ATTRIBUTION_MARKERS
            if marker in haystack
        )
        # Any co-author trailer at all, whoever it names: this is a single-author
        # project, and a trailer here is a tool's footer rather than a person.
        if "co-authored-by:" in body.lower():
            offenders.append(f"{sha[:12]}: co-authored-by trailer")
    return offenders


def _record(sha: str, body: str) -> str:
    """Build one synthetic ``git log`` record in the format the test reads."""
    fields = (sha, "Dev", "dev@example.com", "Dev", "dev@example.com", body)
    return "\x1f".join(fields) + "\x1e"


_SYNTHETIC_SHA = "a" * 40
_OTHER_SHA = "b" * 40


def test_a_new_assistant_trailer_is_rejected() -> None:
    log = _record(_SYNTHETIC_SHA, "feat: x\n\nCo-Authored-By: Claude <c@example.com>")
    assert _commit_log_offenders(log, frozenset())


def test_an_anthropic_mention_is_rejected() -> None:
    log = _record(_SYNTHETIC_SHA, "feat: x\n\nmade with anthropic tooling")
    assert _commit_log_offenders(log, frozenset())


def test_a_clean_message_is_accepted() -> None:
    assert _commit_log_offenders(_record(_SYNTHETIC_SHA, "feat: x"), frozenset()) == []


def test_an_allowlisted_sha_is_tolerated_but_the_same_message_elsewhere_is_not() -> (
    None
):
    body = "feat: x\n\nCo-Authored-By: Claude <c@example.com>"
    allowlist = frozenset({_SYNTHETIC_SHA})

    assert _commit_log_offenders(_record(_SYNTHETIC_SHA, body), allowlist) == []
    assert _commit_log_offenders(_record(_OTHER_SHA, body), allowlist)


def test_the_allowlist_holds_only_full_shas() -> None:
    assert all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in LEGACY_ATTRIBUTION_SHAS)


def test_the_declared_author_is_the_maintainer() -> None:
    """The manifest names a human code owner and nothing else."""
    manifest = read_json(COMPONENT / "manifest.json")

    assert manifest["codeowners"] == ["@Bennie-JC"]
    assert all(owner.startswith("@") for owner in manifest["codeowners"])


def _current_release_section() -> str:
    """Return the changelog text of the section for the manifest version."""
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")
    start = changelog.index(f"## [{VERSION}]")
    end = changelog.find("\n## [", start + 1)
    return changelog[start : end if end != -1 else len(changelog)]


def test_the_docs_pin_the_manifest_version_and_its_release_notes_exist() -> None:
    """The ems-ng docs name the manifest version and its notes file exists."""
    notes_name = f"RELEASE_NOTES_{VERSION}.md"

    for name in ("README.md", "INSTALLATION.md"):
        text = Path("docs/ems-ng", name).read_text(encoding="utf-8")
        assert f"`{VERSION}`" in text, f"docs/ems-ng/{name} does not pin {VERSION}"
        assert notes_name in text, f"docs/ems-ng/{name} does not link {notes_name}"
    assert Path("docs/ems-ng", notes_name).is_file()


_CLASS_TAGS = ("[off by default]", "[shadow]", "[P0 fix]")
_CLASSIFIED_TOPIC = re.compile(r"dwell_run_shift|optimi[sz]er|execution|battery", re.I)


def test_each_battery_optimizer_execution_changelog_line_has_one_tag() -> None:
    """Each such line of the current release says its mode, exactly once."""
    offenders = [
        line
        for line in _current_release_section().splitlines()
        if line.startswith("- ")
        and _CLASSIFIED_TOPIC.search(line)
        and sum(line.count(tag) for tag in _CLASS_TAGS) != 1
    ]

    assert not offenders, offenders


def test_archive_tags_are_ignored_but_release_tags_and_head_are_scanned(
    tmp_path: Path,
) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "tag.gpgsign=false",
                *args,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    trailer = "\n\nCo-Authored-By: Claude <c@example.com>"
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "chore: clean main")
    git("tag", "v1.0.0")

    # Trailer commit reachable only from an archive/* tag: not reported.
    git("checkout", "-q", "-b", "side")
    git("commit", "-q", "--allow-empty", "-m", "feat: archived" + trailer)
    git("tag", "archive/x-20261229")
    git("checkout", "-q", "main")
    git("branch", "-q", "-D", "side")

    command = _attribution_log_command()
    assert "--tags=v*" in command
    assert _commit_log_offenders(git(*command[1:]), frozenset()) == []

    # Trailer commit reachable from a v* tag: still reported.
    git("checkout", "-q", "-b", "rel")
    git("commit", "-q", "--allow-empty", "-m", "feat: released" + trailer)
    git("tag", "v1.0.1")
    git("checkout", "-q", "main")
    git("branch", "-q", "-D", "rel")
    assert _commit_log_offenders(git(*command[1:]), frozenset())

    # Trailer commit on HEAD: still reported.
    git("tag", "-d", "v1.0.1")
    assert _commit_log_offenders(git(*command[1:]), frozenset()) == []
    git("commit", "-q", "--allow-empty", "-m", "feat: head" + trailer)
    assert _commit_log_offenders(git(*command[1:]), frozenset())
