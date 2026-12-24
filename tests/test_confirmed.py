"""What a person confirmed, or a baseline remembers, has to end when the password behind it changes."""

import json
import tempfile
import unittest
from pathlib import Path

from examples import FAKE_VALUE
from helpers import commit, git, project, run, write
from test_visible import SETTINGS, exception, scan_json

SAMPLE, REAL = "notReal1sample", FAKE_VALUE
KEY = "-----BEGIN {0}-----\n{1}\n-----END {0}-----\n"
KEY_NAME = "PRIVATE" + " KEY"
CHANGES = {  # name: (file, its text, with {} for the password)
    "same line": ("a.py", 'DB_PASSWORD = "{}"\n'),
    "key block": ("deploy.md", KEY.format(KEY_NAME, "sample\n{}\nsample")),
    "yaml, next line": ("app.yml", 'db:\n  password:\n    "{}"\n'),
    "json, next line": ("app.json", '{{\n  "password":\n    "{}"\n}}\n'),
    "after a form feed": ("a.py", 'x = 1\n\x0c\ny = 2\n\nDB_PASSWORD = "{}"\n\nz = 3\n'),
    "after a line separator": ("a.py", 'x = "a\u2028b"\ny = 2\n\nDB_PASSWORD = "{}"\n\nz = 3\n'),
    "old Mac line endings": ("a.py", 'x = 1\ry = 2\rDB_PASSWORD = "{}"\rz = 3\r'),
    "Windows line endings": ("a.py", 'x = 1\r\ny = 2\r\nDB_PASSWORD = "{}"\r\nz = 3\r\n'),
}


def write_exactly(folder, name, text):
    (Path(folder) / name).write_bytes(text.encode("utf-8"))


def waiting(report):
    """Serious findings that are still open, or dismissed with nobody's confirmation."""
    dismissed = [f for f in report["dismissed"] if f["needs_a_person"]]
    return [f for f in [*report["findings"], *dismissed] if f["rule"] in ("GOV-01", "GOV-02") and f["risk"] != "medium"]


