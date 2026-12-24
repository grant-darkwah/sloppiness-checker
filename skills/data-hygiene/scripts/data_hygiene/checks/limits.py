"""Checks on speed, limits and unfinished code. They are reported, but don't change the marks."""

import ast
import re
from collections.abc import Iterator

from ..model import Finding
from ..project import Project, SourceFile
from .evidence import composes
from .python_code import EXPLORING, called, nodes
from .registry import by_file, check

# Steps that leave only a few rows, so bringing the answer back is fine.
MADE_SMALL = re.compile(
    r"(?i)\b(?:groupby|group by|agg|limit|count|sum|min|max|distinct|describe|show|first|take|head|having)\b"
    r"|\.(?:files|snapshots|refs|history|partitions|manifests)\b"
)
READS_ALL = re.compile(r"\b(?:table|read|sql|parquet|csv|load)\b")
MEMORY_LIMIT = re.compile(r"(?m)^\s*(?:mem_limit|memory)\s*:")
EXTENDS = re.compile(r"(?m)^\s*extends:[ \t]*(?:([\w.-]+)|\n(?:\s+file:.*\n)?\s+service:\s*([\w.-]+))")


def uses_spark(file: SourceFile) -> bool:
    if "_uses_spark" not in file.__dict__:  # asked again for every call in the file
        file.__dict__["_uses_spark"] = re.search(r"\bpyspark\b|\bspark\.", file.text) is not None
    return file.__dict__["_uses_spark"]


@check("PERF-02")
def data_pulled_into_memory(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Call):
        if not isinstance(node.func, ast.Attribute) or node.func.attr not in ("collect", "toPandas") or node.args:
            continue
        if not uses_spark(file) or file.is_test or EXPLORING.search(file.path):
            continue
        source = ast.unparse(node.func.value)
        if MADE_SMALL.search(source):
            continue
        # When the data comes from a variable, its size can't be seen from here.
        clear = READS_ALL.search(source) and node.func.attr == "toPandas"
        message = f"{node.func.attr}() brings every row into one machine's memory"
        found.append(
            Finding(
                "PERF-02", file.label, node.lineno, message, file.line(node.lineno).strip()[:90],
                "likely" if clear else "possible", "" if clear else "medium",
            )
        )  # fmt: skip
    yield from by_file(found)


@check("PERF-03")
def row_by_row_functions(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.FunctionDef, ast.Call):
        if not uses_spark(file) or file.is_test:
            continue
        marks = node.decorator_list if isinstance(node, ast.FunctionDef) else [node]
        if any(re.search(r"(?:^|\.)udf(?:\.register)?$", called(mark)) for mark in marks):
            message = "Spark runs this Python function one row at a time, so check for a built-in function that does it"
            found.append(
                Finding("PERF-03", file.label, node.lineno, message, file.line(node.lineno).strip()[:90], "possible")
            )
    unique = {(f.path, f.line): f for f in found}
    yield from by_file(unique.values())


def services(file: SourceFile) -> Iterator[tuple[str, int, str]]:
    """Each service in a compose file: its name, line and text."""
    inside, name, start, indent, body = False, "", 0, 0, []
    for number, line in enumerate([*file.lines, "end:"], 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        depth = len(line) - len(line.lstrip())
        if depth == 0:
            if name:
                yield name, start, "\n".join(body)
            inside, name, indent = line.startswith("services:"), "", 0
        elif inside and (not indent or depth == indent):
            if name:
                yield name, start, "\n".join(body)
            indent, name, start, body = depth, line.strip().split(":")[0], number, [line]
        elif name:
            body.append(line)


def shared_block(file: SourceFile, name: str) -> str:
    """The text of a block that services borrow with *name."""
    match = re.search(rf"(?m)^(\s*)\S.*&{re.escape(name)}\b.*\n((?:\1[ \t]+.*\n|\s*\n)*)", file.text + "\n")
    return match[2] if match else ""


@check("PERF-06")
def containers_without_limits(project: Project) -> Iterator[Finding]:
    # Docker merges these files, so a limit in one of them counts, even in a file the lab supplied.
    limited, copies, unlimited = set(), {}, []
    for file in composes(project):
        for name, line, body in services(file):
            borrowed = "".join(shared_block(file, alias) for alias in re.findall(r"\*([\w-]+)", body))
            if MEMORY_LIMIT.search(body + "\n" + borrowed):
                limited.add(name)
            elif not project.is_supplied(file.path):
                unlimited.append((file.path, name, line))
            if source := EXTENDS.search(body):
                copies[name] = source[1] or source[2]
    for name, source in copies.items():
        if source in limited:
            limited.add(name)
    for path in dict.fromkeys(path for path, _, _ in unlimited):
        lacking = [(name, line) for where, name, line in unlimited if where == path and name not in limited]
        if lacking:
            count = "1 container has" if len(lacking) == 1 else f"{len(lacking)} containers have"
            listed = ", ".join(name for name, _ in lacking[:5])
            message = f"{count} no memory limit: {listed}"
            yield Finding("PERF-06", path, lacking[0][1], message, listed, "certain")


def is_unfinished(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    body = function.body[1:] if ast.get_docstring(function) else function.body
    return all(
        isinstance(part, ast.Pass)
        or (isinstance(part, ast.Expr) and isinstance(part.value, ast.Constant) and part.value.value is ...)
        or (isinstance(part, ast.Raise) and part.exc is not None and "NotImplementedError" in ast.unparse(part.exc))
        for part in body
    )


@check("SLOP-01")
def empty_functions(project: Project) -> Iterator[Finding]:
    # A class built on another may have to switch a function off, or leave it for others to fill in.
    allowed = {
        id(part) for _, node in nodes(project, ast.ClassDef) if node.bases or node.keywords for part in node.body
    }
    found = []
    for file, node in nodes(project, ast.FunctionDef, ast.AsyncFunctionDef):
        if file.is_test or id(node) in allowed or node.decorator_list or not is_unfinished(node):
            continue
        message = f"The function '{node.name}' does nothing"
        found.append(
            Finding("SLOP-01", file.label, node.lineno, message, file.line(node.lineno).strip()[:90], "certain")
        )
    yield from by_file(found)
