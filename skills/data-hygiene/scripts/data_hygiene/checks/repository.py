"""Checks on container images, automatic tests, committed files and git history."""

import re
from collections.abc import Iterator

from ..model import Finding
from ..project import Project
from .registry import by_file, check
from .workflows import runs_tests

CI_FILES = re.compile(
    r"^(?:\.github/workflows/.+\.ya?ml|\.gitlab-ci\.yml|azure-pipelines\.yml|Jenkinsfile|bitbucket-pipelines\.yml|\.circleci/.+)$"
)
# Accounts used inside common container images, not a person's own machine.
CONTAINER_USERS = {
    "jovyan",
    "spark",
    "airflow",
    "vscode",
    "app",
    "appuser",
    "user",
    "runner",
    "ubuntu",
    "dbt",
    "hadoop",
}
VAGUE = re.compile(
    r"(?i)^(?:wip|fix(?:es|ed)?|updates?|updated|changes?|minor|stuff|tests?|misc|cleanup|commit|save|done|final|initial|\.+)$"
)
CONVENTIONAL = re.compile(
    r"^(?:feat|fix|refactor|tests?|docs|build|chore|perf|style|ci|revert|merge)(?:\([^)]*\))?!?:\s"
)
MAX_FILE_BYTES = 5_000_000
RECENT_COMMITS = 50


@check("REP-11")
def loose_images(project: Project) -> Iterator[Finding]:
    for file in [*project.compose, *project.dockerfiles]:
        stages = set(re.findall(r"(?im)^FROM\s+\S+\s+AS\s+(\S+)", file.text))
        for number, line in enumerate(file.lines, 1):
            match = re.match(r"\s*image:\s*[\"']?([^\s\"'#]+)|(?i:FROM)\s+(?:--platform=\S+\s+)?([^\s]+)", line)
            image = next((group for group in match.groups() if group), "") if match else ""
            if not image or image in stages or image == "scratch" or "$" in image or "@sha256:" in image:
                continue
            name, _, tag = image.rpartition("/")[2].partition(":")
            if tag in ("", "latest"):
                yield Finding(
                    "REP-11",
                    file.path,
                    number,
                    f"The image '{name}' has no fixed version",
                    line.strip(),
                    "certain",
                )


@check("REP-14")
def tests_not_automated(project: Project) -> Iterator[Finding]:
    tests = [file.path for file in project.python if file.name.startswith("test_") or "tests/" in file.path]
    set_up = [path for path in project.paths if CI_FILES.match(path)]
    ours = {file.path for file in project.workflows}
    if tests and (not set_up or (ours.issuperset(set_up) and not runs_tests(project))):
        message = "Tests exist, but no workflow that runs them automatically was found in the project"
        if set_up:
            message = "Tests exist, but none of the project's workflows runs them"
        folder = next((path for path in tests if "tests/" in path), tests[0]).rpartition("/")[0]
        yield Finding("REP-14", folder or tests[0], 0, message, "", "certain")


@check("REP-15")
def machine_paths(project: Project) -> Iterator[Finding]:
    pattern = re.compile(r"(?:/home/|/Users/|[A-Z]:\\+Users\\+)([\w.-]+)")
    found = []
    for file in [*project.files, *project.cells]:
        if project.is_supplied(file.path):
            continue
        text = file.outputs if file.cell else file.text
        for match in pattern.finditer(text):
            if match[1].lower() not in CONTAINER_USERS:
                line = file.line_of(match.start()) if not file.cell else 0
                found.append(
                    Finding("REP-15", file.label, line, "A path from someone's own computer", match[0], "certain")
                )
    yield from by_file(found)


@check("GIT-01")
def commit_history(project: Project) -> Iterator[Finding]:
    if not project.has_git or not project.has_commits:
        return
    subjects = project.git("log", f"-{RECENT_COMMITS}", "--no-merges", "--format=%s").splitlines()
    vague = [subject for subject in subjects if VAGUE.match(subject.strip())]
    long = [subject for subject in subjects if len(subject) > 72]
    labelled = [subject for subject in subjects if CONVENTIONAL.match(subject)]
    repeated = {subject for subject in subjects if subjects.count(subject) > 1}
    if vague:
        yield Finding(
            "GIT-01",
            "git log",
            0,
            f"{len(vague)} commit messages say nothing about the change",
            vague[0],
            "certain",
        )
    if long:
        yield Finding(
            "GIT-01",
            "git log",
            0,
            f"{len(long)} commit messages are longer than 72 characters",
            long[0][:90],
            "certain",
        )
    if repeated:
        yield Finding(
            "GIT-01",
            "git log",
            0,
            f"{len(repeated)} commit messages are used more than once",
            min(repeated)[:90],
            "certain",
        )
    if len(subjects) > 4 and len(subjects) * 0.2 < len(labelled) < len(subjects) * 0.8:
        message = f"Only {len(labelled)} of {len(subjects)} commits use a label such as 'fix:'"
        yield Finding("GIT-01", "git log", 0, message, "", "certain")


@check("GIT-01")
def large_files(project: Project) -> Iterator[Finding]:
    if not project.has_git:
        return
    for path in sorted(path for path in project.tracked if not project.is_supplied(path)):
        full = project.root / path
        if full.is_file() and project.is_inside(path) and full.stat().st_size > MAX_FILE_BYTES:
            size = full.stat().st_size // 1_000_000
            yield Finding("GIT-01", path, 0, f"A {size} MB file is committed to git", "", "certain")
