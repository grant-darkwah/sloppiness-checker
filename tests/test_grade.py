"""The review, report, trace and train commands: nothing invented, nothing hidden, and the sums are right."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from examples import FAKE_VALUE
from helpers import project, run, write

from data_hygiene.checks import covered_rules
from data_hygiene.grading import WEIGHTS, grade, most_points, points, totals
from data_hygiene.model import CATEGORIES, Finding, rules
from data_hygiene.project import Project
from data_hygiene.review import combine, load_review, questions
from data_hygiene.scanner import Result, scan
from data_hygiene.tracing import (
    files_not_found,
    load_trace,
    named_files,
    read_brief,
    requirements_in,
    there_but_not_text,
)
from data_hygiene.training import compare, read_review

CODE = {"load.sql": "-- Loads the shop\nCOPY orders (id) FROM '/data/orders.csv' CSV;\n", "README.md": "# Shop\n\nTotal sales: 10\n"}
REAL_REVIEW = """Sloppiness penalty
−4.36 pts

eadability, naming & formatting
Sloppiness Level 1
−0.36 pts
Mostly clean.
README.md:3 — the total has no unit.

Pipeline reliability & orchestration
Sloppiness Level 3
−3.27 pts
Loads are not safe to repeat.
load.sql:2 — running it twice duplicates rows.
refresh.sql:9-11 and load.sql:4 — no order is given.

