"""Check one downloaded project and save the result for the page. The server runs this as its own process."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/data-hygiene/scripts"))

from data_hygiene.grading import WEIGHTS, grade  # noqa: E402 - needs the path above
from data_hygiene.model import CATEGORIES, RISKS, Finding, rules, rules_in  # noqa: E402
from data_hygiene.project import SUPPLIED_FOLDERS, Project, SourceFile  # noqa: E402
from data_hygiene.redact import HIDDEN, find_secrets, redact  # noqa: E402
from data_hygiene.report import HEADINGS, as_markdown, grouped, limits  # noqa: E402
from data_hygiene.scanner import Result, scan  # noqa: E402
from data_hygiene.settings import Settings, SettingsError, load_settings  # noqa: E402

LINES_AROUND = 3
LONGEST_LINE = 240
MOST_PLACES = 50
MEMORY_LIMIT = 3 * 1024**3
SETTINGS_FILES = (".ini", ".cfg", ".conf", ".properties", ".yml", ".yaml", ".toml", ".example", ".sample")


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
    if file is None or not finding.line or finding.evidence == HIDDEN or "PRIVATE KEY" in file.text:
        return []
    secret_lines = {
        file.line_of(position)
        for position, _ in find_secrets(file.text, settings_file=file.path.endswith(SETTINGS_FILES))
    }
    first, last = max(1, finding.line - LINES_AROUND), min(len(file.lines), finding.line + LINES_AROUND)
    return [
        {
            "number": number,
            "text": HIDDEN
            if number in secret_lines
            else redact(file.line(number).replace("\t", "    "))[:LONGEST_LINE],
            "flagged": number == finding.line,
        }
        for number in range(first, last + 1)
    ]


def files_by_label(project: Project) -> dict[str, SourceFile]:
    return {file.label: file for file in [*project.files, *project.cells]}


def place(finding: Finding, files: dict[str, SourceFile]) -> dict:
    return {
        "path": finding.path,
        "file": re.sub(r" \(cell \d+\)$", "", finding.path),
        "line": finding.line,
        "message": finding.message,
        "confidence": finding.confidence,
        "also": list(finding.also[:10]),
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
    return "\n".join(
        [
            "", "## Marks lost, from the scanner alone", "",
            f"About {total:.2f} points. This isn't the full grade: the rules not checked can cost marks too.", "",
            "| Category | Level (0 to 3) | Points | Rules not checked |", "|---|---|---|---|", *rows, "",
        ]
    )  # fmt: skip


def for_page(result: Result, project: Project, settings: Settings, chosen: list[str]) -> dict:
    """Everything the page shows, already grouped and in order."""
    files = files_by_label(project)
    problems = []
    for risk in RISKS:
        for rule_id, found in grouped(result.findings, risk):
            rule = rules()[rule_id]
            problems.append(
                {
                    "rule": rule_id, "title": rule.title, "category": rule.category, "risk": risk,
                    "why": rule.why, "fix": rule.fix, "count": len(found),
                    "places": [place(finding, files) for finding in found[:MOST_PLACES]],
                }
            )  # fmt: skip
    marks = marks_lost(result, chosen)
    notes = limits(result)
    if settings.exclude:
        notes.append(f"Skipped by the project's own settings file: {', '.join(settings.exclude)}")
    return {
        "counts": {risk: result.count(risk) for risk in RISKS},
        "marks": marks,
        "headings": HEADINGS,
        "files_read": result.files_read,
        "tools": sorted(result.packs),
        "problems": problems,
        "accepted": [f"{f.rule_id} {f.location}: {item.reason}" for f, item in result.accepted],
        "limits": [redact(note) for note in notes],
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
    options = parser.parse_args()
    limit_memory()
    try:
        settings = load_settings(None, options.project)
        settings.supplied = (*settings.supplied, *options.supplied)
        result = scan(
            options.project,
            settings,
            chosen=rules_in(options.only) if options.only else None,
            progress=lambda done, total: options.progress.write_text(f"{done} {total}", encoding="utf-8"),
        )
        project = Project(options.project, excluded=settings.exclude, supplied=(*SUPPLIED_FOLDERS, *settings.supplied))
        content = for_page(result, project, settings, options.only)
    except SettingsError as error:
        content = {"error": redact(str(error)).replace(str(options.project), "the project")}
    except MemoryError:
        content = {"error": "This project needs more memory than the checker allows."}
    options.output.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
