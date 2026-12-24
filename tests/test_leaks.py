"""Every way a review of 0.4.1 got a made-up password into a report. Each goes through the real commands."""

import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import ROOT, project, scan

from data_hygiene.cli import main
from data_hygiene.report import FORMATS
from data_hygiene.scanner import load_baseline, save_baseline
from data_hygiene.settings import load_settings

# Each made-up password is different, so a leak names its line. One kind looks generated, the other is a plain word.
MARK = re.compile(r"Zq\d{3}xK|zq[a-z]{2}kx")
SHELL = """
echo x | sudo docker login -u etl -p @@ registry.local
airflow variables set db_password @@
export PASS=@@
DB_PW=@@
SNOWPASS=@@
curl https://hooks.slack.com/services/T0A1/B0B2/@@
curl -H "X-Auth: @@" http://localhost/
curl "http://api.weather.example/data?q=Accra&appid=@@"
curl "https://shop.example/api/load?code=@@"
curl "https://api.shop.example/v1/orders?key=@@"
sshpass -p '@@' ssh etl@host
pip install git+https://@@@github.com/shop/lib.git
redis-cli -a @@ ping
echo "machine api.shop.example login etl password @@" > ~/.netrc
spark-submit --conf "spark.hadoop.fs.s3a.secret.key @@" x.py
psql -c "ALTER USER etl PASSWORD '@@'"
wget --http-password=@@ http://x
sqlplus etl/@@@db @load.sql
snowsql -a acct -u etl -p @@
echo "@@" | docker login -u etl --password-stdin
az login --service-principal -u app -p @@ --tenant t
az storage blob upload --account-name shop --sas-token "sv=2024&sig=@@"
curl -X POST localhost/x -d 'grant_type=client_credentials&client_secret=@@'
curl -H 'Authorization: Token @@' localhost
curl -H 'PRIVATE-TOKEN: @@' localhost
keytool -storepass @@ -keypass @@
sudo mysql -h db -uroot -p@@ shop
mysql --password @@
curl -d "{\\"user\\":\\"etl\\",\\"password\\":\\"@@\\"}" http://localhost:8080/login
aws configure set aws_secret_access_key @@
DSN="host=db password=ab&@@"
curl redis://:@@@cache:6379
export DATABRICKS_PAT=@@
STRIPE_KEY="@@"
mc alias set lake http://minio.shop.example:9000 etl @@
airflow users create -r Admin -u admin -p @@ -e a@shop.example
echo @@ > secrets/db_password.txt
redis-server --requirepass @@
cqlsh db -u etl -p @@
"""
PYTHON = """
DB = {"user": "etl", "pass": "@@"}
creds = ("etl", "@@")
conn = snowflake.connector.connect("etl", "@@", "acct")
user.set_password("@@")
f = Fernet(b"@@")
user, password = "etl", "@@"
spark.conf.set("fs.azure.account.key.companydatalakeprodeu01.dfs.core.windows.net", "@@")
spark.conf.set(f"fs.azure.account.key.{account}.dfs.core.windows.net", "@@")
os.environ.update({"PGUSER": "etl", "PGPASSWORD": "@@"})
if password in ("@@", "x"): pass
PASSWORDS = {"etl": "@@"}
client = Minio("h", "etl", "@@")
password: Final[str] = "@@"
pw = "@@"
r = requests.get("https://api.shop.example", params={"q": "Accra", "appid": "@@"})
r = requests.get("https://api.shop.example", headers={"X-Auth": "@@"})
r = requests.get("http://localhost:8080/orders", auth=("etl", "@@"))
server.login("etl@shop.example", "@@")
subprocess.run(["mysql", "-u", "root", "-p@@", "shop"])
conn = cx_Oracle.connect("etl/@@@db:1521/ORCL")
url = URL.create("postgresql", "etl", "@@", "db")
password = os.environ["DB_PASSWORD"]  # was @@ on dev
jwt.encode(payload, "@@", algorithm="HS256")
connect(host="db", password=args.password or "@@")
connect(host="db", password=PREFIX + "@@")
connect(host="db", password=x if x else "@@")
password = os.environ["DB_PASSWORD"]  # rotate this, it was "@@"
setting = {"name": "DB_PASSWORD", "value": "@@"}
engine = create_engine(f"postgresql+psycopg2://{os.environ['PGUSER']}:@@@db/shop")
engine = create_engine("postgresql+psycopg2://loader:Str0ng@Warehouse@@@db.shop.example:5432/orders_and_payments")
"""
SPLIT = {
    "k8s.yml": "env:\n  - name: DB_PASSWORD\n    value: @@\n  - value: @@\n    name: API_TOKEN\n",
    "db.tf": 'variable "db_password" {\n  type      = string\n  sensitive = true\n  default   = "@@"\n}\n',
    "load.py": 'import os\npassword = os.getenv(\n    "DB_PASSWORD",\n    "@@",\n)\nTOKEN = \\\n    "@@"\n',
    "seed.sql": "INSERT INTO app_users (login, password)\nVALUES\n    ('admin', '@@'),\n    ('etl', '@@');\nSELECT * FROM orders;\n",
    "profiles.yml": "shop:\n  outputs:\n    dev:\n      user: etl\n      pass: @@\n",
    "docker-compose.yml": "services:\n  db:\n    image: postgres\n    ports:\n      - '5432:5432'\n    environment:\n      AIRFLOW_CONN_DB: '{\"login\": \"etl\", \"password\": \"@@\"}'\n",
    "hive-site.xml": "<property>\n  <name>javax.jdo.option.ConnectionPassword</name>\n  <value>@@</value>\n</property>\n",
    "compose.yml": "services:\n  db:\n    healthcheck:\n      test: [\"CMD\", \"mysqladmin\", \"ping\", \"-p@@\"]\n    environment:\n      NEO4J_AUTH: neo4j/@@\n      DB_PASSWORD: ${DB_PASSWORD}  # was @@ before\n      API_TOKEN: ${API_TOKEN:-@@}\n",
    "login.sh": "#!/bin/bash\ndocker login \\\n  -u etl \\\n  -p@@ \\\n  registry.local\n",
    "calls.py": "conn = pymysql.connect(\n    'db',\n    'etl',\n    '@@',\n)\nr = get(url, auth=(\n    'etl',\n    '@@',\n))\nparser.add_argument(\n    '--db-password',\n    type=str,\n    default='@@',\n)\n",
    "spark-defaults.conf": "spark.hadoop.fs.s3a.secret.key   @@\n",
    "users.sql": "CREATE TABLE app_users (id INT, login TEXT, password TEXT);\nINSERT INTO app_users VALUES (1, 'admin', '@@');\nINSERT INTO people (\n    login,\n    password,\n    email,\n    city,\n    country\n)\nVALUES ('etl', '@@', 'a', 'b', 'c');\n",
    "out.txt": " login | password\n-------+----------\n admin | @@\n\n+-----+--------+\n|login|password|\n+-----+--------+\n|etl  |@@  |\n+-----+--------+\n",
    "seed.csv.txt": "login,password,role\nadmin,@@,owner\n",
    "ssm.tf": "resource \"aws_ssm_parameter\" \"db\" {\n  name  = \"/shop/db_password\"\n  value = \"@@\"\n}\n",
    "secret.yaml": "kind: Secret\nmetadata:\n  name: shop\nstringData:\n  warehouse: @@\n",
    "app.toml": "[credentials]\nwarehouse = \"@@\"\n",
    "notes.md": "# Notes\n\nThe password for the etl user is @@, change it later.\n\nUse @@ as the password.\n\n- `DB_PASSWORD` - @@\n",
    "README.md": "# Orders\n\n| User | Password |\n|---|---|\n| etl | @@ | extra |\n| admin | @@ |\n\nRun it from any folder.\n",
}  # fmt: skip


