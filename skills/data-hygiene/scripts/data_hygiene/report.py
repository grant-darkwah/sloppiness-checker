"""Turn a scan result into a terminal, Markdown or JSON report."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from . import __version__
from .model import CONFIDENCES, PACKS, RISKS, Finding, rules
from .project import LeftOut
from .redact import redact
from .scanner import Dismissal, Result, by_risk
from .wording import ended, json_text, one_line, plural, prose, safe_code, some, without_password

PLACES_SHOWN = 5
FILES_SHOWN = 10
TOOL_FOLDERS = {
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".ipynb_checkpoints", ".venv", "venv", "node_modules",
}  # fmt: skip
HEADINGS = {
    "critical": "Critical: fix before anything else",
    "high": "High: fix before you submit",
    "medium": "Medium: fix if you can",
    "low": "Low: tidy up",
}


def grouped(findings: list[Finding], risk: str) -> Iterator[tuple[str, list[Finding]]]:
    """Findings of one risk level by rule, surest and most common first."""
    groups = defaultdict(list)
    for finding in findings:
        if finding.effective_risk == risk:
            groups[finding.rule_id].append(finding)
    yield from sorted(
        groups.items(), key=lambda item: (CONFIDENCES.index(item[1][0].confidence), -len(item[1]), item[0])
    )


def risks_in(findings: list[Finding]) -> str:
    return ", ".join(f"{count} {risk}" for risk, count in by_risk(findings).items() if count)


def also(finding: Finding, name: Callable[[str], str] = one_line, *, show_all: bool = False) -> str:
    """Name the other files that share a problem, or a few of them."""
    if not finding.also:
        return ""
    shown = finding.also if show_all else finding.also[:3]
    more = f" and {len(finding.also) - len(shown)} more" if len(finding.also) > len(shown) else ""
    return f" Also in: {', '.join(name(without_password(path)) for path in shown)}{more}."


def title(result: Result) -> str:
    return one_line(without_password(result.root.name))


def unusual(ignored: list[str]) -> list[str]:
    """What git ignores, without the folders that tools fill by themselves."""
    return [path for path in ignored if Path(path).name not in TOOL_FOLDERS]


def pieces_of_sql(count: int) -> str:
    return f"{'1 piece' if count == 1 else f'{count} pieces'} of SQL that couldn't be parsed"


def left_out_lines(left_out: LeftOut, *, show_all: bool = False, name: Callable[[str], str] = one_line) -> list[str]:
    """Every file that wasn't checked in full, and why."""

    def some(items: Iterable[str]) -> str:
        items = sorted(items)
        shown = items if show_all else items[:FILES_SHOWN]
        more = f", and {len(items) - len(shown)} more (use --all to list them)" if len(items) > len(shown) else ""
        return ", ".join(shown) + more

    def shown_name(path: str) -> str:
        return name(without_password(path))

    lines = []
    for places, meaning in (
        (left_out.excluded, "left out by the exclude setting"),
        (left_out.supplied, "treated as supplied, so not judged as the author's work"),
    ):
        for place, files in places.items():
            listed = f"{plural(len(files), 'file')}: {some(map(shown_name, files))}"
            lines.append(f"{shown_name(place)} is {meaning}. {listed if files else 'It matches no file here'}")
    if left_out.unread:
        files = some(f"{shown_name(path)} ({why})" for path, why in left_out.unread.items())
        lines.append(f"{plural(len(left_out.unread), 'file')} couldn't be read: {files}")
    if left_out.folders:
        lines.append(f"Folders skipped because tools usually make them: {some(map(shown_name, left_out.folders))}")
    if left_out.ignored:
        others = unusual(left_out.ignored)
        count = len(left_out.ignored) - len(others)
        parts = [some(map(shown_name, others))] * bool(others)
        parts += [f"{plural(count, 'tool folder')} such as __pycache__ or .venv"] * bool(count)
        lines.append(f"Not checked, because git ignores them: {', and '.join(parts)}")
    if left_out.unparsed:
        places = some(map(shown_name, left_out.unparsed))
        what = f"{pieces_of_sql(len(left_out.unparsed))}, so some rules skipped"
        lines.append(f"{what} {'it' if len(left_out.unparsed) == 1 else 'them'}: {places}")
    if left_out.not_opened:
        kinds = Counter(Path(path).suffix.lower() or Path(path).name for path in left_out.not_opened)
        listed = ", ".join(f"{count} {shown_name(kind)}" for kind, count in kinds.most_common())
        count = plural(len(left_out.not_opened), "file")
        lines.append(f"{count} that the scanner didn't open, because none of its checks reads that kind: {listed}")
    if left_out.history:
        kinds = f"{', '.join(left_out.history[:-1])} and {left_out.history[-1]}"
        lines.append(f"Old passwords weren't searched for in the git history of {kinds}")
    return lines


