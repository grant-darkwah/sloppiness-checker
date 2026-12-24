"""The command line."""

import argparse
import json
import sys
import zipfile
from pathlib import Path

from . import __version__
from .grade_report import grade_json, grade_markdown, trace_markdown, train_markdown
from .grading import grade
from .model import CATEGORIES, RISKS, rules, rules_in
from .project import SUPPLIED_FOLDERS, Project
from .redact import redact
from .report import FORMATS
from .review import blank_review, combine, load_review
from .scanner import Result, load_baseline, save_baseline, scan
from .settings import Settings, SettingsError, load_settings
from .tracing import blank_trace, files_not_found, load_trace, read_brief
from .training import compare, read_review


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

    grading = commands.add_parser("grade", help="estimate the points each category would lose")
    add_project_options(grading)
    grading.add_argument("--review", type=Path, help="the filled-in file from 'checklist'")
    grading.add_argument("--format", choices=("json", "markdown"), default="markdown")
    grading.add_argument("--lab", default="", help="a lab type with no past review, so the grade is marked as untested")

    tracing = commands.add_parser("trace", help="link each requirement in the brief to its evidence")
    add_project_options(tracing)
    tracing.add_argument("--brief", type=Path, help="the lab brief (.md, .txt or .docx): writes the list to fill in")
    tracing.add_argument("--answers", type=Path, help="the filled-in list: checks it and writes the report")

    training = commands.add_parser("train", help="compare a real review with the grade you had saved")
    training.add_argument("review", type=Path, help="the real review, as a text file")
    training.add_argument("--grade", type=Path, required=True, help="the grade saved with --format json")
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
        return "\n".join(f"{rule.id:8} {rule.risk:9} {rule.title}" for rule in ordered)
    rule = rules().get(rule_id.upper())
    if rule is None:
        raise SettingsError(f"There is no rule called '{rule_id}'. Run 'explain' on its own to list them.")
    lines = [f"{rule.id}: {rule.title}", f"Category: {rule.category}", f"Risk: {rule.risk}", f"Source: {rule.source}"]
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
    settings.supplied = (*settings.supplied, *options.supplied)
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
        print(f"Saved {count} findings to {options.save_baseline}", file=sys.stderr)
    return FORMATS[options.format](result, show_all=options.all), summary(result)


def run_checklist(options: argparse.Namespace) -> tuple[str, str]:
    result = scan(options.project, settings_for(options))
    return blank_review(result), f"questions to answer, and {len(result.findings)} scan findings to confirm"


def run_grade(options: argparse.Namespace) -> tuple[str, str]:
    settings = settings_for(options)
    result, review = scan(options.project, settings), None
    if options.review:
        review = load_review(options.review, open_project(options, settings))
        result = combine(result, review)
    categories = grade(result, review.levels if review else None)
    make = grade_json if options.format == "json" else grade_markdown
    return make(result, categories, review, options.lab), summary(result)


def run_trace(options: argparse.Namespace) -> tuple[str, str]:
    project = open_project(options, settings_for(options))
    if options.answers:
        items, rejected = load_trace(options.answers, project)
        return trace_markdown(
            project.root.name, items, rejected, files_not_found(options.answers, project)
        ), f"{len(items)} requirements"
    if not options.brief:
        raise SettingsError("Give --brief to make the list, or --answers to check a filled-in one")
    return blank_trace(read_brief(options.brief), project), "requirements to fill in"


def run_train(options: argparse.Namespace) -> tuple[str, str]:
    saved = json.loads(options.grade.read_text(encoding="utf-8"))
    if not isinstance(saved, dict) or "categories" not in saved:
        raise SettingsError(f"{options.grade} isn't a grade saved with --format json")
    outcome = compare(read_review(options.review.read_text(encoding="utf-8")), saved)
    return train_markdown(options.review, outcome), f"{len(outcome['missed'])} remarks missed"


COMMANDS = {
    "scan": run_scan, "checklist": run_checklist, "grade": run_grade, "trace": run_trace, "train": run_train,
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
        print(f"hygiene: {redact(str(error))}", file=sys.stderr)
        return 2
    return 0
