"""Find secrets, and hide them in written text such as messages and notes. See secret_lines.py for quoted code."""

import re
from collections.abc import Iterator
from functools import lru_cache
from typing import NamedTuple

from .service_keys import MARKERS, SECRET_PATTERNS

NAME_MARKERS = (
    "password", "passwd", "pwd", "secret", "apikey", "api_key", "accesskey", "access_key", "token", "identified",
)  # fmt: skip
# A name such as DB_PASSWORD, then = or :, then a quoted value (or an unquoted one in settings files).
# The lengths are limited because long runs of text, such as images saved in notebooks, are slow to search.
_WORD = r"(?:password|passwd|pwd|secret(?:\.key)?|api[_.]?key|access[_.]?key|(?<!max_)(?<!num_)token)"
# password_file, SECRET_NAME and API_KEY_HEADER say where a secret is or what it's called.
_ABOUT_IT = (
    r"(?:name|header|path|file|url|uri|arn|type|field|column|prefix|scope|expiry|ttl|policy|length|limit|count|label)"
)
_NAME = rf"(?i:[\w-]{{0,40}}{_WORD}(?![\w-]*{_ABOUT_IT}(?![\w-]))[\w-]{{0,40}})"
QUOTED_SECRET = re.compile(rf"\b{_NAME}['\"]?\s*[:=]\s*(?P<quote>['\"])(?P<value>[^'\"\n]{{6,}})(?P=quote)")
PLAIN_SECRET = re.compile(
    rf"(?m)^\s*(?:export\s+|-\s*)?(?:[\w-]{{1,40}}\.){{0,6}}{_NAME}[ \t]*[:=][ \t]*"
    r"(?P<value>[^\s'\"#]{6,})[ \t]*(?:#.*)?$"
)
# Other ways to give a password, each with its own surroundings.
_ODD = r"(?=[^\s'\"`]*[\d!@#%^&*+~?])"  # with a digit or a sign, which an ordinary word in a sentence doesn't have
GIVEN_DIRECTLY = tuple(
    re.compile(pattern)
    for pattern in (
        # os.getenv("DB_PASSWORD", "...") and .option("password", "...")
        rf"(?:getenv|\.get|\.pop|\.setdefault|\.option|\.config|\.set|\.setProperty)\(\s*['\"](?:[\w-]{{1,40}}\.){{0,6}}{_NAME}['\"]\s*,\s*"
        r"(?:default\s*=\s*)?(?P<quote>['\"])(?P<value>[^'\"\n]{6,})(?P=quote)",
        rf"\$\{{{_NAME}:?-(?P<value>[^}}\s'\"]{{6,}})\}}",  # ${DB_PASSWORD:-...}
        r"(?i)\b(?:PASSWORD|IDENTIFIED\s+BY)\s*=?\s*'(?P<value>[^'\n]{6,})'",  # in SQL
        rf"(?<![\w-])--{_NAME}(?:=|[ \t]+)(?P<quote>['\"])(?P<value>[^'\"\n]{{6,}})(?P=quote)",
        rf"(?<![\w-])--{_NAME}(?:=|[ \t]+){_ODD}(?P<value>[^\s'\"`-][^\s'\"`]{{5,}})",
        r"(?i);\s*(?:password|pwd)\s*=\s*(?P<value>[^\s;'\"]{6,})",  # "Server=db;Password=..."
        rf"(?i)\bpassword\b[*_]{{0,2}}\s*(?::|=|\bis\b)[*_]{{0,2}}\s*`{_ODD}(?P<value>[^`\s]{{6,}})`",  # in a document
    )
)
NAME_WORD = re.compile(r"(?i)password|passwd|pwd|secret|api_?key|access_?key|token|identified")
LOOK_BACK, LOOK_AHEAD = 60, 3000
NOT_A_SECRET = re.compile(
    r"(?i)[<>{}()\[\]]|%(?![0-9a-f]{2})|\$[\w{(]|^(?:change|replace|your|example|dummy|placeholder|test|sample|fake|none|null|true|false"
    r"|required|optional|redacted|secret$|password$|pass$|token$|\*+|x+$|\.+$)"
    r"|change[_-]?(?:me|this|it)|choose[_-]|replace[_-]|os\.|env\b"
    r"|[_-]here$|^/"
)
HIDDEN = "[hidden]"
LONGEST_LINE = 2000  # longer lines are never shown, so an odd file can't slow the masking down

