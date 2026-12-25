"""Find passwords and keys written into files. What a report may show of them is decided in redact.py.

Each name such as DB_PASSWORD is found first, then the way it's given a value, then whether that value is a real one.
"""

import re
from collections.abc import Iterator
from functools import lru_cache
from typing import NamedTuple

from .redact import EVERYDAY_MIX, PRIVATE_KEY, looks_random
from .service_keys import MARKERS, SECRET_PATTERNS

# A quick search in lower case for where a name could be, and then the exact one.
MAYBE_A_NAME = re.compile(
    r"pass|pwd?|secret|token|identified|(?:api|access|fernet|service|account)[_.-]?key|app_?id|mot_de|kennwort|contrase"
)
# What each of those starts with. Looking for plain words first is about ten times quicker.
STARTS_A_NAME = (
    "pass", "pw", "secret", "token", "identified", "api", "access", "fernet", "service", "account", "app", "mot_de",
    "kennwort", "contrase",
)  # fmt: skip
NAME_WORD = re.compile(
    r"(?i)pass(?:word|wd|phrase|code|wort)|mot_de_passe|kennwort|contrase[nñ]a|pwd|secret(?:\.key)?"
    r"|(?:api|access)[_.-]?key|fernet[_-]?key|(?<!max_)(?<!num_)token(?!i[sz])|(?P<sql>\bidentified\s+by\b)"
    # A short name can mean something else, such as a first pass. The last ones often number a row or an app.
    r"|(?P<short>(?<![a-z])(?:pass|pw)(?![a-z])|(?-i:(?<=[a-z])Pass(?![a-z])))"
    r"|(?P<maybe>(?:service|account)[_.-]?key|app_?id)"
)
LONGEST_NAME, LONGEST_VALUE = 40, 3000
REST_OF_NAME = re.compile(rf"[\w-]{{0,{LONGEST_NAME}}}")
QUOTED = r"[bfruBFRUN]{0,2}(?P<quote>\"{3}|'{3}|['\"])(?P<value>(?:(?!(?P=quote))[^\\\n]|\\.){6,}?)(?P=quote)"
ODD = re.compile(r"[\d!@#%^&*+~?]")  # ordinary words don't have these


class Way(NamedTuple):
    """One way to give a value to a name."""

    after: re.Pattern  # what follows the name
    before: re.Pattern | None = None  # what has to stand right before it
    in_settings: bool = False  # only in settings files and scripts
    careful: bool = False  # needs a digit or a sign, because an ordinary word often stands there too
    default: bool = False  # what a program falls back to
    names: re.Pattern | None = None  # only for these names


def way(after: str, before: str = "", names: str = "", **kinds: bool) -> Way:
    beside = re.compile(rf"(?:{before})\Z") if before else None
    return Way(re.compile(after), beside, names=re.compile(names) if names else None, **kinds)


