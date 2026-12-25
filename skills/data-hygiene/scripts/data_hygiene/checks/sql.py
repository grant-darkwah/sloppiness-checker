"""Checks on SQL files, and on SQL written inside Python."""

import re
from collections import defaultdict
from collections.abc import Iterator

from ..code_tree import python_strings
from ..model import Finding
from ..project import Project, SourceFile
from ..sqltext import Statement, exp, looks_like_sql, split_statements
from .dbt import each_model
from .python_code import EXPLORING, is_one_off, parse
from .registry import by_file, check

MONEY = r"(?:price|amount|total|balance|cost|revenue|spend|salary|fee|charge|discount|tax|paid|payment)"
PERSONAL = re.compile(
    r"(?i)^(?:(?:customer|client|user|patient|employee|staff|member|contact|passenger|student|driver)_)?"
    r"(?:first_?name|last_?name|full_?name|surname|e?mail(?:_address)?|phone(?:_?number)?|mobile"
    r"|date_of_birth|dob|birth_?date|national_id|ssn|passport\w*|street|address(?:_line\d?)?|home_address)$"
)
REPORTING = re.compile(r"(?i)report|mart|gold|dim_|fact_|analytics|dashboard")
LANDING = re.compile(r"(?i)staging|stg|raw|landing|reject|quarantine|audit|_log\b|log_|bronze|tmp|temp")
CLEARS = re.compile(
    r"(?i)\bTRUNCATE\b|\bDELETE\s+FROM\b|\bDROP\s+(?:TABLE|SCHEMA)\b|\bON\s+CONFLICT\b|\bMERGE\s+INTO\b"
    r"|\bNOT\s+EXISTS\b|\bINSERT\s+OVERWRITE\b|\bEXCEPT\b"
)
WRITES = r"INSERT|UPDATE|DELETE|TRUNCATE|MERGE|COPY"
COPY_IN = re.compile(r"(?im)^[ \t]*\\?copy\s+(?P<table>[\w.\"]+)[^\n;]*?\bFROM\b[^\n;]*")
KEYWORD_LINE = re.compile(
    r"(?i)^(?:SELECT|FROM|WHERE|GROUP|ORDER|JOIN|LEFT|INNER|RIGHT|FULL|CROSS|ON|AND|OR|WITH|UNION|HAVING|LIMIT|INSERT"
    r"|VALUES|SET|UPDATE|DELETE|CREATE|MERGE|WHEN|USING|\)|--)"
)


def statements(project: Project) -> list[Statement]:
    """Every statement in the project's own SQL files and Python code, worked out once."""
    cached = project.__dict__.get("_statements")
    if cached is None:
        cached = [item for file in project.sql for item in split_statements(file.path, file.text)]
        for file in project.python:
            tree = parse(file)
            for node, text in python_strings(tree) if tree else ():
                if looks_like_sql(text):
                    cached += split_statements(file.label, text, node.lineno, embedded=True)
        project.__dict__["_statements"] = cached
    return cached


def in_files(project: Project) -> dict[str, list[Statement]]:
    if "_in_files" not in project.__dict__:
        grouped = defaultdict(list)
        for item in statements(project):
            if not item.embedded:
                grouped[item.path].append(item)
        project.__dict__["_in_files"] = dict(grouped)
    return project.__dict__["_in_files"]


def short(text: str, limit: int = 110) -> str:
    return re.sub(r"\s+", " ", text).strip()[:limit]


@check("COR-02")
def timings_without_evidence(project: Project) -> Iterator[Finding]:
    """A timing written in a SQL comment should also appear in the saved results."""
    timing = re.compile(r"(?i)--.*?\b(\d[\d,]*\.\d+)\s*ms\b")
    documents = [file for file in project.files if file.suffix in (".md", ".txt", ".log")]
    results = " ".join(file.text for file in documents).replace(",", "")
    seen: dict[str, str] = {}
    for file in project.sql:
        for number, line in enumerate(file.lines, 1):
            match = timing.search(line)
            if not match:
                continue
            value = match[1].replace(",", "")
            if value in seen and seen[value] != file.path:
                yield Finding("COR-02", file.path, number, f"This timing is copied from {seen[value]}", line.strip())
            elif documents and not re.search(rf"(?<![\d.]){re.escape(value)}(?!\d)", results):
                message = "This timing doesn't appear in any saved result or document"
                yield Finding("COR-02", file.path, number, message, line.strip())
            seen.setdefault(value, file.path)


