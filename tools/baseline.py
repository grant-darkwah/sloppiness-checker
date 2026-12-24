#!/usr/bin/env python3
"""Scan the reviewed projects and show what changed since the saved scan.

Usage: python tools/baseline.py [--save]

inbox/baseline/projects.json names each project's folder and the commit that was reviewed. Each is scanned in a
temporary copy, all at the same time, so the projects themselves are never touched. --save keeps today's reports
to compare with later. The exit code is 1 when findings came or went, and 2 when there's nothing to compare with.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "inbox/baseline"
KNOWN = ROOT / "inbox/expected/findings.txt"


def scan(name: str, place: dict, work: Path) -> tuple[str, float]:
    """Scan the reviewed commit in a temporary copy, and return how long the scan took."""
    source, copy = Path(place["folder"]).expanduser(), work / name
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(source), str(copy)], check=True)
    subprocess.run(["git", "-C", str(copy), "checkout", "-q", "--detach", place["commit"]], check=True)
    start = time.monotonic()
    command = [sys.executable, str(ROOT / "skills/data-hygiene/scripts/hygiene.py"), "scan", str(copy)]
    subprocess.run(
        [*command, "--format", "json", "--output", str(work / f"{name}.json")], check=True, stdout=subprocess.DEVNULL
    )
    return name, time.monotonic() - start


def listed(report: dict) -> list[dict]:
    """Every finding. One from a check on trial has "trial" as its risk, so that it's never taken for a counted one."""
    return [*report["findings"], *({**f, "risk": "trial"} for f in report.get("trial", []))]


def marks(report: dict) -> Counter:
    """Each finding by rule, file and line. The wording and the evidence are left out, since they may be improved."""
    return Counter((f["rule"], f["path"], f["line"], f["risk"]) for f in listed(report))


def wording(report: dict) -> set[tuple[str, ...]]:
    """What a reader sees of each finding, to notice when only the wording or the confidence changed."""
    return {
        (f["rule"], f["path"], str(f["line"]), f["risk"], f["confidence"], f["message"], f["evidence"])
        for f in listed(report)
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", action="store_true", help="keep today's reports to compare with later")
    options = parser.parse_args()
    projects = json.loads((FOLDER / "projects.json").read_text(encoding="utf-8"))
    missing = [name for name in projects if not (FOLDER / f"{name}.json").is_file()]
    if missing and not options.save:
        print(f"Nothing is saved yet for {', '.join(missing)}. Run this with --save first.", file=sys.stderr)
        return 2
    changed = False
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        with ThreadPoolExecutor(len(projects)) as pool:
            timings = dict(pool.map(lambda item: scan(*item, work), projects.items()))
        for name, seconds in timings.items():
            text = (work / f"{name}.json").read_text(encoding="utf-8")
            today, saved = marks(json.loads(text)), FOLDER / f"{name}.json"
            on_trial = sum(count for (*_, risk), count in today.items() if risk == "trial")
            print(f"{name:8} {today.total() - on_trial:4} findings, {on_trial:3} on trial  {seconds:5.1f}s", end="")
            if options.save:
                saved.write_text(text, encoding="utf-8")
                print("  saved")
                continue
            before = marks(json.loads(saved.read_text(encoding="utf-8")))
            new, gone = today - before, before - today
            changed = changed or bool(new or gone)
            added = {(rule, path, str(line), risk) for rule, path, line, risk in new}
            changes = wording(json.loads(text)) - wording(json.loads(saved.read_text(encoding="utf-8")))
            reworded = [item for item in sorted(changes) if item[:4] not in added]
            print(f"  {new.total()} new, {gone.total()} gone, {len(reworded)} reworded")
            for sign, items in (("+", new), ("-", gone)):
                for rule, path, line, risk in sorted(items):
                    print(f"  {sign} {rule} {path}:{line} ({risk})")
            for rule, path, line, _, confidence, message, evidence in reworded:
                print(f"  ~ {rule} {path}:{line} ({confidence}): {message} | {evidence}")
        reports = [f"{name}={work / name}.json" for name in projects]
        measured = subprocess.run(
            [sys.executable, str(ROOT / "tools/measure.py"), str(KNOWN), *reports],
            check=True, capture_output=True, text=True,
        )  # fmt: skip
        print(measured.stdout.splitlines()[0])
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
