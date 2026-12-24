"""Planted problems for the rules added in 0.6.0, and correct code that looks like them."""

import json
import time
import unittest

from helpers import broken_rules, project, scan
from topic_examples import GOOD_REPORT, GOOD_WORKFLOW, SALES, WORKFLOW, altered

from data_hygiene.tmdl import read_bim, read_tmdl

RISKY = {
    "REL-21": (
        "DELETE FROM orders;",
        "-- INSERT INTO orders is done by hand\nDELETE FROM orders;",
        "delete from shop.orders",
        'UPDATE "orders" SET total = 0;',
        "UPDATE orders\nSET total = total * 1.1,\n    status = 'new';",
        "BEGIN; DELETE FROM orders; INSERT INTO customers SELECT id FROM people; COMMIT;",
    ),
    "REL-22": (
        "DROP TABLE orders;",
        "DROP TABLE IF EXISTS shop.orders CASCADE;",
        "DROP SCHEMA gold CASCADE;",
        "DROP DATABASE `shop`;",
        "TRUNCATE orders;",
        "TRUNCATE TABLE orders, customers;\nINSERT INTO orders SELECT id FROM new_orders;",
        "DROP TABLE [dbo].[orders];",
        "DROP TABLE " + ", ".join(f"t{number}" for number in range(3000)) + ";",
    ),
    "COR-21": (
        "SELECT o.id FROM orders o, customers c;",
        "SELECT o.id, c.name FROM orders o, customers c WHERE o.total > 5 AND c.country = 'Ghana';",
        "SELECT o.id FROM orders o, customers c, regions r WHERE o.customer_id = c.id;",
        "WITH big AS (SELECT o.id FROM orders o, products p) SELECT id FROM big;",
        "SELECT o.id FROM orders o JOIN customers c;",
        "SELECT o.id FROM orders o INNER JOIN customers c WHERE o.total > 5;",
        "SELECT sum(o.total) FROM orders o JOIN customers c ON c.id = o.customer_id, calendar d;",
    ),
    "GOV-13": (
        "GRANT ALL ON orders TO PUBLIC;",
        "GRANT SELECT ON TABLE gold.sales TO ROLE PUBLIC;",
        "GRANT ALL PRIVILEGES ON *.* TO 'etl'@'%';",
        "CREATE ROLE loader LOGIN SUPERUSER;",
        "GRANT SELECT ON gold.sales TO etl, PUBLIC;",
        "GRANT SELECT ON TABLE gold.sales TO `account users`;",
    ),
}
SAFE = {
    "REL-21": (
        "DELETE FROM orders WHERE order_date < '2020-01-01';",
        "BEGIN; DELETE FROM shop.orders; INSERT INTO shop.orders SELECT id FROM new_orders; COMMIT;",
        "BEGIN; DELETE FROM orders; \\copy orders FROM 'orders.csv' CSV\nCOMMIT;",
        "DELETE FROM staging_orders;",
        "DELETE FROM orders;\nCOPY INTO orders FROM @landing;",
        "DELETE FROM dbo.orders;\nINSERT dbo.orders (id) VALUES (1);",
        "DELETE FROM orders;\nMERGE dbo.orders AS o USING new_orders AS n ON o.id = n.id WHEN NOT MATCHED THEN INSERT (id) VALUES (n.id);",
        "DELETE FROM orders;\nINSERT /*+ APPEND */ INTO orders SELECT id FROM new_orders;",
        "ALTER TABLE orders ADD COLUMN currency text;\nUPDATE orders SET currency = 'GHS';",
        "-- Every row changes: the shop moved to a new currency.\nUPDATE orders SET currency = 'GHS';",
        "UPDATE orders SET total = n.total FROM new_orders n WHERE n.id = orders.id;",
        "INSERT INTO orders (id) VALUES (1) ON CONFLICT (id) DO UPDATE SET total = 1;",
        "MERGE INTO orders o USING new_orders n ON o.id = n.id WHEN MATCHED THEN UPDATE SET total = n.total;",
    ),
    "REL-22": (
        "DROP TABLE IF EXISTS orders;\nCREATE TABLE orders (id int PRIMARY KEY);",
        "DROP TABLE `shop`.`orders`;\nCREATE TABLE `shop`.`orders` (id int PRIMARY KEY);",
        "DROP TABLE orders;\nALTER TABLE orders_new RENAME TO orders;",
        "CREATE TEMP TABLE picked (id int);\nSELECT 1;\nDROP TABLE picked;",
        "TRUNCATE orders;\nCOPY orders FROM '/data/orders.csv' CSV;",
        "DROP SCHEMA IF EXISTS gold CASCADE;\nCREATE SCHEMA gold;",
        "ALTER TABLE orders DROP COLUMN notes;",
        "DROP TABLE IF EXISTS {}.orders;\nCREATE TABLE IF NOT EXISTS {}.orders (id int PRIMARY KEY);",
        "DROP INDEX orders_by_day;",
        "TRUNCATE TABLE orders;\nCOPY INTO orders FROM @landing;",
        "TRUNCATE TABLE orders;\nLOAD DATA INFILE 'orders.csv' INTO TABLE orders;",
        "TRUNCATE TABLE orders;\nREPLACE INTO orders SELECT id FROM new_orders;",
        "TRUNCATE TABLE orders;\nINSERT IGNORE INTO orders SELECT id FROM new_orders;",
        "DROP TABLE orders;\nEXEC sp_rename 'orders_new', 'orders';",
        "DROP TABLE IF EXISTS orders_old;\nALTER TABLE orders RENAME TO orders_old;",
        "TRUNCATE TABLE [dbo].[orders];\nBULK INSERT [dbo].[orders] FROM 'orders.csv';",
    ),
    "COR-21": (
        "SELECT o.id FROM orders o, customers c WHERE c.id = o.customer_id;",
        "SELECT o.id FROM orders o CROSS JOIN customers c;",
        "SELECT id, name FROM orders, customers WHERE customer_id = person_id;",
        "SELECT o.id, t.total FROM orders o, (SELECT sum(total) AS total FROM orders) t;",
        "WITH bounds AS (SELECT max(day) AS last FROM orders) SELECT o.id FROM orders o, bounds b WHERE o.day > b.last;",
        "SELECT o.id, tag FROM orders o, unnest(o.tags) AS tag;",
        "SELECT o.id, l.price FROM orders o, LATERAL (SELECT price FROM lines WHERE order_id = o.id) l;",
        "SELECT o.id FROM orders o, prices p WHERE o.day BETWEEN p.starts AND p.ends;",
        "SELECT o.id FROM orders o NATURAL JOIN customers;",
        "SELECT o.id FROM orders o JOIN customers c WHERE c.id = o.customer_id;",
        "SELECT o.id, i.price FROM orders o, o.items i;",
        "SELECT a.id FROM areas a, shops s WHERE ST_Contains(a.shape, s.place);",
        "SELECT extract(day FROM placed), id FROM orders;",
    ),
    "GOV-13": (
        "GRANT SELECT ON ALL TABLES IN SCHEMA public TO report_reader;",
        "REVOKE ALL ON SCHEMA public FROM PUBLIC;",
        "CREATE ROLE loader LOGIN NOSUPERUSER;",
        "GRANT ALL ON SCHEMA gold TO gold_owner;",
    ),
}


