"""Examples for the rules on Power BI, GitHub Actions, risky SQL, access and testing."""

from pipeline_examples import DAG, GOOD, MART, STAGING, changed

MODEL = "sales.SemanticModel/definition/"
SALES, LINKS = MODEL + "tables/Sales.tmdl", MODEL + "relationships.tmdl"
# Tabs, blank lines and annotations as Power BI Desktop writes them.
GOOD_REPORT = {
    "README.md": "# Sales report\n\nOpen `sales.pbip` in Power BI Desktop.\n",
    ".gitignore": "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n",
    "sales.pbip": '{"version": "1.0", "artifacts": [{"report": {"path": "sales.Report"}}]}\n',
    MODEL + "model.tmdl": "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\nref table Sales\nref table Calendar\n",
    MODEL + "expressions.tmdl": 'expression Server = "localhost" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n',
    SALES: """table Sales
\tlineageTag: 3f0c

\t/// Money received from paid orders, without refunds.
\tmeasure 'Sales Amount' =
\t\t\tSUMX(
\t\t\t\tSales,
\t\t\t\tSales[Quantity] * Sales[Net Price] // before tax
\t\t\t)
\t\tformatString: #,0.00

\t/// Average money for each order.
\tmeasure 'Average Order' = DIVIDE([Sales Amount], COUNTROWS(Sales))
\t\tformatString: #,0.00

\t/// Sales so far this year.
\tmeasure 'Sales This Year' = TOTALYTD([Sales Amount], 'Calendar'[Date])
\t\tformatString: #,0.00

\tcolumn 'Order Id'
\t\tdataType: int64
\t\tsummarizeBy: none
\t\tsourceColumn: order_id

\tcolumn 'Order Date'
\t\tdataType: dateTime
\t\tsummarizeBy: none
\t\tsourceColumn: order_date

\tcolumn Quantity
\t\tdataType: int64
\t\tsummarizeBy: sum
\t\tsourceColumn: quantity

\tcolumn 'Net Price'
\t\tdataType: decimal
\t\tsummarizeBy: sum
\t\tsourceColumn: net_price

\tpartition Sales = m
\t\tmode: import
\t\tsource =
\t\t\t\tlet
\t\t\t\t\tSource = PostgreSQL.Database(Server, "shop"),
\t\t\t\t\tOrders = Source{[Schema="gold", Item="sales"]}[Data]
\t\t\t\tin
\t\t\t\t\tOrders
""",
    MODEL + "tables/Calendar.tmdl": """table Calendar
\tdataCategory: Time

\tcolumn Date
\t\tisKey
\t\tdataType: dateTime
\t\tsummarizeBy: none

\tpartition Calendar = calculated
\t\tmode: import
\t\tsource = CALENDARAUTO()
""",
    LINKS: "relationship 5a1e\n\tfromColumn: Sales.'Order Date'\n\ttoColumn: Calendar.Date\n",
}
WORKFLOW = ".github/workflows/deploy.yml"
GOOD_WORKFLOW = {
    WORKFLOW: """name: deploy
on:
  push:
    branches: [main]
permissions:
  contents: read
  id-token: write
concurrency:
  group: deploy
  cancel-in-progress: false
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: pytest
      - run: echo "Tested $BRANCH"
        env:
          BRANCH: ${{ github.head_ref }}
  deploy:
    needs: test
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: aws-actions/configure-aws-credentials@61815dcd50bd041e203e49132bacad1fd04d2708 # v5.1.1
        with:
          role-to-assume: ${{ vars.DEPLOY_ROLE }}
      - run: terraform apply -auto-approve
"""
}


def altered(files, path, *changes):
    """The good files, with one of them changed."""
    text = files[path]
    for old, new in changes:
        assert text.count(old) == 1, (path, old)
        text = text.replace(old, new)
    return {**files, path: text}


def report(*changes, path=SALES):
    return altered(GOOD_REPORT, path, *changes), GOOD_REPORT


def workflow(*changes):
    return altered(GOOD_WORKFLOW, WORKFLOW, *changes), GOOD_WORKFLOW


JOBS = "".join(f"def step_{word}(rows):\n    return rows\n\n\n" for word in ("read", "clean", "join", "total", "write"))
SHARED = """
def extract():
    save("{first}")


def load():
    read("{second}")


with DAG("files", schedule=None, max_active_runs=1) as files_dag:
    PythonOperator(task_id="extract", python_callable=extract) >> PythonOperator(task_id="load", python_callable=load)
"""
VALIDATE = "import great_expectations as gx\n\n\ndef check(checkpoint):\n    result = checkpoint.run()\n"

