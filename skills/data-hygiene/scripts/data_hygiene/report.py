"""Turn a scan result into a terminal, Markdown or JSON report."""

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from . import __version__
from .model import CONFIDENCES, PACKS, RISKS, Finding, rules
from .project import LeftOut
from .redact import redact
from .scanner import Dismissal, Result, by_risk

PLACES_SHOWN = 5
FILES_SHOWN = 10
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


def one_line(text: str) -> str:
    """Keep text from the project on one line and without control characters, so it can't change the report."""
    return " ".join("".join(letter if letter.isprintable() else " " for letter in text).split())


def safe_code(text: str) -> str:
    """Show text from the project as plain code, so it can't change the report's layout."""
    return "`" + one_line(text).replace("`", "'").replace("|", "/") + "`"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def risks_in(findings: list[Finding]) -> str:
    return ", ".join(f"{count} {risk}" for risk, count in by_risk(findings).items() if count)


def also(finding: Finding) -> str:
    """Name a few of the other files that share a problem."""
    if not finding.also:
        return ""
    more = f" and {len(finding.also) - 3} more" if len(finding.also) > 3 else ""
    return f" Also in: {', '.join(finding.also[:3])}{more}."


def left_out_lines(left_out: LeftOut, *, show_all: bool = False, name: Callable[[str], str] = one_line) -> list[str]:
    """Every file that wasn't checked in full, and why."""

    def some(items: Iterable[str]) -> str:
        items = sorted(items)
        shown = items if show_all else items[:FILES_SHOWN]
        more = f", and {len(items) - len(shown)} more (use --all to list them)" if len(items) > len(shown) else ""
        return ", ".join(shown) + more

    lines = []
    for places, meaning in (
        (left_out.excluded, "left out by the exclude setting"),
        (left_out.supplied, "treated as supplied, so not judged as the author's work"),
    ):
        for place, files in places.items():
            count = f"{plural(len(files), 'file')}: {some(map(name, files))}" if files else "no file has this name"
            lines.append(f"{name(place)} is {meaning}. {count[0].upper()}{count[1:]}")
    if left_out.unread:
        files = some(f"{name(path)} ({why})" for path, why in left_out.unread.items())
        lines.append(f"{plural(len(left_out.unread), 'file')} couldn't be read: {files}")
    if left_out.folders:
        lines.append(f"Folders skipped because tools usually make them: {some(map(name, left_out.folders))}")
    if left_out.not_opened:
        kinds = Counter(Path(path).suffix.lower() or Path(path).name for path in left_out.not_opened)
        listed = ", ".join(f"{count} {name(kind)}" for kind, count in kinds.most_common())
        count = plural(len(left_out.not_opened), "file")
        lines.append(f"{count} not opened, because no check reads that kind: {listed}")
    return lines


def limits(result: Result, *, show_all: bool = False, name: Callable[[str], str] = one_line) -> list[str]:
    """What the scan didn't cover, so silence is never read as a pass."""
    lines = left_out_lines(result.left_out, show_all=show_all, name=name)
    for reason, count in Counter(result.not_checked.values()).most_common():
        if reason == "needs the AI review":
            lines.append(
                f"{plural(count, 'rule')} that a script can't judge, such as whether the totals add up or a decision"
                " has a good reason. The AI review covers them: ask Claude for a full review"
            )
        elif reason == "not built yet":
            titles = [rules()[rule].title for rule, why in result.not_checked.items() if why == reason]
            lines.append(f"{plural(count, 'rule')} not built yet: {'; '.join(titles)}")
        else:
            lines.append(f"{plural(count, 'rule')}: {one_line(reason)}")
    if result.not_chosen:
        lines.append(f"{plural(result.not_chosen, 'rule')}: in categories you didn't choose")
    if unused := sorted(set(PACKS.values()) - result.packs):
        lines.append(f"The rules for {' and '.join(unused)} weren't used, because the project has none")
    lines += [f"Git history or file list incomplete: {redact(problem)}" for problem in result.git_problems]
    return lines


def not_counted(result: Result) -> list[str]:
    """What the number of findings leaves out, for the top of a report."""
    lines = []
    if not result.files_read:
        lines.append("No files were read, so this report says nothing about the project")
    waiting, settled = len(result.to_confirm), len(result.dismissed) - len(result.to_confirm)
    if waiting:
        still = "still needs a person to confirm it" if waiting == 1 else "still need a person to confirm them"
        lines.append(f"{plural(waiting, 'dismissed critical finding')} {still}")
    if settled:
        lines.append(f"{plural(settled, 'finding')} dismissed with a reason, listed below")
    if result.known:
        lines.append(f"{plural(len(result.known), 'older finding')} hidden by the baseline: {risks_in(result.known)}")
    if excluded := sum(map(len, result.left_out.excluded.values())):
        lines.append(f"{plural(excluded, 'file')} left out by the exclude setting")
    if result.left_out.unread:
        lines.append(f"{plural(len(result.left_out.unread), 'file')} couldn't be read")
    return lines


def dismissal_line(item: Dismissal, name: Callable[[str], str] = one_line) -> str:
    """One dismissed finding, with everything somebody needs to check the decision."""
    f = item.finding
    line = (
        f"{f.rule_id} {name(f.location)} ({f.effective_risk}, {f.confidence}): {f.message}."
        f" Dismissed by {item.by}: {name(item.reason)}"
    )
    if item.confirmed_by:
        line += f". Confirmed by {name(item.confirmed_by)}"
    return f"{line}. Id: {f.fingerprint}" if item.needs_a_person else line


