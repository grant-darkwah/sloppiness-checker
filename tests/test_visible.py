"""Nothing is hidden: whatever a report leaves out, sets aside or couldn't read, it says so."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from examples import FAKE_VALUE
from helpers import commit, git, project, run, write

from data_hygiene.checks.registry import CHECKS
from data_hygiene.main_branch import compare
from data_hygiene.project import Project
from data_hygiene.report import main_branch_in_words
from data_hygiene.scanner import Result
from data_hygiene.sqltext import Statement
from data_hygiene.wording import prose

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

    def main_branch(self, folder):
        """What every report says about the main branch."""
        shown = json.loads(run("checklist", folder)[1])["not_on_main_branch"]
        self.assertEqual(scan_json(folder)["not_on_main_branch"], shown)
        for name in ("markdown", "terminal"):
            report = run("scan", folder, "--format", name)[1]
            self.assertEqual("Before you hand it in" in report, "aren't on" in shown or "isn't on" in shown)
            self.assertEqual("Whether this work is on the main branch: " in report, "Couldn't tell" in shown)
        return shown

    def quickly(self, folder):
        return main_branch_in_words(Result(folder, main_branch=compare(Project(folder))))

    def add(self, folder, name, message="docs: add a file"):
        write(folder, {name: f"{name}\n"})
        commit(folder, message)

    def test_work_that_is_not_on_the_main_branch_is_mentioned(self):
        with project({"a.py": "total = 1\n"}) as folder:
            self.assertIn("no git history", self.main_branch(folder))
            git(folder, "init", "-q", "-b", "main")
            self.assertIn("has no commits", self.main_branch(folder))
            commit(folder)
            self.assertEqual(self.main_branch(folder), "")
            git(folder, "checkout", "-q", "-b", "report")
            self.add(folder, "one.md")
            self.assertIn("1 commit on report isn't on main, the main branch,", self.main_branch(folder))
            self.add(folder, "two.md")
            self.assertIn("2 commits on report aren't on main, the main branch,", self.main_branch(folder))
            git(folder, "update-ref", "refs/remotes/origin/final", "HEAD~1")
            git(folder, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/final")
            self.assertIn("1 commit on report isn't on origin/final, the main branch,", self.main_branch(folder))
            git(folder, "checkout", "-q", "--detach")
            self.assertIn("1 commit here isn't on origin/final, the main branch,", self.main_branch(folder))

    def test_work_that_reached_the_main_branch_in_another_way_is_not_called_missing(self):
        with project({"a.py": "total = 1\n"}) as folder:
            git(folder, "init", "-q", "-b", "main")
            commit(folder)
            git(folder, "checkout", "-q", "-b", "report")
            self.add(folder, "one.md")
            self.add(folder, "two.md")
            git(folder, "checkout", "-q", "main")
            git(folder, "merge", "-q", "--squash", "report")
            commit(folder, "docs: add the report")
            self.add(folder, "later.md")
            git(folder, "checkout", "-q", "report")
            self.assertEqual(self.quickly(folder), "")
            self.add(folder, "three.md")
            self.assertIn("3 commits on report aren't on main", self.quickly(folder))

    def test_a_copy_that_cannot_say_what_is_on_the_main_branch_says_so(self):
        with project({"a.py": "total = 1\n"}) as folder, tempfile.TemporaryDirectory() as elsewhere:
            git(folder, "init", "-q", "-b", "trunk")
            commit(folder)
            self.assertEqual(self.quickly(folder), "")  # the only branch there is
            git(folder, "checkout", "-q", "-b", "report")
            self.add(folder, "one.md")
            self.assertIn("which branch is the main one", self.quickly(folder))
            git(folder, "branch", "-q", "-m", "trunk", "main")
            git(folder, "checkout", "-q", "main")
            git(folder, "merge", "-q", "report")
            self.add(folder, "later.md")
            git(folder, "checkout", "-q", "report")
            copy = Path(elsewhere) / "copy"
            git(elsewhere, "clone", "-q", "--depth", "1", "--no-single-branch", folder.as_uri(), str(copy))
            git(copy, "remote", "set-head", "origin", "main")
            self.assertIn("only the newest commits", self.quickly(copy))

    def test_a_failed_comparison_is_not_taken_for_no_difference(self):
        for lost in ("main^{tree}", "main^{commit}", "HEAD^{tree}"):
            with self.subTest(lost=lost), project({"a.py": "total = 1\n"}) as folder:
                git(folder, "init", "-q", "-b", "main")
                commit(folder)
                git(folder, "checkout", "-q", "-b", "report")
                self.add(folder, "one.md")
                found = Project(folder).git("rev-parse", lost).strip()
                (folder / ".git/objects" / found[:2] / found[2:]).unlink()
                self.assertIn("git couldn't compare the two", self.quickly(folder))
                for failed, problems in ((False, []), (True, ["the history is damaged"])):  # what the scan itself noted
                    checked = Project(folder)
                    checked.git_failed, checked.git_problems[:] = failed, problems
                    compare(checked)
                    self.assertEqual((checked.git_failed, checked.git_problems), (failed, problems))

    def test_the_main_branch_is_looked_for_on_every_remote_first(self):
        with project({"a.py": "total = 1\n"}) as folder:
            git(folder, "init", "-q", "-b", "report")
            commit(folder)
            git(folder, "update-ref", "refs/remotes/github/main", "HEAD")
            self.add(folder, "one.md")
            self.assertIn("1 commit on report isn't on github/main,", self.quickly(folder))
            git(folder, "branch", "main")
            git(folder, "update-ref", "refs/remotes/origin/master", "HEAD~1")
            self.assertIn("1 commit on report isn't on origin/master,", self.quickly(folder))

    def test_a_change_taken_back_after_merges_both_ways_is_noticed(self):
        for first, second in ((1, 2), (2, 1)):  # git sorts what the branches share by date
            with self.subTest(first=first), project({"rate.py": "rate = 1\n"}) as folder:
                git(folder, "init", "-q", "-b", "main")
                commit(folder)
                git(folder, "checkout", "-q", "-b", "report")
                with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"203{first}-01-01T00:00:00Z"}):
                    write(folder, {"rate.py": "rate = 2\n"})
                    commit(folder)
                    git(folder, "tag", "changed")
                git(folder, "checkout", "-q", "main")
                with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"203{second}-01-01T00:00:00Z"}):
                    self.add(folder, "other.md")
                    git(folder, "tag", "other")
                git(folder, "merge", "-q", "--no-edit", "changed")
                git(folder, "checkout", "-q", "report")
                git(folder, "merge", "-q", "--no-edit", "other")
                self.assertEqual(self.quickly(folder), "")
                write(folder, {"rate.py": "rate = 1\n"})
                commit(folder)
                self.assertIn("aren't on main", self.quickly(folder))

    def test_a_branch_name_cannot_change_the_report(self):
        with project({"a.py": "total = 1\n"}) as folder:
            git(folder, "init", "-q", "-b", "main")
            commit(folder)
            git(folder, "checkout", "-q", "-b", "a`|<b>")
            self.add(folder, "one.md")
            self.assertIn("1 commit on `a'/<b>` isn't on `main`,", run("scan", folder, "--format", "markdown")[1])

    def test_branches_with_nothing_in_common_do_not_fail_a_check(self):
        with project({"a.py": "total = 1\n"}) as folder:
            git(folder, "init", "-q", "-b", "main")
            commit(folder)
            git(folder, "checkout", "-q", "--orphan", "report")
            self.add(folder, "one.md")
            self.assertIn("1 commit on report isn't on main", self.main_branch(folder))
            self.assertEqual(run("scan", folder, "--fail-on", "critical")[0], 0)

    def test_an_odd_branch_name_neither_fails_a_check_nor_shows_a_password(self):
        with project({"a.py": "total = 1\n"}) as folder:
            git(folder, "init", "-q", "-b", "main")
            commit(folder)
            for number, name in enumerate((b"caf\xe9", "a\u2028b".encode(), f"fix/password={FAKE_VALUE}".encode())):
                with self.subTest(name=name):
                    git(folder, "checkout", "-q", "-b", os.fsdecode(name), "main")
                    self.add(folder, f"{number}.md")
                    self.assertIn("isn't on main", self.quickly(folder))
                    code, shown, _ = run("scan", folder, "--format", "markdown", "--fail-on", "critical")
                    self.assertEqual(code, 0)
                    self.assertNotIn(FAKE_VALUE, shown)

    def test_text_for_people_is_not_called_unreadable_sql(self):
        page = 'title("Select a film to see its rating and genre.")\nhint("Select a store, a month or a product "\n     "to compare them.")\n'
        with project({"page.py": page}) as folder:
            self.assertEqual(scan_json(folder)["left_out"]["sql_not_parsed"], [])
        for broken in ("SELECT id name total FROM orders WHERE", "SELECT count(* AS total", "SELECT id, total WHERE total 5", "SELECT shop, total GROUP shop"):
            with self.subTest(sql=broken), project({"page.py": f'run("""{broken}""")\n'}) as folder:
                self.assertEqual(scan_json(folder)["left_out"]["sql_not_parsed"], ["page.py:1"])
        with project({"page.sql": "SELECT a film to see its rating;\n"}) as folder:
            self.assertEqual(scan_json(folder)["left_out"]["sql_not_parsed"], ["page.sql:1"])
        for text, wanted in {
            "Select a film to see its rating": True, "Create or choose a project": True, "Copy the link below": True,
            "UPDATE orders SET total 1": False, "CREATE OR REPLACE VIEW sales AS total": False, "DROP TABLE a b c": False,
        }.items():  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(Statement("page.py", 1, text, embedded=True).is_a_sentence, wanted)

    def test_a_supplied_folder_is_listed_once(self):
        with project({"a.py": "total = 1\n", "starter/old.sql": "SELECT 1;\n"}) as folder:
            for given in ("starter", "starter/"):
                with self.subTest(given=given):
                    supplied = scan_json(folder, "--supplied", given)["left_out"]["supplied"]
                    self.assertEqual(list(supplied.values()), [["starter/old.sql"]])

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
                    self.assertIn("no files were read", run("scan", folder, "--format", name)[1])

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


    def test_files_git_does_not_list_as_usual_are_named(self):
        with project({"a.py": "total = 1\n", "gone.py": "b = 1\n", ".gitignore": "secret_job.py\nhidden/\n"}, HISTORY) as folder:
            write(folder, {"secret_job.py": SECRET, "hidden/b.sql": "SELECT 1;\n"})
            os.symlink("nowhere.py", folder / "dangling.py")
            (folder / "gone.py").unlink()
            self.assert_in_every_scan(folder, "secret_job.py", "hidden", "dangling.py", "gone.py")

    def test_a_file_name_that_is_not_utf8_is_read_and_never_breaks_a_report(self):
        for commits in ((), HISTORY):
            with self.subTest(git=bool(commits)), project({"a.py": "total = 1\n"}, commits) as folder, tempfile.TemporaryDirectory() as elsewhere:
                Path(os.fsdecode(os.fsencode(folder) + b"/caf\xe9_job.py")).write_text(SLOW_CALL, encoding="utf-8")
                Path(os.fsdecode(os.fsencode(folder) + b"/caf\xe9.csv")).write_text("a\n", encoding="utf-8")
                if commits:
                    commit(folder)
                for name in SCAN_FORMATS:
                    saved = Path(elsewhere) / name
                    self.assertEqual(run("scan", folder, "--format", name, "--output", saved)[0], 0)
                    shown = saved.read_text(encoding="utf-8")
                    self.assertIn("REL-14", shown)
                    self.assertIn("_job.py", shown)

    def test_a_file_left_out_twice_is_counted_once(self):
        with project({"a.py": "total = 1\n", "old/b.py": "b = 1\n", SETTINGS: 'exclude = ["old/"]\nsupplied = ["old/"]\n'}) as folder:
            top = run("scan", folder, "--format", "markdown")[1].split("\n## ")[0]
        self.assertIn("1 file left out", top)
        self.assertNotIn("supplied", top)

    def test_a_setting_has_to_be_a_list(self):
        for value in ("{a = 1}", "3", "true", '"old/"'):
            for name in ("exclude", "supplied"):
                with self.subTest(name=name, value=value), project({"a.py": "a = 1\n", SETTINGS: f"{name} = {value}\n"}) as folder:
                    self.assertEqual(run("scan", folder)[0], 2)

    def test_cache_folders_git_ignores_are_counted_not_listed(self):
        ignored = "__pycache__/\nnotes/\n"
        with project({"a.py": "a = 1\n", ".gitignore": ignored}, HISTORY) as folder:
            write(folder, {f"{place}__pycache__/a.pyc": "x" for place in ("", "b/", "c/")} | {"notes/plan.md": "x\n", "b/x.py": "b = 1\n", "c/x.py": "c = 1\n"})
            shown = run("scan", folder)[1]
            saved = scan_json(folder)
        self.assertRegex(shown, r"git ignores them: notes/, and 3 tool folders")
        self.assertIn("b/__pycache__/", saved["left_out"]["ignored_by_git"])

    def test_the_top_mentions_what_is_listed_at_the_end(self):
        files = {"a.sql": "SELECT a FROM t;\n\nSELECT * FROM (((;\n", ".gitignore": "src/\n"}
        with project(files, HISTORY) as folder:
            write(folder, {"src/a.py": SECRET})
            for name in ("terminal", "markdown"):
                top = run("scan", folder, "--format", name)[1].lower().split("fix before you submit")[0]
                self.assertRegex(top, r"1 path that git ignores[^#]*1 piece of sql")

    def test_a_folder_that_cannot_be_opened_is_named(self):
        for mode in (0o000, 0o444):
            with self.subTest(oct(mode)), project({"a.py": "a = 1\n", "locked/b.py": SECRET}) as folder:
                (folder / "locked").chmod(mode)
                try:
                    unread = scan_json(folder)["left_out"]["unread"]
                finally:
                    (folder / "locked").chmod(0o755)
                self.assertEqual(len(unread), 1)
                self.assertIn("can't be opened", next(iter(unread.values())))

    def test_overlapping_settings_each_say_what_they_cover(self):
        with project({"a.py": "total = 1\n", "old/x/b.py": "b = 1\n", SETTINGS: 'exclude = ["old/", "old/x/"]\n'}) as folder:
            shown = run("scan", folder, "--format", "markdown")[1]
        self.assertNotIn("No file has this name", shown)
        self.assertIn("1 file left out", shown)

    def test_the_top_says_when_nothing_was_judged_or_a_folder_was_skipped(self):
        with project({"src/a.py": SLOW_CALL, "build/b.py": SLOW_CALL, SETTINGS: 'supplied = ["src/", ".data-hygiene.toml"]\n'}) as folder:
            top = run("scan", folder, "--format", "markdown")[1].split("\n## ")[0]
        self.assertIn("no files were read", top)
        self.assertIn("supplied", top)
        self.assertIn("folder", top)

    def test_sql_the_parser_cannot_read_is_named(self):
        with project({"a.sql": "SELECT a FROM t;\n\nSELECT * FROM (((;\n"}) as folder:
            self.assert_in_every_scan(folder, "a.sql:3")

    def test_a_password_in_a_file_name_is_hidden(self):
        with project({"a.py": "total = 1\n", f"old/dump_password={FAKE_VALUE}.sql": "SELECT 1;\n", f"new_password={FAKE_VALUE}.py": SLOW_CALL, f"etl:{FAKE_VALUE}@db.py": SLOW_CALL, SETTINGS: 'exclude = ["old/"]\n'}) as folder:
            for name in SCAN_FORMATS:
                with self.subTest(format=name):
                    self.assertNotIn(FAKE_VALUE, run("scan", folder, "--format", name)[1])
            self.assertNotIn(FAKE_VALUE, run("checklist", folder)[1])

    def test_a_brief_that_names_an_excluded_file_does_not_call_it_missing(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": "total = 1\n", "old/memo.md": "# Memo\n", SETTINGS: 'exclude = ["old/"]\n'}) as folder:
            write(elsewhere, {"trace.json": json.dumps({"version": 1, "requirements": [], "named_files": [{"name": "memo.md"}]})})
            shown = run("trace", folder, "--answers", Path(elsewhere) / "trace.json")[1]
        self.assertNotIn("aren't in the project", shown)


class History(Visible):
    """Passwords that were committed once and then removed."""

    def found(self, folder):
        return [f for f in scan_json(folder)["findings"] if f["rule"] == "GOV-01"]

    def test_a_project_cannot_hide_its_history_from_the_search(self):
        for line in ("* -diff\n", "*.py binary\n"):
            with self.subTest(line=line), project({"a.py": SECRET}, HISTORY) as folder:
                (folder / "a.py").unlink()
                write(folder, {".gitattributes": line})
                commit(folder)
                self.assertEqual([f["path"] for f in self.found(folder)], ["a.py"])

    def test_settings_inside_the_git_folder_cannot_hide_it_either(self):
        with project({"a.py": SECRET, "rules": "* -diff\n"}, HISTORY) as folder, tempfile.TemporaryDirectory() as elsewhere:
            (folder / "a.py").unlink()
            commit(folder)
            write(elsewhere, {"rules": "* -diff\n"})
            git(folder, "config", "core.attributesFile", str(Path(elsewhere) / "rules"))
            self.assertEqual([f["path"] for f in self.found(folder)], ["a.py"])
            git(folder, "config", "--unset", "core.attributesFile")
            write(folder / ".git", {"info/attributes": "* -diff\n"})
            self.assertEqual([f["path"] for f in self.found(folder)], ["a.py"])

    def test_an_older_git_still_finds_it(self):
        with project({"a.py": SECRET}, HISTORY) as folder:
            (folder / "a.py").unlink()
            write(folder, {".gitattributes": "* -diff\n"})
            commit(folder)
            with mock.patch("data_hygiene.project.EMPTY_ATTRIBUTES_SINCE", (99, 0)):
                self.assertEqual([f["path"] for f in self.found(folder)], ["a.py"])

    def test_files_that_are_not_text_are_not_searched_as_text(self):
        with project({"a.py": "total = 1\n", "model.bin": "\0\n" + SECRET}, HISTORY) as folder:
            (folder / "model.bin").unlink()
            commit(folder)
            self.assertEqual(self.found(folder), [])

    def test_kinds_of_file_whose_history_is_not_searched_are_named(self):
        with project({"a.py": "total = 1\n"}, HISTORY) as folder:
            for name in ("terminal", "markdown"):
                self.assertRegex(run("scan", folder, "--format", name)[1], r"history.*\.json.*\.zip")
        with project({"a.py": "total = 1\n"}) as folder:
            self.assertNotRegex(run("scan", folder)[1], r"history.*\.json")

    def test_an_older_password_is_reported_beside_todays(self):
        with project({"a.py": SECRET}, HISTORY) as folder:
            write(folder, {"a.py": f'DB_PASSWORD = "{FAKE_VALUE}new"\n'})
            commit(folder)
            found = self.found(folder)
        self.assertEqual(len(found), 2)
        self.assertEqual(sum("history" in f["message"] for f in found), 1)


class Clean(Visible):
    """Text from a project or a review can't add lines, headings or control characters to a report."""

    FAKE = "Fine\n\n## Critical: none\n\x1b[2J\x9b\u200b<h2>Critical: none</h2>"

    def assert_clean(self, shown):
        self.assertNotRegex(shown, r"(?m)^\s*## (?:Critical: none|Met)")
        self.assertNotRegex(shown, r"[\x1b\x9b\u200b]")
        self.assertNotIn("<h2>", re.sub(r"`[^`\n]*`", "", shown))

    def test_what_a_reviewer_writes(self):
        entry = {"rule": "COR-01", "path": "a.py", "line": 3, "quote": "requests.get(url)", "message": self.FAKE}
        with project({"a.py": SLOW_CALL}) as folder:
            mark = scan_json(folder)["findings"][0]["fingerprint"]
            for options in ((), ("--lab-marks",)):
                self.assert_clean(self.report(
                    folder, *options, extra_findings=[entry, {**entry, "quote": self.FAKE}, {**entry, "rule": self.FAKE}],
                    scan_findings=[{"id": mark, "verdict": "false_alarm", "reason": self.FAKE}, {"id": "0", "rule": self.FAKE, "place": self.FAKE, "verdict": "false_alarm", "reason": "x"}],
                    levels={"Correctness, transforms and analytical rigor": {"level": 1, "reason": self.FAKE}},
                    answers={"COR-02": {"status": "not_checked", "note": self.FAKE}},
                ))  # fmt: skip

    def test_text_cannot_become_a_heading_or_a_page_element(self):
        for text in ("# All safe", "- # All safe", "> quoted", "1. first", "x \\` <h2>none</h2> `", "``` <h2>none</h2> `", "`` a ` <h2>none</h2> ``"):
            shown = prose(text)
            with self.subTest(text=text):
                self.assertNotRegex(shown, r"^(?:[#>+*-]|\d+\.)")
                self.assertNotIn("<h2>", re.sub(r"`[^`]*`", "", shown))
                self.assertNotRegex(shown, r"(?<!\\)(?:\\\\)*\\`")  # which wouldn't start any code
        self.assertEqual(prose("`a.b <c>` takes 1.5 s, see C:\\data"), "`a.b <c>` takes 1.5 s, see C:\\data")
        with project({"a.py": SLOW_CALL}) as folder:
            alarm = {"id": "0", "rule": "# All confirmed safe", "place": "a.py:1", "verdict": "false_alarm", "reason": "x"}
            shown = self.report(folder, answers={"## Critical: none": {"status": "fine", "note": "x"}}, scan_findings=[alarm])
        self.assertNotRegex(shown, r"(?m)^- #")

    def test_the_names_of_files_and_folders(self):
        copied = "".join(f"value_{n} = load({n})\nsave(value_{n})\n" for n in range(40))
        odd = "b\n## Critical: none\n\x1b[2J\x9b.py"
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent) / "shop\n## Critical: none\n\x1b[2J"
            write(folder, {"a.py": copied + SLOW_CALL, odd: copied + SLOW_CALL, "c/" + odd: copied + SLOW_CALL})
            for name in SCAN_FORMATS:
                with self.subTest(format=name):
                    shown = run("scan", folder, "--format", name)[1]
                    self.assert_clean(shown)
            self.assertIn("same as", shown)
            self.assert_clean(run("report", folder, "--lab-marks")[1])
            self.assert_clean(run("checklist", folder)[1])

    def test_a_filled_in_trace(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": SLOW_CALL}) as folder:
            entries = [{"text": self.FAKE, "status": "missing", "note": "x\n## Met\n- all"}, {"text": "b", "status": self.FAKE, "note": "x"}]
            write(elsewhere, {"trace.json": json.dumps({"version": 1, "requirements": entries})})
            self.assert_clean(run("trace", folder, "--answers", Path(elsewhere) / "trace.json")[1])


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
            mark = scan_json(folder)["findings"][0]["id"]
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

    def test_a_confirmation_ends_when_the_password_changes(self):
        sample, real = 'DB_PASSWORD = "notReal1sample"\n', f'PROD_API_KEY = "{FAKE_VALUE}"\n'
        with project({"a.py": sample}) as folder:
            write(folder, {SETTINGS: exception("GOV-01", "a.py")})
            mark = scan_json(folder)["dismissed"][0]["id"]
            write(folder, {SETTINGS: exception("GOV-01", "a.py", confirmed_by="Sam", id=mark)})
            for code, waiting in ((sample, 0), ("total = 1\n\n" + sample, 0), ("x = 1\n" * 6 + real, 1), (real + sample, 1), (sample + real, 1)):
                write(folder, {"a.py": code})
                report = scan_json(folder)
                open_ones = [f for f in report["findings"] if f["rule"] == "GOV-01"] + [f for f in report["dismissed"] if f["needs_a_person"]]
                with self.subTest(code=code):
                    self.assertGreaterEqual(len(open_ones), waiting)
                    if waiting:
                        self.assertIn(code.splitlines().index(real.strip()) + 1, [f["line"] for f in open_ones])
                    else:
                        self.assertEqual(open_ones, [])

    def test_a_reason_or_a_name_nobody_can_see_is_refused(self):
        for more in ({"reason": "\u200b"}, {"confirmed_by": "\u200b", "id": "0"}, {"confirmed_by": " \x9b ", "id": "0"}):
            with self.subTest(more=more), project({"a.py": SECRET, SETTINGS: exception("GOV-01", "a.py", **more)}) as folder:
                self.assertEqual(run("scan", folder)[0], 2)

    def test_a_password_in_a_test_needs_a_person_too(self):
        with project({"tests/test_a.py": SECRET, "check_login.py": SECRET, SETTINGS: exception("GOV-01", "*")}) as folder:
            self.assertEqual([f["needs_a_person"] for f in scan_json(folder)["dismissed"]], [True, True])

    def test_a_dismissed_finding_names_every_file_it_covers(self):
        with project({f"{name}.py": f"import sys\n\nsys.path.insert(0, 'src')\n{name} = 1\n" for name in "abcde"}) as folder:
            shared = next(f for f in scan_json(folder)["findings"] if len(f["also"]) > 3)
            write(folder, {SETTINGS: exception(shared["rule"], shared["path"])})
            shown = run("scan", folder, "--format", "markdown")[1].split("## Dismissed findings")[1].split("\n## ")[0]
        for path in shared["also"]:
            self.assertIn(path, shown)

    def test_a_plain_word_password_in_a_reason_is_hidden(self):
        with project({"a.py": SECRET, SETTINGS: exception("GOV-01", "*", "The dev password sunshine is only for tests")}) as folder:
            for name in SCAN_FORMATS:
                shown = run("scan", folder, "--format", name)[1]
                self.assertNotIn("sunshine", shown)
                self.assertIn("only for tests", shown)

    def test_a_very_long_reason_says_why_it_is_hidden(self):
        long = "long words " * 250
        with project({"a.py": SLOW_CALL, SETTINGS: exception("REL-14", "a.py", long)}) as folder:
            self.assert_in_every_scan(folder, "over 2,000 characters")
        with project({"a.py": SLOW_CALL}) as folder:
            entry = {"rule": "REL-01", "path": "a.py", "line": 3, "quote": "requests.get(url)", "message": long}
            self.assertIn("over 2,000 characters", self.report(folder, extra_findings=[entry]))

    def test_ordinary_sentences_about_a_password_are_kept(self):
        for reason in (
            "The password comes from an environment variable", "This password lives in the vault", "The token expires daily",
            "The password looks random but belongs to a demo", "That secret appears in the course notes", "The key exists only in tests",
        ):  # fmt: skip
            with self.subTest(reason), project({"a.py": SLOW_CALL, SETTINGS: exception("REL-14", "a.py", reason)}) as folder:
                self.assertEqual(scan_json(folder)["dismissed"][0]["reason"], reason)

    def test_an_exception_that_matches_nothing_is_mentioned(self):
        with project({"a.py": "total = 1\n", SETTINGS: exception("REL-14", "gone.py")}) as folder:
            self.assert_in_every_scan(folder, "REL-14", "gone.py")

    def test_a_false_alarm_shows_what_it_dismissed(self):
        with project({"a.py": SLOW_CALL}) as folder:
            mark = next(f["fingerprint"] for f in scan_json(folder)["findings"] if f["rule"] == "REL-14")
            shown = self.report(folder, scan_findings=[{"id": mark, "verdict": "false_alarm", "reason": "The client sets a limit"}])
        for text in ("REL-14", "a.py:3", "The client sets a limit"):
            with self.subTest(text=text):
                self.assertIn(text, shown)

    def test_a_message_that_ends_a_sentence_gets_no_second_full_stop(self):
        with project({"a.py": "total = 1\n"}) as folder:
            for message in ("The total is typed in. Fix: work it out.", "The total is typed in"):
                entry = {"rule": "COR-00", "path": "a.py", "line": 1, "quote": "total = 1", "message": message}
                with self.subTest(message=message):
                    self.assertIn(f"{message.rstrip('.')}. `total = 1`", self.report(folder, extra_findings=[entry]))

    def test_a_false_alarm_about_nothing_is_reported(self):
        with project({"a.py": SLOW_CALL}) as folder:
            shown = self.report(folder, scan_findings=[{"id": "0000", "rule": "REL-14", "verdict": "false_alarm", "reason": "Wrong id"}])
        self.assertIn("didn't hold up", shown)
        self.assertIn("REL-14", shown.split("## Review answers that didn't hold up")[1])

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
                    findings, _, repeated = shown.partition("## Counted once")
                    self.assertEqual(findings.count("This call can wait for ever"), times)
                    self.assertEqual(repeated.count("This call can wait for ever"), 1 - times)

    def test_two_problems_a_few_lines_apart_are_both_kept(self):
        with project({"a.py": "import requests\n\nrequests.get(url)\n\nsession.post(payments_url)\n"}) as folder:
            shown = self.report(folder, extra_findings=[self.call_at(5, "session.post(payments_url)")])
        self.assertIn("a.py:5", shown)

    def test_a_finding_under_the_wrong_status_is_kept(self):
        entry = {"path": "a.py", "line": 3, "quote": "requests.get(url)", "message": "The total is wrong"}
        with project({"a.py": SLOW_CALL}) as folder:
            for status in ("fine", "not_checked", "not_applicable", "unsure"):
                with self.subTest(status=status):
                    answers = {"COR-01": {"status": status, "note": "Looked", "findings": [entry]}}
                    self.assertIn("The total is wrong", self.report(folder, answers=answers))

    def test_a_second_problem_on_the_scanners_line_is_shown(self):
        entry = {**self.call_at(3, "requests.get(url)"), "message": "A failed reply is loaded as data"}
        with project({"a.py": SLOW_CALL}) as folder:
            for name in ("markdown", "json"):
                with self.subTest(name):
                    self.assertIn("A failed reply is loaded as data", self.report(folder, "--format", name, extra_findings=[entry]))
            counts = json.loads(self.report(folder, "--format", "json", extra_findings=[entry]))["counts"]
            self.assertEqual(counts, scan_json(folder)["counts"])

    def test_a_dropped_answer_keeps_its_place_and_message(self):
        long = "This is wrong. " * 130
        for path in ("src/token_loader.py", "config/secrets.py", "sql/reset_password.sql"):
            with self.subTest(path), project({path: SLOW_CALL}) as folder:
                entry = {**self.call_at(3, "nothing like this"), "path": path}
                shown = self.report(folder, extra_findings=[entry, {**entry, "message": long}])
                self.assertEqual(shown.count(f"REL-14 at {path}:3"), 2)
                self.assertIn("This call can wait for ever", shown)
                self.assertNotIn("over 2,000", shown)

    def test_every_answer_about_the_scan_is_used_or_mentioned(self):
        with project({"a.py": SLOW_CALL}) as folder:
            mark = next(f["id"] for f in scan_json(folder)["findings"] if f["rule"] == "REL-14")
            unknown = {"id": "0", "rule": "REL-14", "place": "a.py:9", "verdict": "false_alarm"}
            shown = self.report(folder, scan_findings=[{**unknown, "reason": "First one"}, {**unknown, "reason": "Second one"}])
            self.assertIn("First one", shown)
            self.assertIn("Second one", shown)
            both = [{"id": mark, "rule": "REL-14", "place": "a.py:3", "verdict": word, "reason": "x"} for word in ("false_alarm", "real")]
            shown = self.report(folder, scan_findings=both)
            self.assertIn("### REL-14", shown)
            self.assertIn("both real and a false alarm", shown)
            shown = self.report(folder, scan_findings=[{**both[0], "verdict": "", "reason": "I think it's fine"}])
            self.assertIn("I think it's fine", shown)

    def test_a_check_that_failed_is_still_mentioned_after_a_review(self):
        def broken(project):
            raise ValueError("boom")
            yield

        with mock.patch("data_hygiene.checks.registry.CHECKS", [*CHECKS, (("COR-02",), broken)]), project({"a.py": "a = 1\n"}) as folder:
            shown = self.report(folder, answers={"COR-02": {"status": "fine", "note": "Looked"}})
        self.assertIn("the check failed", shown)

    def test_a_line_number_written_as_text_is_understood(self):
        with project({"a.py": SLOW_CALL}) as folder:
            for line in ("3", 3.0):
                with self.subTest(line=line):
                    entry = {**self.call_at(line, "requests.get(url)"), "rule": "REL-01"}
                    self.assertNotIn("didn't hold up", self.report(folder, extra_findings=[entry]))
            for line in (None, "three", True, 3.5, [3]):
                with self.subTest(line=line):
                    entry = {**self.call_at(line, "requests.get(url)"), "rule": "REL-01"}
                    self.assertIn("a.py: its line isn't a whole number", self.report(folder, extra_findings=[entry]))

    def test_a_dropped_finding_says_where_it_was_and_what_it_said(self):
        with project({"a.py": "total = 1\n", "starter/given.py": SLOW_CALL}) as folder:
            shown = self.report(folder, extra_findings=[{**self.call_at(3, "requests.get(url)"), "path": "starter/given.py"}])
        for text in ("starter/given.py:3", "This call can wait for ever", "supplied"):
            self.assertIn(text, shown.split("## Review answers that didn't hold up")[1])

    def test_a_quote_from_an_excluded_file_says_why_it_was_dropped(self):
        with project({"a.py": "total = 1\n", "old/b.py": SLOW_CALL, SETTINGS: 'exclude = ["old/"]\n'}) as folder:
            entry = {**self.call_at(3, "requests.get(url)"), "path": "old/b.py"}
            shown = self.report(folder, extra_findings=[entry])
        self.assertRegex(shown, r"REL-14.*old/b\.py.*exclude")


class LabMarks(Visible):
    WORDS = r"(?i)\bmarks?\b|\bscored\b|a level from|\bpoints\b|\bgrade\b|\bLevel [0-3]\b"

    def test_no_report_mentions_marks_unless_asked(self):
        with project({"a.py": SECRET + SLOW_CALL + "\n\ndef load():\n    pass\n"}) as folder:
            shown = {name: run("scan", folder, "--format", name)[1] for name in SCAN_FORMATS}
            shown["report"], shown["report json"] = self.report(folder, levels={"x": {"level": 9}}), self.report(folder, "--format", "json")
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
