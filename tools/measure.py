#!/usr/bin/env python3
"""Compare JSON scan reports with the findings in real reviews.

Usage: python tools/measure.py inbox/expected/findings.txt name=report.json [name=report.json ...]
"""

import json
import sys
from collections import Counter
from pathlib import Path

CATALOGUE = Path(__file__).parents[1] / "skills/data-hygiene/scripts/data_hygiene/rules.json"


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    checks = {rule["id"]: rule["check"] for rule in json.loads(CATALOGUE.read_text(encoding="utf-8"))}
    reports = dict(item.split("=", 1) for item in sys.argv[2:])
    found = {name: json.loads(Path(path).read_text(encoding="utf-8"))["findings"] for name, path in reports.items()}
    totals, caught, missed = Counter(), Counter(), []
    for entry in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
        if entry.startswith("#") or not entry.strip():
            continue
        name, path, line, rule = entry.split("|")
        if name not in found:
            continue
        kind = "review" if checks[rule] == "review" else "scan"
        totals[kind] += 1
        # One finding can cover several files, and lists the rest under "also".
        hit = any(item["rule"] == rule and (item["path"] == path or path in item["also"]) for item in found[name])
        caught[kind] += hit
        if not hit and kind == "scan":
            missed.append(f"  {name} {path}:{line} {rule}")
    print(f"Findings a script should catch: {caught['scan']} of {totals['scan']} caught")
    print(f"Findings that need the AI review: {totals['review']}")
    print("Missed:", *missed, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
