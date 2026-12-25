"""Checks on whether a pipeline is tested, and whether a failed check stops it."""

import ast
import re
from collections.abc import Iterator

from ..code_tree import walk
from ..model import Finding
from ..project import Project, SourceFile
from .airflow import dag_files, tasks
from .dbt import all_tests, dbt_projects
from .python_code import called, is_one_off, nodes, parse
from .registry import by_file, check

ENOUGH_FUNCTIONS = 5  # fewer than this is a short script, where one careful run can be enough
MAKES_SAMPLES = re.compile(r"(?i)fake|mock|generat|sample|seed|simulat")
TEST_FILE = re.compile(r"(?i)(?:^|/)(?:tests?|spec)/|(?:^|/)(?:test|check)_[^/]*$|_tests?\.\w+$")
CHECKING_TOOLS = re.compile(r"\b(?:great_expectations|soda|pandera|pydeequ|chispa)\b")
LOADS_DAGS = re.compile(r"DagBag|import_errors|\.test\(|airflow\s+dags\s+(?:list|test|report)|python3?\s+\S*dags/|(?m:^\s*(?:from|import)\s+\S*dags?\b)|import_module|run_path|get_dag\(")
SKIPS = re.compile(r"(?:^|\.)(?:skip|xfail)$|^(?:skip|skipTest)$")
RUNS_CHECKS = re.compile(r"(?:^|\.)(?:run_checkpoint|validate|validate_expectation_suite)$|(?:checkpoint|validation\w*|validator)\.run$", re.I)
ACTS_ON_RESULT = re.compile(r"\bsuccess\b|assert_no_checks|has_check_fails|has_checks_warn|get_exit_code|raise_on_|assert_success")


@check("COR-22")
def code_without_tests(project: Project) -> Iterator[Finding]:
    if any(TEST_FILE.search(path) and path.endswith((".py", ".sql", ".ipynb")) for path in project.paths):
        return
    if any(all_tests(entry) for dbt in dbt_projects(project) for _, entry in dbt.described(project).values()):
        return
    if any(CHECKING_TOOLS.search(file.text) for file in project.python):
        return
    counts: dict[str, int] = {}
    for file in project.python:
        tree = parse(file)
        if tree and not file.cell and not is_one_off(file):
            counts[file.path] = sum(isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) for node in walk(tree))
    if sum(counts.values()) >= ENOUGH_FUNCTIONS:
        # Code that makes up sample data matters least, so name it only when there's nothing else.
        most = max(sorted(counts), key=lambda path: (not MAKES_SAMPLES.search(path), counts[path]))
        message = f"No test checks any of this project's {sum(counts.values())} functions. Start with this file"
        yield Finding("COR-22", most, 0, message, "", "certain")


@check("COR-23")
def tests_skipped_silently(project: Project) -> Iterator[Finding]:
    found = []
    for file in project.python:
        tree = parse(file)
        if tree is None or not TEST_FILE.search(file.path):
            continue
        calls = {id(node.func): node for node in walk(tree) if isinstance(node, ast.Call)}
        for node in walk(tree):
            marks = node.decorator_list if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else ()
            uses = [mark for mark in marks if SKIPS.search(called(mark))]
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and SKIPS.search(called(node.value)):
                uses.append(node.value)
            for use in uses:
                if not has_reason(calls.get(id(use), use)):
                    message = "This test is skipped, and nothing says why"
                    line = use.lineno
                    found.append(Finding("COR-23", file.path, line, message, file.line(line).strip()[:90], "certain"))
    yield from by_file(found)


def has_reason(use: ast.AST) -> bool:
    if not isinstance(use, ast.Call):
        return False
    given = [*use.args, *(word.value for word in use.keywords if word.arg in ("reason", "msg"))]
    return any(not isinstance(item, ast.Constant) or (isinstance(item.value, str) and item.value.strip()) for item in given)


@check("DQ-18")
def failed_checks_ignored(project: Project) -> Iterator[Finding]:
    """A data check that only records its result lets bad data carry on."""
    found = []
    tools = {file.label: ("great_expectations" in file.text, "soda" in file.text) for file in project.python}
    for file, node in nodes(project, ast.Call):
        name = called(node)
        expectations, soda = tools[file.label]
        if expectations and RUNS_CHECKS.search(name) or soda and name == "scan.execute":
            if not ACTS_ON_RESULT.search(file.text) and not file.is_test:
                message = "The result of this data check is never looked at, so bad data carries on"
                found.append(Finding("DQ-18", file.label, node.lineno, message, name))
        elif name.endswith("Operator"):
            for word in node.keywords:
                if word.arg == "fail_task_on_validation_failure" and isinstance(word.value, ast.Constant) and not word.value.value:
                    message = "This task succeeds even when the data check fails"
                    found.append(Finding("DQ-18", file.label, word.value.lineno, message, word.arg, "certain"))
    yield from by_file(found)


@check("AIR-13")
def dags_never_loaded_in_a_test(project: Project) -> Iterator[Finding]:
    dags = dag_files(project)
    places = [file for file in [*project.python, *project.shell] if TEST_FILE.search(file.path)]
    places += [file for file in project.files if file.path.startswith(".github/") or file.name in ("Makefile", "justfile")]
    if dags and not any(LOADS_DAGS.search(file.text) for file in places):
        message = "No test loads the DAGs, so a mistake that stops them loading is only found in Airflow itself"
        yield Finding("AIR-13", dags[0].path, 0, message, "", "likely")


def task_scopes(file: SourceFile) -> Iterator[tuple[str, ast.AST]]:
    """The code of each task: its own function, or the settings of its operator."""
    tree = parse(file)
    functions = {node.name: node for node in walk(tree) if isinstance(node, ast.FunctionDef)}
    for node, name, _ in tasks(file):
        yield name, node
        for word in node.keywords if isinstance(node, ast.Call) else ():
            if word.arg == "python_callable" and isinstance(word.value, ast.Name) and word.value.id in functions:
                yield name, functions[word.value.id]


@check("AIR-14")
def files_shared_on_one_machine(project: Project) -> Iterator[Finding]:
    found = []
    for file in dag_files(project):
        shared = {
            node.targets[0].id: node.value.value
            for node in parse(file).body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        }  # fmt: skip
        users: dict[str, dict[str, int]] = {}
        for name, scope in task_scopes(file):
            for node in walk(scope):
                text = shared.get(node.id, "") if isinstance(node, ast.Name) else getattr(node, "value", "")
                for path in re.findall(r"(?<![\w/])/tmp/[\w./-]*\w", text) if isinstance(text, str) else ():
                    users.setdefault(path, {}).setdefault(name, node.lineno)
        for path, names in users.items():
            if len(names) > 1:
                line = max(names.values())
                message = f"{len(names)} tasks share {path}, which another machine or a restarted container won't have"
                found.append(Finding("AIR-14", file.path, line, message, file.line(line).strip()[:90]))
    yield from by_file(found)