class PlantedSql(unittest.TestCase):
    def test_every_risky_command_is_found(self):
        for rule, commands in RISKY.items():
            for command in commands:
                with self.subTest(rule=rule, command=command):
                    self.assertIn(rule, broken_rules({"change.sql": command}))

    def test_safe_commands_are_left_alone(self):
        for rule, commands in SAFE.items():
            for command in commands:
                with self.subTest(rule=rule, command=command):
                    self.assertNotIn(rule, broken_rules({"change.sql": command}))

    def test_a_table_filled_by_another_script_is_not_lost(self):
        load = 'orders.to_sql("orders", engine, if_exists="append")\n'
        self.assertNotIn("REL-22", broken_rules({"empty.sql": "TRUNCATE orders;", "load.py": load}))

    def test_a_name_filled_in_by_python(self):
        clear = 'def load(table):\n    run(f"DELETE FROM {table}")\n'
        self.assertIn("REL-21", broken_rules({"load.py": clear}))
        reload = 'def load(table):\n    run(f"DELETE FROM {table}")\n    run(f"INSERT INTO {table} SELECT id FROM new_rows")\n'
        self.assertNotIn("REL-21", broken_rules({"load.py": reload}))
        given = 'def load(hook, table, query):\n    hook.run(f"DELETE FROM {table}")\n    hook.run(query)\n'
        self.assertNotIn("REL-21", broken_rules({"load.py": given}))

    def test_a_notebook_is_read_as_a_whole(self):
        cells = ['run("CREATE TABLE plays (id int)")', 'run("DROP TABLE plays")']
        cells = [{"cell_type": "code", "source": [text], "outputs": []} for text in cells]
        self.assertNotIn("REL-22", broken_rules({"explore.ipynb": json.dumps({"cells": cells})}))

    def test_a_table_filled_by_spark(self):
        self.assertNotIn("REL-22", broken_rules({"empty.sql": "TRUNCATE TABLE gold_x;", "load.py": 'df.writeTo("gold_x").append()\n'}))

    def test_a_where_that_is_added_later(self):
        added = 'query = "DELETE FROM sales_daily"\nquery += " WHERE day = %s"\nrun(query, [day])\n'
        self.assertNotIn("REL-21", broken_rules({"load.py": added}))
        self.assertNotIn("REL-21", broken_rules({"load.py": 'run(f"UPDATE jobs SET state = 1 {where}")\n'}))
        self.assertIn("REL-21", broken_rules({"load.py": 'run(f"UPDATE jobs SET state = {state}")\n'}))

    def test_ordinary_names_that_only_sound_like_clearing_up(self):
        for path in ("clean_customers.sql", "data_cleaning/step2.sql", "sales_breakdown.sql", "dropoff_times.sql"):
            with self.subTest(path=path):
                self.assertIn("REL-21", broken_rules({path: "DELETE FROM customers;\n"}))

    def test_scripts_named_for_clearing_up(self):
        for path in ("teardown.sql", "db/reset_all.sql", "tests/fixtures.sql", "migrations/002_down.sql"):
            with self.subTest(path=path):
                self.assertFalse(broken_rules({path: "DROP TABLE orders;\nDELETE FROM sales;\n"}) & {"REL-21", "REL-22"})


