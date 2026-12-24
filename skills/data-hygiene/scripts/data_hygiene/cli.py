"""The command line."""

import argparse
import json
import sys
import zipfile
from pathlib import Path

from . import __version__
from .grade_report import marks_json, marks_markdown, trace_markdown, train_markdown
from .grading import grade
from .model import CATEGORIES, RISKS, rules, rules_in
from .project import SUPPLIED_FOLDERS, Project
from .redact import redact
from .report import FORMATS, as_markdown, json_content, left_out_lines, risks_in
from .review import blank_review, combine, load_review
from .scanner import Result, load_baseline, save_baseline, scan
from .settings import Settings, SettingsError, load_settings, named_places
from .tracing import blank_trace, files_not_found, load_trace, read_brief
from .training import compare, read_review, saved_marks
from .wording import json_text, one_line, without_password


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hygiene", description="Check a data engineering project for sloppiness.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    scanning = commands.add_parser("scan", help="list problems, ranked by risk")
    add_project_options(scanning)
    scanning.add_argument("--format", choices=sorted(FORMATS), default="terminal")
    scanning.add_argument(
        "--only", action="append", choices=list(CATEGORIES), help="check only this category; repeatable"
    )
    scanning.add_argument("--all", action="store_true", help="list every place, not just the first few")
    scanning.add_argument("--baseline", type=Path, help="hide findings saved in this file")
    scanning.add_argument("--save-baseline", type=Path, help="save today's findings to this file")

    asking = commands.add_parser("checklist", help="write the questions only a reader can answer, for the AI review")
    add_project_options(asking)
    asking.add_argument("--lab-marks", action="store_true", help="also ask for the levels that lab marks need")

    reporting = commands.add_parser("report", help="put the scan and a filled-in AI review in one report")
    add_project_options(reporting)
    reporting.add_argument("--review", type=Path, help="the filled-in file from 'checklist'")
    reporting.add_argument("--format", choices=("json", "markdown"), default="markdown")
    reporting.add_argument("--all", action="store_true", help="list every place, not just the first few")
    reporting.add_argument("--lab-marks", action="store_true", help="also estimate the marks a lab would lose")
    reporting.add_argument("--lab", default="", help="with --lab-marks: a kind of lab with no past review yet")

    tracing = commands.add_parser("trace", help="link each requirement in the brief to its evidence")
    add_project_options(tracing)
    tracing.add_argument("--brief", type=Path, help="the lab brief (.md, .txt or .docx): writes the list to fill in")
    tracing.add_argument("--answers", type=Path, help="the filled-in list: checks it and writes the report")

    training = commands.add_parser("train", help="compare a real review with the lab marks you had saved")
    training.add_argument("review", type=Path, help="the real review, as a text file")
    training.add_argument("--grade", type=Path, required=True, help="a report saved with --lab-marks --format json")
    training.add_argument("--output", type=Path, help="write the report to this file instead of the screen")

    explaining = commands.add_parser("explain", help="show one rule, or list them all")
    explaining.add_argument("rule", nargs="?", help="for example REL-01")
    return parser


def add_project_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("project", type=Path, help="the project folder; it is only read, never changed")
    command.add_argument("--output", type=Path, help="write to this file instead of the screen")
    command.add_argument("--settings", type=Path, help="settings file (default: .data-hygiene.toml in the project)")
    command.add_argument("--supplied", action="append", default=[], metavar="PATH",
                         help="a file or folder handed out with the lab, so not checked as your work")  # fmt: skip


def explain(rule_id: str | None) -> str:
    if rule_id is None:
        ordered = sorted(rules().values(), key=lambda rule: (RISKS.index(rule.risk), rule.id))
        return "\n".join(f"{rule.id:8} {rule.risk:9} {rule.title}{' (on trial)' * rule.trial}" for rule in ordered)
    rule = rules().get(rule_id.upper())
    if rule is None:
        raise SettingsError(f"There is no rule called '{rule_id}'. Run 'explain' on its own to list them.")
    lines = [f"{rule.id}: {rule.title}", f"Category: {rule.category}", f"Risk: {rule.risk}", f"Source: {rule.source}"]
    if rule.trial:
        lines.append("On trial: its findings are shown but not counted, until enough have been judged right")
    if rule.why:
        lines += [f"Why it matters: {rule.why}", f"Fix: {rule.fix}"]
    else:
        lines.append("This rule isn't built yet.")
    if rule.ask:
        lines.append(f"What to look for: {rule.ask}")
    return "\n".join(lines)


