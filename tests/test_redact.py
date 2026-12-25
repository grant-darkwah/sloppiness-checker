"""No password, token or key may reach a report, however it is written."""

import io
import json
import random
import re
import string
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from examples import FAKE_VALUE
from helpers import project, scan

from data_hygiene import password_finder, secret_lines
from data_hygiene.checks import registry
from data_hygiene.cli import main
from data_hygiene.model import Finding
from data_hygiene.redact import HIDDEN, redact
from data_hygiene.report import FORMATS
from data_hygiene.secret_lines import hidden_lines, may_hold_secret, quote, secret_values

# Values that look like variables, calls or sentences, which 0.4.0 took for harmless and printed.
ODD_VALUES = {
    "dollar": "Zq7$vN2pX9", "brackets": "Zq7(vN2)pX9", "braces": "Zq7{vN2}pX9", "angle": "Zq7<vN2pX9",
    "spaces": "correct horse battery", "like a variable": "$ecretZq7", "like code": "os.Zq7vN2", "short": "Zq7v",
    "like a placeholder": "{Zq7vN2}", "like a shell placeholder": "${Zq7vN2}",
}  # fmt: skip
WAYS_TO_WRITE_IT = {
    "python": 'DB_PASSWORD = "{}"', "python call": 'connect(host="db", password="{}", port=5432)',
    "json": '{{"password": "{}", "host": "db"}}', "env file": "DB_PASSWORD={}", "export": "export DB_PASSWORD={}",
    "yaml": "  password: {}", "yaml list": "- POSTGRES_PASSWORD={}", "typed": 'password: str = "{}"',
    "dictionary": 'settings["password"] = "{}"', "default": 'password = os.getenv("DB_PASSWORD", "{}")',
    "default in a call": 'connect(password=os.environ.get("PW", "{}"), port=1)', "fallback": 'token = os.getenv("T") or "{}"',
    "wrapped": 'api_key = SecretStr("{}")', "f-string": 'password = f"{}"', "joined": 'password = "start" + "{}"',
    "spark option": '.option("password", "{}")', "spark config": '.config("fs.s3a.secret.key", "{}")',
    "sql": "CREATE ROLE app LOGIN PASSWORD '{}';", "sql identified": "CREATE USER app IDENTIFIED BY '{}';",
    "xml": "<password>{}</password>", "hadoop xml": "<name>fs.s3a.secret.key</name><value>{}</value>",
    "connection string": "Server=db;Password={};Database=shop", "shell default": "DB_PASSWORD=${{DB_PASSWORD:-{}}}",
    "unfinished quote": 'DB_PASSWORD = "{}', "short name": "DB_PASS={}", "airflow key": "AIRFLOW__CORE__FERNET_KEY={}",
    "azure": "DefaultEndpointsProtocol=https;AccountName=shop;AccountKey={};EndpointSuffix=core.windows.net",
    "hyphen": 'x-api-key: "{}"', "compared": 'if password == "{}":', "sentence": "The password is '{}' for now",
}  # fmt: skip


def run(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(item) for item in arguments])
    return code, out.getvalue() + err.getvalue()


