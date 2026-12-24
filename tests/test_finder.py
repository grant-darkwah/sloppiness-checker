"""The password finder: ways to write one, and harmless lines that look like one."""

import json
import random
import string
import time
import unittest

from examples import FAKE_VALUE
from helpers import commit, project, scan, write

from data_hygiene.password_finder import find_secrets
from data_hygiene.report import as_markdown

ORDINARY = "Accra2024!"
WAYS = {
    "python name": ("a.py", 'DB_PASSWORD = "{}"'), "python argument": ("a.py", 'connect(host="db", password="{}")'),
    "default": ("a.py", 'pw = os.getenv("DB_PASSWORD", "{}")'), "default, named": ("a.py", 'pw = env.get("DB_PASSWORD", default="{}")'),
    "spark option": ("a.py", 'df.write.option("password", "{}")'), "spark setting": ("a.py", 'spark.conf.set("fs.s3a.secret.key", "{}")'),
    "env file": ("a.env.example", "POSTGRES_PASSWORD={}"), "yaml": ("a.yml", "password: {}"),
    "compose default": ("docker-compose.yml", "      POSTGRES_PASSWORD: ${{POSTGRES_PASSWORD:-{}}}"), "json": ("a.json", '{{"db_password": "{}"}}'),
    "terraform": ("a.tf", '  master_password = "{}"'), "java settings": ("a.properties", "spring.datasource.password={}"),
    "sql": ("a.sql", "CREATE USER etl WITH PASSWORD '{}';"), "sql, identified": ("a.sql", "CREATE USER 'etl'@'db' IDENTIFIED BY '{}';"),
    "export": ("a.sh", "export PGPASSWORD='{}'"), "option": ("a.sh", "snowsql -a shop --password '{}'"), "option, no quotes": ("a.sh", "load --db-password {} --all"),
    "connection text": ("a.tmdl", '\t\tSource = Odbc.DataSource("dsn=shop;uid=etl;pwd={}")'), "document": ("README.md", "Log in with **password:** `{}`"),
    "a longer name": ("a.py", 'SNOWFLAKE_PASSWORD_SERVICE_ACCOUNT = "{}"'), "a name about a profile": ("a.env.example", "API_KEY_ETL_PROFILE={}"),
    "a name about expiry": ("a.json", '{{"probe_expiry_bot_api_key": "{}"}}'), "a value on the next line": ("a.py", 'DB_PASSWORD = (\n    "{}"\n)'), "option, equals": ("a.sh", "load --db-password={} --all"),
    "environment, in Python": ("a.py", 'os.environ["PGPASSWORD"] = "{}"'), "with a type": ("a.py", 'db_password: str = "{}"'),
    "wrapped": ("a.py", 'password: SecretStr = SecretStr("{}")'), "after a placeholder": ("a.json", '{{"api_key": "your-key", "password": "{}"}}'),
    "dbt default": ("profiles.yml", "password: \"{{{{ env_var('DBT_PASSWORD', '{}') }}}}\""), "export, no quotes": ("a.sh", "export DB_PASSWORD={}"),
    "before a command": ("a.sh", "PGPASSWORD={} psql -h db"), "for a container": ("README.md", "    docker run -e POSTGRES_PASSWORD={} postgres:17"),
    "dockerfile": ("Dockerfile", "ENV DB_PASSWORD {}"), "in an address": ("a.py", 'url = f"https://api.shop.com/orders?access_token={}&page=1"'),
    "database text": ("a.py", 'connect("host=db dbname=shop user=etl password={}")'), "no user name": ("a.py", 'r = Redis.from_url("redis://:{}@cache:6379")'),
    "sql, no quotes": ("a.sql", "CREATE USER etl IDENTIFIED BY {};"), "terraform default": ("a.tf", 'variable "db_password" {{\n  default = "{}"\n}}'),
    "hadoop": ("a.xml", "<property><name>fs.s3a.secret.key</name>\n<value>{}</value></property>"), "name and value": ("a.json", '{{"name": "DB_PASSWORD", "value": "{}"}}'),
    "kubernetes": ("a.yml", "env:\n  - name: DB_PASSWORD\n    value: {}"), "a login": ("a.py", 'requests.get(url, auth=("etl", "{}"), timeout=5)'),
    "mysql": ("a.sh", "mysqldump -u etl -p{} shop > shop.sql"),
    "sql server": ("a.sql", "CREATE LOGIN etl WITH PASSWORD = N'{}';"), "set password": ("a.sql", "SET PASSWORD FOR 'etl'@'%' = '{}';"),
    "or": ("a.py", 'pw = os.getenv("DB_PASSWORD") or "{}"'), "config": ("a.py", 'pw = config("DB_PASSWORD", default="{}")'), "env.str": ("a.py", 'pw = env.str("DB_PASSWORD", "{}")'),
    "field": ("a.py", 'class A:\n    password: str = Field(default="{}")'), "argument": ("a.py", 'parser.add_argument("--password", help="x", default="{}")'),
    "three quotes": ("a.py", 'password = """{}"""'), "mysql, in quotes": ("a.sh", "mysql -uroot -p'{}' shop"), "docker login": ("a.sh", "docker login -u etl -p {} hub.shop.com"),
    "sqlcmd": ("a.sh", "sqlcmd -S db -U etl -P '{}'"), "airflow user": ("a.sh", "airflow users create -u etl -p {} -r Admin"), "redis": ("docker-compose.yml", "    command: redis-server --requirepass {}"),
    "literal": ("a.sh", "kubectl create secret generic db --from-literal=password={}"), "item in quotes": ("docker-compose.yml", '      - "POSTGRES_PASSWORD={}"'),
    "all on one line": ("a.yml", "db: {{user: etl, password: {}}}"), "short name": ("a.yml", "pass: {}"), "short name, capitals": ("a.env.example", "PG_PASS={}"), "written down": ("README.md", "- **Password:** {}"),
    "in a comment": ("a.py", "# the prod db password is {}"), "with quotes in between": ("a.py", """conn(user="o'neil", password="{}")"""),
    "web address": ("a.py", 'engine = create_engine("postgresql://etl:{}@db.shop.com:5432/shop")'),
}  # fmt: skip
HARMLESS = {
    "read from the environment": ("a.py", 'DB_PASSWORD = os.environ["DB_PASSWORD"]'), "a placeholder as a default": ("a.py", 'os.getenv("DB_PASSWORD", "change_me")'),
    "a setting": ("a.yml", "password: ${DB_PASSWORD}"), "a setting with no default": ("a.yml", "password: ${DB_PASSWORD:?missing}"),
    "a stored secret": (".github/workflows/w.yml", "password: ${{ secrets.DB_PASSWORD }}"), "dbt": ("profiles.yml", "password: \"{{ env_var('DB_PASSWORD') }}\""),
    "a secret's name": ("a.py", 'secret_name = "prod/shop/warehouse"'), "a header's name": ("a.py", 'API_KEY_HEADER = "X-Api-Key"'),
    "a secret's file": ("a.yml", "password_file: /run/secrets/db_password"), "a sentence": ("README.md", "Use the --password option to log in."),
    "a setting in a document": ("README.md", "The password: `DB_PASSWORD` in your settings file."), "a column list": ("a.py", 'columns = ("password", "created_at")'),
    "dropping a column": ("a.py", 'df = df.drop("password", "created_at")'), "a variable": ("a.sh", 'psql --password "$DB_PASSWORD"'),
    "terraform": ("a.tf", "password = var.db_password"), "a commit": (".github/workflows/w.yml", "- uses: actions/checkout@" + "a1b2" * 10),
    "a checksum": ("requirements.txt", "pandas==3.1.1 --hash=sha256:" + "a1b2" * 16), "a file in storage": ("a.py", 'key = "raw/orders/2026/12/24/orders.parquet"'),
    "a token count": ("a.py", 'max_tokens = "409600"'), "sql with a variable": ("a.sql", "ALTER USER etl PASSWORD '${DB_PASSWORD}';"),
    "AWS's own login command": ("a.sh", "aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 123456789012.dkr.ecr.us-east-1.amazonaws.com"),
    "a secret's place in AWS": ("a.sh", 'aws secretsmanager get-secret-value --secret-id "prod/warehouse/login-1"'), "the same in Python": ("a.py", 'client.get_secret_value(SecretId="prod/warehouse/login")'),
    "a secret's name in Google Cloud": ("a.sh", "gcloud secrets versions access latest --secret=warehouse-db-v2"), "a mapped secret": ("a.sh", "gcloud run deploy --set-secrets=DB_PASSWORD=warehouse-login:1"),
    "a build secret": ("a.sh", "docker build --secret id=npmrc,src=~/.npmrc ."), "a limit": ("a.sh", "ask --max-tokens 100000 --tokenizer bert-base-v2"),
    "a lifetime": ("a.py", 'os.getenv("ACCESS_TOKEN_EXPIRE_SECONDS", "604800")'), "an issuer": ("a.py", 'os.getenv("TOKEN_ISSUER", "https://login.example.com/")'),
    "the last page": ("a.py", 'page = answer.get("next_page_token", "finished")'), "no login": ("a.py", 'user = headers.get("X-Auth-Token", "anonymous")'),
    "no password": ("a.py", 'cfg.get("password", "missing")'),
    "shared with a called workflow": (".github/workflows/w.yml", "    secrets: inherit"), "a Postgres setting": ("a.conf", "password_encryption = scram-sha-256"),
    "a chart's setting": ("values.yaml", "existingSecret: shop-warehouse-1"), "a made-up token": ("a.env.example", "GITHUB_TOKEN=" + "gh" + "p_" + "x" * 36),
    "a column's type": ("a.py", 'dtype = {"token": "string"}'), "a tokenizer": ("a.py", 'tokenizer = "cl100k_base"'), "a state": ("a.py", "password_status = 'expired'"),
    "a folder": ("a.yml", "secrets_dir: ./secrets"), "a column": ("a.py", 'columns = {"pwd": "password_hash"}'), "filled in by a build": ("a.properties", "ssl.password=@keystore.password@"),
    "something to do": ("a.env.example", "DB_PASSWORD=TODO_SET_ME"), "a style": ("a.css", ".sk-spinner-double-bounce-container { color: red }"),
    "a command's answer": ("a.sh", "export TOKEN=$(cat /run/token1)"), "an argument": ("a.sh", "PASSWORD=$1"), "a call": ("a.yml", "password: get_password1()"),
    "a type": ("a.py", "class A:\n    password: Optional[str] = None\n    token: OAuth2Token\n"), "parts of a text": ("a.py", """url = "password='" + password1 + "'\""""),
    "one argument of many": ("a.py", "connect(host=host, user=user, password=password_1, port=1)"), "the number of a service": ("a.py", 'service_key = "2024-ACC-01"'),
    "a page of results": ("a.py", 'url = "https://api.shop.com/orders?page_token=next"'), "an app's number": ("a.yml", "app_id: 123456789"),
    "what a password needs": ("README.md", "The password: 8-character minimum, and the token is SHA256"),     "a model's token": ("a.py", 'pad_token = "<|endoftext|>"'), "a chart's key": ("values.yaml", "adminPasswordKey: postgres-password"), "psql's variable": ("a.sql", "CREATE USER etl PASSWORD :'etl_password';"),
    "a renamed column": ("a.py", 'df.rename(columns={"token": "session_token_id"})'), "a kind of token": ("a.sql", "SELECT id FROM logins WHERE token = 'refresh_token';"),
    "a variable's name": ("a.py", 'api_key="OPENAI_API_KEY"'), "a store": ("a.yml", "password: ref+awssecrets://prod/db1#password"), "a budget": ("a.yml", "token_budget: 200000"),
    "a pattern": ("a.py", 'token_pattern = r"(?u)[a-z]{2,}"'), "a first pass": ("a.py", 'first_pass = "cleaning"'),
    "a test's key": ("a.py", 'api_key = "test-key-123"'), "AWS's example": ("a.py", 'key_id = "AKIA' + 'IOSFODNN7EXAMPLE"'),
    "the start of Microsoft's test key": ("a.py", 'x = "AccountKey=' + "Eby8vdM02xNOcqFlq" + "a1B2" * 17 + 'a=="'),
}  # fmt: skip


