"""Find secrets, and hide them from every report."""

import re
from collections.abc import Iterator

SECRET_PATTERNS = {
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "Google key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "AI service key": re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    "private key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "password in a URL": re.compile(r"\b[a-z][a-z0-9+]{0,20}://[^\s:/@'\"]{1,100}:(?P<value>[^\s@'\"/]{3,})@"),
}
# Text each pattern can't match without. Looking for these first is far quicker on large files.
MARKERS = {
    "AWS access key": ("AKIA", "ASIA"),
    "GitHub token": ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
    "Slack token": ("xox",),
    "Google key": ("AIza",),
    "AI service key": ("sk-",),
    "private key": ("PRIVATE KEY",),
    "password in a URL": ("://",),
}
NAME_MARKERS = ("password", "passwd", "pwd", "secret", "apikey", "api_key", "accesskey", "access_key", "token")
# A name such as DB_PASSWORD, then = or :, then a quoted value (or an unquoted one in settings files).
# The lengths are limited because long runs of text, such as images saved in notebooks, are slow to search.
_NAME = r"(?i:[\w-]{0,40}(?:password|passwd|pwd|secret|api_?key|access_?key|token)[\w-]{0,40})"
QUOTED_SECRET = re.compile(rf"\b{_NAME}['\"]?\s*[:=]\s*(?P<quote>['\"])(?P<value>[^'\"\n]{{6,}})(?P=quote)")
PLAIN_SECRET = re.compile(
    rf"(?m)^\s*(?:export\s+|-\s*)?{_NAME}[ \t]*[:=][ \t]*(?P<value>[^\s'\"#]{{6,}})[ \t]*(?:#.*)?$"
)
NAME_WORD = re.compile(r"(?i)password|passwd|pwd|secret|api_?key|access_?key|token")
LOOK_BACK, LOOK_AHEAD = 60, 3000
NOT_A_SECRET = re.compile(
    r"(?i)[<>{}$%()\[\]]|^(?:change|replace|your|example|dummy|placeholder|test|sample|fake|none|null|true|false"
    r"|required|optional|redacted|secret$|password$|pass$|token$|\*+|x+$|\.+$)"
    r"|change[_-]?(?:me|this|it)|choose[_-]|replace[_-]|os\.|env\b"
    r"|[_-]here$|^/"
)
HIDDEN = "[hidden]"