_READERS = r"(?:getenv|env_var|\bconfig|\benv(?:\.str)?|\.get|\.pop|\.setdefault|\.option|\.config|\.set|\.setProperty)"
_OPTION = (
    r"--(?i:[\w-]*(?:password|passwd|pwd|(?<!page-)token|client-secret"
    r"|(?:api|access|secret|account|storage)[_-]?key))$"
)
_BARE = r"=(?P<value>[^\s'\"`;|&)$<{(][^\s'\"`;|)]{5,})"
_CAPITALS = r"^[A-Z\d_]+$"
_TO_LINE_END = r"[ \t]*(?:\s[#;].*)?(?=\n|\Z)"
WAYS = (
    # name = "...", "name": "...", x["name"] = "...", name: str = "...", name = SecretStr("...")
    way(r"['\"]?\]?\s{0,99}(?::[ \t]*[A-Za-z][\w.\[\]| ]{0,40}?)?(?::=|=>|=|:(?!(?<=\s:)'))\s{0,99}"
        rf"(?:(?:SecretStr|SecretBytes|str|(?:urllib\.parse\.)?quote(?:_plus)?)?\(\s{{0,99}})?{QUOTED}"),
    # name=... on a line of its own, and Docker's ENV name ...
    way(rf"[ \t]*(?::=|[:=])[ \t]*(?P<value>[^\s'\"#]\S{{5,}}){_TO_LINE_END}",
        r"(?:^|\n)\s*(?:(?:export|set|SET|ENV|ARG|local|readonly)\s+|-\s*)?(?:[\w-]{1,40}\.){0,6}", in_settings=True),
    way(rf"[ \t]+(?P<value>[^\s'\"#=]\S{{5,}}){_TO_LINE_END}", r"(?:^|\n)\s*ENV\s+", in_settings=True),
    # NAME=... in front of a command, or passed on to a container
    way(_BARE, r"^|[\s;&(]|(?:-e|--env)[ =]?['\"]?", _CAPITALS, careful=True),
    way(_BARE, r"^|[\s;&(]|(?:-e|--env)[ =]?['\"]?", _CAPITALS, in_settings=True),
    # os.getenv("name", "...") and .option("name", "...")
    way(rf"(?:\.[\w-]{{1,60}}){{0,6}}['\"]\s{{0,99}},\s{{0,99}}(?:default\s*=\s*)?{QUOTED}",
        rf"{_READERS}\(\s{{0,40}}['\"](?:[\w-]{{1,40}}\.){{0,6}}", default=True),
    way(rf"['\"][\])]\s?or\s{{1,9}}{QUOTED}", default=True),  # os.getenv("name") or "..."
    way(rf"\s?(?::[ \t]*[\w.\[\]| ]{{1,40}})?=\s?Field\(\s{{0,40}}(?:default\s?=\s?)?{QUOTED}", default=True),
    way(rf"['\"],[^\n()]{{0,99}}?\bdefault\s?=\s?{QUOTED}",
        r"add_argument\(\s{0,40}(?:['\"]-\w['\"],\s?)?['\"]", default=True),
    way(r":?-(?P<value>[^}\s'\"]{6,})\}", r"\$\{"),  # ${NAME:-...}
    # --db-password ..., but not --password-stdin, --secret-id or --secret, which say where to read it from
    way(rf"(?:=|[ \t]+){QUOTED}", names=_OPTION),
    way(r"(?:=|[ \t]+)(?P<value>[^\s'\"`-][^\s'\"`]{5,})", names=_OPTION, careful=True),
    # SQL
    way(rf"\s{{1,9}}{QUOTED}", names=r"(?i)^identified"),
    way(r"\s{1,9}(?P<value>[^\s'\"`;]{6,})", names=r"(?i)^identified", careful=True),
    way(r"\s{0,9}=?\s{0,9}N?'(?P<value>[^'\n]{6,})'", names=r"(?i)^password$"),
    way(r"\s+FOR\s+\S{1,99}\s?=\s?'(?P<value>[^'\n]{6,})'", r"(?i:\bset)\s+", names=r"(?i)^password$"),
    # "Server=db;Password=...", "?password=..." and "host=db password=..."
    way(r"\s?=\s?(?P<value>[^\s;'\"]{6,})", r";\s*", r"(?i)^(?:password|pwd)$"),
    way(r"=(?P<value>[^\s;&'\"]{6,})", r"[?&]", careful=True),
    way(r"=(?P<value>[^\s'\"]{6,})['\"]", r"-\s{1,9}['\"]", in_settings=True),  # an item in quotes
    # {user: ..., password: ...}
    way(r":[ \t](?P<value>[^\s'\",{}]{6,})(?=\s?[,}])", r"\{(?:[^{}\n]{0,99}[ ,])?", in_settings=True),
    way(r"=(?P<value>[^\s'\"]{6,})", r"--from-literal[= ]['\"]?"),
    way(r"=(?P<value>[^\s;&'\",)]{6,})(?![,)])",
        r"\b(?:host|server|dbname|database|user|uid)=[^\s,]+ (?:\w+=[^\s,]+ ){0,6}", r"^password$"),
    # variable "name" { default = "..." }, <name>...</name><value>...</value>, and an item's name beside its value
    way(rf"['\"]\s*\{{[^{{}}]{{0,400}}?\bdefault\s*=\s*{QUOTED}", r"variable\s+['\"]"),
    way(r"[\w.]{0,60}(?:</name>\s{0,99}<value>|>)(?P<value>[^<\s]{6,})</", r"<(?:name>)?[\w.]{0,60}"),
    way(rf"['\"]?\s{{0,99}},?\s{{0,99}}['\"]?value['\"]?\s?[:=]\s?{QUOTED}", r"(?i:name|key)['\"]?\s?[:=]\s?['\"]?"),
    way(rf"\s{{0,99}}value:[ \t]*(?P<value>[^\s'\"#]\S{{5,}}){_TO_LINE_END}", r"name:[ \t]*", in_settings=True),
    # In a document
    way(r"[*_]{0,2}\s{0,9}(?::|=|\bis\b)?[*_]{0,2}\s{0,9}`(?P<value>[^`\s]{6,})`",
        names=r"(?i)^(?:password|passwd|pwd)$", careful=True),
)  # fmt: skip
IN_A_SENTENCE = re.compile(
    r"[*_]{0,2}[ \t]{0,9}(?::|\bis\b)[*_]{0,2}[ \t]{1,9}(?P<value>\S{6,}?)[.,;]?[ \t]*(?=\n|\Z)"
)
A_PASSWORD = re.compile(r"(?i)pass|pwd|\bpw")

