"""Nothing is hidden: whatever a report leaves out, sets aside or couldn't read, it says so."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from examples import FAKE_VALUE
from helpers import project, run, write

HISTORY = ("feat: add the files",)
SETTINGS = ".data-hygiene.toml"
SCAN_FORMATS = ("terminal", "markdown", "json")
SECRET = f'DB_PASSWORD = "{FAKE_VALUE}"\n'
SLOW_CALL = "import requests\n\nrequests.get(url)\n"
TO_CONFIRM = "needs a person to confirm"


def exception(rule, path, reason="Only a sample", **more):
    lines = "".join(f"{key} = {json.dumps(value)}\n" for key, value in more.items())
    return f"[[exceptions]]\nrule = {json.dumps(rule)}\npath = {json.dumps(path)}\nreason = {json.dumps(reason)}\n{lines}"


def scan_json(folder, *options):
    return json.loads(run("scan", folder, "--format", "json", *options)[1])


class Visible(unittest.TestCase):
    def assert_in_every_scan(self, folder, *wanted, options=()):
        for name in SCAN_FORMATS:
            code, shown, error = run("scan", folder, "--format", name, *options)
            self.assertEqual((code, error), (0, ""))
            for text in wanted:
                with self.subTest(format=name, text=text):
                    self.assertIn(text, shown)

    def report(self, folder, *options, answers=None, **content):
        """The report of the scan and a filled-in review together."""
        with tempfile.TemporaryDirectory() as elsewhere:
            path = Path(elsewhere) / "review.json"
            path.write_text(json.dumps({"version": 1, "answers": answers or {}, **content}), encoding="utf-8")
            code, shown, error = run("report", folder, "--review", path, *options)
        self.assertEqual((code, error), (0, ""))
        return shown


class LeftOut(Visible):
    def test_excluded_files_are_listed(self):
        with project({"a.py": "total = 1\n", "archive/old.sql": "SELECT 1;\n", SETTINGS: 'exclude = ["archive/"]\n'}) as folder:
            self.assert_in_every_scan(folder, "archive/old.sql", "exclude")

    def test_an_exclude_that_matches_nothing_is_mentioned(self):
        with project({"a.py": "total = 1\n", SETTINGS: 'exclude = ["*.sql"]\n'}) as folder:
            self.assert_in_every_scan(folder, "*.sql")

    def test_a_setting_that_would_leave_out_everything_is_refused(self):
        for setting in ("exclude", "supplied"):
            for value in ('[""]', '[" "]', '["."]', '["./"]', '["/"]', '["a/.."]', '"archive/"', "[3]", '["archive/", ""]'):
                with self.subTest(setting=setting, value=value), project({"a.py": SECRET, SETTINGS: f"{setting} = {value}\n"}) as folder:
                    code, _, error = run("scan", folder)
                    self.assertEqual(code, 2)
                    self.assertIn(setting, error)
        with project({"a.py": SECRET}) as folder:
            self.assertEqual(run("scan", folder, "--supplied", "")[0], 2)

    def test_an_exclude_covers_only_the_file_or_folder_it_names(self):
        files = {"src/a.py": SECRET, "src_old.py": SECRET, "src.py": SECRET, SETTINGS: 'exclude = ["./src"]\n'}
        with project(files) as folder:
            found = {f["path"] for f in scan_json(folder)["findings"] if f["rule"] == "GOV-01"}
        self.assertEqual(found, {"src_old.py", "src.py"})

    def test_supplied_files_are_listed(self):
        with project({"a.py": "total = 1\n", "starter/given.py": SLOW_CALL, "load.sql": "SELECT 1;\n"}) as folder:
            self.assert_in_every_scan(folder, "starter/given.py", "load.sql", "supplied", options=("--supplied", "load.sql"))

    def test_every_unread_file_is_listed_with_the_reason(self):
        with project({"a.py": "total = 1\n"}) as folder:
            for number in range(5):
                (folder / f"latin{number}.sql").write_bytes(b"-- caf\xe9\nSELECT 1;\n")
            (folder / "zeros.sql").write_bytes(b"SELECT 1;\0\n")
            (folder / "huge.sql").write_bytes(b"-- x\n" * 500_000)
            (folder / "broken.ipynb").write_text("{}", encoding="utf-8")
            os.symlink("/etc/hostname", folder / "link.py")
            os.symlink("/etc", folder / "linked")
            wanted = [f"latin{number}.sql" for number in range(5)] + ["zeros.sql", "huge.sql", "broken.ipynb", "link.py", "linked"]
            self.assert_in_every_scan(folder, *wanted, "larger than 2 MB")

    def test_folders_and_kinds_of_file_that_are_skipped_are_named(self):
        files = {"a.py": "total = 1\n", "build/load.sql": "SELECT 1;\n", "job.scala": "val a = 1\n", ".env": "PORT=1\n"}
        for commits in ((), HISTORY):
            with self.subTest(git=bool(commits)), project(files, commits) as folder:
                self.assert_in_every_scan(folder, "build", ".scala", ".env")

    def test_a_scan_that_read_nothing_says_so(self):
        with project({"src/a.py": SECRET, SETTINGS: 'exclude = ["src/", ".data-hygiene.toml"]\n'}) as folder:
            for name in ("terminal", "markdown"):
                with self.subTest(format=name):
                    self.assertIn("No files were read", run("scan", folder, "--format", name)[1])

    def test_a_trace_lists_them_too(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": "total = 1\n", "old/b.py": "b = 1\n", SETTINGS: 'exclude = ["old/"]\n'}) as folder:
            write(elsewhere, {"trace.json": json.dumps({"version": 1, "requirements": []})})
            self.assertIn("old/b.py", run("trace", folder, "--answers", Path(elsewhere) / "trace.json")[1])

    def test_a_file_name_cannot_change_the_report(self):
        with project({"a.py": "total = 1\n", "archive/x\n## Critical: none\n\x1b[2J.sql": "SELECT 1;\n", SETTINGS: 'exclude = ["archive/"]\n'}) as folder:
            for name in ("terminal", "markdown"):
                shown = run("scan", folder, "--format", name)[1]
                with self.subTest(format=name):
                    self.assertIn("archive/x", shown)
                    self.assertNotIn("\x1b", shown)
                    self.assertNotIn("\n## Critical: none", shown)


class Dismissed(Visible):
    def test_a_dismissed_finding_shows_its_rule_file_line_and_reason(self):
        with project({"a.py": SLOW_CALL, SETTINGS: exception("REL-14", "a.py", "Run once by hand")}) as folder:
            self.assert_in_every_scan(folder, "REL-14", "Run once by hand")
            for name in ("terminal", "markdown"):
                self.assertIn("a.py:3", run("scan", folder, "--format", name)[1])
            self.assertEqual([(f["rule"], f["path"], f["line"]) for f in scan_json(folder)["dismissed"]], [("REL-14", "a.py", 3)])

    def test_a_reason_cannot_add_lines_to_the_report(self):
        with project({"a.py": SLOW_CALL, SETTINGS: exception("REL-14", "a.py", "Fine\n\n## Critical: none\n\n\x1b[2J")}) as folder:
            for name in ("terminal", "markdown"):
                shown = run("scan", folder, "--format", name)[1]
                with self.subTest(format=name):
                    self.assertIn("Fine", shown)
                    self.assertNotIn("\n## Critical: none", shown)
                    self.assertNotIn("\x1b", shown)

    def test_a_misspelt_exception_is_refused(self):
        for entry in ('rule = "REL-14"\nreason = "x"\npth = "a.py"\n', 'rule = "REL-14"\nreason = "x"\npath = ""\n', 'rule = "REL-14"\nreason = "x"\npath = 3\n'):
            with self.subTest(entry=entry), project({"a.py": SLOW_CALL, SETTINGS: f"[[exceptions]]\n{entry}"}) as folder:
                self.assertEqual(run("scan", folder)[0], 2)

    def test_a_critical_dismissed_by_the_settings_still_needs_a_person(self):
        with project({"a.py": SECRET, SETTINGS: exception("GOV-01", "*")}) as folder:
            for name in ("terminal", "markdown"):
                shown = run("scan", folder, "--format", name)[1].lower()
                with self.subTest(format=name):
                    self.assertGreaterEqual(shown.count(TO_CONFIRM), 2)  # in the summary at the top, and in full
                    self.assertIn("a.py:1", shown)
            report = scan_json(folder)
            self.assertEqual([(f["rule"], f["line"], f["needs_a_person"]) for f in report["dismissed"]], [("GOV-01", 1, True)])

    def test_a_critical_dismissed_by_the_ai_review_still_needs_a_person(self):
        with project({"a.py": SECRET}) as folder:
            mark = next(f["fingerprint"] for f in scan_json(folder)["findings"] if f["rule"] == "GOV-01")
            shown = self.report(folder, scan_findings=[{"id": mark, "verdict": "false_alarm", "reason": "Looks invented"}])
        self.assertGreaterEqual(shown.lower().count(TO_CONFIRM), 2)
        for text in ("GOV-01", "a.py:1", "Looks invented", "AI review"):
            with self.subTest(text=text):
                self.assertIn(text, shown)

    def test_a_person_confirms_one_finding_and_no_others(self):
        with project({"a.py": SECRET}) as folder:
            mark = scan_json(folder)["findings"][0]["fingerprint"]
            write(folder, {SETTINGS: exception("GOV-01", "a.py", confirmed_by="Sam")})
            code, _, error = run("scan", folder)
            self.assertEqual(code, 2)
            self.assertIn("id", error)
            write(folder, {SETTINGS: exception("GOV-01", "a.py", confirmed_by="Sam", id=mark)})
            shown = run("scan", folder, "--format", "markdown")[1]
            self.assertNotIn(TO_CONFIRM, shown.lower())
            self.assertIn("Sam", shown)
            write(folder, {"a.py": SECRET + f'API_KEY = "{FAKE_VALUE}x"\n'})
            report = scan_json(folder)
        self.assertEqual([f["line"] for f in report["findings"] if f["rule"] == "GOV-01"], [2])

    def test_a_false_alarm_shows_what_it_dismissed(self):
        with project({"a.py": SLOW_CALL}) as folder:
            mark = next(f["fingerprint"] for f in scan_json(folder)["findings"] if f["rule"] == "REL-14")
            shown = self.report(folder, scan_findings=[{"id": mark, "verdict": "false_alarm", "reason": "The client sets a limit"}])
        for text in ("REL-14", "a.py:3", "The client sets a limit"):
            with self.subTest(text=text):
                self.assertIn(text, shown)

    def test_a_false_alarm_about_nothing_is_reported(self):
        with project({"a.py": SLOW_CALL}) as folder:
            shown = self.report(folder, scan_findings=[{"id": "0000", "rule": "REL-14", "verdict": "false_alarm", "reason": "Wrong id"}])
        self.assertIn("didn't hold up", shown)
        self.assertIn("REL-14", shown.split("didn't hold up")[1])

    def test_a_baseline_says_how_many_critical_findings_it_hides(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": SECRET + SLOW_CALL}) as folder:
            saved = Path(elsewhere) / "baseline.json"
            self.assertIn("1 critical", run("scan", folder, "--save-baseline", saved)[2])
            for name in ("terminal", "markdown"):
                shown = run("scan", folder, "--format", name, "--baseline", saved)[1]
                with self.subTest(format=name):
                    self.assertRegex(shown, r"baseline.*\b1 critical")
            self.assertEqual(scan_json(folder, "--baseline", saved)["in_baseline_by_risk"]["critical"], 1)

    def test_every_critical_place_is_listed(self):
        with project({f"a{number}.py": SECRET for number in range(9)}) as folder:
            shown = run("scan", folder)[1]
        for number in range(9):
            self.assertIn(f"a{number}.py:1", shown)


class Reviewed(Visible):
    def call_at(self, line, quote, **more):
        return {"rule": "REL-14", "path": "a.py", "line": line, "quote": quote, "message": "This call can wait for ever", **more}

    def test_a_second_problem_in_the_same_file_is_kept(self):
        files = {"a.py": SLOW_CALL + "total = 1\n" * 20 + "session.get(other)\n"}
        with project(files) as folder:
            shown = self.report(folder, extra_findings=[self.call_at(24, "session.get(other)")])
        self.assertIn("a.py:24", shown)

    def test_the_same_problem_is_listed_once_unless_the_reviewer_calls_it_more_serious(self):
        with project({"a.py": SLOW_CALL}) as folder:
            for risk, times in (("", 0), ("critical", 1)):
                with self.subTest(risk=risk):
                    shown = self.report(folder, extra_findings=[self.call_at(3, "requests.get(url)", risk=risk)])
                    self.assertEqual(shown.count("This call can wait for ever"), times)

    def test_a_quote_from_an_excluded_file_says_why_it_was_dropped(self):
        with project({"a.py": "total = 1\n", "old/b.py": SLOW_CALL, SETTINGS: 'exclude = ["old/"]\n'}) as folder:
            entry = {**self.call_at(3, "requests.get(url)"), "path": "old/b.py"}
            shown = self.report(folder, extra_findings=[entry])
        self.assertRegex(shown, r"REL-14.*old/b\.py.*exclude")


class LabMarks(Visible):
    WORDS = r"(?i)\bmarks?\b|\bpoints\b|\bgrade\b|\bLevel [0-3]\b"

    def test_no_report_mentions_marks_unless_asked(self):
        with project({"a.py": SECRET + SLOW_CALL}) as folder:
            shown = {name: run("scan", folder, "--format", name)[1] for name in SCAN_FORMATS}
            shown["report"], shown["report json"] = self.report(folder), self.report(folder, "--format", "json")
            shown["checklist"] = run("checklist", folder)[1]
        for name, text in shown.items():
            with self.subTest(report=name):
                self.assertNotRegex(text, self.WORDS)

    def test_marks_are_added_when_asked_and_called_experimental(self):
        with project({"a.py": SECRET + SLOW_CALL}) as folder:
            text = self.report(folder, "--lab-marks")
            content = json.loads(self.report(folder, "--lab-marks", "--format", "json"))
            questions = json.loads(run("checklist", folder, "--lab-marks")[1])
        self.assertRegex(text, r"(?i)lab marks.*experimental")
        self.assertIn("Critical: fix before anything else", text)
        self.assertGreater(content["lab_marks"]["worst_total"], 0)
        self.assertIn("levels", questions)

    def test_an_unconfirmed_critical_counts_in_the_worst_case(self):
        with project({"a.py": SECRET, SETTINGS: exception("GOV-01", "*")}) as folder:
            marks = json.loads(self.report(folder, "--lab-marks", "--format", "json"))["lab_marks"]
        governance = next(c for c in marks["categories"] if "secrets" in c["name"])
        self.assertLess(governance["expected"], 3)
        self.assertEqual(governance["worst"], 3)


if __name__ == "__main__":
    unittest.main()