class Confirmed(unittest.TestCase):
    def confirm(self, folder):
        """Let Sam confirm every serious finding there is now."""
        write(folder, {SETTINGS: exception("GOV-01", "*") + exception("GOV-02", "*")})
        found = waiting(scan_json(folder))
        self.assertTrue(found)
        entries = [exception(f["rule"], "*", confirmed_by="Sam", id=f["id"]) for f in found]
        write(folder, {SETTINGS: "".join(entries)})
        self.assertEqual(waiting(scan_json(folder)), [])

    def test_it_ends_when_the_password_changes_wherever_that_is(self):
        for name, (path, text) in CHANGES.items():
            with self.subTest(name), project({"b.py": "b = 1\n"}) as folder:
                write_exactly(folder, path, text.format(SAMPLE))
                self.confirm(folder)
                write_exactly(folder, path, text.format(REAL))
                self.assertTrue(waiting(scan_json(folder)))

    def test_it_ends_when_a_notebooks_output_changes(self):
        def notebook(password):
            output = {"output_type": "stream", "text": [f'DB_PASSWORD = "{password}"\n']}
            return json.dumps({"cells": [{"cell_type": "code", "source": ["show()\n"], "outputs": [output]}]})

        with project({"b.py": "b = 1\n", "a.ipynb": notebook(SAMPLE)}) as folder:
            self.confirm(folder)
            write(folder, {"a.ipynb": notebook(REAL)})
            self.assertTrue(waiting(scan_json(folder)))

    def test_it_lasts_while_other_lines_change(self):
        for name, (path, text) in CHANGES.items():
            if path.endswith(".json"):
                continue
            with self.subTest(name), project({"b.py": "b = 1\n"}) as folder:
                write_exactly(folder, path, text.format(SAMPLE))
                self.confirm(folder)
                write_exactly(folder, path, "\n\n" + text.format(SAMPLE) + "\n\n\n")
                self.assertEqual(waiting(scan_json(folder)), [])

    def test_the_line_shown_is_the_line_it_is_on(self):
        for name, line in (("after a form feed", 5), ("after a line separator", 4), ("old Mac line endings", 3)):
            path, text = CHANGES[name]
            with self.subTest(name), project({"b.py": "b = 1\n"}) as folder:
                write_exactly(folder, path, text.format(REAL))
                self.assertEqual([f["line"] for f in waiting(scan_json(folder))], [line])

    def test_a_committed_env_file_needs_confirming_again_when_it_changes(self):
        with project({"a.py": "a = 1\n", ".env": "PORT=1\n"}, ("feat: a",)) as folder:
            self.confirm(folder)
            write(folder, {".env": "PORT=1\nSTRIPE=abc\n"})
            commit(folder)
            self.assertEqual(sorted(f["rule"] for f in waiting(scan_json(folder))), ["GOV-01", "GOV-02"])

    def test_an_id_without_its_last_part_confirms_nothing(self):
        with project({"a.py": f'DB_PASSWORD = "{SAMPLE}"\n'}) as folder:
            mark = scan_json(folder)["findings"][0]["fingerprint"]
            write(folder, {SETTINGS: exception("GOV-01", "a.py", confirmed_by="Sam", id=mark)})
            self.assertEqual(len(waiting(scan_json(folder))), 1)

    def test_a_confirmation_counts_below_a_broader_exception(self):
        with project({"a.py": f'DB_PASSWORD = "{SAMPLE}"\n', SETTINGS: exception("GOV-01", "*")}) as folder:
            mark = waiting(scan_json(folder))[0]["id"]
            write(folder, {SETTINGS: exception("GOV-01", "*") + exception("GOV-01", "a.py", confirmed_by="Sam", id=mark)})
            report = scan_json(folder)
            self.assertEqual(waiting(report), [])
            self.assertEqual(report["dismissed"][0]["confirmed_by"], "Sam")
            self.assertEqual(report["unused_exceptions"], [])


class Baseline(unittest.TestCase):
    def test_a_changed_password_is_not_an_older_finding(self):
        with project({"a.py": f'DB_PASSWORD = "{SAMPLE}"\n'}) as folder, tempfile.TemporaryDirectory() as elsewhere:
            saved = Path(elsewhere) / "baseline.json"
            run("scan", folder, "--save-baseline", saved)
            self.assertEqual(waiting(scan_json(folder, "--baseline", saved)), [])
            write(folder, {"a.py": f'\nDB_PASSWORD = "{REAL}"\n'})
            self.assertEqual(len(waiting(scan_json(folder, "--baseline", saved))), 1)

    def test_a_baseline_from_an_older_version_still_works(self):
        with project({"a.py": f'DB_PASSWORD = "{SAMPLE}"\n'}) as folder, tempfile.TemporaryDirectory() as elsewhere:
            marks = [f["fingerprint"] for f in scan_json(folder)["findings"]]
            write(elsewhere, {"old.json": json.dumps({"version": 1, "fingerprints": marks})})
            self.assertEqual(scan_json(folder, "--baseline", Path(elsewhere) / "old.json")["findings"], [])


