"""Decide which lines of a project are never quoted, because they might hold a password.

Nobody can list every way to write a password. So a line that names one, or looks like a login, is hidden whole
unless everything on it is known to be harmless. The report still gives its file and line number.
"""

import re
from functools import lru_cache

from .redact import (
    CUT_SHORT,
    HIDDEN,
    LONGEST_LINE,
    NO_VALUES,
    ORDINARY,
    REFERENCE,
    REFERENCE_TEXT,
    SENSITIVE_NAME,
    SecretValues,
    hide,
    looks_random,
    names_a_secret,
    redact,
)  # fmt: skip
from .service_keys import MARKERS, SECRET_PATTERNS

LINES_AFTER = 40
LONGEST_NAMED_LINE = 500  # a longer line that names a password is hidden without looking closer
KEY_LINES = 120
SEED_LINES = 200
# Logins that don't name a password: commands, calls and links that take one directly.
LOGIN = re.compile(
    r"""(?ix)
    \bauth\s?=\s?[(\[] | (?:basic|digest)auth\s?\( | \b(?:fernet|minio)\s?\( | \bjwt\.\w+\( | \bhmac\.new\( | \.login\(
    | \burl\.create\( | requirepass | masterauth | \w_auth['"]?\s?[:=] | \bmc\s+(?:alias|config)\b
    | \b(?:kinit|lftp)\b
    | \bairflow\s+(?:users|connections)\b | \binsert\s+into\s+[\w."]{0,80}(?:user|account|login|credential|member)
    | (?<![\w/.:@-])\w{1,60}/[^\s/'"@]{3,60}@(?!v?\d)[\w.-]+
    | connect\w*\(\s{0,5}[bfru]{0,2}['"][^'"]{0,200}['"]\s{0,5},\s{0,5}[bfru]{0,2}['"]
    | \b(?:sshpass|mysql\w*|mariadb[\w-]*|snowsql|sqlcmd|bcp|mongo\w*|beeline|redis-cli|clickhouse-client|twine
        |helm|cqlsh|smbclient|az|keytool|ldapsearch|sqoop|impala-shell|(?:docker|podman)\s+login)\b.{0,500}?[\s'"]-{1,2}[apw]
    | (?:^|\s)(?:-[a-z]{0,8}u|--user)[\s=]{0,3}['"]?[^\s:'"=]{1,200}:\S
    | \b(?:sqlplus|expdp|impdp|sqlldr)\s+\S*/\S | \bsudo\s.{0,200}?-S\b | password-stdin | \bchpasswd\b | with-token
    | https?://[^\s/'"]+@ | hooks\.slack\.com | /webhooks?/ | webhook\.office\.com | logic\.azure\.com
    | [?&;](?:\w{0,20}key|code|app_?id|sig|signature|auth|access)= | \bapp_?id['"]?\s?[:=]
    | \b(?:x-auth|x-\w{1,20}-key)[\w-]{0,20}['"]?\s?[:,=] | \b_?auth['"]?\s?[:=]\s?['"]
    """
)
# A line without any of these can't match LOGIN, which is slow to try on every line.
LOGIN_WORDS = (
    "auth", "fernet", "minio", "jwt.", "hmac.", ".login(", "url.create", "requirepass", "mc", "kinit", "lftp",
    "airflow", "insert", "@", "connect", "sqlplus", "expdp", "impdp", "sqlldr", "sudo", "stdin", "chpasswd",
    "with-token", "slack", "webhook", "logic.azure", "appid", "app_id", "x-",
)  # fmt: skip
LOGIN_SHAPES = re.compile(r"(?i)[\s'\"]-{1,2}[apw]|(?:^|\s)-(?:[a-z]{0,8}u|-user)|[?&;]\w+=")
OPENS_LOGIN = re.compile(
    r"(?i)(?:\bauth\s?=\s?[(\[]|auth\s?\(|\b(?:fernet|minio)\s?\(|connect\w*\(|\.login\(|url\.create\(|jwt\.\w+\()\s*$"
)
ADDRESS_LOGIN = re.compile(r"://(?P<login>\S{0,1000})@")
# What may stand on a line that names a password, without the line being hidden.
HARMLESS = tuple(
    re.compile(pattern)
    for pattern in (
        rf"(?<![\w.-])['\"]?[\w.-]{{0,120}}{SENSITIVE_NAME}[\w.-]{{0,60}}['\"]?\]?\s{{0,5}}[:=]\s{{0,5}}(?:['\"]?{REFERENCE_TEXT}['\"]?"
        r"|(?:self|args|options|settings|config|cfg|conf)\.[\w.]{1,80}|password|token|pw|['\"]{2}|(?=\s*$))"
        r"(?=\s*(?:$|,\s|[,)\]}'\"]*\s*(?:$|(?:#|--)\s)))",
        r"^\s*[\w., ]{1,80} = [\w.]{1,80}\(",
        r"(?i)\b(?:max|num|n|total|prompt|completion|input|output)_tokens?\b",
        rf"`[A-Za-z_.]{{0,60}}{SENSITIVE_NAME}[A-Za-z_.]{{0,60}}`|`\.env[a-z.]{{0,20}}`",
        rf"(?i)(?<![\w./-])[\w./-]{{0,120}}{SENSITIVE_NAME}[\w-]{{0,40}}\.(?:md|py|sql|ya?ml|json|txt|sh|toml|env|csv)\b",
        rf"(?i){SENSITIVE_NAME}\w{{0,40}}\s+(?:n?varchar|text|char|string|bytea)\b(?:\(\d+\))?",
        rf"\b(?:def|class|import|from)\s[\w., ]{{0,80}}{SENSITIVE_NAME}[\w, ]{{0,80}}",
        rf"{SENSITIVE_NAME}\w{{0,40}}\s?:\s?(?:str|bytes)\b(?:\s?\|\s?None)?|\)\s?->\s?\w+",
        r"(?<=[A-Za-z])'(?=[a-z])",  # isn't, project's
    )
)
COULD_BE_A_VALUE = re.compile(r"['\"`=]|:\s*\S|\d{4}|>\s*[^\s<]|\s[-–—]\s")
# Words after a line's code, or a password-like file being written, can give the value however harmless the code is.
TELLS_MORE = re.compile(rf"\S\s+(?:#|--|//)\s*\w|>\s*\S{{0,100}}{SENSITIVE_NAME}")
STATED = re.compile(rf"(?i)\b(?:is|was|use|uses|using)\s+(?!{ORDINARY}\b[^\w]*(?:\s|$))\S")
NEXT_WORD = re.compile(
    rf"{SENSITIVE_NAME}[\w.-]{{0,60}}[^\w\s]?\s+(?:(?:is|was|to|are|as)\s+)?(?!(?i:{ORDINARY})\b[^\w]*(?:\s|$))\S"
)
STARTS_CODE = re.compile(r"\s*(?:async\s+)?(?:def|class|if|elif|else|for|while|with|try|except|return|import|from)\b")
OPENS = re.compile(r"(?:[(\[{=:+\\|>]|[|>][+-])\s*$")
NAME_THEN_COMMA = re.compile(rf"['\"][\w.{{}}$-]{{0,60}}{SENSITIVE_NAME}[\w.{{}}$-]{{0,60}}['\"]\s*,\s*$")
NAME_AT_END = re.compile(rf"{SENSITIVE_NAME}\w{{0,40}}\s*$")
NAME_IS_A_VALUE = re.compile(
    rf"(?i)\b(?:name|key|variable|parameter|property|id)['\"]?\s{{0,20}}[:=]\s{{0,20}}['\"]?[\w./-]{{0,80}}{SENSITIVE_NAME}"
)
GIVES_VALUE = re.compile(r"(?i)\b(?:value|default|content)\b")
TABLE_RULE = re.compile(r"[\s|:+-]*-[\s|:+-]*")
COLUMN_NAMES = re.compile(r"\s*['\"]?\w+['\"]?(?:\s?[,;\t]\s?['\"]?\w+['\"]?)+\s*")
PARTS = re.compile(r"[^\s'\"`,;()\[\]{}<>=]+")
# The value in "login -p ...", however short or ordinary it is.
SHORT_OPTION = re.compile(r"\s['\"]?-[apPwW]['\",\s]{0,4}([^\s'\"`,;()\[\]{}<>=$-][^\s'\"`,;()\[\]{}<>]*)")


