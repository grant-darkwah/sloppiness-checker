"""Damaged files, missing packages, automatic checks and projects that mustn't be shared with an AI."""

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import GIT_SETTINGS, ROOT, commit, git, project, run

from data_hygiene import needs, scanner, settings
from data_hygiene.checks import registry
from data_hygiene.inputs import InputError
from data_hygiene.time_limit import time_limit
from data_hygiene.tracing import MAX_BRIEF_BYTES, read_brief

PROJECT = {"load.py": "import requests\nrequests.get(url)\n", "README.md": "# Orders\n\nLoads the orders.\n"}
REAL_REVIEW = "Documentation & completeness\nSloppiness Level 1\n-0.36 pts\nREADME.md:1 — too short\n"
START = ROOT / "skills/data-hygiene/scripts/hygiene.py"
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

    def saved(self, content):
        path = self.folder / "changed.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        return path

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
            "isn't a text file": b"\0", "it's nested too deeply": b"[" * 100_000 + b"]" * 100_000,
            "isn't a file made by": b"[1]",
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

    def test_a_word_document_damaged_anywhere_is_refused_or_read(self):
        markup = "<w:document><w:p><w:r><w:t>Submit the README &amp; tests.</w:t></w:r></w:p></w:document>"
        path = self.folder / "brief.docx"
        for kind in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with zipfile.ZipFile(path, "w", kind) as bundle:
                bundle.writestr("word/document.xml", markup)
                bundle.writestr("word/caf\u00e9.xml", "")
            whole = path.read_bytes()
            self.assertEqual(read_brief(path), "Submit the README & tests.")
            for place in range(len(whole)):
                path.write_bytes(whole[:place] + bytes([whole[place] ^ 0xFF]) + whole[place + 1 :])
                try:
                    read_brief(path)
                except InputError as error:
                    self.assertIn("brief.docx", str(error))

    def test_a_word_document_with_a_password_or_too_much_in_it_is_refused(self):
        path = self.folder / "brief.docx"
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("word/document.xml", "<w:p>Hi</w:p>")
        locked = bytearray(path.read_bytes())
        locked[6] |= 1  # the mark for "needs a password", in the file's own entry and in the list at the end
        locked[locked.index(b"PK\x01\x02") + 8] |= 1
        path.write_bytes(locked)
        with self.assertRaisesRegex(InputError, "without a password"):
            read_brief(path)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("word/document.xml", " " * (MAX_BRIEF_BYTES * 4 + 1))
        with self.assertRaisesRegex(InputError, "too large"):
            read_brief(path)

    def test_a_brief_with_no_text_is_refused(self):
        with zipfile.ZipFile(self.folder / "blank.docx", "w") as bundle:
            bundle.writestr("word/document.xml", "<w:p>Submit it</w:p>".encode("utf-16"))
        (self.folder / "blank.md").write_text("\n---\n", encoding="utf-8")
        for name in ("blank.docx", "blank.md"):
            code, _, errors = run("trace", self.project, "--brief", self.folder / name)
            self.assertEqual(code, 2, name)
            self.assertIn("no text that can be read", errors)

    def test_a_brief_or_settings_file_made_to_be_slow_is_not(self):
        with zipfile.ZipFile(self.folder / "slow.docx", "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("word/document.xml", "<w:p>" * 400_000 + "<" * 400_000 + "a</w:p>")
        with time_limit(20):
            read_brief(self.folder / "slow.docx")
        # Newer versions of Python refuse this one themselves, and the others are stopped by the time limit.
        slow = {"a.py": "x = 1\n", ".data-hygiene.toml": ".".join("a" * 200_000) + " = 1\n"}
        with project(slow) as folder, time_limit(20), mock.patch.object(settings, "SETTINGS_SECONDS", 0.2):
            code, _, errors = run("scan", folder)
        self.assertEqual(code, 2)
        self.assertIn(".data-hygiene.toml isn't a valid settings file", errors)

    def test_settings_that_take_too_long_to_read_are_refused(self):
        def endless(_):
            while True:
                pass

        limits = mock.patch.object(settings, "SETTINGS_SECONDS", 0.2), mock.patch.object(settings.tomllib, "loads", endless)
        with project({"a.py": "x = 1\n", ".data-hygiene.toml": "exclude = []\n"}) as folder, limits[0], limits[1]:
            code, _, errors = run("scan", folder)
        self.assertEqual(code, 2)
        self.assertIn("it took more than 0.2 seconds", errors)

    def test_what_is_wrong_with_a_claim_is_said(self):
        content = self.content("trace.json")
        first = content["requirements"][0]
        content["requirements"] = [
            "x", {**first, "evidence": ["x"]}, {**first, "status": "done"}, {**first, "note": ""},
            {**first, "evidence": [{"path": "load.py", "line": 1e400, "quote": "requests.get(url)"}]},
        ]  # fmt: skip
        output = run("trace", self.project, "--answers", self.saved(content))[1]
        for problem in (
            "requirement 1 isn't written the way", "requirement 2: its evidence isn't written the way",
            "requirement 3: 'done' isn't a valid status", "requirement 4: 'met' has no note", "requirement 5: ",
        ):  # fmt: skip
            self.assertIn(problem, output)

    def test_what_is_wrong_with_a_level_or_a_line_is_said(self):
        content = self.content("review.json")
        content["extra_findings"][0]["line"] = 1e400
        content["levels"] = {"Reproducibility": {"level": 9, "reason": "Bad"}, "Reliability": 5}
        output = run("report", self.project, "--lab-marks", "--review", self.saved(content), "--format", "json")[1]
        dropped = "\n".join(json.loads(output)["review_answers_dropped"])
        for problem in (
            "its line isn't a whole number", "level for 'Reproducibility': it needs a known name",
            "level for 'Reliability' isn't written the way",
        ):  # fmt: skip
            self.assertIn(problem, dropped)

    def test_a_place_that_cannot_be_written_is_refused_before_the_scan(self):
        for place, message in ((self.folder, "is a folder"), (self.folder / "none" / "a.md", "doesn't exist")):
            with mock.patch.object(scanner, "run_checks", side_effect=AssertionError("it scanned first")):
                code, _, errors = run("scan", self.project, "--output", place)
            self.assertEqual(code, 2)
            self.assertIn(message, errors)
        locked, folder = self.folder / "locked.md", self.folder / "locked"
        locked.write_text("mine", encoding="utf-8")
        folder.mkdir()
        locked.chmod(0o400)
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        with mock.patch.object(scanner, "run_checks", side_effect=AssertionError("it scanned first")):
            for target in (locked, folder / "report.md"):
                code, _, errors = run("scan", self.project, "--output", target)
                self.assertEqual(code, 2)
                self.assertIn("aren't allowed to change", errors)

    def test_a_name_given_twice_is_refused_because_one_would_be_lost(self):
        entry = '{"status": "problem", "note": "Seen", "findings": []}'
        fine = '{"status": "fine", "note": "Seen"}'
        for text in (
            f'{{"version": 1, "answers": {{"REL-14": {entry}, "REL-14": {fine}}}}}',
            '{"version": 1, "answers": {}, "extra_findings": [{"rule": "REL-14"}], "extra_findings": []}',
        ):
            path = self.folder / "twice.json"
            path.write_text(text, encoding="utf-8")
            code, _, errors = run("report", self.project, "--review", path)
            self.assertEqual(code, 2)
            self.assertIn("twice in the same place", errors)

    def test_a_misspelt_part_is_listed(self):
        for name, command in {"review.json": "report", "trace.json": "trace"}.items():
            content = self.content(name)
            content["extra_finding"] = [{"rule": "REL-14"}]
            option = "--review" if command == "report" else "--answers"
            output = run(command, self.project, option, self.saved(content))[1]
            self.assertIn("the part called 'extra_finding' isn't one the file asks for", output, name)

    def test_a_named_file_without_a_name_is_listed(self):
        content = self.content("trace.json")
        content["named_files"] = [{"nam": "README.md"}, "missing.md", None]
        output = run("trace", self.project, "--answers", self.saved(content))[1]
        self.assertIn("named file 1 isn't written the way", output)
        self.assertIn("named file 3 isn't written the way", output)
        self.assertIn("missing.md", output)

    def test_numbers_too_large_to_be_real_are_refused(self):
        real = self.folder / "real.md"
        for number in ("1" + "0" * 400, "1e400", "NaN", "9" * 5000):
            for name in ("expected_total", "worst_total"):
                text = json.dumps(self.content("grade.json"))
                path = self.folder / "large.json"
                path.write_text(re.sub(rf'("{name}": )[\d.-]+', rf"\g<1>{number}", text), encoding="utf-8")
                code, _, errors = run("train", real, "--grade", path)
                self.assertEqual(code, 2, number[:9])
                self.assertNotIn("the checker itself broke", errors)
                self.assertIn("large.json", errors)
        settings = self.folder / "large.toml"
        settings.write_text(f"exclude = {'9' * 5000}\n", encoding="utf-8")
        self.assertIn("a number in it is too long", run("scan", self.project, "--settings", settings)[2])
        long_line = self.folder / "long.md"
        long_line.write_text(REAL_REVIEW.replace(":1 ", f":{'9' * 5000} "), encoding="utf-8")
        self.assertEqual(run("train", long_line, "--grade", self.folder / "grade.json")[0], 0)

    def test_half_of_a_letter_can_still_be_written(self):
        content = self.content("grade.json")
        content["lab_marks"]["categories"][0]["name"] = "\ud800"
        written = self.folder / "compared.md"
        for more in ((), ("--output", written)):
            self.assertEqual(run("train", self.folder / "real.md", "--grade", self.saved(content), *more)[0], 0)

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
        self.assertEqual(set(starts), {"project.py"})  # it starts git, and nothing else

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

    def test_a_folder_that_an_uninstall_left_behind_is_not_a_package(self):
        self.assertTrue(needs.installed("yaml"))
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "leftover_package").mkdir()
            with mock.patch.object(sys, "path", [folder, *sys.path]):
                self.assertFalse(needs.installed("leftover_package"))
        self.assertFalse(needs.installed("not_there_at_all"))

    def test_it_stops_with_the_steps_to_set_it_up(self):
        # -S leaves out installed packages, as in a Python that was never set up.
        done = subprocess.run([sys.executable, "-S", START, "scan", "."], capture_output=True, text=True, check=False)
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

    def test_a_file_that_cannot_be_read_fails_unless_it_is_left_out(self):
        for name, data in {"load.py": self.high.encode("utf-16"), "deep.ipynb": b'{"cells": ' + b"[" * 100_000, "big.sql": b"-" * 2_000_001}.items():
            with project({"a.py": "x = 1\n"}) as folder:
                (folder / name).write_bytes(data)
                code, _, errors = run("scan", folder, "--fail-on", "critical")
                self.assertEqual(code, 1, name)
                self.assertIn(f"1 file that couldn't be read ({name})", errors)
                (folder / ".data-hygiene.toml").write_text(f'exclude = ["{name}"]\n', encoding="utf-8")
                self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0, name)

    def test_git_that_cannot_be_used_fails(self):
        with project({"a.py": "x = 1\n"}, commits=["feat: add"]) as folder:
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)
            with mock.patch.dict(os.environ, {"PATH": "/nowhere"}):
                code, output, errors = run("scan", folder, "--fail-on", "critical")
            self.assertEqual(code, 1)
            self.assertIn("git isn't installed", errors)
            self.assertIn("Part of the git history or file list: git isn't installed", output[:400])
            # Without this computer's own settings, because GitHub's machines trust folders of every owner.
            with mock.patch.dict(os.environ, {**GIT_SETTINGS, "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}):
                self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 1)
            git(folder, "config", "core.worktree", str(folder.parent))
            self.assertIn("its files are in another folder", run("scan", folder, "--fail-on", "critical")[2])

    def test_a_damaged_history_is_not_taken_for_a_new_project(self):
        cut_off = "ref: refs/heads/.invalid\n"  # what git leaves when a download stops halfway
        damage = [((), "HEAD", cut_off), (("feat: add",), "HEAD", cut_off)]
        damage += [(("feat: add",), "refs/heads/main", text) for text in ("nonsense\n", "1" * 40 + "\n")]
        for commits, name, text in damage:
            with self.subTest(file=name, commits=commits), project({"a.py": "x = 1\n"}) as folder:
                git(folder, "init", "-q", "-b", "main")
                for message in commits:
                    commit(folder, message)
                (folder / ".git" / name).write_text(text, encoding="utf-8")
                code, output, errors = run("scan", folder, "--fail-on", "critical")
                self.assertEqual(code, 1)
                self.assertIn("git couldn't be read", errors)
                self.assertIn("Part of the git history or file list", output[:400])
                if not commits:
                    self.assertIn("its download stopped halfway", errors)

    def test_a_folder_without_its_own_history_passes_and_says_so(self):
        with project({"etl/a.py": "x = 1\n"}, commits=["feat: add"]) as folder:
            code, output, _ = run("scan", folder / "etl", "--fail-on", "critical")
            self.assertEqual(code, 0)
            self.assertIn("only part of a git repository", output)
        with project({"a.py": "x = 1\n"}) as folder:
            git(folder, "init", "-q")  # and nothing committed yet
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)

    def test_a_possible_password_in_a_test_counts_as_high_when_dismissed_too(self):
        files = {"tests/test_a.py": f"{self.secret}\n\ndef test_a():\n    assert DB_PASSWORD\n"}
        with project(files) as folder:
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)
            exception = '[[exceptions]]\nrule = "GOV-01"\nreason = "Made up"\n'
            (folder / ".data-hygiene.toml").write_text(exception, encoding="utf-8")
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)
            self.assertEqual(run("scan", folder, "--fail-on", "high")[0], 1)

    def test_the_reason_comes_last_in_a_log(self):
        with project({"a.py": self.high}) as folder:
            command = [sys.executable, START, "scan", folder, "--fail-on", "high"]
            log = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False).stdout
        self.assertIn("failed by --fail-on high", log.strip().splitlines()[-1])


