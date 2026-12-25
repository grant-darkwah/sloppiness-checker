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
from data_hygiene.checks import registry
from data_hygiene.checks.airflow import dag_files
from data_hygiene.checks.python_code import called, parse
from data_hygiene.checks.sql import in_files
from data_hygiene.code_tree import walk
from data_hygiene.project import Project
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


DAG = "from airflow import DAG\n\nwith DAG('daily', schedule='@daily') as dag:\n    pass\n"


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
        texts = ("db:\n  host: warehouse\n" * 50, "db:\n  host: lake\n" * 50)
        files = {f"copy{number}.yml": texts[number % 2] for number in range(12)}
        with project(files) as folder:
            scan(folder)
        self.assertEqual(password_finder.secret_places.cache_info().misses, 2)

    def test_what_many_checks_ask_for_is_worked_out_once(self):
        with project({**many(4), "dags/daily.py": DAG}) as folder:
            opened = Project(folder)
            tree = parse(opened.python[0])
            call = next(node for node in walk(tree) if isinstance(node, ast.Call))
            self.assertIs(walk(tree), walk(tree))
            self.assertIs(in_files(opened), in_files(opened))
            self.assertIs(dag_files(opened), dag_files(opened))
            self.assertEqual(len(dag_files(opened)), 1)
            self.assertEqual(called(call), "DAG")
            call._called = "kept"
            self.assertEqual(called(call), "kept")

    def test_an_ordinary_line_never_reaches_the_slow_search(self):
        with mock.patch.object(secret_lines, "LOGIN") as slow:
            for line in f"{SQL}{PYTHON}".replace("INSERT", "SELECT").replace("connection", "database").splitlines():
                secret_lines.is_login(line)
        slow.search.assert_not_called()

    def test_the_work_of_each_check_grows_with_the_files_and_no_faster(self):
        steps = {}
        for count in (10, 40, 160):  # the first one only gets everything loaded
            with project(many(count)) as folder:
                opened = Project(folder)
                for _, function in registry.CHECKS:
                    with cProfile.Profile() as profile:
                        list(function(opened))
                    steps[function.__name__, count] = pstats.Stats(profile).total_calls
        for _, function in registry.CHECKS:
            few, many_files = steps[function.__name__, 40], steps[function.__name__, 160]
            with self.subTest(check=function.__name__):
                self.assertLess(many_files, 4.4 * few + 200)


if __name__ == "__main__":
    unittest.main()
