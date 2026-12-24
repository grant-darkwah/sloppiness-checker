"""Checks on secrets, personal data and open access."""

import csv
import io
import re
from collections.abc import Callable, Iterator

from ..model import Finding, seal_of
from ..password_finder import secret_places
from ..project import Project, plain_line_ends
from ..service_keys import MARKERS
from .registry import by_file, check
from .sql import PERSONAL

# Files where a value often has no quotes: settings, scripts, and tools' own files such as ~/.aws/credentials.
SETTINGS = (
    ".env", ".ini", ".cfg", ".conf", ".cnf", ".properties", ".yml", ".yaml", ".toml", ".example", ".sample", ".sh", ".bash",
    ".tfvars", "Dockerfile", "Makefile", "/config", "/credentials",
)  # fmt: skip
EMAIL = re.compile(
    r"\b[\w.+-]+@(?!example\.|test\.|localhost)[\w-]+\.(?!invalid|example|test|local\b)[a-z]{2,}\b", re.I
)
MAX_HISTORY_BYTES = 40_000_000
HISTORY_NOT_SEARCHED = [".csv", ".ipynb", ".json", ".jsonl", ".lock", ".svg"]  # these would be mostly false alarms
NOT_TEXT = [
    ".7z", ".avro", ".bz2", ".class", ".db", ".docx", ".gif", ".gz",
    ".ico", ".jar", ".jpeg", ".jpg", ".joblib", ".mp4", ".orc", ".parquet", ".pdf", ".pickle", ".pkl", ".png", ".pptx",
    ".pyc", ".so", ".sqlite", ".tar", ".ttf", ".whl", ".woff", ".woff2", ".xlsx", ".xz", ".zip",
]  # fmt: skip
BEGINNINGS = "|".join(re.escape(marker) for markers in MARKERS.values() for marker in markers)
MAY_BE_SECRET = re.compile(rf"(?i:pass|pw|secret|key|token|identified|app_?id|wort|contrase)|{BEGINNINGS}")
UNQUOTED = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}
LOCAL = r"localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|host\.docker\.internal"


@check("GOV-01")
def secrets_in_files(project: Project) -> Iterator[Finding]:
    """Look in every file git would share. The value is never stored or shown."""
    if "_secrets" not in project.__dict__:
        project.__dict__["_secrets"] = list(search_files(project))
    yield from project.__dict__["_secrets"]


def search_files(project: Project) -> Iterator[Finding]:
    today = project.__dict__["_secrets_today"] = set()  # used to tell an old password from one that's still there
    values = project.__dict__["_known_secrets"] = set()  # used to hide them wherever else they appear
    for file in [*project.files, *project.cells]:
        text = (file.whole or file.text) + ("\n" + file.outputs if file.cell else "")
        seal = seals(text)
        for start, end, kind, value in secret_places(text, settings_file=file.path.endswith(SETTINGS)):
            today.add((file.path, text[start:end].strip()))
            values.add(value)
            line = min(text.count("\n", 0, start) + 1, len(file.lines) or 1)
            # Tests often hold made-up passwords, though a real one there is just as serious.
            confidence, risk = ("possible", "high") if file.is_test else ("likely", "")
            message = f"This looks like a real {kind}"
            yield Finding(
                "GOV-01", file.label, line, message, "[hidden]", confidence, risk, seal=seal(start, end)
            )


def seals(text: str) -> Callable[[int, int], str]:
    """What a person confirms about a password: the lines it's on. A long line with many is only worked out once."""
    known: dict[tuple[int, int], str] = {}

    def seal(start: int, end: int) -> str:
        last = text.find("\n", end)
        lines = text.rfind("\n", 0, start) + 1, last if last >= 0 else len(text)
        if lines not in known:
            known[lines] = seal_of(text[slice(*lines)].strip())
        return known[lines]

    return seal


