"""Read the optional settings file: what to skip, what was supplied, and accepted exceptions."""

import posixpath
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from .inputs import InputError, read_text
from .model import Finding, rules
from .wording import one_line

SETTINGS_NAME = ".data-hygiene.toml"


class SettingsError(InputError):
    """The settings, or the options on the command line, can't be used as written."""


@dataclass(frozen=True)
class Exemption:
    """A finding the author has decided to accept, and why. An id narrows it to one finding."""

    rule: str
    path: str
    reason: str
    id: str = ""
    confirmed_by: str = ""  # the person who looked at a critical finding and agreed

    def covers(self, finding: Finding) -> bool:
        return (
            finding.rule_id == self.rule
            and fnmatch(finding.path, self.path)
            and self.id in ("", finding.fingerprint, finding.id)
        )


@dataclass
class Settings:
    exclude: tuple[str, ...] = ()
    supplied: tuple[str, ...] = ()
    exemptions: list[Exemption] = field(default_factory=list)
    ai_review: bool = True  # false when the project's code mustn't be shared with an AI service


def named_places(values: object, name: str) -> tuple[str, ...]:
    """Files and folders from a setting, refusing any that would cover the whole project."""
    if not isinstance(values, list | tuple):
        raise SettingsError(f'{name} has to be a list, such as {name} = ["archive/"]')
    places = []
    for value in values:
        if not isinstance(value, str):
            raise SettingsError(f"{name} has to list files and folders by name, and '{value}' isn't one")
        place = posixpath.normpath(value.strip()).strip("/")
        if place in ("", "."):
            raise SettingsError(f"'{value}' in {name} would cover the whole project. Name each file or folder instead.")
        places.append(place + "/" * value.strip().endswith("/"))
    return tuple(places)


def can_be_read(text: str) -> bool:
    """Whether a reader would see any letter or number, since invisible characters aren't a reason or a name."""
    return any(letter.isalnum() for letter in one_line(text))


def read_exception(entry: object) -> Exemption:
    if not isinstance(entry, dict) or not all(isinstance(value, str) for value in entry.values()):
        raise SettingsError("each exception has to be a [[exceptions]] table with text values")
    entry = {key: value.strip() for key, value in entry.items()}
    rule = entry.get("rule", "")
    if rule not in rules():
        raise SettingsError(f"there is no rule called '{rule}'")
    # A misspelt "path" would otherwise cover every file.
    if unknown := set(entry) - {"rule", "path", "reason", "id", "confirmed_by"}:
        raise SettingsError(f"the exception for {rule} has unknown settings: {', '.join(sorted(unknown))}")
    if not can_be_read(entry.get("reason", "")):
        raise SettingsError(f"the exception for {rule} needs a reason")
    if "confirmed_by" in entry and not can_be_read(entry["confirmed_by"]):
        raise SettingsError(f"the exception for {rule} has 'confirmed_by' without a name")
    if not entry.get("path", "*"):
        raise SettingsError(f"the exception for {rule} has an empty path")
    if entry.get("confirmed_by") and not entry.get("id"):
        raise SettingsError(
            f"the exception for {rule} has 'confirmed_by', so it also needs the 'id' of the one finding that person"
            " checked. The report shows each id"
        )
    return Exemption(**{"path": "*", **entry})


def load_settings(path: Path | None, root: Path) -> Settings:
    """Read the named file, or the project's own one if it has any."""
    chosen = path or root / SETTINGS_NAME
    if not path and not chosen.exists():
        return Settings()
    try:
        content = tomllib.loads(read_text(chosen))
    except (tomllib.TOMLDecodeError, RecursionError) as error:
        raise SettingsError(f"{chosen} isn't a valid settings file: {error}") from error
    try:
        if unknown := set(content) - {"exclude", "supplied", "exceptions", "ai_review"}:
            raise SettingsError(f"unknown settings: {', '.join(sorted(unknown))}")
        exceptions = content.get("exceptions", [])
        if not isinstance(exceptions, list):
            raise SettingsError("exceptions have to be written as [[exceptions]] tables")
        ai_review = content.get("ai_review", True)
        if not isinstance(ai_review, bool):
            raise SettingsError("ai_review has to be true or false, without quotes")
        return Settings(
            named_places(content.get("exclude", []), "exclude"),
            named_places(content.get("supplied", []), "supplied"),
            [read_exception(entry) for entry in exceptions],
            ai_review,
        )
    except SettingsError as error:
        raise SettingsError(f"{chosen}: {error}") from error
