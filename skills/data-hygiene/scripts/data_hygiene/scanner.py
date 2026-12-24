"""Run every check on a project and collect the result."""

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import sqltext, yamltext
from .checks import covered_rules, run_checks
from .model import RISKS, Finding, rules
from .project import SUPPLIED_FOLDERS, LeftOut, Project, SourceFile
from .redact import NO_VALUES, redact
from .secret_lines import quote
from .settings import Settings

NEEDS_SQL_PARSER = ("COR-07", "DQ-01", "PERF-01", "STR-02", "DBT-03", "DBT-04")
NEEDS_YAML_READER = tuple(f"DBT-{number:02}" for number in (1, 2, 4, 5, 6, 7, 11))


@dataclass(frozen=True)
class Dismissal:
    """A finding somebody set aside, and why."""

    finding: Finding
    reason: str
    by: str
    confirmed_by: str = ""

    @property
    def needs_a_person(self) -> bool:
        """A critical finding isn't settled by a settings file or an AI. Somebody has to look."""
        return self.finding.effective_risk == "critical" and not self.confirmed_by


@dataclass
class Result:
    """Everything a report needs."""

    root: Path
    findings: list[Finding] = field(default_factory=list)
    dismissed: list[Dismissal] = field(default_factory=list)
    known: list[Finding] = field(default_factory=list)
    not_checked: dict[str, str] = field(default_factory=dict)
    left_out: LeftOut = field(default_factory=LeftOut)
    git_problems: list[str] = field(default_factory=list)
    files_read: int = 0
    packs: set[str] = field(default_factory=set)
    not_chosen: int = 0
    reviewed: bool = False
    rejected: list[str] = field(default_factory=list)  # review answers that didn't hold up

    def count(self, risk: str) -> int:
        return sum(finding.effective_risk == risk for finding in self.findings)

    @property
    def summary(self) -> str:
        return ", ".join(f"{self.count(risk)} {risk}" for risk in RISKS)

    @property
    def to_confirm(self) -> list[Dismissal]:
        return [item for item in self.dismissed if item.needs_a_person]


def by_risk(findings: list[Finding]) -> dict[str, int]:
    counts = Counter(finding.effective_risk for finding in findings)
    return {risk: counts[risk] for risk in RISKS}


def scan(
    root: Path,
    settings: Settings | None = None,
    baseline: set[str] | None = None,
    chosen: set[str] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Result:
    """Check the project, for every rule or only the chosen ones. Nothing in it is run or changed."""
    settings = settings or Settings()
    project = Project(root, excluded=settings.exclude, supplied=(*SUPPLIED_FOLDERS, *settings.supplied))
    raw, failed = run_checks(project, chosen, progress)
    result = Result(
        project.root, left_out=project.left_out, files_read=len(project.files) + len({c.path for c in project.cells})
    )
    # A whole-file copy already covers every query step repeated inside it.
    copies = {f.path for f in raw if f.rule_id == "STR-02" and f.evidence.startswith("copy of ")}
    raw = [f for f in raw if f.rule_id != "STR-02" or f.path not in copies or f.evidence.startswith("copy of ")]
    unique = {(f.rule_id, f.path, f.line, f.message): f for f in raw}
    files, seen = {file.label: file for file in [*project.files, *project.cells]}, Counter()
    for finding in sorted(unique.values(), key=Finding.sort_key):
        safe = without_secrets(finding, files.get(finding.path))
        seen[safe.fingerprint] += 1
        safe = replace(safe, twin=seen[safe.fingerprint] - 1)
        exemption = next((item for item in settings.exemptions if item.covers(safe)), None)
        if exemption:
            reason = redact(exemption.reason, project.secret_values)
            person = redact(exemption.confirmed_by, project.secret_values)
            result.dismissed.append(Dismissal(safe, reason, "the settings file", person))
        elif baseline and safe.fingerprint in baseline:
            result.known.append(safe)
        else:
            result.findings.append(safe)
    result.packs = project.packs
    result.not_checked = not_checked(failed, project.packs)
    if not project.has_git:
        result.not_checked["GIT-01"] = "the project isn't a git repository, so its history can't be read"
    if chosen is not None:
        result.not_checked = {rule: why for rule, why in result.not_checked.items() if rule in chosen}
        result.not_chosen = len(set(rules()) - chosen)
    result.git_problems = sorted(set(project.git_problems))
    return result


def without_secrets(finding: Finding, file: SourceFile | None) -> Finding:
    evidence = file.quote(finding.evidence, finding.line) if file else quote(finding.evidence)
    return replace(
        finding, message=redact(finding.message, file.secret_values if file else NO_VALUES), evidence=evidence
    )


def not_checked(failed: dict[str, str], packs: set[str]) -> dict[str, str]:
    """Say which rules this scan can't speak for, and why."""
    reasons = {}
    covered = covered_rules()
    for rule in rules().values():
        if rule.pack and rule.pack not in packs:
            continue
        if rule.id in failed:
            reasons[rule.id] = f"the check failed: {failed[rule.id]}"
        elif rule.id not in covered:
            reasons[rule.id] = "needs the AI review" if rule.check != "scan" else "not built yet"
        elif sqltext.sqlglot is None and rule.id in NEEDS_SQL_PARSER:
            reasons[rule.id] = "needs the sqlglot package (see requirements.txt)"
        elif yamltext.yaml is None and rule.id in NEEDS_YAML_READER:
            reasons[rule.id] = "needs the PyYAML package (see requirements.txt)"
    return reasons


def save_baseline(path: Path, result: Result) -> int:
    """Remember today's findings, so later scans can show only new ones."""
    marks = sorted({finding.fingerprint for finding in [*result.findings, *result.known]})
    path.write_text(json.dumps({"version": 1, "fingerprints": marks}, indent=1) + "\n", encoding="utf-8")
    return len(marks)


def load_baseline(path: Path) -> set[str]:
    return set(json.loads(path.read_text(encoding="utf-8"))["fingerprints"])
