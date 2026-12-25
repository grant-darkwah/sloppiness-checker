"""The command line."""

import argparse
import os
import sys
import traceback
from pathlib import Path
from typing import NamedTuple

from . import __version__
from .grade_report import marks_json, marks_markdown, trace_markdown, train_markdown
from .grading import grade
from .inputs import InputError, read_json, read_text
from .model import CATEGORIES, RISKS, rules, rules_in
from .project import SUPPLIED_FOLDERS, Project
from .redact import redact
from .report import FORMATS, as_markdown, json_content, left_out_lines, risks_in
from .review import blank_review, combine, load_review
from .scanner import CHECK_FAILED, Result, load_baseline, save_baseline, scan
from .settings import Settings, SettingsError, load_settings, named_places, why_no_ai
from .tracing import blank_trace, files_not_found, load_trace, read_brief
from .training import compare, read_review, saved_marks
from .wording import json_text, one_line, plural, some, without_password


class Outcome(NamedTuple):
    """What a command wrote, the same in a few words, and why --fail-on fails it, if it does."""

    text: str
    short: str
    failing: str = ""


FAIL_ON = ("critical", "high")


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
    add_fail_on(scanning)

    asking = commands.add_parser("checklist", help="write the questions only a reader can answer, for the AI review")
    add_project_options(asking)
    asking.add_argument("--lab-marks", action="store_true", help="also ask for the levels that lab marks need")

    reporting = commands.add_parser("report", help="put the scan and a filled-in AI review in one report")
    add_project_options(reporting)
    reporting.add_argument("--review", type=Path, help="the filled-in file from 'checklist'")
    reporting.add_argument("--format", choices=("json", "markdown"), default="markdown")
    reporting.add_argument("--all", action="store_true", help="list every place, not just the first few")
    reporting.add_argument("--lab-marks", action="store_true", help="also estimate the marks a lab would lose")
    add_fail_on(reporting)
    reporting.add_argument("--lab", default="", help="with --lab-marks: a kind of lab with no past review yet")

    tracing = commands.add_parser("trace", help="link each requirement in the brief to its evidence")
    add_project_options(tracing)
    tracing.add_argument("--brief", type=Path, help="the lab brief (.md, .txt or .docx): writes the list to fill in")
    tracing.add_argument("--answers", type=Path, help="the filled-in list: checks it and writes the report")

    training = commands.add_parser("train", help="compare a real review with the lab marks you had saved")
    training.add_argument("review", type=Path, help="the real review, as a text file")
    training.add_argument("--grade", type=Path, required=True, help="a report saved with --lab-marks --format json")
    training.add_argument("--output", type=Path, help="write the report to this file instead of the screen")

    asking_first = commands.add_parser("allowed", help="say whether an AI may read this project")
    asking_first.add_argument("project", type=Path, help="the project folder")

    explaining = commands.add_parser("explain", help="show one rule, or list them all")
    explaining.add_argument("rule", nargs="?", help="for example REL-01")
    return parser


def add_project_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("project", type=Path, help="the project folder; it is only read, never changed")
    command.add_argument("--output", type=Path, help="write to this file instead of the screen")
    command.add_argument("--settings", type=Path, help="settings file (default: .data-hygiene.toml in the project)")
    command.add_argument("--supplied", action="append", default=[], metavar="PATH",
                         help="a file or folder handed out with the lab, so not checked as your work")  # fmt: skip


def add_fail_on(command: argparse.ArgumentParser) -> None:
    command.add_argument("--fail-on", choices=FAIL_ON,
                         help="for automatic checks: exit with 1 when a finding is this serious, or more")  # fmt: skip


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
        can_write(target)
    settings = load_settings(options.settings, root)
    if settings.no_ai:
        keep_from_ai(options, settings.no_ai)
    settings.supplied = (*settings.supplied, *named_places(options.supplied, "supplied"))
    return settings


def can_write(target: Path | None) -> None:
    """Find out before a long scan, not after it."""
    if target and target.is_dir():
        raise SettingsError(f"{target} is a folder. Give the name of a file to write")
    if target and not target.parent.is_dir():
        raise SettingsError(f"{target} can't be written, because the folder {target.parent} doesn't exist")
    changed = target if target and target.exists() else target and target.parent
    if changed and not os.access(changed, os.W_OK):
        raise SettingsError(f"{target} can't be written, because you aren't allowed to change {changed}")


def keep_from_ai(options: argparse.Namespace, why: str) -> None:
    """Refuse what would hand the project's code to an AI service, when its settings turn the AI review off."""
    off = f"The AI review is off for this project, because {why}"
    if options.command in ("checklist", "trace") or getattr(options, "review", None):
        raise SettingsError(f"{off}. Only 'scan' and a 'report' without --review can be used")
    if os.environ.get("CLAUDECODE") and not options.output:
        raise SettingsError(
            f"{off}. Claude Code started this command, so it would see the lines of code in the report. Add"
            " --output FILE, and leave that file for a person to open"
        )


def open_project(options: argparse.Namespace, settings: Settings) -> Project:
    return Project(options.project, excluded=settings.exclude, supplied=(*SUPPLIED_FOLDERS, *settings.supplied))


def summary(result: Result) -> str:
    waiting = f", and {plural(len(result.to_confirm), 'dismissed finding')} for a person to confirm"
    return f"{len(result.findings)} findings ({result.summary}){waiting if result.to_confirm else ''}"


