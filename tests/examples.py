"""For every rule the scanner covers: a project that breaks it, and a similar one that doesn't.

Each entry is rule: (files that break it, files that don't). A third item lists commit messages, one set for each side.
"""

import json

from pipeline_examples import PIPELINE_EXAMPLES
from topic_examples import TOPIC_EXAMPLES

FENCE = "```"
# Joined at run time, so this file never contains anything that looks like a real secret.
FAKE_VALUE = "Zq7" + "vN2pX9" + "kLw4"
GOOD_README = """# Orders pipeline

Loads orders into PostgreSQL.

## Prerequisites

- Python 3.14
- Docker 29.1

## Run it

1. Copy the settings file.
2. Start the database.
3. Load the orders.

## Check it

Run the tests from the project root.

## Output

One table of daily sales.

## Owner

The data team.
"""
QUERY = """SELECT
    o.order_id,
    o.customer_id,
    o.order_date,
    o.total_amount
FROM orders AS o
JOIN customers AS c
    ON c.customer_id = o.customer_id
WHERE o.order_date >= DATE '2026-01-01'
  AND o.order_date < DATE '2026-02-01'
  AND o.total_amount > 0
  AND c.country = 'Ghana'
ORDER BY o.order_date;
"""
OTHER_QUERY = """SELECT
    s.store_id,
    s.region,
    COUNT(*) AS visits
FROM stores AS s
LEFT JOIN footfall AS f
    ON f.store_id = s.store_id
WHERE s.closed_on IS NULL
GROUP BY
    s.store_id,
    s.region
HAVING COUNT(*) > 10
ORDER BY visits DESC;
"""
STEP = """WITH paid AS (
    SELECT order_id, customer_id, total_amount FROM orders WHERE status = 'paid' AND total_amount > 0
)
SELECT {columns} FROM paid;
"""


def readme(extra):
    return {"README.md": GOOD_README + extra}


def python(bad, good, name="load.py"):
    return {name: bad}, {name: good}


def notebook(source, output=""):
    cell = {"cell_type": "code", "source": [source], "outputs": [{"text": [output]}] if output else []}
    return json.dumps({"cells": [cell], "nbformat": 4})


