"""Check that text quoted from a project is really there, so nothing in a review can be invented."""

import re

from .project import Project, SourceFile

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


def lines_near(file: SourceFile, line: int, quote: str) -> str:
    """The part of the file a quote should come from. Line numbers restart in each cell, so a notebook gives it all."""
    if file.cell:
        return file.text
    length = quote.strip().count("\n") + 1
    return "\n".join(file.lines[max(0, line - 1 - NEARBY_LINES) : line + length + NEARBY_LINES])


def quote_problem(project: Project, path: str, line: int, quote: str) -> str:
    """Say what's wrong with a quoted reference, or return nothing when it holds up."""
    if path not in project.paths:
        return f"there is no file called '{path}'"
    file = source_of(project, path)
    if file is None:
        return f"'{path}' can't be read as text, so the quote can't be checked"
    wanted = squash(quote)
    if len(wanted) < SHORTEST_QUOTE:
        return "it needs a quote from the file"
    if file.cell:  # line numbers restart in each cell
        return "" if wanted in squash(file.text) else f"the quote isn't in {path}"
    if not 0 < line <= max(len(file.lines), 1):
        return f"{path} has {len(file.lines)} lines, so there is no line {line}"
    if wanted in squash(lines_near(file, line, quote)):
        return ""
    return f"the quote isn't near line {line} of {path}"
