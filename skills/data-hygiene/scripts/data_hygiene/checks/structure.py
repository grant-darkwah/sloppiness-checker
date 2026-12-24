"""Checks on how the project is laid out."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import combinations

from ..model import Finding
from ..project import Project, SourceFile
from .registry import check

TREE_LINE = re.compile(
    r"^(?P<lead>[\s│|]*)(?:├|└|\+|`)[─-]{1,3}\s*(?P<name>[^\s#←(]+(?: [^\s#←(]+)*?)\s*(?:$|\s{2,}|\s+[#←(].*|\s+[-–—]\s.*)"
)
MIN_COPY_LINES = 12
COPY_SIMILARITY = 0.7
CONTAINED = 0.8
# Names here are normally ignored by git, so the tree may list them without the file being shared.
LOCAL_ONLY = {".env", ".venv", "venv", "data", "output", "logs", "node_modules", "__pycache__", ".git"}


def tree_entries(file: SourceFile) -> Iterator[tuple[int, str, bool]]:
    """Yield (line, path, is a folder) for each entry of a drawn folder tree."""
    parents: list[tuple[int, str]] = []
    for number, line in enumerate(file.lines, 1):
        match = TREE_LINE.match(line)
        if not match:
            if line.strip().startswith("```"):
                parents = []
            continue
        depth = len(match["lead"].replace("\t", "    "))
        name = match["name"].strip()
        while parents and parents[-1][0] >= depth:
            parents.pop()
        path = "/".join([parent for _, parent in parents] + [name.rstrip("/")])
        yield number, path, name.endswith("/")
        parents.append((depth, name.rstrip("/")))


@check("STR-01")
def tree_matches_files(project: Project) -> Iterator[Finding]:
    readme = project.readme
    entries = list(tree_entries(readme)) if readme else []
    known = {*project.paths, *project.folders}
    missing, empty = [], []
    for number, path, is_folder in entries:
        parts = path.split("/")
        if "..." in path or "…" in path or "*" in path or LOCAL_ONLY & set(parts) or "<" in path:
            continue
        # The tree may start inside a top folder, so match on the end of the path too.
        if path in known or any(item.endswith("/" + path) for item in known):
            continue
        on_disk = project.root / path
        is_empty = is_folder and on_disk.is_dir()
        (empty if is_empty else missing).append((number, path))
    if missing:
        listed = ", ".join(path for _, path in missing[:5])
        message = f"{len(missing)} of {len(entries)} entries in the README's folder tree don't exist: {listed}"
        yield Finding("STR-01", readme.path, missing[0][0], message, readme.line(missing[0][0]).strip(), "certain")
    if empty:
        listed = ", ".join(path for _, path in empty[:5])
        message = f"The README lists folders with nothing shared in them: {listed}"
        yield Finding("STR-01", readme.path, empty[0][0], message, readme.line(empty[0][0]).strip(), "certain")


def meaningful_lines(file: SourceFile) -> list[str]:
    mark = "--" if file.suffix == ".sql" else "#"
    lines = (re.sub(r"\s+", " ", line).strip() for line in file.lines)
    return [line for line in lines if line and not line.startswith(mark)]


def shingles(file: SourceFile) -> set[tuple[str, ...]]:
    """Every run of five words, ignoring comments, table prefixes and quoted values."""
    text = " ".join(meaningful_lines(file))
    if file.suffix == ".sql":
        text = re.sub(r"\b\w+\.(?=\w)", "", text)
        text = re.sub(r"'[^']*'", "'value'", text)
    words = re.findall(r"\w+|[^\w\s]", text.lower())
    return {tuple(words[i : i + 5]) for i in range(len(words) - 4)}


def sharing_pairs(group: list[tuple[SourceFile, set]]) -> Iterator[tuple[tuple, tuple, int]]:
    """Pairs of files with text in common, and how much. An index avoids comparing every file with every other."""
    places = defaultdict(list)
    for position, (_, words) in enumerate(group):
        for run in words:
            places[run].append(position)
    shared = Counter(pair for positions in places.values() for pair in combinations(positions, 2))
    for (first, second), count in sorted(shared.items()):
        yield group[first], group[second], count


@check("STR-02")
def near_copies(project: Project) -> Iterator[Finding]:
    """Files that share most of their text. A supplied file may be the original, but is never reported."""
    groups = defaultdict(list)
    supplied = [file for file in project.files if project.is_supplied(file.path)]
    for file in [*supplied, *project.sql, *project.python, *project.shell]:
        if file.suffix in (".sql", ".py", ".sh") and not file.cell and len(meaningful_lines(file)) >= MIN_COPY_LINES:
            groups[file.suffix].append((file, shingles(file)))
    for group in groups.values():
        reported = set()
        for (first, one), (second, other), shared in sharing_pairs(group):
            if second.path in reported or project.is_supplied(second.path):
                continue
            similarity = shared / (len(one) + len(other) - shared)
            if similarity >= COPY_SIMILARITY:
                message = f"About {int(similarity * 100)}% the same as {first.path}"
            elif shared / len(other) >= CONTAINED:
                message = f"About {int(shared / len(other) * 100)}% of this file is also in {first.path}"
            else:
                continue
            if second.path not in reported:
                reported.add(second.path)
                yield Finding("STR-02", second.path, 1, message, f"copy of {first.path}", "certain")


@check("STR-11")
def unlinked_documents(project: Project) -> Iterator[Finding]:
    readme = project.readme
    if not readme:
        return
    linked = readme.text
    # A linked index page can point to the rest.
    waiting = [file for file in project.documents if file.name.lower() == "readme.md" and file is not readme]
    while reached := [
        file for file in waiting if file.path in linked or f"{file.folder.rsplit('/', 1)[-1]}/" in linked
    ]:
        linked += "".join(file.text for file in reached)
        waiting = [file for file in waiting if file not in reached]
    deliverables = [
        file for file in project.documents
        if file is not readme and file.suffix == ".md" and file.name.lower() not in ("readme.md", "agents.md", "claude.md", "changelog.md")
        and (file.folder == "" or re.search(r"(?:^|/)(?:docs|deliverables)(?:/|$)", file.folder))
    ]  # fmt: skip
    missing = [
        file.path
        for file in deliverables
        if file.name not in linked and file.folder.rsplit("/", 1)[-1] + "/" not in linked
    ]
    if missing:
        listed = ", ".join(missing[:5])
        message = f"{len(missing)} documents aren't linked or mentioned in the README: {listed}"
        yield Finding("STR-11", readme.path, 0, message, listed, "likely")


@check("READ-03")
def file_name_styles(project: Project) -> Iterator[Finding]:
    folders = defaultdict(list)
    for path in project.paths:
        folder, _, name = path.rpartition("/")
        stem, dot, suffix = name.partition(".")
        if " " in name and not project.is_supplied(path) and len(folders["spaces"]) < 20:
            folders["spaces"].append(path)
        if dot and stem and suffix in ("md", "sql", "txt", "sh", "csv") and stem.lower() != "readme":
            folders[(folder, suffix)].append((path, stem))
    spaces = folders.pop("spaces", [])
    if spaces:
        message = f"{len(spaces)} file names contain a space"
        yield Finding("READ-03", spaces[0], 0, message, spaces[0], "certain")
    for (folder, suffix), items in folders.items():
        if project.is_supplied(folder + "/"):
            continue
        styles = {}
        for path, stem in items:
            words = re.sub(r"^(?:q?\d+[-_]?|ADR[-_]\d+[-_]?)", "", stem)
            if "-" in stem and "_" in stem:
                styles[path] = "mixed"
            elif "-" in words or "_" in words:
                styles[path] = "hyphens" if "-" in words else "underscores"
        counts = Counter(styles.values())
        if len(counts) > 1 and len(styles) > 2:
            usual = counts.most_common(1)[0][0]
            odd = sorted(path for path, style in styles.items() if style != usual)
            message = f"Most .{suffix} names here use {usual}, but {len(odd)} don't"
            yield Finding("READ-03", odd[0], 0, message, ", ".join(odd[:4]), "certain")


@check("REP-10")
def copies_that_need_a_folder(project: Project) -> Iterator[Finding]:
    for file in project.sql:
        match = re.search(r"(?im)^\s*\\copy\b.*\bFROM\s+'(?!/)([^']+)'", file.text)
        if match and not (
            project.readme
            and re.search(r"(?i)from the (?:project|repository|repo) root|working directory", project.readme.text)
        ):
            line = file.line_of(match.start(1))
            message = f"'{match[1]}' only loads from one folder, and the README doesn't say which"
            yield Finding("REP-10", file.path, line, message, file.line(line).strip()[:80], "likely")
