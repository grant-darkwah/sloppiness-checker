"""The lab marks, and the reports of the trace and train commands."""

from pathlib import Path

from .grading import Category, most_points, reasons, totals
from .project import LeftOut
from .report import entry_for, left_out_lines
from .scanner import Result
from .tracing import STATUSES, Requirement
from .wording import one_line, plural, prose, safe_code, without_password

UNTESTED = "This lab type has no real review behind it yet, so treat the points as a rough guess."


def marks_json(categories: list[Category], lab: str) -> dict:
    expected, worst = totals(categories)
    return {
        "experimental": True,
        "lab": lab,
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
    }  # fmt: skip


def marks_markdown(result: Result, categories: list[Category], lab: str) -> str:
    """The marks a lab could lose, to add to the end of a report."""
    expected, worst = totals(categories)
    out = [
        "",
        "## Lab marks (experimental)",
        "",
        f"**Expected: -{expected:.2f} points. Worst case: -{worst:.2f} points.** The most that any project can lose"
        f" here is {most_points():.2f}.",
        "",
        "This is an estimate worked out from past reviews, not the real grade. Use the risk levels above to decide"
        " what to fix.",
    ]
    if lab:
        out += ["", f"Lab: {safe_code(lab)}. {UNTESTED}"]
    if not result.reviewed:
        out += ["", "Only the scanner has run. The AI review hasn't, so the real grade is likely to be worse."]
    elif missing := [c.name for c in categories if not c.reason]:
        out += ["", f"The review gave no overall level for: {'; '.join(missing)}. Those come from the findings alone."]
    if result.to_confirm:
        waiting = plural(len(result.to_confirm), "dismissed finding")
        out += ["", f"The worst case includes {waiting} that nobody has confirmed."]
    out += ["", "| Category | Expected | Worst case | Rules not checked |", "|---|---|---|---|"]
    for c in categories:
        out.append(
            f"| {c.name} | {level_text(c.expected, c.expected_points)} | {level_text(c.worst, c.worst_points)} "
            f"| {len(c.unanswered)} |"
        )
    out += ["", "### What decided each level", ""]
    for c in categories:
        places = [f"{f.rule_id} {safe_code(without_password(f.location))}" for f in reasons(c)]
        judged = f" Reviewer's reason: {prose(c.reason)}" if c.reason else ""
        out.append(f"- **{c.name}:** {', '.join(places) or 'nothing found'}.{judged}")
    return "\n".join(out) + "\n"


def level_text(level: int, points: float) -> str:
    return f"Level {level} (-{points:.2f})" if level else "Nothing found"


def trace_markdown(
    name: str, items: list[Requirement], rejected: list[str], not_found: list[str], left_out: LeftOut
) -> str:
    words = {"met": "Met", "partly": "Partly met", "missing": "Missing", "not_checked": "Not checked"}
    counts = ", ".join(f"{sum(i.status == s for i in items)} {words[s].lower()}" for s in STATUSES)
    out = [f"# Brief requirements: {prose(name)}", "", f"**{plural(len(items), 'requirement')}:** {counts}."]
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
                out.append(f"  Note: {prose(item.note)}")
            if item.evidence:
                out.append(f"  Evidence: {', '.join(safe_code(place) for place in item.evidence)}")
    if rejected:
        out += ["", "## Claims that didn't hold up", ""] + [f"- {prose(reason)}" for reason in rejected]
    if lines := left_out_lines(left_out, show_all=True, name=safe_code):
        out += ["", "## Files not looked at in full", "", *(f"- {line}" for line in lines)]
    return "\n".join(out) + "\n"


def train_markdown(source: Path, outcome: dict) -> str:
    total = len(outcome["same_file_and_category"]) + len(outcome["same_file_other_category"]) + len(outcome["missed"])
    out = [
        f"# What the real review teaches: {one_line(source.stem)}",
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
        out += ["", "## Problems reading the review", ""] + [f"- {prose(problem)}" for problem in outcome["problems"]]
    out += ["", "Nothing has been changed. Each rule, question or level change is yours to approve."]
    return "\n".join(out) + "\n"
