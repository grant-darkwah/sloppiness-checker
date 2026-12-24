"""New checks run on trial: their findings are shown, but can't change a count, a mark, a baseline or an exit code."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, project, run, scan, write

sys.path.insert(0, str(ROOT / "website"))

from worker import for_page

from data_hygiene.checks import covered_rules
from data_hygiene.grading import grade
from data_hygiene.model import RISKS, rules
from data_hygiene.project import Project
from data_hygiene.report import FORMATS
from data_hygiene.settings import SETTINGS_NAME, load_settings

RULE = "REL-21"
BROKEN = {"change.sql": "DELETE FROM orders;\n"}
CRITICAL = "GHA-04"
RISKY_WORKFLOW = {
    ".github/workflows/check.yml": "on: pull_request_target\njobs:\n  test:\n    steps:\n      - uses: actions/checkout@v7\n"
    "        with:\n          ref: ${{ github.event.pull_request.head.sha }}\n      - run: pytest\n"
}


def dismissing(rule, path):
    return {SETTINGS_NAME: f'[[exceptions]]\nrule = "{rule}"\npath = "{path}"\nreason = "This is only a sample"\n'}


class Trial(unittest.TestCase):
    def reviewed(self, folder, **verdict):
        """The report after an AI review has judged the finding, as (exit code, JSON)."""
        with tempfile.TemporaryDirectory() as elsewhere:
            path = Path(elsewhere) / "review.json"
            self.assertEqual(run("checklist", folder, "--output", path)[0], 0)
            review = json.loads(path.read_text(encoding="utf-8"))
            [entry] = [item for item in review["scan_findings"] if item["rule"] == RULE]
            entry |= verdict
            path.write_text(json.dumps(review), encoding="utf-8")
            code, shown, error = run("report", folder, "--review", path, "--format", "json")
        self.assertEqual((code, error), (0, ""))
        return json.loads(shown)

    def test_this_file_uses_rules_that_are_on_trial(self):
        self.assertTrue(rules()[RULE].trial and rules()[CRITICAL].trial)
        self.assertEqual((rules()[RULE].risk, rules()[CRITICAL].risk), ("high", "critical"))

    def test_only_rules_with_a_check_are_on_trial(self):
        self.assertLessEqual({rule.id for rule in rules().values() if rule.trial}, covered_rules())

    def test_a_finding_is_shown_but_not_counted(self):
        with project(BROKEN) as folder:
            result = scan(folder)
            self.assertEqual([f.rule_id for f in result.trial], [RULE])
            self.assertNotIn(RULE, {f.rule_id for f in result.findings})
            self.assertEqual(sum(result.count(risk) for risk in RISKS), len(result.findings))
            for name, make in FORMATS.items():
                with self.subTest(report=name):
                    self.assertIn("This deletes every row of 'orders'", make(result, show_all=True))
            self.assertEqual(sum(json.loads(FORMATS["json"](result))["counts"].values()), len(result.findings))
            self.assertIn("1 finding from new checks on trial", FORMATS["markdown"](result))

    def test_marks_do_not_change(self):
        with project(BROKEN) as folder:
            result = scan(folder)
        marks = {item.name: item for item in grade(result)}
        result.trial = []
        self.assertEqual(marks, {item.name: item for item in grade(result)})

    def test_a_baseline_never_hides_or_keeps_one(self):
        with project(BROKEN) as folder, tempfile.TemporaryDirectory() as elsewhere:
            saved = Path(elsewhere) / "baseline.json"
            self.assertEqual(run("scan", folder, "--save-baseline", saved)[0], 0)
            [mark] = [f.fingerprint for f in scan(folder).trial]
            self.assertNotIn(mark, saved.read_text(encoding="utf-8"))
            _, shown, _ = run("scan", folder, "--baseline", saved, "--format", "json")
            self.assertEqual([f["rule"] for f in json.loads(shown)["trial"]], [RULE])

    def test_the_settings_file_can_dismiss_one_and_nobody_has_to_confirm_it(self):
        for rule, files in ((RULE, BROKEN), (CRITICAL, RISKY_WORKFLOW)):
            with self.subTest(rule=rule), project(files) as folder:
                self.assertIn(rule, [f.rule_id for f in scan(folder).trial])
                write(folder, dismissing(rule, next(iter(files))))
                result = scan(folder, load_settings(None, folder))
                self.assertNotIn(rule, [f.rule_id for f in result.trial])
                self.assertEqual([item.finding.rule_id for item in result.dismissed], [rule])
                self.assertEqual(result.to_confirm, [])

    def test_the_review_is_asked_about_it_without_being_told(self):
        with project(BROKEN) as folder:
            code, shown, _ = run("checklist", folder)
        self.assertEqual(code, 0)
        self.assertIn(RULE, {item["rule"] for item in json.loads(shown)["scan_findings"]})
        self.assertNotIn("trial", shown.lower())

    def test_a_confirmed_one_counts(self):
        with project(BROKEN) as folder:
            before = scan(folder).count("high")
            report = self.reviewed(folder, verdict="real", reason="The table is never filled again")
        self.assertEqual([f["rule"] for f in report["findings"] if f["rule"] == RULE], [RULE])
        self.assertEqual((report["trial"], report["counts"]["high"]), ([], before + 1))

    def test_a_false_alarm_is_dismissed(self):
        with project(BROKEN) as folder:
            report = self.reviewed(folder, verdict="false_alarm", reason="This script is meant to empty it")
        self.assertEqual(report["trial"], [])
        self.assertNotIn(RULE, {item["rule"] for item in report["findings"]})
        self.assertIn(RULE, {item["rule"] for item in report["dismissed"]})

    def test_one_the_review_did_not_judge_stays_on_trial(self):
        with project(BROKEN) as folder:
            report = self.reviewed(folder)
        self.assertEqual([f["rule"] for f in report["trial"]], [RULE])
        self.assertNotIn(RULE, {item["rule"] for item in report["findings"]})

    def test_the_website_shows_it_apart(self):
        with project(BROKEN) as folder:
            page = for_page(scan(folder), Project(folder), [], lab_marks=False)
        self.assertEqual([item["rule"] for item in page["trial"]], [RULE])
        self.assertNotIn(RULE, [item["rule"] for item in page["problems"]])
        self.assertEqual(sum(page["counts"].values()), sum(item["count"] for item in page["problems"]))

    def test_explain_says_so(self):
        self.assertIn("On trial", run("explain", RULE)[1])
        self.assertNotIn("On trial", run("explain", "GOV-01")[1])


if __name__ == "__main__":
    unittest.main()
