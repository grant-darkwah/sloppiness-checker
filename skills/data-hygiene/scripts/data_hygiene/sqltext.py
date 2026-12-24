"""Split SQL into statements, and find SQL written inside Python code."""

import ast
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

try:
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError
except ImportError:  # the text-based SQL checks still work without it
    sqlglot = exp = None

    class SqlglotError(Exception):
        """Stand-in, so the except clause below is always valid."""


logging.getLogger("sqlglot").setLevel(logging.CRITICAL)

TOKEN = re.compile(
    r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|\"[^\"\n]*\"|\$(?P<tag>\w*)\$.*?\$(?P=tag)\$|(?m:^[ \t]*\\[^\n]*)|;",
    re.S,
)
TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)
STARTS_LIKE_SQL = re.compile(
    r"\s*(?:SELECT\s|WITH\s+\w+\s+AS|INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|CREATE\s+(?:OR|TABLE|TEMP|SCHEMA"
    r"|NAMESPACE|VIEW|DATABASE|MATERIALIZED|INDEX|UNLOGGED|EXTERNAL)|MERGE\s+INTO|ALTER\s+TABLE|TRUNCATE\s|COPY\s"
    r"|DROP\s+(?:TABLE|SCHEMA|VIEW|NAMESPACE))",
    re.I,
)


@dataclass(frozen=True)
class Statement:
    """One SQL statement and where it starts."""

    path: str
    line: int
    text: str
    embedded: bool = False

    @cached_property
    def code(self) -> str:
        return hide_comments(self.text)

    def is_kind(self, pattern: str) -> bool:
        return re.match(rf"\s*(?:{pattern})\b", self.code, re.I) is not None

    @cached_property
    def tree(self):
        """The parsed statement, or None when the parser is missing or can't read it."""
        if sqlglot is None:
            return None
        for dialect in ("postgres", "spark"):
            try:
                return sqlglot.parse_one(self.text, read=dialect)
            except (SqlglotError, RecursionError, ValueError, AttributeError):
                continue
        return None

    @property
    def failed(self) -> bool:
        """Whether a check wanted the parsed statement and couldn't have it."""
        return "tree" in self.__dict__ and self.tree is None

    def line_of(self, node) -> int:
        """Find a node's line from the first name inside it."""
        for name in node.find_all(exp.Identifier):
            if "line" in name.meta:
                return self.line + name.meta["line"] - 1
        return self.line

    def line_at(self, offset: int) -> int:
        return self.line + self.text.count("\n", 0, offset)


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match[0])


def hide_comments(text: str) -> str:
    """Replace comments with spaces so positions and line numbers stay the same."""
    return TOKEN.sub(lambda m: _blank(m) if m[0].startswith(("--", "/*")) else m[0], text)


def fill_templates(text: str) -> str:
    """Turn dbt's template code into plain SQL on the same lines, so line numbers stay right."""

    def fill(match: re.Match) -> str:
        code = match[0]
        named = re.match(r"\{\{-?\s*(?:ref|source)\s*\((?:[^()]*,)?\s*['\"](\w+)['\"]\s*\)\s*-?\}\}", code)
        if named:
            name = named[1]
        elif code.startswith("{{") and not re.match(r"\{\{-?\s*config\b", code):
            name = "placeholder"
        else:
            name = ""  # a setting, a comment or an if: nothing of it is left in the SQL
        if "\n" in code:
            return name + "\n" * code.count("\n") + " "
        return name[: len(code)].ljust(len(code))

    return TEMPLATE.sub(fill, text)


def split_statements(path: str, text: str, first_line: int = 1, *, embedded: bool = False) -> list[Statement]:
    """Split on semicolons, ignoring those inside quotes, comments and function bodies."""
    if "{{" in text or "{%" in text or "{#" in text:
        text = fill_templates(text)
    text = TOKEN.sub(lambda m: _blank(m) if m[0].lstrip().startswith("\\") else m[0], text)
    statements, start = [], 0
    line, counted = first_line, 0
    ends = [match.start() for match in TOKEN.finditer(text) if match[0] == ";"] + [len(text)]
    for end in ends:
        piece = text[start:end]
        code = hide_comments(piece)
        if code.strip():
            # Start at the first real word, so the line number skips leading comments.
            lead = len(code) - len(code.lstrip())
            line, counted = line + text.count("\n", counted, start + lead), start + lead
            statements.append(Statement(path, line, piece[lead:], embedded))
        start = end + 1
    return statements


def python_strings(tree: ast.AST) -> Iterator[tuple[ast.AST, str]]:
    """Yield each string in the code, with {placeholders} replaced by a plain name."""
    inside = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in ast.walk(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = [part.value if isinstance(part, ast.Constant) else "placeholder" for part in node.values]
            yield node, "".join(parts)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
            yield node, node.value


def looks_like_sql(text: str) -> bool:
    return STARTS_LIKE_SQL.match(hide_comments(text)) is not None
