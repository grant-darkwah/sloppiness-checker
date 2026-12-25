"""Checks that claims, settings and evidence agree with each other."""

import re
from collections import Counter
from collections.abc import Iterator
from datetime import date

from ..model import Finding
from ..project import Project, SourceFile
from .documents import is_template, prose
from .python_code import imported_modules
from .registry import by_file, check

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
LONG_MONTHS = "January|February|March|April|June|July|August|September|October|November|December"
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})\s+(?:{LONG_MONTHS}|{MONTHS})\b(?!\w)(?P<year>,?\s+20\d\d)?")
SETTING = re.compile(r"`<?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)>?`")
FILE_NAME = re.compile(r"`([\w./-]+\.(?:md|sql|py|sh|txt|log|json|csv|ya?ml|png|pdf|ipynb|dbml))(?::\d+)?`")
LINK = re.compile(r"\[[^\]]{0,500}+\]\(<?([^)\s>#]{1,500}+)(?:#[^)]{0,500})?>?\)")
EVIDENCE_FOLDERS = {"evidence", "results", "benchmarks"}
PACKAGE_MODULES = {
    "psycopg2-binary": "psycopg2", "python-dotenv": "dotenv", "scikit-learn": "sklearn", "pyyaml": "yaml",
    "beautifulsoup4": "bs4", "pillow": "PIL", "python-dateutil": "dateutil", "psycopg-binary": "psycopg",
    "google-cloud-bigquery": "google", "google-cloud-storage": "google", "confluent-kafka": "confluent_kafka",
    "kafka-python": "kafka", "opencv-python": "cv2", "apache-airflow": "airflow", "pyarrow": "pyarrow",
    "delta-spark": "delta", "great-expectations": "great_expectations", "mysql-connector-python": "mysql",
}  # fmt: skip
# Used from the command line or by another package, so never imported.
NOT_IMPORTED = {
    "pytest", "ruff", "black", "isort", "flake8", "mypy", "jupyter", "jupyterlab", "notebook", "ipykernel",
    "pre-commit", "sqlfluff", "dbt-core", "dbt-postgres", "pytest-cov", "coverage", "pip", "setuptools", "wheel",
    "streamlit", "openpyxl", "pyarrow", "gunicorn", "uvicorn", "tzdata",
}  # fmt: skip


NEEDED = (
    r"(?i)^#+.*(?:prerequisite|(?<!business )requirements?\b|need|before you|technolog|stack|tools)|you(?:'ll)? need\b"
)


def requirement_files(project: Project) -> list[SourceFile]:
    return [
        file
        for file in project.files
        if re.fullmatch(r"requirements[\w.-]*\.txt", file.name) and not project.is_supplied(file.path)
    ]


@check("REP-01")
def unpinned_packages(project: Project) -> Iterator[Finding]:
    files = requirement_files(project)
    for file in files:
        loose = [
            (number, line.strip()) for number, line in enumerate(file.lines, 1)
            if re.match(r"\s*[A-Za-z][\w.\[\]-]*\s*(?:[<>~!]=?.*)?(?:\s*#.*)?$", line)
        ]  # fmt: skip
        if loose:
            names = ", ".join(line.split()[0] for _, line in loose[:4])
            message = f"{len(loose)} packages have no exact version: {names}"
            yield Finding("REP-01", file.path, loose[0][0], message, loose[0][1], "certain")
    declared = files or any(
        file.name in ("pyproject.toml", "Pipfile", "environment.yml", "uv.lock") for file in project.files
    )
    outside = third_party(project)
    # Airflow's own image fixes the Python version, and already has Airflow and what it needs.
    in_image = any(re.search(r"apache/airflow:\S*\d", file.text) for file in [*project.dockerfiles, *composes(project)])
    if in_image:
        outside -= {"airflow", "pendulum", "sqlalchemy", "jinja2"}
    if project.python and not declared and outside:
        message = f"No file lists the packages this needs ({', '.join(sorted(outside)[:4])})"
        yield Finding("REP-01", ".", 0, message, "", "certain", "high")
    names = {file.name for file in project.files}
    pinned = names & {".python-version", "pyproject.toml", "uv.lock", "runtime.txt", "environment.yml"}
    docker = any(re.search(r"(?m)^FROM\s+\S*python:3\.\d", file.text) for file in project.dockerfiles)
    if project.python and not pinned and not docker and not in_image:
        readme = project.readme
        stated = re.search(r"(?i)python[^\n|]{0,15}3\.\d+", readme.text) if readme else None
        if stated:
            line = readme.line_of(stated.start())
            message = "The Python version is only in the README, so nothing checks or installs it"
            yield Finding("REP-01", readme.path, line, message, stated[0], "possible", "low")
        else:
            yield Finding("REP-01", ".", 0, "The Python version isn't stated anywhere", "", "likely", "low")