@check("COR-06")
def merged_values(project: Project) -> Iterator[Finding]:
    """Two spellings counted as one status, with no comment nearby."""
    pattern = re.compile(r"(?i)\b(?:LOWER|UPPER|TRIM)\s*\([^()]*(?:\([^()]*\))?[^()]*\)\s*IN\s*\((?P<values>[^()]*)\)")
    found = []
    # A document may explain the rule, but a reader of the query still can't see it.
    elsewhere = [set(re.findall(r"\w+", file.text.lower())) for file in project.documents]
    for file in project.sql:
        for match in pattern.finditer(file.text):
            line = file.line_of(match.start())
            nearby = "\n".join(file.lines[max(0, line - 3) : line])
            values = re.findall(r"'([^']*)'", match["values"])
            # Only values that look like spellings of the same word, such as "complete" and "completed".
            alike = any(a[:4] == b[:4] for i, a in enumerate(values) for b in values[i + 1 :] if len(a) > 3)
            if alike and "--" not in nearby:
                message = "Different spellings are treated as one value with no explanation"
                explained = any(all(value in words for value in values) for words in elsewhere)
                sure = "possible" if explained else "likely"
                found.append(Finding("COR-06", file.path, line, message, short(match[0]), sure))
    yield from by_file(found)


@check("COR-07")
def distinct_after_join(project: Project) -> Iterator[Finding]:
    for item in statements(project):
        if not re.search(r"(?i)\bSELECT\s+DISTINCT\b", item.code) or item.tree is None:
            continue
        for select in item.tree.find_all(exp.Select):
            if select.args.get("distinct") and select.args.get("joins"):
                message = "DISTINCT on a joined query: check it isn't hiding duplicated rows"
                yield Finding(
                    "COR-07", item.path, item.line_of(select), message, "SELECT DISTINCT ... JOIN", "possible"
                )  # fmt: skip


@check("COR-08")
def floating_point_money_columns(project: Project) -> Iterator[Finding]:
    column = re.compile(rf"(?im)^\s*\"?(\w*{MONEY}\w*)\"?\s+(?:FLOAT\d?|REAL|DOUBLE(?:\s+PRECISION)?)\b")
    cast = re.compile(rf"(?i)\b(\w*{MONEY}\w*)\"?\s*\)*\s*(?:::|\bAS)\s*(?:FLOAT\d?|REAL|DOUBLE(?:\s+PRECISION)?)\b")
    for item in statements(project):
        # Models are written as SELECTs, so there the type shows up as a conversion.
        for match in () if item.is_kind("CREATE|ALTER") else cast.finditer(item.code):
            message = f"Money column '{match[1]}' is converted to floating point"
            yield Finding("COR-08", item.path, item.line_at(match.start(1)), message, short(match[0]))
        if item.is_kind("CREATE|ALTER"):
            for match in column.finditer(item.code):
                line = item.line_at(match.start(1))
                yield Finding(
                    "COR-08",
                    item.path,
                    line,
                    f"Money column '{match[1]}' uses floating point",
                    short(match[0]),
                )


def primary_keys(project: Project) -> dict[str, set[str]]:
    """Each table's primary key columns. The schema can be in any file, including a supplied one."""
    keys: dict[str, set[str]] = {}
    for file in project.files:
        if file.suffix != ".sql":
            continue
        for item in split_statements(file.path, file.text):
            head = re.match(r"(?i)\s*CREATE\s+(?:\w+\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"]+)", item.code)
            if not head:
                continue
            columns = set(re.findall(r"(?im)^\s*\"?(\w+)\"?\s+[^,\n]*\bPRIMARY\s+KEY", item.code))
            listed = re.search(r"(?i)PRIMARY\s+KEY\s*\(([^)]*)\)", item.code)
            if listed:
                columns = {name.strip(' "\n') for name in listed[1].split(",")}
            if columns:
                keys[bare_name(head[1])] = {name.lower() for name in columns}
    return keys


def bare_name(table: str) -> str:
    return table.replace('"', "").rsplit(".", 1)[-1].lower()


def key_is_loaded(copy: re.Match, keys: dict[str, set[str]]) -> bool:
    """True when the load fills in the primary key itself, so repeated rows are refused, not added."""
    key = keys.get(bare_name(copy["table"]))
    columns = re.search(r"\(([^)]*)\)", copy[0].split(" FROM ")[0])
    names = {name.strip(' "').lower() for name in columns[1].split(",")} if columns else key
    return bool(key) and key <= names