class Hiding(unittest.TestCase):
    def test_every_value_given_to_a_password_like_name_is_hidden(self):
        for way, line in WAYS_TO_WRITE_IT.items():
            for kind, value in ODD_VALUES.items():
                with self.subTest(way=way, value=kind):
                    shown = redact(line.format(value))
                    self.assertIn(HIDDEN, shown)
                    for part in value.split():
                        self.assertNotIn(part, shown)

    def test_a_quote_mark_inside_a_value(self):
        for line in ('password = "Zq7\'vN2pX9"', "password = 'Zq7\"vN2pX9'", 'password = "Zq7\\"vN2pX9"', "PASSWORD 'Zq7''vN2pX9'",
                     'password = """Zq7"vN2pX9"""', "PGPASSWORD='Zq7'vN2pX9 psql"):  # fmt: skip
            with self.subTest(line=line):
                self.assertNotIn("vN2pX9", redact(line))

    def test_values_given_on_the_command_line(self):
        for line in (f"psql --password {FAKE_VALUE} -h db", f"psql --password={FAKE_VALUE} -h db"):
            with self.subTest(line=line):
                self.assertNotIn(FAKE_VALUE, redact(line))

    def test_bearer_tokens(self):
        for line in (f'curl -H "Authorization: Bearer {FAKE_VALUE}"', f'headers = {{"Authorization": "Bearer {FAKE_VALUE}"}}',
                     f"Sent Bearer {FAKE_VALUE} to the API", f"Authorization: Basic {FAKE_VALUE}"):  # fmt: skip
            with self.subTest(line=line):
                self.assertNotIn(FAKE_VALUE, redact(line))

    def test_passwords_and_signatures_in_addresses(self):
        for line in (f"postgresql://shop:a/b@{FAKE_VALUE}@db/shop", f"redis://:{FAKE_VALUE}@cache:6379", f"postgresql://shop:$x{FAKE_VALUE}@db",
                     f"https://shop.blob.core.windows.net/raw?sv=2024&sig={FAKE_VALUE}&se=2026"):  # fmt: skip
            with self.subTest(line=line):
                self.assertNotIn(FAKE_VALUE, redact(line))

    def test_a_value_on_the_next_line(self):
        for text in (f'password = (\n    "{FAKE_VALUE}"\n)', f"password: |\n  {FAKE_VALUE}\n", f"--password \\\n  {FAKE_VALUE}"):
            with self.subTest(text=text):
                self.assertNotIn(FAKE_VALUE, redact(text))

    def test_the_whole_private_key_is_hidden(self):
        start, end = "-----BEGIN " + "PRIVATE KEY-----", "-----END " + "PRIVATE KEY-----"
        self.assertNotIn(FAKE_VALUE, redact(f"{start}\n{FAKE_VALUE}\n{end}\nafter"))
        self.assertIn("after", redact(f"{start}\n{FAKE_VALUE}\n{end}\nafter"))
        self.assertNotIn(FAKE_VALUE, redact(f"{start}\n{FAKE_VALUE}\n"))

    def test_an_invisible_character_does_not_help(self):
        self.assertNotIn(FAKE_VALUE, redact(f'pass\x00word = "{FAKE_VALUE}"'))

    def test_a_piece_of_a_secret_is_hidden_when_its_line_is_known(self):
        text = f'total = 1\npassword = "{FAKE_VALUE}"\n'
        hidden = hidden_lines(text)
        values = secret_values(text.splitlines(), hidden)
        for piece in (FAKE_VALUE, f'"{FAKE_VALUE}"', FAKE_VALUE[:8], f'total = 1 password = "{FAKE_VALUE[:6]}'):
            with self.subTest(piece=piece):
                self.assertEqual(quote(piece, text, hidden, 1, values), HIDDEN)
        self.assertEqual(quote("total = 1", text, hidden, 1, values), "total = 1")
        self.assertNotIn(FAKE_VALUE, redact(f"It uses {FAKE_VALUE} twice", values))

    def test_random_passwords(self):
        pick = random.Random(7)  # noqa: S311 - the same made-up passwords on every run
        letters = string.ascii_letters + string.digits + "!@#$%^&*()-_=+[]{}|:,.?/~<>;"
        for number in range(2000):
            value = "".join(pick.choices(letters, k=pick.randint(8, 24)))
            line = pick.choice([way for name, way in WAYS_TO_WRITE_IT.items() if "xml" not in name]).format(value)
            cut = line[: line.index(value) + pick.randint(6, len(value))]
            for text in (line, cut):
                with self.subTest(number=number):
                    self.assertEqual(quote(text), HIDDEN)
                    self.assertNotIn(value[:6], redact(text))

    def test_hiding_twice_changes_nothing_more(self):
        for way, line in WAYS_TO_WRITE_IT.items():
            with self.subTest(way=way):
                once = redact(line.format(FAKE_VALUE))
                self.assertEqual(once, redact(once))


