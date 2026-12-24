"""The scanner must never leak a secret, change a project, run its code or hide a failure."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from examples import EXAMPLES, FAKE_VALUE
from helpers import commit, git, project, run, write

from data_hygiene.checks import registry
from data_hygiene.password_finder import find_secrets
from data_hygiene.redact import SECRET_PATTERNS, redact
from data_hygiene.report import FORMATS
from data_hygiene.scanner import load_baseline, save_baseline, scan
from data_hygiene.settings import SettingsError, load_settings

HISTORY = ("feat: add the files",)


def snapshot(folder):
    files = (path for path in sorted(folder.rglob("*")) if path.is_file())
    return {str(path): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) for path in files}


class Secrets(unittest.TestCase):
    def test_the_value_is_in_no_report(self):
        long_line = "x = 1; " * 11 + f'password = "{FAKE_VALUE}"  # noqa'
        files = {
            "a.py": f'DB_PASSWORD = "{FAKE_VALUE}"  # TODO: move\n{long_line}\n',
            "b.sql": f"-- TODO postgresql://shop:{FAKE_VALUE}@db/shop\nSELECT 1;\n",
            "run.sh": f"#!/bin/bash\nsudo psql postgresql://shop:{FAKE_VALUE}@db/shop\n",
            "settings.yml": f"password: {FAKE_VALUE}\n",
            "n.ipynb": json.dumps({"cells": [{"cell_type": "code", "source": "a", "metadata": {}, "outputs": [f'token = "{FAKE_VALUE}"']}]}),
        }
        with project(files, HISTORY) as folder:
            result = scan(folder)
        self.assertEqual({f.path.split(" (")[0] for f in result.findings if f.rule_id == "GOV-01"}, set(files))
        for name, make in FORMATS.items():
            with self.subTest(report=name):
                self.assertNotIn(FAKE_VALUE, make(result, show_all=True))

    def test_a_secret_cut_short_is_still_hidden(self):
        for text in (f'password = "{FAKE_VALUE}', f"postgresql://shop:{FAKE_VALUE}", "key ghp_" + "a1B2" * 4):
            with self.subTest(text=text[:12]):
                self.assertIn("[hidden]", redact(text))
                self.assertNotIn(FAKE_VALUE, redact(text))

    def test_a_deleted_secret_is_found_in_the_history(self):
        with project({"a.py": f'API_KEY = "{FAKE_VALUE}"\n'}, HISTORY) as folder:
            write(folder, {"a.py": "total = 1\n"})
            commit(folder, "fix: remove the key")
            found = [f for f in scan(folder).findings if f.rule_id == "GOV-01"]
        self.assertEqual(len(found), 1)
        self.assertIn("history", found[0].message)

    def test_placeholders_and_empty_values_are_not_secrets(self):
        for text in ("DB_PASSWORD=\nDB_PORT=5432123\n", "DB_PASSWORD=change_me_now\n", "TOKEN=${TOKEN_VALUE}\n",
                     "postgresql://user:password@localhost/shop\n"):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(find_secrets(text, settings_file=True), [])

    def test_every_kind_of_secret_is_found(self):
        examples = {
            "AWS access key": "AKIA" + "Z7Q2" * 4, "GitHub token": "ghp_" + "a1B2" * 9, "Slack token": "xoxb-" + "12ab" * 4,
            "Google key": "AIza" + "a1B2c" * 7, "AI service key": "sk-" + "a1B2" * 6,
            "private key": "-----BEGIN " + "PRIVATE KEY-----", "password in a URL": f"postgresql://shop:{FAKE_VALUE}@db/shop",
            "Slack webhook": "https://hooks.slack" + ".com/services/T" + "Z7Q2/" * 8, "Google sign-in secret": "GOC" + "SPX-" + "a1B2" * 7,
            "GitLab token": "glp" + "at-" + "a1B2" * 5, "Databricks token": "da" + "pi" + "a1b2" * 8, "dbt Cloud token": "db" + "tc_" + "a1B2" * 9,
            "Azure storage key": "Account" + "Key=" + "a1B/" * 21 + "a1==", "Azure shared link": "https://a.example/raw?sv=2" + "&sig=" + "a1B2" * 11,
            "Azure app secret": "a1B8" + "Q~" + "a1B2" * 8, "signed login token": "ey" + "Ja1B2a1B2a1.ey" + "Ja1B2a1B2a1." + "a1B2" * 8,
            "Stripe key": "sk_" + "live_" + "a1B2" * 6, "Hugging Face token": "h" + "f_" + "a1B2" * 8 + "aB", "SendGrid key": "S" + "G." + "a1B2" * 5 + "aB." + "a1B2" * 10 + "aB1",
            "npm token": "np" + "m_" + "a1B2" * 9, "PyPI token": "py" + "pi-AgE" + "a1B2" * 15, "DigitalOcean token": "do" + "p_v1_" + "a1b2" * 16,
            "Telegram bot token": "123456789" + ":AA" + "a1B2" * 8 + "c", "PlanetScale password": "psc" + "ale_pw_" + "a1B2" * 10,
            "Doppler token": "d" + "p.st.prd." + "a1B2" * 10, "Grafana token": "gl" + "sa_" + "a1B2" * 8 + "_a1b2c3d4", "Airtable token": "p" + "at" + "a1B2" * 3 + "aB." + "a1b2" * 16,
            "Postman key": "PM" + "AK-" + "a1b2" * 6 + "-" + "a1b2" * 8 + "a1", "New Relic key": "NR" + "AK-" + "A1B" * 9, "Linear key": "lin_" + "api_" + "a1B2" * 10,
            "Vault token": "hv" + "s." + "a1B2" * 24, "Docker Hub token": "dck" + "r_pat_" + "a1B2" * 7, "Notion token": "nt" + "n_" + "a1B2" * 11,
            "Supabase key": "sb_" + "secret_" + "a1B2" * 6, "Discord webhook": "https://dis" + "cord.com/api/web" + "hooks/" + "123456" * 3 + "/" + "a1B2" * 17,
            "login token": '"Authorization": "Bearer ' + "a1B2" * 5 + '"', "password in a login": f'auth=("etl", "{FAKE_VALUE}")', "password in a command": f"mysqldump -u etl -p{FAKE_VALUE} shop",
        }  # fmt: skip
        self.assertEqual(set(examples), set(SECRET_PATTERNS))
        for kind, text in examples.items():
            with self.subTest(kind=kind):
                self.assertEqual([found for _, found in find_secrets(f"x = {text} ")], [kind])
                self.assertNotIn(text, redact(text))

    def test_a_weak_password_is_still_a_secret(self):
        self.assertTrue(find_secrets("DB_PASSWORD=postgres_password1\n", settings_file=True))


class ReadOnly(unittest.TestCase):
    def test_a_scan_changes_nothing(self):
        files = {name: text for bad, *_ in EXAMPLES.values() for name, text in bad.items()}
        with project(files, HISTORY) as folder:
            before = snapshot(folder)
            scan(folder)
            self.assertEqual(before, snapshot(folder))

    def test_project_code_is_never_run(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            mark = Path(elsewhere) / "ran"
            code = f"open({str(mark)!r}, 'w')\n"
            with project({"conftest.py": code, "setup.py": code, "sqlglot.py": code, "data_hygiene/__init__.py": code}) as folder:
                scan(folder)
            self.assertFalse(mark.exists())

    def test_a_repository_cannot_make_git_start_a_program(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            mark, script = Path(elsewhere) / "ran", Path(elsewhere) / "run.sh"
            script.write_text(f"#!/bin/sh\ntouch {mark}\n", encoding="utf-8")
            script.chmod(0o755)
            with project({"a.py": "total = 1\n", ".gitattributes": "*.py diff=mine\n"}, HISTORY) as folder:
                for name in ("core.fsmonitor", "diff.external", "diff.mine.command", "diff.mine.textconv", "gpg.program", "core.pager"):
                    git(folder, "config", name, str(script))
                git(folder, "config", "log.showSignature", "true")
                scan(folder)
            self.assertFalse(mark.exists())

    def test_links_are_not_followed(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere) / "private.py"
            outside.write_text(f'API_KEY = "{FAKE_VALUE}"\n', encoding="utf-8")
            with project({"a.py": "total = 1\n"}) as folder:
                os.symlink(outside, folder / "link.py")
                os.symlink(elsewhere, folder / "linked")
                result = scan(folder)
            self.assertNotIn("GOV-01", {f.rule_id for f in result.findings})
            self.assertIn("link.py", result.left_out.unread)

    def test_a_report_cannot_be_written_into_the_project(self):
        with project({"a.py": "total = 1\n"}) as folder:
            code, _, error = run("scan", folder, "--output", folder / "report.md")
            self.assertEqual(code, 2)
            self.assertIn("never changes", error)
            self.assertFalse((folder / "report.md").exists())


class HonestResults(unittest.TestCase):
    def test_a_check_that_fails_is_reported(self):
        def broken(_):
            raise RuntimeError("boom")

        with project({"a.py": "import requests\nrequests.get(url)\n"}) as folder, mock.patch.object(
            registry, "CHECKS", [*registry.CHECKS, (("DQ-01",), broken)]
        ):
            result = scan(folder)
        self.assertIn("boom", result.not_checked["DQ-01"])
        self.assertIn("REL-14", {f.rule_id for f in result.findings})
        for name, make in FORMATS.items():
            with self.subTest(report=name):
                self.assertIn("boom", make(result))

    def test_a_git_failure_is_reported(self):
        with project({"a.py": "total = 1\n"}, HISTORY) as folder:
            for item in (folder / ".git/objects").rglob("*"):
                if item.is_file():
                    item.unlink()
            self.assertTrue(scan(folder).git_problems)

    def test_unreadable_files_are_listed(self):
        with project({"a.py": "total = 1\n"}) as folder:
            (folder / "latin.sql").write_bytes(b"-- caf\xe9\nSELECT 1;\n")
            self.assertEqual(list(scan(folder).left_out.unread), ["latin.sql"])

    def test_rules_left_for_the_review_are_listed(self):
        with project({"a.py": "total = 1\n"}) as folder:
            self.assertIn("needs the AI review", scan(folder).not_checked.values())

    def test_odd_projects_do_not_crash_a_check(self):
        odd = {"empty.py": "", "bad.py": "def (", "e.sql": "", "bad.sql": "SELEC FROM ((;", "bad.ipynb": "{}", "README.md": "", "run.sh": ""}
        for files in ({}, odd):
            with self.subTest(files=len(files)), project(files) as folder:
                reasons = scan(folder).not_checked.values()
                self.assertFalse([reason for reason in reasons if "failed" in reason])

    def test_project_text_cannot_change_the_report(self):
        with project({"a.py": "# TODO `x` | \x1b[2J [click](http://evil.example)\n"}) as folder:
            report = FORMATS["markdown"](scan(folder))
        self.assertNotIn("\x1b", report)
        self.assertIn("`# TODO 'x' / [2J [click](http://evil.example)`", report)


class Options(unittest.TestCase):
    def test_a_baseline_hides_old_findings_only(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": f'DB_PASSWORD = "{FAKE_VALUE}"\n'}) as folder:
            saved = Path(elsewhere) / "baseline.json"
            save_baseline(saved, scan(folder))
            self.assertNotIn(FAKE_VALUE, saved.read_text(encoding="utf-8"))
            self.assertEqual(scan(folder, baseline=load_baseline(saved)).findings, [])
            write(folder, {"a.py": f'DB_PASSWORD = "{FAKE_VALUE}"\nAPI_KEY = "{FAKE_VALUE}x"\n'})
            self.assertEqual([f.line for f in scan(folder, baseline=load_baseline(saved)).findings], [2])

    def test_moving_code_keeps_its_baseline(self):
        with project({"a.py": "requests.get(url)\n"}) as folder:
            old = {f.fingerprint for f in scan(folder).findings if f.rule_id == "REL-14"}
            write(folder, {"a.py": "total = 1\n\nrequests.get(url)\n"})
            self.assertEqual(old, {f.fingerprint for f in scan(folder).findings if f.rule_id == "REL-14"})

    def test_exceptions_need_a_reason_and_stay_visible(self):
        entry = '[[exceptions]]\nrule = "REL-14"\npath = "a.py"\n'
        with project({"a.py": "requests.get(url)\n", ".data-hygiene.toml": entry}) as folder:
            with self.assertRaises(SettingsError):
                load_settings(None, folder)
            write(folder, {".data-hygiene.toml": entry + 'reason = "A one-off script"\n'})
            result = scan(folder, load_settings(None, folder))
        self.assertNotIn("REL-14", {f.rule_id for f in result.findings})
        self.assertIn("A one-off script", FORMATS["markdown"](result))

    def test_supplied_files_are_not_checked_as_your_work(self):
        with project({"starter/a.py": "requests.get(url)\n"}) as folder:
            self.assertNotIn("REL-14", {f.rule_id for f in scan(folder).findings})

    def test_exit_codes(self):
        with project({"a.py": "requests.get(url)\n"}) as folder:
            self.assertEqual(run("scan", folder)[0], 0)
            self.assertEqual(run("scan", folder / "missing")[0], 2)
        self.assertEqual(run("explain", "NOPE-1")[0], 2)
        self.assertIn("Why it matters", run("explain", "rel-01")[1])

    def test_findings_are_ranked_by_risk(self):
        files = {name: text for bad, *_ in EXAMPLES.values() for name, text in bad.items()}
        with project(files) as folder:
            entries = json.loads(run("scan", folder, "--format", "json")[1])["findings"]
        order = [("critical", "high", "medium", "low").index(entry["risk"]) for entry in entries]
        self.assertEqual(order, sorted(order))
        self.assertGreater(len(set(order)), 2)


if __name__ == "__main__":
    unittest.main()