@check("REL-01")
def loads_that_repeat(project: Project) -> Iterator[Finding]:
    """A load into an existing table that nothing in the file clears or de-duplicates."""
    for file in project.sql:
        clears = CLEARS.search(file.text)
        # Creating the table in the same file, without IF NOT EXISTS, fails on a second run instead of repeating.
        creates = re.search(r"(?i)\bCREATE\s+(?:UNLOGGED\s+|TEMP\w*\s+)?TABLE\s+(?!IF\s+NOT)", file.text)
        if clears or creates:
            continue
        copies = list(COPY_IN.finditer(file.text))
        inserts = [item for item in in_files(project).get(file.path, ()) if item.is_kind(r"INSERT\s+INTO")]
        if copies:
            keys = primary_keys(project)
            open_copies = [match for match in copies if not key_is_loaded(match, keys)]
            first = (open_copies or copies)[0]
            line, evidence = file.line_of(first.start()), short(first[0])
            others = len(open_copies or copies) - 1
            extra = f", and {others} more tables the same way" if others else ""
            if open_copies:
                message = f"Loading '{first['table']}' again would duplicate its rows{extra}"
                yield Finding("REL-01", file.path, line, message, evidence, "certain")
            else:
                message = f"Loading '{first['table']}' again stops with a duplicate-key error{extra}"
                yield Finding("REL-01", file.path, line, message, evidence, "certain", "high")
        elif inserts:
            message = "Nothing stops these rows being inserted twice"
            yield Finding("REL-01", file.path, inserts[0].line, message, short(inserts[0].text), "likely")


@check("REL-02")
def loads_without_transaction(project: Project) -> Iterator[Finding]:
    # psql can also add the transaction from outside: psql --single-transaction -f load.sql
    callers = [*project.shell, *project.documents, *project.sql]
    single = "\n".join(
        line for caller in callers for line in caller.lines if re.search(r"--single-transaction|\s-1\b", line)
    )
    # Python code that runs the file inside its own transaction.
    managed = "\n".join(
        file.text for file in project.python if re.search(r"\.transaction\(|\.commit\(|\.begin\(", file.text)
    )
    for file in project.sql:
        copies = [file.line_of(match.start()) for match in COPY_IN.finditer(file.text)]
        writes = [item.line for item in in_files(project).get(file.path, ()) if item.is_kind(WRITES)]
        lines = sorted({*copies, *writes})
        wrapped = file.name in single or file.name in managed
        if len(lines) > 1 and not wrapped and not re.search(r"(?im)^\s*(?:BEGIN|START\s+TRANSACTION)\b", file.text):
            message = f"{len(lines)} separate writes with no transaction around them"
            yield Finding("REL-02", file.path, lines[0], message, short(file.line(lines[0])), "certain")


@check("REL-03")
def guards_switched_off(project: Project) -> Iterator[Finding]:
    pattern = re.compile(
        r"(?i)\bDISABLE\s+TRIGGER\b|session_replication_role\s*=\s*'?replica|FOREIGN_KEY_CHECKS\s*=\s*0"
        r"|\bNOCHECK\s+CONSTRAINT\b|\bDISABLE\s+ROW\s+LEVEL\s+SECURITY\b"
    )
    words = ("disable", "session_replication_role", "foreign_key_checks", "nocheck")
    for file in [*project.sql, *project.shell, *project.python]:
        lowered = file.text.lower()
        if not any(word in lowered for word in words):
            continue
        for match in pattern.finditer(file.text):
            line = file.line_of(match.start())
            if not re.match(r"\s*(?:--|#)", file.line(line)):
                message = "A database guard is switched off"
                yield Finding("REL-03", file.label, line, message, file.line(line).strip(), "certain")


@check("REL-05")
def leftovers_block_the_next_run(project: Project) -> Iterator[Finding]:
    """CREATE inside a script, where a crashed run would leave the object behind."""
    create = re.compile(r"(?i)\bCREATE\s+(TABLE|SCHEMA|NAMESPACE|DATABASE)\s+(?!IF\s+NOT\s+EXISTS)([\w.{}\"$]+)")
    found = []
    for file in [*project.python, *project.shell]:
        for match in create.finditer(file.text):
            kind, name = match[1].upper(), match[2]
            line = file.line_of(match.start())
            if file.line(line).lstrip().startswith("#"):
                continue
            dropped = re.search(
                rf"(?i)\bDROP\s+{kind}\s+(?:IF\s+EXISTS\s+)?{re.escape(name)}", file.text[: match.start()]
            )
            if not dropped:
                message = f"If an earlier run crashed, CREATE {kind} fails because {name} already exists"
                found.append(Finding("REL-05", file.label, line, message, short(match[0])))
    yield from by_file(found)


