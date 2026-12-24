"""Checks on runbooks, post-mortems and memos to the client."""

import re
from collections.abc import Iterator

from ..model import Finding
from ..project import Project, SourceFile
from .registry import check

POST_MORTEM = re.compile(r"(?i)post-?_?mortems?(?:/|[^/]*\.)")
RUNBOOK = re.compile(r"(?i)runbooks?(?:/|[^/]*\.)")
POST_MORTEM_PARTS = {
    "a timeline": r"timeline|\b\d{1,2}:\d{2}\b",
    "the impact": r"impact|affected|effect on|what .{0,30}would have seen",
    "the root cause": r"root cause|\bcauses?\b|because",
    "what changes next": r"action|change|prevent|next time|improve|follow-?up",
}
RUNBOOK_PARTS = {
    "how to recognise the problem": r"alert|symptom|recogni[sz]e|you(?:'ll| will)? see|signs?\b|when to use|email|\bsays\b|message|\blog\b",
    "commands or exact steps": r"```|(?m:^\s*\d+[.)]\s)|(?m:^ {4}\S)|`[^`]+ [^`]+`",
    "how to confirm it's fixed": r"confirm|verif|check that|should (?:now )?(?:show|be|return)|expected|recovered",
}
TOOLS = re.compile(
    r"\b(?:dbt|airflow|postgres(?:ql)?|docker|python|spark|kafka|iceberg|minio|jinja|mailpit|sql|dags?|ddl|csv)\b", re.I
)
ONE_PAGE_WORDS = 600


def index_page(file: SourceFile) -> bool:
    return file.name.lower() in ("readme.md", "index.md", "template.md")


def without(parts: dict[str, str], text: str) -> list[str]:
    return [name for name, pattern in parts.items() if not re.search(pattern, text, re.I)]


@check("DOC-13", "DOC-14")
def incident_documents(project: Project) -> Iterator[Finding]:
    for file in project.documents:
        if index_page(file):
            continue
        if POST_MORTEM.search(file.path):
            rule, parts, kind = "DOC-13", POST_MORTEM_PARTS, "post-mortem"
        elif RUNBOOK.search(file.path):
            rule, parts, kind = "DOC-14", RUNBOOK_PARTS, "runbook"
        else:
            continue
        missing = without(parts, file.text)
        if missing:
            message = f"This {kind} doesn't seem to give {', or '.join(missing)}"
            yield Finding(rule, file.path, 0, message, "", "likely")


@check("DOC-15")
def client_memos(project: Project) -> Iterator[Finding]:
    for file in project.documents:
        # A memo that compares ways of working has to name some of them.
        if not re.search(r"(?i)memo", file.name) or re.search(r"(?i)etl|elt|memory", file.name):
            continue
        if re.search(r"(?i)finding|diagnos|technical", file.name):
            continue
        named = {}
        for number, line in enumerate(file.lines, 1):
            for match in TOOLS.finditer(line):
                named.setdefault(match[0].lower(), number)
        if named:
            line = min(named.values())
            message = f"This client memo uses technical names: {', '.join(list(named)[:5])}"
            yield Finding("DOC-15", file.path, line, message, file.line(line).strip()[:90], "likely")
        words = len(re.findall(r"\w+", file.text))
        if words > ONE_PAGE_WORDS:
            message = f"This client memo has about {words} words, which is more than one page"
            yield Finding("DOC-15", file.path, 0, message, "", "possible", "low")


PERSON_COLUMN = re.compile(r"(?i)^(?:owner|who|person|contact|responsible|name|held by|assigned to|staff)\b")
TO_DO_COLUMN = re.compile(r"(?i)^(?:action|task|due|deadline|next step)s?\b")
PERSONAL_DATA = re.compile(
    r"(?i)\b(?:phones?|phone numbers?|addresses|emails?|customer (?:data|details|names?)|patient (?:data|details|names?)"
    r"|personal (?:data|details|information)|dates? of birth)\b"
)
PERSON = re.compile(r"[A-Z][a-z'’-]+(?: [A-Z][a-z'’-]+){1,3}")
ROLE_WORD = re.compile(
    r"(?i)\b(?:head|manager|team|officer|lead|leader|director|analysts?|engineers?|developers?|operations|marketing"
    r"|finance|data|support|department|office|admin|administrator|owner|sales|legal|compliance|protection|service"
    r"|shop|partners?|company|vendor|supplier|staff|warehouse|platform|product|security|customer|client|board)\b"
)


def table_cells(line: str) -> list[str]:
    return [cell.strip(" *_`") for cell in line.strip().removeprefix("|").removesuffix("|").split("|")]


@check("GOV-04")
def people_beside_personal_data(project: Project) -> Iterator[Finding]:
    """Tables that name the person who holds customers' data. The names themselves are never repeated."""
    for file in project.documents:
        tables, current = [], []
        for number, line in enumerate([*file.lines, ""], 1):
            if line.strip().startswith("|"):
                current.append((number, line))
            elif current:
                tables.append(current)
                current = []
        for table in tables:
            if any(TO_DO_COLUMN.match(title) for title in table_cells(table[0][1])):
                continue  # a list of tasks needs an owner
            columns = [i for i, title in enumerate(table_cells(table[0][1])) if PERSON_COLUMN.match(title)]
            if not columns or not any(PERSONAL_DATA.search(line) for _, line in table):
                continue
            named = [
                number
                for number, line in table[1:]
                for column in columns
                if column < len(cells := table_cells(line))
                and PERSON.fullmatch(cells[column])
                and not ROLE_WORD.search(cells[column])
            ]
            if named:
                count = "1 person is" if len(named) == 1 else f"{len(named)} people are"
                message = f"{count} named in a table about where personal data is kept"
                yield Finding("GOV-04", file.path, named[0], message, "", "likely")
