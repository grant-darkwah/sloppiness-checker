"""Checks on Python code, reading its structure and never running it."""

import ast
import re
import warnings
from collections import defaultdict
from collections.abc import Iterator
from itertools import chain

from ..code_tree import walk
from ..model import Finding
from ..project import Project, SourceFile
from .registry import by_file, check

MONEY_NAME = re.compile(r"(?i)price|amount|total|balance|cost|revenue|spend|salary|fee|charge|discount|tax\b|paid")
CHECK_CALL = re.compile(r"(?i)^(?:check|passed|report|record|expect|verify|assert_\w+|ok|result)$")
LOG_CALLS = {"exception", "error", "warning", "critical", "info", "debug", "log", "print", "fail", "say"}
SKIPPED_NAMES = {"i", "j", "k", "n", "_", "x", "y", "e", "f"}
OPENING_CALLS = {"connect", "create_engine", "getOrCreate", "read_csv", "read_parquet", "read_sql", "urlopen"}
COLUMN_LIMIT = 90
CAN_BE_DESCRIBED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


# One-off work and tests, where rules about production code don't apply.
EXPLORING = re.compile(r"(?i)experiment|explor|investigat|notebook|analysis|(?:^|/)tests?/")


def parse(file: SourceFile) -> ast.Module | None:
    """Parse once per file. Code that can't be read is reported by unreadable_code."""
    if "_tree" not in file.__dict__:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                file.__dict__["_tree"] = ast.parse(file.text)
        except (SyntaxError, ValueError, RecursionError):
            file.__dict__["_tree"] = None
    return file.__dict__["_tree"]


def nodes(project: Project, *kinds: type) -> Iterator[tuple[SourceFile, ast.AST]]:
    """Every node of these kinds, in the order Python lists them. Files are walked once and sorted by kind."""
    for file in project.python:
        tree = parse(file)
        if tree is None:
            continue
        if "_nodes" not in file.__dict__:
            by_kind = defaultdict(list)
            for position, node in enumerate(walk(tree)):
                by_kind[type(node)].append((position, node))
            file.__dict__["_nodes"] = by_kind
        by_kind = file.__dict__["_nodes"]
        chosen = [by_kind[kind] for kind in by_kind if issubclass(kind, kinds)]
        for _, node in chosen[0] if len(chosen) == 1 else sorted(chain(*chosen), key=lambda item: item[0]):
            yield file, node


def is_one_off(file: SourceFile) -> bool:
    return EXPLORING.search(file.path) is not None and not file.is_test


def docstring_lines(file: SourceFile) -> set[int]:
    """Lines that belong to a description at the top of a file, class or function."""
    tree = parse(file)
    lines = set()
    for node in walk(tree) if tree else ():
        if isinstance(node, CAN_BE_DESCRIBED) and ast.get_docstring(node):
            lines.update(range(node.body[0].lineno, node.body[0].end_lineno + 1))
    return lines