class OldPasswords(unittest.TestCase):
    """Passwords that are only in the git history."""

    def found(self, folder):
        return [f for f in scan_json(folder)["findings"] if f["rule"] == "GOV-01"]

    def removed(self, name, text, settings=()):
        with project({"a.py": "a = 1\n"}, ("feat: a",)) as folder:
            write_exactly(folder, name, text)
            commit(folder)
            (folder / name).unlink()
            commit(folder)
            for setting in settings:
                git(folder, "config", *setting)
            return [f["path"] for f in self.found(folder)]

    def test_they_are_found_whatever_the_file_is_called(self):
        for name in ("my conf.ini", 'the "old" one.ini', "tab\there.ini", "é.ini"):
            with self.subTest(name):
                self.assertEqual(self.removed(name, f"port = 1\ndb_password = {REAL}\n"), [name])

    def test_they_are_found_on_unusual_lines(self):
        for name in ("key block", "json, next line", "yaml, next line", "after a form feed", "old Mac line endings"):
            path, text = CHANGES[name]
            path = path.replace(".json", ".js")  # the history of .json files isn't searched
            with self.subTest(name):
                self.assertEqual(self.removed(path, text.format(REAL)), [path])

    def test_several_in_one_file_are_counted(self):
        with project({"a.py": "".join(f'DB_PASSWORD = "{REAL}{n}"\n' for n in range(3))}, ("feat: a",)) as folder:
            write(folder, {"a.py": "a = 1\n"})
            commit(folder)
            self.assertIn("and 2 more", self.found(folder)[0]["message"])

    def test_a_line_that_looks_like_a_file_name_is_not_one(self):
        self.assertEqual(self.removed("a.md", f'++ b/other.md\npassword = "{REAL}"\n'), ["a.md"])

    def test_a_persons_git_settings_do_not_change_what_is_found(self):
        text = f"db_password = {REAL}\n"
        for setting in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("color.ui", "always")):
            with self.subTest(setting):
                self.assertEqual(self.removed("old.ini", text, [setting]), ["old.ini"])
        with project({"old.ini": text}, ("feat: a",)) as folder:
            (folder / "old.ini").unlink()
            commit(folder)
            git(folder, "config", "log.showRoot", "false")
            self.assertEqual([f["path"] for f in self.found(folder)], ["old.ini"])

    def test_every_kind_of_key_is_looked_for(self):
        keys = {"Google": "AI" + "za" + "Sy4" * 11 + "Zq", "Slack": "xo" + "xb-" + "1a2B3c4D5e6F", "AWS": "AS" + "IA" + "Q4" * 8}
        for kind, key in keys.items():
            with self.subTest(kind):
                self.assertEqual(self.removed("notes.md", f"use {key} here\n"), ["notes.md"])

    def test_one_added_while_merging_is_found(self):
        with project({"a.py": "a = 1\n"}, ("feat: a",)) as folder:
            git(folder, "checkout", "-q", "-b", "side")
            write(folder, {"b.py": "b = 1\n"})
            commit(folder)
            git(folder, "checkout", "-q", "-")
            write(folder, {"c.py": "c = 1\n"})
            commit(folder)
            git(folder, "merge", "-q", "--no-commit", "--no-ff", "side")
            write(folder, {"a.py": f'a = 1\nDB_PASSWORD = "{REAL}"\n'})
            commit(folder)
            write(folder, {"a.py": "a = 1\n"})
            commit(folder)
            self.assertEqual([f["path"] for f in self.found(folder)], ["a.py"])

    def test_todays_password_is_not_reported_again_as_an_old_one(self):
        for name in ("a.py", "my file.py"):
            with self.subTest(name), project({name: f'DB_PASSWORD = "{REAL}"\n'}, ("feat: a",)) as folder:
                write(folder, {name: f'if True:\n    DB_PASSWORD = "{REAL}"  # for the local database\n'})
                commit(folder)
                self.assertEqual(len(self.found(folder)), 1)

    def test_a_copy_with_only_the_newest_commits_says_so(self):
        with project({"a.py": "a = 1\n"}, ("feat: a", "feat: b", "feat: c")) as folder, tempfile.TemporaryDirectory() as elsewhere:
            git(elsewhere, "clone", "-q", "--depth", "1", f"file://{folder}", "copy")
            for name in ("terminal", "markdown", "json"):
                with self.subTest(name):
                    self.assertIn("only the newest commits", run("scan", Path(elsewhere) / "copy", "--format", name)[1])


if __name__ == "__main__":
    unittest.main()