@lru_cache(maxsize=20_000)
def names_secret(text: str) -> bool:
    return names_a_secret(text)


@lru_cache(maxsize=20_000)
def may_hold_secret(line: str) -> bool:
    """Whether a password could be on this line. When in doubt, the answer is yes."""
    if len(line) > LONGEST_LINE or (len(line) > LONGEST_NAMED_LINE and names_secret(line)):
        return True
    line = line.replace('\\"', '"').replace("\\'", "'")
    if is_login(line) or CUT_SHORT[0].search(line) or "PRIVATE KEY" in line:
        return True
    if (address := ADDRESS_LOGIN.search(line)) and not harmless_login(address["login"]):
        return True
    if not names_secret(line):
        return False
    if TELLS_MORE.search(line) or STATED.search(line):
        return True
    for pattern in HARMLESS:
        line = pattern.sub(" ", line)
    return COULD_BE_A_VALUE.search(line) is not None or NEXT_WORD.search(line) is not None


def is_login(line: str) -> bool:
    """Whether the line logs in to something, or takes a password without naming it."""
    if line.isascii():  # some other letters count as these ones when upper and lower case are treated alike
        lowered = line.lower()
        if not any(word in lowered for word in LOGIN_WORDS) and not LOGIN_SHAPES.search(line):
            return False
    return LOGIN.search(line) is not None