# Finding a secret has to be careful, or every report fills with false alarms. Hiding one has to be greedy: anything
# given to a password-like name is hidden, even when it looks like a variable, a call or a sentence.
SENSITIVE_NAME = (
    r"(?i:pass(?:word|wd|phrase)|pwd|secret|credential|token|authorization|identified|signature"
    r"|(?:api|access|account|private|fernet|encryption|signing|storage|shared|master)[_.-]?key"
    r"|(?:[_.-]|\b(?:db|pg|my|user))pass\b)"
)
GIVEN_TO_NAME = re.compile(
    rf"{SENSITIVE_NAME}[\w.-]{{0,40}}(?:"
    r"(?P<comma>['\"][ \t]{0,20},[ \t]*)"  # .option("password", "...")
    r"|['\"]?\]?(?P<sign>[ \t]{0,20}[!:=]{1,3}>?[ \t]*)"  # password = ..., "password": ..., ["password"] = ...
    r"|(?P<tag></name>\s{0,20}<value>|>)"  # <password>...
    r"|[ \t]{1,20}(?i:(?:to|is|was|by|of|as)[ \t]{1,20})?(?=['\"`]))"  # PASSWORD '...'
)
LINE_START = re.compile(r"(?i)[\s>|*'\"`-]*(?:(?:export|set|env|arg|local|readonly)\s+)?[\w.-]*")
LITERAL = re.compile(
    r"(?s)[A-Za-z]{0,2}(?:(?P<triple>\"\"\"|\'\'\')(?P<block>.*?)(?:(?P=triple)|\Z)"
    r"|(?P<quote>['\"`])(?P<inside>(?:\\.|(?!(?P=quote))[^\n\\])*)(?:(?P=quote)|(?=\n)|\Z))"
)
JOINED = re.compile(r"[ \t]*\+?[ \t]*(?=[A-Za-z]{0,2}['\"`])")
GLUED = re.compile(r"[^\s,;:)\]}>'\"`]*")
CONTINUES = re.compile(r"[ \t]*(?:(?:or|if|and)\b|\|\||[+%?]|\.\w)")
# The only things shown after a password-like name. Each one is a reference or a fixed word, never the value itself.
# A placeholder has to have such a name too, as ${DB_PASSWORD} does, because a real password can look like {x7Kq}.
REFERENCE = re.compile(
    rf"\[hidden\]|\$?\{{\w{{0,40}}(?:{SENSITIVE_NAME}|pw)\w{{0,40}}\}}|\{{\{{\s*\w{{0,40}}{SENSITIVE_NAME}\w{{0,40}}\s*\}}\}}"
    r"|os\.environ\[(['\"])\w+\1\]"
    r"|os\.(?:getenv|environ\.get)\((['\"])\w+\2\)|(?i:none|null|true|false)\b"
)
ENDS_HERE = re.compile(r"[ \t]*(?:$|[,;)\]}&'\"@\n]|#|--|//)")
OPENS_BLOCK = re.compile(r"[ \t]*(?:\(|\\|[|>][+-]?)[ \t]*\n(?:[ \t]+[^\n]*(?:\n|\Z))+")
ADDRESS = re.compile(r"://(?P<rest>[^\s'\"`]+)")
OTHER_SECRETS = (
    re.compile(r"(?s)-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*-----|\Z)"),
    re.compile(r"(?i)\bbearer[ \t]+(?P<value>(?![a-z]+[.,;:]?(?:\s|$))[^\s'\"`]{4,})"),
    re.compile(r"(?i)[?&;]sig=(?P<value>[^\s&'\"`]+)"),
    re.compile(rf"--[\w-]{{0,40}}{SENSITIVE_NAME}[\w-]{{0,40}}(?:[ \t]|\\\n)+(?P<value>[^\s'\"`-]\S*)"),
    re.compile(r"(?<!\S)(?:-u|--user)[ \t=]*['\"]?[^\s:'\"]+:(?P<value>[^\s'\"]+)"),
)
# Reports show short excerpts, which can cut a secret in half. These also match the first half.
CUT_SHORT = (
    re.compile(r"://[^\s:/@'\"]+:(?!\d{2,5}/)(?P<value>[^\s@'\"]{3,})$"),
    re.compile(r"(?P<value>\b(?:AKIA|ASIA|gh[pousr]_|github_pat_|xox[abprs]-|AIza|sk-)[\w-]{4,}|-----BEGIN .*)$"),
)
INVISIBLE = r"\x00-\x08\x0b-\x1f\x7f-\x9f"
INSIDE_A_WORD = re.compile(rf"(?<=\w)[{INVISIBLE}]+(?=\w)")
CONTROL_CHARACTERS = re.compile(rf"[{INVISIBLE}]")
SHORTEST_PIECE = 4


def is_real_value(value: str) -> bool:
    """Tell a likely secret from a placeholder, a variable or a description."""
    return not NOT_A_SECRET.search(value) and " " not in value.strip()


def find_secrets(text: str, *, settings_file: bool = False) -> list[tuple[int, str]]:
    """Return (position, kind) for each likely secret. The value itself is never returned."""
    found = []
    for kind, pattern in SECRET_PATTERNS.items():
        if not any(marker in text for marker in MARKERS[kind]) or (kind == "password in a URL" and "@" not in text):
            continue
        for match in pattern.finditer(text):
            if "value" not in pattern.groupindex or is_real_value(match["value"]):
                found.append((match.start(), kind))
    for position, value in named_values(text, settings_file=settings_file):
        if is_real_value(value):
            found.append((position, "password or key"))
    return sorted(set(found))


def named_values(text: str, *, settings_file: bool) -> Iterator[tuple[int, str]]:
    """Values given to a name such as DB_PASSWORD. Only looks near those words, which is quick on huge files."""
    lowered = text.lower()
    if not any(marker in lowered for marker in NAME_MARKERS):
        return
    for word in NAME_WORD.finditer(text):
        line_start = text.rfind("\n", 0, word.start()) + 1
        start = max(line_start, word.start() - LOOK_BACK)
        nearby = text[start : word.end() + LOOK_AHEAD]
        patterns = [QUOTED_SECRET, PLAIN_SECRET] if settings_file and start == line_start else [QUOTED_SECRET]
        for pattern in patterns:
            match = pattern.search(nearby)
            if match and match.start() <= word.start() - start:
                yield start + match.start(), match["value"]


