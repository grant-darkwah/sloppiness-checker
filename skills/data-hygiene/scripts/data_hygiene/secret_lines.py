"""Decide which lines of a project are never quoted, because they might hold a password.

Nobody can list every way to write a password. So a line that names one, or looks like a login, is hidden whole
unless everything on it is known to be harmless. The report still gives its file and line number.
"""

import re

from .redact import (
    CUT_SHORT,
    HIDDEN,
    LONGEST_LINE,
    NAMED,
    NO_VALUES,
    ORDINARY,
    REFERENCE,
    REFERENCE_TEXT,
    SENSITIVE_NAME,
    SecretValues,
    hide,
    looks_random,
    redact,
)  # fmt: skip

LINES_AFTER = 12
KEY_LINES = 120
SEED_LINES = 200
# Logins that don't name a password: commands, calls and links that take one directly.
LOGIN = re.compile(
    r"""(?ix)
    \bauth\s?=\s?[(\[] | (?:basic|digest)auth\s?\( | \b(?:fernet|minio)\s?\( | \bjwt\.\w+\( | \bhmac\.new\( | \.login\(
    | connect\w*\(\s{0,5}[bfru]{0,2}['"][^'"]{0,200}['"]\s{0,5},\s{0,5}[bfru]{0,2}['"]
    | \b(?:sshpass|mysql\w*|mariadb[\w-]*|snowsql|sqlcmd|bcp|mongo\w*|beeline|redis-cli|clickhouse-client|twine|helm
        |smbclient|az|keytool|ldapsearch|sqoop|impala-shell|(?:docker|podman)\s+login)\b.{0,500}?\s-{1,2}[apw]
    | (?:^|\s)(?:-[a-z]{0,8}u|--user)[\s=]{0,3}['"]?[^\s:'"=]{1,200}:\S
    | \b(?:sqlplus|expdp|impdp|sqlldr)\s+\S*/\S | \bsudo\s.{0,200}?-S\b | password-stdin | \bchpasswd\b | with-token
    | hooks\.slack\.com | /webhooks?/ | webhook\.office\.com | logic\.azure\.com
    | [?&;](?:\w{0,20}key|code|app_?id|sig|signature|auth|access)= | \bapp_?id['"]?\s?[:=]
    | \b(?:x-auth|x-\w{1,20}-key)[\w-]{0,20}['"]?\s?[:,=] | \b_?auth['"]?\s?[:=]\s?['"]
    """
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
        rf"{SENSITIVE_NAME}\w{{0,40}}\s?:\s?(?:str|bytes)\b(?:\s?\|\s?None)?|->\s?\w+",
        r"(?<=[A-Za-z])'(?=[a-z])",  # isn't, project's
    )
)
COULD_BE_A_VALUE = re.compile(r"['\"`=]|:\s*\S|\d{4}|>\s*[^\s<]")
NEXT_WORD = re.compile(
    rf"{SENSITIVE_NAME}\w{{0,40}}[^\w\s]?\s+(?:(?:is|was|to|are|as)\s+)?(?!(?i:{ORDINARY})\b[^\w]*(?:\s|$))\S"
)
STARTS_CODE = re.compile(r"\s*(?:async\s+)?(?:def|class|if|elif|else|for|while|with|try|except|return|import|from)\b")
OPENS = re.compile(r"(?:[(\[{=:+\\|>]|[|>][+-])\s*$")
NAME_THEN_COMMA = re.compile(rf"['\"][\w.{{}}$-]{{0,60}}{SENSITIVE_NAME}[\w.{{}}$-]{{0,60}}['\"]\s*,\s*$")
NAME_AT_END = re.compile(rf"{SENSITIVE_NAME}\w{{0,40}}\s*$")
NAME_IS_A_VALUE = re.compile(
    rf"(?i)\b(?:name|key|variable|parameter|property|id)['\"]?\s?[:=]\s?['\"]?[\w.-]{{0,60}}{SENSITIVE_NAME}"
)
GIVES_VALUE = re.compile(r"(?i)\b(?:value|default|content)\b")
TABLE_RULE = re.compile(r"[\s|:-]*-[\s|:-]*")
PARTS = re.compile(r"[^\s'\"`,;()\[\]{}<>=]+")


