"""The rule catalogue and the finding record every check produces."""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

CATALOGUE = Path(__file__).with_name("rules.json")
RISKS = ("critical", "high", "medium", "low")
# Rules that only matter to projects using that tool.
PACKS = {"DBT": "dbt", "AIR": "Airflow", "PBI": "Power BI", "GHA": "GitHub Actions"}
# Short names for choosing a category, in the order reviews list them.
CATEGORIES = {
    "correctness": "Correctness, transforms and analytical rigor",
    "reliability": "Pipeline reliability and orchestration",
    "quality": "Data quality and schema contracts",
    "governance": "Data governance and secrets",
    "structure": "Structure and script organization",
    "reproducibility": "Reproducibility and dependencies",
    "readability": "Readability, naming and formatting",
    "documentation": "Documentation and completeness",
    "extras": "Speed, unfinished code and commits",
}
CONFIDENCES = ("certain", "likely", "possible")


@dataclass(frozen=True)
class Rule:
    """One hygiene rule, as listed in docs/rules.md."""

    id: str
    title: str
    category: str
    check: str
    risk: str
    source: str
    why: str = ""
    fix: str = ""
    ask: str = ""  # what a reviewer should look for, when a script can't decide
    trial: bool = False  # new, so its findings are shown but not counted until its false alarms are measured

    @property
    def pack(self) -> str:
        """The tool this rule is about, or nothing when it applies everywhere."""
        return PACKS.get(self.id.split("-")[0], "")


@dataclass(frozen=True)
class Finding:
    """One place where a rule is broken."""

    rule_id: str
    path: str
    line: int
    message: str
    evidence: str = ""
    confidence: str = "likely"
    risk: str = ""
    also: tuple[str, ...] = ()  # other files with the same problem
    twin: int = 0  # 1 for the second finding that reads the same in this file, 2 for the third
    seal: str = ""  # for a finding a person has to confirm: changes when the lines it's on do

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path

    @property
    def effective_risk(self) -> str:
        return self.risk or rules()[self.rule_id].risk

    @property
    def on_trial(self) -> bool:
        return rules()[self.rule_id].trial

    @property
    def fingerprint(self) -> str:
        """Identify the finding without its line number, so moving code doesn't make it look new."""
        text = re.sub(r"\s+", " ", f"{self.message} {self.evidence} {len(self.also)}")
        text = re.sub(r":\d+", "", text)
        if self.twin:  # hiding a password can make two findings read the same, and the second must count as new
            text += f" twin {self.twin}"
        return hashlib.sha256(f"{self.rule_id}|{self.path}|{text}".encode("utf-8", "surrogateescape")).hexdigest()[:16]

    @property
    def id(self) -> str:
        """What a person confirms: this finding, on lines that still read the same."""
        return f"{self.fingerprint}-{self.seal}" if self.seal else self.fingerprint

    @property
    def is_grave(self) -> bool:
        """Too serious for a settings file or an AI to dismiss alone. That includes any possible password."""
        return self.effective_risk == "critical" or self.rule_id == "GOV-01"

    def sort_key(self) -> tuple:
        return (
            RISKS.index(self.effective_risk),
            CONFIDENCES.index(self.confidence),
            self.rule_id,
            self.path,
            self.line,
        )


def seal_of(text: str) -> str:
    """Two characters that change with the text. More would help somebody with the report to test guesses."""
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:2]


def rules_in(categories: Iterable[str]) -> set[str]:
    """The rules in these categories, given by their short names."""
    names = {CATEGORIES[key] for key in categories}
    return {rule.id for rule in rules().values() if rule.category in names}


@cache
def rules() -> dict[str, Rule]:
    """Load the catalogue once."""
    entries = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    return {entry["id"]: Rule(**entry) for entry in entries}
