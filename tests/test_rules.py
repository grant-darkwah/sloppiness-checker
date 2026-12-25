"""Every rule the scanner covers must catch a bad example and leave a good one alone."""

import tempfile
import unittest
from pathlib import Path

from examples import COPIED, EXAMPLES, REGISTER
from helpers import ROOT, broken_rules, project, scan, write
from pipeline_examples import GOOD

from data_hygiene.checks import covered_rules
from data_hygiene.model import RISKS, rules
from data_hygiene.sqltext import fill_templates


class RuleExamples(unittest.TestCase):
    def test_every_covered_rule_has_examples(self):
        self.assertEqual(set(EXAMPLES), covered_rules())

    def test_bad_examples_are_flagged(self):
        for rule, (bad, _, *commits) in EXAMPLES.items():
            with self.subTest(rule=rule):
                self.assertIn(rule, broken_rules(bad, commits[0][0] if commits else ()))

    def test_good_examples_are_not_flagged(self):
        scanned = {}  # many rules share one good project, so scan it once
        for rule, (_, good, *commits) in EXAMPLES.items():
            with self.subTest(rule=rule):
                if commits or id(good) not in scanned:
                    scanned[id(good)] = broken_rules(good, commits[0][1] if commits else ())
                self.assertNotIn(rule, scanned[id(good)])


class FalseAlarms(unittest.TestCase):
    """Things the scanner once flagged wrongly in real projects."""

    def assert_fine(self, rule, files):
        self.assertNotIn(rule, broken_rules(files))

    def test_a_command_that_must_succeed_is_a_check(self):
        code = 'def test_a():\n    subprocess.run(["bash", "-n", "a.sh"], check=True)\n'
        self.assert_fine("COR-03", {"tests/test_a.py": code})

    def test_a_year_is_not_a_mystery_number(self):
        self.assert_fine("READ-05", {"a.py": "if year < 2000:\n    old()\n"})

    def test_an_ignore_file_is_not_a_document(self):
        line = "#   This is recommended for binary packages, to keep them the same on every computer that uses them.\n"
        self.assert_fine("DOC-04", {".gitignore": "# Python\n" + line * 2})

    def test_an_empty_password_does_not_run_on_to_the_next_line(self):
        self.assert_fine("GOV-01", {".env.example": "POSTGRES_PASSWORD=\nPOSTGRES_PORT=5432\n"})

    def test_personal_columns_named_after_a_person_are_found(self):
        for header, found in (("customer_email,total", 1), ("patient_phone_number,x", 1), ("shop_address,total", 0), ("email_count,x", 0)):
            for commits in ((), ("feat: add the export",)):
                with self.subTest(header=header, git=bool(commits)), project({"out/export.csv": header + "\n1,2\n"}, commits) as folder:
                    self.assertEqual(sum(f.rule_id == "GOV-08" for f in scan(folder).findings), found)

    def test_a_folder_that_leads_out_of_the_project_is_not_searched_for_personal_columns(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"out/export.csv": "shop,total\n"}, ("feat: add it",)) as folder:
            write(elsewhere, {"out/export.csv": "customer_email,total\n"})
            (folder / "out/export.csv").unlink()
            (folder / "out").rmdir()
            (folder / "out").symlink_to(Path(elsewhere) / "out")
            self.assertNotIn("GOV-08", {finding.rule_id for finding in scan(folder).findings})

    def test_a_large_file_outside_the_project_is_not_measured(self):
        with tempfile.TemporaryDirectory() as elsewhere, project({"out/big.csv": "shop\n"}, ("feat: add it",)) as folder:
            write(elsewhere, {"out/big.csv": "shop\n" * 2_200_000})
            (folder / "out/big.csv").unlink()
            (folder / "out").rmdir()
            (folder / "out").symlink_to(Path(elsewhere) / "out")
            self.assertEqual([finding.message for finding in scan(folder).findings if "MB file" in finding.message], [])
            (folder / "out").unlink()
            write(folder, {"out/big.csv": "shop\n" * 2_200_000})
            self.assertEqual(len([finding for finding in scan(folder).findings if "MB file" in finding.message]), 1)

    def test_loading_personal_data_is_less_serious_than_reporting_it(self):
        for table, risk in (("sales.customers", "medium"), ("gold.dim_customer", "high")):
            sql = f"COPY {table} (customer_id, email, phone) FROM '/data/customers.csv' CSV HEADER;\n"
            with self.subTest(table=table), project({"load.sql": sql}) as folder:
                self.assertEqual([f.effective_risk for f in scan(folder).findings if f.rule_id == "GOV-03"], [risk])

    def test_a_folder_set_earlier_is_safe_to_remove(self):
        script = "#!/bin/bash\nset -euo pipefail\nNS=check; R=$LAKE/check\nrm -rf $R\n"
        self.assert_fine("REL-12", {"run.sh": script})

    def test_an_id_compared_across_copies_of_a_table(self):
        self.assert_fine("DQ-01", {"q.sql": "SELECT 1 FROM v a JOIN v b USING (p) WHERE a.visit_id <> b.visit_id;"})