def harmless_login(login: str) -> bool:
    """A user name alone, or one whose password is only a reference."""
    user, colon, password = login.partition(":")
    if colon:
        return REFERENCE.fullmatch(password) is not None
    return re.search(r"\d", user) is None


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def deeper(lines: list[str], index: int) -> range:
    """This line and the ones below it that are indented further."""
    end, depth, last = index, indent(lines[index]), len(lines) - 1
    while end < last and end - index < LINES_AFTER:
        if lines[end + 1].strip() and indent(lines[end + 1]) <= depth:
            break
        end += 1
    return range(index, end + 1)


def lines_beside(lines: list[str], index: int) -> range:
    """The lines around this one that could hold the value it names. Both count from 0."""
    line, last = lines[index], len(lines) - 1

    def until(stops: re.Pattern, most: int) -> range:
        end = next((n for n in range(index, min(last, index + most) + 1) if stops.search(lines[n])), None)
        return range(index, (min(last, index + most) if end is None else end) + 1)

    if len(line) > LONGEST_LINE:
        return range(index, index + 1)
    if "PRIVATE KEY" in line and "BEGIN" in line:
        return until(re.compile("-----END"), KEY_LINES)
    if line.rstrip().endswith(("(", "[")) and OPENS_LOGIN.search(line):
        return deeper(lines, index)
    if re.match(r"(?i)\s*insert\s+into\b", line):
        statement = until(re.compile(r";\s*(?:--.*)?$"), SEED_LINES)
        columns = "\n".join(lines[index : min(statement.stop, index + 40)])[:4000]
        return statement if names_secret(columns) or is_login(line) else range(index, index)
    if not names_secret(line):
        return range(index, index)
    if "</name>" in line:
        return until(re.compile("</value>|</property>"), LINES_AFTER)
    if re.match(r"\s*kind:\s*Secret\b", line):
        return until(re.compile("^---"), SEED_LINES)
    if re.match(r"\s*\[[^\]]*\]\s*$", line):  # a section of a settings file, such as [credentials]
        end = next((n for n in range(index + 1, last + 1) if lines[n].lstrip().startswith("[")), last + 1)
        return range(index, end)
    if COLUMN_NAMES.fullmatch(line):
        size = len(re.findall(r"[,;\t]", line))
        end = index
        while end < last and size and len(re.findall(r"[,;\t]", lines[end + 1])) == size:
            end += 1
        return range(index, end + 1)
    if "|" in line and index < last and TABLE_RULE.fullmatch(lines[index + 1]):
        end = index
        while end < last and lines[end + 1].strip() and ("|" in lines[end + 1] or TABLE_RULE.fullmatch(lines[end + 1])):
            end += 1
        return range(index, end + 1)
    if NAME_IS_A_VALUE.search(line):  # name: DB_PASSWORD, with its value on another line of the same item
        start, end, depth = index, index, indent(line)
        while start > 0 and index - start < 3 and not lines[start].lstrip().startswith(("-", "{")):
            start -= 1
        if not any(GIVES_VALUE.search(near) for near in lines[start:index]):
            start = index
        while end < last and end - index < LINES_AFTER and lines[end + 1].strip() and indent(lines[end + 1]) >= depth:
            if indent(lines[end + 1]) == depth and lines[end + 1].lstrip().startswith(("-", "{")):
                break
            end += 1
        return range(start, end + 1)
    if STARTS_CODE.match(line) and line.rstrip().endswith(":"):
        return range(index, index)
    if NAME_THEN_COMMA.search(line):  # the other arguments of the same call
        end, depth = index, indent(line)
        while end < last and end - index < LINES_AFTER and lines[end + 1].strip() and indent(lines[end + 1]) >= depth:
            end += 1
        return range(index, max(end, min(last, index + 1)) + 1)
    if NAME_AT_END.search(line):
        return range(index, min(last, index + 1) + 1)
    if OPENS.search(line):
        end = deeper(lines, index).stop - 1
        if end == index and line.rstrip().endswith(("=", "+", "\\", "(")):
            end = min(last, index + 1)
        return range(index, end + 1)
    return range(index, index)