def found(files):
    with project(files) as folder:
        result = scan(folder)
    return [finding for finding in result.findings if finding.rule_id == "GOV-01"]


class Finder(unittest.TestCase):
    def test_each_way_to_write_one(self):
        for way, (name, line) in WAYS.items():
            for value in (FAKE_VALUE, ORDINARY):
                with self.subTest(way=way, value=value):
                    self.assertEqual(len({finding.line for finding in found({name: line.format(value) + "\n"})}), 1)

    def test_harmless_lines(self):
        for what, (name, line) in HARMLESS.items():
            with self.subTest(what=what):
                self.assertEqual(found({name: line + "\n"}), [])

    def test_a_random_value_counts_even_when_the_name_says_it_is_only_a_name(self):
        self.assertTrue(found({"a.py": f'SECRET_NAME = "{FAKE_VALUE}"\n'}))

    def test_generated_passwords_with_any_signs(self):
        letters, chance = string.ascii_letters + string.digits, random.Random(7)  # noqa: S311 - only for test data
        for maker, signs in {"password manager": "!@#$%^&*", "terraform": "!@#$%&*()-_=+[]{}<>:?", "aws": string.punctuation}.items():
            values = ["".join(chance.choices(letters + signs, k=chance.choice((16, 24, 32)))) for _ in range(200)]
            missed = [value for value in values if not find_secrets(f"DB_PASSWORD = {value!r}\n")]
            with self.subTest(maker=maker):
                self.assertLess(len(missed), 10)
        for value in ("Winter$2026", "Shop(123", "Test@2024", "50%off!Now"):
            with self.subTest(value=value):
                self.assertTrue(find_secrets(f'DB_PASSWORD = "{value}"\n'))
        self.assertTrue(find_secrets("Password: Accra2024\n"))

    def test_a_command_in_a_notebook(self):
        cell = {"cell_type": "code", "source": f"%sql postgresql://etl:{FAKE_VALUE}@db.shop.com/shop\n"}
        self.assertTrue(found({"a.ipynb": json.dumps({"cells": [cell], "metadata": {}, "nbformat": 4})}))

    def test_a_password_is_hidden_in_the_other_files_too(self):
        files = {"a.py": f'DB_PASSWORD = "{FAKE_VALUE}"\n', "b.py": f'run_job("{FAKE_VALUE}")  # TODO: check\n'}
        with project(files) as folder:
            self.assertNotIn(FAKE_VALUE, as_markdown(scan(folder), show_all=True))

    def test_half_a_key_is_never_shown(self):
        key = "h" + "f_" + "aBcDeFgHiJ" * 3 + "aBcD"
        for cut in range(40, 100, 7):
            line = f"UPDATE links SET colour = 'blue', note = '{'x' * cut}', hug = '{key}';\n"  # noqa: S608 - only text to scan
            with self.subTest(cut=cut), project({"change.sql": line}) as folder:
                self.assertNotIn(key[:9], as_markdown(scan(folder), show_all=True))

    def test_many_password_words_are_still_quick(self):
        for name, text in {"one long line": "token" * 2000, "sentences": "We refreshed the access token and carried on.\n" * 2000,
                           "lines of settings": "token_count_1 = 5\n" * 8000, "a long run": "a" * 60000 + "password",
                           "one line of settings": '{"token_count_1": 5, "password_length": 12}, ' * 2000}.items():  # fmt: skip
            with self.subTest(text=name):
                start = time.process_time()
                find_secrets(text, settings_file=True)
                self.assertLess(time.process_time() - start, 3)

    def test_an_encoded_sign_in_a_web_address(self):
        self.assertTrue(found({"a.py": f'url = "postgresql://etl:{FAKE_VALUE}%40@db.shop.com/shop"\n'}))

    def test_old_ones_are_found_however_they_were_written(self):
        for way in ("sql, identified", "compose default", "connection text"):
            name, line = WAYS[way]
            with self.subTest(way=way), project({name: line.format(FAKE_VALUE) + "\n"}, ("feat: a",)) as folder:
                write(folder, {name: "x: 1\n"})
                commit(folder)
                self.assertEqual([f.path for f in scan(folder).findings if f.rule_id == "GOV-01"], [name])


if __name__ == "__main__":
    unittest.main()
