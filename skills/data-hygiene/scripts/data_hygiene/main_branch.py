"""Work out whether the main branch has the work that's open. Only git's own records are read: nothing is downloaded."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .project import Project

REFS = "--format=%(objectname)%09%(refname)%09%(symref)%09%(HEAD)"


@dataclass(frozen=True)
class MainBranch:
    """How many commits the main branch lacks, or why nobody can say."""

    missing: int = 0
    here: str = ""  # the open branch, or nothing when an older commit is open
    main: str = ""
    unknown: str = ""


def compare(project: Project) -> MainBranch:
    """Compare what's committed. This is an extra, so a problem here never counts as a failure of the scan."""
    if not project.has_git:
        return MainBranch(unknown="this folder has no git history of its own")
    failed, problems = project.git_failed, list(project.git_problems)
    try:
        return _compare(project)
    finally:
        project.git_failed, project.git_problems[:] = failed, problems


def _compare(project: Project) -> MainBranch:
    # A branch name can hold signs that Python takes for the end of a line, so split on the real one only.
    listed = project.git("for-each-ref", REFS, "refs/heads", "refs/remotes/origin").split("\n")
    refs = [line.split("\t") for line in listed if line]
    commits = {name: commit for commit, name, points_to, _ in refs if not points_to}
    here = next((name for _, name, _, mark in refs if mark == "*"), "")
    current = project.git("rev-parse", "--verify", "HEAD").strip()
    if not current:
        return MainBranch(unknown="the open branch has no commits in this copy")
    # The branch that people get when they clone it, or the usual names when this copy doesn't say.
    cloned = [points_to for _, name, points_to, _ in refs if name == "refs/remotes/origin/HEAD"]
    usual = [f"refs/{place}/{name}" for name in ("main", "master") for place in ("remotes/origin", "heads")]
    main = next((name for name in [*cloned, *usual] if name in commits), "")
    if not main:
        only_one = list(commits) == [here]
        return MainBranch(unknown="" if only_one else "this copy doesn't say which branch is the main one")
    differ = _changed(project, commits[main], current)
    if not differ:
        return MainBranch()
    if project.git("rev-parse", "--is-shallow-repository").strip() == "true":
        return MainBranch(unknown="this copy has only the newest commits")
    # Commits joined into one on the main branch have other ids there, so look at the files they changed too.
    shared = project.git("merge-base", commits[main], current).strip()
    if shared and not differ & _changed(project, shared, current):
        return MainBranch()
    missing = project.git("rev-list", "--count", f"{commits[main]}..{current}", "--").strip()
    if not missing:
        return MainBranch(unknown="git couldn't compare the two")
    return MainBranch(int(missing), _short(here), _short(main))


def _changed(project: Project, before: str, after: str) -> set[str]:
    """The files that differ between two commits."""
    how = ("-r", "-z", "--name-only", "--no-renames")
    listed = project.git("diff-tree", *how, before, after, errors="surrogateescape")
    return set(listed.split("\0")) - {""}


def _short(name: str) -> str:
    return name.removeprefix("refs/heads/").removeprefix("refs/remotes/")