# Finding a secret has to be careful, or every report fills with false alarms. Hiding one has to be greedy.
SENSITIVE_NAME = (
    r"(?i:password|passwd|passphrase|passcode|secret|credential|\bcreds\b|authorization|identified[ \t]+by"
    r"|(?<!max_)(?<!num_)token(?!i[sz])|airflow_conn|\bdsn\b|conn(?:ection)?_?(?:str(?:ing)?|uri|url)\b"
    r"|(?:api|access|account|private|fernet|encryption|signing|storage|shared|master|consumer|hmac|ssh)[ _.-]?key"
    r"|[a-z]_?pwd|\bpwd(?=['\"\]]*[ \t]*[:=])|[a-z]_pw\b|\bpw(?=['\"\]]*[ \t]*[:=])|[a-z]_pass\b"
    r"|\b(?:db|pg|my|user|snow|sql|ftp|smtp|admin|root|key|store)pass\b"
    r"|\bpass(?=['\"]|\]|[ \t]*=)|(?-i:\bpass(?=:(?:\s|$)))|\bpw_|\bsalt(?=['\"\]]*[ \t]*[:=])"
    # Settings such as STRIPE_KEY, but not PRIMARY_KEY and other keys of a table.
    r"|(?-i:(?<!PRIMARY)(?<!FOREIGN)(?<!UNIQUE)(?<!NATURAL)(?<!BUSINESS)(?<!SORT)(?<!DIST)(?<!JOIN)(?<!MERGE)(?<!PARTITION)"
    r"(?<!CLUSTER)(?<=[A-Z0-9])_(?:KEY|PAT)(?=['\"\]]*[ \t]*[:=])))"
)
NAMED = re.compile(SENSITIVE_NAME)
# Every name above holds one of these, so text without them needs no slower search.
CORES = ("pass", "pw", "secret", "cred", "author", "dent", "token", "conn", "dsn", "key", "salt", "_pat")
# The only things ever shown after such a name: a reference or a fixed word, never the value itself. A placeholder
# needs a password-like name too, as ${DB_PASSWORD} has, because a real password can look like {x7Kq}.
REFERENCE_TEXT = (
    rf"(?:\[hidden\]|\$?\{{\w{{0,40}}(?:{SENSITIVE_NAME}|pw)\w{{0,40}}\}}"
    rf"|\{{\{{\s{{0,5}}\w{{0,40}}{SENSITIVE_NAME}\w{{0,40}}\s{{0,5}}\}}\}}"
    r"|os\.environ\[['\"]\w+['\"]\]|os\.(?:getenv|environ\.get)\(['\"]\w+['\"]\)|(?i:none|null|true|false)\b)"
)
REFERENCE = re.compile(REFERENCE_TEXT)
GIVEN_TO_NAME = re.compile(
    rf"(?<![\w.-])(?P<open>['\"]?)[\w.-]{{0,120}}{SENSITIVE_NAME}[\w.{{}}-]{{0,120}}(?:"
    r"(?P<comma>(?<!\.md)(?<!\.py)(?<!\.sql)(?<!\.yml)(?<!\.json)(?<!\.txt)(?<!\.env)['\"][ \t]{0,20},[ \t]*)"
    r"|['\"]?\]?(?P<sign>[ \t]{0,20}[!:=]{1,3}>?[ \t]*)"
    r"|(?P<tag></name>\s{0,20}<value>|>)"
    r"|[ \t]{1,20}(?i:(?:to|is|was|by|of|as)[ \t]{1,20})?(?=['\"`]))"
)
LINE_START = re.compile(r"(?i)[\s>|*'\"`-]*(?:(?:export|set|env|arg|local|readonly)\s+)?[\w.-]*")
LITERAL = re.compile(
    r"(?s)[A-Za-z]{0,2}(?:(?P<triple>\"\"\"|\'\'\')(?P<block>.*?)(?:(?P=triple)|\Z)"
    r"|(?P<quote>['\"`])(?P<inside>(?:\\.|(?!(?P=quote))[^\n\\])*)(?:(?P=quote)|(?=\n)|\Z))"
)
JOINED = re.compile(r"[ \t]*\+?[ \t]*(?=[A-Za-z]{0,2}['\"`])")
GLUED = re.compile(r"[^\s,;:)\]}>'\"`]*")
CONTINUES = re.compile(r"[ \t]*(?:(?:or|if|and)\b|\|\||[+%?]|\.\w)")
ENDS_HERE = re.compile(r"[ \t]*(?:$|[,;)\]}&'\"@\n]|#|--|//)")
OPENS_BLOCK = re.compile(r"[ \t]*(?:\(|\\|[|>][+-]?)[ \t]*\n(?:[ \t]+[^\n]*(?:\n|\Z))+")
ADDRESS = re.compile(r"://(?P<rest>[^\s'\"`]+)")
PRIVATE_KEY = re.compile(r"(?s)-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*-----|\Z)")
# Words that follow "password" in an ordinary sentence. Any other word there could be the password.
ORDINARY = (
    r"(?:\w+(?:ed|en|ing|ly|tion|ment)|a|an|and|any|are|as|at|be|because|before|but|by|can|column|columns|do|does|each"
    r"|example|expiry|field|fields|file|files|for|from|has|have|hash|hashes|here|if|in|into|is|isn't|it|its|kept|keys"
    r"|length|manager|may|must|name|names|never|no|not|of|on|only|or|out|outside|policy|reset|rules?|safe|sent|set"
    r"|should|so|store|that|the|their|there|these|this|to|too|values?|variables?|was|were|when|where|which|while|will"
    r"|with|without|visible|weak|strong|real|fake|wrong|public|plain|empty|optional|available|different|same|unsafe|clear"
    r"|correct|good|bad|long|short|old|new|unique|secure|still|also|just|now|then|always|hard|too|one|two|both|all)"
)
WRITTEN_VALUE = re.compile(
    rf"{SENSITIVE_NAME}s?['\"`]?[ \t]+(?:(?P<verb>is|was|to|are|as)[ \t]+)?(?!(?i:{ORDINARY})\b[^\w]*(?:\s|$))"
    r"(?P<value>[^\s=:!]\S*?)(?=[.,;:)'\"`]*(?:\s|$))"
)
# "The password for the etl user is ...", "use ... as the password"
STATED_VALUE = re.compile(
    rf"(?:(?<=\bis )|(?<=\bas )|(?<=\b[Uu]se ))(?!(?i:{ORDINARY})(?:\W|$))(?P<value>[^\s\[]+?)(?=[.,;:)]*(?:\s|$))"
)
AFTER_NAME = re.compile(
    rf"(?P<name>{SENSITIVE_NAME}s?['\"]?[ \t]+)(?!\[hidden\]|(?i:{ORDINARY}|bucket|budget|check|constant|count|format"
    r"|came|comes|contains|changes|appears|belongs|ends|exists|expires?|found|gets|goes|had|holds|lives|looks|made|matches"
    r"|means|needs|opens|points|protects|reads?|refers|remains|rotates|shown|sits|starts|stays|uses|works|after|if|since"
    r"|through|until|via|we|who|you|aren|can|couldn|didn|doesn|hasn|isn|might|wasn|won|would|wouldn"
    r"|id|key|limit|line|placeholder|prompt|sample|size|storage|string|test|tests|text|type|url|used|vault)\b)[^\s.,;:!?]+"
)
PLAIN_WORD = re.compile(r"[A-Z]?[a-z'-]+|[A-Z]+")
SAYS_WHO = re.compile(r"(?i)\b(?:user(?:name)?|login|account|log ?in|sign ?in)\b")
OTHER_SECRETS = (
    re.compile(r"(?i)\bbearer[ \t]+(?P<value>(?![a-z]+[.,;:]?(?:\s|$))[^\s'\"`]{4,})"),
    re.compile(r"(?i)[?&;](?:\w{0,20}key|code|app_?id|sig|signature|auth)=(?P<value>[^\s&'\"`]+)"),
    re.compile(r"(?i)(?:hooks\.slack\.com/services|/webhooks?)/(?P<value>[^\s'\"`]+)"),
    re.compile(rf"(?<![\w-])--[\w-]{{0,40}}{SENSITIVE_NAME}[\w-]{{0,40}}(?:[ \t]|\\\n)+(?P<value>[^\s'\"`-]\S*)"),
    re.compile(r"(?<![\w/.:@-])\w{1,60}/(?P<value>[^\s/'\"@]{3,60})@(?!v?\d)[\w.-]+"),  # sqlplus etl/...@db
    re.compile(r"(?<!\S)(?:-[a-zA-Z]{0,8}u|--user)[ \t=]{0,3}['\"]?[^\s:'\"=]+:(?P<value>[^\s'\"]+)"),
)
# Reports show short excerpts, which can cut a secret in half. These also match the first half.
CUT_SHORT = (
    re.compile(r"://[^\s:/@'\"]*:(?!\d{2,5}(?:/|$))(?P<value>[^\s@'\"]{3,})$"),
    re.compile(r"(?P<value>\b(?:AKIA|ASIA|gh[pousr]_|github_pat_|xox[abprs]-|AIza|sk-)[\w-]{4,}|-----BEGIN .*)$"),
)
# A second layer that doesn't depend on what stands around a secret: letters and digits mixed as a generated key mixes
# them, once the everyday technical names that do the same are taken away. "commit 1a2b3c4" is the tool's own wording.
MIXED_TOKEN = re.compile(r"(?<!commit )(?<![A-Za-z0-9])[A-Za-z0-9]{6,}(?![A-Za-z0-9])")
EVERYDAY_MIX = re.compile(
    r"(?i)s3a?|sha\d+|md5|base64|b64|utf\d+|u?int\d+|float\d+|decimal\d+|x86|amd64|arm64|h2|p\d\d|ec2|k8s|i18n|e2e|oauth2"
    r"|http2|psycopg2|log4j|db2|neo4j|mp[34]|gp[23]|iso8601|q[1-4]|fy\d+|v\d+|(?:19|20)\d\d|\d+(?:ms|[smhdkx]|[kmgt]b|th|st|nd|rd)\b"
)
INVISIBLE = r"\x00-\x08\x0b-\x1f\x7f-\x9f"
INSIDE_A_WORD = re.compile(rf"(?<=\w)[{INVISIBLE}]+(?=\w)")
CONTROL_CHARACTERS = re.compile(rf"[{INVISIBLE}]")