def numbered(text, start, plain):
    """Replace each @@ with its own made-up password."""
    count = iter(range(start, start + 100))

    def made_up(_):
        number = next(count)
        return f"zq{chr(97 + number // 26)}{chr(97 + number % 26)}kx" if plain else f"Zq{number}xK"

    return re.sub("@@", made_up, text)


def run(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(item) for item in arguments])
    return code, out.getvalue() + err.getvalue()


def risky_project(plain=True):
    """Each line breaks a rule too, so the scanner has a reason to quote it."""
    files = {}
    for suffix, text, top, start in (("sh", SHELL, "#!/bin/bash\n", 100), ("py", PYTHON, '"""Load."""\n', 200)):
        for number, line in enumerate(numbered(text, start, plain).strip().splitlines(), 1):
            files[f"{suffix}/line{number}.{suffix}"] = f"{top}{line}  # TODO: vault\n"
    for number, (name, text) in enumerate(SPLIT.items()):
        files[f"split{number}/{name}" if name != "README.md" else name] = numbered(text, 300 + number * 10, plain)
    return files


class Leaks(unittest.TestCase):
    def assert_no_password(self, shown, where):
        self.assertEqual(sorted(set(MARK.findall(shown))), [], where)

    def test_no_scan_report_shows_one(self):
        for plain in (True, False):
            with project(risky_project(plain), ("feat: set the new password to Zq400xK and then describe the rest of this much too long message",)) as folder:
                result = scan(folder)
            self.assertGreater(len(result.findings), 60)
            for name, make in FORMATS.items():
                with self.subTest(report=name, plain=plain):
                    self.assert_no_password(make(result, show_all=True), name)

    def test_the_website_shows_none_near_a_problem(self):
        with project(risky_project()) as folder, tempfile.TemporaryDirectory() as elsewhere:
            output, progress = Path(elsewhere) / "out.json", Path(elsewhere) / "progress"
            command = [sys.executable, ROOT / "website/worker.py", folder, "--output", output, "--progress", progress]
            subprocess.run(command, check=True, timeout=120)
            shown = output.read_text(encoding="utf-8")
        self.assertIn('"code"', shown)
        self.assert_no_password(shown, "website")

    def test_dismissed_findings_and_their_reasons_show_none(self):
        files = risky_project()
        value = next(match[0] for text in files.values() for match in MARK.finditer(text))
        files[".data-hygiene.toml"] = "".join(
            f'[[exceptions]]\nrule = "{rule}"\npath = "*"\nreason = "The password {value} is only for tests"\n' for rule in ("GOV-01", "REL-14", "READ-05")
        )
        with project(files) as folder:
            result = scan(folder, load_settings(None, folder))
        self.assertGreater(len(result.dismissed), 5)
        for name, make in FORMATS.items():
            with self.subTest(report=name):
                self.assert_no_password(make(result, show_all=True), name)

    def test_a_review_that_quotes_them_shows_none(self):
        for plain in (True, False):
            with self.subTest(plain=plain):
                self.check_a_review(risky_project(plain), plain)

    def check_a_review(self, files, plain):
        with project(files) as folder, tempfile.TemporaryDirectory() as elsewhere:
            answers = Path(elsewhere) / "review.json"
            run("checklist", folder, "--lab-marks", "--output", answers)
            self.assert_no_password(answers.read_text(encoding="utf-8"), "checklist")
            content = json.loads(answers.read_text(encoding="utf-8"))
            for path, text in files.items():
                for number, line in enumerate(text.splitlines(), 1):
                    for value in MARK.findall(line):
                        for quoted in (line, value, line[line.index(value) :]):
                            content["extra_findings"].append({"rule": "GOV-01", "path": path, "line": number, "quote": quoted, "message": "A login is committed" if plain else f"The value {value} is committed"})
            name = next(iter(content["levels"]))
            content["levels"][name] = {"level": 2, "reason": "The warehouse password Zq203xK is committed"}
            answers.write_text(json.dumps(content), encoding="utf-8")
            for form in ("json", "markdown"):
                code, shown = run("report", folder, "--lab-marks", "--review", answers, "--format", form)
                self.assertEqual(code, 0)
                self.assertIn("[hidden]", shown)
                self.assert_no_password(shown, form)

    def test_a_brief_shows_none(self):
        brief = "# Tasks\n- You must connect with username etl and password Zq500xK\n- The password is Zq501xK, so use it\n- Log in as user etl with password sunshine\n- You must run sqlplus etl/zqaakx@db to load it\n- The password for the etl user is zqabkx, and it must work\n- No password or secret may be in any file you commit\n\n| User | Password |\n|---|---|\n| you must use etl | Zq502xK |\n"
        with project({"a.py": "total = 1\n"}) as folder, tempfile.TemporaryDirectory() as elsewhere:
            path = Path(elsewhere) / "brief.md"
            path.write_text(brief, encoding="utf-8")
            code, shown = run("trace", folder, "--brief", path)
        self.assertEqual(code, 0)
        self.assert_no_password(shown, "trace")
        self.assertNotIn("sunshine", shown)
        self.assertIn("You must connect with username etl", shown)
        self.assertIn("No password or secret may be in any file you commit", shown)


class Identity(unittest.TestCase):
    """Hiding text must not make two problems look like one."""

    FIRST = "#!/bin/bash\nset -euo pipefail\nTOKEN=$(curl -s http://localhost:8080/login)\n"
    SECOND = "TOKEN=$(curl -s https://billing.example/login)\n"

    def test_a_second_problem_that_reads_the_same_is_still_new(self):
        with project({"run.sh": self.FIRST}) as folder, tempfile.TemporaryDirectory() as elsewhere:
            saved = Path(elsewhere) / "baseline.json"
            save_baseline(saved, scan(folder))
            (folder / "run.sh").write_text(self.FIRST + self.SECOND, encoding="utf-8")
            new = scan(folder, baseline=load_baseline(saved)).findings
        self.assertIn("REL-14", {finding.rule_id for finding in new})

    def test_every_finding_has_its_own_mark(self):
        with project(risky_project() | {"run.sh": self.FIRST + self.SECOND}) as folder:
            marks = [finding.fingerprint for finding in scan(folder).findings]
        self.assertEqual(len(marks), len(set(marks)))


if __name__ == "__main__":
    unittest.main()