@check("GOV-01")
def secrets_in_history(project: Project) -> Iterator[Finding]:
    """Look at lines that earlier commits added, including ones deleted since."""
    if not project.has_git:
        return
    if project.git("rev-parse", "--is-shallow-repository").strip() == "true":
        project.git_problems.append("this copy has only the newest commits, so older ones weren't searched for passwords")
    listed = ("log", "--all", "--no-renames", "--diff-filter=A", "--name-only", "--format=", "-z")
    names = project.git(*listed, "--", "*.env", ":(glob)**/.env.*", errors="surrogateescape").split("\0")
    for name in sorted({name.strip("\n") for name in names} - {""}):
        if not name.endswith((".example", ".sample", ".template")):
            message = "An .env file was committed at some point in the history"
            yield Finding("GOV-01", name, 0, message, "", "certain", seal=versions(project, name))
    log = project.git_log_with_text(
        "--all", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", "--cc", "-p", "-U0",
        "--format=commit %h", "--", *(f":(exclude,icase)*{kind}" for kind in [*HISTORY_NOT_SEARCHED, *NOT_TEXT]),
    )  # fmt: skip
    project.left_out.history = [*HISTORY_NOT_SEARCHED, "files that aren't text, such as .zip"]
    if len(log) > MAX_HISTORY_BYTES:
        log = log[:MAX_HISTORY_BYTES]
        project.git_problems.append("the history is very long, so only the newest part was searched for secrets")
    list(secrets_in_files(project))  # so today's are known
    older: dict[tuple[str, str], tuple[str, set[str]]] = {}  # for each file and kind: the newest commit, and what it was
    for commit, path, text in added_text(log):
        if MAY_BE_SECRET.search(text):
            for start, end, kind, _ in secret_places(text, settings_file=path.endswith(SETTINGS)):
                secret = text[start:end].strip()
                if (path, secret) not in project.__dict__["_secrets_today"]:
                    older.setdefault((path, kind), (commit, set()))[1].add(secret)
    for (path, kind), (commit, secrets) in older.items():
        more = f", and {len(secrets) - 1} more" if len(secrets) > 1 else ""
        message = f"This looks like a real {kind} in the git history (commit {commit}){more}"
        yield Finding("GOV-01", path, 0, message, "[hidden]", "possible", seal=seal_of("\n".join(sorted(secrets))))


def versions(project: Project, path: str) -> str:
    """Changes whenever another version of this file is committed. Its content is never opened."""
    listed = ("log", "--all", "--full-history", "--no-renames", "--raw", "--no-abbrev", "--format=")
    return seal_of(project.git(*listed, "--", f":(literal){path}"))


def added_text(log: str) -> Iterator[tuple[str, str, str]]:
    """The (commit, path, text) of each run of added lines. For a merge, only the lines that the merge itself added."""
    commit, path, marks, added = "", "", 0, []
    for line in [*log.split("\n"), ""]:
        if marks and line[:1] in ("+", "-", " ", "\\"):
            if line.startswith("+" * marks):
                added.append(line[marks:])
            continue
        if added:
            yield commit, path, plain_line_ends("\n".join(added))
            added = []
        marks = len(line) - len(line.lstrip("@")) - 1 if line.startswith("@@") else 0
        if line.startswith("commit "):
            commit = line[7:]
        elif line.startswith("+++ "):
            path = named_in_diff(line[4:])


def named_in_diff(name: str) -> str:
    """The path in a line such as '+++ b/load.py'. Git adds a tab after a space, and quotes unusual names."""
    if name.startswith('"'):
        name = re.sub(r"\\([0-7]{3}|.)", lambda m: UNQUOTED.get(m[1]) or chr(int(m[1], 8)), name.rstrip("\t")[1:-1])
    return name.rstrip("\t").removeprefix("b/")


@check("GOV-02")
def env_file_handling(project: Project) -> Iterator[Finding]:
    tracked = [
        path for path in project.tracked if re.search(r"(?:^|/)\.env(?:\.(?!example|sample|template)\w+)?$", path)
    ]
    if project.has_git:
        for path in tracked:
            seal = versions(project, path)
            yield Finding("GOV-02", path, 0, "The .env file is committed to git", "", "certain", "critical", seal=seal)
    code = [*project.python, *project.shell, *project.compose]
    uses = next(
        (
            file
            for file in code
            if re.search(r"load_dotenv|dotenv_values|\$\{\w*PASS\w*|source \.env|env_file", file.text)
        ),
        None,
    )
    ignored = any(
        re.search(r"(?m)^\s*(?:\*\*/)?/?(?:\.env|\*\.env|\.env\*|\.env\.\*)\s*$", file.text)
        for file in project.files
        if file.name == ".gitignore"
    )
    if uses and not ignored:
        yield Finding(
            "GOV-02", ".gitignore", 0, ".gitignore doesn't cover .env, which this project uses", "", "certain"
        )
    if uses and not any(
        re.search(r"\.env\.(?:example|sample|template)$|env\.example$", path) for path in project.paths
    ):
        yield Finding(
            "GOV-02",
            uses.path,
            0,
            "There is no .env.example showing which settings are needed",
            "",
            "certain",
            "medium",
        )
    readme = project.readme
    if readme:
        for number, line in enumerate(readme.lines, 1):
            if re.search(r"[├└]──\s*\.env\s*$", line):
                message = "The README lists .env as part of the repository without saying git ignores it"
                yield Finding("GOV-02", readme.path, number, message, line.strip(), "certain", "low")


@check("GOV-03")
def personal_data_in_logs(project: Project) -> Iterator[Finding]:
    pattern = re.compile(
        r"(?i)(?:logger|logging|log|print)[\w.]*\(.*(?:\{[^}]*|\.|\[[\"'])(?:email|phone|first_name|last_name|full_name|date_of_birth|national_id)\b"
    )
    found = [
        Finding(
            "GOV-03",
            file.label,
            number,
            "Personal data may be written to the output or logs",
            line.strip()[:90],
            "possible",
        )
        for file in project.python
        for number, line in enumerate(file.lines, 1)
        if pattern.search(line) and not file.is_test
    ]
    yield from by_file(found)