EXAMPLES = {
    # Readability
    "READ-01": ({"a.md": "<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n"}, {"a.md": "Heading\n=======\ntext\n"}),
    "READ-02": (readme("\nSee <LICENSE> for terms.\n"), readme("\nReleased under the MIT licence.\n")),
    "READ-03": (
        {"docs/data-dictionary.md": "a", "docs/run-book.md": "b", "docs/client_memo.md": "c"},
        {"docs/data-dictionary.md": "a", "docs/run-book.md": "b", "docs/client-memo.md": "c"},
    ),
    "READ-05": python("if delay > 317:\n    stop()\n", "MAX_DELAY = 317\nif delay > MAX_DELAY:\n    stop()\n"),
    "READ-06": python("clean = lambda row: row.strip()\n", "def clean(row):\n    return row.strip()\n"),
    "READ-07": (
        {"load.py": 'Q = """SELECT order_id,\n    customer_id,\n                  total,\n    paid\n    FROM orders"""\n'},
        {"load.py": 'Q = """SELECT order_id,\n    customer_id,\n    total,\n    paid\n    FROM orders"""\n'},
    ),
    "READ-08": python("a = 1\nb = 2\nd = 3\nw = 4\n", "for i in range(3):\n    total = i\n"),
    "READ-09": (readme("\n## Steps\n\n1. One\n2. Two\n4. Four\n"), readme("\n## Steps\n\n1. One\n2. Two\n3. Three\n")),
    "READ-10": (
        readme("\n| Table | Rows |\n|---|---|\n| orders | |\n"), readme("\n| Table | Rows |\n|---|---|\n| orders | 10 |\n")
    ),
    "READ-11": python("total = 1   \n", "total = 1\n"),
    "READ-12": python("# TODO: handle refunds\ntotal = 1\n", "# Refunds are handled in refunds.py\ntotal = 1\n"),
    # Structure
    "STR-01": (
        readme(f"\n{FENCE}\nproject/\n├── sql/\n│   └── load.sql\n└── README.md\n{FENCE}\n"),
        {**readme(f"\n{FENCE}\nproject/\n├── sql/\n│   └── load.sql\n└── README.md\n{FENCE}\n"), "sql/load.sql": "SELECT 1;"},
    ),
    "STR-02": (
        {"sql/january.sql": QUERY, "sql/copy.sql": QUERY.replace("01-01", "02-01")},
        {"sql/january.sql": QUERY, "sql/stores.sql": OTHER_QUERY},
    ),
    "STR-03": python('DATA = "/opt/shop/landing"\n', 'DATA = os.environ.get("DATA_DIR", "/opt/shop/landing")\n'),
    "STR-04": (
        {"a.py": 'BATCH_ID = "orders-main"\n', "b.py": 'BATCH_ID = "orders-main"\n'},
        {"a.py": 'BATCH_ID = "orders-main"\n', "b.py": "from a import BATCH_ID\n"},
    ),
    "STR-06": (
        {"run.sh": "#!/bin/bash\nset -euo pipefail\nsed -i 's/a/b/' .env\n"},
        {"run.sh": "#!/bin/bash\nset -euo pipefail\nsed 's/a/b/' .env > /tmp/copy.env\n"},
    ),
    "STR-08": (
        {"db.py": "connection = psycopg.connect()\n", "main.py": "import db\n"},
        {"db.py": "def open_database():\n    return psycopg.connect()\n", "main.py": "import db\n"},
    ),
    "STR-10": (
        {"load.ipynb": notebook('df.to_sql("orders", engine)')}, {"explore.ipynb": notebook("df.describe()")}
    ),
    "STR-11": (
        {**readme(""), "docs/memo.md": "# Memo\n"}, {**readme("\nSee [the memo](docs/memo.md).\n"), "docs/memo.md": "# Memo\n"}
    ),
    # Correctness
    "COR-02": (
        {"q.sql": "-- Execution time: 343.968 ms\nSELECT 1;\n", "results.md": "It took 512.1 ms.\n"},
        {"q.sql": "-- Execution time: 343.968 ms\nSELECT 1;\n", "results.md": "It took 343.968 ms.\n"},
    ),
    "COR-03": python(
        "def test_load():\n    load()\n", "def test_load():\n    assert load() == 3\n", "tests/test_load.py"
    ),
    "COR-04": python(
        "ok = abs(a - b) < 0.02\n", "# Prices are rounded to 0.01 on both sides, so they can differ by 0.02.\nok = abs(a - b) < 0.02\n"
    ),
    "COR-06": (
        {"q.sql": "SELECT 1 FROM o WHERE LOWER(status) IN ('complete', 'completed');"},
        {"q.sql": "-- The shop writes both spellings for a finished order.\nSELECT 1 FROM o WHERE LOWER(status) IN ('complete', 'completed');"},
    ),
    "COR-07": (
        {"q.sql": "SELECT DISTINCT o.id FROM orders o JOIN lines l ON l.order_id = o.id;"},
        {"q.sql": "SELECT DISTINCT country FROM customers;"},
    ),
    "COR-08": (
        {"s.sql": "CREATE TABLE orders (\n  id int PRIMARY KEY,\n  total_amount REAL\n);"},
        {"s.sql": "CREATE TABLE orders (\n  id int PRIMARY KEY,\n  total_amount numeric(12,2)\n);"},
    ),
    "COR-10": python(
        "from datetime import datetime\nstarted = datetime.now()\n",
        "from datetime import datetime, timezone\nstarted = datetime.now(timezone.utc)\n",
    ),
    "COR-20": python(
        'def test_a():\n    os.chdir("/tmp")\n    assert run()\n', "def test_a(tmp_path):\n    assert run(tmp_path)\n", "tests/test_a.py"
    ),
    # Reliability
    "REL-01": (
        {"load.sql": "BEGIN;\nCOPY orders (id) FROM '/data/orders.csv' CSV;\nCOMMIT;\n"},
        {"load.sql": "BEGIN;\nTRUNCATE orders;\nCOPY orders (id) FROM '/data/orders.csv' CSV;\nCOMMIT;\n"},
    ),
    "REL-02": (
        {"load.sql": "DELETE FROM sales;\nINSERT INTO sales SELECT * FROM staged;\n"},
        {"load.sql": "BEGIN;\nDELETE FROM sales;\nINSERT INTO sales SELECT * FROM staged;\nCOMMIT;\n"},
    ),
    "REL-03": (
        {"fix.sql": "ALTER TABLE stock DISABLE TRIGGER no_edits;\n"}, {"fix.sql": "-- Never DISABLE TRIGGER here.\nSELECT 1;\n"}
    ),
    "REL-04": (
        {"run.sh": "#!/bin/bash\nset -euo pipefail\nsudo docker ps\n"}, {"run.sh": "#!/bin/bash\nset -euo pipefail\ndocker ps\n"}
    ),
    "REL-05": python('sql("CREATE TABLE scratch (id INT)")\n', 'sql("CREATE TABLE IF NOT EXISTS scratch (id INT)")\n'),
    "REL-06": python(
        "import json\nstate = json.load(open(STATE))\n",
        "import json\ntry:\n    state = json.load(open(STATE))\nexcept FileNotFoundError:\n    state = {}\n",
    ),
    "REL-08": (
        {"wait.sh": "#!/bin/bash\nset -euo pipefail\nuntil ready; do\n  sleep 1\ndone\n"},
        {"wait.sh": "#!/bin/bash\nset -euo pipefail\nuntil ready; do\n  ((++tries < 30)) || exit 1\n  sleep 1\ndone\n"},
    ),
    "REL-11": (
        {"queries.sql": "EXPLAIN ANALYZE SELECT 1;\nSELECT 2;\n"}, {"queries.sql": "SELECT 1;\n", "benchmark.sql": "EXPLAIN ANALYZE SELECT 1;\n"}
    ),
    "REL-12": (
        {"run.sh": "#!/bin/bash\npython a.py\npython b.py\npython c.py\n"},
        {"run.sh": "#!/bin/bash\nset -euo pipefail\npython a.py\npython b.py\npython c.py\n"},
    ),
    "REL-13": python(
        "try:\n    load()\nexcept Exception:\n    pass\n", 'try:\n    load()\nexcept OSError as error:\n    log.error("load failed: %s", error)\n    raise\n'
    ),
    "REL-14": python("requests.get(url)\n", "requests.get(url, timeout=30)\n"),
    "REL-19": (
        {"loader.py": 'def load():\n    print("done")\n', "main.py": "import loader\n"},
        {"loader.py": 'import logging\n\ndef load():\n    logging.info("done")\n', "main.py": "import loader\n"},
    ),
    "REL-20": python(
        "import sys\nmonth = sys.argv[1]\n", 'import sys\nif len(sys.argv) != 2:\n    sys.exit("Usage: load.py MONTH")\nmonth = sys.argv[1]\n'
    ),
    # Data quality
    "DQ-01": (
        {"q.sql": "SELECT 1 FROM a JOIN b USING (id) WHERE a.total <> b.total;"},
        {"q.sql": "SELECT 1 FROM a JOIN b USING (id) WHERE a.total IS DISTINCT FROM b.total;"},
    ),
    "DQ-05": python(
        'run("CREATE TEMP TABLE orders (id int, total int)")\n', 'run("CREATE TEMP TABLE orders (id int PRIMARY KEY, total int NOT NULL)")\n', "tests/check_a.py"
    ),
    "DQ-08": ({"s.sql": "CREATE TABLE orders (id int, total int);"}, {"s.sql": "CREATE TABLE orders (id int PRIMARY KEY, total int);"}),
    "DQ-09": python('spark.read.csv(path, inferSchema=True)\n', "spark.read.csv(path, schema=ORDERS)\n"),
    # Governance
    "GOV-01": python(f'DB_PASSWORD = "{FAKE_VALUE}"\n', 'DB_PASSWORD = os.environ["DB_PASSWORD"]\n'),
    "GOV-02": (
        {"a.py": "load_dotenv()\n", ".env.example": "DB_HOST=\n"}, {"a.py": "load_dotenv()\n", ".env.example": "DB_HOST=\n", ".gitignore": ".env\n"}
    ),
    "GOV-03": (
        {"s.sql": "CREATE TABLE reporting.dim_patient (\n  patient_id int PRIMARY KEY,\n  full_name text\n);"},
        {"s.sql": "CREATE TABLE reporting.dim_patient (\n  patient_id int PRIMARY KEY,\n  age_group text\n);"},
    ),
    "GOV-05": (readme("\nConnect as `shop_admin`.\n"), readme("\nConnect with the account in your `.env` file.\n")),
    "GOV-07": python(
        "cursor.execute(f\"SELECT 1 FROM t WHERE name = '{name}'\")\n", 'cursor.execute("SELECT 1 FROM t WHERE name = %s", (name,))\n'
    ),
    "GOV-08": (
        {**readme(""), "data/customers.csv": "id,email\n1,a\n"}, {**readme("\nAll of it is synthetic data.\n"), "data/customers.csv": "id,email\n1,a\n"}
    ),
    "GOV-11": (
        {"compose.yml": 'services:\n  db:\n    image: postgres:18\n    ports:\n      - "5432:5432"\n'},
        {"compose.yml": 'services:\n  db:\n    image: postgres:18\n    ports:\n      - "127.0.0.1:5432:5432"\n'},
    ),
    "GOV-12": python('URL = "http://data.shop.com/orders"\n', 'URL = "https://data.shop.com/orders"\nLOCAL = "http://localhost:8080"\n'),
    # Reproducibility
    "REP-01": (
        {"a.py": "import pandas\n", "requirements.txt": "pandas\n", ".python-version": "3.14\n"},
        {"a.py": "import pandas\n", "requirements.txt": "pandas==3.1.1\n", ".python-version": "3.14\n"},
    ),
    "REP-02": (
        {"a.py": "import pandas\n", "requirements.txt": "pandas==3.1.1\naltair==6.3.0\n"},
        {"a.py": "import pandas\n", "requirements.txt": "pandas==3.1.1\n"},
    ),
    "REP-04": (
        readme("\nThe proof is in `evidence/run.log`.\n"), {**readme("\nThe proof is in `evidence/run.log`.\n"), "evidence/run.log": "$ python load.py\n2026-12-01\n"}
    ),
    "REP-05": (readme("\nChecked on 4 May 2026 and 2026-05-06.\n"), readme("\nChecked on 4 May 2026 and 6 May 2026.\n")),
    "REP-06": (
        {"evidence/run.txt": "10 rows loaded\n"}, {"evidence/run.txt": "Run on 2026-12-01: python load.py\n10 rows loaded\n"}
    ),
    "REP-07": python("import random\nprice = random.random()\n", "import random\nrandom.seed(7)\nprice = random.random()\n"),
    "REP-08": python(
        'keep = [c for c in df.columns if c not in ("loaded_at", "batch")]\n', "keep = [c for c in df.columns if c not in IGNORED_COLUMNS]\n"
    ),
    "REP-10": python('orders = open("data/orders.csv")\n', 'orders = open(ROOT / "data" / "orders.csv")\n'),
    "REP-11": ({"Dockerfile": "FROM python:latest\n"}, {"Dockerfile": "FROM python:3.14-slim AS base\nFROM base\n"}),
    "REP-14": (
        {"tests/test_a.py": "def test_a():\n    assert run()\n"},
        {"tests/test_a.py": "def test_a():\n    assert run()\n", ".github/workflows/test.yml": "on: push\njobs:\n  test:\n    steps:\n      - run: pytest\n"},
    ),
    "REP-15": ({"notes.md": "Saved to /home/ama/project/out.csv\n"}, {"notes.md": "Saved to out.csv\n"}),
    # Performance
    "PERF-01": ({"q.sql": "SELECT * FROM orders;"}, {"q.sql": "WITH paid AS (SELECT id FROM orders) SELECT * FROM paid;"}),
    # Documentation
    "DOC-01": (readme("\nSee [setup](docs/setup.md).\n"), {**readme("\nSee [setup](docs/setup.md).\n"), "docs/setup.md": "# Set up\n"}),
    "DOC-02": (readme(f"\n{FENCE}\npython load.py\n"), readme(f"\n{FENCE}\npython load.py\n{FENCE}\n")),
    "DOC-03": (readme("\nExecution and validation pending.\n"), readme("\nPending orders are left out of revenue.\n")),
    "DOC-04": (
        readme("\nThis step reads each new file once and records its name, so a second run never loads the same rows.\n" * 2),
        readme("\nThis step reads each new file once and records its name, so a second run never loads the same rows.\n"),
    ),
    "DOC-06": (
        {**readme("\n| Setting | Use |\n|---|---|\n| `DB_HOST` | server |\n| `DB_USER` | account |\n"), ".env.example": "DB_HOST=\nDB_NAME=\n"},
        {**readme("\n| Setting | Use |\n|---|---|\n| `DB_HOST` | server |\n| `DB_USER` | account |\n"), ".env.example": "DB_HOST=\nDB_USER=\n"},
    ),
    "DOC-09": (
        {**readme("\nUses PostgreSQL 16.\n"), "compose.yml": "services:\n  db:\n    image: postgres:18\n"},
        {**readme("\nUses PostgreSQL 18.\n"), "compose.yml": "services:\n  db:\n    image: postgres:18\n"},
    ),
    "DOC-10": (
        {"README.md": GOOD_README.replace("- Python 3.14\n- Docker 29.1", "- Python\n- Docker"), "a.py": "total = 1\n"}, {**readme(""), "a.py": "total = 1\n"}
    ),
    "GIT-01": ({"a.py": "total = 1\n"}, {"a.py": "total = 1\n"}, (["update"], ["feat: load the orders"])),
}  # fmt: skip
COPIED = "Our shop in Ghana handles about 4,000 orders a day, with one developer and two approved data hires. It has four problems"
REGISTER = "# Register\n\n| Place | Owner | What data |\n|---|---|---|\n| Laptops | {} | names, phones |\n"
SPARK = "from pyspark.sql import SparkSession\nspark = SparkSession.builder.getOrCreate()\n"
EXAMPLES.update(PIPELINE_EXAMPLES)
EXAMPLES.update(TOPIC_EXAMPLES)
EXAMPLES.update(
    {
        "GOV-04": ({"improvement.md": REGISTER.format("Ama Example")}, {"improvement.md": REGISTER.format("Head of Operations")}),
        "PERF-02": (
            {"jobs/a.py": SPARK + "orders = spark.table('orders').toPandas()\n"},
            {"jobs/a.py": SPARK + "orders = spark.table('orders').groupBy('day').count().toPandas()\n"},
        ),
        "PERF-03": (
            {"jobs/a.py": SPARK + "clean = F.udf(lambda text: text.strip())\n"},
            {"jobs/a.py": SPARK + "clean = F.trim('text')\n"},
        ),
        "PERF-06": (
            {"compose.yaml": "services:\n  db:\n    image: postgres:16.4\n"},
            {"compose.yaml": "x-usual: &usual\n  mem_limit: 1g\nservices:\n  db:\n    <<: *usual\n    image: postgres:16.4\n"},
        ),
        "SLOP-01": (
            {"jobs/a.py": 'def load():\n    """Load the orders."""\n    pass\n'},
            {"jobs/a.py": 'class Quiet(Handler):\n    def log(self):\n        """Say nothing."""\n'},
        ),
    }
)