Structure & script organization
Sloppiness Level 1
−0.73 pts
Fine overall.
load.sql:1 — mixed jobs.
"""


def finding(rule, risk="", confidence="likely"):
    return Finding(rule, "a.sql", 1, "Something", "", confidence, risk)


def graded(*findings):
    return {c.name: c for c in grade(Result(Path("shop"), findings=list(findings)))}


class Reviews(unittest.TestCase):
    def read(self, folder, **content):
        with tempfile.TemporaryDirectory() as elsewhere:
            path = Path(elsewhere) / "review.json"
            path.write_text(json.dumps({"version": 1, "answers": {}, **content}), encoding="utf-8")
            return load_review(path, Project(folder))

    def answer(self, **entry):
        base = {"path": "README.md", "line": 3, "quote": "Total sales: 10", "message": "No parts shown"}
        with project(CODE) as folder:
            return self.read(folder, answers={"COR-01": {"status": "problem", "note": "seen", "findings": [{**base, **entry}]}})

    def test_every_uncovered_review_rule_has_a_question(self):
        wanted = {rule.id for rule in rules().values() if rule.id not in covered_rules() and rule.check != "scan"}
        self.assertLessEqual(wanted, set(questions()))
        self.assertTrue(all(rules()[rule].why and rules()[rule].fix for rule in questions()))

    def test_a_real_quote_is_kept(self):
        review = self.answer()
        self.assertEqual([(f.rule_id, f.line) for f in review.findings], [("COR-01", 3)])
        self.assertEqual(review.answered, {"COR-01": "problem"})

    def test_an_invented_reference_is_dropped_and_reported(self):
        for wrong in ({"quote": "Total sales: 99"}, {"path": "missing.md"}, {"line": 400}, {"line": 0}, {"quote": ""},
                      {"path": "", "quote": ""}, {"message": ""}, {"confidence": "sure"}, {"risk": "huge"},
                      {"path": "../../etc/passwd"}):  # fmt: skip
            with self.subTest(wrong=wrong):
                review = self.answer(**wrong)
                self.assertEqual(review.findings, [])
                self.assertEqual(len(review.rejected), 1)
                self.assertIn("COR-01", review.not_checked)

    def test_something_missing_needs_to_say_where_it_looked(self):
        review = self.answer(path="", quote="", searched="README.md and docs/")
        self.assertEqual(review.findings[0].path, "(whole project)")

    def test_fine_without_a_note_is_not_a_pass(self):
        with project(CODE) as folder:
            review = self.read(folder, answers={"COR-01": {"status": "fine", "note": "", "findings": []}})
        self.assertIn("COR-01", review.not_checked)

    def test_unanswered_questions_stay_not_checked(self):
        with project(CODE) as folder:
            result = combine(scan(folder), self.read(folder))
        self.assertLessEqual(set(questions(set())), set(result.not_checked))

    def test_a_false_alarm_needs_a_reason_and_stays_visible(self):
        with project(CODE) as folder:
            result = scan(folder)
            mark = next(f.fingerprint for f in result.findings if f.rule_id == "REL-01")
            entry = {"id": mark, "rule": "REL-01", "place": "load.sql:2", "verdict": "false_alarm"}
            kept = combine(result, self.read(folder, scan_findings=[{**entry, "reason": ""}]))
            self.assertIn("REL-01", {f.rule_id for f in kept.findings})
            review = self.read(folder, scan_findings=[{**entry, "reason": "Cleared elsewhere"}])
            self.assertNotIn("REL-01", {f.rule_id for f in combine(result, review).findings})
            self.assertEqual(list(review.false_alarms.values()), ["Cleared elsewhere"])

    def test_a_secret_in_a_review_is_hidden(self):
        with project({**CODE, "a.py": f'password = "{FAKE_VALUE}"\n'}) as folder:
            entry = {"path": "a.py", "line": 1, "quote": f'password = "{FAKE_VALUE}"', "message": f'password = "{FAKE_VALUE}"'}
            review = self.read(folder, answers={"GOV-09": {"status": "problem", "note": "x", "findings": [entry]}})
        self.assertEqual(len(review.findings), 1)
        self.assertNotIn(FAKE_VALUE, repr(review))

    def test_supplied_files_are_not_the_authors_problem(self):
        with project({**CODE, "starter/a.sql": "SELECT 1 AS total;\n"}) as folder:
            entry = {"path": "starter/a.sql", "line": 1, "quote": "SELECT 1 AS total", "message": "x"}
            review = self.read(folder, answers={"COR-01": {"status": "problem", "note": "x", "findings": [entry]}})
        self.assertEqual(review.findings, [])


class Grades(unittest.TestCase):
    def test_points_match_the_real_reviews(self):
        self.assertEqual([round(points(name, 1), 2) for name in WEIGHTS], [1.09] * 4 + [0.73] * 2 + [0.36] * 2)
        self.assertAlmostEqual(points("Pipeline reliability and orchestration", 3), 3.27, places=2)

    def test_weights_cover_every_scored_category(self):
        self.assertEqual({r.category for r in rules().values()} - set(WEIGHTS), {CATEGORIES["extras"]})

    def test_levels_follow_the_worst_finding(self):
        name = "Pipeline reliability and orchestration"
        for risk, level in (("low", 1), ("medium", 1), ("high", 2), ("critical", 3)):
            with self.subTest(risk=risk):
                self.assertEqual(graded(finding("REL-04", risk))[name].expected, level)
        self.assertEqual(graded()[name].expected, 0)

    def test_many_small_findings_stay_at_level_1(self):
        category = graded(*[finding("REL-04")] * 30)["Pipeline reliability and orchestration"]
        self.assertEqual((category.expected, category.worst), (1, 1))

    def test_worst_case_is_never_better(self):
        both = graded(finding("COR-07", confidence="possible"), finding("COR-02"))
        for category in both.values():
            self.assertGreaterEqual(category.worst, category.expected)
        expected, worst = totals(list(both.values()))
        self.assertGreater(worst, expected)

    def test_the_reviewers_level_counts_unless_something_is_critical(self):
        name = "Pipeline reliability and orchestration"
        for risk, judged, expected, worst in (
            ("high", 1, 1, 2), ("high", 2, 2, 2), ("medium", 1, 1, 1), ("medium", 0, 0, 1), ("critical", 1, 3, 3),
        ):  # fmt: skip
            with self.subTest(risk=risk, judged=judged):
                result = Result(Path("shop"), findings=[finding("REL-04", risk)])
                category = next(c for c in grade(result, {name: (judged, "why")}) if c.name == name)
                self.assertEqual((category.expected, category.worst), (expected, worst))

    def test_a_level_needs_a_reason(self):
        name = "Pipeline reliability and orchestration"
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            path = Path(elsewhere) / "review.json"
            for entry, kept in (({"level": 2, "reason": "x"}, 1), ({"level": 2, "reason": ""}, 0), ({"level": 9, "reason": "x"}, 0), ({"level": True, "reason": "x"}, 0)):
                with self.subTest(entry=entry):
                    path.write_text(json.dumps({"version": 1, "answers": {}, "levels": {name: entry}}), encoding="utf-8")
                    review = load_review(path, Project(folder))
                    self.assertEqual((len(review.levels), len(review.rejected)), (kept, 1 - kept))

    def test_the_report_says_the_most_that_can_be_lost(self):
        worst = sum(points(name, 3) for name in WEIGHTS)
        self.assertAlmostEqual(most_points(), worst)
        with project(CODE) as folder:
            self.assertIn(f"any project can lose here is {worst:.2f}.", run("report", folder, "--lab-marks")[1])

    def test_a_grade_without_a_review_says_so(self):
        with project(CODE) as folder:
            text = run("report", folder, "--lab-marks")[1]
        self.assertIn("The AI review hasn't", text)
        self.assertIn("not the real grade", text)


class Training(unittest.TestCase):
    def test_a_review_is_read_in_full(self):
        review = read_review(REAL_REVIEW)
        self.assertEqual(sorted(review.levels.values()), [1, 1, 3])
        self.assertEqual(review.printed_total, 4.36)
        self.assertEqual([(r.path, r.line) for r in review.remarks], [("README.md", 3), ("load.sql", 2), ("refresh.sql", 9), ("load.sql", 1)])
        self.assertEqual(review.problems, [])

    def test_changed_scoring_is_reported(self):
        self.assertIn("scoring may have changed", " ".join(read_review(REAL_REVIEW.replace("3.27", "5.00")).problems))
        self.assertIn("known categories", " ".join(read_review(REAL_REVIEW.replace("Pipeline reliability", "Dashboards")).problems))
        self.assertTrue(read_review("Well done!").problems)

    def test_marks_saved_by_an_older_version_can_still_be_compared(self):
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            saved, real = Path(elsewhere) / "grade.json", Path(elsewhere) / "real.md"
            real.write_text(REAL_REVIEW, encoding="utf-8")
            run("report", folder, "--lab-marks", "--format", "json", "--output", saved)
            new = run("train", real, "--grade", saved)
            saved.write_text(json.dumps(json.loads(saved.read_text(encoding="utf-8"))["lab_marks"]), encoding="utf-8")
            self.assertEqual(run("train", real, "--grade", saved), new)
            run("scan", folder, "--format", "json", "--output", saved)
            code, _, error = run("train", real, "--grade", saved)
        self.assertEqual((new[0], code), (0, 2))
        self.assertIn("--lab-marks", error)

    def test_missed_remarks_are_listed(self):
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            saved, real = Path(elsewhere) / "grade.json", Path(elsewhere) / "real.md"
            real.write_text(REAL_REVIEW, encoding="utf-8")
            self.assertEqual(run("report", folder, "--lab-marks", "--format", "json", "--output", saved)[0], 0)
            outcome = compare(read_review(REAL_REVIEW), json.loads(saved.read_text(encoding="utf-8"))["lab_marks"])
            code, text, _ = run("train", real, "--grade", saved)
        self.assertIn("refresh.sql", [entry["path"] for entry in outcome["missed"]])
        self.assertIn("load.sql", [entry["path"] for entry in outcome["same_file_and_category"]])
        self.assertEqual(code, 0)
        self.assertIn("Nothing has been changed", text)


class Tracing(unittest.TestCase):
    BRIEF = "# Lab\n\nWelcome to the shop lab.\n\n1. Load the orders safely.\n- A one-page memo\n\nYou must explain the total.\n"

    def test_requirements_are_found(self):
        self.assertEqual([r.line for r in requirements_in(self.BRIEF)], [5, 6, 8])

    def test_a_pasted_brief_without_heading_marks(self):
        brief = (
            "Background\nThe shop sells shoes. Files must stay as they are.\n\nDeliverables\nData diagnosis (findings.md): each problem.\n\n"
            "Decision notes: one for each choice.\n\nRubric\nCriterion\tDescription\nApply\tRuns twice safely (runbooks/).\n"
        )
        self.assertEqual([r.line for r in requirements_in(brief)], [2, 5, 7, 11])
        self.assertEqual(named_files(brief), {"findings.md": 5, "runbooks/": 11})

    def test_files_the_brief_names_are_looked_up_again(self):
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            path = Path(elsewhere) / "trace.json"
            names = [{"name": "README.md", "in_project": []}, {"name": "memo.md", "in_project": ["memo.md"]}]
            path.write_text(json.dumps({"version": 1, "requirements": [], "named_files": names}), encoding="utf-8")
            self.assertEqual(files_not_found(path, Project(folder)), ["memo.md"])

    def test_a_word_document_can_be_read(self):
        body = "<w:document><w:body><w:p><w:r><w:t>You must load &amp; test it.</w:t></w:r></w:p></w:body></w:document>"
        with tempfile.TemporaryDirectory() as elsewhere:
            path = Path(elsewhere) / "brief.docx"
            with zipfile.ZipFile(path, "w") as bundle:
                bundle.writestr("word/document.xml", body)
            self.assertEqual([r.text for r in requirements_in(read_brief(path))], ["You must load & test it."])

    def test_a_claim_needs_evidence_that_holds_up(self):
        good = {"path": "load.sql", "line": 2, "quote": "COPY orders (id)"}
        entries = [
            {"text": "a", "status": "met", "note": "x", "evidence": [good]},
            {"text": "b", "status": "met", "note": "x", "evidence": [{**good, "quote": "TRUNCATE orders"}]},
            {"text": "c", "status": "met", "note": "x", "evidence": []},
            {"text": "d", "status": "missing", "note": "Looked in docs/", "evidence": []},
            {"text": "e", "status": "missing", "note": "", "evidence": []},
        ]
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            path = Path(elsewhere) / "trace.json"
            path.write_text(json.dumps({"version": 1, "requirements": entries}), encoding="utf-8")
            items, rejected = load_trace(path, Project(folder))
            text = run("trace", folder, "--answers", path)[1]
        self.assertEqual([item.status for item in items], ["met", "not_checked", "not_checked", "missing", "not_checked"])
        self.assertEqual(len(rejected), 4)
        self.assertIn("1 met", text)


class Commands(unittest.TestCase):
    def test_pictures_and_data_files_can_be_evidence(self):
        brief = "## Deliverables\n\n- A diagram in `docs/architecture.png`\n- The results in `out/totals.csv`\n"
        self.assertEqual(list(named_files(brief)), ["docs/architecture.png", "out/totals.csv"])
        files = {**CODE, "docs/architecture.png": "not really a picture", "out/totals.csv": "shop,total\n", "out/empty.png": ""}
        with tempfile.TemporaryDirectory() as elsewhere, project(files) as folder:
            path = Path(elsewhere) / "trace.json"
            for name, quote, status in (
                ("docs/architecture.png", "", "met"), ("out/totals.csv", None, "met"), ("out/empty.png", "", "not_checked"),
                ("docs/other.png", "", "not_checked"), ("README.md", "", "not_checked"), ("out/totals.csv", "a,b,c", "not_checked"),
            ):  # fmt: skip
                with self.subTest(name=name, quote=quote):
                    entry = {"text": "x", "status": "met", "note": "Opened it", "evidence": [{"path": name, "quote": quote}]}
                    path.write_text(json.dumps({"version": 1, "requirements": [entry]}), encoding="utf-8")
                    items, rejected = load_trace(path, Project(folder))
                    self.assertEqual((items[0].status, bool(rejected)), (status, status != "met"))
                    self.assertEqual("didn't look inside" in " ".join(items[0].evidence), status == "met")

    def test_a_picture_shown_in_a_brief_is_not_work_to_hand_in(self):
        brief = (
            "## Deliverables\n\n- A dashboard like ![Example of the layout](images/example.png) in `sales.xlsx`\n"
            '- A diagram such as <img src="images/other.png" width="80"> in `docs/model.png`\n'
        )
        self.assertEqual(list(named_files(brief)), ["sales.xlsx", "docs/model.png"])

    def test_a_folder_that_leads_out_of_the_project_is_no_evidence(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({**CODE, "docs/arch.png": "a picture"}, ("feat: add it",)) as folder:
            write(elsewhere, {"docs/arch.png": "somebody else's picture"})
            self.assertTrue(there_but_not_text(Project(folder), "docs/arch.png"))
            (folder / "docs/arch.png").unlink()
            (folder / "docs").rmdir()
            (folder / "docs").symlink_to(Path(elsewhere) / "docs")
            self.assertFalse(there_but_not_text(Project(folder), "docs/arch.png"))

    def test_the_whole_path_works_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            before = {p.name: p.read_bytes() for p in folder.iterdir()}
            review, brief = Path(elsewhere) / "review.json", Path(elsewhere) / "brief.md"
            write(elsewhere, {"brief.md": Tracing.BRIEF})
            self.assertEqual(run("checklist", folder, "--output", review)[0], 0)
            self.assertEqual(run("report", folder, "--lab-marks", "--review", review)[0], 0)
            self.assertEqual(run("trace", folder, "--brief", brief)[0], 0)
            self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_wrong_files_give_a_clear_message(self):
        with tempfile.TemporaryDirectory() as elsewhere, project(CODE) as folder:
            write(elsewhere, {"wrong.json": "[]", "broken.json": "{", "brief.pdf": "x"})
            for arguments in (
                ("report", folder, "--review", Path(elsewhere) / "wrong.json"),
                ("report", folder, "--review", Path(elsewhere) / "broken.json"),
                ("trace", folder), ("trace", folder, "--brief", Path(elsewhere) / "brief.pdf"),
                ("train", folder / "README.md", "--grade", Path(elsewhere) / "wrong.json"),
                ("checklist", folder, "--output", folder / "review.json"),
            ):  # fmt: skip
                with self.subTest(arguments=arguments[0]):
                    code, _, error = run(*arguments)
                    self.assertEqual(code, 2)
                    self.assertTrue(error.startswith("hygiene: "))


if __name__ == "__main__":
    unittest.main()
