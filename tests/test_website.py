"""The website: only this computer's own page can use it, only GitHub is contacted, and nothing is left behind."""

import http.client
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from examples import FAKE_VALUE
from helpers import ROOT, commit, git, project, write

sys.path.insert(0, str(ROOT / "website"))

from data_hygiene.checks import covered_rules
from data_hygiene.model import CATEGORIES
from jobs import BadRequest, Job, Runner, Stopped, clean_environment, read_link
from server import available_checks, make_server, read_request

LINK = "https://github.com/someone/shop"
SHOP = {
    "README.md": "# Shop\n",
    "load.py": "import requests\n\n\ndef load():\n    return requests.get('https://example.com')\n",
    "<img src=x>.sql": "SELECT * FROM orders;\n",
    "settings.ini": f"timeout = 5\ndb_password = {FAKE_VALUE}\nport = 5432\n",
}


def copy_of(files):
    """Stand in for the download, so the tests never use the internet."""

    def download(self, job, copy, log):
        copy.mkdir()
        write(copy, files)
        git(copy, "init", "-q")
        commit(copy)

    return mock.patch.object(Runner, "_download", download)


class Links(unittest.TestCase):
    def test_github_links_are_read(self):
        for text, expected in {
            LINK: ("someone", "shop", ""),
            "github.com/someone/shop.git": ("someone", "shop", ""),
            f" {LINK}/ ": ("someone", "shop", ""),
            f"{LINK}/tree/week-2": ("someone", "shop", "week-2"),
            f"{LINK}?tab=readme": ("someone", "shop", ""),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(read_link(text), expected)

    def test_everything_else_is_refused(self):
        for text in (
            "", "shop", "file:///etc/passwd", "ssh://git@github.com/a/b", "https://github.com.evil.example/a/b",
            "https://evil.example/github.com/a/b", "https://user:word@github.com/a/b", "https://github.com/a", "--upload-pack=x",
            "https://github.com/a/..", f"{LINK}/tree/--help", f"{LINK}/tree/a..b", f"{LINK}/blob/main/a.py", f"{LINK}\nhttps://x.example",
        ):  # fmt: skip
            with self.subTest(text=text), self.assertRaises(BadRequest):
                read_link(text)

    def test_a_bad_request_is_explained(self):
        good = {"link": LINK, "categories": ["quality"], "supplied": ["resources/", " "]}
        self.assertEqual(read_request(good).supplied, ["resources/"])
        for change in ({"categories": []}, {"categories": ["nope"]}, {"categories": [["quality"]]}, {"supplied": ["."]}, {"supplied": ["./"]}, {"lab_marks": "yes"}, {"supplied": "x"}, {"link": 3}):
            with self.subTest(change=change), self.assertRaises(BadRequest):
                read_request({**good, **change})

    def test_saved_logins_are_not_passed_on(self):
        with mock.patch.dict("os.environ", {"GH_TOKEN": "x", "GITHUB_TOKEN": "x", "GIT_CONFIG_COUNT": "1", "SSH_AUTH_SOCK": "x", "HOME": "/home/me"}):
            given = clean_environment(Path("/tmp/empty"))
        self.assertFalse(set(given) & {"GH_TOKEN", "GITHUB_TOKEN", "GIT_CONFIG_COUNT", "SSH_AUTH_SOCK"})
        self.assertEqual(given["HOME"], "/tmp/empty")  # git reads ~/.netrc, which can hold a login

    def test_every_scanner_rule_can_be_chosen(self):
        shown = [rule["id"] for group in available_checks() for rule in group["rules"]]
        self.assertEqual(sorted(shown), sorted(covered_rules()))


class Website(unittest.TestCase):
    def setUp(self):
        self.server = make_server(0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.runner.close()
        self.server.server_close()

    def ask(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, body, {"X-Hygiene": "1", **(headers or {})})
            response = connection.getresponse()
            return response.status, response.read().decode(), response
        finally:
            connection.close()

    def start(self, categories=tuple(CATEGORIES), supplied=(), **more):
        body = json.dumps({"link": LINK, "categories": list(categories), "supplied": list(supplied), **more})
        status, text, _ = self.ask("POST", "/api/jobs", body)
        self.assertEqual(status, 202, text)
        return json.loads(text)["id"]

    def finish(self, job):
        for _ in range(300):
            content = json.loads(self.ask("GET", f"/api/jobs/{job}")[1])
            if content["state"] in ("done", "failed", "cancelled"):
                return content
            time.sleep(0.1)
        self.fail("the check never finished")

    def test_a_project_is_checked_and_its_copy_deleted(self):
        made = []
        real = tempfile.mkdtemp
        with copy_of(SHOP), mock.patch("jobs.tempfile.mkdtemp", lambda **k: made.append(real(**k)) or made[-1]):
            job = self.finish(self.start())
        self.assertEqual((job["state"], job["error"]), ("done", ""))
        found = {problem["rule"]: problem for problem in job["result"]["problems"]}
        self.assertLessEqual({"REL-14", "GOV-01"}, set(found))
        flagged = [line for line in found["REL-14"]["places"][0]["code"] if line["flagged"]]
        self.assertIn("requests.get", flagged[0]["text"])
        self.assertTrue(found["REL-14"]["fix"] and found["REL-14"]["why"])
        self.assertEqual(found["GOV-01"]["places"][0]["code"], [])
        self.assertNotIn(FAKE_VALUE, json.dumps(job))
        report = self.ask("GET", f"/api/jobs/{job['id']}/report")
        self.assertEqual(report[0], 200)
        self.assertNotIn(FAKE_VALUE, report[1])
        time.sleep(0.2)
        self.assertEqual([path for path in made if Path(path).exists()], [])

    def test_only_the_chosen_checks_run(self):
        with copy_of(SHOP):
            job = self.finish(self.start(["reliability"], lab_marks=True))
        self.assertEqual({p["category"] for p in job["result"]["problems"]}, {CATEGORIES["reliability"]})
        self.assertEqual([m["category"] for m in job["result"]["marks"]], [CATEGORIES["reliability"]])
        self.assertEqual((job["result"]["marks"][0]["level"], job["result"]["marks"][0]["points"]), (1, 1.09))
        self.assertGreater(job["result"]["marks"][0]["not_checked"], 0)
        self.assertIn("isn't the full grade", self.ask("GET", f"/api/jobs/{job['id']}/report")[1])
        self.assertTrue(any("didn't choose" in line for line in job["result"]["limits"]))

    def test_supplied_files_are_left_out(self):
        with copy_of(SHOP):
            job = self.finish(self.start(["reliability"], ["load.py"]))
        self.assertNotIn("REL-14", {p["rule"] for p in job["result"]["problems"]})

    def test_dismissed_criticals_and_excluded_files_are_shown(self):
        hidden = f'exclude = ["old/"]\n[[exceptions]]\nrule = "GOV-01"\npath = "*"\nreason = "The dev password {FAKE_VALUE} is fine"\n'
        with copy_of({**SHOP, "old/a.sql": "SELECT 1;\n", ".data-hygiene.toml": hidden}):
            job = self.finish(self.start())
        self.assertEqual(job["error"], "")
        self.assertIn("settings.ini:2", " ".join(job["result"]["to_confirm"]))
        self.assertIn("old/a.sql", " ".join(job["result"]["limits"]))
        self.assertEqual(job["result"]["marks"], [])
        self.assertNotIn(FAKE_VALUE, json.dumps(job))
        report = self.ask("GET", f"/api/jobs/{job['id']}/report")[1]
        self.assertIn("Needs a person to confirm", report)
        self.assertNotIn("Lab marks", report)

    def test_a_long_list_of_left_out_files_is_shown_in_full(self):
        many = {f"src/a_file_with_quite_a_long_name_{number}.py": "total = 1\n" for number in range(90)}
        with copy_of({**SHOP, **many, ".data-hygiene.toml": 'exclude = ["src/"]\n'}):
            result = self.finish(self.start())["result"]
        self.assertIn("a_file_with_quite_a_long_name_89.py", " ".join(result["limits"]))
        self.assertIn("90 files left out", " ".join(result["not_counted"]))
        self.assertIn("Only one branch", " ".join(result["limits"]))

    def test_a_password_in_a_file_name_is_hidden(self):
        code = "import requests\n\nrequests.get(url)\n"
        with copy_of({**SHOP, f"new_password={FAKE_VALUE}.py": code}):
            result = self.finish(self.start())["result"]
        self.assertIn("REL-14", json.dumps(result))
        self.assertNotIn(FAKE_VALUE, json.dumps(result))

    def test_marks_say_when_a_dismissed_critical_is_waiting(self):
        settings = '[[exceptions]]\nrule = "GOV-01"\npath = "*"\nreason = "x"\n'
        with copy_of({**SHOP, ".data-hygiene.toml": settings}):
            job = self.finish(self.start(lab_marks=True))
        waiting = [mark["category"] for mark in job["result"]["marks"] if mark["to_confirm"]]
        self.assertEqual(waiting, [CATEGORIES["governance"]])
        self.assertIn("nobody has confirmed", self.ask("GET", f"/api/jobs/{job['id']}/report")[1])

    def test_a_broken_settings_file_is_explained(self):
        with copy_of({**SHOP, ".data-hygiene.toml": "exclude = ["}):
            job = self.finish(self.start())
        self.assertEqual(job["state"], "failed")
        self.assertIn("isn't a valid settings file", job["error"])
        self.assertNotIn("/tmp", job["error"])

    def test_a_check_can_be_cancelled(self):
        begun = threading.Event()

        def slow(runner, job, copy, log):
            begun.set()
            if job.cancel.wait(10):
                raise Stopped

        with mock.patch.object(Runner, "_download", slow):
            job = self.start()
            begun.wait(5)
            self.assertEqual(self.ask("POST", f"/api/jobs/{job}/cancel")[0], 200)
            self.assertEqual(self.finish(job)["state"], "cancelled")

    def test_other_websites_are_refused(self):
        body = json.dumps({"link": LINK, "categories": ["quality"], "supplied": []})
        for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"X-Hygiene": ""}):
            with self.subTest(headers=headers):
                self.assertEqual(self.ask("POST", "/api/jobs", body, headers)[0], 403)
        self.assertEqual(self.ask("GET", "/api/checks", headers={"Host": "evil.example"})[0], 403)

    def test_odd_requests_do_no_harm(self):
        for method, path, body, status in (
            ("GET", "/../server.py", None, 404), ("GET", "/app.py", None, 404), ("GET", "/api/jobs/nope", None, 404),
            ("POST", "/api/jobs", "not json", 400), ("POST", "/api/jobs", "[]", 400), ("POST", "/api/jobs", "x" * 30_000, 400),
        ):  # fmt: skip
            with self.subTest(path=path, body=str(body)[:10]):
                self.assertEqual(self.ask(method, path, body)[0], status)

    def test_pages_only_load_their_own_scripts(self):
        status, page, response = self.ask("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("script-src 'self'", response.getheader("Content-Security-Policy"))
        self.assertNotIn("http://", page)
        script = (ROOT / "website/pages/app.js").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(")


class Downloads(unittest.TestCase):
    """The real download step, pointed at a folder on this computer."""

    def test_a_download_that_never_ends_is_stopped(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = Runner()
            try:
                job = Job("someone", "shop", "", ["quality"], [])
                started = time.monotonic()
                with self.assertRaisesRegex(Stopped, "too slow"):
                    runner._run(job, ["sleep", "30"], Path(folder) / "log", 1, "too slow", lambda: None)
                self.assertLess(time.monotonic() - started, 5)
            finally:
                runner.close()

    def test_a_project_program_is_never_started(self):
        """A copy whose own settings ask git to run something."""
        with project({"a.py": "total = 1\n"}, ["feat: add"]) as folder, copy_nothing() as marker:
            git(folder, "config", "core.fsmonitor", f"touch {marker}")
            runner = Runner()
            try:
                job = Job("someone", "shop", "", ["quality"], [])
                with mock.patch.object(Runner, "_download", lambda s, j, copy, log: shutil.copytree(folder, copy)):
                    runner.add(job)
                    while job.state not in ("done", "failed"):
                        time.sleep(0.05)
                self.assertEqual(job.state, "done", job.error)
                self.assertFalse(marker.exists())
            finally:
                runner.close()


class copy_nothing:
    """A path that should never come to exist."""

    def __enter__(self):
        self.folder = tempfile.TemporaryDirectory()
        return Path(self.folder.name) / "started"

    def __exit__(self, *_):
        self.folder.cleanup()


if __name__ == "__main__":
    unittest.main()
