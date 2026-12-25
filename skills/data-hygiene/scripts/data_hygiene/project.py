"""Read a project's files without running or changing anything in it."""

import json
import os
import re
import stat
import subprocess
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .redact import SecretValues
from .secret_lines import hidden_lines, lines_of, quote, secret_values

MAX_TEXT_BYTES = 2_000_000
GIT_TIMEOUT_SECONDS = 30
EMPTY_ATTRIBUTES_SINCE = (2, 41)  # the first git that can take its attributes from somewhere else
SKIPPED_FOLDERS = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".mypy_cache", ".ipynb_checkpoints", ".idea", ".tox", "dist", "build", "target", "spark-warehouse",
    "dbt_packages", ".terraform",
}  # fmt: skip
SUPPLIED_FOLDERS = ("provided_resources/", "provided/", "supplied/", "starter/")
DATA_SUFFIXES = {".csv", ".tsv", ".parquet", ".avro", ".orc", ".jsonl", ".ndjson", ".xlsx", ".gz", ".zip"}
TEXT_SUFFIXES = {
    ".py", ".sql", ".sh", ".bash", ".md", ".txt", ".log", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf",
    ".json", ".ipynb", ".example", ".sample", ".template", ".env", ".dbml", ".dbdiagram", ".properties",
    ".tf", ".tfvars", ".xml", ".html", ".css", ".js", ".tmdl", ".bim", ".pbip", ".pbir", ".pbism", ".pq", ".dax", "",
}  # fmt: skip
POWER_BI_SUFFIXES = {".tmdl", ".bim", ".pbip", ".pbir", ".pbism", ".pbix", ".pbit"}
# Reasons for not reading a file that say what it is. After any other reason, it could hold anything.
A_LINK = "a link, which is never followed"
NOT_TEXT = ("it isn't text", "it isn't UTF-8 text")
NO_YAML = "its YAML can't be read"  # its text is still searched
KNOWN_NOT_READ = (
    A_LINK, NO_YAML, "a link to something that doesn't exist", "a link to a folder, or a repository of its own",
    "git tracks it, but it's missing from the folder", "it isn't an ordinary file",
)  # fmt: skip
WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml")


def covering(path: str, places: Iterable[str]) -> str | None:
    """The first of these files or folders that is this path or holds it."""
    for place in places:
        name = place.strip("/")
        if name and (path == name or path.startswith(name + "/")):
            return place
    return None


@dataclass
class LeftOut:
    """What wasn't checked in full, so that a report can say so."""

    excluded: dict[str, list[str]] = field(default_factory=dict)  # each setting, and the files it covers
    supplied: dict[str, list[str]] = field(default_factory=dict)
    unread: dict[str, str] = field(default_factory=dict)  # each file, and why
    not_opened: list[str] = field(default_factory=list)  # data files, and kinds of file no check reads
    folders: set[str] = field(default_factory=set)  # skipped because of their name, such as build
    ignored: list[str] = field(default_factory=list)  # by git, so not part of what it would share
    unparsed: list[str] = field(default_factory=list)  # places with SQL the parser can't read
    history: list[str] = field(default_factory=list)  # kinds of file whose git history wasn't searched

    @property
    def unknown(self) -> list[str]:
        """Files of the author's own that couldn't be read, so nobody knows what they hold."""
        # A file such as .DS_Store, with no ending and no text in it, is a program's own.
        return sorted(
            path for path, why in self.unread.items()
            if why not in KNOWN_NOT_READ and path not in self.supplied_files
            and (Path(path).suffix or why not in NOT_TEXT)
        )  # fmt: skip

    @property
    def excluded_files(self) -> set[str]:
        return {path for files in self.excluded.values() for path in files}

    @property
    def supplied_files(self) -> set[str]:
        """Without the ones that were excluded too, so no file is counted twice."""
        return {path for files in self.supplied.values() for path in files} - self.excluded_files


def strings_in(value: object) -> Iterator[str]:
    """Every piece of text in a notebook's saved output, as a reader would see it."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list | dict):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings_in(item)


def plain_line_ends(text: str) -> str:
    """Windows and old Mac line endings as plain ones, so every check counts the same lines."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


