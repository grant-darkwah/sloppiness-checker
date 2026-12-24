"""Checks on SQL that can change or multiply far more rows than its author meant."""

import re
from collections.abc import Iterator

from ..model import Finding
from ..project import Project, SourceFile
from ..sqltext import Statement, exp, hide_comments
from .registry import by_file, check
from .sql import LANDING, short, statements

NAME = r"[\w.\"{}$`\[\]]+"
SCHEMA = r"(?:[\w\"`\[\]{}$]{0,80}\.){0,3}[\"`\[]?"  # an optional schema, and the quote that opens a name
ANY_LOAD = re.compile(
    r"(?i)\bINSERT\s|\bMERGE\s|\bCOPY\s|\bINTO\s+TABLE\b|\bto_sql\(|\bsaveAsTable\(|\binsertInto\("
    r"|\.(?:run|execute)\(\s*(?:self\.)?\w+\s*[,)]"  # a query kept in a variable, which may be the load
)
# Files whose whole purpose is to empty or remove things, and tests, which clean up after themselves.
MEANT_TO_CLEAR = re.compile(
    r"(?i)(?:^|[/_.-])(?:tear_?down|clean_?up|reset|drop|down|rollback|destroy|undo|truncate|purge|wipe)(?:[/_.-]|$)"
    r"|(?:^|/)tests?/|(?:^|/)(?:test|check)_"
)
AN_OLD_COPY = re.compile(r"(?i)_(?:old|bak|backup|new|copy|prev|previous|swap)$")
ENDS_IN_A_BLANK = re.compile(r"(?<![=,(])\s(?:placeholder|\{\w*\}|%s)\s*;?\s*$")  # often a WHERE that's filled in later
MOST_TABLES = 40  # in one command
SAYS_EVERY_ROW = re.compile(r"(?i)\b(?:all|every|whole|entire|full|backfill)\b")
ONE_ROW = re.compile(r"(?i)param|bound|setting|config|total|overall|grand|constant|today|latest|current|threshold|limits?$")


def comment_above(item: Statement, texts: dict[str, list[str]]) -> str:
    lines = texts.get(item.path, [])
    return " ".join(line for line in lines[max(0, item.line - 4) : item.line] if re.search(r"--|#|/\*", line))


def lines_by_file(project: Project) -> dict[str, list[str]]:
    return {file.label: file.lines for file in [*project.sql, *project.python]}


def whole_text(project: Project, path: str) -> str:
    """The whole file without its SQL comments, or for a notebook every cell in it."""
    notebook = re.sub(r" \(cell \d+\)$", "", path)
    found = [file for file in [*project.sql, *project.python] if notebook in (file.path, file.label)]
    return "\n".join(map(without_comments, found))


def without_comments(file: SourceFile) -> str:
    return hide_comments(file.text) if file.suffix == ".sql" else file.text


def added_later(project: Project, item: Statement) -> bool:
    """Whether Python adds a WHERE to this query on one of the next few lines."""
    file = next((file for file in project.python if item.path in (file.path, file.label)), None)
    following = file.lines[item.line - 1 : item.line + 8] if file else ()
    return any(re.search(r"(?i)['\"]\s*(?:WHERE|AND)\b", line) for line in following)


def last_name(table: str) -> str:
    """A table's own name, without its schema or any quotes."""
    return re.sub(r"[\"`\[\]]", "", table).rsplit(".", 1)[-1].lower()


def known_when_run(table: str) -> bool:
    """Whether Python fills in the table's name when the code runs."""
    return "placeholder" in table or "{" in table


def fills(table: str) -> re.Pattern:
    """Anything that puts rows into this table, in SQL, a shell command or Python."""
    if known_when_run(table):
        return ANY_LOAD  # the name is only known when the code runs
    name = rf"{SCHEMA}{re.escape(table)}\b"
    return re.compile(
        rf"(?i)\bINTO\s+(?:TABLE\s+)?{name}|\b(?:INSERT|MERGE|COPY)\s+(?:(?:IGNORE|OVERWRITE|TABLE)\s+)*{name}"
        rf"|\bto_sql\(\s*[^)]{{0,300}}?['\"]{re.escape(table)}['\"]"
        rf"|\b(?:saveAsTable|insertInto|writeTo|jdbc|copy_\w+|write_pandas)\([^)]{{0,300}}?\b{re.escape(table)}\b"
    )