@check("GOV-05")
def account_names_in_documents(project: Project) -> Iterator[Finding]:
    account = re.compile(r"\b[a-z][a-z0-9]*_(?:admin|superuser|root|dba)\b")
    found = []
    for file in project.files:
        if file.suffix in (".md", ".txt", ".log") and not project.is_supplied(file.path):
            for number, line in enumerate(file.lines, 1):
                match = account.search(line)
                if match:
                    message = f"The database account '{match[0]}' is named in a document"
                    found.append(Finding("GOV-05", file.path, number, message, line.strip()[:90], "likely"))
    yield from by_file(found)


@check("GOV-08")
def personal_data_in_samples(project: Project) -> Iterator[Finding]:
    """Look at the column names of committed data files, and for email addresses in saved output."""
    stated = " ".join(
        file.text for file in project.documents if "readme" in file.name.lower() or "data" in file.name.lower()
    )
    is_made_up = re.search(
        r"(?i)\b(?:synthetic|fictional|made[- ]up|fake|simulated|generated)\b[^.\n]{0,40}\b(?:data|records?|dataset)",
        stated,
    )
    folders: dict[str, tuple[str, list[str]]] = {}
    for path in project.paths:
        if (
            path.lower().endswith((".csv", ".tsv"))
            and path in project.tracked
            and not is_made_up
            and not project.is_supplied(path)
        ):
            full = project.root / path
            if full.is_symlink():
                continue
            with full.open(encoding="utf-8", errors="replace") as handle:
                header = next(csv.reader(io.StringIO(handle.readline(20_000))), [])
            personal = [name.strip() for name in header if PERSONAL.match(name.strip())]
            if personal:
                folders.setdefault(path.rpartition("/")[0], (path, personal))
    for path, personal in folders.values():
        message = f"Committed data has personal columns ({', '.join(personal)}), and nothing says it's made up"
        yield Finding("GOV-08", path, 1, message, ", ".join(personal), "possible")
    outputs = [(cell.label, 0, cell.outputs) for cell in project.cells]
    outputs += [
        (file.path, None, file.text) for file in project.files
        if file.suffix in (".log", ".txt", ".json") and file.path in project.tracked and not project.is_supplied(file.path)
    ]  # fmt: skip
    for label, line, text in outputs:
        match = EMAIL.search(text)
        if match and "noreply" not in match[0]:
            number = text.count("\n", 0, match.start()) + 1 if line is None else 0
            yield Finding("GOV-08", label, number, "Saved output contains an email address", "[hidden]", "likely")


@check("GOV-11")
def open_ports(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.compose:
        in_ports = False
        indent = 0
        for number, line in enumerate(file.lines, 1):
            bare = line.split(" #")[0].rstrip()
            if re.match(r"\s*ports:\s*$", bare):
                in_ports, indent = True, len(bare) - len(bare.lstrip())
                continue
            if in_ports and bare.strip():
                deeper = len(bare) - len(bare.lstrip())
                if not bare.lstrip().startswith("-") or deeper < indent:
                    in_ports = False
                    continue
                value = bare.lstrip(" -").strip("\"'")
                published = re.sub(r"\$\{[^}]*\}", "0", value)
                if ":" in published and not re.match(r"127\.0\.0\.1:|localhost:|\[::1\]:", value):
                    message = f"Port mapping {value} is open to the whole network"
                    found.append(Finding("GOV-11", file.path, number, message, bare.strip(), "certain"))
    for file in project.python:
        for number, line in enumerate(file.lines, 1):
            if re.search(r"""(?:host|bind)\s*=\s*["']0\.0\.0\.0["']|\(["']0\.0\.0\.0["'],""", line) and "#" not in line:
                message = "This service listens on every network"
                found.append(Finding("GOV-11", file.label, number, message, line.strip()[:90], "certain"))
    yield from by_file(found)


ONLY_A_LINK = re.compile(r"//docs?\.|\braise\b|Error\(|(?i:\bsee:?\s+(?:also\s+)?['\"<(]?http://)")


@check("GOV-12")
def unencrypted_connections(project: Project) -> Iterator[Finding]:
    address = re.compile(rf"http://(?!{LOCAL}|[\w-]+[:/]|\$|\{{|www\.w3\.org|schemas?\.)[\w-]+\.[\w.-]+")
    for file in [*project.python, *project.shell, *project.compose]:
        for number, line in enumerate(file.lines, 1):
            if line.lstrip().startswith(("#", '"""')):
                continue
            if re.search(r"sslmode\s*=\s*['\"]?(?:disable|allow)", line):
                yield Finding(
                    "GOV-12",
                    file.label,
                    number,
                    "Encryption is turned off for this connection",
                    line.strip()[:90],
                    "certain",
                )
            elif address.search(line) and not ONLY_A_LINK.search(line):
                yield Finding("GOV-12", file.label, number, "This address isn't encrypted", line.strip()[:90], "likely")