# password_file, SecretId and API_KEY_HEADER say where a secret is, or something about it.
ABOUT_A_SECRET = re.compile(
    r"^(?i:existing|has|is|use|show|hide|forgot|reset)(?:[_-]|(?=[A-Z]))"
    r"|(?:[_-]|(?<=[a-z])(?=[A-Z]))(?i:names?|user(?:name)?|header|path|file(?:name)?|dir|url|uri|arn|type|field|column"
    r"|prefix|scope|expir[a-z]+|seconds|minutes|hours|days|ttl|policy|length|limit|count|label|issuer|audience|algorithm"
    r"|pattern|regex|budget|(?<=[a-z])(?:Key|Secret)|encryption|status|mode|method|hash|endpoint|version|ids?|env|var|ref|store|manager|provider|format)$"
)
RANDOM_ID = re.compile(r"(?i)[0-9a-f]{32,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LINK = re.compile(r"\w+://[^@]*$")
STANDS_FOR_NONE = re.compile(
    r"(?i)(?:missing|unknown|undefined|unset|notset|not[_-]set|anonymous|default|absent|nothing)$"
)
# ${NAME}, $NAME, $(command), {name}, {{ name }}, %(name)s, %NAME%, <name>, @name@ and shortened values
REFERS = re.compile(
    r"\$\{[^}]*\}?|\$\(|\{\{|\{[A-Za-z_][^{}]*\}|(?<![A-Za-z\d])\$[A-Za-z_]\w*|^\$\d$|%\(\w+\)s|%[sd](?!\w)|%[A-Z_]{3,}%"
    r"|<[A-Za-z][^<>]*>|^@[\w.-]+@$|\*{3}|\.{3}|^[*&]\w+$|^[\[{]|^!\w+$"
    r"|^:['\"]?\w|^ref\+|^@Microsoft\.|^<\||^vault:|^op://|^arn:"  # a variable, or a place in a store of secrets
)
CODE = re.compile(
    r"[A-Za-z_][\w.]*\([^()]*\)\W*|[A-Za-z_][\w.]*\[.*\]|[A-Za-z_]+(?:\.[A-Za-z_]+)+|(?:var|local|data|module|self|args|config"
    r"|settings|secrets|env|os|process)\..*|.*(?:['\"]\+|\+['\"]).*"
)
A_PATH = re.compile(r"(?:~|\.{1,2})?/[\w./-]*")
STANDS_IN = re.compile(
    r"(?i)(?:change|replace|your|example|dummy|placeholder|test|sample|fake|required|optional|redacted|enter|insert|todo|fixme)"
)
NEVER_REAL = re.compile(
    r"(?i)change[_-]?(?:me|this|it)|(?:choose|replace)[_-]|[_-]here$|(?:^|[_.-])env(?:[.:(\[]|$)|^[*x.]+$|^scram-|([a-z\d])\1{6,}"
    r"|^[A-Z]+(?:_[A-Z]+)*_(?-i:KEY|TOKEN|SECRET|PASSWORD)$|^(?:refresh|access|session|oauth2?|id)_token(?:_id)?$"
    r"|^aws_(?:secret_)?access_key(?:_id)?$|[_-]credentials$|^(?:none|null|true|false|secrets?|password|passwd|pass|token|inherit|string|n?varchar|integer|object|boolean|expired"
    r"|undefined|(?:password|passwd|pwd|token|secret)[_-](?:hash|digest|column|field|name|file))$"
)
MADE_UP = re.compile(r"(?i)([a-z\d])\1{6,}|example|your[_-]|placeholder")


class Place(NamedTuple):
    """A likely secret, from its name to the end of its value. The value stays in memory, only to hide it elsewhere."""

    start: int
    end: int
    kind: str
    value: str


def find_secrets(text: str, *, settings_file: bool = False) -> list[tuple[int, str]]:
    """Return (position, kind) for each likely secret. The value itself is never returned."""
    return sorted({(place.start, place.kind) for place in secret_places(text, settings_file=settings_file)})


@lru_cache(maxsize=5000)  # copies of a file, and its versions in git, often hold the same text
def secret_places(text: str, *, settings_file: bool = False) -> tuple[Place, ...]:
    found = []
    for kind, pattern in SECRET_PATTERNS.items():
        if not any(marker in text for marker in MARKERS[kind]) or (kind == "password in a URL" and "@" not in text):
            continue
        for match in pattern.finditer(text):
            if "value" in pattern.groupindex:
                if is_real_value(match["value"]):
                    found.append(Place(match.start(), match.end(), kind, match["value"]))
            elif not MADE_UP.search(match[0]):
                block = PRIVATE_KEY.match(text, match.start()) if kind == "private key" else None
                found.append(Place(match.start(), (block or match).end(), kind, match[0]))
    found += named_values(text, settings_file=settings_file)
    return tuple(sorted(set(found)))


def possible_names(lowered: str) -> Iterator[int]:
    """Where a name could start, in the same order and without overlaps, as MAYBE_A_NAME.finditer would find them."""
    starts = []
    for word in STARTS_A_NAME:
        at = lowered.find(word)
        while at >= 0:
            starts.append(at)
            at = lowered.find(word, at + 1)
    end = 0
    for start in sorted(starts):
        if start >= end and (match := MAYBE_A_NAME.match(lowered, start)):
            end = match.end()
            yield start


def named_values(text: str, *, settings_file: bool) -> Iterator[Place]:
    """Values given to a name such as DB_PASSWORD."""
    lowered = text.lower()
    if len(lowered) != len(text):  # a few letters, such as the Turkish I with a dot, become two
        lowered = "".join(letter.lower() if len(letter.lower()) == 1 else letter for letter in text)
    for place in possible_names(lowered):
        word = NAME_WORD.match(text, place)
        if not word:
            continue
        start = word.start()
        first = max(0, start - LONGEST_NAME)
        while start > first and (text[start - 1].isalnum() or text[start - 1] in "_-"):
            start -= 1
        name_end = word.end() if word["sql"] else REST_OF_NAME.match(text, word.end()).end()
        name, last = text[start:name_end], name_end + LONGEST_VALUE
        before = text[max(0, start - 150) : start]
        for known in WAYS:
            if known.in_settings and not settings_file:
                continue
            match = known.after.match(text, name_end, last)
            if not match or (known.names and not known.names.search(name)):
                continue
            if known.before and not known.before.search(before):
                continue
            if is_given(match["value"], name, word, known):
                yield Place(start, match.end(), "password or key", match["value"])
        if A_PASSWORD.search(name) and (match := IN_A_SENTENCE.match(text, name_end, last)):
            value = match["value"]
            left = value if re.fullmatch(r"[A-Z][a-z]+\d{4}", value) else EVERYDAY_MIX.sub("", value)
            mixed = re.search(r"[A-Za-z]", left) and ODD.search(left) and not re.match(r"\d+-[a-z]+$", value)
            if mixed and is_given(value, name, word, None):
                yield Place(start, match.end(), "password or key", value)


def is_given(value: str, name: str, word: re.Match, known: Way | None) -> bool:
    """Whether this value is the secret itself, going by its name and by how it's given."""
    if not is_real_value(value) or LINK.match(value):
        return False
    random = looks_random(value) or RANDOM_ID.fullmatch(value) is not None
    if ABOUT_A_SECRET.search(name) or word["maybe"]:
        return random
    if ((known and known.careful) or word["short"]) and not ODD.search(value):
        return False
    if known and known.default:
        return not STANDS_FOR_NONE.match(value) and (
            A_PASSWORD.search(name) is not None or re.fullmatch(r"\d+|[a-z_-]+", value) is None
        )
    return True


def is_real_value(value: str) -> bool:
    """Tell a likely secret from a placeholder, a variable, a piece of code or a description."""
    if " " in value.strip() or NEVER_REAL.search(value):
        return False
    if REFERS.search(value) or CODE.fullmatch(value) or A_PATH.fullmatch(value):
        return looks_random(value)
    if STANDS_IN.match(value):  # "test-key-1" stands in for a key, but "Test@2024" could be somebody's password
        return looks_random(value) or re.search(r"\d.*[^\w-]|[^\w-].*\d", value) is not None
    return True
