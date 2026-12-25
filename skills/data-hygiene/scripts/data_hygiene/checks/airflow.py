"""Checks on Airflow DAG files. They are read, never imported or run."""

import ast
import re
from collections.abc import Iterator

from ..code_tree import walk
from ..model import Finding
from ..project import Project, SourceFile
from .python_code import called, keywords, parse
from .registry import by_file, check

SLOW_AT_IMPORT = re.compile(
    r"(?:^|\.)(?:connect|create_engine|read_csv|read_sql|read_parquet|urlopen|get_connection|get_conn|get_records"
    r"|get_pandas_df)$|^(?:requests|httpx)\.\w+$|^Variable\.get$|^open$"
)
NOW = re.compile(r"(?:^|\.)(?:now|today|utcnow)$")
HIDDEN_FAILURE = re.compile(
    r"(?i)\bdbt\b[\"'}]*\s+(?:--\S+\s+)*(?:build|run|test|seed|snapshot|source|freshness)\b"
    r"[^\n;]*?(?:\|\|\s*(?:true|:|exit\s+0|echo)|;\s*(?:true|exit\s+0)\b)"
)
# Names Airflow 3 took out. A DAG that uses one doesn't load, or fails when it runs.
REMOVED = re.compile(
    r"\bschedule_interval\s*=|\bexecution_date\b|\b(?:next_ds|prev_ds|tomorrow_ds|yesterday_ds)(?:_nodash)?\b"
    r"|\bdays_ago\b|\bprovide_context\b|\bSubDagOperator\b|\bsla\s*=|\bsla_miss_callback\b"
)


def dag_files(project: Project) -> list[SourceFile]:
    """The project's own files that define a DAG."""
    if "_dag_files" not in project.__dict__:
        project.__dict__["_dag_files"] = [file for file in project.python if defines_dag(file)]
    return project.__dict__["_dag_files"]


def defines_dag(file: SourceFile) -> bool:
    tree = parse(file)
    if tree is None or file.is_test or "airflow" not in file.text:
        return False
    return any(is_dag_call(node) or is_dag_function(node) for node in walk(tree))


