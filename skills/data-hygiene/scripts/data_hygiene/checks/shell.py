"""Checks on shell scripts."""

import re
from collections.abc import Iterator
from dataclasses import replace

from ..model import Finding
from ..project import Project, SourceFile
from .python_code import docstring_lines
from .registry import by_file, check

STOPS_ON_FAILURE = re.compile(r"(?m)^\s*set\s+(?:-\w*e\w*|-o\s+errexit)|^#!.*\s-\w*e")


def commands(file: SourceFile) -> Iterator[tuple[int, str]]:
    """Each line that isn't blank or a comment."""
    for number, line in enumerate(file.lines, 1):
        if line.strip() and not line.lstrip().startswith("#"):
            yield number, line


def sourced(project: Project, file: SourceFile) -> list[SourceFile]:
    """Scripts this one loads with 'source' or '.'."""
    names = re.findall(r"(?m)^\s*(?:source|\.)\s+[^\n]*?([\w.-]+\.(?:sh|bash))", file.text)
    return [other for other in project.shell if other.name in names and other is not file]


@check("REL-04")
def needs_sudo(project: Project) -> Iterator[Finding]:
    found = [
        Finding("REL-04", file.path, number, "The script needs sudo", line.strip()[:90], "certain")
        for file in project.shell
        for number, line in commands(file)
        if re.search(r"(?:^|[\s;|&(])sudo\s", line) and not re.search(r"\b(?:echo|printf)\b", line)
    ]
    yield from by_file(found)


@check("REL-08")
def waits_without_limit(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.shell:
        limited = re.search(r"SECONDS|deadline|timeout\s|attempt|retries|tries|max_", file.text)
        for number, line in commands(file):
            if re.match(r"\s*(?:until|while)\s+(?!.*\bread\b)", line) and not limited:
                block = "\n".join(file.lines[number - 1 : number + 5])
                # A loop that stops when the job it waits for has ended can't run for ever.
                if re.search(r"\bsleep\b", block) and not re.search(r"\bexit\b", block):
                    found.append(Finding("REL-08", file.path, number, "This wait has no time limit", line.strip()))
            lock = re.search(r"pg_sleep\((\d+)\)", line)
            if lock and int(lock[1]) >= 30:
                message = f"This holds a database session for {lock[1]} seconds, even if the script dies"
                found.append(Finding("REL-08", file.path, number, message, line.strip()[:90]))
            stop = re.search(r"docker\s+(?:compose\s+)?(pause|stop|kill)\b", line)
            if stop and any("sleep" in later for later in file.lines[number : number + 4]):
                message = f"Nothing confirms that '{stop[1]}' worked before the script waits and carries on"
                found.append(Finding("REL-08", file.path, number, message, line.strip()[:90], "possible"))
    yield from by_file(found)


@check("REL-12")
def scripts_that_carry_on(project: Project) -> Iterator[Finding]:
    for file in project.shell:
        loaded = sourced(project, file)
        is_library = not file.text.startswith("#!")
        if len(file.lines) > 3 and not any(STOPS_ON_FAILURE.search(item.text) for item in [file, *loaded]):
            if not is_library:
                yield Finding(
                    "REL-12",
                    file.path,
                    1,
                    "The script keeps going after a command fails",
                    file.line(1),
                    "certain",
                )
        elif "pipefail" not in "".join(item.text for item in [file, *loaded]) and re.search(r"\w\s\|\s\w", file.text):
            message = "Failures inside a pipe are missed because pipefail isn't set"
            yield Finding("REL-12", file.path, 1, message, "", "certain", "medium")
        for number, line in commands(file):
            variable = re.search(r"\brm\s+-\w*r\w*\s+\"?\$\{?(\w+)\}?(?P<rest>\"?/)?", line)
            if not variable or "${" + variable[1] + ":?" in line:
                continue
            name = variable[1]
            before = "\n".join(file.lines[: number - 1])
            set_here = re.search(rf"\b{name}=[\"']?[^\s\"';]", before)
            checked = re.search(rf"-[nd]\s+\"?\${{?{name}", before)
            if not set_here and not checked:
                message = f"rm -r runs without checking that ${name} is set"
                yield Finding("REL-12", file.path, number, message, line.strip()[:90], "likely")


@check("REL-14")
def downloads_without_timeout(project: Project) -> Iterator[Finding]:
    for file in project.shell:
        for number, line in commands(file):
            if re.search(r"(?:^|[\s;|&(])curl\s", line) and not re.search(
                r"--max-time|-m\s*\d|--connect-timeout", line
            ):
                yield Finding("REL-14", file.path, number, "curl has no time limit", line.strip()[:90], "certain")


@check("STR-06")
def changes_the_users_settings(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.shell:
        for number, line in commands(file):
            if re.search(r"\bsed\s+(?:-\w+\s+)*-i\b.*\s\.env\b|>>?\s*\"?\.env\b", line):
                message = "The script edits the user's .env file"
                found.append(Finding("STR-06", file.path, number, message, line.strip()[:90], "certain"))
            elif re.match(r"\s*cd\s", line) and any(file in sourced(project, other) for other in project.shell):
                message = "Scripts that load this file are moved to another folder"
                found.append(Finding("STR-06", file.path, number, message, line.strip()[:90], "likely", "low"))
    yield from by_file(found)


@check("STR-03")
def fixed_locations(project: Project) -> Iterator[Finding]:
    """Paths, hosts, ports and container names written straight into code."""
    path = re.compile(r"""(?<![\w}$:.~/-])["'=\s]?(/(?:home|opt|Users|mnt|data|srv)/[\w./-]+|[A-Z]:\\\\?[\w\\]+)""")
    host = re.compile(r"""\bhost\s*=\s*["'](localhost|127\.0\.0\.1)["']|\bport\s*=\s*["']?(\d{4,5})\b""")
    container = re.compile(r"\bdocker\s+(?:exec|logs|stop|cp)\s+(?:-\w+\s+)*([a-z][\w-]+)\b(?!=)")
    default = re.compile(r"getenv|environ|\$\{\w+:-|add_argument|default=")
    found: dict[tuple[str, str], dict[str, Finding]] = {}
    for file in [*project.shell, *project.python]:
        notes = docstring_lines(file) if file.suffix != ".sh" else set()
        for number, line in enumerate(file.lines, 1):
            if number in notes or line.lstrip().startswith("#") or default.search(line):
                continue
            for pattern, kind in ((path, "path"), (host, "host or port"), (container, "container name")):
                match = pattern.search(line)
                if match and not (kind == "container name" and file.suffix == ".py"):
                    value = next(group for group in match.groups() if group)
                    message = f"The {kind} '{value}' is fixed in the code"
                    # Report each location once, however many files repeat it.
                    root = "/".join(value.split("/")[:4]) if kind == "path" else value
                    first = Finding("STR-03", file.label, number, message, line.strip()[:90], "likely")
                    found.setdefault((kind, root), {}).setdefault(file.label, first)
                    break
    # The container set-up fixes these paths for everyone, so they work on any machine.
    containers = [file.text for file in project.files if "compose" in file.name or file in project.dockerfiles]
    for (kind, root), places in found.items():
        first, *others = places.values()
        if kind == "path" and any("/".join(root.split("/")[:3]) in text for text in containers):
            first = replace(first, confidence="possible", risk="low")
        message = f"The {kind} '{root}' is fixed in {len(places)} files" if others else first.message
        yield replace(first, message=message, also=tuple(other.path for other in others))
