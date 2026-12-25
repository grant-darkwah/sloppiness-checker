"""Checks on written documents: is it complete, current and readable?"""

import re
from collections import Counter
from collections.abc import Iterator

from ..model import Finding
from ..project import Project, SourceFile
from .registry import by_file, check

FENCE = re.compile(r"^(?P<indent>\s*)(?P<marks>`{3,}(?=[^`]*$)|~{3,})(?P<kind>.*)$")


def code_blocks(file: SourceFile) -> tuple[set[int], int]:
    """The lines inside code blocks, and the first line of a block that's never closed (or 0)."""
    inside, opened, start, unclosed = set(), None, 0, 0
    for number, line in enumerate(file.lines, 1):
        fence = FENCE.match(line)
        if fence and opened is None:
            opened, start = fence, number
        elif fence and fence["marks"].startswith(opened["marks"]) and not fence["kind"].strip():
            # Marks that are much further in belong to an example inside the block.
            if len(fence["indent"]) <= len(opened["indent"]) + 3:
                inside.add(number)
                opened = None
                continue
        elif fence and fence["marks"] == opened["marks"] and fence["indent"] == opened["indent"]:
            unclosed, opened, start = unclosed or start, fence, number  # a second block starts before the first ends
        if opened is not None:
            inside.add(number)
    return inside, unclosed or (start if opened is not None else 0)


def prose(file: SourceFile) -> Iterator[tuple[int, str]]:
    """Lines outside code blocks."""
    inside, _ = code_blocks(file)
    yield from ((number, line) for number, line in enumerate(file.lines, 1) if number not in inside)


def is_template(file: SourceFile) -> bool:
    return "template" in file.name.lower()


@check("READ-01")
def conflict_markers(project: Project) -> Iterator[Finding]:
    for file in project.files:
        if "<<<<<<< " not in file.text:
            continue
        starts = [n for n, line in enumerate(file.lines, 1) if re.match(r"<{7} \S", line)]
        if starts and re.search(r"(?m)^>{7} \S", file.text):
            yield Finding(
                "READ-01",
                file.path,
                starts[0],
                "An unresolved merge conflict was committed",
                "<<<<<<<",
                "certain",
            )


@check("READ-02")
def placeholders(project: Project) -> Iterator[Finding]:
    pattern = re.compile(
        r"(?i)lorem ipsum|\byour[-_ ](?:name|project|repo|username|company)[-_ ]?(?:here)?\b(?=[^a-z]|$)|\binsert .{3,30} here\b"
        r"|\[(?:your|insert|add) [^\]]+\](?!\()|\bYYYY-MM-DD\b"
    )
    caps = re.compile(r"(?<![\w$])<[A-Z][A-Z0-9_ -]{2,}>")
    found = []
    for file in project.documents:
        if is_template(file):
            continue
        for number, line in enumerate(file.lines, 1):
            match = caps.search(line) or pattern.search(line)
            # <DATE> inside a longer command shows how to use it.
            if match and not re.search(rf"`[^`]*\s[^`]*{re.escape(match[0])}|`[^`]*{re.escape(match[0])}[^`]*\s", line):
                sure = "certain" if caps.search(line) else "possible"
                found.append(
                    Finding(
                        "READ-02",
                        file.path,
                        number,
                        f"Placeholder left in: {match[0]}",
                        line.strip()[:90],
                        sure,
                    )
                )
        if re.search(r"(?i)short-slug|untitled|new[-_ ]?file|copy of|\(\d\)", file.name):
            found.append(
                Finding("READ-02", file.path, 0, "The file name itself is a placeholder", file.name, "certain")
            )
    yield from by_file(found)


