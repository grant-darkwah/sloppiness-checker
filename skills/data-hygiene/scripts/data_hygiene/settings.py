"""Read the optional settings file: what to skip, what was supplied, and accepted exceptions."""

import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from .model import Finding, rules

SETTINGS_NAME = ".data-hygiene.toml"


class SettingsError(ValueError):
    """The settings file can't be used as written."""


@dataclass(frozen=True)
class Exemption:
    """A finding the author has decided to accept, and why."""

    rule: str
    path: str
    reason: str

    def covers(self, finding: Finding) -> bool:
        return finding.rule_id == self.rule and fnmatch(finding.path, self.path)


@dataclass
class Settings:
    exclude: tuple[str, ...] = ()
    supplied: tuple[str, ...] = ()
    exemptions: list[Exemption] = field(default_factory=list)


def load_settings(path: Path | None, root: Path) -> Settings:
    """Read the named file, or the project's own one if it has any."""
    chosen = path or root / SETTINGS_NAME
    if not chosen.is_file():
        if path:
            raise SettingsError(f"The settings file {path} doesn't exist")
        return Settings()
    try:
        content = tomllib.loads(chosen.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise SettingsError(f"{chosen} can't be read: {error}") from error
    unknown = set(content) - {"exclude", "supplied", "exceptions"}
    if unknown:
        raise SettingsError(f"{chosen} has unknown settings: {', '.join(sorted(unknown))}")
    exemptions = []
    for entry in content.get("exceptions", []):
        rule, reason = entry.get("rule", ""), str(entry.get("reason", "")).strip()
        if rule not in rules():
            raise SettingsError(f"{chosen}: there is no rule called '{rule}'")
        if not reason:
            raise SettingsError(f"{chosen}: the exception for {rule} needs a reason")
        exemptions.append(Exemption(rule, entry.get("path", "*"), reason))
    return Settings(tuple(content.get("exclude", [])), tuple(content.get("supplied", [])), exemptions)