def limits(result: Result, *, show_all: bool = False, name: Callable[[str], str] = one_line) -> list[str]:
    """What the scan didn't cover, so silence is never read as a pass."""
    lines = left_out_lines(result.left_out, show_all=show_all, name=name)
    for reason, count in Counter(result.not_checked.values()).most_common():
        if reason == "needs the AI review":
            covers = (
                "The AI review covers them: ask Claude for a full review"
                if not result.no_ai
                else "The AI review would cover them, but it's off"
            )
            lines.append(
                f"{plural(count, 'rule')} that a script can't judge, such as whether the totals add up or a decision"
                f" has a good reason. {covers}"
            )
        elif reason == "not built yet":
            titles = [rules()[rule].title for rule, why in result.not_checked.items() if why == reason]
            lines.append(f"{plural(count, 'rule')} not built yet: {'; '.join(titles)}")
        else:
            lines.append(f"{plural(count, 'rule')}: {prose(reason) if name is safe_code else one_line(reason)}")
    for item in result.unused:
        line = f"The exception for {item.rule} in {name(without_password(item.path))} matches no finding"
        person = one_line(redact(item.confirmed_by))
        lines.append(f"{line}, so the confirmation by {name(person)} no longer counts" if person else line)
    if result.not_chosen:
        lines.append(f"{plural(result.not_chosen, 'rule')}: in categories you didn't choose")
    if unused := sorted(set(PACKS.values()) - result.packs):
        listed = " and ".join([", ".join(unused[:-1]), unused[-1]] if len(unused) > 1 else unused)
        lines.append(f"The rules for {listed} weren't used, because the project has none")
    if result.main_branch.unknown:
        lines.append(f"Whether this work is on the main branch: {result.main_branch.unknown}")
    lines += [f"Git history or file list incomplete: {redact(problem)}" for problem in result.git_problems]
    return lines


def not_counted(result: Result) -> list[str]:
    """What the number of findings leaves out, for the top of a report."""
    lines, left_out = [], result.left_out
    if not result.files_judged:
        lines.append("Any problems in the author's own work, because no files were read that count as theirs")
    if result.no_ai:
        lines.append(f"Anything that needs an AI review, because {without_password(result.no_ai)}")
    confirmed = [item for item in result.dismissed if item.finding.is_grave and item.confirmed_by]
    waiting = len(result.to_confirm)
    settled = len(result.dismissed) - waiting - len(confirmed)
    if waiting:
        still = "still needs a person to confirm it" if waiting == 1 else "still need a person to confirm them"
        lines.append(f"{plural(waiting, 'serious finding')} dismissed, which {still}")
    if settled:
        lines.append(f"{plural(settled, 'finding')} dismissed with a reason, listed below")
    if confirmed:
        people = some(sorted({item.confirmed_by for item in confirmed}))
        lines.append(f"{plural(len(confirmed), 'serious finding')} that {people} confirmed as harmless, listed below")
    if result.trial:
        lines.append(f"{plural(len(result.trial), 'finding')} from new checks on trial, listed below")
    if result.known:
        lines.append(f"{plural(len(result.known), 'older finding')} hidden by the baseline: {risks_in(result.known)}")
    for count, what in (
        (len(left_out.excluded_files), "left out by the exclude setting"),
        (len(left_out.supplied_files), "treated as supplied, so not judged"),
        (len(left_out.unread), "that couldn't be read"),
    ):
        if count:
            lines.append(f"{plural(count, 'file')} {what}")
    if left_out.folders:
        lines.append(f"{plural(len(left_out.folders), 'folder')} skipped because of the name, such as build")
    if ignored := len(unusual(left_out.ignored)):
        lines.append(f"{plural(ignored, 'path')} that git ignores, listed at the end")
    if left_out.unparsed:
        lines.append(f"{pieces_of_sql(len(left_out.unparsed))}, listed at the end")
    if result.git_problems:
        lines.append(f"Part of the git history or file list: {'; '.join(map(redact, result.git_problems))}")
    if result.rejected:
        lines.append(f"{plural(len(result.rejected), 'review answer')} that didn't hold up, listed below")
    return lines


def missing_from_main(result: Result, name: Callable[[str], str] = one_line) -> str:
    """Work that somebody who downloads the project wouldn't get, or nothing when none is known."""
    found = result.main_branch
    if not found.missing:
        return ""
    here, main = (name(without_password(branch)) for branch in (found.here, found.main))
    where = f"on {here}" if found.here else "here"
    are = "isn't" if found.missing == 1 else "aren't"
    return (
        f"{plural(found.missing, 'commit')} {where} {are} on {main}, the main branch, as far as this copy knows."
        " Somebody who downloads the project may not get this work"
    )


