"""Release-consistency invariants for Sentry.

Pins three contracts:

1. ``pyproject.toml`` version == latest released version in CHANGELOG.md.
2. Latest git tag == latest released version in CHANGELOG.md.
3. Zero commits on the current branch past the latest release tag.

These guard against the failure mode where a CHANGELOG entry is added
without bumping ``pyproject.toml`` (or vice versa), or where commits land
on the release branch past the latest release tag without a corresponding
CHANGELOG release. Every number on every number is testable from disk +
git — no fabrication possible.

Note: Sentry's CHANGELOG headings are bracketed with the ``v`` prefix
(``## [v0.2.2]``); git tags are also ``v``-prefixed. The test handles
both forms.

Retraction-marker tags (e.g. the v1.0.0 tombstone left by the v0.2 close
retraction at commit ``df98a76``) have no matching CHANGELOG entry and
are excluded from "latest released tag" computation. See
:func:`_latest_git_tag` for the filter contract.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
CHANGELOG = REPO_ROOT / "CHANGELOG.md"


def _branch_tip_ref() -> str:
    """Resolve the branch-tip ref for the release-consistency commit-count check.

    Why this exists
    ---------------
    For ``pull_request`` events, ``actions/checkout`` checks out the
    synthetic merge commit (``refs/pull/<n>/merge``), NOT the branch tip.
    A naive ``git rev-list v1.0.0..HEAD --count`` would always report 1
    on every PR build because the merge commit itself is past the tag —
    even when zero real commits landed.

    For ``push`` events, HEAD is already the branch tip, so the same
    naive form works.

    This helper returns a ref that resolves to the actual branch tip in
    both cases:

      * ``pull_request`` → ``origin/<GITHUB_HEAD_REF>`` (the source branch)
      * ``push``         → ``origin/<GITHUB_REF_NAME>`` (the pushed branch)
      * local dev        → ``HEAD`` (works because the developer is on tip)

    The CI jobs have ``fetch-depth: 0`` so all ``origin/*`` refs are
    fetched. See ``.github/workflows/test.yml``.

    Returns "HEAD" if neither env var resolves (local-only dev).
    """
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request":
        head = os.environ.get("GITHUB_HEAD_REF", "")
        if head:
            return f"origin/{head}"
    ref_name = os.environ.get("GITHUB_REF_NAME", "")
    if ref_name and ref_name != "HEAD":
        return f"origin/{ref_name}"
    return "HEAD"


def _read_pyproject_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, flags=re.MULTILINE)
    assert match is not None, "pyproject.toml missing top-level 'version = ...' line"
    return match.group(1)


def _read_changelog_latest() -> str:
    """Latest released version: highest ``## [vX.Y.Z]`` heading in CHANGELOG.md.

    The ``[Unreleased]`` and ``Correction log`` sections are excluded because
    they have no version. Document order is irrelevant — we compare by SemVer
    tuple so a retroactive v1.0.0 appended below v0.2.2 is still recognised
    as latest.
    """
    text = CHANGELOG.read_text(encoding="utf-8")
    # Sentry uses ``## [vX.Y.Z]`` (with the v prefix). Capture the X.Y.Z only.
    matches = re.findall(
        r"^##\s+\[v(\d+\.\d+\.\d+)\]",
        text,
        flags=re.MULTILINE,
    )
    assert matches, "CHANGELOG.md has no `## [vX.Y.Z]` release entries"
    return max(matches, key=lambda v: tuple(int(part) for part in v.split(".")))


def _read_changelog_versions() -> set[str]:
    """All ``X.Y.Z`` versions that have a matching CHANGELOG release heading."""
    text = CHANGELOG.read_text(encoding="utf-8")
    return set(re.findall(r"^##\s+\[v(\d+\.\d+\.\d+)\]", text, flags=re.MULTILINE))


def _latest_git_tag() -> str:
    """Latest semver tag whose version has a matching CHANGELOG entry.

    Filters out retraction-marker tags: tags whose ``X.Y.Z`` does NOT
    appear as a ``## [vX.Y.Z]`` heading in CHANGELOG.md. The v0.2 close
    retraction left a tombstone tag at ``v1.0.0`` (commit ``df98a76``)
    with no corresponding CHANGELOG heading — it is not a release, it
    is a tombstone. Including it in the "latest tag" computation would
    falsely fail the invariant against the actual current latest
    release (v0.2.2).

    This makes the invariant answer the question it asks: "is the
    latest RELEASED tag consistent with the latest CHANGELOG entry?"
    — phantom tags without a CHANGELOG entry are excluded by
    construction.
    """
    out = subprocess.run(
        ["git", "tag", "--list", "v*"],  # noqa: S607  -- literal "git", not user input
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=True,
    )
    tags = [t.strip() for t in out.stdout.splitlines() if t.strip()]
    assert tags, "no v* git tags exist in repo"
    released = _read_changelog_versions()
    semver_pairs: list[tuple[tuple[int, int, int], str]] = []
    for tag in tags:
        match = re.match(r"^v?(\d+\.\d+\.\d+)", tag)
        if not match:
            continue
        ver = match.group(1)
        if ver not in released:
            # Retraction-marker tag (no matching CHANGELOG heading). Skip.
            continue
        semver_pairs.append(
            (tuple(int(part) for part in ver.split(".")), tag),
        )
    assert semver_pairs, f"no released git tags found (every tag is a retraction marker): {tags}"
    semver_pairs.sort(reverse=True)
    return semver_pairs[0][1]


def test_pyproject_version_matches_changelog_latest() -> None:
    """``pyproject.toml`` version must equal the latest released CHANGELOG version."""
    pyproject_v = _read_pyproject_version()
    changelog_v = _read_changelog_latest()
    assert pyproject_v == changelog_v, (
        f"pyproject.toml version={pyproject_v!r} != CHANGELOG latest=v{changelog_v!r}. Bump one to match the other — they must stay aligned."
    )


def test_latest_git_tag_matches_changelog_latest() -> None:
    """The latest released git tag must equal the latest CHANGELOG version."""
    tag = _latest_git_tag()
    changelog_v = _read_changelog_latest()
    expected_tag = f"v{changelog_v}"
    assert tag == expected_tag, (
        f"Latest git tag={tag!r} != CHANGELOG latest=v{changelog_v!r} "
        f"(expected tag {expected_tag!r}). "
        "Either tag the new release or roll back the CHANGELOG."
    )


_IS_PR_BUILD = os.environ.get("GITHUB_EVENT_NAME") == "pull_request"

skip_on_pr = pytest.mark.skipif(
    _IS_PR_BUILD,
    reason=("release-consistency invariant only holds on push-to-main; on PR builds the branch is ahead of the tag by construction"),
)


@skip_on_pr
def test_no_commits_since_latest_release_tag() -> None:
    """Zero commits on the current branch past the latest release tag.

    Skipped on PR builds: by construction a PR branch is ahead of the
    latest tag (that's what the PR delivers). The invariant only
    holds on push-to-main, after a release cut or fast-forward that
    aligns the branch tip with the tag. Mirrors
    :func:`test_release_provenance.test_latest_release_tag_is_ancestor_of_main`.
    """
    tag = _latest_git_tag()
    tip = _branch_tip_ref()
    out = subprocess.run(  # noqa: S603  -- tag from our own _latest_git_tag(), not user input
        ["git", "rev-list", f"{tag}..{tip}", "--count"],  # noqa: S607  -- literal "git"
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=True,
    )
    count = int(out.stdout.strip())
    assert count == 0, (
        f"{count} commit(s) on this branch past {tag} (tip ref={tip}) without a release tag. "
        "Either tag a new release (bump pyproject + add CHANGELOG entry) "
        "or revert the commits."
    )


class TestBranchTipRef:
    """Pin the :func:`_branch_tip_ref` contract.

    CI run :gh-run:`29427756245` failed ``test_no_commits_since_latest_release_tag``
    because PR builds check out a synthetic merge commit at HEAD, so
    ``v1.0.0..HEAD`` always equals 1 regardless of how clean the branch
    is. The helper routes the comparison to ``origin/<branch>`` in CI,
    which keeps both push and PR events honest.
    """

    def test_pull_request_event_uses_origin_head_ref(self, monkeypatch: object) -> None:
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")  # type: ignore[attr-defined]
        monkeypatch.setenv("GITHUB_HEAD_REF", "phase-3/writeup-integrity")  # type: ignore[attr-defined]
        monkeypatch.delenv("GITHUB_REF_NAME", raising=False)  # type: ignore[attr-defined]
        assert _branch_tip_ref() == "origin/phase-3/writeup-integrity"

    def test_push_event_uses_origin_ref_name(self, monkeypatch: object) -> None:
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")  # type: ignore[attr-defined]
        monkeypatch.setenv("GITHUB_REF_NAME", "main")  # type: ignore[attr-defined]
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)  # type: ignore[attr-defined]
        assert _branch_tip_ref() == "origin/main"

    def test_push_to_phase_branch(self, monkeypatch: object) -> None:
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")  # type: ignore[attr-defined]
        monkeypatch.setenv("GITHUB_REF_NAME", "phase-3/writeup-integrity")  # type: ignore[attr-defined]
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)  # type: ignore[attr-defined]
        assert _branch_tip_ref() == "origin/phase-3/writeup-integrity"

    def test_local_dev_falls_back_to_head(self, monkeypatch: object) -> None:
        monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)  # type: ignore[attr-defined]
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)  # type: ignore[attr-defined]
        monkeypatch.delenv("GITHUB_REF_NAME", raising=False)  # type: ignore[attr-defined]
        assert _branch_tip_ref() == "HEAD"

    def test_pr_beats_ref_name_when_both_set(self, monkeypatch: object) -> None:
        """If both env vars are present (shouldn't happen, but defended),
        the PR head_ref wins because the merge commit is the wrong tip.
        """
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")  # type: ignore[attr-defined]
        monkeypatch.setenv("GITHUB_HEAD_REF", "feature-branch")  # type: ignore[attr-defined]
        monkeypatch.setenv("GITHUB_REF_NAME", "refs/pull/6/merge")  # type: ignore[attr-defined]
        assert _branch_tip_ref() == "origin/feature-branch"
#
