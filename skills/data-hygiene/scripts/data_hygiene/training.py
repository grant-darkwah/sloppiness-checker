"""Read a real review and compare it with a saved grade. It suggests changes, and never makes them."""

import re
from dataclasses import dataclass, field

from .grading import WEIGHTS, points
from .redact import redact
from .secret_lines import redact_brief

LEVEL = re.compile(r"(?i)^\W*Sloppiness Level\s+(\d)")
POINTS = re.compile(r"^\W*[−–-]?\s*(\d+(?:\.\d+)?)\s*pts?\b", re.I)
REFERENCE = re.compile(
    r"^\W*(?P<path>[^:—]*?[\w-]\.\w+|[\w./-]+/)(?::(?P<line>\d{1,9}))?(?P<rest>.*?)\s[—–]\s(?P<text>.+)$"
)
ROUNDING = 0.011
MOST_MARKS = 1000  # a larger number, or one that isn't a number at all, means the file is damaged


@dataclass
class Remark:
    category: str
    path: str
    line: int
    text: str


@dataclass
class RealReview:
    levels: dict[str, int] = field(default_factory=dict)
    points: dict[str, float] = field(default_factory=dict)
    printed_total: float | None = None
    remarks: list[Remark] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return sum(self.points.values())


def first_words(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower().replace("&", "and"))


def match_category(heading: str) -> str:
    """Find the category, allowing for '&' and a first letter lost when copying."""
    wanted = first_words(heading)
    for name in WEIGHTS:
        known = first_words(name)
        if wanted and (wanted == known or (len(wanted) > 8 and known.endswith(wanted))):
            return name
    return ""


def read_review(text: str) -> RealReview:
    review = RealReview()
    lines = [line.strip() for line in text.splitlines()]
    category = ""
    for number, line in enumerate(lines):
        level = LEVEL.match(line)
        before = next((item for item in reversed(lines[:number]) if item), "")
        if level:
            category = match_category(before)
            if category:
                review.levels[category] = int(level[1])
            else:
                heading = redact(before)[:60]
                review.problems.append(f"line {number}: '{heading}' isn't one of the eight known categories")
            continue
        amount = POINTS.match(line)
        if amount and re.match(r"(?i)\W*sloppiness penalty", before):
            review.printed_total = float(amount[1])
        elif amount and category:
            review.points[category] = float(amount[1])
        elif category and (remark := REFERENCE.match(line)):
            review.remarks.append(
                Remark(category, remark["path"].strip("`*- "), int(remark["line"] or 0), redact_brief(remark["text"]))
            )
    if not review.levels:
        review.problems.append("no 'Sloppiness Level' lines were found, so this may be a new format")
    for name, level in review.levels.items():
        if name not in review.points:
            review.problems.append(f"{name}: no points were given")
        elif abs(points(name, level) - review.points[name]) > ROUNDING:
            message = (
                f"{name}: level {level} cost {review.points[name]}, but the formula gives {points(name, level):.2f}"
            )
            review.problems.append(message + ", so the scoring may have changed")
    if review.printed_total is not None and abs(review.printed_total - review.total) > ROUNDING * len(review.points):
        review.problems.append(
            f"the printed total is {review.printed_total}, but the categories add up to {review.total:.2f}"
        )
    return review


def saved_marks(content: object) -> dict:
    """The marks in a saved report. Before 0.5.0 they weren't in a section of their own."""
    marks = content.get("lab_marks", content) if isinstance(content, dict) else None
    if not isinstance(marks, dict) or "categories" not in marks:
        raise ValueError("it has no lab marks. Save it with: report --lab-marks --format json")
    if not is_whole(marks):
        raise ValueError("its lab marks are damaged. Save it again with: report --lab-marks --format json")
    return marks


def is_whole(marks: dict) -> bool:
    """Whether everything that a comparison needs is there."""

    def has(entry: object, **kinds: type) -> bool:
        return isinstance(entry, dict) and all(
            isinstance(value := entry.get(name), kind) and (kind is not number or abs(value) <= MOST_MARKS)
            for name, kind in kinds.items()
        )

    number = int | float
    return has(marks, categories=list, expected_total=number, worst_total=number) and all(
        has(entry, name=str, findings=list, expected=number, worst=number)
        and all(has(item, path=str, rule=str, also=list) for item in entry["findings"])
        for entry in marks["categories"]
    )


def compare(review: RealReview, saved: dict) -> dict:
    """Compare a real review with a grade saved as JSON."""
    ours = {entry["name"]: entry for entry in saved["categories"]}
    findings = [(entry["name"], item) for entry in saved["categories"] for item in entry["findings"]]
    caught, elsewhere, missed = [], [], []
    for remark in review.remarks:
        here = [(name, f) for name, f in findings if remark.path in (f["path"], *f["also"])]
        same = [f for name, f in here if name == remark.category]
        entry = {"category": remark.category, "path": remark.path, "line": remark.line, "text": remark.text}
        if same:
            caught.append({**entry, "rules": sorted({f["rule"] for f in same})})
        elif here:
            elsewhere.append({**entry, "rules": sorted({f["rule"] for _, f in here})})
        else:
            missed.append(entry)
    return {
        "levels": {
            name: {"real": review.levels.get(name, 0), "expected": entry["expected"], "worst": entry["worst"]}
            for name, entry in ours.items()
        },
        "real_total": round(review.total, 2),
        "expected_total": saved["expected_total"],
        "worst_total": saved["worst_total"],
        "same_file_and_category": caught,
        "same_file_other_category": elsewhere,
        "missed": missed,
        "problems": review.problems,
    }