# One line for each way to log in that LOGIN knows. Each is only found because of one of the quick words.
LOGINS = (
    'auth=("etl", "{}")', "requirepass {}", 'Fernet("{}")', 'Minio("host", "etl", "{}")', 'jwt.encode(rows, "{}")',
    'hmac.new(b"{}", rows)', 'server.login("etl", "{}")', 'URL.create("postgresql", "etl", "{}")', "masterauth {}",
    "mc alias set lake http://lake:9000 etl {}", "echo {} | kinit etl", "lftp -e open etl,{}", "x_auth: {}",
    "airflow users create etl {}", "INSERT INTO app_users VALUES (1, '{}')", "etl/{}@warehouse", 'connect("etl", "{}")',
    "sqlplus etl/{}", "expdp etl/{}", "impdp etl/{}", "sqlldr etl/{}", "echo {} | sudo -S ls",
    "['docker', 'password-stdin', '{}']", "echo etl:{} | chpasswd", "['gh', 'with-token', '{}']",
    "https://hooks.slack.com/services/{}", "https://chat.example/webhook/{}", "prod.westus.logic.azure.com/{}",
    "appid: {}", "app_id = {}", "x-functions-key: {}", "https://etl:{}@host/db",
)  # fmt: skip
LOGIN_OPTIONS = ("mysql -h db -p{}", "tool -u etl:{}", "tool --user etl:{}", "https://api.example/run?code={}")
NAMES = (
    "pass", "pwd", "pw", "secret", "token", "identified by", "api_key", "access-key", "fernet_key", "service_key",
    "account.key", "app_id", "appid", "mot_de_passe", "kennwort", "contrasena",
)  # fmt: skip


class QuickLooks(unittest.TestCase):
    """A quick look decides whether the slow search runs. If it's wrong, a password is shown."""

    def test_every_way_to_log_in_is_still_hidden(self):
        for line in (example.format(FAKE_VALUE) for example in (*LOGINS, *LOGIN_OPTIONS)):
            with self.subTest(line=line):
                self.assertTrue(secret_lines.LOGIN.search(line))
                self.assertTrue(secret_lines.is_login(line))
                self.assertTrue(secret_lines.is_login(line.upper()) or not secret_lines.LOGIN.search(line.upper()))

    def test_every_quick_word_has_a_line_above_that_needs_it(self):
        lines = [line.format("Harbour") for line in LOGINS]
        for word in secret_lines.LOGIN_WORDS:
            others = tuple(other for other in secret_lines.LOGIN_WORDS if other != word)
            with self.subTest(word=word), mock.patch.object(secret_lines, "LOGIN_WORDS", others):
                self.assertFalse(all(map(secret_lines.is_login, lines)))
        with mock.patch.object(secret_lines, "LOGIN_SHAPES", re.compile("(?!)")):
            for line in LOGIN_OPTIONS:
                self.assertFalse(secret_lines.is_login(line.format("Harbour")), line)

    def test_names_are_found_where_the_slow_search_finds_them(self):
        def slow(text):
            return [match.start() for match in password_finder.MAYBE_A_NAME.finditer(text)]

        for text in (*NAMES, " ".join(NAMES), "".join(NAMES), "passpwpass_tokentoken apiapi_key"):
            self.assertTrue(slow(text), text)
            self.assertEqual(list(password_finder.possible_names(text)), slow(text))
        for word in password_finder.STARTS_A_NAME:
            others = tuple(other for other in password_finder.STARTS_A_NAME if other != word)
            with self.subTest(word=word), mock.patch.object(password_finder, "STARTS_A_NAME", others):
                self.assertTrue(any(list(password_finder.possible_names(name)) != slow(name) for name in NAMES))