class SecretValues(NamedTuple):
    """Values taken from lines that may hold a password. They stay in memory, only to hide them elsewhere."""

    unusual: frozenset[str] = frozenset()  # hidden wherever they appear
    ordinary: frozenset[str] = frozenset()  # plain words, hidden only in a sentence about a password


NO_VALUES = SecretValues()


def is_real_value(value: str) -> bool:
    """Tell a likely secret from a placeholder, a variable or a description."""
    return not NOT_A_SECRET.search(value) and " " not in value.strip()


def find_secrets(text: str, *, settings_file: bool = False) -> list[tuple[int, str]]:
    """Return (position, kind) for each likely secret. The value itself is never returned."""
    return sorted({(start, kind) for start, _, kind in secret_places(text, settings_file=settings_file)})


def secret_places(text: str, *, settings_file: bool = False) -> list[tuple[int, int, str]]:
    """Return (start, end, kind) for each likely secret, from its name to the end of its value."""
    found = []
    for kind, pattern in SECRET_PATTERNS.items():
        if not any(marker in text for marker in MARKERS[kind]) or (kind == "password in a URL" and "@" not in text):
            continue
        for match in pattern.finditer(text):
            if "value" not in pattern.groupindex or is_real_value(match["value"]):
                block = PRIVATE_KEY.match(text, match.start()) if kind == "private key" else None
                found.append((match.start(), (block or match).end(), kind))
    for start, end, value in named_values(text, settings_file=settings_file):
        if is_real_value(value):
            found.append((start, end, "password or key"))
    return sorted(set(found))


