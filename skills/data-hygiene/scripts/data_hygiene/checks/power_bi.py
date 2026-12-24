"""Checks on Power BI projects saved as text. Several follow Microsoft's own Best Practice Analyzer rules."""

import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import PurePosixPath

from ..model import Finding
from ..project import Project, SourceFile
from ..tmdl import Model, Part, is_whole, models
from ..wording import plural, some
from .registry import by_file, check
from .sql import MONEY

# Text, quoted table names, column names and comments, where a slash isn't a division.
NOT_FORMULA = re.compile(r"//[^\n]*|--[^\n]*|/\*.{0,5000}?\*/|\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'|\[[^\]]{0,300}\]", re.S)
GUARDED = re.compile(
    r"(?i)\bIF\s*\(\s*NOT\b|\bIF\s*\([^\n]{0,300}?(?:=\s*0|<>\s*0|>\s*0|ISBLANK)|\bIFERROR\s*\(|\bISBLANK\s*\("
)
# Whole words, so that "Paid" and "Discount" aren't taken for an id or a count.
LABEL = re.compile(
    r"(?i:(?:^|[ _])(?:id|key|code|zip|postcode|phone)$|^(?!.*(?:last|prior|previous|per)[ _])(?:\w+[ _])?(?:year|month|week|quarter|number|no)$"
    r"|^(?:year|month|week|quarter|day)(?:[ _]?(?:number|num|no|of[ _]\w+))?$)"
    r"|(?<=[a-z])(?:Id|ID|Key|Code|(?<!Last)(?<!Prior)(?<!Per)Year)$"
)
ADDED_UP = ("sum", "average")  # counting ids is fine
A_RATE = re.compile(r"(?i:(?:^|[ _])rate|percent|pct|%|^discount$)|[a-z]Rate")  # not an amount of money
AUTO_DATES = re.compile(r"^(?:LocalDateTable|DateTableTemplate)_")
MADE_FOR_A_COLUMN = "LocalDateTable_"  # the other kind is only a template, and stays when the option is switched off
TIME_FUNCTION = re.compile(
    r"(?i)\b(TOTAL[YQM]TD|DATES[YQM]TD|DATESINPERIOD|SAMEPERIODLASTYEAR|DATEADD|PARALLELPERIOD"
    r"|PREVIOUS(?:YEAR|QUARTER|MONTH|DAY)|(?:OPENING|CLOSING)BALANCE(?:YEAR|QUARTER|MONTH))\s*\("
)
# A server, or a folder on somebody's computer, typed into the query that loads the data.
WRITTEN_SERVER = re.compile(
    r"\b(?P<what>(?:Sql|PostgreSQL|MySQL|Oracle|Teradata|Snowflake|Databricks|AmazonRedshift|Odbc|AnalysisServices)"
    r"\.(?:Databases?|Catalogs|DataSource))\s*\(\s*\"(?P<where>[^\"]+)\""
)
WRITTEN_PATH = re.compile(r"\b(?P<what>(?:File|Folder)\.(?:Contents|Files))\s*\(\s*\"(?P<where>[A-Za-z]:\\|\\\\|/)")
# Text, and yes or no, need no number format.
GIVES_TEXT = re.compile(
    r"(?i)&|\b(?:FORMAT|CONCATENATEX?|SELECTEDVALUE|UNICHAR|USERPRINCIPALNAME|USERNAME)\s*\(|^\s*\""
    r"|,\s*\"[^\"]*\"\s*[,)]|\b(?:TRUE|FALSE)\s*\(\s*\)|^\s*(?:NOT\b|IS[A-Z]+\s*\(|HASONE|CONTAINS)|^[^,\n]*[<>=][^,\n]*$"
)


def each(project: Project, *kinds: str) -> Iterator[tuple[SourceFile, Part]]:
    for model in models(project):
        yield from model.all(*kinds)


def tables(model: Model) -> Iterator[tuple[SourceFile, Part]]:
    """The tables somebody made, without the hidden ones Power BI adds for dates."""
    for file, table in model.all("table"):
        if not AUTO_DATES.match(table.name):
            yield file, table


def inside_tables(model: Model, *kinds: str) -> Iterator[tuple[SourceFile, Part]]:
    for file, table in tables(model):
        for part in table.all(*kinds):
            yield file, part


@check("PBI-01")
def report_not_saved_as_text(project: Project) -> Iterator[Finding]:
    as_text = {PurePosixPath(path).stem for path in project.paths if path.lower().endswith((".pbip", ".pbir"))}
    for path in project.paths:
        name = PurePosixPath(path)
        if name.suffix.lower() == ".pbix" and name.stem not in as_text and not project.is_supplied(path):
            message = "This report is one closed file, so nobody can see what changed in it, and this tool can't read it"
            yield Finding("PBI-01", path, 0, message, "", "certain")


@check("PBI-02")
def saved_data_in_git(project: Project) -> Iterator[Finding]:
    if not project.has_git:
        return
    for path in project.paths:
        if path.endswith(".pbi/cache.abf"):
            message = "This is a copy of the report's data, and git doesn't ignore it"
            yield Finding("PBI-02", path, 0, message, "", "certain")
        elif path.endswith(".pbi/localSettings.json"):
            message = "These settings belong to one person's computer, and git doesn't ignore them"
            yield Finding("PBI-02", path, 0, message, "", "certain", "low")