def creates(table: str) -> re.Pattern:
    name = rf"{SCHEMA}{re.escape(table)}\b"
    return re.compile(
        rf"(?i)\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:\w+\s+)?(?:TABLE|SCHEMA|DATABASE)\s+(?:IF\s+NOT\s+EXISTS\s+)?{name}"
        rf"|\bRENAME\s+TO\s+{name}|\bINTO\s+{name}\s+FROM\b|\bsp_rename\s+['\"]?[^\s,]{{1,200}}\s*,\s*['\"]?{name}"
        rf"|\bto_sql\(\s*[^)]{{0,300}}?['\"]{re.escape(table)}['\"]|\b(?:saveAsTable|writeTo)\([^)]{{0,300}}?\b{re.escape(table)}\b"
    )


@check("REL-21")
def changes_every_row(project: Project) -> Iterator[Finding]:
    texts, found = lines_by_file(project), []
    for item in statements(project):
        match = re.match(rf"(?i)\s*(DELETE\s+FROM|UPDATE)\s+(?:ONLY\s+)?({NAME})", item.code)
        if not match or re.search(r"(?i)\bWHERE\b", item.code) or MEANT_TO_CLEAR.search(item.path):
            continue
        table, whole = last_name(match[2]), whole_text(project, item.path)
        if ENDS_IN_A_BLANK.search(item.code[match.end() :]) or (item.embedded and added_later(project, item)):
            continue
        called = "a table named when the code runs" if known_when_run(table) else f"'{table}'"
        if LANDING.search(table) or SAYS_EVERY_ROW.search(comment_above(item, texts)):
            continue
        if match[1].upper() == "UPDATE":
            # Filling a column that was just added has to touch every row. A join picks the rows by itself.
            if re.search(rf"(?i)\bALTER\s+TABLE\s+(?:\w+\.)*{re.escape(table)}\s+ADD\b", whole) or re.search(r"(?i)\bJOIN\b", item.code):
                continue
            message = f"This changes every row of {called}, because it has no WHERE"
        elif fills(table).search(whole):
            continue  # clearing a table and loading it again is a safe way to repeat a load
        else:
            message = f"This deletes every row of {called}, and nothing in this file fills it again"
        found.append(Finding("REL-21", item.path, item.line, message, short(item.text, 80)))
    yield from by_file(found)


@check("REL-22")
def removed_and_not_replaced(project: Project) -> Iterator[Finding]:
    found = []
    everything = "\n".join(map(without_comments, [*project.sql, *project.python, *project.shell]))
    for item in statements(project):
        dropped = re.match(rf"(?i)\s*DROP\s+(?:TABLE|SCHEMA|DATABASE)\s+(?:IF\s+EXISTS\s+)?({NAME}(?:\s*,\s*{NAME})*)", item.code)
        emptied = re.match(rf"(?i)\s*TRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?({NAME}(?:\s*,\s*{NAME})*)", item.code)
        if not (dropped or emptied) or MEANT_TO_CLEAR.search(item.path):
            continue
        whole = whole_text(project, item.path)
        for table in list(dict.fromkeys(map(last_name, re.split(r"\s*,\s*", (dropped or emptied)[1]))))[:MOST_TABLES]:
            if LANDING.search(table) or AN_OLD_COPY.search(table) or not re.search(r"\w", table) or known_when_run(table):
                continue
            # A dropped table has to come back in the same file. An emptied one may be filled by another step.
            if creates(table).search(whole) if dropped else fills(table).search(everything):
                continue
            message = f"'{table}' is removed here, and this file doesn't create it again" if dropped else f"'{table}' is emptied here, and nothing in the project fills it again"
            found.append(Finding("REL-22", item.path, item.line, message, short(item.text, 80)))
    yield from by_file(found)


def is_one_row(query) -> bool:
    """A query that can only return one row, so joining it to anything multiplies nothing."""
    if not isinstance(query, exp.Select):
        return False
    limit = query.args.get("limit")
    if limit is not None and limit.expression is not None and limit.expression.name == "1":
        return True
    if query.args.get("group"):
        return False
    source = query.args.get("from_") or query.args.get("from")
    return source is None or any(True for column in query.expressions for _ in column.find_all(exp.AggFunc) if not column.find(exp.Window))