@dataclass
class SourceFile:
    """One text file, with its lines numbered from 1."""

    path: str
    text: str
    cell: int = 0
    outputs: str = ""
    whole: str = ""  # a notebook cell with its commands such as !curl, which the other checks don't read

    @cached_property
    def lines(self) -> list[str]:
        return lines_of(self.text)

    @cached_property
    def suffix(self) -> str:
        return Path(self.path).suffix.lower()

    @cached_property
    def name(self) -> str:
        return Path(self.path).name

    @cached_property
    def folder(self) -> str:
        parent = str(Path(self.path).parent)
        return "" if parent == "." else parent

    @cached_property
    def label(self) -> str:
        return f"{self.path} (cell {self.cell})" if self.cell else self.path

    @cached_property
    def is_test(self) -> bool:
        parts = Path(self.path).parts
        return "tests" in parts or "test" in parts or self.name.startswith(("test_", "check_"))

    def line_of(self, offset: int) -> int:
        """Turn a position in the text into a line number."""
        return self.text.count("\n", 0, offset) + 1

    def line(self, number: int) -> str:
        return self.lines[number - 1] if 0 < number <= len(self.lines) else ""

    @cached_property
    def secret_lines(self) -> frozenset[int]:
        """Lines that may hold a password, so they're never quoted."""
        return hidden_lines(self.text)

    @cached_property
    def secret_values(self) -> SecretValues:
        return secret_values(self.lines, self.secret_lines)

    def quote(self, excerpt: str, line: int = 0) -> str:
        """What a report may show of this excerpt from the file."""
        return quote(excerpt, self.text, self.secret_lines, line, self.secret_values)


