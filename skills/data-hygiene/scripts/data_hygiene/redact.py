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
# Reports show short excerpts, which can cut a secret in half. These also match the first half.
CUT_SHORT = (
    re.compile(r"://[^\s:/@'\"]+:(?P<value>[^\s@'\"/]{3,})$"),
    re.compile(rf"{_NAME}['\"]?\s*[:=]\s*['\"](?P<value>[^'\"\n]{{3,}})$"),
    re.compile(r"(?P<value>(?:\b(?:AKIA|ASIA|gh[pousr]_|github_pat_|xox[abprs]-|AIza|sk-)[\w-]{4,}|-----BEGIN .*))$"),
)
REFERENCE = re.compile(r"[${(<]|os\.|env\b")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
HIDDEN = "[hidden]"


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


def redact(text: str) -> str:
    """Hide secret values and remove characters that could disturb a terminal."""
    for pattern in SECRET_PATTERNS.values():
        if "value" in pattern.groupindex:
            text = pattern.sub(lambda match: match[0].replace(match["value"], HIDDEN), text)
        else:
            text = pattern.sub(HIDDEN, text)
    # Hide more than find_secrets reports: a value that only might be a password still isn't shown.
    for pattern in (QUOTED_SECRET, PLAIN_SECRET, *CUT_SHORT):
        text = pattern.sub(
            lambda match: match[0] if REFERENCE.search(match["value"]) else match[0].replace(match["value"], HIDDEN),
            text,
        )
    return CONTROL_CHARACTERS.sub(" ", text)