class StillReadable(unittest.TestCase):
    def test_text_with_nothing_secret_is_left_alone(self):
        for text in ("SELECT id FROM orders WHERE total > 10;", "def get_token(user):", "requests.get(url)", "- '5432:5432'",
                     'password = os.environ["DB_PASSWORD"]', "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}", 'password = ""',
                     "The password is stored in plain text", "primary_key = order_id", "PRIMARY_KEY = order_id", "http://localhost:8080/health"):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_harmless_lines_that_name_a_password_can_be_quoted(self):
        for line in ('password = os.environ["DB_PASSWORD"]', "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}", "DB_PASSWORD=", "def get_token(user):",
                     "from auth import get_token", "    password VARCHAR(255) NOT NULL,", "The password is stored outside the project", "conn = connect(password=settings.db_password)",
                     "No secret is kept outside `.env`", "max_tokens: int", "This project's passwords are never committed"):  # fmt: skip
            with self.subTest(line=line):
                self.assertFalse(may_hold_secret(line))

    def test_lines_with_nothing_to_do_with_a_password_can_be_quoted(self):
        for line in ("SELECT id, total FROM orders WHERE total > 10", 'image: "postgres:16"', "- '5432:5432'", 'df = spark.read.csv("data/orders.csv")', "docker run -p 8080:80 app",
                     'requests.get("https://api.example.com/v1/orders")', "rm -rf $R", "abfss://raw@account.dfs.core.windows.net/orders", 'connect("orders.db")', "tests pass"):  # fmt: skip
            with self.subTest(line=line):
                self.assertFalse(may_hold_secret(line))
                self.assertEqual(redact(line), line)

    def test_a_common_word_used_as_a_password_stays_readable_elsewhere(self):
        text = "services:\n  db:\n    image: postgres:16\n    environment:\n      POSTGRES_PASSWORD: postgres\n"
        values = secret_values(text.splitlines(), hidden_lines(text))
        self.assertEqual(redact("The postgres image has no exact version", values), "The postgres image has no exact version")
        self.assertNotIn("postgres", redact("The password postgres is committed", values))
        self.assertEqual(quote("image: postgres:16", text, hidden_lines(text), 3, values), "image: postgres:16")

    def test_everyday_names_that_mix_letters_and_digits_stay(self):
        for text in ("S3KeySensor waits for s3a://raw/orders2024", "psycopg2.connect uses utf8mb4", "ADR-006 covers p95 latency", "sha256sum orders_2024q1_v2.csv", "Int64Index",
                     "fact_orders_v2 took 1200ms", "the x86_64 image", "Stage4 results", "2024-01-31T00:00:00Z"):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_a_generated_key_is_hidden_with_nothing_around_it(self):
        for value in ("Zq505xK", "9f86d081884c7d65", "a1B2c3D4e5", "xoYz12Ab34", "7c4a8d09ca37"):
            with self.subTest(value=value):
                self.assertNotIn(value, redact(f"Load {value} first"))

    def test_the_tools_own_messages_are_left_alone(self):
        for text in ("The link goes to 'docs/secrets.md', which isn't in the project", "This looks like a real password or key", "The .env file is committed to git",
                     "This looks like a real password in a URL in the git history (commit 1a2b3c4)"):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_a_very_long_line_is_quick(self):
        for text in ("password" * 20_000, "token=" * 20_000, "'" * 100_000, "://a:" * 20_000, "secret " * 20_000, "curl -u" + "=" * 100_000,
                     "://a:bbb" * 20_000 + "'", "\n".join(["curl -u" + "=" * 4_900, "://a:bbb" * 600, "password " * 500, "-u a" * 1_200] * 5)):  # fmt: skip
            with self.subTest(text=text[:10]):
                started = time.monotonic()
                redact(text)
                hidden_lines(text)
                self.assertLess(time.monotonic() - started, 5)