TOPIC_EXAMPLES = {
    "REL-21": (
        {"fix.sql": "UPDATE orders SET status = 'paid';\n"},
        {
            "fix.sql": "UPDATE orders SET status = 'paid' WHERE order_id = 7;\n",
            "load.sql": "BEGIN;\nDELETE FROM sales;\nINSERT INTO sales SELECT order_id FROM orders;\nCOMMIT;\n",
        },
    ),
    "REL-22": (
        {"fix.sql": "DROP TABLE IF EXISTS sales;\n"},
        {"load.sql": "DROP TABLE IF EXISTS sales;\nCREATE TABLE sales (order_id int PRIMARY KEY);\n", "reset.sql": "DROP TABLE orders;\n"},
    ),
    "COR-21": (
        {"q.sql": "SELECT o.id, c.name FROM orders o, customers c WHERE o.total > 5;"},
        {"q.sql": "SELECT o.id, c.name FROM orders o, customers c WHERE o.customer_id = c.id;"},
    ),
    "GOV-13": (
        {"access.sql": "GRANT SELECT ON ALL TABLES IN SCHEMA gold TO PUBLIC;\n"},
        {"access.sql": "GRANT USAGE ON SCHEMA public TO report_reader;\n"},
    ),
    "DBT-15": (changed(MART, ("ref('stg_fares')", "source('raw', 'fares_a')")), GOOD),
    "DBT-16": (changed(STAGING, ("    from source\n", "    from source\n    group by 1, 2, 3, 4\n")), GOOD),
    "AIR-13": (changed("tests/test_dags.py"), GOOD),
    "AIR-14": (
        changed(DAG, ("    fresh >> build\n", "    fresh >> build\n" + SHARED.format(first="/tmp/fares.csv", second="/tmp/fares.csv"))),
        changed(DAG, ("    fresh >> build\n", "    fresh >> build\n" + SHARED.format(first="/tmp/a.csv", second="s3://fares/a.csv"))),
    ),
    "DQ-18": (
        {"quality.py": VALIDATE + "    log.info(result)\n"},
        {"quality.py": VALIDATE + "    if not result.success:\n        raise ValueError(result)\n"},
    ),
    "COR-22": ({"jobs/a.py": JOBS}, {"jobs/a.py": JOBS, "tests/test_a.py": "def test_a():\n    assert step_total([1]) == [1]\n"}),
    "COR-23": (
        {"tests/test_a.py": "@pytest.mark.skip\ndef test_a():\n    assert load() == 3\n"},
        {"tests/test_a.py": '@pytest.mark.skip(reason="Needs the live server")\ndef test_a():\n    assert load() == 3\n'},
    ),
    "PBI-01": ({"sales.pbix": ""}, {**GOOD_REPORT, "sales.pbix": ""}),
    "PBI-02": (
        {**GOOD_REPORT, "sales.SemanticModel/.pbi/cache.abf": "rows"}, GOOD_REPORT, (["feat: add the report"], ["feat: add the report"]),
    ),
    "PBI-03": report(("\tfromColumn", "\tcrossFilteringBehavior: bothDirections\n\tfromColumn"), path=LINKS),
    "PBI-04": report(("DIVIDE([Sales Amount], COUNTROWS(Sales))", "[Sales Amount] / COUNTROWS(Sales)")),
    "PBI-05": report(("\t\tsummarizeBy: none\n\t\tsourceColumn: order_id", "\t\tsummarizeBy: sum\n\t\tsourceColumn: order_id")),
    "PBI-06": report(("\tdataCategory: Time\n", ""), path=MODEL + "tables/Calendar.tmdl"),
    "PBI-07": report(("PostgreSQL.Database(Server,", 'PostgreSQL.Database("db01.shop.local",')),
    "PBI-08": report(("COUNTROWS(Sales))\n\t\tformatString: #,0.00", "COUNTROWS(Sales))")),
    "PBI-09": report(("\t/// Average money for each order.\n", "")),
    "PBI-10": report(("dataType: decimal", "dataType: double")),
    "GHA-01": workflow(("61815dcd50bd041e203e49132bacad1fd04d2708 # v5.1.1", "v5")),
    "GHA-02": workflow(("permissions:\n  contents: read\n  id-token: write\n", "")),
    "GHA-03": workflow(("$BRANCH", "${{ github.head_ref }}")),
    "GHA-04": workflow(
        ("on:\n", "on:\n  pull_request_target:\n"), ("# v7.0.1\n", "# v7.0.1\n        with:\n          ref: ${{ github.event.pull_request.head.sha }}\n"),
    ),
    "GHA-05": workflow(("    timeout-minutes: 20\n", "")),
    "GHA-06": workflow(("run: pytest", "run: pytest || true")),
    "GHA-07": workflow(("    needs: test\n", "")),
    "GHA-08": workflow(("concurrency:\n  group: deploy\n  cancel-in-progress: false\n", "")),
    "GHA-09": workflow(("role-to-assume: ${{ vars.DEPLOY_ROLE }}", "aws-access-key-id: ${{ secrets.AWS_KEY }}")),
}  # fmt: skip
