"""The scan does each piece of work once, and twice the files take about twice the work.

These count steps, not seconds, so a busy computer can't make them fail.
"""

import ast
import cProfile
import pstats
import unittest
from unittest import mock

from helpers import project

from data_hygiene import password_finder, secret_lines
from data_hygiene.scanner import scan

SQL = """BEGIN;
CREATE TABLE IF NOT EXISTS sales.{name} (id integer PRIMARY KEY, {name}_total numeric(12, 2) NOT NULL);
INSERT INTO sales.{name} (id, {name}_total)
SELECT o.id, sum(o.{name}_amount) FROM raw.{name}_orders AS o WHERE o.{name}_status <> 'void' GROUP BY o.id;
COMMIT;
"""
PYTHON = '''"""Load the {name} orders."""
import requests


def load_{name}(url, connection):
    """Read one page of {name} and save it."""
    rows = requests.get(url, timeout=30).json()["{name}"]
    for row in rows:
        connection.execute("INSERT INTO raw.{name}_orders VALUES (%s, %s)", (row["{name}_id"], row["{name}_amount"]))
    return len(rows)
'''


def many(count):
    """A project with this many different files of code, and their notes."""
    files = {"README.md": "# Orders\n\nLoads the orders.\n"}
    for number in range(count // 2):
        name = f"part{chr(97 + number % 26)}{number}"
        files[f"sql/{name}.sql"] = SQL.format(name=name)
        files[f"load/{name}.py"] = PYTHON.format(name=name)
    return files


class Speed(unittest.TestCase):
    def setUp(self):
        password_finder.secret_places.cache_clear()
        secret_lines.hidden_lines.cache_clear()

    def test_each_file_is_read_as_code_once(self):
        with project(many(20)) as folder, mock.patch.object(ast, "parse", wraps=ast.parse) as parse:
            scan(folder)
        self.assertEqual(parse.call_count, 10)

    def test_copies_are_searched_for_passwords_once(self):
        files = {f"copy{number}.yml": "db:\n  host: warehouse\n" * 50 for number in range(12)}
        with project(files, commits=["feat: add", "docs: say why"]) as folder:
            scan(folder)
        self.assertLessEqual(password_finder.secret_places.cache_info().misses, 2)

    def test_the_work_grows_with_the_files_and_no_faster(self):
        steps = {}
        for count in (10, 80, 320):  # the first one only gets everything loaded
            with project(many(count)) as folder, cProfile.Profile() as profile:
                scan(folder)
            steps[count] = pstats.Stats(profile).total_calls
        self.assertLess(steps[320] / steps[80], 4.4)


if __name__ == "__main__":
    unittest.main()