@check("PBI-03")
def risky_relationships(project: Project) -> Iterator[Finding]:
    found = []
    for file, link in each(project, "relationship"):
        settings = link.settings
        ends = f"{settings.get('fromColumn', '?')} and {settings.get('toColumn', '?')}"
        if settings.get("toCardinality") == "many":
            message = f"{ends} are linked many-to-many, so totals can count a row more than once"
            found.append(Finding("PBI-03", file.path, link.line, message, ends))
        elif settings.get("crossFilteringBehavior") == "bothDirections" and settings.get("fromCardinality") != "one":
            message = f"The link between {ends} filters both ways, which can slow the report and change its totals"
            found.append(Finding("PBI-03", file.path, link.line, message, ends))
    yield from by_file(found)


def divisions(formula: str) -> Iterator[int]:
    """Where a formula divides by something that could be zero."""
    code = NOT_FORMULA.sub(lambda match: re.sub(r"[^\n]", "x", match[0]) if match[0][0] in "'[" else blank(match), formula)
    for match in re.finditer(r"/\s*(\S)", code):
        if not match[1].isdigit():
            yield match.start()


def blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match[0])


@check("PBI-04")
def unsafe_divisions(project: Project) -> Iterator[Finding]:
    found = []
    for file, part in each(project, "measure", "column", "calculationItem"):
        if GUARDED.search(part.value):
            continue
        for place in list(divisions(part.value))[:1]:
            line = part.value_line + part.value.count("\n", 0, place)
            message = f"'{part.name}' divides with /, so a zero or empty value below the line gives infinity or an error"
            found.append(Finding("PBI-04", file.path, line, message, part.value.split("\n")[part.value.count("\n", 0, place)].strip()[:90]))
    yield from by_file(found)


@check("PBI-05")
def labels_added_up(project: Project) -> Iterator[Finding]:
    found = []
    for model in models(project):
        for file, column in inside_tables(model, "column"):
            how = column.settings.get("summarizeBy", "")
            if how in ADDED_UP and LABEL.search(column.name) and not column.is_hidden:
                message = f"'{column.name}' is a label, but Power BI will show its {how} when somebody adds it to a chart"
                found.append(Finding("PBI-05", file.path, column.line, message, f"summarizeBy: {how}"))
    yield from by_file(found)


@check("PBI-06")
def no_date_table(project: Project) -> Iterator[Finding]:
    for model in filter(is_whole, models(project)):
        hidden = [(file, table) for file, table in model.all("table") if table.name.startswith(MADE_FOR_A_COLUMN)]
        own = any(table.settings.get("dataCategory") == "Time" for _, table in tables(model))
        if hidden:
            made = f"Power BI made {plural(len(hidden), 'hidden date table')}"
            message = f"{made}, one for each date column, instead of one shared table"
            if own:
                message = f"{made} that nothing needs, because the model has its own. Turn off 'Auto date/time'"
            yield Finding("PBI-06", hidden[0][0].path, 0, message, "", "certain", "low" if own else "")
        if own or hidden:
            continue
        for file, part in model.all("measure", "column", "calculationItem"):
            if used := TIME_FUNCTION.search(part.value):
                message = f"'{part.name}' uses {used[1].upper()}, but no table is marked as the date table"
                yield Finding("PBI-06", file.path, part.line, message, used[1])
                break


@check("PBI-07")
def sources_written_in(project: Project) -> Iterator[Finding]:
    found: dict[tuple[str, str], list[Finding]] = {}
    for file in project.files:
        if file.suffix not in (".tmdl", ".bim", ".pq") or project.is_supplied(file.path):
            continue
        text = file.text.replace('\\"', '" ') if file.suffix == ".bim" else file.text
        for pattern, message in (
            (WRITTEN_PATH, "The data is read from a folder on one computer, so nobody else can refresh this report"),
            (WRITTEN_SERVER, "The server's name is written into the query, so moving from test to live means editing it"),
        ):
            for match in pattern.finditer(text):
                place = Finding("PBI-07", file.path, file.line_of(match.start()), message, match["what"])
                found.setdefault((message, match["where"]), []).append(place)
    # One parameter replaces every copy of the same server, so it's one problem however many tables use it.
    for (message, _), (first, *more) in found.items():
        yield replace(first, message=f"{message} ({len(more)} more like this)" if more else message)


@check("PBI-08", "PBI-09")
def unlabelled_measures(project: Project) -> Iterator[Finding]:
    """One finding for each model, because the same person fixes them all in one go."""
    for model in models(project):
        shown = [(file, part) for file, part in inside_tables(model, "measure") if not part.is_hidden]
        plain = [
            (file, part) for file, part in shown
            if not {"formatString", "formatStringDefinition"} & set(part.settings) and not GIVES_TEXT.search(part.value)
        ]  # fmt: skip
        silent = [(file, part) for file, part in shown if not (part.description or part.settings.get("description"))]
        for rule, lacking, what, confidence in (
            ("PBI-08", plain, "number format", "likely"), ("PBI-09", silent, "description", "certain"),
        ):  # fmt: skip
            if lacking:
                names = some([part.name for _, part in lacking])
                message = f"{plural(len(lacking), 'measure')} in this model with no {what}: {names}"
                yield Finding(rule, lacking[0][0].path, lacking[0][1].line, message, names, confidence)


@check("PBI-10")
def money_as_float(project: Project) -> Iterator[Finding]:
    found = []
    for model in models(project):
        for file, column in inside_tables(model, "column"):
            if column.settings.get("dataType") == "double" and re.search(rf"(?i){MONEY}", column.name) and not A_RATE.search(column.name):
                message = f"Money column '{column.name}' uses an inexact decimal type"
                found.append(Finding("PBI-10", file.path, column.line, message, "dataType: double"))
    yield from by_file(found)