@dataclass
class Project:
    """A read-only view of the project folder."""

    root: Path
    excluded: tuple[str, ...] = ()
    supplied: tuple[str, ...] = SUPPLIED_FOLDERS
    paths: list[str] = field(default_factory=list)
    files: list[SourceFile] = field(default_factory=list)
    cells: list[SourceFile] = field(default_factory=list)
    left_out: LeftOut = field(default_factory=LeftOut)
    git_problems: list[str] = field(default_factory=list)
    git_failed: bool = False  # git couldn't be used, so nobody knows what the history holds

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        listed = self._list_paths()
        known = sorted({*listed, *self.left_out.unread})
        for place in self.excluded:
            self.left_out.excluded[place] = [path for path in known if covering(path, [place])]
        excluded = self.left_out.excluded_files
        self.left_out.unread = {path: why for path, why in self.left_out.unread.items() if path not in excluded}
        self.paths = [path for path in listed if path not in excluded]
        for path in self.paths:
            self._read(path)
        for place in self.supplied:
            covered = [path for path in known if covering(path, [place])]
            if covered or place not in SUPPLIED_FOLDERS:
                self.left_out.supplied[place] = covered

    # -- listing -----------------------------------------------------------

    @cached_property
    def has_git(self) -> bool:
        return not self.no_git

    @cached_property
    def has_commits(self) -> bool:
        """Whether there's a history to read. A damaged one is noted, so it isn't taken for a new project."""
        if self.git("rev-list", "--all", "--max-count=1"):
            return True
        # A new project knows its branch, and a download that was cut off doesn't.
        if not self.git("symbolic-ref", "HEAD"):
            self.git_problems.append("the history is damaged, or its download stopped halfway")
        return False

    def branch_facts(self) -> list[str]:
        """What somebody who downloads the main branch would miss, for the reviewer. Nothing here is a finding."""
        if not self.has_git or not self.has_commits:
            return []
        shape = "--format=%(refname)%09%(symref)%09%(HEAD)"
        listed = self.git("for-each-ref", shape, "refs/heads", "refs/remotes/origin")
        refs = [line.split("\t") for line in listed.splitlines()]
        here = next((name for name, _, mark in refs if mark == "*"), "")
        names = [name for name, points_to, _ in refs if not points_to]
        # The branch that people get when they clone it, or the usual names when this copy doesn't say.
        usual = [f"refs/{place}/{name}" for name in ("main", "master") for place in ("remotes/origin", "heads")]
        cloned = [points_to for name, points_to, _ in refs if name == "refs/remotes/origin/HEAD"]
        main = next((name for name in [*cloned, *usual] if name in names), "")
        if not here or not main:
            return ["The open branch or the main branch isn't known, so they weren't compared."]
        ahead = self.git("rev-list", "--count", f"{main}..{here}", "--").strip() or "an unknown number of"
        short = [name.removeprefix("refs/heads/").removeprefix("refs/remotes/") for name in (here, main)]
        return [
            f"Commits on the open branch, {short[0]}, that aren't on the main branch, {short[1]}: {ahead}.",
            "This is what this copy knows. A merge made online shows only after the next download from there.",
        ]

    @cached_property
    def no_git(self) -> str:
        """Why the git history isn't read. Only the top folder of a repository has one that's all its own."""
        top = self.git("rev-parse", "--show-toplevel").strip()
        if top and Path(top).resolve() == self.root:
            return ""
        if (self.root / ".git").exists():
            self.git_failed = True
            if top:
                self.git_problems.append("this repository's settings say that its files are in another folder")
            return "git can't read this project, so its history wasn't searched"
        self.git_failed = False
        self.git_problems.clear()  # there was nothing to read
        if top:
            return "this folder is only part of a git repository, so its history wasn't read. Check the whole one"
        return "the project isn't a git repository, so its history can't be read"

    def git_files(self, *options: str) -> list[str]:
        """Paths that git lists. A name that isn't valid text is kept exact, so its file can still be opened."""
        return [path for path in self.git("ls-files", "-z", *options, errors="surrogateescape").split("\0") if path]

    def git_log_with_text(self, *arguments: str, most: int) -> str:
        """The git history with every text file's lines, whatever the project's own attributes say, newest first.

        A line in .gitattributes can mark code as binary, which would hide it. So git is given an empty folder to read
        attributes from. Where that isn't possible, every file is shown as text, which is slow for large binary ones.
        """
        version = tuple(int(number) for number in re.findall(r"\d+", self.git("version"))[:2])
        inside = self.root / self.git("rev-parse", "--git-path", "info/attributes").strip()
        if version < EMPTY_ATTRIBUTES_SINCE or (inside.is_file() and inside.stat().st_size):
            return self.git("log", "--text", *arguments, errors="surrogateescape", most=most)
        empty = self.git("hash-object", "-t", "tree", os.devnull).strip()
        return self.git("log", *arguments, errors="surrogateescape", attributes=empty, most=most)

    def git(self, *arguments: str, errors: str = "replace", attributes: str = "", most: int = 0) -> str:
        """Run a read-only git command. A failure is noted, so it isn't mistaken for "nothing found".

        With `most`, only that many bytes are read, because a long history could fill the computer's memory.
        """
        # A repository's own settings can name programs for git to start, so those settings are turned off.
        settings = (
            "core.fsmonitor=false", "core.quotepath=false", "log.showSignature=false",
            "log.showRoot=true", "core.bigFileThreshold=512m",
            f"core.attributesFile={os.devnull}",
        )  # fmt: skip
        command = ["git", *(part for setting in settings for part in ("-c", setting)), *arguments]
        environment = {
            **os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull,
        }  # fmt: skip
        if attributes:
            environment["GIT_ATTR_SOURCE"] = attributes
        try:
            if most:
                return self._first_part(command, environment, most).decode("utf-8", errors)
            result = subprocess.run(
                command, cwd=self.root, env=environment, capture_output=True, timeout=GIT_TIMEOUT_SECONDS,
                check=False,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as error:
            why = f"git {arguments[0]}: {type(error).__name__}"
            self.git_problems.append("git isn't installed" if isinstance(error, FileNotFoundError) else why)
            self.git_failed = True
            return ""
        if result.returncode != 0:
            self.git_problems.append(f"git {arguments[0]} stopped with an error")
            self.git_failed = True
            return ""
        return result.stdout.decode("utf-8", errors)

    def _first_part(self, command: list[str], environment: dict[str, str], most: int) -> bytes:
        """What git writes, up to a size and a time. Whatever is missing is noted."""
        with subprocess.Popen(
            command, cwd=self.root, env=environment, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as process:  # fmt: skip
            slow = threading.Timer(GIT_TIMEOUT_SECONDS, process.kill)
            slow.start()
            try:
                written = process.stdout.read(most + 1)
                if len(written) > most:
                    process.kill()
            finally:
                slow.cancel()
        if len(written) > most or process.returncode < 0:
            self.git_problems.append("the history is very long, so only the newest part was searched for secrets")
        elif process.returncode != 0:
            self.git_problems.append("git log stopped with an error")
            self.git_failed = True
        return written[:most]

    def _list_paths(self) -> list[str]:
        if self.has_git:
            found = {path.rstrip("/") for path in self.git_files("--cached", "--others", "--exclude-standard")}
            self.left_out.ignored = self.git_files("--others", "--ignored", "--exclude-standard", "--directory")
        else:
            found = set()
            for folder, subfolders, names in os.walk(self.root, onerror=self._cannot_open):
                inside = Path(folder).relative_to(self.root)
                self.left_out.folders.update(
                    (inside / name).as_posix() for name in subfolders if name in SKIPPED_FOLDERS - {".git"}
                )
                subfolders[:] = [name for name in subfolders if name not in SKIPPED_FOLDERS]
                links = [name for name in subfolders if (Path(folder) / name).is_symlink()]
                found.update((inside / name).as_posix() for name in [*names, *links])
        usual = []
        for path in sorted(found):
            parts = Path(path).parts
            if skipped := next((n for n, name in enumerate(parts[:-1], 1) if name in SKIPPED_FOLDERS), 0):
                self.left_out.folders.add("/".join(parts[:skipped]))
            elif why := self._not_a_file(self.root / path):
                self.left_out.unread[path] = why
            else:
                usual.append(path)
        return usual

    def _not_a_file(self, full: Path) -> str:
        """Why this can't be opened as a file, or nothing when it can."""
        try:
            mode = full.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            if full.is_symlink():
                return "a link to something that doesn't exist"
            return "git tracks it, but it's missing from the folder"
        except OSError:
            return "it can't be opened"
        if stat.S_ISDIR(mode):
            return "a link to a folder, or a repository of its own"
        return "" if stat.S_ISREG(mode) else "it isn't an ordinary file"

    def _cannot_open(self, error: OSError) -> None:
        path = Path(error.filename or self.root).relative_to(self.root).as_posix()
        self.left_out.unread[path] = "the folder can't be opened"

    @cached_property
    def tracked(self) -> set[str]:
        """Files git has committed or staged. Without git, every file counts."""
        if not self.has_git:
            return set(self.paths)
        return set(self.git_files())

    @cached_property
    def folders(self) -> set[str]:
        return {parent.as_posix() for path in self.paths for parent in Path(path).parents} - {"."}

    # -- reading -----------------------------------------------------------

    def _read(self, path: str) -> None:
        full = self.root / path
        suffix = full.suffix.lower()
        is_private = full.name == ".env" or re.fullmatch(r"\.env\.(local|prod|dev|test)", full.name)
        if suffix in DATA_SUFFIXES or suffix not in TEXT_SUFFIXES or is_private:
            self.left_out.not_opened.append(path)
            return
        # A link could lead outside the project, so it is listed but never followed.
        if full.is_symlink() or not full.resolve().is_relative_to(self.root):
            self.left_out.unread[path] = A_LINK
            return
        try:
            if full.stat().st_size > MAX_TEXT_BYTES:
                self.left_out.unread[path] = f"larger than {MAX_TEXT_BYTES // 1_000_000} MB"
                return
            text = plain_line_ends(full.read_bytes().decode("utf-8-sig"))
        except (OSError, UnicodeDecodeError) as error:
            self.left_out.unread[path] = "it can't be opened" if isinstance(error, OSError) else NOT_TEXT[1]
            return
        if "\0" in text:
            self.left_out.unread[path] = NOT_TEXT[0]
            return
        if suffix == ".ipynb":
            self._read_notebook(path, text)
        else:
            self.files.append(SourceFile(path, text))

    def _read_notebook(self, path: str, text: str) -> None:
        try:
            cells = json.loads(text)["cells"]
            for number, cell in enumerate(cells, 1):
                source = plain_line_ends("".join(cell.get("source", [])))
                if cell.get("cell_type") != "code":
                    # Notes aren't code, but they can still hold a password or an email address.
                    self.cells.append(SourceFile(path, "", cell=number, outputs=source))
                    continue
                # Notebook commands such as %pip or !ls are not Python; blank them but keep line numbers.
                whole, source = source, re.sub(r"(?m)^\s*[%!].*$", "", source)
                outputs = "\n".join(strings_in(cell.get("outputs", [])))
                self.cells.append(SourceFile(path, source, cell=number, outputs=outputs, whole=whole))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, MemoryError):
            self.left_out.unread[path] = "the notebook is damaged"

    @cached_property
    def secret_values(self) -> SecretValues:
        """Every value in the project that could be a password, to hide in what a reviewer writes."""
        known = [file.secret_values for file in [*self.files, *self.cells]]
        known += [secret_values(lines_of(cell.outputs), hidden_lines(cell.outputs)) for cell in self.cells]
        return SecretValues(
            frozenset().union(*(item.unusual for item in known)), frozenset().union(*(item.ordinary for item in known))
        )

    # -- views used by the checks --------------------------------------------

    def is_supplied(self, path: str) -> bool:
        """Files handed out with the lab aren't the author's work."""
        return covering(path, self.supplied) is not None

    def _own(self, suffixes: tuple[str, ...]) -> list[SourceFile]:
        return [file for file in self.files if file.suffix in suffixes and not self.is_supplied(file.path)]

    @cached_property
    def python(self) -> list[SourceFile]:
        return self._own((".py",)) + [cell for cell in self.cells if not self.is_supplied(cell.path)]

    @cached_property
    def sql(self) -> list[SourceFile]:
        return self._own((".sql",))

    @cached_property
    def shell(self) -> list[SourceFile]:
        scripts = self._own((".sh", ".bash"))
        return scripts + [file for file in self._own(("",)) if file.text.startswith("#!") and "sh" in file.line(1)]

    @cached_property
    def documents(self) -> list[SourceFile]:
        """Written documents: Markdown, and text files that aren't saved output or package lists."""
        saved = ("evidence", "results", "output", "logs", "samples")
        texts = [
            file for file in self._own((".txt",))
            if not file.name.startswith(("requirements", "constraints"))
            and not set(saved) & set(Path(file.path).parts)
        ]  # fmt: skip
        plain = [
            file for file in self._own(("",)) if not file.name.startswith(".") and re.match(r"\s*#+ \S", file.text)
        ]
        return self._own((".md",)) + texts + plain

    @cached_property
    def packs(self) -> set[str]:
        """The tools this project uses that have their own rules."""
        used = set()
        if any(file.name in ("dbt_project.yml", "dbt_project.yaml") for file in self.files):
            used.add("dbt")
        if any(re.search(r"(?m)^\s*(?:from|import)\s+airflow\b", file.text) for file in self.python):
            used.add("Airflow")
        if any(Path(path).suffix.lower() in POWER_BI_SUFFIXES for path in self.paths):
            used.add("Power BI")
        if any(WORKFLOW.fullmatch(path) for path in self.paths):
            used.add("GitHub Actions")
        return used

    @cached_property
    def workflows(self) -> list[SourceFile]:
        return [file for file in self._own((".yml", ".yaml")) if WORKFLOW.fullmatch(file.path)]

    @cached_property
    def compose(self) -> list[SourceFile]:
        return [file for file in self._own((".yml", ".yaml")) if "compose" in file.name.lower()]

    @cached_property
    def dockerfiles(self) -> list[SourceFile]:
        return [file for file in self.files if "dockerfile" in file.name.lower()]

    @cached_property
    def readme(self) -> SourceFile | None:
        return next((file for file in self.files if file.path.lower() in ("readme.md", "readme.txt", "readme")), None)

    def find(self, name: str) -> SourceFile | None:
        return next((file for file in self.files if file.path == name), None)