class BlindReviewFalseAlarms(unittest.TestCase):
    """False alarms found by reviewers who hadn't seen the real reviews. Each has a twin that must still be flagged."""

    def check(self, rule, fine, broken):
        self.assertNotIn(rule, broken_rules(fine))
        self.assertIn(rule, broken_rules(broken))

    def test_trying_formats_in_turn(self):
        loop = "def read(text):\n    for style in STYLES:\n        try:\n            {}\n        except ValueError:\n            pass\n"
        self.check("REL-13", {"a.py": loop.format("return parse(text, style)")}, {"a.py": loop.format("parse(text, style)")})

    def test_a_shared_helper_that_moves_to_the_project_folder(self):
        load, stack = 'folder = Path("landing/step")\n', {"tests/stack.py": "import os\nos.chdir(PROJECT)\n"}
        self.check("REP-10", {"load/run.py": "from stack import start\n" + load, **stack}, {"load/run.py": load, **stack})
        self.assertNotIn("COR-20", broken_rules(stack))

    def test_a_date_whose_year_is_given_in_the_document(self):
        self.check("REP-05", {"notes.md": "Written in 2026.\n\nRun on 4 May.\n"}, {"notes.md": "Run on 4 May.\n"})

    def test_a_placeholder_inside_a_command(self):
        self.check("READ-02", {"notes.md": "Run `load.sh <MONTH>` first.\n"}, {"notes.md": "Prepared by <NAME>.\n"})

    def test_a_document_linked_through_an_index_page(self):
        files = {"README.md": "# Shop\n\nSee docs/README.md.\n", "docs/memo.md": "# Memo\n"}
        self.check("STR-11", {**files, "docs/README.md": "# Documents\n\n- memo.md\n"}, {**files, "README.md": "# Shop\n"})

    def test_a_wait_that_stops_when_its_job_ends(self):
        wait = "#!/bin/bash\nset -euo pipefail\nuntil ready; do\n  {}\n  sleep 1\ndone\n"
        self.check("REL-08", {"a.sh": wait.format("running || exit 1")}, {"a.sh": wait.format("echo waiting")})

    def test_experiments_are_held_to_a_lighter_standard(self):
        code = "import json\nstate = json.load(open(STATE))\n"
        self.check("REL-06", {"experiments/a.py": code}, {"jobs/a.py": code})


class NearCopies(unittest.TestCase):
    def test_a_paragraph_pasted_twice_with_a_few_words_added(self):
        self.assertIn("DOC-04", broken_rules({"a.md": f"{COPIED}:\n\n{COPIED} ranked by risks:\n"}))

    def test_results_that_differ_in_a_number_are_not_copies(self):
        self.assertNotIn("DOC-04", broken_rules({"a.md": f"{COPIED}.\n\n{COPIED.replace('4,000', '9,000')}.\n"}))

    def test_empty_cells_at_the_end_of_a_row_still_count(self):
        table = "| Place | Owner | Checked | Proof |\n|---|---|---|---|\n|Files|Head of Sales|||\n|Email|Head of Sales|||\n"
        self.assertNotIn("READ-10", broken_rules({"a.md": table}))

    def test_a_to_do_list_may_name_people(self):
        tasks = "| Action | Owner | Due |\n|---|---|---|\n| Send alerts to customer emails | Ama Example | Friday |\n"
        self.assertNotIn("GOV-04", broken_rules({"a.md": tasks}))

    def test_limits_in_another_compose_file_count(self):
        main = "services:\n  spark:\n    image: spark:3.5.1\n    mem_limit: 4g\n"
        extra = "services:\n  stream:\n    extends:\n      file: provided/compose.yml\n      service: spark\n"
        files = {"provided/compose.yml": main, "compose.override.yml": extra}
        self.assertNotIn("PERF-06", broken_rules(files))
        files["compose.override.yml"] = extra + "  db:\n    image: postgres:16.4\n"
        self.assertIn("PERF-06", broken_rules(files))

    def test_names_are_not_repeated_in_the_report(self):
        with project({"improvement.md": REGISTER.format("Ama Example")}) as folder:
            found = [f for f in scan(folder).findings if f.rule_id == "GOV-04"]
        self.assertNotIn("Ama", found[0].message + found[0].evidence)