def redact(text: str, source: str = "") -> str:
    """Hide secret values and remove characters that could disturb a terminal.

    Give the lines an excerpt came from as `source`, so a value quoted without its name is hidden too.
    """
    text, _ = hide(text)
    if source:
        for value in sorted(hide(source)[1], key=len, reverse=True):
            if len(value) >= SHORTEST_PIECE:
                text = text.replace(value, HIDDEN)
            piece = text.strip(" \t\n'\"`")
            if len(piece) >= SHORTEST_PIECE and piece in value:
                return HIDDEN
    return text


def hide(text: str) -> tuple[str, list[str]]:
    """Return the text with its secrets hidden, and the values that were hidden."""
    values: list[str] = []

    def cover(match: re.Match) -> str:
        group = "value" if "value" in match.re.groupindex else 0
        if REFERENCE.fullmatch(match[group]):
            return match[0]
        values.append(match[group])
        start, end = match.start(group) - match.start(), match.end(group) - match.start()
        return match[0][:start] + HIDDEN + match[0][end:]

    def cover_address(match: re.Match) -> str:
        login, at, place = match["rest"].rpartition("@")
        user, colon, password = login.partition(":")
        if not (at and colon and password) or REFERENCE.fullmatch(password):
            return match[0]
        values.append(password)
        return f"://{user}:{HIDDEN}@{place}"

    text = CONTROL_CHARACTERS.sub(" ", INSIDE_A_WORD.sub("", text))
    text = OTHER_SECRETS[0].sub(cover, text)
    text = hide_named_values(text, values)
    text = ADDRESS.sub(cover_address, text)
    for pattern in (*OTHER_SECRETS[1:], *SECRET_PATTERNS.values(), *CUT_SHORT):
        text = pattern.sub(cover, text)
    return text, values


def hide_named_values(text: str, values: list[str]) -> str:
    """Hide whatever is given to a password-like name."""
    kept, position = [], 0
    while match := GIVEN_TO_NAME.search(text, position):
        start = match.end()
        end, shown = value_after(text, match)
        kept += [text[position:start], shown]
        if end > start and shown != text[start:end]:
            whole = text[start:end]
            values += [whole.strip(" \t\n'\"`"), *re.findall(r"['\"`]([^'\"`\n]+)['\"`]", whole)]
        position = end
    return "".join(kept) + text[position:]


def value_after(text: str, name: re.Match) -> tuple[int, str]:
    """Where the value given to this name ends, and what to show in its place."""
    start = name.end()
    line_end = text.find("\n", start)
    line_end = len(text) if line_end < 0 else line_end
    if literal := LITERAL.match(text, start):
        return quoted_value(text, literal, line_end)
    if block := OPENS_BLOCK.match(text, start):
        return block.end(), HIDDEN + "\n"
    rest = text[start:line_end]
    if not rest.strip():
        return start, ""
    if name["tag"]:
        length = rest.find("<")
        return (line_end if length < 0 else start + length), HIDDEN if length else ""
    if (reference := REFERENCE.match(rest)) and (reference[0] == HIDDEN or ENDS_HERE.match(rest, reference.end())):
        return start + reference.end(), reference[0]
    if name["sign"] == "=" and not starts_its_line(text, name.start()):
        # One of several settings on a line, such as Password=...;Database=shop or --password=... --host=db.
        length = rest.find(";") if ";" in rest else re.match(r"[^\s&'\"`]*", rest).end()
        if "(" not in rest[:length] and rest[length : length + 1] not in ("'", '"', "`"):
            return start + length, HIDDEN if length else ""
    return line_end, HIDDEN


def quoted_value(text: str, literal: re.Match, line_end: int) -> tuple[int, str]:
    """The same for a value in quotes, with any pieces joined on to it."""
    first, end, pieces = literal, literal.end(), 1
    while (joined := JOINED.match(text, end)) and (following := LITERAL.match(text, joined.end())):
        end, pieces = following.end(), pieces + 1
    glued = GLUED.match(text, end)
    if CONTINUES.match(text, end):
        end = max(end, line_end)
    elif glued[0]:
        end = glued.end()
    inside = first["block"] if first["triple"] else first["inside"]
    if pieces == 1 and end == first.end() and (not inside or REFERENCE.fullmatch(inside)):
        return end, first[0]
    mark = first["triple"] or first["quote"]
    return end, f"{mark}{HIDDEN}{mark}"


def starts_its_line(text: str, position: int) -> bool:
    before = text[text.rfind("\n", 0, position) + 1 : position]
    return len(before) <= LOOK_AHEAD and LINE_START.fullmatch(before) is not None