def main_branch_in_words(result: Result) -> str:
    """For a program or a reviewer: empty means that everything committed is on the main branch."""
    unknown = result.main_branch.unknown
    return f"Couldn't tell: {unknown}" if unknown else missing_from_main(result)


def dismissal_line(item: Dismissal, name: Callable[[str], str] = one_line) -> str:
    """One dismissed finding, with everything somebody needs to check the decision."""
    f = item.finding
    message = prose(f.message) if name is safe_code else f.message
    line = (
        f"{f.rule_id} {name(without_password(f.location))} ({f.effective_risk}, {f.confidence}): {ended(message)}"
        f"{also(f, name, show_all=True)} Dismissed by {item.by}: {name(item.reason)}"
    )
    if item.confirmed_by:
        line += f". Confirmed by {name(item.confirmed_by)}"
    return f"{line}. Id: {f.id}" if item.needs_a_person else line


TO_CONFIRM = (
    "Critical findings and possible passwords that a settings file or an AI review dismissed. Open each one. If it's"
    " real, fix it. If it's a false alarm, add an exception with its id and confirmed_by to the settings file."
)


ON_TRIAL = "New checks on trial"
TRIAL_MEANS = (
    "These checks are new and may be wrong more often than the others. Look at what they found, but it isn't in the"
    " count, the marks or a baseline. One counts once the AI review confirms it."
)
REPEATED = "Counted once, because the scanner has the same rule on the same line"


def as_markdown(result: Result, *, show_all: bool = False) -> str:
    checked_by = " by the scan and the AI review" if result.reviewed else ""
    out = [
        f"# Data hygiene report: {prose(title(result))}",
        "",
        f"**{plural(len(result.findings), 'finding')}{checked_by}:** {result.summary}."
        f" {plural(result.files_read, 'file')} read.",
    ]
    if missing := missing_from_main(result, safe_code):
        out += ["", f"**Before you hand it in:** {missing}."]
    if hidden := not_counted(result):
        out += ["", "**Not in that count:**", "", *(f"- {line}" for line in hidden)]
    out += ["", "These are likely problems, not verdicts. Check each one before changing anything."]
    if result.to_confirm:
        out += ["", "## Needs a person to confirm", "", TO_CONFIRM, ""]
        out += [f"- {dismissal_line(item, safe_code)}" for item in result.to_confirm]
    for risk in RISKS:
        groups = list(grouped(result.findings, risk))
        if not groups:
            continue
        out += ["", f"## {HEADINGS[risk]}"]
        for rule_id, items in groups:
            out += rule_in_markdown(rule_id, items, risk, show_all=show_all)
    if result.trial:
        out += ["", f"## {ON_TRIAL}", "", TRIAL_MEANS]
        for risk in RISKS:
            for rule_id, items in grouped(result.trial, risk):
                out += rule_in_markdown(rule_id, items, risk, show_all=show_all, note=f", {risk} risk")
    if settled := [item for item in result.dismissed if not item.needs_a_person]:
        out += ["", "## Dismissed findings", "", *(f"- {dismissal_line(item, safe_code)}" for item in settled)]
    if result.rejected:
        out += ["", "## Review answers that didn't hold up", "", *(f"- {prose(why)}" for why in result.rejected)]
    if result.repeated:
        out += ["", f"## {REPEATED}", ""]
        out += [f"- {f.rule_id} {safe_code(without_password(f.location))}: {prose(f.message)}" for f in result.repeated]
    out += ["", "## Not checked", ""]
    out += [f"- {line}" for line in limits(result, show_all=show_all, name=safe_code)]
    return "\n".join(out) + "\n"


def rule_in_markdown(rule_id: str, items: list[Finding], risk: str, *, show_all: bool, note: str = "") -> list[str]:
    """One rule, the places that break it, why it matters and how to fix it."""
    rule = rules()[rule_id]
    out = ["", f"### {rule_id}: {rule.title}", "", f"*{rule.category}{note}*", ""]
    shown = places_shown(items, risk, show_all=show_all)
    for item in shown:
        evidence = f" {safe_code(item.evidence)}" if item.evidence else ""
        place = safe_code(without_password(item.location))
        out.append(f"- {place} ({item.confidence}): {ended(prose(item.message))}{evidence}{also(item, safe_code)}")
    if len(items) > len(shown):
        out.append(f"- and {len(items) - len(shown)} more places (use `--all` to list them)")
    return [*out, "", f"**Why it matters:** {rule.why}", "", f"**Fix:** {rule.fix}"]


def rule_in_terminal(rule_id: str, items: list[Finding], risk: str, *, show_all: bool, note: str = "") -> list[str]:
    rule = rules()[rule_id]
    out = [f"  {rule_id}  {rule.title}{note}"]
    shown = places_shown(items, risk, show_all=show_all)
    for f in shown:
        out.append(f"    - {one_line(without_password(f.location))} ({f.confidence}): {ended(f.message)}{also(f)}")
    if len(items) > len(shown):
        out.append(f"    - and {len(items) - len(shown)} more places (use --all)")
    return [*out, f"    Why: {rule.why}", f"    Fix: {rule.fix}", ""]