class PowerBi(unittest.TestCase):
    def places(self, files, rule):
        with project(files) as folder:
            return [(f.line, f.message) for f in scan(folder).trial if f.rule_id == rule]

    def test_a_model_is_read_with_its_line_numbers(self):
        measure = next(read_tmdl(GOOD_REPORT[SALES]).all("measure"))
        self.assertEqual((measure.name, measure.line, measure.value_line), ("Sales Amount", 5, 6))
        self.assertIn("SUMX(", measure.value)
        self.assertNotIn("formatString", measure.value)
        self.assertEqual(measure.settings, {"formatString": "#,0.00"})
        self.assertEqual(measure.description, "Money received from paid orders, without refunds.")

    def test_spaces_and_code_fences_are_read_too(self):
        text = "table 'It''s mine'\n    measure Rate = ```\n            [A] / [B]\n        ```\n        formatString: 0%\n    column Id\n        isHidden\n"
        table = read_tmdl(text).parts[0]
        measure, column = table.parts
        self.assertEqual((table.name, measure.value.strip(), measure.value_line), ("It's mine", "[A] / [B]", 3))
        self.assertEqual(measure.settings["formatString"], "0%")
        self.assertTrue(column.is_hidden)

    def test_the_older_format_gives_the_same_findings(self):
        model = {
            "model": {
                "tables": [
                    {
                        "name": "Sales",
                        "columns": [
                            {"name": "Order Id", "dataType": "int64", "summarizeBy": "sum"},
                            {"name": "Net Price", "dataType": "double", "summarizeBy": "sum"},
                        ],
                        "measures": [{"name": "Average", "expression": ["", "[Sales]", " / [Orders]"]}],
                        "partitions": [{"name": "p", "source": {"type": "m", "expression": ['Source = Sql.Database("db01", "shop")']}}],
                    }
                ],
                "relationships": [
                    {"name": "r", "fromTable": "Sales", "fromColumn": "Id", "toTable": "Day", "toColumn": "Id", "crossFilteringBehavior": "bothDirections"}
                ],
            }
        }
        text = json.dumps(model, indent=2)
        self.assertEqual(next(read_bim(text).all("relationship")).settings["toColumn"], "Day.Id")
        found = broken_rules({"sales.Dataset/model.bim": text})
        self.assertLessEqual({"PBI-03", "PBI-04", "PBI-05", "PBI-07", "PBI-08", "PBI-09", "PBI-10"}, found)

    def test_a_damaged_model_is_reported_not_skipped(self):
        for text in ("{", "[]", '{"model": 3}'):
            with self.subTest(text=text), project({"model.bim": text}) as folder:
                result = scan(folder)
                self.assertFalse([why for why in result.not_checked.values() if "failed" in why])
                self.assertEqual("model.bim" in result.left_out.unread, text != '{"model": 3}')

    def test_what_counts_as_a_risky_division(self):
        for formula, risky in {
            "[Sales] / [Orders]": True,
            "SUM(Sales[Total]) / SUM('Order Lines'[Count])": True,
            "[Sales] / 100": False,
            "DIVIDE([Sales], [Orders])": False,
            "[Sales] // divided / later": False,
            'FORMAT([Day], "dd/mm/yyyy")': False,
            "SUM('Profit/Loss'[Net/Gross])": False,
            "IF([Orders] = 0, BLANK(), [Sales] / [Orders])": False,
            "IF(NOT [Orders], BLANK(), [Sales] / [Orders])": False,
        }.items():
            with self.subTest(formula=formula):
                files = altered(GOOD_REPORT, SALES, ("DIVIDE([Sales Amount], COUNTROWS(Sales))", formula))
                self.assertEqual(bool(self.places(files, "PBI-04")), risky)

    def test_the_line_of_a_problem_inside_a_long_formula(self):
        files = altered(GOOD_REPORT, SALES, ("Sales[Quantity] * Sales[Net Price]", "Sales[Quantity] / Sales[Net Price]"))
        self.assertEqual([line for line, _ in self.places(files, "PBI-04")], [8])

    def test_labels_are_told_apart_from_amounts(self):
        for name, label in {"Order Id": True, "CustomerKey": True, "Year": True, "Month Number": True, "Paid": False, "Discount": False,
                            "Sales Year": True, "Sales Last Year": False, "Hours per Week": False, "Paid Late No": False,
                            "Quantity": False, "Monkey": False, "Grid": False}.items():  # fmt: skip
            with self.subTest(name=name):
                files = altered(GOOD_REPORT, SALES, ("column Quantity\n", f"column '{name}'\n"))
                self.assertEqual(bool(self.places(files, "PBI-05")), label)

    def test_hidden_date_tables(self):
        hidden = {"sales.SemanticModel/definition/tables/LocalDateTable_1.tmdl": "table LocalDateTable_1\n\tisHidden\n"}
        template = {"sales.SemanticModel/definition/tables/DateTableTemplate_1.tmdl": "table DateTableTemplate_1\n\tisHidden\n"}
        self.assertIn("PBI-06", broken_rules({**GOOD_REPORT, **hidden}))
        self.assertNotIn("PBI-06", broken_rules({**GOOD_REPORT, **template}))
        self.assertIn("because the model has its own", self.places({**GOOD_REPORT, **hidden}, "PBI-06")[0][1])

    def test_measures_that_need_no_number_format(self):
        for formula, needs in {"SUM(Sales[Total])": True, 'IF([Sales] > [Target], "Up", "Down")': False, "[Sales] > [Target]": False,
                               "HASONEVALUE(Sales[Id])": False, 'CALCULATE(SUM(Sales[Total]), Sales[Kind] = "Web")': True}.items():  # fmt: skip
            with self.subTest(formula=formula):
                text = f"table Sales\n\tmeasure M = {formula}\n"
                self.assertEqual(bool(self.places({"s.SemanticModel/definition/tables/Sales.tmdl": text}, "PBI-08")), needs)

    def test_odd_models_are_quick_and_never_stop_the_other_checks(self):
        measure = "table T\n\tmeasure M = {}\n"
        columns = [{"name": f"Column {n}", "dataType": "double", "summarizeBy": "none"} for n in range(6000)]
        for what, (name, text) in {
            "many IFs": ("T.tmdl", measure.format("IF(" * 8000)), "many brackets": ("T.tmdl", measure.format("[" * 40000)),
            "very deep": ("T.tmdl", "\n".join("\t" * n + f"table T{n}" for n in range(1500))),
            "very wide": ("model.bim", json.dumps({"model": {"tables": [{"name": "T", "columns": columns}]}}, indent=2)),
        }.items():  # fmt: skip
            with self.subTest(what=what), project({f"s.SemanticModel/{name}": text}) as folder:
                start = time.process_time()
                result = scan(folder)
                self.assertLess(time.process_time() - start, 15)
                self.assertFalse([why for why in result.not_checked.values() if "failed" in why])

    def test_a_loose_piece_of_a_model_is_not_a_model(self):
        piece = "table Ideas\n\tmeasure 'So far' = TOTALYTD([Sales], Dates[Date])\n"
        self.assertNotIn("PBI-06", broken_rules({"ideas/measures.tmdl": piece}))
        self.assertIn("PBI-06", broken_rules({"sales.SemanticModel/definition/tables/Ideas.tmdl": piece}))

    def test_one_server_is_one_problem(self):
        source = "table {0}\n\tpartition p = m\n\t\tsource =\n\t\t\tlet x = Sql.Database(\"{1}\", \"shop\") in x\n"
        files = {f"s.SemanticModel/definition/tables/{name}.tmdl": source.format(name, server) for name, server in (("A", "db1"), ("B", "db1"), ("C", "db2"))}
        found = self.places(files, "PBI-07")
        self.assertEqual(len(found), 2)
        self.assertIn("1 more like this", found[0][1])

    def test_a_rate_is_not_money(self):
        table = "table Sales\n\tcolumn '{}'\n\t\tdataType: double\n\t\tsummarizeBy: none\n"
        for name, money in {"Unit Price": True, "Discount Amount": True, "Discount": False, "Tax Rate": False, "Corporate Revenue": True}.items():
            with self.subTest(name=name):
                files = {"s.SemanticModel/definition/tables/Sales.tmdl": table.format(name)}
                self.assertEqual(bool(self.places(files, "PBI-10")), money)


