"""Damaged files, missing packages, automatic checks and projects that mustn't be shared with an AI."""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import ROOT, project, run

from data_hygiene import needs, scanner
from data_hygiene.checks import registry

PROJECT = {"load.py": "import requests\nrequests.get(url)\n", "README.md": "# Orders\n\nLoads the orders.\n"}
REAL_REVIEW = "Documentation & completeness\nSloppiness Level 1\n-0.36 pts\nREADME.md:1 — too short\n"
ODD_VALUES = (None, 5, "x", [], {}, [5], [None], [[]], True)


def places(value, path=()):
    """Every place in a file's content where a value could be damaged, with only the first item of each list."""
    yield path
    if isinstance(value, dict):
        for key in value if len(value) < 24 else list(value)[:1]:
            yield from places(value[key], (*path, key))
    elif isinstance(value, list) and value:
        yield from places(value[0], (*path, 0))


def damaged(content, path, new):
    if not path:
        return new
    copy = json.loads(json.dumps(content))
    inside = copy
    for key in path[:-1]:
        inside = inside[key]
    inside[path[-1]] = new
    return copy


class DamagedFiles(unittest.TestCase):
    """Every file somebody can hand to the checker, damaged in every place."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.project = cls.enterClassContext(project(PROJECT))
        (cls.folder / "brief.md").write_text("# Deliverables\n\n- Submit README.md\n", encoding="utf-8")
        (cls.folder / "real.md").write_text(REAL_REVIEW, encoding="utf-8")
        made = {
            "review.json": ("checklist", cls.project, "--lab-marks", "--output"),
            "trace.json": ("trace", cls.project, "--brief", cls.folder / "brief.md", "--output"),
            "grade.json": ("report", cls.project, "--lab-marks", "--format", "json", "--output"),
            "baseline.json": ("scan", cls.project, "--save-baseline"),
        }
        for name, command in made.items():
            assert run(*command, cls.folder / name)[0] == 0
        cls.uses = {
            "review.json": lambda path: ("report", cls.project, "--lab-marks", "--review", path),
            "trace.json": lambda path: ("trace", cls.project, "--answers", path),
            "grade.json": lambda path: ("train", cls.folder / "real.md", "--grade", path),
            "baseline.json": lambda path: ("scan", cls.project, "--baseline", path),
        }

    def content(self, name):
        content = json.loads((self.folder / name).read_text(encoding="utf-8"))
        entry = {"path": "load.py", "line": 2, "quote": "requests.get(url)", "message": "It can hang"}
        if name == "review.json":
            first = next(iter(content["answers"]))
            content["answers"] = {first: {"status": "problem", "note": "Seen", "findings": [entry]}}
            content["extra_findings"] = [{**entry, "rule": "REL-14"}]
            content["levels"] = {"Documentation & completeness": {"level": 1, "reason": "Short"}}
        if name == "trace.json":
            content["requirements"][0].update(status="met", note="Seen", evidence=[entry])
        return content

    def use(self, name, text):
        """Use a damaged copy of the file, and return the exit code and the error message."""
        path = self.folder / f"damaged-{name}"
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        code, _, errors = run(*self.uses[name](path))
        self.assertNotIn("itself broke", errors)
        self.assertIn(code, (0, 2))
        if code == 2:
            self.assertIn(path.name, errors)
        return code, errors

    def test_a_wrong_value_anywhere_never_breaks_the_checker(self):
        for name in self.uses:
            content = self.content(name)
            self.assertEqual(self.use(name, json.dumps(content))[0], 0, name)
            for path in places(content):
                for value in ODD_VALUES:
                    with self.subTest(file=name, place=path, value=value):
                        self.use(name, json.dumps(damaged(content, path, value)))

    def test_a_file_that_cannot_be_read_at_all_is_refused_by_name(self):
        unreadable = {
            "is empty": b" \n", "isn't valid JSON: line 1": b"{oops", "isn't UTF-8 text": '{"a": 1}'.encode("utf-16"),
            "isn't a text file": b"\0", "nested too deeply": b"[" * 100_000, "isn't a file made by": b"[1]",
        }  # fmt: skip
        for name in self.uses:
            for message, text in unreadable.items():
                with self.subTest(file=name, message=message):
                    code, errors = self.use(name, text)
                    self.assertEqual(code, 2)
                    self.assertIn(message, errors)

    def test_a_file_saved_by_notepad_works(self):
        for name in self.uses:
            text = b"\xef\xbb\xbf" + json.dumps(self.content(name)).encode()
            self.assertEqual(self.use(name, text)[0], 0, name)

    def test_a_damaged_answer_is_listed_not_skipped(self):
        content = self.content("review.json")
        rule = next(iter(content["answers"]))
        content["answers"][rule]["findings"] = ["not a finding"]
        content["extra_findings"], content["scan_findings"] = [5], ["x"]
        path = self.folder / "listed.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        report = run("report", self.project, "--review", path, "--format", "json")[1]
        dropped = "\n".join(json.loads(report)["review_answers_dropped"])
        for start in (f"{rule}: a finding", "extra finding 1", "scan finding 1"):
            self.assertIn(f"{start} isn't written the way the file asks for", dropped)

    def test_a_damaged_brief_or_settings_file_is_refused_by_name(self):
        with zipfile.ZipFile(self.folder / "empty.docx", "w") as bundle:
            bundle.writestr("other.txt", "")
        for name, data in {"broken.docx": b"nope", "utf16.md": "Hi".encode("utf-16"), "a.pdf": b"%PDF"}.items():
            (self.folder / name).write_bytes(data)
        for name, message in {
            "empty.docx": "isn't a Word document", "broken.docx": "isn't a Word document", "utf16.md": "isn't UTF-8 text",
            "a.pdf": "has to be a .md, .txt or .docx", "none.docx": "doesn't exist",
        }.items():  # fmt: skip
            code, _, errors = run("trace", self.project, "--brief", self.folder / name)
            self.assertEqual(code, 2, name)
            self.assertIn(message, errors, name)
        for text in (b"\xff\xfe", b"exclude = [", b'ai_review = "no"', b"exceptions = 5"):
            (self.folder / "settings.toml").write_bytes(text)
            code, _, errors = run("scan", self.project, "--settings", self.folder / "settings.toml")
            self.assertEqual(code, 2, text)
            self.assertIn("settings.toml", errors)

    def test_a_place_that_cannot_be_written_is_refused_before_the_scan(self):
        for place, message in ((self.folder, "is a folder"), (self.folder / "none" / "a.md", "doesn't exist")):
            with mock.patch.object(scanner, "run_checks", side_effect=AssertionError("it scanned first")):
                code, _, errors = run("scan", self.project, "--output", place)
            self.assertEqual(code, 2)
            self.assertIn(message, errors)

    def test_a_fault_in_the_checker_says_so_without_quoting_anything(self):
        with mock.patch("data_hygiene.cli.scan", side_effect=TypeError("a line of the project")):
            code, _, errors = run("scan", self.project)
        self.assertEqual(code, 2)
        self.assertIn("the checker itself broke (TypeError at ", errors)
        self.assertNotIn("a line of the project", errors)


class Promises(unittest.TestCase):
    """What docs/security.md says."""

    def test_the_scanner_has_no_code_for_using_a_network(self):
        network = {
            "aiohttp", "asyncio", "ftplib", "http", "httpx", "imaplib", "poplib", "requests", "smtplib", "socket",
            "socketserver", "ssl", "telnetlib", "urllib", "urllib3", "webbrowser", "xmlrpc",
        }  # fmt: skip
        starts = []
        for path in (ROOT / "skills/data-hygiene/scripts").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    self.assertTrue(network.isdisjoint(alias.name.split(".")[0] for alias in node.names), path)
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    self.assertNotIn(node.module.split(".")[0], network, path)
                elif isinstance(node, ast.Call) and ast.unparse(node.func).startswith(("subprocess.", "os.system", "os.exec")):
                    starts.append(path.name)
        self.assertEqual(starts, ["project.py"])  # the one that starts git

    def test_a_project_cannot_hide_behind_its_settings_when_you_give_yours(self):
        with project({"a.py": FailOn.high, ".data-hygiene.toml": 'exclude = ["a.py"]\n'}) as folder:
            hidden, shown = run("scan", folder)[1], run("scan", folder, "--settings", os.devnull)[1]
        self.assertNotIn("REL-14", hidden)
        self.assertIn("1 file left out by the exclude setting", hidden)
        self.assertIn("REL-14", shown)


class MissingPackages(unittest.TestCase):
    def test_it_says_what_is_missing(self):
        self.assertEqual(needs.problem((3, 11), lambda name: True), "")
        self.assertIn("this is 3.9", needs.problem((3, 9), lambda name: True))
        self.assertEqual(needs.problem((3, 12), lambda name: None).split(",")[0], "sqlglot and PyYAML")
        self.assertEqual(needs.problem((3, 12), lambda name: name != "yaml").split(",")[0], "PyYAML")

    def test_it_stops_with_the_steps_to_set_it_up(self):
        start = ROOT / "skills/data-hygiene/scripts/hygiene.py"
        # -S leaves out installed packages, as in a Python that was never set up.
        done = subprocess.run([sys.executable, "-S", start, "scan", "."], capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stdout), (2, ""))
        self.assertIn("needs sqlglot and PyYAML", done.stderr)
        self.assertIn(f'-m pip install -r "{ROOT}/requirements.txt"', done.stderr)
        self.assertNotIn("Traceback", done.stderr)


class FailOn(unittest.TestCase):
    """--fail-on is for automatic checks, so what isn't known to be fine can't pass."""

    secret = 'DB_PASSWORD = "' + "kT9-vR2xQ7" + 'w"\n'
    high = "import requests\nrequests.get(url)\n"

    def test_it_fails_from_the_level_given(self):
        with project({"a.py": self.high}) as folder:
            self.assertEqual(run("scan", folder)[0], 0)
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)
            code, output, errors = run("scan", folder, "--fail-on", "high")
            self.assertEqual((code, run("report", folder, "--fail-on", "high")[0]), (1, 1))
            self.assertRegex(errors, r"failed by --fail-on high: \d high finding")
            self.assertIn("REL-14", output)
        with project({"a.py": self.secret}) as folder:
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 1)
            self.assertEqual(run("scan", folder, "--fail-on", "high")[0], 1)

    def test_a_dismissed_critical_finding_fails_until_a_person_confirms_it(self):
        exception = '[[exceptions]]\nrule = "GOV-01"\npath = "a.py"\nreason = "Not real"\n'
        with project({"a.py": self.secret}) as folder:
            mark = json.loads(run("scan", folder, "--format", "json")[1])["findings"][0]["id"]
            settings = folder / ".data-hygiene.toml"
            settings.write_text(exception, encoding="utf-8")
            code, _, errors = run("scan", folder, "--fail-on", "critical")
            self.assertEqual(code, 1)
            self.assertIn("1 dismissed finding that a person still has to confirm", errors)
            settings.write_text(f'{exception}id = "{mark}"\nconfirmed_by = "Sam"\n', encoding="utf-8")
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)

    def test_findings_already_in_a_baseline_do_not_fail(self):
        with project({"a.py": self.high}) as folder, tempfile.TemporaryDirectory() as other:
            saved = Path(other, "baseline.json")
            run("scan", folder, "--save-baseline", saved)
            self.assertEqual(run("scan", folder, "--baseline", saved, "--fail-on", "high")[0], 0)

    def test_a_broken_check_or_an_empty_project_cannot_pass(self):
        def broken(_):
            raise RuntimeError

        with project({"a.py": "x = 1\n"}) as folder:
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)
            with mock.patch.object(registry, "CHECKS", [(("REL-14",), broken)]):
                code, _, errors = run("scan", folder, "--fail-on", "critical")
            self.assertEqual(code, 1)
            self.assertIn("1 rule whose check broke", errors)
        with project({}) as folder:
            self.assertIn("no files were checked", run("scan", folder, "--fail-on", "critical")[2])


class WithoutAnAI(unittest.TestCase):
    """ai_review = false is for code that mustn't be shared with an AI service."""

    files = {**PROJECT, ".data-hygiene.toml": "ai_review = false\n"}

    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("CLAUDECODE", None)

    def test_the_steps_of_the_ai_review_are_refused(self):
        with project(self.files) as folder:
            for command in (("checklist",), ("report", "--review", "a.json"), ("trace", "--brief", "a.md")):
                code, output, errors = run(command[0], folder, *command[1:])
                self.assertEqual((code, output), (2, ""), command)
                self.assertIn("turn the AI review off", errors)
            code, output, _ = run("scan", folder)
        self.assertEqual(code, 0)
        self.assertIn("the project's settings turn it off", output)
        self.assertNotIn("ask Claude", output)

    def test_claude_code_is_not_shown_the_report(self):
        with project(self.files) as folder, tempfile.TemporaryDirectory() as other:
            os.environ["CLAUDECODE"] = "1"
            for command in ("scan", "report"):
                code, output, errors = run(command, folder)
                self.assertEqual((code, output), (2, ""))
                self.assertIn("--output FILE", errors)
            report = Path(other, "report.md")
            code, output, _ = run("scan", folder, "--format", "markdown", "--output", report)
            self.assertEqual(code, 0)
            self.assertNotIn("load.py", output)
            self.assertIn("load.py", report.read_text(encoding="utf-8"))

    def test_other_projects_are_not_affected(self):
        with project(PROJECT) as folder:
            os.environ["CLAUDECODE"] = "1"
            self.assertEqual(run("scan", folder)[0], 0)
            self.assertEqual(run("checklist", folder)[0], 0)


if __name__ == "__main__":
    unittest.main()