def allowed(project: Path) -> str:
    """Whether an AI may read this project. Claude asks this before it opens a file."""
    if not project.is_dir():
        raise SettingsError(f"{project} isn't a folder")
    if why := why_no_ai(project):
        return (
            f"No. {why}, so no AI may see this project's code. Don't open, list or search its files. Run only:"
            " scan PROJECT --format markdown --output FILE, and leave that file unopened."
        )
    return "Yes. Nothing in this project turns the AI review off."


def why_failing(result: Result, level: str | None) -> str:
    """The reasons to stop an automatic check, or nothing. What couldn't be checked doesn't pass either."""
    if not level:
        return ""
    serious = RISKS[: RISKS.index(level) + 1]
    broken = sum(why.startswith(CHECK_FAILED) for why in result.not_checked.values())
    reasons = [f"{plural(result.count(risk), f'{risk} finding')}" for risk in serious if result.count(risk)]
    if waiting := sum(item.finding.effective_risk in serious for item in result.to_confirm):
        reasons.append(f"{plural(waiting, 'dismissed finding')} that a person still has to confirm")
    if broken:
        reasons.append(f"{plural(broken, 'rule')} whose check broke")
    if unknown := [without_password(path) for path in result.left_out.unknown]:
        reasons.append(f"{plural(len(unknown), 'file')} that couldn't be read ({some(unknown)})")
    if result.git_failed:
        reasons.append(f"git couldn't be read ({'; '.join(result.git_problems)})")
    if not result.files_judged:
        reasons.append("no files were checked")
    return ", ".join(reasons)


def run_scan(options: argparse.Namespace) -> Outcome:
    settings = settings_for(options)
    baseline = load_baseline(options.baseline) if options.baseline else None
    result = scan(options.project, settings, baseline, rules_in(options.only) if options.only else None)
    if options.save_baseline:
        count = save_baseline(options.save_baseline, result)
        risks = risks_in([*result.findings, *result.known])
        print(f"Saved {count} findings to {options.save_baseline}: {risks or 'none'}", file=sys.stderr)
    text = FORMATS[options.format](result, show_all=options.all)
    return Outcome(text, summary(result), why_failing(result, options.fail_on))


def run_checklist(options: argparse.Namespace) -> Outcome:
    settings = settings_for(options)
    result, branches = scan(options.project, settings), open_project(options, settings).branch_facts()
    left_out = left_out_lines(result.left_out, show_all=True)
    text = blank_review(result, left_out, branches, lab_marks=options.lab_marks)
    to_judge = len(result.findings) + len(result.trial)
    return Outcome(text, f"questions to answer, and {to_judge} scan findings to confirm")


def run_report(options: argparse.Namespace) -> Outcome:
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
        text = json_text(content)
    else:
        text = as_markdown(result, show_all=options.all)
        text += marks_markdown(result, categories, options.lab) if options.lab_marks else ""
    return Outcome(text, summary(result), why_failing(result, options.fail_on))


def run_trace(options: argparse.Namespace) -> Outcome:
    project = open_project(options, settings_for(options))
    if options.answers:
        items, rejected = load_trace(options.answers, project)
        not_found = files_not_found(options.answers, project)
        text = trace_markdown(without_password(project.root.name), items, rejected, not_found, project.left_out)
        return Outcome(text, f"{len(items)} requirements")
    if not options.brief:
        raise SettingsError("Give --brief to make the list, or --answers to check a filled-in one")
    return Outcome(blank_trace(read_brief(options.brief), project), "requirements to fill in")


def run_train(options: argparse.Namespace) -> Outcome:
    can_write(options.output)
    saved = read_json(options.grade, "'report --lab-marks --format json'")
    try:
        marks = saved_marks(saved)
    except ValueError as error:
        raise SettingsError(f"{options.grade} can't be compared: {error}") from error
    outcome = compare(read_review(read_text(options.review)), marks)
    return Outcome(train_markdown(options.review, outcome), f"{len(outcome['missed'])} remarks missed")


COMMANDS = {
    "scan": run_scan, "checklist": run_checklist, "report": run_report, "trace": run_trace, "train": run_train,
}  # fmt: skip


def main(arguments: list[str] | None = None) -> int:
    """Return 0 when the command ran, 1 when it ran and --fail-on fails what it found, and 2 when it couldn't run."""
    options = build_parser().parse_args(arguments)
    try:
        if options.command == "explain":
            print(explain(options.rule))
            return 0
        if options.command == "allowed":
            print(one_line(redact(allowed(options.project))))
            return 0
        outcome = COMMANDS[options.command](options)
        # A file made by hand can hold half of a letter, which can't be written.
        outcome = outcome._replace(text=outcome.text.encode("utf-8", "replace").decode("utf-8"))
        if options.output:
            options.output.write_text(outcome.text, encoding="utf-8")
            print(f"Written to {options.output}: {outcome.short}")
        else:
            print(outcome.text)
    except InputError as error:
        return stop(str(error))
    except OSError as error:
        return stop(f"{error.filename or 'a file'}: {error.strerror or type(error).__name__}")
    except KeyboardInterrupt:
        return stop("stopped before it finished")
    except Exception as error:  # the checker's own fault, told without quoting the project
        calls = traceback.extract_tb(error.__traceback__)[-3:]
        place = " > ".join(f"{Path(call.filename).name}:{call.lineno}" for call in calls)
        return stop(f"the checker itself broke ({type(error).__name__} at {place}). This isn't a fault in your project")
    if outcome.failing:
        sys.stdout.flush()  # so the reason comes last in a log that holds both
        print(f"hygiene: failed by --fail-on {options.fail_on}: {outcome.failing}", file=sys.stderr)
        return 1
    return 0


def stop(why: str) -> int:
    print(f"hygiene: {one_line(redact(why))}", file=sys.stderr)
    return 2