class GitHubActions(unittest.TestCase):
    def found(self, *changes, extra=None):
        return broken_rules({**altered(GOOD_WORKFLOW, WORKFLOW, *changes), **(extra or {})})

    def test_ways_to_point_at_an_action(self):
        exact = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1"
        for name, risky in {"actions/checkout@v7": False, "someone/setup@v7": True, "actions/checkout@main": True, "actions/checkout": True, "./.github/actions/setup": False,
                            "docker://alpine:3.22": False, "docker://alpine": True}.items():  # fmt: skip
            with self.subTest(name=name):
                self.assertEqual("GHA-01" in self.found((exact, name)), risky)

    def test_a_lockfile_replaces_exact_versions(self):
        change = ("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", "someone/setup@v7")
        self.assertIn("GHA-01", self.found(change))
        self.assertNotIn("GHA-01", self.found(change, extra={".github/workflows/actions.lock": "version: 'v0.0.3'\n"}))

    def test_a_moving_branch_is_worse_than_a_version(self):
        for version, risk in (("main", "high"), ("v5", "medium")):
            files = altered(GOOD_WORKFLOW, WORKFLOW, ("61815dcd50bd041e203e49132bacad1fd04d2708 # v5.1.1", version))
            with self.subTest(version=version), project(files) as folder:
                self.assertEqual([f.effective_risk for f in scan(folder).trial if f.rule_id == "GHA-01"], [risk])

    def test_failures_that_may_be_ignored(self):
        for command, risky in {"pytest || true": True, "pytest || echo failed": True, "ruff check . || exit 0": True,
                               "docker rm old || true": False, "pytest || exit 1": False,
                               "git commit -m checks || echo nothing new": False, "sqlfluff fix models || true": False, "ruff format --check . || true": True,
                               "docker rm -f test-db || true": False, "pkill -f ci-server || true": False, "docker compose run app pytest || true": True}.items():  # fmt: skip
            with self.subTest(command=command):
                self.assertEqual("GHA-06" in self.found(("run: pytest", f"run: {command}")), risky)
        self.assertIn("GHA-06", self.found(("- run: pytest", "- run: pytest\n        continue-on-error: true")))
        upload = "- uses: someone/upload@v1\n        name: Upload test results\n        continue-on-error: true"
        self.assertNotIn("GHA-06", self.found(("- run: pytest", f"- run: pytest\n      {upload}")))

    def test_a_workflow_that_others_call(self):
        called = "on: {}\njobs:\n  test:\n    steps:\n      - run: pytest\n"
        self.assertNotIn("GHA-02", broken_rules({WORKFLOW: called.format("workflow_call")}))
        self.assertIn("GHA-02", broken_rules({WORKFLOW: called.format("[workflow_call, push]")}))

    def test_long_odd_commands_are_quick(self):
        for text in ("dbt " + "x " * 10000, "${{ github" * 2500):
            with self.subTest(text=text[:12]), project({WORKFLOW: f"on: push\njobs:\n  a:\n    steps:\n      - run: {json.dumps(text)}\n"}) as folder:
                start = time.process_time()
                scan(folder)
                self.assertLess(time.process_time() - start, 15)

    def test_a_deploy_that_other_tests_protect(self):
        alone = ("    needs: test\n", "")
        tests = "on: pull_request\njobs:\n  test:\n    steps:\n      - run: pytest\n"
        self.assertIn("GHA-07", self.found(alone))
        self.assertNotIn("GHA-07", self.found(alone, extra={".github/workflows/test.yml": tests}))
        self.assertNotIn("GHA-07", self.found(alone, ("name: deploy\n", "name: deploy to staging\n")))

    def test_odd_workflows_do_not_break_a_check(self):
        for text in ("x: !!int \"\"\n", "", "- a\n", "jobs: text\n", "jobs:\n  a: 3\n", "on: 5\njobs:\n  a:\n    steps: [1, {run: 3, with: x}]\n", "jobs:\n  a:\n    steps:\n      - with: {ref: 3}\n"):
            with self.subTest(text=text), project({WORKFLOW: text}) as folder:
                self.assertFalse([why for why in scan(folder).not_checked.values() if "failed" in why])

    def test_a_workflow_that_never_runs_the_tests(self):
        tests = {"tests/test_a.py": "def test_a():\n    assert run()\n"}
        only = "on: push\njobs:\n  a:\n    steps:\n      - run: {}\n"
        for command, missing in {"ruff check .": True, "pip install pytest": True, "terraform validate": True, "python -m pip install -r a.txt": True,
                                 "pip install pytest && pytest": False, "uv run pytest": False, "terraform fmt": True, "pytest": False, "./check": False, "make all": False, "dbt build": False}.items():
            with self.subTest(command=command):
                self.assertEqual("REP-14" in broken_rules({**tests, WORKFLOW: only.format(command)}), missing)


