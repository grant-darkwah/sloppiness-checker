"""A small dbt and Airflow project that passes every check, and one change for each rule that breaks it."""

GOOD = {
    "README.md": """# Fares pipeline

Loads each night's fares and builds the morning numbers.

## Prerequisites

- Docker 29.1, with 8 GB of memory

## Run it

1. Copy `.env.example` to `.env` and fill it in. `.env` is never committed.
2. Run `docker compose up -d`.
3. Open Airflow and switch on the `fares` DAG.

## Check it

1. In Airflow, run the `fares` DAG and wait for both tasks to turn green.
2. Run it again. The row count of `fct_fares` must not change.

## See where a figure comes from

Run `docker compose run --rm docs`, then open the dbt docs in a browser.

## Owner

The pricing team.
""",
    ".gitignore": ".env\ntarget/\nlogs/\n",
    ".env.example": "DB_USER=\nDB_PASSWORD=\n",
    "Dockerfile": """FROM apache/airflow:3.1.5
RUN python -m venv /opt/dbt-venv && /opt/dbt-venv/bin/pip install dbt-core==1.10.13 dbt-postgres==1.9.1
""",
    "docker-compose.yml": """services:
  airflow:
    build: .
    env_file: .env
    mem_limit: 4g
    volumes:
      - ./dbt:/opt/airflow/dbt
""",
    "dags/fares.py": '''"""Load each night's fares, then build the marts."""

from datetime import timedelta

import pendulum
from airflow.providers.smtp.notifications.smtp import SmtpNotifier
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

DBT = "/opt/dbt-venv/bin/dbt"
ALERT = SmtpNotifier(to="pricing@example.com", subject="{{ ti.task_id }} failed for {{ ds }}")
DEFAULTS = {
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
    "execution_timeout": timedelta(minutes=30),
    "on_failure_callback": ALERT,
}

with DAG(
    "fares",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Dhaka"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULTS,
) as dag:
    fresh = BashOperator(task_id="check_freshness", bash_command=f"{DBT} source freshness --project-dir /opt/airflow/dbt")
    build = BashOperator(task_id="build", bash_command=f"{DBT} build --project-dir /opt/airflow/dbt")
    fresh >> build
''',
    "tests/test_dags.py": '''"""Airflow has to be able to load every DAG."""

from pathlib import Path

from airflow.dag_processing.dagbag import DagBag


def test_every_dag_loads():
    assert DagBag(Path(__file__).parents[1] / "dags").import_errors == {}
''',
    ".github/workflows/check.yml": """name: check
on: pull_request
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: docker build --tag fares .
      - run: docker run --rm fares python -m pytest tests
""",
    "dbt/dbt_project.yml": """name: gobird
version: "1.0"
profile: gobird
models:
  gobird:
    staging:
      +materialized: view
""",
    "dbt/profiles.yml": """gobird:
  target: dev
  outputs:
    dev:
      type: postgres
      user: "{{ env_var('DB_USER') }}"
      password: "{{ env_var('DB_PASSWORD') }}"
""",
    "dbt/packages.yml": "packages:\n  - package: dbt-labs/dbt_utils\n    version: 1.3.0\n",
    "dbt/seeds/airlines.csv": "code,name\nBG,Biman\n",
    "dbt/snapshots/airlines.yml": """snapshots:
  - name: airlines_history
    relation: ref('airlines')
    config:
      strategy: check
      unique_key: code
      check_cols: all
""",
    "dbt/models/staging/sources.yml": """sources:
  - name: raw
    config:
      loaded_at_field: loaded_at
      freshness:
        warn_after: {count: 26, period: hour}
        error_after: {count: 50, period: hour}
    tables:
      - name: fares_a
""",
    "dbt/models/staging/stg_fares.sql": """with source as (

    select * from {{ source('raw', 'fares_a') }}

),

cleaned as (

    select
        booking_id,
        airline_code,
        cast(travel_date as date) as travel_date,
        cast(total_fare as numeric(12, 2)) as total_fare
    from source

)

select * from cleaned
""",
    "dbt/models/marts/fct_fares.sql": """{{ config(materialized='incremental', unique_key='booking_id') }}

with fares as (

    select
        booking_id,
        travel_date,
        total_fare,
        current_timestamp as built_at
    from {{ ref('stg_fares') }}
    {% if is_incremental() %}
    -- Files can arrive two days late, so each run reads the last three days again.
    where travel_date >= (select max(travel_date) - interval '3 days' from {{ this }})
    {% endif %}

)

select * from fares
""",
    "dbt/models/marts/marts.yml": """models:
  - name: fct_fares
    description: One row for each booking.
    columns:
      - name: booking_id
        description: The booking's own number.
        data_tests: [unique, not_null]
      - name: travel_date
        description: The day of the flight, in Dhaka time.
      - name: total_fare
        description: Fare paid, in taka.
        data_tests:
          - dbt_utils.accepted_range:
              arguments: {min_value: 0}
      - name: built_at
        description: When this row was written.
""",
}


