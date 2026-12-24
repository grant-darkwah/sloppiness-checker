"""Run every check on a project and collect the result."""

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import sqltext, yamltext
from .checks import covered_rules, run_checks
from .checks.governance import secrets_in_files
from .model import RISKS, Finding, rules, seal_of
from .project import SUPPLIED_FOLDERS, LeftOut, Project, SourceFile
from .redact import HIDDEN, NO_VALUES, SecretValues, redact, redact_reason
from .secret_lines import is_unusual, quote
from .settings import SETTINGS_NAME, Exemption, Settings
from .wording import one_line

NEEDS_SQL_PARSER = ("COR-07", "COR-21", "DQ-01", "PERF-01", "STR-02", "DBT-03", "DBT-04", "DBT-16")
NEEDS_YAML_READER = (
    *(f"DBT-{number:02}" for number in (1, 2, 4, 5, 6, 7, 11)),
    *(f"GHA-{number:02}" for number in range(2, 10)),
)


CHECK_FAILED = "the check failed"


@dataclass(frozen=True)
class Dismissal:
    """A finding somebody set aside, and why."""

    finding: Finding
    reason: str
    by: str
    confirmed_by: str = ""

    @property
    def needs_a_person(self) -> bool:
        return self.finding.is_grave and not self.finding.on_trial and not self.confirmed_by


@dataclass
class Result:
    """Everything a report needs."""

    root: Path
    findings: list[Finding] = field(default_factory=list)
    trial: list[Finding] = field(default_factory=list)  # from new checks, so shown but never counted
    dismissed: list[Dismissal] = field(default_factory=list)
    known: list[Finding] = field(default_factory=list)
    not_checked: dict[str, str] = field(default_factory=dict)
    left_out: LeftOut = field(default_factory=LeftOut)
    git_problems: list[str] = field(default_factory=list)
    files_read: int = 0
    files_judged: int = 0  # the author's own, so without the supplied ones
    unused: list[Exemption] = field(default_factory=list)
    packs: set[str] = field(default_factory=set)
    not_chosen: int = 0
    reviewed: bool = False
    rejected: list[str] = field(default_factory=list)  # review answers that didn't hold up
    repeated: list[Finding] = field(default_factory=list)  # from the review, on a line where the scanner has that rule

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
    if sqltext.sqlglot:
        # Only the statements a check tried to parse, and couldn't.
        project.left_out.unparsed = [
            f"{item.path}:{item.line}" for item in project.__dict__.get("_statements", []) if item.failed
        ]
    read = {file.path for file in [*project.files, *project.cells]}
    own = [path for path in read if path != SETTINGS_NAME and not project.is_supplied(path)]
    result = Result(project.root, left_out=project.left_out, files_read=len(read), files_judged=len(own))
    # A whole-file copy already covers every query step repeated inside it.
    copies = {f.path for f in raw if f.rule_id == "STR-02" and f.evidence.startswith("copy of ")}
    raw = [f for f in raw if f.rule_id != "STR-02" or f.path not in copies or f.evidence.startswith("copy of ")]
    unique = {(f.rule_id, f.path, f.line, f.message): f for f in raw}
    files, seen, used = {file.label: file for file in [*project.files, *project.cells]}, Counter(), []
    known = known_secrets(project)
    for finding in sorted(unique.values(), key=Finding.sort_key):
        safe = without_secrets(finding, files.get(finding.path), known)
        seen[safe.fingerprint] += 1
        safe = replace(safe, twin=seen[safe.fingerprint] - 1)
        covering = [item for item in settings.exemptions if item.covers(safe)]
        if covering:
            used += covering
            exemption = next((item for item in covering if item.confirmed_by and item.id == safe.id), covering[0])
            reason = redact_reason(exemption.reason, project.secret_values)
            person = redact(exemption.confirmed_by, project.secret_values) if exemption.id == safe.id else ""
            result.dismissed.append(Dismissal(safe, one_line(reason), "the settings file", one_line(person)))
        elif safe.on_trial:
            result.trial.append(safe)
        elif baseline and not baseline.isdisjoint((safe.id, safe.fingerprint)):  # before 0.5.0 the id was shorter
            result.known.append(safe)
        else:
            result.findings.append(safe)
    result.unused = [
        item for item in settings.exemptions if item not in used and (chosen is None or item.rule in chosen)
    ]
    result.packs = project.packs
    result.not_checked = not_checked(failed, project.packs)
    if not project.has_git:
        result.not_checked["GIT-01"] = "the project isn't a git repository, so its history can't be read"
    if chosen is not None:
        result.not_checked = {rule: why for rule, why in result.not_checked.items() if rule in chosen}
        result.not_chosen = len(set(rules()) - chosen)
    result.git_problems = sorted(set(project.git_problems))
    return result


def known_secrets(project: Project) -> SecretValues:
    """The passwords found in any file, to hide them in what's quoted from the other files too."""
    list(secrets_in_files(project))
    return SecretValues(frozenset(value for value in project.__dict__["_known_secrets"] if is_unusual(value)))


def without_secrets(finding: Finding, file: SourceFile | None, known: SecretValues) -> Finding:
    evidence = file.quote(finding.evidence, finding.line) if file else quote(finding.evidence)
    evidence = evidence if evidence == HIDDEN else redact(evidence, known)
    message = one_line(redact(redact(finding.message, file.secret_values if file else NO_VALUES), known))
    seal = finding.seal
    if finding.is_grave and not seal:
        # A finding without a line is about the whole file.
        seal = seal_of((file.line(finding.line).strip() if finding.line else file.text) + file.outputs if file else "")
    return replace(finding, message=message, evidence=evidence, seal=seal)


def not_checked(failed: dict[str, str], packs: set[str]) -> dict[str, str]:
    """Say which rules this scan can't speak for, and why."""
    reasons = {}
    covered = covered_rules()
    for rule in rules().values():
        if rule.pack and rule.pack not in packs:
            continue
        if rule.id in failed:
            reasons[rule.id] = f"{CHECK_FAILED}: {failed[rule.id]}"
        elif rule.id not in covered:
            reasons[rule.id] = "needs the AI review" if rule.check != "scan" else "not built yet"
        elif sqltext.sqlglot is None and rule.id in NEEDS_SQL_PARSER:
            reasons[rule.id] = "needs the sqlglot package (see requirements.txt)"
        elif yamltext.yaml is None and rule.id in NEEDS_YAML_READER:
            reasons[rule.id] = "needs the PyYAML package (see requirements.txt)"
    return reasons


def save_baseline(path: Path, result: Result) -> int:
    """Remember today's findings, so later scans can show only new ones."""
    marks = sorted({finding.id for finding in [*result.findings, *result.known]})
    path.write_text(json.dumps({"version": 1, "fingerprints": marks}, indent=1) + "\n", encoding="utf-8")
    return len(marks)


def load_baseline(path: Path) -> set[str]:
    return set(json.loads(path.read_text(encoding="utf-8"))["fingerprints"])