def places_shown(items: list[Finding], risk: str, *, show_all: bool) -> list[Finding]:
    """The first few places, but every critical one."""
    return items if show_all or risk == "critical" else items[:PLACES_SHOWN]


def as_terminal(result: Result, *, show_all: bool = False) -> str:
    out = [f"{title(result)}: {plural(len(result.findings), 'finding')} ({result.summary})"]
    out += [f"  Before you hand it in: {missing}"] if (missing := missing_from_main(result)) else []
    out += [f"  Not counted: {line}" for line in not_counted(result)] + [""]
    if result.to_confirm:
        out += ["NEEDS A PERSON TO CONFIRM", f"  {TO_CONFIRM}"]
        out += [f"  - {dismissal_line(item)}" for item in result.to_confirm] + [""]
    for risk in RISKS:
        groups = list(grouped(result.findings, risk))
        if groups:
            out += [HEADINGS[risk].upper(), ""]
        for rule_id, items in groups:
            out += rule_in_terminal(rule_id, items, risk, show_all=show_all)
    if result.trial:
        out += [ON_TRIAL.upper(), f"  {TRIAL_MEANS}", ""]
        for risk in RISKS:
            for rule_id, items in grouped(result.trial, risk):
                out += rule_in_terminal(rule_id, items, risk, show_all=show_all, note=f" ({risk} risk)")
    if settled := [item for item in result.dismissed if not item.needs_a_person]:
        out += ["DISMISSED FINDINGS", *(f"  - {dismissal_line(item)}" for item in settled), ""]
    if result.rejected:
        out += ["REVIEW ANSWERS THAT DIDN'T HOLD UP", *(f"  - {one_line(why)}" for why in result.rejected), ""]
    if result.repeated:
        out += [REPEATED.upper()]
        out += [f"  - {f.rule_id} {one_line(without_password(f.location))}: {f.message}" for f in result.repeated]
        out.append("")
    out.append("NOT CHECKED BY THIS SCAN")
    out += [f"  {line}" for line in limits(result, show_all=show_all)]
    return "\n".join(out) + "\n"


def entry_for(f: Finding) -> dict:
    return {
        "rule": f.rule_id, "category": rules()[f.rule_id].category, "risk": f.effective_risk,
        "confidence": f.confidence, "path": without_password(f.path), "line": f.line, "message": f.message,
        "evidence": f.evidence, "also": [without_password(path) for path in f.also], "fingerprint": f.fingerprint,
        "id": f.id,
    }  # fmt: skip


def dismissed_entry(item: Dismissal) -> dict:
    return {
        **entry_for(item.finding), "reason": item.reason, "dismissed_by": item.by, "confirmed_by": item.confirmed_by,
        "needs_a_person": item.needs_a_person,
    }  # fmt: skip


def json_content(result: Result) -> dict:
    left_out = result.left_out

    def names(paths: Iterable[str]) -> list[str]:
        return [without_password(path) for path in sorted(paths)]

    return {
        "tool_version": __version__,
        "project": title(result),
        "reviewed": result.reviewed,
        "files_read": result.files_read,
        "files_judged": result.files_judged,
        "counts": {risk: result.count(risk) for risk in RISKS},
        "findings": [entry_for(f) for f in result.findings],
        "trial": [entry_for(f) for f in result.trial],
        "dismissed": [dismissed_entry(item) for item in result.dismissed],
        "in_baseline": len(result.known),
        "in_baseline_by_risk": by_risk(result.known),
        "not_checked": result.not_checked,
        "review_answers_dropped": result.rejected,
        "review_repeats": [entry_for(f) for f in result.repeated],
        "unused_exceptions": [{"rule": item.rule, "path": without_password(item.path)} for item in result.unused],
        "left_out": {
            "excluded": {without_password(place): names(files) for place, files in left_out.excluded.items()},
            "supplied": {without_password(place): names(files) for place, files in left_out.supplied.items()},
            "unread": {without_password(path): why for path, why in left_out.unread.items()},
            "skipped_folders": names(left_out.folders),
            "ignored_by_git": names(left_out.ignored),
            "not_opened": names(left_out.not_opened),
            "sql_not_parsed": names(left_out.unparsed),
            "history_not_searched": left_out.history,
        },
        "not_on_main_branch": main_branch_in_words(result),
        "git_problems": result.git_problems,
        "ai_review_off_because": without_password(result.no_ai),
    }


def as_json(result: Result, **_: bool) -> str:
    return json_text(json_content(result))


FORMATS = {"terminal": as_terminal, "markdown": as_markdown, "json": as_json}