def changed(path, *changes):
    """The good project, with one file changed. Without changes, that file is removed."""
    files = dict(GOOD)
    text = files.pop(path)
    for old, new in changes:
        assert text.count(old) == 1, (path, old)
        text = text.replace(old, new)
    return {**files, path: text} if changes else files


DAG, MART, NOTES = "dags/fares.py", "dbt/models/marts/fct_fares.sql", "dbt/models/marts/marts.yml"
SOURCES, STAGING = "dbt/models/staging/sources.yml", "dbt/models/staging/stg_fares.sql"
POST_MORTEM = """# Half-finished load

## Timeline

- 02:10 The load stopped.
- 02:11 The alert arrived.

## Impact

Fares for one day were missing until 07:00.

## Root cause

The disk was full.

## What changes next

An alert now goes out at 80% full.
"""
RUNBOOK = """# The load stopped halfway

You see an alert called "load failed".

1. Run `make reload DAY=2026-12-01`.

To confirm it worked, compare the row count with the file.
"""
MEMO = "# To the head of pricing\n\nEvery morning you now get one table of average fares. {}\n"

PIPELINE_EXAMPLES = {
    "DBT-01": (changed(MART, (", unique_key='booking_id'", "")), GOOD),
    "DBT-02": (changed(MART, (" - interval '3 days'", ""), (">=", ">")), GOOD),
    "DBT-03": (changed(MART, ("{{ ref('stg_fares') }}", "staging.stg_fares")), GOOD),
    "DBT-04": (changed(NOTES, ("        description: Fare paid, in taka.\n", "")), GOOD),
    "DBT-05": (changed(NOTES, ("[unique, not_null]", "[not_null]")), GOOD),
    "DBT-06": (changed(DAG, ("source freshness", "debug")), GOOD),
    "DBT-07": (changed("dbt/snapshots/airlines.yml"), GOOD),
    "DBT-08": (
        changed(NOTES, ("arguments: {min_value: 0}", "arguments: {min_value: 0}\n              severity: warn")),
        GOOD,
    ),
    "DBT-09": ({**GOOD, "dbt/models/example/my_first_dbt_model.sql": "select 1 as id\n"}, GOOD),
    "DBT-10": (changed("dbt/profiles.yml", ("\"{{ env_var('DB_PASSWORD') }}\"", "airflow")), GOOD),
    "DBT-11": (changed("dbt/packages.yml", ("    version: 1.3.0\n", "")), GOOD),
    "DBT-12": (changed(MART, ("    {% endif %}", "    and travel_date < current_date\n    {% endif %}")), GOOD),
    "AIR-01": (changed(DAG, ('    "retries": 2,\n', "")), GOOD),
    "AIR-02": (changed(DAG, ('    "on_failure_callback": ALERT,\n', "")), GOOD),
    "AIR-03": (changed(DAG, ("build --project-dir", "build --vars $(date +%F) --project-dir")), GOOD),
    "AIR-04": (changed(DAG, ("DEFAULTS = {", 'KEEP = Variable.get("keep_days")\nDEFAULTS = {')), GOOD),
    "AIR-05": (changed(DAG, ('    "execution_timeout": timedelta(minutes=30),\n', "")), GOOD),
    "AIR-06": (changed(DAG, ("    catchup=False,\n", "")), GOOD),
    "AIR-07": (changed(DAG, ("    max_active_runs=1,\n", "")), GOOD),
    "AIR-08": (changed(DAG, ("build --project-dir /opt/airflow/dbt", "build --project-dir /opt/airflow/dbt || true")), GOOD),
    "AIR-09": (changed(DAG, ("    schedule=", "    schedule_interval=")), GOOD),
    "DOC-13": (
        {"postmortems/load.md": "# Half-finished load\n\nThe load stopped, and it was fixed.\n"},
        {"postmortems/load.md": POST_MORTEM},
    ),
    "DOC-14": (
        {"runbooks/load.md": "# The load stopped\n\nAsk the data team to load it again.\n"},
        {"runbooks/load.md": RUNBOOK},
    ),
    "DOC-15": (
        {"client_memo.md": MEMO.format("They come from an Airflow DAG and dbt models.")},
        {"client_memo.md": MEMO.format("Both suppliers are in it.")},
    ),
}