class HostileProjects(unittest.TestCase):
    def test_a_file_nested_too_deeply_affects_only_itself(self):
        files = {
            "deep.ipynb": '{"cells": ' + "[" * 100_000, "minus.py": "x = " + "-" * 20_000 + "1\n",
            "chain.py": "x = a" + ".b()" * 1_000 + "\n", "load.py": FailOn.high,
        }  # fmt: skip
        with project(files) as folder:
            found = json.loads(run("scan", folder, "--format", "json")[1])
        self.assertEqual(found["left_out"]["unread"], {"deep.ipynb": "the notebook is damaged"})
        self.assertFalse([why for why in found["not_checked"].values() if "failed" in why])
        self.assertIn("load.py", {entry["path"] for entry in found["findings"] if entry["rule"] == "REL-14"})
        unreadable = {entry["path"] for entry in found["findings"] if "Python can't read this file" in entry["message"]}
        self.assertEqual(unreadable, {"minus.py", "chain.py"})

    def test_a_long_chain_of_calls_is_still_read(self):
        columns = "".join(f'.withColumn("c{number}", f(x))' for number in range(120))
        with project({"load.py": f"import requests\ntable = spark.read{columns}\nrequests.get(url)\n"}) as folder:
            found = json.loads(run("scan", folder, "--format", "json")[1])
        self.assertIn("REL-14", {entry["rule"] for entry in found["findings"]})
        self.assertFalse([why for why in found["not_checked"].values() if "failed" in why])

    def test_a_check_that_never_ends_is_stopped_and_listed(self):
        def endless(_):
            while True:
                pass

        only = mock.patch.multiple(registry, CHECK_SECONDS=0.2, CHECKS=[(("REL-14",), endless)])
        with project({"a.py": "x = 1\n"}) as folder, only:
            found = json.loads(run("scan", folder, "--format", "json")[1])
        self.assertIn("it took more than 0.2 seconds", found["not_checked"]["REL-14"])

    def test_links_that_never_close_are_not_slow(self):
        text = "# A\n\n" + "[a](" * 50_000 + "\n" + "[" * 50_000 + "\n"
        with project({"README.md": text}) as folder, mock.patch.object(registry, "CHECK_SECONDS", 30):
            found = json.loads(run("scan", folder, "--format", "json")[1])
        self.assertFalse([why for why in found["not_checked"].values() if "failed" in why])

    def test_a_settings_file_that_is_a_link_is_refused(self):
        with tempfile.TemporaryDirectory() as other, project({"a.py": "x = 1\n"}) as folder:
            Path(other, "mine.toml").write_text('exclude = ["a.py"]\n', encoding="utf-8")
            for target in (Path(other, "mine.toml"), Path("/dev/zero"), Path(other, "missing")):
                (folder / ".data-hygiene.toml").unlink(missing_ok=True)
                (folder / ".data-hygiene.toml").symlink_to(target)
                code, _, errors = run("scan", folder)
                self.assertEqual(code, 2, target)
                self.assertIn("isn't read", errors)

    def test_git_settings_cannot_hide_an_old_password(self):
        with project({"a.py": FailOn.secret}, commits=["feat: add"]) as folder:
            (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
            git(folder, "commit", "-qam", "fix: read it from .env")
            newest = subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, capture_output=True, text=True, check=True).stdout
            git(folder, "config", "core.bigFileThreshold", "1")
            (folder / ".git/info").mkdir(exist_ok=True)
            (folder / ".git/info/grafts").write_text(newest, encoding="utf-8")
            output = run("scan", folder)[1]
        self.assertIn("in the git history", output)

    def test_a_confirmation_is_shown_near_the_top_with_the_name(self):
        exception = '[[exceptions]]\nrule = "GOV-01"\nreason = "Not real"\nid = "{}"\nconfirmed_by = "{}"\n'
        with project({"a.py": FailOn.secret}) as folder:
            mark = json.loads(run("scan", folder, "--format", "json")[1])["findings"][0]["id"]
            settings = folder / ".data-hygiene.toml"
            settings.write_text(exception.format(mark, "Sam"), encoding="utf-8")
            self.assertIn("1 serious finding that Sam confirmed as harmless", run("scan", folder)[1][:300])
            settings.write_text(exception.format(mark, "\u3164"), encoding="utf-8")
            code, _, errors = run("scan", folder)
        self.assertEqual(code, 2)
        self.assertIn("without a name", errors)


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
                self.assertIn("The AI review is off for this project", errors)
            code, output, _ = run("scan", folder)
        self.assertEqual(code, 0)
        self.assertIn("Anything that needs an AI review, because .data-hygiene.toml says", output[:300])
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

    def test_it_covers_the_folders_inside_and_around(self):
        os.environ["CLAUDECODE"] = "1"
        files = {"etl/load.py": "x = 1\n", "README.md": "# Orders\n", ".data-hygiene.toml": "ai_review = false\n"}
        with project(files, commits=["feat: add"]) as folder:
            for command in ("scan", "checklist"):
                self.assertEqual(run(command, folder / "etl")[0], 2, command)
            self.assertIn("No. ../.data-hygiene.toml says ai_review = false", run("allowed", folder / "etl")[1])
        with project({"load.py": "x = 1\n", "etl/.data-hygiene.toml": "ai_review = false\n"}) as folder:
            self.assertEqual(run("checklist", folder)[0], 2)
            self.assertIn("No. etl/.data-hygiene.toml says", run("allowed", folder)[1])

    def test_other_settings_cannot_undo_it(self):
        with project(self.files) as folder:
            self.assertEqual(run("checklist", folder, "--settings", os.devnull)[0], 2)
        with project({"a.py": "x = 1\n", "etl/.data-hygiene.toml": "ai_review = false\nexclude = [\n"}) as folder:
            self.assertIn("No. etl/.data-hygiene.toml can't be read", run("allowed", folder)[1])

    def test_a_person_still_hears_what_needs_confirming(self):
        exception = '[[exceptions]]\nrule = "GOV-01"\nreason = "Not real"\n'
        files = {"a.py": FailOn.secret, ".data-hygiene.toml": f"ai_review = false\n{exception}"}
        with project(files) as folder, tempfile.TemporaryDirectory() as other:
            said = run("scan", folder, "--output", Path(other, "a.md"))[1]
        self.assertIn("1 dismissed finding for a person to confirm", said)

    def test_other_projects_are_not_affected(self):
        with project(PROJECT) as folder:
            self.assertIn("Yes.", run("allowed", folder)[1])
            os.environ["CLAUDECODE"] = "1"
            self.assertEqual(run("scan", folder)[0], 0)
            self.assertEqual(run("checklist", folder)[0], 0)


if __name__ == "__main__":
    unittest.main()