TO_CONFIRM = (
    "Critical findings that a settings file or an AI review dismissed. Open each one. If it's real, fix it. If it's a"
    " false alarm, add an exception with its id and confirmed_by to the settings file."
)


def as_markdown(result: Result, *, show_all: bool = False) -> str:
    checked_by = " by the scan and the AI review" if result.reviewed else ""
    out = [
        f"# Data hygiene report: {result.root.name}",
        "",
        f"**{plural(len(result.findings), 'finding')}{checked_by}:** {result.summary}."
        f" {plural(result.files_read, 'file')} read.",
    ]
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
            rule = rules()[rule_id]
            out += ["", f"### {rule_id}: {rule.title}", "", f"*{rule.category}*", ""]
            shown = places_shown(items, risk, show_all=show_all)
            for item in shown:
                evidence = f" {safe_code(item.evidence)}" if item.evidence else ""
                out.append(f"- {safe_code(item.location)} ({item.confidence}): {item.message}.{evidence}{also(item)}")
            if len(items) > len(shown):
                out.append(f"- and {len(items) - len(shown)} more places (use `--all` to list them)")
            out += ["", f"**Why it matters:** {rule.why}", "", f"**Fix:** {rule.fix}"]
    if settled := [item for item in result.dismissed if not item.needs_a_person]:
        out += ["", "## Dismissed findings", "", *(f"- {dismissal_line(item, safe_code)}" for item in settled)]
    if result.rejected:
        out += ["", "## Review answers that didn't hold up", "", *(f"- {one_line(why)}" for why in result.rejected)]
    out += ["", "## Not checked", ""]
    out += [f"- {line}" for line in limits(result, show_all=show_all, name=safe_code)]
    return "\n".join(out) + "\n"


def places_shown(items: list[Finding], risk: str, *, show_all: bool) -> list[Finding]:
    """The first few places, but every critical one."""
    return items if show_all or risk == "critical" else items[:PLACES_SHOWN]


def as_terminal(result: Result, *, show_all: bool = False) -> str:
    out = [f"{result.root.name}: {plural(len(result.findings), 'finding')} ({result.summary})"]
    out += [f"  Not counted: {line}" for line in not_counted(result)] + [""]
    if result.to_confirm:
        out += ["NEEDS A PERSON TO CONFIRM", f"  {TO_CONFIRM}"]
        out += [f"  - {dismissal_line(item)}" for item in result.to_confirm] + [""]
    for risk in RISKS:
        groups = list(grouped(result.findings, risk))
        if groups:
            out += [HEADINGS[risk].upper(), ""]
        for rule_id, items in groups:
            rule = rules()[rule_id]
            out.append(f"  {rule_id}  {rule.title}")
            shown = places_shown(items, risk, show_all=show_all)
            out += [f"    - {one_line(f.location)} ({f.confidence}): {f.message}{also(f)}" for f in shown]
            if len(items) > len(shown):
                out.append(f"    - and {len(items) - len(shown)} more places (use --all)")
            out += [f"    Why: {rule.why}", f"    Fix: {rule.fix}", ""]
    if settled := [item for item in result.dismissed if not item.needs_a_person]:
        out += ["DISMISSED FINDINGS", *(f"  - {dismissal_line(item)}" for item in settled), ""]
    out.append("NOT CHECKED BY THIS SCAN")
    out += [f"  {line}" for line in limits(result, show_all=show_all)]
    return "\n".join(out) + "\n"


def entry_for(f: Finding) -> dict:
    return {
        "rule": f.rule_id, "category": rules()[f.rule_id].category, "risk": f.effective_risk,
        "confidence": f.confidence, "path": f.path, "line": f.line, "message": f.message,
        "evidence": f.evidence, "also": list(f.also), "fingerprint": f.fingerprint,
    }  # fmt: skip


def dismissed_entry(item: Dismissal) -> dict:
    return {
        **entry_for(item.finding), "reason": item.reason, "dismissed_by": item.by, "confirmed_by": item.confirmed_by,
        "needs_a_person": item.needs_a_person,
    }  # fmt: skip


def json_content(result: Result) -> dict:
    return {
        "tool_version": __version__,
        "project": result.root.name,
        "reviewed": result.reviewed,
        "files_read": result.files_read,
        "counts": {risk: result.count(risk) for risk in RISKS},
        "findings": [entry_for(f) for f in result.findings],
        "dismissed": [dismissed_entry(item) for item in result.dismissed],
        "in_baseline": len(result.known),
        "in_baseline_by_risk": by_risk(result.known),
        "not_checked": result.not_checked,
        "review_answers_dropped": result.rejected,
        "left_out": {
            "excluded": result.left_out.excluded,
            "supplied": result.left_out.supplied,
            "unread": result.left_out.unread,
            "skipped_folders": sorted(result.left_out.folders),
            "not_opened": result.left_out.not_opened,
        },
        "git_problems": result.git_problems,
    }


def as_json(result: Result, **_: bool) -> str:
    return json.dumps(json_content(result), indent=2, ensure_ascii=False) + "\n"


FORMATS = {"terminal": as_terminal, "markdown": as_markdown, "json": as_json}