class OlderChecks(unittest.TestCase):
    """Mistakes in checks from before 0.6.0, found by reviewers who judged them on public projects."""

    def test_tasks_that_do_nothing_need_no_retries(self):
        dag = "from airflow import DAG\nfrom airflow.operators.empty import EmptyOperator\nwith DAG('d', schedule=None):\n    a = {}(task_id='start')\n"
        self.assertIn("AIR-01", broken_rules({"dags/d.py": dag.format("BashOperator")}))
        self.assertFalse(broken_rules({"dags/d.py": dag.format("EmptyOperator")}) & {"AIR-01", "AIR-02", "AIR-05"})
        self.assertIn("AIR-01", broken_rules({"dags/d.py": dag.format("TableNotEmptyOperator")}))

    def test_a_test_that_imports_a_dag_loads_it(self):
        dag = "from airflow import DAG\nwith DAG('d', schedule=None):\n    BashOperator(task_id='a')\n"
        self.assertIn("AIR-13", broken_rules({"dags/d.py": dag}))
        self.assertNotIn("AIR-13", broken_rules({"dags/d.py": dag, "tests/test_d.py": "from dags.d import dag\n\n\ndef test_a():\n    assert dag\n"}))

    def test_marks_shown_inside_a_code_block(self):
        inside = "# Guide\n\n    ```tmdl\n        measure A = ```\n                1\n                ```\n    ```\n\nThat's all of it.\n"
        for text, cut in {
            inside: False,
            "````markdown\n```sql\nSELECT 1\n```\n````\nDone.\n": False,
            "~~~\n```\n~~~\nDone.\n": False,
            "```pip install -r requirements.txt```\n\nThen:\n\n```python load.py```\n\nDone.\n": False,
            "```bash\nls\n": True,
            "```bash\nls\n\n```sql\nSELECT 1\n```\nDone.\n": True,
        }.items():
            with self.subTest(text=text):
                self.assertEqual("DOC-02" in broken_rules({"README.md": text}), cut)

    def test_a_link_in_an_error_message_is_not_a_connection(self):
        self.assertIn("GOV-12", broken_rules({"a.py": 'URL = "http://data.shop.com/orders"\n'}))
        self.assertIn("GOV-12", broken_rules({"a.py": 'requests.get("http://pay.partner.com/v1", timeout=5)  # see ticket 12\n'}))
        self.assertNotIn("GOV-12", broken_rules({"a.py": 'print("Not ready, see http://help.partner.com/setup")\n'}))
        self.assertNotIn("GOV-12", broken_rules({"a.py": 'raise ImportError("Install it first: http://docs.shop.com/setup")\n'}))


if __name__ == "__main__":
    unittest.main()