def lines_of(text: str) -> list[str]:
    """The lines as an editor and git count them. Python's splitlines() also splits at a few invisible characters."""
    lines = text.split("\n")
    return lines if lines[-1] else lines[:-1]


@lru_cache(maxsize=5000)
def hidden_lines(text: str) -> frozenset[int]:
    """The numbers of the lines that must not be quoted, counted from 1."""
    lines = lines_of(text)
    hidden = {number for number, line in enumerate(lines, 1) if may_hold_secret(line)}
    for index, line in enumerate(lines):
        hidden.update(near + 1 for near in lines_beside(lines, index))
        if not line.endswith("\\"):
            continue
        end = index  # a command split over lines with \\ is judged as one line
        while end < len(lines) - 1 and end - index < LINES_AFTER and lines[end].endswith("\\"):
            end += 1
        if end > index and may_hold_secret(" ".join(line.rstrip("\\") for line in lines[index : end + 1])):
            hidden.update(range(index + 1, end + 2))
    # A key is hidden even when a report quotes only the first half of its line.
    for kind, pattern in SECRET_PATTERNS.items():
        if any(marker in text for marker in MARKERS[kind]):
            for match in pattern.finditer(text):
                first = text.count("\n", 0, match.start()) + 1
                hidden.update(range(first, first + match[0].count("\n") + 1))
    return frozenset(hidden)


def secret_values(lines: list[str], hidden: frozenset[int]) -> SecretValues:
    """The values on the hidden lines that could be passwords."""
    unusual, ordinary = set(), set()
    for number in hidden:
        line = lines[number - 1]
        if len(line) > LONGEST_LINE:
            continue
        given = hide(line)[1] if len(line) <= LONGEST_NAMED_LINE else []
        if is_login(line):
            given = [*given, *SHORT_OPTION.findall(line)]
        for value in (*given, *PARTS.findall(line)):
            named = names_secret(value)
            if len(value) >= 6 and not named and is_unusual(value):
                unusual.add(value)
            # The end of a link or of -pPASSWORD can be the secret, so generated-looking pieces count too.
            pieces = re.split(r"[/:@&?]-?|^-[a-z]", value)
            unusual.update(piece for piece in pieces if len(piece) >= 6 and is_mixed(piece))
        ordinary.update(value for value in given if len(value) >= 4 and value not in unusual)
    return SecretValues(frozenset(unusual), frozenset(ordinary))


def is_mixed(value: str) -> bool:
    return all(re.search(kind, value) for kind in ("[a-z]", "[A-Z]", "[0-9]")) and not names_secret(value)


def is_unusual(value: str) -> bool:
    """Whether this could be a password but not an everyday word, number, path, version or address."""
    if "://" in value or re.fullmatch(r"v?[\d.:]+|[\w.-]+:\d+|[\w.-]*(?:/[\w.-]*)+", value):
        return looks_random(value)
    return re.search(r"[A-Za-z]", value) is not None and re.search(r"[\d!@#$%^&*+~?]", value) is not None


def redact_brief(text: str) -> str:
    """For a line of a brief or a real review: hidden whole when it holds a login command, else only its secrets."""
    return HIDDEN if is_login(text) else redact(text)


def quote(excerpt: str, text: str = "", hidden: frozenset[int] = frozenset(), line: int = 0,
          values: SecretValues = NO_VALUES) -> str:  # fmt: skip
    """What a report may show of an excerpt from a file whose hidden lines are known."""
    if not excerpt or excerpt == HIDDEN:
        return excerpt
    if line in hidden or touches_hidden(excerpt, text, hidden, line):
        return HIDDEN
    if any(may_hold_secret(part) for part in excerpt.splitlines()):
        return HIDDEN
    return redact(excerpt, values)


def touches_hidden(excerpt: str, text: str, hidden: frozenset[int], line: int) -> bool:
    """Whether any part of the excerpt comes from a hidden line, even when it was cut or joined up."""
    wanted = " ".join(excerpt.removesuffix("...").split())
    if not hidden or not wanted:
        return False
    lines = lines_of(text)
    first, last = (max(0, line - 6), line + 60) if line else (0, len(lines))
    joined, spans = "", []
    for number, part in enumerate(lines[first:last], first + 1):
        start = len(joined)
        joined += " ".join(part.split()) + " "
        if number in hidden:
            spans.append((start, len(joined)))
    place = joined.find(wanted)
    while place >= 0:
        if any(place < end and start < place + len(wanted) for start, end in spans):
            return True
        place = joined.find(wanted, place + 1)
    return False