@check("REL-11")
def benchmark_mixed_with_queries(project: Project) -> Iterator[Finding]:
    for path, items in in_files(project).items():
        if re.search(r"(?i)benchmark|explain|performance|plan", path):
            continue
        explains = [item for item in items if item.is_kind("EXPLAIN")]
        plain = [item for item in items if item.is_kind("SELECT|WITH")]
        if explains and plain:
            message = f"{len(explains)} EXPLAIN commands sit among {len(plain)} normal queries"
            yield Finding("REL-11", path, explains[0].line, message, short(explains[0].text, 60), "certain")


def required_columns(project: Project) -> set[str]:
    """Columns that can't be null in any table that has them."""
    required, optional = set(), set()
    for file in project.files:
        if file.suffix != ".sql":
            continue
        for item in split_statements(file.path, file.text):
            if not item.is_kind("CREATE") or item.tree is None:
                continue
            for column in item.tree.find_all(exp.ColumnDef):
                kinds = [type(constraint.kind).__name__ for constraint in column.args.get("constraints") or []]
                sure = "PrimaryKeyColumnConstraint" in kinds or "NotNullColumnConstraint" in kinds
                (required if sure else optional).add(column.name.lower())
    return required - optional


@check("DQ-01")
def comparisons_that_miss_nulls(project: Project) -> Iterator[Finding]:
    required = None
    found = []
    one_off = {file.label for file in project.python if is_one_off(file)}
    for item in statements(project):
        if item.path in one_off:
            continue
        if not re.search(r"<>|!=", item.code) or item.tree is None:
            continue
        for unequal in item.tree.find_all(exp.NEQ):
            left, right = unequal.this, unequal.expression
            if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                continue
            required = required_columns(project) if required is None else required
            names = {left.name.lower(), right.name.lower()}
            # Comparing one id with itself across two copies of a table just skips the same row.
            if "placeholder" in names or (len(names) == 1 and next(iter(names)).endswith("_id")):
                continue
            checked = any(
                re.search(rf"(?i)\b{re.escape(name)}\s+IS\s+(?:NOT\s+)?NULL", item.code) for name in names - required
            )
            if names - required and not checked:
                message = "A null on either side makes this mismatch disappear from the result"
                line = item.line_of(unequal)
                found.append(Finding("DQ-01", item.path, line, message, short(unequal.sql())))
    yield from by_file(found)


@check("DQ-05", "DQ-08")
def tables_without_keys(project: Project) -> Iterator[Finding]:
    everything = " ".join(file.text for file in project.sql)
    test_files = {file.label for file in project.python if file.is_test}
    for item in statements(project):
        match = re.match(
            r"(?i)\s*CREATE\s+(?P<temp>TEMP\w*\s+)?(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
            r"(?P<name>[\w.\"]+)\s*\((?P<body>.*)\)",
            item.code,
            re.S,
        )
        if not match or re.match(r"(?i)\s*(?:SELECT|LIKE|WITH)\b", match["body"]):
            continue
        name, body = match["name"], match["body"]
        has_key = re.search(r"(?i)PRIMARY\s+KEY|\bUNIQUE\b", body)
        if item.path in test_files:
            if not has_key and not re.search(r"(?i)NOT\s+NULL", body):
                message = f"Test table '{name}' has no key or NOT NULL rule, unlike a real table"
                yield Finding("DQ-05", item.path, item.line, message, short(item.text, 80))
        elif not has_key and not match["temp"] and not LANDING.search(name) and not item.embedded:
            added = rf"(?is)ALTER\s+TABLE\s+(?:ONLY\s+)?{re.escape(name)}\s+[^;]*PRIMARY\s+KEY"
            if not re.search(added, everything):
                yield Finding("DQ-08", item.path, item.line, f"Table '{name}' has no primary key", short(item.text, 80))


@check("GOV-03")
def personal_data_in_reports(project: Project) -> Iterator[Finding]:
    """Personal columns created in reporting tables, or loaded into a reporting or scaled copy."""
    for path, items in in_files(project).items():
        for item in items:
            if not item.is_kind("CREATE"):
                continue
            head = item.code.split("(")[0]
            if not REPORTING.search(head) and not REPORTING.search(path.rsplit("/", 1)[-1]):
                continue
            columns = re.findall(r"(?m)^\s*\"?(\w+)\"?\s+[A-Za-z]", item.code)
            personal = sorted({name.lower() for name in columns if PERSONAL.match(name)})
            if personal:
                message = f"Reporting object holds personal data: {', '.join(personal)}"
                yield Finding("GOV-03", path, item.line, message, short(head))
    for file in project.sql:
        for match in COPY_IN.finditer(file.text):
            columns = re.search(r"\(([^)]*)\)", match[0])
            names = [name.strip() for name in columns[1].split(",")] if columns else []
            personal = sorted(name for name in names if PERSONAL.match(name))
            if personal:
                message = f"Loads personal data ({', '.join(personal)}): confirm it's masked before reporting"
                # The source has to be loaded somewhere, so that's less serious than filling a report with it.
                risk = "" if REPORTING.search(match["table"]) else "medium"
                line = file.line_of(match.start())
                yield Finding("GOV-03", file.path, line, message, short(match[0], 80), "possible", risk)