def is_dag_call(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and called(node).rsplit(".", 1)[-1] in ("DAG", "dag")


def is_dag_function(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef) and any(
        called(mark) in ("dag", "DAG") or called(mark).endswith(".dag") for mark in node.decorator_list
    )


def dag_calls(file: SourceFile) -> list[ast.Call]:
    return [node for node in walk(parse(file)) if is_dag_call(node)]


def shared_settings(project: Project, file: SourceFile) -> list[SourceFile]:
    """The file, and any of the project's own modules it imports, where default settings may live."""
    names = set()
    for node in walk(parse(file)):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update({node.module.rsplit(".", 1)[-1], *(alias.name for alias in node.names)})
        elif isinstance(node, ast.Import):
            names.update(alias.name.rsplit(".", 1)[-1] for alias in node.names)
    return [file, *(other for other in project.python if other is not file and other.name.removesuffix(".py") in names)]


def set_for_all(project: Project, file: SourceFile, *names: str) -> bool:
    """Whether a setting applies to every task: in default_args, on the DAG, or in Airflow's own settings."""
    for source in shared_settings(project, file):
        for node in walk(parse(source) or ast.Module([], [])):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value in names and not is_off(value):
                        return True
            elif isinstance(node, ast.Call) and (is_dag_call(node) or called(node) == "dict"):
                if any(word.arg in names and not is_off(word.value) for word in node.keywords):
                    return True
    known = project.__dict__.setdefault("_airflow_defaults", {})
    if names not in known:
        everywhere = re.compile(rf"AIRFLOW__\w+__DEFAULT_(?:TASK_)?(?:{'|'.join(name.upper() for name in names)})\b")
        known[names] = any("AIRFLOW__" in file.text and everywhere.search(file.text) for file in project.files)
    return known[names]


def is_off(value: ast.AST) -> bool:
    return isinstance(value, ast.Constant) and value.value in (0, None, False)


DOES_NOTHING = ("DummyOperator", "EmptyOperator")


def tasks(file: SourceFile) -> Iterator[tuple[ast.AST, str, ast.Call | None]]:
    """Every task that does something: (where it is, its name, the call holding its settings)."""
    for node in walk(parse(file)):
        if isinstance(node, ast.Call) and called(node).rsplit(".", 1)[-1] in DOES_NOTHING:
            continue
        if isinstance(node, ast.Call) and called(node).endswith(("Operator", "Sensor")):
            named = next(
                (w.value.value for w in node.keywords if w.arg == "task_id" and isinstance(w.value, ast.Constant)), ""
            )
            yield node, str(named or called(node)), node
        elif isinstance(node, ast.FunctionDef):
            for mark in node.decorator_list:
                if called(mark) == "task" or called(mark).startswith("task."):
                    yield node, node.name, mark if isinstance(mark, ast.Call) else None


def tasks_without(project: Project, file: SourceFile, *names: str) -> list[tuple[ast.AST, str]]:
    if set_for_all(project, file, *names):
        return []
    lacking = []
    for node, name, settings in tasks(file):
        chosen = [word for word in settings.keywords if word.arg in names] if settings else []
        if not any(not is_off(word.value) for word in chosen):
            lacking.append((node, name))
    return lacking


def report(rule: str, file: SourceFile, lacking: list[tuple[ast.AST, str]], problem: str) -> Iterator[Finding]:
    if lacking:
        listed = ", ".join(name for _, name in lacking[:4])
        count = "1 task has" if len(lacking) == 1 else f"{len(lacking)} tasks have"
        message = f"{count} no {problem}: {listed}"
        yield Finding(rule, file.path, lacking[0][0].lineno, message, listed, "certain")


@check("AIR-01")
def tasks_without_retries(project: Project) -> Iterator[Finding]:
    for file in dag_files(project):
        yield from report("AIR-01", file, tasks_without(project, file, "retries"), "retries")


@check("AIR-02")
def failures_nobody_hears(project: Project) -> Iterator[Finding]:
    for file in dag_files(project):
        lacking = tasks_without(project, file, "on_failure_callback", "email_on_failure")
        yield from report("AIR-02", file, lacking, "alert when they fail")


@check("AIR-03")
def dates_from_the_clock(project: Project) -> Iterator[Finding]:
    found = []
    for file in dag_files(project):
        tree = parse(file)
        # A time kept only to say when something happened doesn't choose the data.
        only_notes = {
            id(part)
            for node in walk(tree)
            if isinstance(node, ast.Assign | ast.keyword)
            and re.search(r"(?i)(?:_at|_time|started|finished)$", assigned_name(node))
            for part in walk(node.value)
        }
        for node in walk(tree):
            text = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""
            from_clock = isinstance(node, ast.Call) and NOW.search(called(node)) and id(node) not in only_notes
            if from_clock or re.search(r"\$\(date\b|`date\b", text):
                message = "The date comes from the clock, not the run, so a backfill would process the wrong day"
                found.append(Finding("AIR-03", file.path, node.lineno, message, file.line(node.lineno).strip()[:90]))
    yield from by_file(found)


def assigned_name(node: ast.AST) -> str:
    if isinstance(node, ast.keyword):
        return node.arg or ""
    return ast.unparse(node.targets[0])


@check("AIR-04")
def work_while_loading(project: Project) -> Iterator[Finding]:
    """Airflow reads DAG files again and again, so anything outside a task runs each time."""
    found = []
    for file in dag_files(project):
        waiting = list(parse(file).body)
        while waiting:
            node = waiting.pop()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
                if is_dag_function(node):
                    waiting += node.body
                continue
            if isinstance(node, ast.Call) and SLOW_AT_IMPORT.search(called(node)):
                message = f"{called(node)} runs every time Airflow reads this file, not only when the DAG runs"
                found.append(
                    Finding("AIR-04", file.path, node.lineno, message, file.line(node.lineno).strip()[:90], "certain")
                )
            waiting += ast.iter_child_nodes(node)
    yield from by_file(sorted(found, key=lambda f: (f.path, f.line)))


@check("AIR-05")
def tasks_without_time_limit(project: Project) -> Iterator[Finding]:
    for file in dag_files(project):
        lacking = tasks_without(project, file, "execution_timeout", "dagrun_timeout")
        yield from report("AIR-05", file, lacking, "time limit")


@check("AIR-06", "AIR-07")
def unclear_schedule(project: Project) -> Iterator[Finding]:
    one_run = any(re.search(r"AIRFLOW__CORE__MAX_ACTIVE_RUNS_PER_DAG\W+1\b", f.text) for f in project.files)
    for file in dag_files(project):
        for node in dag_calls(file):
            if None in {word.arg for word in node.keywords}:
                continue  # settings passed with ** can't be seen here
            given = keywords(node)
            start = next((word.value for word in node.keywords if word.arg == "start_date"), None)
            zoned = start is None or re.search(r"tz|timezone|pendulum", ast.unparse(start))
            problems = []
            if not given & {"schedule", "schedule_interval", "timetable"}:
                problems.append("no schedule, so it only runs by hand")
            if "catchup" not in given:
                problems.append("catchup isn't set, so what happens to missed days depends on the Airflow version")
            planned = next((word.value for word in node.keywords if word.arg == "schedule"), None)
            by_hand = isinstance(planned, ast.Constant) and planned.value is None
            if not zoned and not by_hand:
                problems.append("start_date has no time zone, so the schedule runs in UTC")
            if problems:
                message = "This DAG's schedule isn't clear: " + "; ".join(problems)
                evidence = file.line(node.lineno).strip()[:90]
                yield Finding("AIR-06", file.path, node.lineno, message, evidence, "certain")
            if "max_active_runs" not in given and not one_run:
                message = "Nothing stops two runs of this DAG writing to the same tables at once"
                yield Finding("AIR-07", file.path, node.lineno, message, file.line(node.lineno).strip()[:90], "likely")


@check("AIR-08")
def failures_hidden(project: Project) -> Iterator[Finding]:
    found = []
    for file in [*project.python, *project.shell]:
        for match in HIDDEN_FAILURE.finditer(file.text):
            line = file.line_of(match.start())
            if not file.line(line).lstrip().startswith("#"):
                message = "This command reports success even when dbt fails, so no alert is sent"
                found.append(Finding("AIR-08", file.path, line, message, file.line(line).strip()[:90], "certain"))
    yield from by_file(found)


@check("AIR-09")
def removed_in_airflow_3(project: Project) -> Iterator[Finding]:
    version = re.compile(r"(?i)airflow(?:_version)?\S{0,40}?[:=~]+-?\s*['\"]?(\d+)\.\d")
    versions = {
        int(match[1])
        for file in project.files
        if file.suffix in ("", ".yml", ".yaml", ".txt", ".toml", ".env", ".example")
        for match in version.finditer(file.text)
    }
    if versions and max(versions) < 3:
        return
    found = []
    for file in dag_files(project):
        for match in REMOVED.finditer(file.text):
            line = file.line_of(match.start())
            if file.line(line).lstrip().startswith("#"):
                continue
            name = match[0].strip(" =")
            sure = "certain" if versions else "possible"
            message = f"'{name}' was removed in Airflow 3"
            found.append(Finding("AIR-09", file.path, line, message, file.line(line).strip()[:90], sure))
    yield from by_file(found)
