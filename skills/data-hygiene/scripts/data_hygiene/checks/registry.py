"""Keep the list of checks, and run them one by one."""

from collections.abc import Callable, Iterable, Iterator

from ..model import Finding
from ..project import Project
from ..redact import redact
from ..time_limit import time_limit

Check = Callable[[Project], Iterable[Finding]]
CHECK_SECONDS = 120
CHECKS: list[tuple[tuple[str, ...], Check]] = []


def check(*rule_ids: str) -> Callable[[Check], Check]:
    """Register a function that looks for breaches of these rules."""

    def register(function: Check) -> Check:
        CHECKS.append((rule_ids, function))
        return function

    return register


def covered_rules() -> set[str]:
    return {rule_id for rule_ids, _ in CHECKS for rule_id in rule_ids}


def run_checks(
    project: Project, chosen: set[str] | None = None, progress: Callable[[int, int], None] | None = None
) -> tuple[list[Finding], dict[str, str]]:
    """Return the findings, and the rules whose check itself failed. Without a choice, every check runs.

    One broken check mustn't hide the others, but it must never look like a pass either.
    """
    findings: list[Finding] = []
    failed: dict[str, str] = {}
    wanted = [(ids, function) for ids, function in CHECKS if chosen is None or chosen & set(ids)]
    for number, (rule_ids, function) in enumerate(wanted):
        if progress:
            progress(number, len(wanted))
        try:
            with time_limit(CHECK_SECONDS):
                findings.extend(f for f in function(project) if chosen is None or f.rule_id in chosen)
        except Exception as error:  # noqa: BLE001 - reported to the user as "not checked"
            # The error can quote the line it stopped on, and that line can hold a password.
            reason = redact(f"{type(error).__name__} in {function.__name__}: {error}")
            failed.update(dict.fromkeys(rule_ids, reason))
    return findings, failed


def by_file(findings: Iterable[Finding]) -> Iterator[Finding]:
    """Keep one finding per rule and file, noting how many more there are."""
    grouped: dict[tuple[str, str], list[Finding]] = {}
    for finding in findings:
        grouped.setdefault((finding.rule_id, finding.path), []).append(finding)
    for group in grouped.values():
        first, more = group[0], len(group) - 1
        message = f"{first.message} ({more} more in this file)" if more else first.message
        yield Finding(
            first.rule_id, first.path, first.line, message, first.evidence, first.confidence, first.risk, first.also
        )  # fmt: skip
