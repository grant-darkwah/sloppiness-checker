"""Work out whether the main branch has the work that's open. Only git's own records are read: nothing is downloaded."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .project import Project

REFS = "--format=%(objectname)%09%(refname)%09%(symref)%09%(HEAD)"


class CannotCompareError(Exception):
    """Git stopped or gave up, which mustn't look like "there's no difference"."""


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
    except CannotCompareError:
        return MainBranch(unknown="git couldn't compare the two")
    finally:
        project.git_failed, project.git_problems[:] = failed, problems


def _compare(project: Project) -> MainBranch:
    # A branch name can hold signs that Python takes for the end of a line, so split on the real one only.
    listed = _ask(project, "for-each-ref", REFS, "refs/heads", "refs/remotes").split("\n")
    refs = [line.split("\t") for line in listed if line]
    commits = {name: commit for commit, name, points_to, _ in refs if not points_to}
    here = next((name for _, name, _, mark in refs if mark == "*"), "")
    current = project.git("rev-parse", "--verify", "HEAD").strip()
    if not current:
        return MainBranch(unknown="the open branch has no commits in this copy")
    main = _main(commits, {name: points_to for _, name, points_to, _ in refs if points_to})
    if not main:
        only_one = list(commits) == [here]
        return MainBranch(unknown="" if only_one else "this copy doesn't say which branch is the main one")
    differ = _changed(project, commits[main], current)
    if not differ:
        return MainBranch()
    if _ask(project, "rev-parse", "--is-shallow-repository").strip() == "true":
        return MainBranch(unknown="this copy has only the newest commits")
    # Commits joined into one on the main branch have other ids there, so look at the files they changed too. When the
    # main branch changed one of those files again later, nobody can tell, and the work is reported as missing.
    # Two branches that share nothing are an error to git. Then every difference counts.
    shared = project.git("merge-base", "--all", commits[main], current).split()
    if shared and not differ & set().union(*(_changed(project, commit, current) for commit in shared)):
        return MainBranch()
    missing = _ask(project, "rev-list", "--count", f"{commits[main]}..{current}", "--").strip()
    return MainBranch(int(missing), _short(here), _short(main))


def _main(commits: dict[str, str], pointers: dict[str, str]) -> str:
    """The branch that people get when they clone it, or one with a usual name when this copy doesn't say."""
    remotes = sorted({"/".join(name.split("/")[:3]) for name in commits if name.startswith("refs/remotes/")})
    remotes.sort(key=lambda name: name != "refs/remotes/origin")  # the usual one first
    names = []
    for remote in remotes:
        names += [pointers.get(f"{remote}/HEAD", ""), f"{remote}/main", f"{remote}/master"]
    return next((name for name in [*names, "refs/heads/main", "refs/heads/master"] if name in commits), "")


def _changed(project: Project, before: str, after: str) -> set[str]:
    """The files that differ between two commits."""
    how = ("-r", "-z", "--name-only", "--no-renames")
    listed = _ask(project, "diff-tree", *how, before, after, errors="surrogateescape")
    return set(listed.split("\0")) - {""}


def _ask(project: Project, *arguments: str, errors: str = "replace") -> str:
    project.git_failed = False
    answer = project.git(*arguments, errors=errors)
    if project.git_failed:
        raise CannotCompareError
    return answer


def _short(name: str) -> str:
    return name.removeprefix("refs/heads/").removeprefix("refs/remotes/")
