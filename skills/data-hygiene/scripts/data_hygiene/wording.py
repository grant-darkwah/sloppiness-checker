"""Show text from a project or a review without letting it change the report around it."""

import json
import re

from .password_finder import find_secrets
from .redact import HIDDEN, SENSITIVE_NAME, redact

PASSWORD_IN_NAME = re.compile(rf"{SENSITIVE_NAME}[\w.-]{{0,20}}=")
BLANK_LETTERS = "\u034f\u115f\u1160\u2800\u3164\uffa0"  # they count as letters or signs, but show nothing
LOGIN_IN_NAME = re.compile(r":[^:@/\s]+@")


def one_line(text: str) -> str:
    """One line with nothing invisible in it, so it can't add a line, a heading or a terminal command."""
    shown = (letter if letter.isprintable() and letter not in BLANK_LETTERS else stand_in(letter) for letter in text)
    return " ".join("".join(shown).split())


def some(names: list[str], most: int = 4) -> str:
    """The first few names, and how many more there are."""
    left = len(names) - most
    return ", ".join(names[:most]) + (f" and {left} more" if left > 0 else "")


def stand_in(letter: str) -> str:
    return "\N{REPLACEMENT CHARACTER}" if "\ud800" <= letter <= "\udfff" else " "


def safe_code(text: str) -> str:
    """Text shown as code in Markdown."""
    return "`" + one_line(text).replace("`", "'").replace("|", "/") + "`"


def prose(text: str) -> str:
    """A sentence in Markdown. HTML, pictures and headings in it are shown as text, except inside its own `code`."""
    text = one_line(text)
    if text.count("`") % 2 or "``" in text:
        text = text.replace("`", "'")
    parts = text.split("`")
    # A backslash before a mark would change what the mark means, so it's written twice.
    parts[::2] = [
        re.sub(r"\\(?=[^\w\s]|$)", r"\\\\", part).replace("<", "&lt;").replace("![", "! [") for part in parts[::2]
    ]
    return re.sub(r"^(\d*)(?=[#>+*=~|.)-])", r"\1\\", "`".join(parts))


def ended(text: str) -> str:
    """The text with a full stop, unless it already ends a sentence."""
    return text if text.endswith((".", "!", "?")) else f"{text}."


def without_password(name: str) -> str:
    """A file name, unless somebody wrote a password in it."""
    name = LOGIN_IN_NAME.sub(f":{HIDDEN}@", name)
    return redact(name) if find_secrets(name, settings_file=True) or PASSWORD_IN_NAME.search(name) else name


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def json_text(content: object, indent: int = 2) -> str:
    """JSON that's easy to read, with every invisible or damaged character written as a code."""
    text = json.dumps(content, indent=indent, ensure_ascii=False)
    return re.sub(r"[^\x20-\x7e\n]", lambda m: m[0] if m[0].isprintable() else json.dumps(m[0])[1:-1], text) + "\n"
