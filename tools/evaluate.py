#!/usr/bin/env python3
"""Measure saved lab marks against real reviews.

Usage: python tools/evaluate.py review.md=report.json [review.md=report.json ...]

Each report has to be saved with --lab-marks --format json.

A remark counts as caught when the grade has a finding in the same file and category. "Close" also needs it
within ten lines. Both are rough: open the misses and read them.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/data-hygiene/scripts"))

from data_hygiene.grading import WEIGHTS, points  # noqa: E402 - needs the path above
from data_hygiene.training import compare, read_review, saved_marks  # noqa: E402

CLOSE = 10


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cells, guesses, sums = [], {1: [], 2: []}, [0, 0, 0]
    for pair in sys.argv[1:]:
        source, _, saved_path = pair.partition("=")
        review = read_review(Path(source).read_text(encoding="utf-8"))
        saved = saved_marks(json.loads(Path(saved_path).read_text(encoding="utf-8")))
        outcome = compare(review, saved)
        findings = {entry["name"]: entry["findings"] for entry in saved["categories"]}
        close = sum(
            any(
                remark.path in (f["path"], *f["also"]) and abs(f["line"] - remark.line) <= CLOSE
                for f in findings[remark.category]
            )
            for remark in review.remarks
        )
        caught = len(outcome["same_file_and_category"])
        sums = [sums[0] + len(review.remarks), sums[1] + caught, sums[2] + close]
        rows = outcome["levels"]
        cells += [(row["real"], row["expected"]) for row in rows.values()]
        for level, errors in guesses.items():
            errors.append(sum(points(name, level) for name in WEIGHTS) - review.total)
        shown = " ".join(f"{row['real']}{row['expected']}{row['worst']}" for row in rows.values())
        print(f"{Path(source).stem:26} real {review.total:5.2f}  expected {saved['expected_total']:5.2f}", end="")
        print(f"  worst {saved['worst_total']:5.2f}  caught {caught}/{len(review.remarks)}  close {close}  | {shown}")
    exact = sum(real == ours for real, ours in cells)
    near = sum(abs(real - ours) <= 1 for real, ours in cells)
    print(f"levels: {exact} of {len(cells)} exact, {near} within one   (each group above is real, expected, worst)")
    for level, errors in guesses.items():
        right = sum(real == level for real, _ in cells)
        misses = ", ".join(f"{error:+.2f}" for error in errors)
        print(f"always guessing level {level}: {right} of {len(cells)} exact, totals out by {misses}")
    print(f"remarks: {sums[0]}, same file and category: {sums[1]}, also within {CLOSE} lines: {sums[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