class Pipelines(unittest.TestCase):
    """dbt and Airflow projects, and the briefs that ask for them."""

    def test_a_good_pipeline_has_nothing_worth_more_than_a_low_risk(self):
        with project(GOOD) as folder:
            result = scan(folder)
        self.assertEqual([f"{f.rule_id} {f.message}" for f in result.findings if f.effective_risk != "low"], [])
        self.assertEqual((result.left_out.unread, result.packs), ({}, {"dbt", "Airflow", "GitHub Actions"}))

    def test_a_good_pipeline_breaks_none_of_the_new_rules(self):
        with project(GOOD) as folder:
            self.assertEqual([f"{f.rule_id} {f.message}" for f in scan(folder).trial], [])

    def test_other_projects_are_not_told_about_dbt(self):
        with project({"a.py": "total = 1\n"}) as folder:
            result = scan(folder)
        self.assertFalse([rule for rule in result.not_checked if rule.startswith(("DBT", "AIR", "PBI", "GHA"))])

    def test_line_numbers_survive_templates(self):
        text = "{{ config(\n    materialized='table'\n) }}\n\nselect *\nfrom {{\n    ref('a')\n}}\nwhere x = 1\n"
        filled = fill_templates(text)
        self.assertEqual(len(filled.splitlines()), len(text.splitlines()))
        self.assertIn("where x = 1", filled.splitlines()[8])

    def test_settings_shared_between_dags_are_found(self):
        dag = GOOD["dags/fares.py"]
        start, end = dag.index("DEFAULTS = {"), dag.index("with DAG(")
        files = {**GOOD, "dags/fares.py": "from common import DEFAULTS\n" + dag[:start] + dag[end:]}
        files["dags/common.py"] = "from airflow.sdk import DAG\nfrom datetime import timedelta\nALERT = 1\n" + dag[start:end]
        self.assertFalse(broken_rules(files) & {"AIR-01", "AIR-02", "AIR-05"})

    def test_an_unknown_airflow_version_is_only_a_possible_problem(self):
        old = GOOD["dags/fares.py"].replace(" schedule=", " schedule_interval=")
        for image, expected in (("apache/airflow:2.9.1", set()), ("apache/airflow:3.1.5", {"AIR-09"})):
            with self.subTest(image=image):
                files = {**GOOD, "dags/fares.py": old, "Dockerfile": f"FROM {image}\n"}
                self.assertEqual(broken_rules(files) & {"AIR-09"}, expected)

    def test_yaml_that_could_expand_without_limit_is_refused(self):
        bomb = "a: &a [x, x]\nb: &b [*a, *a]\nmodels: [*b, *b]\n"
        with project({**GOOD, "dbt/models/marts/marts.yml": bomb}) as folder:
            self.assertIn("dbt/models/marts/marts.yml", scan(folder).left_out.unread)

    def test_odd_yaml_does_not_break_a_check(self):
        for text in ("", "- a\n", "models: text\n", "models: [1, {name: }]\nsources: {a: b}\n", "models:\n  - name: x\n    columns: 3\n    tests: 4\n"):
            with self.subTest(text=text), project({**GOOD, "dbt/models/marts/marts.yml": text}) as folder:
                self.assertFalse([why for why in scan(folder).not_checked.values() if "failed" in why])


class RepeatedLoads(unittest.TestCase):
    """With a primary key in the file, a second load stops. With a generated key, it adds the rows again."""

    def test_the_key_decides_what_a_second_load_does(self):
        load = "COPY shop.orders (order_id, total) FROM '/data/orders.csv' CSV;\n"
        for schema, risk, words in (
            ("CREATE TABLE orders (\n  order_id int PRIMARY KEY,\n  total int\n);", "high", "stops"),
            ("CREATE TABLE orders (\n  order_id int,\n  total int,\n  PRIMARY KEY (order_id)\n);", "high", "stops"),
            ("CREATE TABLE orders (\n  row_id serial PRIMARY KEY,\n  order_id int,\n  total int\n);", "critical", "duplicate its rows"),
            ("CREATE TABLE orders (\n  order_id int,\n  total int\n);", "critical", "duplicate its rows"),
        ):
            with self.subTest(schema=schema), project({"load.sql": load, "schema.sql": schema}) as folder:
                found = next(f for f in scan(folder).findings if f.rule_id == "REL-01")
                self.assertEqual(found.effective_risk, risk)
                self.assertIn(words, found.message)


class Catalogue(unittest.TestCase):
    def test_rules_match_the_written_list(self):
        written = (ROOT / "docs/rules.md").read_text(encoding="utf-8")
        for rule in rules().values():
            with self.subTest(rule=rule.id):
                self.assertIn(rule.id, written)
                self.assertIn(rule.title.rstrip("."), written)

    def test_every_covered_rule_explains_itself(self):
        for rule in covered_rules():
            with self.subTest(rule=rule):
                self.assertTrue(rules()[rule].why and rules()[rule].fix)
                self.assertIn(rules()[rule].risk, RISKS)


if __name__ == "__main__":
    unittest.main()