def unmatched_tables(select, steps: dict, *, says_cross: bool) -> Iterator[tuple[object, str]]:
    """The tables in a query that nothing links to the tables before them."""
    source = select.args.get("from_") or select.args.get("from")
    joins = select.args.get("joins") or []
    if source is None or not joins or select.args.get("laterals"):
        return
    where = select.args.get("where")
    linked, loose = set(), False
    for test in where.find_all(exp.Predicate, exp.Func) if where else ():
        if isinstance(test, exp.Connector):
            continue  # AND and OR only hold other tests
        names = {column.table.lower() for column in test.find_all(exp.Column)}
        loose = loose or ("" in names and len(list(test.find_all(exp.Column))) > 1)
        if len(names) > 1:
            linked |= names
    if loose:
        return  # a column without its table's name could belong to either
    seen = {source.this.alias_or_name.lower()}
    for join in joins:
        table, kind = join.this, join.args.get("kind")
        earlier, seen = seen, {*seen, table.alias_or_name.lower()}
        if join.args.get("on") or join.args.get("using") or join.args.get("method"):
            continue
        # The parser reads a JOIN with no ON as a CROSS JOIN, so look at which one was written.
        if kind and not (kind == "INNER" or (kind == "CROSS" and not says_cross)):
            continue
        if isinstance(table, exp.Table) and table.db.lower() in earlier:
            continue  # a list kept inside a row of an earlier table, as in "orders o, o.items"
        name = table.alias_or_name
        query = table.this if isinstance(table, exp.Subquery) else steps.get(table.name)
        if not isinstance(table, exp.Table | exp.Subquery) or (isinstance(table, exp.Table) and not isinstance(table.this, exp.Identifier)):
            continue  # a function that returns rows, such as unnest
        if is_one_row(query) or ONE_ROW.search(name) or ONE_ROW.search(table.name):
            continue
        first = source.this
        first_query = first.this if isinstance(first, exp.Subquery) else steps.get(first.name)
        if is_one_row(first_query) or ONE_ROW.search(first.alias_or_name):
            continue
        if name.lower() not in linked:
            yield join, name


@check("COR-21")
def accidental_cross_joins(project: Project) -> Iterator[Finding]:
    found = []
    for item in statements(project):
        if not re.search(r"(?i)\bFROM\b[^;]*(?:,|\bJOIN\b)", item.code) or item.tree is None:
            continue
        steps = {step.alias: step.this for step in item.tree.find_all(exp.CTE)}
        says_cross = re.search(r"(?i)\bCROSS\s+JOIN\b", item.code) is not None
        for select in item.tree.find_all(exp.Select):
            for join, name in unmatched_tables(select, steps, says_cross=says_cross):
                message = f"Nothing says how '{name}' matches the table before it, so every row is paired with every other row"
                found.append(Finding("COR-21", item.path, item.line_of(join), message, short(join.sql())))
    yield from by_file(found)


EVERYBODY = re.compile(r"(?i)\s*(?:ROLE\s+|GROUP\s+)?(?:\"?PUBLIC\"?(?![\w.])|`account users`)")
LONGEST_GRANT = 4000


@check("GOV-13")
def access_for_everyone(project: Project) -> Iterator[Finding]:
    found = []
    for item in statements(project):
        code = item.code[:LONGEST_GRANT]
        grant = re.match(r"(?is)\s*GRANT\s+(?P<what>.+?)\s+TO\s+(?P<who>.+)", code)
        if grant and any(EVERYBODY.match(who) for who in grant["who"].split(",")):
            message = "This gives access to everybody who can log in to the database"
            found.append(Finding("GOV-13", item.path, item.line, message, short(item.text, 80), "certain"))
        elif grant and re.search(r"(?i)\bALL\b", grant["what"]) and re.search(r"\*\.\*|'%'", code):
            message = "This gives an account every permission, or lets it log in from anywhere"
            found.append(Finding("GOV-13", item.path, item.line, message, short(item.text, 80)))
        elif re.match(r"(?is)\s*(?:CREATE|ALTER)\s+(?:ROLE|USER)\b.*(?<!NO)\bSUPERUSER\b", code):
            message = "This account can do anything in the database, and no check can stop it"
            found.append(Finding("GOV-13", item.path, item.line, message, "SUPERUSER"))
    yield from by_file(found)
