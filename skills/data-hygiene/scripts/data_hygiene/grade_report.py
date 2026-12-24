"""Reports for the grade, trace and train commands."""

import json
from pathlib import Path

from .grading import Category, reasons, totals
from .model import rules
from .report import entry_for, limits, safe_code
from .review import Review
from .scanner import Result
from .tracing import STATUSES, Requirement

UNTESTED = "This lab type has no real review behind it yet, so treat the points as a rough guess."


def grade_json(result: Result, categories: list[Category], review: Review | None, lab: str) -> str:
    expected, worst = totals(categories)
    content = {
        "project": result.root.name,
        "lab": lab,
        "reviewed": review is not None,
        "expected_total": round(expected, 2),
        "worst_total": round(worst, 2),
        "categories": [
            {
                "name": c.name, "expected": c.expected, "worst": c.worst,
                "expected_points": round(c.expected_points, 2), "worst_points": round(c.worst_points, 2),
                "unanswered": c.unanswered, "reason": c.reason, "findings": [entry_for(f) for f in c.findings],
            }
            for c in categories
        ],
        "false_alarms": review.false_alarms if review else {},
        "rejected": review.rejected if review else [],
    }  # fmt: skip
    return json.dumps(content, indent=2, ensure_ascii=False) + "\n"


def grade_markdown(result: Result, categories: list[Category], review: Review | None, lab: str) -> str:
    expected, worst = totals(categories)
    out = [
        f"# Estimated grade: {result.root.name}",
        "",
        f"**Expected: -{expected:.2f} points. Worst case: -{worst:.2f} points.**",
        "",
        "This is an estimate worked out from past reviews, not the real grade.",
    ]
    if lab:
        out += ["", f"Lab: {safe_code(lab)}. {UNTESTED}"]
    if review is None:
        out += ["", "Only the scanner has run. The AI review hasn't, so the real grade is likely to be worse."]
    elif missing := [c.name for c in categories if not c.reason]:
        out += ["", f"The review gave no overall level for: {'; '.join(missing)}. Those come from the findings alone."]
    out += ["", "| Category | Expected | Worst case | Rules not checked |", "|---|---|---|---|"]
    for c in categories:
        out.append(
            f"| {c.name} | {level_text(c.expected, c.expected_points)} | {level_text(c.worst, c.worst_points)} "
            f"| {len(c.unanswered)} |"
        )
    out += ["", "## What decided each level"]
    for c in categories:
        out += ["", f"### {c.name}", ""]
        if c.reason:
            out += [f"Reviewer's reason: {c.reason}", ""]
        if not c.findings:
            out.append("Nothing found." if not c.unanswered else "Nothing found, but some rules weren't checked.")
        for f in reasons(c):
            out.append(f"- **{f.rule_id}** {safe_code(f.location)} ({f.effective_risk}, {f.confidence}): {f.message}")
            out.append(f"  Fix: {rules()[f.rule_id].fix}")
        more = len(c.findings) - len(reasons(c))
        if more > 0:
            out.append(f"- and {more} more")
    if review and review.false_alarms:
        out += ["", "## Set aside as false alarms", ""]
        out += [f"- {reason}" for reason in review.false_alarms.values()]
    if review and review.rejected:
        out += ["", "## Review answers that didn't hold up", ""]
        out += [f"- {reason}" for reason in review.rejected]
    out += ["", "## Not checked", ""]
    out += [f"- {line}" for line in limits(result)] or ["- Every rule was checked."]
    return "\n".join(out) + "\n"


def level_text(level: int, points: float) -> str:
    return f"Level {level} (-{points:.2f})" if level else "Nothing found"


def trace_markdown(name: str, items: list[Requirement], rejected: list[str], not_found: list[str] | None = None) -> str:
    words = {"met": "Met", "partly": "Partly met", "missing": "Missing", "not_checked": "Not checked"}
    counts = ", ".join(f"{sum(i.status == s for i in items)} {words[s].lower()}" for s in STATUSES)
    out = [f"# Brief requirements: {name}", "", f"**{len(items)} requirements:** {counts}."]
    if not_found:
        out += ["", "## Files the brief names that aren't in the project", ""]
        out += [f"- {safe_code(file)}" for file in not_found]
    for status in ("missing", "partly", "not_checked", "met"):
        chosen = [item for item in items if item.status == status]
        if chosen:
            out += ["", f"## {words[status]}", ""]
        for item in chosen:
            out.append(f"- {item.number}. {safe_code(item.text)}")
            if item.note:
                out.append(f"  Note: {item.note}")
            if item.evidence:
                out.append(f"  Evidence: {', '.join(safe_code(place) for place in item.evidence)}")
    if rejected:
        out += ["", "## Claims that didn't hold up", ""] + [f"- {reason}" for reason in rejected]
    return "\n".join(out) + "\n"


def train_markdown(source: Path, outcome: dict) -> str:
    total = len(outcome["same_file_and_category"]) + len(outcome["same_file_other_category"]) + len(outcome["missed"])
    out = [
        f"# What the real review teaches: {source.stem}",
        "",
        f"Real total: -{outcome['real_total']:.2f}. Expected: -{outcome['expected_total']:.2f}. "
        f"Worst case: -{outcome['worst_total']:.2f}.",
        "",
        "| Category | Real level | Expected | Worst case |",
        "|---|---|---|---|",
    ]
    out += [
        f"| {name} | {row['real']} | {row['expected']} | {row['worst']} |" for name, row in outcome["levels"].items()
    ]
    out += [
        "",
        f"The review made {total} remarks with a file name:",
        "",
        f"- {len(outcome['same_file_and_category'])} have a finding in the same file and category",
        f"- {len(outcome['same_file_other_category'])} have a finding in the same file but another category",
        f"- {len(outcome['missed'])} have nothing in that file",
        "",
        "A finding in the same file isn't always the same problem, so compare them by hand.",
    ]
    if outcome["missed"]:
        out += ["", "## Missed: is a new rule or a better question needed?", ""]
        for entry in outcome["missed"]:
            place = safe_code(f"{entry['path']}:{entry['line']}")
            out.append(f"- {entry['category']}, {place}: {safe_code(entry['text'][:240])}")
    off = [name for name, row in outcome["levels"].items() if abs(row["real"] - row["expected"]) > 1]
    if off:
        out += ["", "## Levels more than one step out", ""] + [f"- {name}" for name in off]
    if outcome["problems"]:
        out += ["", "## Problems reading the review", ""] + [f"- {problem}" for problem in outcome["problems"]]
    out += ["", "Nothing has been changed. Each rule, question or level change is yours to approve."]
    return "\n".join(out) + "\n"