class Reports(unittest.TestCase):
    """The same promise, checked on what each command really prints."""

    def test_no_scan_report_shows_an_odd_password(self):
        lines = [way.format(value) + "  # TODO: move" for way in WAYS_TO_WRITE_IT.values() for value in ODD_VALUES.values()]
        text = "\n".join(lines)
        files = {"a.py": text, "b.sql": text, "run.sh": "#!/bin/bash\n" + text, "docker-compose.yml": text, "README.md": text}
        with project(files) as folder:
            result = scan(folder)
        for name, make in FORMATS.items():
            shown = make(result, show_all=True)
            for kind, value in ODD_VALUES.items():
                with self.subTest(report=name, value=kind):
                    self.assertNotIn(value, shown)

    def test_a_failed_check_does_not_print_the_line_it_failed_on(self):
        def broken(_):
            raise RuntimeError(f"can't read: password = '{FAKE_VALUE}'")

        with project({"a.py": "total = 1\n"}) as folder, mock.patch.object(registry, "CHECKS", [(("DQ-01",), broken)]):
            result = scan(folder)
        for name, make in FORMATS.items():
            with self.subTest(report=name):
                self.assertIn("RuntimeError", make(result))
                self.assertNotIn(FAKE_VALUE, make(result))

    def test_evidence_that_is_only_the_value_is_hidden(self):
        def shows_value(_):
            yield Finding("READ-05", "a.py", 1, f"The value {FAKE_VALUE} is unexplained", FAKE_VALUE)

        with project({"a.py": f'password = "{FAKE_VALUE}"\n'}) as folder, mock.patch.object(registry, "CHECKS", [(("READ-05",), shows_value)]):
            result = scan(folder)
        self.assertNotIn(FAKE_VALUE, FORMATS["json"](result))

    def test_a_review_that_quotes_a_password(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": f'x = 1\npassword = "{FAKE_VALUE}"\n'}) as folder:
            answers = Path(elsewhere) / "review.json"
            run("checklist", folder, "--output", answers)
            content = json.loads(answers.read_text(encoding="utf-8"))
            for quoted in (FAKE_VALUE, f'"{FAKE_VALUE}"', f'password = "{FAKE_VALUE}"'):
                content["extra_findings"].append({"rule": "GOV-01", "path": "a.py", "line": 2, "quote": quoted, "message": f"{FAKE_VALUE} is saved here"})
            content["scan_findings"].append({"verdict": f"password={FAKE_VALUE}", "rule": "GOV-01", "place": f"password={FAKE_VALUE}"})
            answers.write_text(json.dumps(content), encoding="utf-8")
            for form in ("json", "markdown"):
                with self.subTest(form=form):
                    code, shown = run("report", folder, "--lab-marks", "--review", answers, "--format", form)
                    self.assertEqual(code, 0)
                    self.assertNotIn(FAKE_VALUE, shown)

    def test_a_brief_or_real_review_that_holds_a_password(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"a.py": "total = 1\n"}) as folder:
            brief, real, grade = (Path(elsewhere) / name for name in ("brief.md", "real.md", "grade.json"))
            brief.write_text(f"# Tasks\n- You must log in with password: {FAKE_VALUE}\n", encoding="utf-8")
            real.write_text(
                f"Data governance and secrets\nSloppiness Level 1\n-1.09 pts\nb.py:3 — password = '{FAKE_VALUE}' is in the code\n", encoding="utf-8"
            )
            run("report", folder, "--lab-marks", "--format", "json", "--output", grade)
            for arguments in (("trace", folder, "--brief", brief), ("train", real, "--grade", grade)):
                with self.subTest(command=arguments[0]):
                    code, shown = run(*arguments)
                    self.assertEqual(code, 0)
                    self.assertIn(HIDDEN, shown)
                    self.assertNotIn(FAKE_VALUE, shown)


if __name__ == "__main__":
    unittest.main()
