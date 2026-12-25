"""Estimate the level and points a grader would give each category. docs/scoring.md explains the numbers."""

from dataclasses import dataclass, field

from .model import RISKS, Finding, rules
from .scanner import Result

WEIGHTS = {
    "Correctness, transforms and analytical rigor": 3,
    "Pipeline reliability and orchestration": 3,
    "Data quality and schema contracts": 3,
    "Data governance and secrets": 3,
    "Structure and script organization": 2,
    "Reproducibility and dependencies": 2,
    "Readability, naming and formatting": 1,
    "Documentation and completeness": 1,
}
POINTS_PER_STEP = 4 / 11
# Medium and low risk rules that real reviews have marked down harder than their risk suggests.
SEEN_AT_LEVEL_2 = {"STR-01", "STR-02", "REP-02", "REP-04", "READ-04", "READ-09", "DOC-02", "DOC-03"}
SEEN_AT_LEVEL_3 = {"READ-01"}


@dataclass
class Category:
    name: str
    expected: int
    worst: int
    findings: list[Finding] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    reason: str = ""  # the reviewer's reason for the level, when there is one

    @property
    def expected_points(self) -> float:
        return points(self.name, self.expected)

    @property
    def worst_points(self) -> float:
        return points(self.name, self.worst)


def points(category: str, level: int) -> float:
    return level * WEIGHTS[category] * POINTS_PER_STEP


def most_points() -> float:
    """What a project loses when every category is at the worst level."""
    return sum(points(name, 3) for name in WEIGHTS)


def suggested_level(finding: Finding) -> int:
    """The level this one finding points to on its own."""
    if finding.effective_risk == "critical" or finding.rule_id in SEEN_AT_LEVEL_3:
        return 3
    if finding.effective_risk == "high" or finding.rule_id in SEEN_AT_LEVEL_2:
        return 2
    return 1


def grade(result: Result, levels: dict[str, tuple[int, str]] | None = None) -> list[Category]:
    """Work out each category's level.

    With a review, its overall level counts, because a careful reader always finds something serious and that says
    little about the whole. Without one, the level comes from the findings alone.
    """
    categories = []
    for name in WEIGHTS:
        found = [f for f in result.findings if rules()[f.rule_id].category == name]
        likely = [f for f in found if f.confidence != "possible"]
        expected = max((suggested_level(f) for f in likely), default=0)
        worst = max((suggested_level(f) for f in found), default=0)
        serious = {f.rule_id for f in found if suggested_level(f) > 1}
        if len(serious) > 1:
            worst = 3
        waiting = [item.finding for item in result.to_confirm if rules()[item.finding.rule_id].category == name]
        judged, reason = (levels or {}).get(name, (None, ""))
        if judged is not None:
            critical = any(f.effective_risk == "critical" for f in likely)
            pointed_to = max(expected, worst)
            expected = 3 if critical else judged
            worst = min(3, expected + 1) if pointed_to > expected else expected
        unanswered = [rule for rule in result.not_checked if rules()[rule].category == name]
        worst = max([expected, worst, *map(suggested_level, waiting)])
        categories.append(Category(name, expected, worst, found, unanswered, reason))
    return categories


def totals(categories: list[Category]) -> tuple[float, float]:
    return sum(c.expected_points for c in categories), sum(c.worst_points for c in categories)


def reasons(category: Category, limit: int = 3) -> list[Finding]:
    """The findings that decided the level, one per rule."""
    ordered = sorted(
        category.findings,
        key=lambda f: (-suggested_level(f), f.confidence == "possible", RISKS.index(f.effective_risk)),
    )
    chosen: dict[str, Finding] = {}
    for finding in ordered:
        chosen.setdefault(finding.rule_id, finding)
    return list(chosen.values())[:limit]
