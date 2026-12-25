"""Read the files that people give to the checker, and say plainly which one can't be used and why."""

import json
from pathlib import Path

MISSHAPEN = "isn't written the way the file asks for"  # said of one entry in a list


class InputError(ValueError):
    """Something the user gave can't be used. The message says what, why and what to do about it."""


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


def read_json(path: Path, made_by: str, version: int | None = None) -> dict:
    """A file that one of the checker's own commands wrote, perhaps filled in since."""
    text = read_text(path)
    if not text.strip():
        raise InputError(f"{path} is empty. Make it again with {made_by}")
    try:
        content = json.loads(text)
    except json.JSONDecodeError as error:
        raise InputError(f"{path} isn't valid JSON: line {error.lineno}, column {error.colno}: {error.msg}") from error
    except (ValueError, RecursionError) as error:
        raise InputError(f"{path} can't be read: a number in it is too long, or it's nested too deeply") from error
    if not isinstance(content, dict) or (version is not None and content.get("version") != version):
        raise InputError(f"{path} isn't a file made by {made_by}")
    return content


def part(path: Path, content: dict, name: str, kind: type) -> list | dict:
    """One part of the file, which has to be a list or a set of named values. A missing part counts as empty."""
    found = content.get(name)
    if found is None:
        return kind()
    if not isinstance(found, kind):
        raise InputError(f"{path}: '{name}' has to be {'a list' if kind is list else 'a set of named values'}")
    return found