def composes(project: Project) -> list[SourceFile]:
    """Every compose file, supplied ones too."""
    return [file for file in project.files if "compose" in file.name and file.suffix in (".yml", ".yaml")]


def third_party(project: Project) -> set[str]:
    """Imported modules that are neither part of Python nor part of the project."""
    import sys  # noqa: PLC0415 - only this function needs it

    local = {part for path in project.paths for part in path.removesuffix(".py").split("/")}
    tops = {name.split(".")[0] for name in imported_modules(project)}
    return {name for name in tops if name not in sys.stdlib_module_names and name not in local and name}


@check("REP-02")
def unused_packages(project: Project) -> Iterator[Finding]:
    if not any(file.suffix == ".py" for file in project.files):
        return
    used = {name.split(".")[0].lower() for name in imported_modules(project)}
    for file in project.files:  # supplied scripts use packages too
        used.update(
            match.lower()
            for match in re.findall(r"(?m)^\s*(?:import|from)\s+(\w+)", file.text)
            if file.suffix in (".py", ".sh")
        )
    for file in requirement_files(project):
        unused = []
        for number, line in enumerate(file.lines, 1):
            match = re.match(r"\s*([A-Za-z][\w.-]*)", line)
            name = match[1].lower() if match else ""
            if (
                name
                and name not in NOT_IMPORTED
                and PACKAGE_MODULES.get(name, name.replace("-", "_")).lower() not in used
            ):
                unused.append((number, match[1]))
        if unused:
            listed = ", ".join(name for _, name in unused[:6]) + (" and others" if len(unused) > 6 else "")
            message = f"{len(unused)} listed packages are never imported: {listed}"
            yield Finding(
                "REP-02",
                file.path,
                unused[0][0],
                message,
                listed,
                "likely" if len(unused) < 6 else "possible",
            )


def exists(project: Project, target: str, file: SourceFile) -> bool:
    """Accept a path written from the root, from the document's folder, or as a bare file name."""
    target = target.removeprefix("./").rstrip("/")
    options = {target, f"{file.folder}/{target}" if file.folder else target}
    parts = f"{file.folder}/{target}".split("/")
    resolved: list[str] = []
    for part in parts:
        if part == ".." and resolved:
            resolved.pop()
        elif part not in ("", "."):
            resolved.append(part)
    options.add("/".join(resolved))
    everything = {*project.paths, *project.folders}
    return bool(options & everything) or any(path.endswith("/" + target) for path in everything)