def named_values(text: str, *, settings_file: bool) -> Iterator[tuple[int, int, str]]:
    """Values given to a name such as DB_PASSWORD. Only looks near those words, which is quick on huge files."""
    lowered = text.lower()
    if not any(marker in lowered for marker in NAME_MARKERS):
        return
    for word in NAME_WORD.finditer(text):
        line_start = text.rfind("\n", 0, word.start()) + 1
        start = max(line_start, word.start() - LOOK_BACK)
        nearby = text[start : word.end() + LOOK_AHEAD]
        patterns = [QUOTED_SECRET, *GIVEN_DIRECTLY]
        if settings_file and start == line_start:
            patterns.append(PLAIN_SECRET)
        for pattern in patterns:
            match = pattern.search(nearby)
            if match and match.start() <= word.start() - start:
                yield start + match.start(), start + match.end(), match["value"]


def names_a_secret(text: str) -> bool:
    lowered = text.casefold()
    return any(core in lowered for core in CORES) and NAMED.search(text) is not None


def looks_generated(token: str) -> bool:
    return re.search(r"[A-Za-z]\d+[A-Za-z]|\d[A-Za-z]+\d", EVERYDAY_MIX.sub("", token)) is not None


def looks_random(token: str) -> bool:
    """Tell a generated key from a name such as OrdersLoader2024, by how often its kind of character changes."""
    kinds = ["d" if c.isdigit() else "u" if c.isupper() else "l" for c in token if c.isalnum()]
    changes = sum(first != second for first, second in zip(kinds, kinds[1:], strict=False))
    return len(token) >= 12 and len(set(kinds)) == 3 and changes > len(token) / 3