@check("STR-02")
def repeated_query_steps(project: Project) -> Iterator[Finding]:
    """The same WITH step written in more than one place."""
    seen: dict[str, tuple[str, int]] = {}
    for item in statements(project):
        if not item.is_kind("WITH") or item.tree is None or not isinstance(item.tree, exp.Select):
            continue
        steps = [(step.alias, step.this, item.line_of(step.args["alias"])) for step in item.tree.find_all(exp.CTE)]
        main = item.tree.copy()
        # Sorting doesn't change which rows come out, so ignore it when comparing.
        for part in ("with_", "with", "order", "limit"):
            main.set(part, None)
        for name, query, line in [("the main query", main, item.line), *steps]:
            body = query.sql(comments=False)
            if len(body) < 80:
                continue
            first = seen.setdefault(body, (item.path, line))
            if first != (item.path, line):
                message = f"'{name}' repeats the query in {first[0]}:{first[1]}"
                yield Finding("STR-02", item.path, line, message, name, "certain")


@check("PERF-01")
def select_star(project: Project) -> Iterator[Finding]:
    found = []
    models = {model.path for _, model in each_model(project)}
    for item in statements(project):
        if EXPLORING.search(item.path) or not re.search(r"(?i)\bSELECT\b", item.code) or item.tree is None:
            continue
        for select in item.tree.find_all(exp.Select):
            # Selecting everything from an earlier step of the same query is fine.
            source = select.args.get("from_") or select.args.get("from")
            steps = {step.alias for step in item.tree.find_all(exp.CTE)}
            table = source.this.name if source and isinstance(source.this, exp.Table) else ""
            # dbt models usually begin by naming each input in a step of its own.
            if item.path in models and select.find_ancestor(exp.CTE):
                continue
            if select.is_star and table not in ("", "placeholder", *steps) and not select.find_ancestor(exp.Exists):
                line = item.line_of(source)
                found.append(Finding("PERF-01", item.path, line, f"SELECT * from '{table}'", f"SELECT * FROM {table}"))
    yield from by_file(found)


def uneven_columns(lines: list[str]) -> int:
    """The first column in a list that's indented very differently from the one before it, or 0."""
    for i in range(1, len(lines) - 1):
        line, following = lines[i], lines[i + 1]
        is_list = line.rstrip().endswith(",") and line.count("(") == line.count(")") and following.strip()
        gap = abs((len(line) - len(line.lstrip())) - (len(following) - len(following.lstrip())))
        if is_list and gap >= 6 and not KEYWORD_LINE.match(line.strip()):
            return i
    return 0


def uneven_lines(file: SourceFile) -> Iterator[tuple[int, str]]:
    """Lines at the left edge of an indented query written inside Python."""
    tree = parse(file)
    for node, text in python_strings(tree) if tree else ():
        lines = text.split("\n")
        if len(lines) < 4 or not looks_like_sql(text):
            continue
        body = [(node.lineno + i, line) for i, line in enumerate(lines[1:], 1) if line.strip()]
        edge = [(n, line) for n, line in body if not line[0].isspace() and not KEYWORD_LINE.match(line)]
        indented = [line for _, line in body if line.startswith("    ")]
        if edge and len(indented) > len(edge):
            yield edge[0]
        elif row := uneven_columns(lines):
            yield node.lineno + row, lines[row]


@check("READ-07")
def uneven_sql(project: Project) -> Iterator[Finding]:
    for file in project.python:
        for line, text in uneven_lines(file):
            yield Finding("READ-07", file.label, line, "This query's columns aren't lined up", text.strip()[:80])
    for file in project.sql:
        tabs = [n for n, line in enumerate(file.lines, 1) if line.startswith("\t")]
        spaces = [n for n, line in enumerate(file.lines, 1) if line.startswith("  ")]
        if tabs and spaces:
            line = min(tabs, spaces, key=len)[0]
            yield Finding("READ-07", file.path, line, "Tabs and spaces are mixed for indentation", "", "certain")
