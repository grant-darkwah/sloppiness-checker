"""The password finder: ways to write one, and harmless lines that look like one."""

import unittest

from examples import FAKE_VALUE
from helpers import commit, project, scan, write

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