def called(node: ast.AST) -> str:
    """The full name of what a call calls, such as datetime.now."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{called(node.value)}.{node.attr}"
    if not isinstance(node, ast.Call):
        return ""
    if "_called" not in node.__dict__:  # kept, because many checks ask for each call
        node._called = called(node.func)
    return node._called


def keywords(node: ast.Call) -> set[str]:
    return {keyword.arg for keyword in node.keywords if keyword.arg}


def finding(
    rule: str, file: SourceFile, node: ast.AST, message: str, confidence: str = "likely", risk: str = ""
) -> Finding:
    evidence = file.line(node.lineno).strip()[:COLUMN_LIMIT]
    return Finding(rule, file.label, node.lineno, message, evidence, confidence, risk)


def has_comment(file: SourceFile, line: int) -> bool:
    return "#" in file.line(line) or file.line(line - 1).strip().startswith("#")


def is_true(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


# -- correctness -------------------------------------------------------------


@check("COR-03")
def tests_that_cannot_fail(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Assert, ast.Call, ast.FunctionDef):
        if isinstance(node, ast.Assert):
            constant = isinstance(node.test, ast.Constant) and bool(node.test.value)
            if constant or (isinstance(node.test, ast.Tuple) and node.test.elts):
                yield finding("COR-03", file, node, "This assertion is always true", "certain")
        elif isinstance(node, ast.Call):
            name = called(node).rsplit(".", 1)[-1]
            if CHECK_CALL.match(name) and len(node.args) > 1 and is_true(node.args[-1]) and file.is_test:
                yield finding("COR-03", file, node, f"{name}(..., True) passes whatever the result is", "certain")
        elif node.name.startswith("test_") and file.is_test:
            parts = walk(node)
            words = {type(part).__name__ for part in parts}
            calls = [called(part).rsplit(".", 1)[-1] for part in parts if isinstance(part, ast.Call)]
            checks = any(re.match(r"(?i)assert|raises|fail|check|expect|verify|warns", name) for name in calls)
            stops = any("check" in keywords(part) for part in parts if isinstance(part, ast.Call))
            if not words & {"Assert", "Raise"} and not checks and not stops:
                yield finding("COR-03", file, node, f"{node.name} checks nothing", "certain")


@check("COR-04")
def unexplained_tolerances(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Compare):
        limit = node.comparators[0]
        measures = isinstance(node.left, ast.Call) and called(node.left) in ("abs", "math.fabs")
        is_limit = isinstance(limit, ast.Constant) and isinstance(limit.value, float) and 0 < limit.value < 1
        if measures and is_limit and not has_comment(file, node.lineno):
            yield finding("COR-04", file, node, f"The tolerance {limit.value} has no explanation", "certain")


@check("COR-08")
def money_as_float(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Call):
        if called(node) == "float" and node.args and not file.is_test:
            source = ast.unparse(node.args[0])
            if MONEY_NAME.search(source):
                found.append(
                    finding("COR-08", file, node, "Money is converted to floating point", "possible", "medium")
                )
    yield from by_file(found)


@check("COR-10")
def times_without_zone(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Call):
        name = called(node)
        naive_now = name.endswith("datetime.now") and not node.args and not node.keywords
        if naive_now or name.endswith(("datetime.utcnow", "datetime.utcfromtimestamp")):
            found.append(finding("COR-10", file, node, f"{name}() has no time zone", "certain"))
    yield from by_file(found)


@check("COR-20")
def fragile_tests(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Call, ast.Assign):
        # A shared helper that moves to the project folder on purpose isn't a test that leaks.
        if not file.is_test or not file.name.startswith(("test_", "check_")):
            continue
        if isinstance(node, ast.Call) and called(node) == "os.chdir":
            found.append(finding("COR-20", file, node, "The test changes the working folder for everything after it"))
        elif isinstance(node, ast.Assign) and any(ast.unparse(t) in ("sys.stdout", "sys.stderr") for t in node.targets):
            found.append(
                finding("COR-20", file, node, "The test replaces the program's output for everything after it")
            )
    yield from by_file(found)


# -- reliability -------------------------------------------------------------


@check("REL-01")
def appended_writes(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Call):
        if file.is_test:
            continue
        name = called(node).rsplit(".", 1)[-1]
        values = [arg.value for arg in node.args if isinstance(arg, ast.Constant)]
        options = {k.arg: k.value.value for k in node.keywords if isinstance(k.value, ast.Constant)}
        appends = (name == "mode" and "append" in values) or options.get("if_exists") == "append"
        if appends and not re.search(
            r"(?i)overwrite|drop_?duplicates|delete from|truncate|on conflict|merge into", file.text
        ):
            yield finding("REL-01", file, node, "This adds rows on every run, and nothing here removes old ones")


@check("REL-06")
def files_opened_without_a_check(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Call):
        first = node.args[0] if node.args else None
        if is_one_off(file):
            continue
        if called(node) == "json.load" and isinstance(first, ast.Call) and called(first) == "open":
            target = ast.unparse(first.args[0]) if first.args else ""
            if not re.search(
                rf"exists\({re.escape(target)}\)|FileNotFoundError|{re.escape(target)}\.(?:exists|is_file)",
                file.text,
            ):
                yield finding("REL-06", file, node, f"No check that {target} exists before reading it", "certain")


def is_quiet(handler: ast.ExceptHandler) -> bool:
    """True when the handler neither re-raises, logs, returns a value, nor uses the error."""
    for node in walk(ast.Module(body=handler.body, type_ignores=[])):
        if isinstance(node, ast.Raise) or (handler.name and isinstance(node, ast.Name) and node.id == handler.name):
            return False
        if isinstance(node, ast.Call) and called(node).rsplit(".", 1)[-1] in LOG_CALLS:
            return False
    return True


def tries_in_turn(project: Project) -> set[int]:
    """Handlers in a loop that tries one option after another, such as date formats, until one works."""
    found = set()
    for _, loop in nodes(project, ast.For):
        for part in walk(loop):
            if isinstance(part, ast.Try) and any(isinstance(item, ast.Return | ast.Break) for item in part.body):
                found.update(id(handler) for handler in part.handlers)
    return found


@check("REL-13")
def swallowed_errors(project: Project) -> Iterator[Finding]:
    expected = tries_in_turn(project)
    for file, node in nodes(project, ast.ExceptHandler):
        kind = ast.unparse(node.type) if node.type else ""
        broad = kind in ("", "Exception", "BaseException")
        only_pass = all(isinstance(part, ast.Pass) for part in node.body)
        if broad and is_quiet(node):
            yield finding("REL-13", file, node, "Any error at all is caught here and hidden", "certain")
        elif (
            only_pass
            and id(node) not in expected
            and not has_comment(file, node.lineno)
            and not has_comment(file, node.body[0].lineno)
        ):
            yield finding("REL-13", file, node, f"{kind} is ignored with no explanation", "likely", "medium")
    for file, node in nodes(project, ast.Raise):
        if isinstance(node.exc, ast.Call) and called(node.exc) == "Exception":
            yield finding(
                "REL-13",
                file,
                node,
                "A plain Exception gives callers nothing specific to catch",
                "certain",
                "low",
            )


@check("REL-14")
def calls_without_timeout(project: Project) -> Iterator[Finding]:
    pattern = re.compile(r"^(?:requests|httpx)\.(?:get|post|put|patch|delete|head|request)$|(?:^|\.)urlopen$")
    for file, node in nodes(project, ast.Call):
        spread = any(keyword.arg is None for keyword in node.keywords)
        if pattern.search(called(node)) and "timeout" not in keywords(node) and not spread:
            yield finding("REL-14", file, node, f"{called(node)} has no timeout", "certain")


@check("REL-19")
def jobs_that_only_print(project: Project) -> Iterator[Finding]:
    """Pipeline modules that other code imports, but that report through print."""
    names = imported_modules(project)
    found = []
    for file, node in nodes(project, ast.Call):
        if called(node) != "print" or file.is_test or EXPLORING.search(file.path) or "logging" in file.text:
            continue
        module = file.path.removesuffix(".py").replace("/", ".")
        if any(module == name or module.endswith(f".{name}") for name in names):
            found.append(finding("REL-19", file, node, "Shared code prints instead of logging", "possible", "low"))
    yield from by_file(found)


@check("REL-20")
def unchecked_arguments(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Subscript):
        index = node.slice
        numbered = isinstance(index, ast.Constant) and isinstance(index.value, int) and index.value > 0
        if not numbered or ast.unparse(node.value) != "sys.argv":
            continue
        if not re.search(r"len\(sys\.argv\)|argparse|IndexError|(?:Usage|usage):", file.text):
            yield finding(
                "REL-20",
                file,
                node,
                f"Argument {index.value} is used without checking it was given",
                "certain",
            )


# -- data quality and governance ---------------------------------------------


@check("DQ-09")
def guessed_types(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Call):
        name = called(node).rsplit(".", 1)[-1]
        options = {k.arg: getattr(k.value, "value", None) for k in node.keywords}
        values = [str(getattr(arg, "value", "")).lower() for arg in node.args]
        spark_guess = options.get("inferSchema") in (True, "true") or (
            name == "option" and values[:2] == ["inferschema", "true"]
        )
        if spark_guess:
            found.append(finding("DQ-09", file, node, "Spark guesses the column types", "certain"))
        elif (
            name == "read_csv"
            and not {"dtype", "schema", "schema_overrides", "names"} & set(options)
            and not file.is_test
        ):
            if called(node).startswith(("pd.", "pandas.", "pl.")):
                found.append(finding("DQ-09", file, node, "read_csv guesses the column types", "likely", "low"))
    yield from by_file(found)


@check("GOV-07")
def sql_built_from_values(project: Project) -> Iterator[Finding]:
    """Values joined into a query, rather than passed separately."""
    found = list(joined_values(project))
    yield from (item for item in found if item.confidence == "likely")
    yield from by_file(item for item in found if item.confidence != "likely")


def joined_values(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Call):
        if (
            called(node).rsplit(".", 1)[-1] not in ("execute", "executemany", "read_sql", "read_sql_query")
            or not node.args
        ):
            continue
        query = node.args[0]
        if isinstance(query, ast.JoinedStr):
            before = ""
            for part in query.values:
                if isinstance(part, ast.Constant):
                    before = str(part.value)
                    continue
                name = ast.unparse(part.value)
                if name.isupper():  # a constant in the code, not outside input
                    continue
                # In a one-off experiment the value comes from the person running it.
                in_quotes = before.count("'") % 2 == 1 and not is_one_off(file)
                message = f"'{name}' is joined into the SQL text"
                yield finding(
                    "GOV-07",
                    file,
                    node,
                    message,
                    "likely" if in_quotes else "possible",
                    "" if in_quotes else "medium",
                )
                break
        elif isinstance(query, ast.BinOp) and isinstance(query.op, ast.Mod | ast.Add):
            if any(isinstance(part, ast.Constant) and isinstance(part.value, str) for part in walk(query)):
                names = [part.id for part in walk(query) if isinstance(part, ast.Name) and not part.id.isupper()]
                if names:
                    yield finding("GOV-07", file, node, f"'{names[0]}' is joined into the SQL text", "likely")


# -- structure ---------------------------------------------------------------


def imported_modules(project: Project) -> set[str]:
    names = set()
    for _, node in nodes(project, ast.Import, ast.ImportFrom):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@check("STR-04")
def repeated_setup(project: Project) -> Iterator[Finding]:
    """The same path set-up or named constant written in several files."""
    setup, constants = defaultdict(list), defaultdict(list)
    for file, node in nodes(project, ast.Call):
        if called(node) in ("sys.path.insert", "sys.path.append"):
            setup[ast.unparse(node)].append((file, node))
    for file in project.python:
        tree = parse(file)
        for node in tree.body if tree else ():
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id.isupper():
                value = ast.unparse(node.value)
                if isinstance(node.value, ast.Constant | ast.Tuple | ast.List | ast.Dict) and len(value) > 3:
                    constants[(node.targets[0].id, value)].append((file, node))
    for text, places in setup.items():
        if len(places) > 1:
            file, node = places[0]
            message = f"The same path set-up is repeated in {len(places)} files"
            others = tuple(other.path for other, _ in places[1:])
            yield Finding("STR-04", file.label, node.lineno, message, text[:COLUMN_LIMIT], "certain", also=others)
    for (name, _), places in constants.items():
        if len({file.path for file, _ in places}) > 1:
            file, node = places[0]
            others = sorted({other.path for other, _ in places[1:]})
            more = f" and {len(others) - 3} more" if len(others) > 3 else ""
            yield finding("STR-04", file, node, f"{name} is also defined in {', '.join(others[:3])}{more}", "certain")


@check("STR-04")
def numbers_shared_with_scripts(project: Project) -> Iterator[Finding]:
    """A fixed number that a shell script has to keep the same as the Python code."""
    known = {}
    for file, node in nodes(project, ast.Assign):
        if isinstance(node.value, ast.Constant) and type(node.value.value) is int and node.value.value > 999:
            known[(ast.unparse(node.targets[0]), str(node.value.value))] = file.path
    for file in project.shell:
        for number, line in enumerate(file.lines, 1):
            match = re.match(r"\s*(\w+)=(\d{4,})\b", line)
            if match and match.groups() in known:
                message = f"{match[1]} has to be kept the same as in {known[match.groups()]} by hand"
                yield Finding("STR-04", file.path, number, message, line.strip()[:COLUMN_LIMIT], "certain")


@check("STR-08")
def work_done_on_import(project: Project) -> Iterator[Finding]:
    names = imported_modules(project)
    for file in project.python:
        tree = parse(file)
        module = file.path.removesuffix(".py").replace("/", ".")
        shared = any(module == name or module.endswith(f".{name}") for name in names)
        if not tree or file.cell or not shared:
            continue
        for node in tree.body:
            if isinstance(node, ast.Expr | ast.Assign | ast.With | ast.For):
                calls = [called(part).rsplit(".", 1)[-1] for part in walk(node) if isinstance(part, ast.Call)]
                if OPENING_CALLS & set(calls):
                    yield finding("STR-08", file, node, "Importing this file opens a connection or reads data")
                    break


@check("STR-10")
def notebooks_that_write(project: Project) -> Iterator[Finding]:
    found = []
    pattern = re.compile(r"\.to_sql\(|\.saveAsTable\(|\.write\.(?:mode|format|parquet|jdbc)|\bINSERT\s+INTO\b", re.I)
    for cell in project.cells:
        match = pattern.search(cell.text)
        if match:
            line = cell.line_of(match.start())
            found.append(
                Finding("STR-10", cell.label, line, "This notebook writes to a table", cell.line(line).strip())
            )
    yield from by_file(found)


# -- reproducibility -----------------------------------------------------------


@check("REP-07")
def changing_test_data(project: Project) -> Iterator[Finding]:
    seeded = re.compile(r"\bseed\(|Random\(\d|default_rng\(\d|random_state|--seed")
    random_call = re.compile(r"(?:np\.|numpy\.)?random\.(?!seed|Random|default_rng)\w+")
    found = []
    for file, node in nodes(project, ast.Call):
        name = called(node)
        if random_call.fullmatch(name) and not seeded.search(file.text):
            found.append(finding("REP-07", file, node, "Random values with no fixed seed"))
        elif file.is_test and name == "os.utime" and "time.time()" in file.text:
            message = "File times are set from the clock, so they differ on each run"
            found.append(finding("REP-07", file, node, message, "possible"))
    yield from by_file(found)


@check("REP-08")
def columns_left_out(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.ListComp, ast.GeneratorExp):
        source = node.generators[0]
        for test in source.ifs:
            excludes = isinstance(test, ast.Compare) and isinstance(test.ops[0], ast.NotIn)
            if (
                excludes
                and "column" in ast.unparse(source.iter)
                and isinstance(test.comparators[0], ast.Tuple | ast.List | ast.Set)
            ):
                yield finding("REP-08", file, node, "Columns are left out using a list hidden in the code", "certain")


@check("REP-10")
def paths_that_depend_on_the_folder(project: Project) -> Iterator[Finding]:
    readers = {"open", "read_csv", "read_parquet", "read_json", "read_excel", "Path"}
    # Shared code that moves to the project folder first makes these paths safe for its neighbours.
    movers = [file for file in project.python if "os.chdir" in file.text]
    settled = {file.folder for file in movers}
    helpers = "|".join(re.escape(file.name.removesuffix(".py")) for file in movers)
    uses_helper = re.compile(rf"(?m)^\s*(?:from|import)\s+(?:[\w.]+\.)?(?:{helpers})\b") if helpers else None
    found = []
    for file, node in nodes(project, ast.Call):
        first = node.args[0] if node.args else None
        text = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else ""
        relative = "/" in text and not text.startswith(("/", "~", "http", "s3")) and "://" not in text
        if called(node).rsplit(".", 1)[-1] in readers and relative and file.folder not in settled:
            if uses_helper and uses_helper.search(file.text):
                continue
            message = f"'{text}' only works from one folder"
            found.append(finding("REP-10", file, node, message, "possible", "low"))
    yield from by_file(found)


# -- readability -------------------------------------------------------------


@check("READ-05")
def unnamed_numbers(project: Project) -> Iterator[Finding]:
    found = []
    for file, node in nodes(project, ast.Compare):
        for value in node.comparators:
            number = isinstance(value, ast.Constant) and type(value.value) in (int, float)
            if (
                number
                and abs(value.value) > 12
                and value.value not in (24, 60, 100, 1000, 200, 404)
                and not re.fullmatch(r"10+(?:\.0)?", str(value.value))
                and not 1900 <= value.value <= 2100  # a year explains itself
                and not EXPLORING.search(file.path)
                and not file.is_test
            ):
                if not has_comment(file, node.lineno):
                    found.append(
                        finding("READ-05", file, node, f"The number {value.value} isn't explained", "possible")
                    )
    yield from by_file(found)


@check("READ-06")
def code_to_decode(project: Project) -> Iterator[Finding]:
    for file, node in nodes(project, ast.Assign, ast.Slice):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Lambda)
            and isinstance(node.targets[0], ast.Name)
        ):
            yield finding(
                "READ-06",
                file,
                node,
                f"'{node.targets[0].id}' is a lambda where a def would be clearer",
                "certain",
            )
        elif isinstance(node, ast.Slice) and isinstance(node.step, ast.IfExp):
            yield finding("READ-06", file, node, "A condition inside a slice is hard to read", "certain")
    for file in project.python:
        for number, line in enumerate(file.lines, 1):
            match = re.search(r"#\s*noqa(?!:)", line)
            if match:
                yield Finding(
                    "READ-06",
                    file.label,
                    number,
                    "Every style warning on this line is silenced",
                    line.strip()[:90],
                    "certain",
                )


MANY_SHORT_NAMES = 4


@check("READ-08")
def short_names(project: Project) -> Iterator[Finding]:
    letters: dict[str, dict[str, int]] = defaultdict(dict)
    for file, node in nodes(project, ast.Assign, ast.For, ast.arg):
        if isinstance(node, ast.arg):
            names, line = [node.arg], node.lineno
        else:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [part.id for target in targets for part in walk(target) if isinstance(part, ast.Name)]
            line = node.lineno
        for name in names:
            if len(name) == 1 and name.lower() not in SKIPPED_NAMES:
                letters[file.label].setdefault(name, line)
    for path, names in letters.items():
        listed = ", ".join(sorted(names))
        # One or two next to their use are easy to follow. A file full of them isn't.
        if len(names) >= MANY_SHORT_NAMES:
            yield Finding("READ-08", path, min(names.values()), f"Single-letter names: {listed}", listed, "likely")


@check("READ-12")
def code_that_cannot_be_read(project: Project) -> Iterator[Finding]:
    for file in project.python:
        if parse(file) is None and file.text.strip():
            message = "Python can't read this file, so its other checks were skipped"
            yield Finding("READ-12", file.label, 0, message, "", "likely", "high" if not file.cell else "medium")