@check("DOC-01", "REP-04")
def missing_files(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.documents:
        if is_template(file):
            continue
        for number, line in prose(file):
            for target in LINK.findall(line):
                if (
                    "://" not in target
                    and not target.startswith(("mailto:", "/", "<"))
                    and not exists(project, target, file)
                ):
                    message = f"The link goes to '{target}', which isn't in the project"
                    found.append(Finding("DOC-01", file.path, number, message, line.strip()[:90], "certain"))
            for target in FILE_NAME.findall(line):
                known = exists(project, target, file)
                elsewhere = re.search(
                    r"(?i)\b(?:creates?|writes?|generated?|deleted?|removed?|renamed?|moved?|ignored?|old|was|become)\b",
                    line,
                )
                if not known and "/" in target and not elsewhere:
                    evidence = EVIDENCE_FOLDERS & set(target.split("/")) or target.endswith((".log", ".txt"))
                    rule, noun = ("REP-04", "Evidence") if evidence else ("DOC-01", "File")
                    message = f"{noun} '{target}' is mentioned but isn't in the project"
                    found.append(
                        Finding(
                            rule,
                            file.path,
                            number,
                            message,
                            line.strip()[:90],
                            "likely",
                            "" if evidence else "medium",
                        )
                    )
                elif not known and target.endswith(".log"):
                    message = f"Evidence '{target}' is cited but isn't in the project"
                    found.append(Finding("REP-04", file.path, number, message, line.strip()[:90], "likely"))
    if project.readme is None:
        found.append(Finding("DOC-01", "README.md", 0, "The project has no README", "", "certain"))
    elif len([line for line in project.readme.lines if line.strip()]) < 15:
        message = "The README is too short to explain how to set up, run and check the project"
        found.append(Finding("DOC-01", project.readme.path, 1, message, "", "likely", "medium"))
    yield from by_file(found)


@check("REP-05")
def unclear_dates(project: Project) -> Iterator[Finding]:
    years: Counter = Counter()
    decisions = []
    iso, written = [], []
    for file in project.documents:
        if is_template(file) or file.suffix == ".txt" or file.name in ("AGENTS.md", "CLAUDE.md"):
            continue
        no_year = []
        for number, line in prose(file):
            for match in DAY_MONTH.finditer(line):
                (written if match["year"] else no_year).append((file, number, line, match[0]))
            if re.search(r"\b20\d\d-\d\d-\d\d\b", line) and not re.search(r"`[^`]*20\d\d-\d\d-\d\d", line):
                # Decision record templates ask for this style in their date field.
                if not re.match(r"(?i)[\s*_|-]*date\b", line):
                    iso.append((file, number))
            if re.match(r"(?i)[\s*_|-]*date\b", line) and "adr" in file.path.lower():
                year = re.search(r"\b(20\d\d)\b", line)
                if year:
                    years[year[1]] += 1
                    decisions.append((file, number, line, year[1]))
        # A year given elsewhere in the document makes the date clear.
        has_year = re.search(r"\b20\d\d\b", file.text)
        if not has_year and no_year:
            _, number, line, text = no_year[0]
            message = f"{len(no_year)} dates have no year, starting with '{text}'"
            yield Finding("REP-05", file.path, number, message, line.strip()[:90], "certain", "low")
    if iso and written:
        style, places = ("written-out", written) if len(written) <= len(iso) else ("2026-01-31 style", iso)
        file, number = places[0][:2]
        message = f"Dates use two formats across the documents; {style} dates are the rarer one"
        yield Finding("REP-05", file.path, number, message, file.line(number).strip()[:90], "certain", "low")
    if len(years) > 1:
        usual = years.most_common(1)[0][0]
        for file, number, line, year in decisions:
            if year != usual and years[year] == 1:
                yield Finding(
                    "REP-05",
                    file.path,
                    number,
                    f"This record is dated {year}, but the others say {usual}",
                    line.strip(),
                    "likely",
                )
    limit = date.today().year + 3
    for file, number, line, text in written:
        if int(text[-4:]) > limit:
            yield Finding("REP-05", file.path, number, f"'{text}' is years in the future", line.strip()[:90], "likely")


@check("REP-06")
def undated_evidence(project: Project) -> Iterator[Finding]:
    dated = re.compile(
        rf"\b20\d\d[-/]?\d\d[-/]?\d\d|\b\d{{1,2}} (?:{MONTHS})\w* 20\d\d|\b(?:{MONTHS})\w* \d{{1,2}},? 20\d\d"
    )
    command = re.compile(
        r"(?i)\b(?:command|run|ran|\$)\b.*(?:python|bash|psql|docker|pytest|sh)\b|^\s*\$ |\bpython3? |\bbash |\bpsql |\w/[\w-]+\.(?:py|sh)\b"
    )
    missing: dict[str, list[tuple[str, str]]] = {}
    for file in project.files:
        in_folder = EVIDENCE_FOLDERS & set(file.path.split("/")[:-1]) and file.suffix in (".txt", ".log", ".md")
        measured = file.suffix in (".txt", ".log") and re.search(r"(?i)execution time:?\s*[\d.,]+ ?m?s", file.text)
        if not in_folder and not measured:
            continue
        if file.name.lower() == "readme.md" or project.is_supplied(file.path):
            continue
        top = "\n".join(file.lines[:20])
        lacks = [
            name
            for name, pattern in (("date", dated), ("command", command))
            if not pattern.search(top + " " + file.name)
        ]
        if lacks:
            missing.setdefault(" or ".join(lacks), []).append((file.path, file.line(1)))
    for lacks, places in missing.items():
        more = f" (and {len(places) - 1} more files)" if len(places) > 1 else ""
        message = f"No {lacks} near the top of this evidence file{more}"
        others = tuple(path for path, _ in places[1:])
        yield Finding("REP-06", places[0][0], 1, message, places[0][1][:80], "likely", also=others)


@check("DOC-06")
def settings_that_differ(project: Project) -> Iterator[Finding]:
    example = next(
        (file for file in project.files if re.search(r"env\.(?:example|sample|template)$|\.env\.\w+$", file.name)),
        None,
    )
    readme = project.readme
    if not example or not readme:
        return
    known = set(re.findall(r"(?m)^\s*#?\s*(?:export\s+)?([A-Z][A-Z0-9_]+)\s*=", example.text))
    rows = [(number, line) for number, line in prose(readme) if line.strip().startswith("|")]
    listed = {
        name: number
        for number, line in reversed(rows)
        for name in SETTING.findall(line.strip().removeprefix("|").removesuffix("|").split("|")[0])
    }
    if len(listed) < 2:
        return
    unknown = sorted(set(listed) - known)
    if unknown:
        message = f"The README lists settings that {example.name} doesn't have: {', '.join(unknown[:4])}"
        yield Finding("DOC-06", readme.path, listed[unknown[0]], message, ", ".join(unknown[:4]), "certain")
    absent = sorted(name for name in known - set(listed) if not re.search(rf"\b{name}\b", readme.text))
    if absent and len(absent) < len(known):
        message = f"{example.name} has settings the README doesn't mention: {', '.join(absent[:4])}"
        yield Finding("DOC-06", example.path, 0, message, ", ".join(absent[:4]), "certain", "low")


@check("DOC-09")
def claims_that_differ(project: Project) -> Iterator[Finding]:
    readme = project.readme
    if not readme:
        return
    images = {}
    for file in project.compose:
        for number, line in enumerate(file.lines, 1):
            image = re.match(
                r"\s*image:\s*[\"']?(?:[\w.-]+/)*(postgres|mysql|redis|mongo|airflow|spark):(\d+(?:\.\d+)?)",
                line,
            )
            if image:
                images.setdefault(image[1], []).append((image[2], f"{file.path}:{number}"))
    words = {
        "postgres": r"Postgre(?:SQL|s)",
        "mysql": "MySQL",
        "redis": "Redis",
        "mongo": "MongoDB",
        "airflow": "Airflow",
        "spark": "Spark",
    }
    for product, versions in images.items():
        for number, line in enumerate(readme.lines, 1):
            claim = re.search(rf"(?i)\b{words[product]}[\s-]+v?(\d+(?:\.\d+)?)", line)
            if claim and not any(claim[1].split(".")[0] == version.split(".")[0] for version, _ in versions):
                message = f"The README says {claim[0]}, but {versions[0][1]} uses {versions[0][0]}"
                yield Finding("DOC-09", readme.path, number, message, line.strip()[:90], "certain")
                break
    tests = 0
    for file in project.python:
        if file.is_test and file.name.startswith("test_"):
            tests += len(re.findall(r"(?m)^\s*(?:async\s+)?def test_\w+", file.text))
    parametrized = any("parametrize" in file.text or "subTest" in file.text for file in project.python)
    for number, line in prose(readme):
        claim = re.search(r"\b(\d+)\s+(?:unit\s+|automated\s+|passing\s+)?tests?\b(?!\s*(?:run|files?|scripts?))", line)
        if claim and tests and not parametrized and int(claim[1]) != tests:
            message = f"The README says {claim[1]} tests, but the code has {tests}"
            yield Finding("DOC-09", readme.path, number, message, line.strip()[:90], "likely")
            break


@check("DOC-10")
def missing_prerequisites(project: Project) -> Iterator[Finding]:
    readme = project.readme
    if not readme or not (project.python or project.sql or project.compose):
        return
    others = [file for file in project.files if file.name.lower() == "readme.md" and file.path in readme.text]
    if any(re.search(NEEDED, line) for file in others for line in file.lines):
        return
    start = next(
        (
            n
            for n, line in enumerate(readme.lines, 1)
            if re.search(
                NEEDED,
                line,
            )
        ),
        0,
    )
    if not start:
        yield Finding("DOC-10", readme.path, 0, "The README doesn't list what must be installed first", "", "likely")
        return
    section = "\n".join(readme.lines[start - 1 : start + 14])
    if not re.search(r"\b\d+(?:\.\d+)+\b|\b(?:Python|Docker|PostgreSQL|Java|Spark)\D{0,12}\d+", section):
        yield Finding(
            "DOC-10",
            readme.path,
            start,
            "The things to install are listed without versions",
            readme.line(start).strip(),
            "likely",
        )
