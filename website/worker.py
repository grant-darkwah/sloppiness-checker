"""Check one downloaded project and save the result for the page. The server runs this as its own process."""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/data-hygiene/scripts"))

from data_hygiene.grading import WEIGHTS, grade  # noqa: E402 - needs the path above
from data_hygiene.model import CATEGORIES, RISKS, Finding, rules, rules_in  # noqa: E402
from data_hygiene.project import SUPPLIED_FOLDERS, Project, SourceFile  # noqa: E402
from data_hygiene.redact import HIDDEN, redact  # noqa: E402
from data_hygiene.report import (  # noqa: E402
    HEADINGS,
    TRIAL_MEANS,
    as_markdown,
    dismissal_line,
    grouped,
    limits,
    not_counted,
)
from data_hygiene.scanner import Result, scan  # noqa: E402
from data_hygiene.settings import SettingsError, load_settings, named_places  # noqa: E402
from data_hygiene.wording import json_text, plural, without_password  # noqa: E402

LINES_AROUND = 3
LONGEST_LINE = 240
MOST_PLACES = 50
MEMORY_LIMIT = 3 * 1024**3

ONE_BRANCH = "Only one branch was downloaded, so old passwords on other branches weren't searched for"


def limit_memory() -> None:
    """Stop an odd project from using up the computer's memory."""
    try:
        import resource  # noqa: PLC0415 - not available on Windows

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    except (ImportError, ValueError, OSError):
        pass


def code_around(finding: Finding, files: dict[str, SourceFile]) -> list[dict]:
    """The lines near a problem, with anything secret hidden."""
    file = files.get(finding.path)
    if file is None or not finding.line or finding.rule_id == "GOV-01":
        return []
    first, last = max(1, finding.line - LINES_AROUND), min(len(file.lines), finding.line + LINES_AROUND)
    return [
        {
            "number": number,
            "text": HIDDEN
            if number in file.secret_lines
            else redact(file.line(number).replace("\t", "    "), file.secret_values)[:LONGEST_LINE],
            "flagged": number == finding.line,
        }
        for number in range(first, last + 1)
    ]


def files_by_label(project: Project) -> dict[str, SourceFile]:
    return {file.label: file for file in [*project.files, *project.cells]}


def place(finding: Finding, files: dict[str, SourceFile]) -> dict:
    return {
        "path": without_password(finding.path),
        "file": without_password(re.sub(r" \(cell \d+\)$", "", finding.path)),
        "line": finding.line,
        "message": finding.message,
        "confidence": finding.confidence,
        "also": [without_password(path) for path in finding.also[:10]],
        "code": code_around(finding, files),
        "id": finding.fingerprint,
    }


def marks_lost(result: Result, chosen: list[str]) -> list[dict]:
    """The points each scored category would lose from the scanner's findings alone."""
    names = {CATEGORIES[key] for key in chosen or CATEGORIES} & set(WEIGHTS)
    return [
        {
            "category": c.name,
            "level": c.expected,
            "points": round(c.expected_points, 2),
            "not_checked": len(c.unanswered),
            "to_confirm": sum(rules()[item.finding.rule_id].category == c.name for item in result.to_confirm),
        }
        for c in grade(result)
        if c.name in names
    ]


def marks_in_report(marks: list[dict]) -> str:
    """The same marks, for the downloaded report."""
    if not marks:
        return ""
    total = sum(item["points"] for item in marks)
    rows = [
        f"| {m['category']} | {m['level']} | {'-' if m['points'] else ''}{m['points']:.2f} | {m['not_checked']} |"
        for m in marks
    ]
    waiting = sum(item["to_confirm"] for item in marks)
    note = f" It also leaves out {plural(waiting, 'dismissed finding')} that nobody has confirmed." if waiting else ""
    return "\n".join(
        [
            "", "## Lab marks lost, from the scanner alone (experimental)", "",
            f"About {total:.2f} points. This isn't the full grade: the rules not checked can cost marks too.{note}", "",
            "| Category | Level (0 to 3) | Points | Rules not checked |", "|---|---|---|---|", *rows, "",
        ]
    )  # fmt: skip


def by_rule(findings: list[Finding], files: dict[str, SourceFile]) -> list[dict]:
    """Each broken rule with its places, most serious first."""
    return [
        {
            "rule": rule_id, "title": rules()[rule_id].title, "category": rules()[rule_id].category, "risk": risk,
            "why": rules()[rule_id].why, "fix": rules()[rule_id].fix, "count": len(found),
            "places": [place(finding, files) for finding in found[:MOST_PLACES]],
        }
        for risk in RISKS
        for rule_id, found in grouped(findings, risk)
    ]  # fmt: skip


def for_page(result: Result, project: Project, chosen: list[str], *, lab_marks: bool) -> dict:
    """Everything the page shows, already grouped and in order."""
    files = files_by_label(project)
    marks = marks_lost(result, chosen) if lab_marks else []
    return {
        "counts": {risk: result.count(risk) for risk in RISKS},
        "marks": marks,
        "headings": HEADINGS,
        "files_read": result.files_read,
        "tools": sorted(result.packs),
        "problems": by_rule(result.findings, files),
        "trial": by_rule(result.trial, files),
        "trial_means": TRIAL_MEANS,
        "to_confirm": [dismissal_line(item) for item in result.to_confirm],
        "dismissed": [dismissal_line(item) for item in result.dismissed if not item.needs_a_person],
        "not_counted": not_counted(result),
        "limits": [*limits(result, show_all=True), ONE_BRANCH],
        "commit": project.git("rev-parse", "HEAD").strip(),
        "markdown": as_markdown(result, show_all=True) + marks_in_report(marks),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--progress", type=Path, required=True)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--supplied", action="append", default=[])
    parser.add_argument("--lab-marks", action="store_true")
    options = parser.parse_args()
    limit_memory()
    try:
        settings = load_settings(None, options.project)
        settings.supplied = (*settings.supplied, *named_places(options.supplied, "supplied"))
        result = scan(
            options.project,
            settings,
            chosen=rules_in(options.only) if options.only else None,
            progress=lambda done, total: options.progress.write_text(f"{done} {total}", encoding="utf-8"),
        )
        project = Project(options.project, excluded=settings.exclude, supplied=(*SUPPLIED_FOLDERS, *settings.supplied))
        content = for_page(result, project, options.only, lab_marks=options.lab_marks)
    except SettingsError as error:
        content = {"error": redact(str(error).replace(str(options.project), "the project"))}
    except MemoryError:
        content = {"error": "This project needs more memory than the checker allows."}
    options.output.write_text(json_text(content), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
