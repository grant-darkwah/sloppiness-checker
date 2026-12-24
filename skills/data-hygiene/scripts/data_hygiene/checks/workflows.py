"""Checks on GitHub Actions workflows. Most follow GitHub's own security guide."""

import re
from collections.abc import Iterator

from ..model import RISKS, Finding
from ..project import Project, SourceFile
from ..wording import some
from ..yamltext import Mapping, entries, read_yaml, section
from .registry import by_file, check

USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?(?P<name>[^\s'\"#@]+)(?:@(?P<version>[^\s'\"#]+))?")
EXACT = re.compile(r"[0-9a-f]{40}|sha256:[0-9a-f]{64}")
MOVING = re.compile(r"(?i)^(?:main|master|head|dev|develop|latest|trunk)$")
LOCKFILE = ".github/workflows/actions.lock"  # GitHub's own list of exact versions, which replaces fixing each one
# Text that somebody outside the project can choose, such as the title of an issue or the name of a branch.
FROM_OUTSIDE = re.compile(
    r"\$\{\{[^}]{0,200}?\b(github\.head_ref|github\.event\.(?:"
    r"(?:issue|discussion|pull_request)\.(?:title|body)|(?:comment|review|review_comment)\.body"
    r"|pull_request\.head\.(?:ref|label|repo\.default_branch)|workflow_run\.(?:head_branch|display_title)"
    r"|head_commit\.(?:message|author\.\w+)|commits\S{0,40}?\.(?:message|author\.\w+)|pages\S{0,40}?\.page_name))"
)
THEIR_CODE = re.compile(r"github\.event\.pull_request\.head|github\.head_ref|refs/pull/|github\.event\.workflow_run\.head_")
TESTS = re.compile(
    r"(?i)\b(?:py\.?test|unittest|tox|nox|dbt\s+(?:\S{1,80}\s+){0,8}?(?:build|test)|great_expectations|gx|soda|ruff|flake8|pylint|mypy"
    r"|sqlfluff|tflint|terraform\s+validate|\w*(?:tests?|checks?|lint|verify|validate|ci))\b"
)
# Commands that run tests, and those that hide what they run, which get the benefit of the doubt.
RUNS_TESTS = re.compile(
    r"(?i)\b(?:py\.?test|unittest|tox|nox|dbt\s+(?:\S{1,80}\s+){0,8}?(?:build|test)|\w*(?:tests?|checks?|verify|validate))\b"
    r"|\b(?:make|just|task|npm|yarn|invoke|hatch|poetry\s+run|uv\s+run|bash|sh|astro)\s|\./|\bdocker[\s-](?:compose|run)|\bpython3?\s"
)
ONLY_SETS_UP = re.compile(
    r"(?i)\b(?:pip3?|pipx|uv|poetry|conda|mamba|npm|yarn|pnpm|apt(?:-get)?|brew)\s+(?:\S{1,80}\s+){0,4}?(?:install|add|sync|ci)\b"
    r"|\b(?:ruff|black|isort|flake8|pylint|mypy|terraform|tflint|sqlfluff|yamllint|venv|py_compile|compileall)\b"
)
DEPLOYS_BY_NAME = re.compile(r"(?i)(?:^|[^a-z])(?:deploy(?:ment)?|release|publish|promote|prod(?:uction)?)(?:$|[^a-z])")
DEPLOYS = re.compile(
    r"(?i)\bterraform\s+(?:\S{1,80}\s+){0,8}?apply\b|\bkubectl\s+(?:apply|rollout)\b|\baws\s+(?:s3\s+(?:sync|cp)|ecs\s+update|lambda\s+update"
    r"|cloudformation\s+deploy|mwaa)|\bdocker\s+push\b|\bdbt\s+(?:\S{1,80}\s+){0,8}?(?:build|run)\b[^\n]{0,300}(?:--target|-t)[ =]prod"
    r"|\bdatabricks\s+bundle\s+deploy\b|\bgcloud\s+\S+\s+deploy\b"
)
NOT_LIVE = re.compile(r"(?i)(?:^|[^a-z])(?:staging|stage|dev|test|qa|preview|sandbox)(?:$|[^a-z])")
DOCUMENTS = re.compile(r"(?i)\bpages\b|gh-pages|\bdocs?\b|documentation|mkdocs")
# Saving nothing new and tidying code aren't checks, so it's fine to go on when they fail.
NOT_A_CHECK = re.compile(
    r"(?i)\bgit\s+\w+|\b(?:fix|format|fmt)\b(?!.*--check)|--fix\b"
    r"|(?:^|&&|;|\|)\s*(?:sudo\s+)?(?:rm|mkdir|mv|cp|kill|pkill|killall|curl|echo|cat|sleep|docker\s+(?:rm|stop|kill|rmi|network|volume)"
    r"|docker[\s-]compose\s+(?:\S{1,80}\s+){0,4}?down|kubectl\s+delete)\b[^|;&]*$"
)
SAVES_RESULTS = re.compile(r"(?i)upload|artifact|codecov|coverall|comment|summary|report|cache|notify|slack")
HIDES_FAILURE = re.compile(r"\|\|\s*(?:true\b|:(?:\s|$)|exit\s+0\b|echo\b)")
STORED_KEY = re.compile(
    r"(?i)^\s*(?P<name>aws[-_]access[-_]key[-_]id|credentials_json|creds|azure_credentials|google_credentials)\s*:\s*['\"]?\$\{\{\s*secrets\."
)


def triggers(content: Mapping) -> set[str]:
    """What starts a workflow. YAML reads the bare word 'on' as true."""
    given = content.get("on", content.get(True))
    if isinstance(given, str):
        return {given}
    return {str(name) for name in given} if isinstance(given, list | dict) else set()


def jobs(content: Mapping) -> dict[str, Mapping]:
    return {str(name): job for name, job in section(content, "jobs").items() if isinstance(job, Mapping)}


def each_workflow(project: Project) -> Iterator[tuple[SourceFile, Mapping]]:
    for file in project.workflows:
        content = read_yaml(project, file)
        if jobs(content):
            yield file, content


def steps_of(content: Mapping) -> list[Mapping]:
    return [step for job in jobs(content).values() for step in entries(job, "steps")]


def words_of(step: Mapping) -> str:
    """The commands, names and settings of a step, as text to search."""
    settings = section(step, "with")
    parts = [step.get("name"), step.get("run"), step.get("uses"), *settings.values()]
    return "\n".join(str(part) for part in parts if part)


def runs_tests(project: Project) -> bool:
    """Whether any workflow seems to run the tests. One that can't be read gets the benefit of the doubt."""
    for file in project.workflows:
        content = read_yaml(project, file)
        if not jobs(content) or any("uses" in job for job in jobs(content).values()):
            return True
        if any(map(step_runs_tests, steps_of(content))):
            return True
    return False


def step_runs_tests(step: Mapping) -> bool:
    commands = re.split(r"\n|&&|\|\||;", str(step.get("run") or "").replace("\\\n", " "))
    return RUNS_TESTS.search(str(step.get("uses") or "")) is not None or any(
        RUNS_TESTS.search(command) and not ONLY_SETS_UP.search(command) for command in commands
    )


def explained(file: SourceFile, number: int) -> bool:
    return "#" in file.line(number) or file.line(number - 1).strip().startswith("#")


def line_with(file: SourceFile, text: str, start: int) -> int:
    """The first line from here on that holds this text."""
    return next((n for n in range(max(1, start), len(file.lines) + 1) if text in file.line(n)), start)


@check("GHA-01")
def actions_not_fixed(project: Project) -> Iterator[Finding]:
    locked = LOCKFILE in project.paths
    found = []
    for file in project.workflows:
        for number, line in enumerate(file.lines, 1):
            match = USES.match(line)
            if not match or match["name"].startswith("./"):
                continue
            name, version = match["name"], match["version"] or ""
            if EXACT.fullmatch(version) or (locked and ".github/workflows/" not in name):
                continue
            if name.startswith("docker://"):
                if ":" in name.removeprefix("docker://"):
                    continue
                version = ""
            moving = not version or MOVING.match(version)
            if name.startswith(("actions/", "github/")) and not moving:
                continue  # GitHub's own, on a numbered version. GitHub already runs the job
            risk = "high" if moving else ""
            message = f"'{name}' {f'follows {version}' if version else 'has no version'}, so its code can change without you noticing"
            found.append(Finding("GHA-01", file.path, number, message, line.strip()[:90], "certain", risk))
    yield from by_file(sorted(found, key=lambda f: (f.path, RISKS.index(f.effective_risk), f.line)))


@check("GHA-02")
def too_much_access(project: Project) -> Iterator[Finding]:
    for file, content in each_workflow(project):
        for place in [content, *jobs(content).values()]:
            if place.get("permissions") == "write-all":
                line = line_with(file, "write-all", place.line)
                message = "This workflow may change everything in the repository"
                yield Finding("GHA-02", file.path, line, message, file.line(line).strip(), "certain", "high")
        open_jobs = [name for name, job in jobs(content).items() if "permissions" not in job]
        # A workflow that others call never gets more than its caller has.
        if "permissions" not in content and open_jobs and triggers(content) != {"workflow_call"}:
            message = "Nothing says what this workflow may do, so it can get more access than it needs"
            yield Finding("GHA-02", file.path, line_with(file, "jobs:", 1), message, "jobs:")


@check("GHA-03")
def outside_text_in_commands(project: Project) -> Iterator[Finding]:
    found = []
    for file, content in each_workflow(project):
        for job in jobs(content).values():
            for step in entries(job, "steps"):
                code = f"{step.get('run') or ''}\n{section(step, 'with').get('script') or ''}"
                for match in FROM_OUTSIDE.finditer(code):
                    line = line_with(file, match[1], step.line)
                    message = f"{match[1]} is chosen by whoever opens the request, and it's pasted straight into a command"
                    found.append(Finding("GHA-03", file.path, line, message, file.line(line).strip()[:90], "certain"))
    yield from by_file(found)


@check("GHA-04")
def strangers_code_with_secrets(project: Project) -> Iterator[Finding]:
    for file, content in each_workflow(project):
        started_by = triggers(content) & {"pull_request_target", "workflow_run"}
        if not started_by:
            continue
        for job in jobs(content).values():
            for step in entries(job, "steps"):
                ref = str(section(step, "with").get("ref") or "")
                if str(step.get("uses") or "").startswith("actions/checkout") and THEIR_CODE.search(ref):
                    line = line_with(file, "ref:", step.line)
                    message = f"{min(started_by)} gives this job the project's secrets, and it then fetches a stranger's code"
                    yield Finding("GHA-04", file.path, line, message, file.line(line).strip()[:90])


@check("GHA-05")
def jobs_without_time_limit(project: Project) -> Iterator[Finding]:
    for file, content in each_workflow(project):
        # A job that calls another workflow can't have a limit of its own.
        lacking = [
            (name, job) for name, job in jobs(content).items()
            if "timeout-minutes" not in job and "uses" not in job
            and not all("timeout-minutes" in step for step in entries(job, "steps"))
        ]  # fmt: skip
        if lacking:
            names = some([name for name, _ in lacking])
            count = "1 job has" if len(lacking) == 1 else f"{len(lacking)} jobs have"
            line = line_with(file, f"{lacking[0][0]}:", 1)
            message = f"{count} no time limit, so a stuck one runs for up to 6 hours: {names}"
            yield Finding("GHA-05", file.path, line, message, names, "certain")


@check("GHA-06")
def hidden_failures(project: Project) -> Iterator[Finding]:
    found = []

    def add(file: SourceFile, line: int, message: str) -> None:
        reason = explained(file, line)
        found.append(
            Finding(
                "GHA-06", file.path, line, message, file.line(line).strip()[:90],
                "possible" if reason else "likely", "medium" if reason else "",
            )
        )  # fmt: skip

    for file, content in each_workflow(project):
        for name, job in jobs(content).items():
            if job.get("continue-on-error") is True:
                add(file, line_with(file, "continue-on-error", job.line), f"The job '{name}' counts as passed even when it fails")
            for step in entries(job, "steps"):
                saves = SAVES_RESULTS.search(f"{step.get('uses') or ''} {step.get('name') or ''}")
                if step.get("continue-on-error") is True and TESTS.search(words_of(step)) and not saves:
                    message = "This check counts as passed even when it fails"
                    add(file, line_with(file, "continue-on-error", step.line), message)
                for command in str(step.get("run") or "").split("\n"):
                    before = HIDES_FAILURE.split(command)[0]
                    if NOT_A_CHECK.search(before) or command.strip().startswith("#"):
                        continue
                    if HIDES_FAILURE.search(command) and TESTS.search(before):
                        add(file, line_with(file, command.strip(), step.line), "This command reports success even when the check fails")
    yield from by_file(found)


def deploying(content: Mapping) -> Iterator[tuple[str, Mapping, str]]:
    """The jobs that put something live, apart from test environments and those that publish documents."""
    for name, job in jobs(content).items():
        words = "\n".join(words_of(step) for step in entries(job, "steps"))
        title = f"{name} {job.get('name') or ''} {job.get('environment') or ''}"
        if NOT_LIVE.search(f"{title} {content.get('name') or ''}"):
            continue
        if (DEPLOYS_BY_NAME.search(title) or DEPLOYS.search(words)) and not DOCUMENTS.search(f"{title}\n{words}"):
            yield name, job, words


@check("GHA-07", "GHA-08")
def careless_deploys(project: Project) -> Iterator[Finding]:
    found = []
    # When pull requests are tested, the project can refuse to merge a failing one. That setting can't be seen here.
    tested_before = any(
        "pull_request" in triggers(content) and any(map(step_runs_tests, steps_of(content)))
        for _, content in each_workflow(project)
    )
    for file, content in each_workflow(project):
        started_by = triggers(content)
        for name, job, words in deploying(content):
            line = line_with(file, f"{name}:", 1)
            waits = "needs" in job or "workflow_run" in started_by or started_by <= {"workflow_dispatch", "workflow_call"}
            if not waits and not tested_before and not TESTS.search(words):
                message = f"The job '{name}' puts changes live without waiting for any test"
                found.append(Finding("GHA-07", file.path, line, message, name))
            if "concurrency" not in content and "concurrency" not in job and "workflow_call" not in started_by:
                message = f"Nothing stops two runs of '{name}' from putting changes live at the same time"
                found.append(Finding("GHA-08", file.path, line, message, name))
    yield from by_file(found)


@check("GHA-09")
def long_lived_keys(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.workflows:
        for number, line in enumerate(file.lines, 1):
            if match := STORED_KEY.match(line):
                message = "This logs in to the cloud with a stored key that works until somebody changes it"
                found.append(Finding("GHA-09", file.path, number, message, match["name"], "certain"))
    yield from by_file(found)
