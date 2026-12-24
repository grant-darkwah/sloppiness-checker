"""Turn a scan result into a terminal, Markdown or JSON report."""

import json
from collections import Counter, defaultdict
from collections.abc import Iterator

from . import __version__
from .model import CONFIDENCES, PACKS, RISKS, Finding, rules
from .redact import redact
from .scanner import Result

PLACES_SHOWN = 5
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


def safe_code(text: str) -> str:
    """Show text from the project as plain code, so it can't change the report's layout."""
    return "`" + text.replace("`", "'").replace("|", "/").strip() + "`"


def also(finding: Finding) -> str:
    """Name a few of the other files that share a problem."""
    if not finding.also:
        return ""
    more = f" and {len(finding.also) - 3} more" if len(finding.also) > 3 else ""
    return f" Also in: {', '.join(finding.also[:3])}{more}."


def limits(result: Result) -> list[str]:
    """What the scan didn't cover, so silence is never read as a pass."""
    reasons = Counter(result.not_checked.values())
    lines = []
    for reason, count in reasons.most_common():
        rule_word = "rule" if count == 1 else "rules"
        if reason == "needs the AI review":
            lines.append(
                f"{count} {rule_word} that a script can't judge, such as whether the totals add up or a decision has a"
                " good reason. The AI review covers them: ask Claude to grade the project"
            )
        elif reason == "not built yet":
            titles = [rules()[rule].title for rule, why in result.not_checked.items() if why == reason]
            lines.append(f"{count} {rule_word} not built yet: {'; '.join(titles)}")
        else:
            lines.append(f"{count} {rule_word}: {reason}")
    if result.not_chosen:
        lines.append(f"{result.not_chosen} rules: in categories you didn't choose")
    if unused := sorted(set(PACKS.values()) - result.packs):
        lines.append(f"The rules for {' and '.join(unused)} weren't used, because the project has none")
    if result.unread:
        shown = ", ".join(result.unread[:3])
        lines.append(f"{len(result.unread)} files couldn't be read or were too large: {shown}")
    lines += [f"Git history or file list incomplete: {redact(problem)}" for problem in result.git_problems]
    return lines


def as_markdown(result: Result, *, show_all: bool = False) -> str:
    out = [
        f"# Data hygiene report: {result.root.name}",
        "",
        f"**{len(result.findings)} findings:** {result.summary}. {result.files_read} files read.",
        "",
        "These are likely problems, not verdicts. Check each one before changing anything.",
    ]
    for risk in RISKS:
        groups = list(grouped(result.findings, risk))
        if not groups:
            continue
        out += ["", f"## {HEADINGS[risk]}"]
        for rule_id, items in groups:
            rule = rules()[rule_id]
            out += ["", f"### {rule_id}: {rule.title}", "", f"*{rule.category}*", ""]
            shown = items if show_all else items[:PLACES_SHOWN]
            for item in shown:
                evidence = f" {safe_code(item.evidence)}" if item.evidence else ""
                out.append(f"- {safe_code(item.location)} ({item.confidence}): {item.message}.{evidence}{also(item)}")
            if len(items) > len(shown):
                out.append(f"- and {len(items) - len(shown)} more places (use `--all` to list them)")
            out += ["", f"**Why it matters:** {rule.why}", "", f"**Fix:** {rule.fix}"]
    if result.accepted:
        out += ["", "## Accepted exceptions", ""]
        out += [f"- {f.rule_id} {safe_code(f.location)}: {exemption.reason}" for f, exemption in result.accepted]
    if result.known:
        out += ["", f"{len(result.known)} older findings are hidden because they're in the baseline."]
    out += ["", "## Not checked by this scan", ""]
    out += [f"- {line}" for line in limits(result)]
    return "\n".join(out) + "\n"


def as_terminal(result: Result, *, show_all: bool = False) -> str:
    out = [f"{result.root.name}: {len(result.findings)} findings ({result.summary})", ""]
    for risk in RISKS:
        groups = list(grouped(result.findings, risk))
        if groups:
            out += [HEADINGS[risk].upper(), ""]
        for rule_id, items in groups:
            rule = rules()[rule_id]
            out.append(f"  {rule_id}  {rule.title}")
            shown = items if show_all else items[:PLACES_SHOWN]
            out += [f"    - {item.location} ({item.confidence}): {item.message}{also(item)}" for item in shown]
            if len(items) > len(shown):
                out.append(f"    - and {len(items) - len(shown)} more places (use --all)")
            out += [f"    Why: {rule.why}", f"    Fix: {rule.fix}", ""]
    if result.accepted:
        out.append("ACCEPTED EXCEPTIONS")
        out += [f"  {f.rule_id} {f.location}: {exemption.reason}" for f, exemption in result.accepted] + [""]
    if result.known:
        out += [f"{len(result.known)} older findings are hidden because they're in the baseline.", ""]
    out.append("NOT CHECKED BY THIS SCAN")
    out += [f"  {line}" for line in limits(result)]
    return "\n".join(out) + "\n"


def entry_for(f: Finding) -> dict:
    return {
        "rule": f.rule_id, "category": rules()[f.rule_id].category, "risk": f.effective_risk,
        "confidence": f.confidence, "path": f.path, "line": f.line, "message": f.message,
        "evidence": f.evidence, "also": list(f.also), "fingerprint": f.fingerprint,
    }  # fmt: skip


def as_json(result: Result, **_: bool) -> str:
    content = {
        "tool_version": __version__,
        "project": result.root.name,
        "counts": {risk: result.count(risk) for risk in RISKS},
        "findings": [entry_for(f) for f in result.findings],
        "accepted": [{"rule": f.rule_id, "path": f.path, "reason": e.reason} for f, e in result.accepted],
        "in_baseline": len(result.known),
        "not_checked": result.not_checked,
        "unread_files": result.unread,
        "git_problems": result.git_problems,
    }
    return json.dumps(content, indent=2, ensure_ascii=False) + "\n"


FORMATS = {"terminal": as_terminal, "markdown": as_markdown, "json": as_json}
