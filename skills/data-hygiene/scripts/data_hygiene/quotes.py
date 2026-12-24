"""Check that text quoted from a project is really there, so nothing in a review can be invented."""

import re

from .project import Project, SourceFile, covering
from .redact import redact_note
from .wording import one_line, without_password

NEARBY_LINES = 5
SHORTEST_QUOTE = 4


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def source_of(project: Project, path: str) -> SourceFile | None:
    """The file, or a notebook's cells joined together."""
    cells = [cell for cell in project.cells if cell.path == path]
    if cells:
        return SourceFile(path, "\n".join(f"{cell.text}\n{cell.outputs}" for cell in cells), cell=1)
    return project.find(path)


def said(project: Project, value: object) -> str:
    """What a reviewer wrote, on one line and without the project's passwords."""
    return one_line(redact_note(str(value or ""), project.secret_values))


def said_place(project: Project, place: object) -> str:
    """A place a reviewer named. The name of a real file is shown as it is, even one such as token_loader.py."""
    place = str(place or "")
    path = re.sub(r"(?: \(cell \d+\))?(?::\d+)?$", "", place)
    if path in project.paths or path in project.left_out.excluded_files:
        return one_line(without_password(place))
    return said(project, place)


def quote_problem(project: Project, path: str, line: int, quote: str) -> str:
    """Say what's wrong with a quoted reference, or return nothing when it holds up."""
    shown = said_place(project, path)
    if place := covering(path, project.excluded):
        return f"'{shown}' is left out by the exclude setting '{one_line(without_password(place))}'"
    if path not in project.paths:
        return f"there is no file called '{shown}'"
    file = source_of(project, path)
    if file is None:
        return f"'{shown}' can't be read as text, so the quote can't be checked"
    wanted = squash(quote)
    if len(wanted) < SHORTEST_QUOTE:
        return "it needs a quote from the file"
    if file.cell:  # line numbers restart in each cell
        return "" if wanted in squash(file.text) else f"the quote isn't in {shown}"
    if not 0 < line <= max(len(file.lines), 1):
        return f"{shown} has {len(file.lines)} lines, so there is no line {line}"
    length = quote.strip().count("\n") + 1
    nearby = file.lines[max(0, line - 1 - NEARBY_LINES) : line + length + NEARBY_LINES]
    if wanted in squash("\n".join(nearby)):
        return ""
    return f"the quote isn't near line {line} of {shown}"