@check("READ-09")
def numbering(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.documents:
        if file.suffix != ".md":
            continue
        headings: dict[tuple[int, str], int] = {}
        previous: dict[int, int] = {}
        for number, line in prose(file):
            heading = re.match(r"(#+)\s+(\d+(?:\.\d+)*)[.):]?\s", line)
            if heading:
                key = (len(heading[1]), heading[2])
                if key in headings and "." not in heading[2]:
                    message = f"Two headings are numbered {heading[2]} (also line {headings[key]})"
                    found.append(Finding("READ-09", file.path, number, message, line.strip()[:90], "certain"))
                headings.setdefault(key, number)
            if line.startswith("#"):
                previous.clear()
                if headings and not heading and line.startswith("# "):
                    headings.clear()
            item = re.match(r"(\s*)(\d+)[.)]\s+\S", line)
            if item:
                depth, value = len(item[1]), int(item[2])
                last = previous.get(depth)
                # Markdown allows 1, 1, 1; anything else should count up by one.
                if last is not None and value not in (last + 1, 1):
                    message = f"The list jumps from {last} to {value}"
                    found.append(Finding("READ-09", file.path, number, message, line.strip()[:90], "likely"))
                elif last is None and value > 1 and not found and not file.line(number - 1).strip():
                    message = f"This list starts at {value}"
                    found.append(Finding("READ-09", file.path, number, message, line.strip()[:90], "possible"))
                previous[depth] = value
    yield from by_file(found)


def table_rows(file: SourceFile) -> Iterator[list[tuple[int, list[str]]]]:
    """Each table as a list of (line number, cells)."""
    table: list[tuple[int, list[str]]] = []
    for number, line in [*prose(file), (0, "")]:
        if line.strip().startswith("|"):
            text = re.sub(r"`[^`]*`", lambda m: m[0].replace("|", " "), line.strip()).replace("\\|", " ")
            table.append((number, [cell.strip() for cell in text.removeprefix("|").removesuffix("|").split("|")]))
        elif table:
            if len(table) > 2 and set("".join(table[1][1])) <= set(":- "):
                yield table
            table = []


@check("READ-10")
def unfinished_tables(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.documents:
        if is_template(file):
            continue
        for table in table_rows(file):
            width = len(table[0][1])
            # A column left blank in several rows is usually a choice, such as "no change" on starting rows.
            blanks = Counter(i for _, cells in table[2:] for i, cell in enumerate(cells) if not cell)
            for number, cells in table[2:]:
                line = file.line(number).strip()
                if len(cells) != width or not line.endswith("|"):
                    message = f"This row has {len(cells)} cells but the header has {width}"
                    found.append(Finding("READ-10", file.path, number, message, line[:90], "certain"))
                elif any(not cell and blanks[i] == 1 for i, cell in enumerate(cells) if i):
                    found.append(
                        Finding(
                            "READ-10",
                            file.path,
                            number,
                            "This table row has an empty cell",
                            line[:90],
                            "likely",
                        )
                    )
    yield from by_file(found)


@check("READ-11")
def stray_spaces(project: Project) -> Iterator[Finding]:
    found = []
    for file in [*project.python, *project.sql, *project.shell, *project.documents]:
        for number, line in enumerate(file.lines, 1):
            # Two spaces at the end of a Markdown line are a deliberate line break.
            trailing = line != line.rstrip() and not (file.suffix == ".md" and line.endswith("  ") and line.strip())
            if trailing:
                found.append(Finding("READ-11", file.label, number, "Spaces at the end of the line", "", "certain"))
        limit = 2 if file.suffix == ".py" else 1
        run = re.search(r"\n(?:[ \t]*\n){" + str(limit + 1) + r",}(?=\S)", file.text)
        if run and file.suffix == ".md":
            line = file.line_of(run.start()) + 1
            found.append(Finding("READ-11", file.label, line, "Repeated blank lines", "", "certain"))
        if file.suffix == ".md" and re.match(r"\s*\n\s*#", file.text):
            found.append(Finding("READ-11", file.label, 1, "Blank line before the title", "", "certain"))
    yield from by_file(found)


@check("READ-12")
def leftovers(project: Project) -> Iterator[Finding]:
    marker = re.compile(r"(?:#|--|//|<!--)\s*(TODO|FIXME|XXX|HACK)\b")
    debug = re.compile(r"^\s*(?:breakpoint\(\)|import pdb|pdb\.set_trace\(\))")
    code_like = re.compile(
        r"^(?:[\w.\[\]\"']+\s*=\s*[^=\s]|(?:from \w+ )?import \w|def \w+\(|for \w+ in .*:$|if .*:$|return\b|[\w.]+\(.*\)\s*;?$"
        r"|(?:SELECT|INSERT INTO|UPDATE|DELETE FROM|CREATE|DROP|ALTER)\s+[\w*(].*(?:;|,|\w)$)"
    )
    found = []
    for file in [*project.python, *project.sql, *project.shell]:
        run: list[int] = []
        for number, line in enumerate([*file.lines, ""], 1):
            if marker.search(line):
                found.append(
                    Finding("READ-12", file.label, number, "Unfinished work marker", line.strip()[:90], "certain")
                )
            if file.suffix == ".py" and debug.match(line):
                found.append(
                    Finding("READ-12", file.label, number, "Debugging code left in", line.strip()[:90], "certain")
                )
            comment = re.match(r"\s*(?:#|--)\s?(.*)", line)
            text = comment[1] if comment else ""
            # Usage examples such as "psql -f load.sql" are helpful, so only real code counts.
            if comment and code_like.match(text.strip()):
                run.append(number)
                continue
            if len(run) >= 3:
                found.append(
                    Finding(
                        "READ-12",
                        file.label,
                        run[0],
                        "Commented-out code",
                        file.line(run[0]).strip()[:90],
                        "likely",
                    )
                )
            run = []
    yield from by_file(found)


@check("DOC-02")
def cut_off_documents(project: Project) -> Iterator[Finding]:
    for file in project.documents:
        _, unclosed = code_blocks(file)
        if unclosed:
            yield Finding("DOC-02", file.path, unclosed, "A code block is opened but never closed", "", "certain")
            continue
        last = next((line.strip() for line in reversed(file.lines) if line.strip()), "")
        is_prose = len(last.split()) > 6 and not re.match(r"[|#>`\-*=+<!\[]|\d+[.)]", last)
        if is_prose and re.search(r"[a-z,(]$", last):
            yield Finding(
                "DOC-02",
                file.path,
                len(file.lines),
                "The document ends in the middle of a sentence",
                last[-90:],
                "likely",
            )


@check("DOC-03")
def old_status_lines(project: Project) -> Iterator[Finding]:
    pattern = re.compile(
        r"(?i)\b(?:validation|benchmarks?|execution|testing|tests?|results?|review|screenshots?|status:?)\s+(?:is\s|are\s|still\s)*pending\b"
        r"|\bto be (?:completed|added|confirmed) (?:later|soon|here|once|after)\b|\bcoming soon\b|\bTBD\b|\bTBC\b"
        r"|\bwill be (?:added|completed) (?:later|soon)\b|\b(?:work|still) in progress\b|\bnot yet (?:run|tested|written|implemented)\b"
    )
    found = []
    for file in project.documents:
        if is_template(file):
            continue
        for number, line in prose(file):
            if pattern.search(line):
                message = "This says the work isn't finished: check it's still true"
                found.append(Finding("DOC-03", file.path, number, message, line.strip()[:110], "likely"))
    yield from by_file(found)


NEARLY_THE_SAME = 0.8  # the share of four-word runs two paragraphs have in common


@check("DOC-04")
def repeated_paragraphs(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.documents:
        seen: dict[str, int] = {}
        earlier: dict[tuple[str, ...], list[tuple[int, set]]] = {}  # the paragraphs that hold the same numbers
        for number, line in prose(file):
            text = re.sub(r"\W+", " ", line).strip().lower()[:160]
            if len(text) < 80 or line.strip().startswith("|"):
                continue
            if text in seen:
                message = f"This paragraph repeats line {seen[text]}"
                found.append(Finding("DOC-04", file.path, number, message, line.strip()[:90], "certain"))
            else:
                words = re.findall(r"\w+", line.lower())
                runs = {tuple(words[i : i + 4]) for i in range(len(words) - 3)}
                # Lines that differ in a number are usually results, not copies.
                alike = earlier.setdefault(tuple(re.findall(r"\d+", line)), [])
                for first, others in alike:
                    if len(runs & others) >= NEARLY_THE_SAME * len(runs | others):
                        message = f"This paragraph is almost the same as line {first}"
                        found.append(Finding("DOC-04", file.path, number, message, line.strip()[:90], "likely"))
                        break
                alike.append((number, runs))
            seen.setdefault(text, number)
    yield from by_file(found)