def settings_for(options: argparse.Namespace) -> Settings:
    """Check the paths given, and read the project's settings."""
    root = options.project
    if not root.is_dir():
        raise SettingsError(f"{root} isn't a folder")
    for target in (options.output, getattr(options, "save_baseline", None)):
        if target and target.resolve().is_relative_to(root.resolve()):
            raise SettingsError(f"{target} is inside the project, which this tool never changes. Choose another place.")
    settings = load_settings(options.settings, root)
    settings.supplied = (*settings.supplied, *named_places(options.supplied, "supplied"))
    return settings


def open_project(options: argparse.Namespace, settings: Settings) -> Project:
    return Project(options.project, excluded=settings.exclude, supplied=(*SUPPLIED_FOLDERS, *settings.supplied))


def summary(result: Result) -> str:
    return f"{len(result.findings)} findings ({result.summary})"


def run_scan(options: argparse.Namespace) -> tuple[str, str]:
    settings = settings_for(options)
    baseline = load_baseline(options.baseline) if options.baseline else None
    result = scan(options.project, settings, baseline, rules_in(options.only) if options.only else None)
    if options.save_baseline:
        count = save_baseline(options.save_baseline, result)
        risks = risks_in([*result.findings, *result.known])
        print(f"Saved {count} findings to {options.save_baseline}: {risks or 'none'}", file=sys.stderr)
    return FORMATS[options.format](result, show_all=options.all), summary(result)


def run_checklist(options: argparse.Namespace) -> tuple[str, str]:
    result = scan(options.project, settings_for(options))
    text = blank_review(result, left_out_lines(result.left_out, show_all=True), lab_marks=options.lab_marks)
    return text, f"questions to answer, and {len(result.findings) + len(result.trial)} scan findings to confirm"


def run_report(options: argparse.Namespace) -> tuple[str, str]:
    if options.lab and not options.lab_marks:
        raise SettingsError("--lab only matters with --lab-marks")
    settings = settings_for(options)
    result, levels = scan(options.project, settings), None
    if options.review:
        review = load_review(options.review, open_project(options, settings), lab_marks=options.lab_marks)
        result, levels = combine(result, review), review.levels
    categories = grade(result, levels) if options.lab_marks else []
    if options.format == "json":
        content = json_content(result)
        if options.lab_marks:
            content["lab_marks"] = marks_json(categories, options.lab)
        return json_text(content), summary(result)
    text = as_markdown(result, show_all=options.all)
    return text + (marks_markdown(result, categories, options.lab) if options.lab_marks else ""), summary(result)


def run_trace(options: argparse.Namespace) -> tuple[str, str]:
    project = open_project(options, settings_for(options))
    if options.answers:
        items, rejected = load_trace(options.answers, project)
        not_found = files_not_found(options.answers, project)
        text = trace_markdown(without_password(project.root.name), items, rejected, not_found, project.left_out)
        return text, f"{len(items)} requirements"
    if not options.brief:
        raise SettingsError("Give --brief to make the list, or --answers to check a filled-in one")
    return blank_trace(read_brief(options.brief), project), "requirements to fill in"


def run_train(options: argparse.Namespace) -> tuple[str, str]:
    saved = json.loads(options.grade.read_text(encoding="utf-8"))
    try:
        marks = saved_marks(saved)
    except ValueError as error:
        raise SettingsError(f"{options.grade} can't be compared: {error}") from error
    outcome = compare(read_review(options.review.read_text(encoding="utf-8")), marks)
    return train_markdown(options.review, outcome), f"{len(outcome['missed'])} remarks missed"


COMMANDS = {
    "scan": run_scan, "checklist": run_checklist, "report": run_report, "trace": run_trace, "train": run_train,
}  # fmt: skip


def main(arguments: list[str] | None = None) -> int:
    """Return 0 when the command ran, whatever it found, and 2 when it couldn't run."""
    options = build_parser().parse_args(arguments)
    try:
        if options.command == "explain":
            print(explain(options.rule))
            return 0
        text, short = COMMANDS[options.command](options)
        if options.output:
            options.output.write_text(text, encoding="utf-8")
            print(f"Written to {options.output}: {short}")
        else:
            print(text)
    except (SettingsError, OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"hygiene: {one_line(redact(str(error)))}", file=sys.stderr)
        return 2
    return 0