def may_hold_secret(line: str) -> bool:
    """Whether a password could be on this line. When in doubt, the answer is yes."""
    if len(line) > LONGEST_LINE:
        return True
    line = line.replace('\\"', '"').replace("\\'", "'")
    if LOGIN.search(line) or CUT_SHORT[0].search(line) or "PRIVATE KEY" in line:
        return True
    if (address := ADDRESS_LOGIN.search(line)) and not harmless_login(address["login"]):
        return True
    if not NAMED.search(line):
        return False
    for pattern in HARMLESS:
        line = pattern.sub(" ", line)
    return COULD_BE_A_VALUE.search(line) is not None or NEXT_WORD.search(line) is not None


def harmless_login(login: str) -> bool:
    """A user name alone, or one whose password is only a reference."""
    user, colon, password = login.partition(":")
    if colon:
        return REFERENCE.fullmatch(password) is not None
    return re.search(r"\d", user) is None


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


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
    if not NAMED.search(line):
        return range(index, index)
    if re.search(r"(?i)\bvalues\b", "\n".join(lines[index : index + 4])):
        return until(re.compile(r";\s*(?:--.*)?$"), SEED_LINES)
    if "|" in line and index < last and TABLE_RULE.fullmatch(lines[index + 1]):
        end = index
        while end < last and "|" in lines[end + 1]:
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
    if NAME_THEN_COMMA.search(line) or NAME_AT_END.search(line):
        return range(index, min(last, index + 1) + 1)
    if OPENS.search(line):
        end, depth = index, indent(line)
        while end < last and end - index < LINES_AFTER:
            if lines[end + 1].strip() and indent(lines[end + 1]) <= depth:
                break
            end += 1
        if end == index and line.rstrip().endswith(("=", "+", "\\", "(")):
            end = min(last, index + 1)
        return range(index, end + 1)
    return range(index, index)


def hidden_lines(text: str) -> frozenset[int]:
    """The numbers of the lines that must not be quoted, counted from 1."""
    lines = text.splitlines()
    hidden = {number for number, line in enumerate(lines, 1) if may_hold_secret(line)}
    for index in range(len(lines)):
        hidden.update(near + 1 for near in lines_beside(lines, index))
    return frozenset(hidden)


def secret_values(lines: list[str], hidden: frozenset[int]) -> SecretValues:
    """The values on the hidden lines that could be passwords."""
    unusual, ordinary = set(), set()
    for number in hidden:
        line = lines[number - 1]
        if len(line) > LONGEST_LINE:
            continue
        for value in (*hide(line)[1], *PARTS.findall(line)):
            named = NAMED.search(value) is not None
            if len(value) >= 6 and not named and is_unusual(value):
                unusual.add(value)
            # The end of a link or of -pPASSWORD can be the secret, so generated-looking pieces count too.
            pieces = re.split(r"[/:@&?]|^-[a-z]", value)
            unusual.update(piece for piece in pieces if len(piece) >= 6 and is_mixed(piece))
        ordinary.update(value for value in hide(line)[1] if len(value) >= 4 and value not in unusual)
    return SecretValues(frozenset(unusual), frozenset(ordinary))


def is_mixed(value: str) -> bool:
    return all(re.search(kind, value) for kind in ("[a-z]", "[A-Z]", "[0-9]")) and NAMED.search(value) is None


def is_unusual(value: str) -> bool:
    """Whether this could be a password but not an everyday word, number, path, version or address."""
    if "://" in value or re.fullmatch(r"v?[\d.:]+|[\w.-]+:\d+|[\w.-]*(?:/[\w.-]*)+", value):
        return looks_random(value)
    return re.search(r"[A-Za-z]", value) is not None and re.search(r"[\d!@#$%^&*+~?]", value) is not None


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
    lines = text.splitlines()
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
