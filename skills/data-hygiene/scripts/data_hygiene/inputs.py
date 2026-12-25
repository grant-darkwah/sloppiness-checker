"""Read the files that people give to the checker, and say plainly which one can't be used and why."""

import json
from collections import Counter
from pathlib import Path

DEEPEST = 100  # the checker's own files have fewer than 10 levels
MISSHAPEN = "isn't written the way the file asks for"  # said of one entry in a list


class InputError(ValueError):
    """Something the user gave can't be used. The message says what, why and what to do about it."""


class GivenTwice(ValueError):
    pass


def read_text(path: Path) -> str:
    if path.is_dir():
        raise InputError(f"{path} is a folder, and this needs a file")
    if not path.exists():
        raise InputError(f"{path} doesn't exist")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise InputError(f"{path} isn't UTF-8 text. Open it in an editor and save it again as UTF-8") from error
    except OSError as error:
        raise InputError(f"{path} can't be opened: {error.strerror}") from error
    if "\0" in text:
        raise InputError(f"{path} isn't a text file")
    return text


def named_once(pairs: list[tuple[str, object]]) -> dict:
    """Refuse a name that's there twice. Only the last one would count, and the first could hold a finding."""
    content = dict(pairs)
    if len(content) < len(pairs):
        times = Counter(name for name, _ in pairs)
        raise GivenTwice(next(name for name in times if times[name] > 1))
    return content


def is_too_deep(content: object) -> bool:
    """How deep Python itself can read depends on the computer, so the limit is set here."""
    level = [content]
    for _ in range(DEEPEST):
        level = [
            inside
            for item in level
            if isinstance(item, dict | list)
            for inside in (item.values() if isinstance(item, dict) else item)
        ]
        if not level:
            return False
    return True


def read_json(path: Path, made_by: str, version: int | None = None) -> dict:
    """A file that one of the checker's own commands wrote, perhaps filled in since."""
    text = read_text(path)
    if not text.strip():
        raise InputError(f"{path} is empty. Make it again with {made_by}")
    try:
        content = json.loads(text, object_pairs_hook=named_once)
    except GivenTwice as error:
        raise InputError(f"{path} has '{error}' twice in the same place. Join them, so neither is lost") from error
    except json.JSONDecodeError as error:
        raise InputError(f"{path} isn't valid JSON: line {error.lineno}, column {error.colno}: {error.msg}") from error
    except RecursionError as error:
        raise InputError(f"{path} can't be read: it's nested too deeply") from error
    except ValueError as error:
        raise InputError(f"{path} can't be read: a number in it is too long") from error
    if is_too_deep(content):
        raise InputError(f"{path} can't be read: it's nested too deeply")
    if not isinstance(content, dict) or (version is not None and content.get("version") != version):
        raise InputError(f"{path} isn't a file made by {made_by}")
    return content


def unknown_parts(content: dict, known: tuple[str, ...]) -> list[str]:
    """What to say about each misspelt part, such as extra_finding, because nothing in it was read."""
    extra = [name for name in content if name not in known]
    return [f"the part called '{name}' isn't one the file asks for, so it wasn't read" for name in extra]


def part(path: Path, content: dict, name: str, kind: type) -> list | dict:
    """One part of the file, which has to be a list or a set of named values. A missing part counts as empty."""
    found = content.get(name)
    if found is None:
        return kind()
    if not isinstance(found, kind):
        raise InputError(f"{path}: '{name}' has to be {'a list' if kind is list else 'a set of named values'}")
    return found