@lru_cache(maxsize=2000)  # the same message often comes back for many places
def redact(text: str, values: SecretValues = NO_VALUES) -> str:
    """Hide the secrets in a message, note or other written text, and characters that could disturb a terminal.

    `values` are the ones seen in the project, so they're hidden however the text mentions them.
    """
    for value in sorted((value for value in values.unusual if value in text), key=len, reverse=True):
        text = text.replace(value, HIDDEN)
    about_password = names_a_secret(text[:LONGEST_LINE])
    text, _ = hide(text)
    if about_password:
        for value in sorted((value for value in values.ordinary if value in text), key=len, reverse=True):
            text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", HIDDEN, text)
        about_a_login = SAYS_WHO.search(text) is not None
        text = STATED_VALUE.sub(
            lambda match: match[0] if PLAIN_WORD.fullmatch(match[0]) and not about_a_login else HIDDEN, text
        )
    return text


def redact_note(text: str, values: SecretValues = NO_VALUES) -> str:
    """For what a person or a reviewer wrote. It says why when a very long line had to be hidden."""
    if any(len(line) > LONGEST_LINE for line in text.split("\n")):
        return f"[hidden, because it's over {LONGEST_LINE:,} characters]"
    return redact(text, values)


def redact_reason(text: str, values: SecretValues = NO_VALUES) -> str:
    """For the reason a finding was dismissed. It's about a password so often that an odd word after that name goes."""
    return AFTER_NAME.sub(lambda match: match["name"] + HIDDEN, redact_note(text, values))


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
        if at and not colon and (looks_random(user) or re.search(r"\d", user)):
            values.append(user)
            return f"://{HIDDEN}@{place}"
        if not (at and colon and password) or REFERENCE.fullmatch(password):
            return match[0]
        values.append(password)
        return f"://{user}:{HIDDEN}@{place}"

    def cover_written(match: re.Match) -> str:
        # "password sunshine" is a value after "username etl and", but may be an ordinary phrase elsewhere.
        plain = PLAIN_WORD.fullmatch(match["value"]) is not None
        before = match.string[max(0, match.start() - 60) : match.start()]
        if plain and not match["verb"] and not SAYS_WHO.search(before):
            return match[0]
        return cover(match)

    text = "\n".join(HIDDEN if len(line) > LONGEST_LINE else line for line in text.split("\n"))
    text = CONTROL_CHARACTERS.sub(" ", INSIDE_A_WORD.sub("", text))
    text = PRIVATE_KEY.sub(cover, text)
    escaped = text.replace('\\"', '"')  # JSON inside a shell or YAML string
    if names_a_secret(escaped):
        if escaped != text:
            found: list[str] = []
            shown = hide_named_values(escaped, found)
            if found:
                text, values = shown, [*values, *found]
        text = hide_named_values(text, values)
        text = WRITTEN_VALUE.sub(cover_written, text)
    text = ADDRESS.sub(cover_address, text)
    for pattern in (*OTHER_SECRETS, *SECRET_PATTERNS.values(), *CUT_SHORT):
        text = pattern.sub(cover, text)
    text = MIXED_TOKEN.sub(lambda match: cover(match) if looks_generated(match[0]) else match[0], text)
    return text, values


def hide_named_values(text: str, values: list[str]) -> str:
    """Hide whatever is given to a password-like name."""
    kept, position = [], 0
    while match := GIVEN_TO_NAME.search(text, position):
        start = match.end()
        if match["comma"] and not match["open"]:  # the end of a longer quoted text, not a name in quotes
            kept, position = [*kept, text[position:start]], start
            continue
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
    if name["sign"] == "=" and ";" not in rest and "&" not in rest and not starts_its_line(text, name.start()):
        # One of several settings on a line, such as --password=... --host=db.
        length = re.match(r"[^\s'\"`]*", rest).end()
        more = rest[length : length + 1] in ("'", '"', "`") or CONTINUES.match(rest, length)
        if length and "(" not in rest[:length] and not more:
            return start + length, HIDDEN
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
    return len(before) <= LONGEST_LINE and LINE_START.fullmatch(before) is not None
