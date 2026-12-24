# Rule list

Status: in use. `hygiene.py explain RULE` gives the reason and fix for any rule.

**How to read it**

- **Check:** `scan` means a script can find it. `review` means it needs judgement, so the AI checklist covers it. `both` means the script finds candidates and the review confirms them.
- **Risk:** the default. A finding can move up or down depending on what it affects.
- **Source:**
  - Your reviews: `STRAT` (data_strategy_engagement), `PY` (python_programming), `SQL` (sql), `MOD` (data_modelling), `BD1` (big_data, lakehouse), `BD2` (big_data, streaming).
  - `F-R1` and similar: a rule in the original tool.
  - `STD`: published guidance. `J`: my judgement, with no evidence yet that your grader checks it.

## Correctness, transforms and analytical rigor (weight 3)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| COR-01 | Totals add up, and the arithmetic behind every headline figure is shown | review | High | PY |
| COR-02 | The same figure has the same value everywhere, and conclusions rest on current results | both | High | MOD, SQL |
| COR-03 | Every test can fail: nothing always passes, and everything it calculates is asserted | both | High | BD1, F-R26 |
| COR-04 | Tolerances and thresholds say why that value was chosen | scan | Medium | BD1 |
| COR-05 | Date windows state whether each end is included, and how part-months are treated | review | High | SQL, MOD |
| COR-06 | Values merged into one (such as two spellings of a status) are documented or cleaned at source | both | Medium | SQL |
| COR-07 | Joins don't multiply rows, and `DISTINCT` isn't used to hide it | both | High | J |
| COR-08 | Money uses exact decimal types, never floating point | scan | High | F-R3 |
| COR-09 | An empty group shows as "no data", not as zero | review | Medium | BD2 |
| COR-10 | Dates and times carry an explicit time zone | scan | Medium | J |
| COR-11 | Late and out-of-order data is handled, and incremental loads don't skip or repeat the boundary | review | High | J |
| COR-12 | Row counts and totals are reconciled from source to target | review | High | J |
| COR-13 | Surprising results are explained, not just recorded | review | Medium | MOD |
| COR-14 | Costs, rankings and assumptions the brief asks for are given, each with its basis | review | High | STRAT |
| COR-15 | Each business metric is defined once and reused | both | High | J |
| COR-16 | Technical claims were reproduced, and match the measurements beside them | review | Medium | MOD, F-R22 |
| COR-17 | Expected test values come from the rule's own settings, not copied numbers | both | Medium | BD2 |
| COR-18 | "Results didn't change" is proven by comparing outputs before and after | review | Medium | F-R6 |
| COR-19 | Tests cover boundaries, bad inputs and rules that interact | review | Medium | F-R9 |
| COR-20 | Tests don't depend on order, shared state, the working folder or tight timing | both | Medium | F-R20 |

## Pipeline reliability and orchestration (weight 3)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| REL-01 | Running a load twice doesn't duplicate rows, and generated keys stay stable | both | Critical | MOD, F-R27 |
| REL-02 | Multi-step loads run in one transaction, so a failure leaves nothing half-loaded | scan | High | MOD |
| REL-03 | Triggers, constraints and other guards are never switched off to make something pass | scan | Critical | SQL |
| REL-04 | Scripts don't rely on `sudo` or one machine's setup | scan | Medium | SQL |
| REL-05 | A crashed run doesn't block the next one | both | Medium | BD1 |
| REL-06 | A missing input gives a clear message, not a raw error | both | Medium | BD1 |
| REL-07 | Clean-up runs on failure, and the restored state is checked | review | Medium | BD2 |
| REL-08 | Each step is confirmed before the next one, and waits and locks have a time limit | both | Medium | BD2 |
| REL-09 | Two runs, or a check and a running job, can't collide | review | High | BD1 |
| REL-10 | Refresh order, schedule and recovery steps are written down | review | High | MOD |
| REL-11 | Benchmark commands are kept apart from the queries people run | scan | Medium | MOD |
| REL-12 | Shell scripts stop on failure and check before deleting anything | scan | High | F-R31 |
| REL-13 | Errors are caught narrowly, logged with their cause and never swallowed | scan | High | F-R24, F-R10 |
| REL-14 | Calls to outside systems have timeouts and limited retries | both | Medium | J |
| REL-15 | A chosen date range can be re-run without editing code | review | Medium | J |
| REL-16 | Stale data raises an alert that has an owner | review | High | J |
| REL-17 | Backup, restore and rollback are documented and tested | review | High | J |
| REL-18 | Failure and timeout paths are handled, and success is recorded only after it happens | review | High | F-R18 |
| REL-19 | Jobs log what happened and return a proper exit code, with messages that name the item | both | Medium | F-R4, F-R19 |
| REL-20 | Arguments and settings are validated before use | both | Medium | F-R5, F-R23 |

## Data quality and schema contracts (weight 3)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| DQ-01 | Comparisons handle nulls, so mismatches don't silently disappear | both | High | SQL |
| DQ-02 | Every data finding gives its row count and the query that found it | review | Medium | SQL |
| DQ-03 | Bad rows are kept with a reason, and tests cover missing ids and duplicates with different contents | review | High | BD2 |
| DQ-04 | Tests and answer keys use the same validation rules as the pipeline | review | High | BD2 |
| DQ-05 | Test tables carry the same constraints as production | both | Medium | BD2 |
| DQ-06 | Missing values are counted separately in quality checks | review | Medium | MOD |
| DQ-07 | Similar things are measured the same way | review | Medium | MOD |
| DQ-08 | Tables have primary keys, and relationships are enforced or tested | scan | High | STD |
| DQ-09 | Schemas are declared, not guessed from the file | scan | Medium | J |
| DQ-10 | An upstream column being added, renamed or retyped fails loudly | review | High | J |
| DQ-11 | Row counts and value ranges are checked against what's normal | review | Medium | STD |
| DQ-12 | Too many bad rows stops the load | review | Medium | J |
| DQ-13 | Complex diagnostic queries are proven on a small known example | review | Medium | SQL |

## Data governance and secrets (weight 3)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| GOV-01 | No passwords, keys or tokens in files, logs or git history | scan | Critical | F-scanner |
| GOV-02 | `.env` is ignored by git, said so in the README, and has a safe example file | scan | High | MOD, F-R34 |
| GOV-03 | Personal data is masked or left out of reporting tables, outputs and logs | both | High | MOD, F-R28 |
| GOV-04 | Client documents use role titles and avoid spelling out sensitive data | both | Medium | STRAT, PY |
| GOV-05 | Real account names aren't published in evidence | both | Medium | SQL |
| GOV-06 | Each control says how it's enforced and who checks it | review | Medium | STRAT |
| GOV-07 | SQL is never built by joining in outside input | scan | High | J |
| GOV-08 | No real personal data in samples, notebook outputs or saved logs | scan | High | J |
| GOV-09 | Jobs use accounts with only the access they need | review | High | J |
| GOV-10 | Retention and deletion are defined, and reach copies and backups | review | High | STRAT |
| GOV-11 | Open ports are limited to this machine, or explained | scan | High | F-R32 |
| GOV-12 | Connections that leave the machine are encrypted | both | Medium | J |

## Structure and script organization (weight 2)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| STR-01 | The README's folder tree matches the real files, with no empty or missing folders | scan | Medium | STRAT, PY, MOD |
| STR-02 | No near-identical scripts or queries; use a parameter or a shared view | scan | Medium | SQL, MOD |
| STR-03 | Paths, hosts, ports and container names come from settings | scan | Medium | SQL, BD1 |
| STR-04 | Shared setup and shared constants live in one place | both | Medium | BD1, F-R17 |
| STR-05 | A problem your own notes identify is fixed, or its risk is explained | review | Medium | SQL, F-R2 |
| STR-06 | Scripts don't edit the user's `.env` or silently change folder | scan | Medium | BD2 |
| STR-07 | One clear job per file or class | review | Medium | F-R25 |
| STR-08 | Importing a file does no work, and settings are passed in | scan | Medium | F-R7 |
| STR-09 | Development, test and production settings are separate | review | Medium | J |
| STR-10 | Production logic doesn't live only in notebooks | both | Medium | J |
| STR-11 | Every deliverable is linked from the README | scan | Low | STRAT, F-R29 |

## Reproducibility and dependencies (weight 2)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| REP-01 | Languages and packages are pinned in a file | scan | Medium | MOD, F-R34 |
| REP-02 | No packages that nothing uses | scan | Low | SQL |
| REP-03 | A fresh copy can be set up with one documented path | review | High | SQL, F-R11 |
| REP-04 | Every evidence file cited is in the repo | scan | Medium | SQL |
| REP-05 | Dates include the year, use one format and agree across documents | both | Medium | STRAT, PY |
| REP-06 | Evidence shows its date, command and, for timings, the hardware and method | both | Medium | BD1, MOD |
| REP-07 | Test data doesn't change between runs | scan | Low | BD2 |
| REP-08 | Columns or rows left out are listed openly, so new ones can't vanish | both | Medium | BD1 |
| REP-09 | Similar scripts accept the same options | review | Low | BD1 |
| REP-10 | The folder to run from is stated, or doesn't matter | both | Medium | MOD |
| REP-11 | Container images are pinned to a version | scan | Medium | STD |
| REP-12 | No packages with known security problems (needs an optional tool) | scan | High | STD |
| REP-13 | Database changes are versioned and ordered | review | Medium | J |
| REP-14 | Tests run automatically on each change | scan | Medium | J |
| REP-15 | No personal machine paths in committed files | scan | Low | F-R12 |

## Readability, naming and formatting (weight 1)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| READ-01 | No merge conflict markers | scan | High | PY |
| READ-02 | No placeholders or template text left | scan | Medium | STRAT, SQL |
| READ-03 | File names follow one style | scan | Low | STRAT, PY, MOD |
| READ-04 | Comments and headers describe the file they're in | review | Medium | MOD |
| READ-05 | Numbers with a meaning have a name or a comment | both | Low | BD2 |
| READ-06 | No cryptic one-liners, named lambdas or silenced style warnings | scan | Low | BD1, BD2 |
| READ-07 | SQL is indented consistently | scan | Low | BD1 |
| READ-08 | Names are full words, not single letters | scan | Low | BD1, F-R16 |
| READ-09 | Headings and lists are numbered in order, and documents render correctly | scan | Low | STRAT, PY, F-R33 |
| READ-10 | Tables have no unexplained empty cells or cut-off rows | scan | Low | STRAT, F-R33 |
| READ-11 | No stray spaces or repeated blank lines | scan | Low | PY, F-R30 |
| READ-12 | No commented-out code, debug output or unfinished markers | scan | Medium | F-scanner |

## Documentation and completeness (weight 1)

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| DOC-01 | Every promised file exists, or is marked as delivered elsewhere | scan | High | STRAT, PY |
| DOC-02 | No file stops mid-sentence or leaves a code block open | scan | Medium | STRAT, SQL |
| DOC-03 | No old status lines that contradict later results | scan | Medium | MOD |
| DOC-04 | No repeated paragraphs | scan | Low | PY |
| DOC-05 | Run commands are complete and shown where they're needed | review | Medium | BD2, MOD |
| DOC-06 | Settings in the README match `.env.example` | scan | Medium | SQL |
| DOC-07 | Known limits have an owner and a review date | review | Low | BD2 |
| DOC-08 | Long steps state the expected time and disk space | review | Low | BD2 |
| DOC-09 | README, settings, comments and code agree with each other | both | High | F-R21, F-R1 |
| DOC-10 | Prerequisites are listed with versions | both | Medium | F-R1, MOD |
| DOC-11 | Tables, columns, owners and data flow are documented | review | Medium | J |
| DOC-12 | AI use is described honestly where the brief asks for it | review | Medium | F-ai-log |

## Speed, unfinished code and commits

None of your six reviews deducted for these, so they never change the lab marks.

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| PERF-01 | No `SELECT *` in production queries | scan | Low | J |
| PERF-02 | Large data isn't pulled into one machine's memory (`collect()`, `toPandas()`) | scan | High | STD |
| PERF-03 | Python functions aren't used where Spark has a built-in one | scan | Medium | STD |
| PERF-04 | Uneven data, needless shuffles and many small files are dealt with | review | Medium | STD |
| PERF-05 | Large tables have suitable indexes or partitions, backed by a query plan | review | Medium | J |
| PERF-06 | Memory, CPU and running time have limits | scan | Medium | J |
| SLOP-01 | No empty or stub functions | scan | Medium | STD |
| SLOP-02 | Comments explain why, not what the line already says | review | Low | STD |
| SLOP-03 | Every package and function used really exists | both | High | STD |
| SLOP-04 | No unused scaffolding or generic filler text | both | Low | F-scanner |
| SLOP-05 | "It works" claims have saved evidence | review | Medium | F-R29 |
| GIT-01 | Commit messages are specific, short and accurately labelled | scan | Low | F-R13 |

## Data transformation and orchestration (added for this lab)

The scanner uses the dbt and Airflow rules only when it finds a dbt project or an Airflow DAG. `BRIEF` means the lab brief asks for it.

### dbt

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| DBT-01 | Incremental models have a `unique_key` | scan | High | BRIEF |
| DBT-02 | Incremental models re-read far enough back to catch late rows | both | High | BRIEF |
| DBT-03 | Models read tables through `ref()` and `source()` | scan | Medium | BRIEF |
| DBT-04 | Every mart model and column has a description | scan | Medium | BRIEF |
| DBT-05 | Tests would catch this data's real faults | both | High | BRIEF |
| DBT-06 | Raw tables have freshness limits, and something checks them | scan | High | BRIEF |
| DBT-07 | Reference data keeps its history in a snapshot | scan | Medium | BRIEF |
| DBT-08 | Tests and models aren't switched off or turned down to warnings without a reason | scan | High | SQL, J |
| DBT-09 | dbt's starter files are gone | scan | Medium | J |
| DBT-10 | dbt connection passwords come from the environment | scan | High | BRIEF |
| DBT-11 | dbt packages are listed with fixed versions | scan | Medium | J |
| DBT-12 | Models don't depend on today's date | scan | Medium | BRIEF |
| DBT-13 | Different sources become one shared shape, and each rule is written once | review | High | BRIEF |
| DBT-14 | The trail from raw file to figure is published and complete | review | High | BRIEF |

### Airflow

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| AIR-01 | Tasks retry | scan | Medium | STD |
| AIR-02 | A failed task sends an alert | scan | High | BRIEF |
| AIR-03 | Dates come from the run, not the clock | scan | High | BRIEF |
| AIR-04 | DAG files do no work while they load | scan | Medium | STD |
| AIR-05 | Tasks have a time limit | scan | Medium | STD |
| AIR-06 | The schedule, missed days and time zone are stated | scan | Medium | BRIEF |
| AIR-07 | Two runs can't write to the same tables at once | scan | Medium | BRIEF |
| AIR-08 | Commands don't hide a dbt failure | scan | High | J |
| AIR-09 | The DAG uses names this Airflow version has | scan | High | STD |
| AIR-10 | Alerts say what broke, for which run or file, and what to look at first | review | High | BRIEF |
| AIR-11 | Repeating a backfill is proven to change nothing | review | High | BRIEF |
| AIR-12 | More frequent and much larger files need no rebuild | review | High | BRIEF |

### Data and documents, for any project

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| DQ-14 | Combined tables keep the source of each row or figure | review | High | BRIEF |
| DQ-15 | Raw data is stored exactly as it arrived | review | High | BRIEF |
| DOC-13 | Post-mortems give the timeline, impact, root cause and next change, without blame | both | Medium | BRIEF |
| DOC-14 | Runbooks can be followed by someone new | both | Medium | BRIEF |
| DOC-15 | Client memos fit one page and avoid technical names | both | Medium | BRIEF |
| DOC-16 | Decision records name the choices, the reason and the cost of being wrong | review | Medium | BRIEF |
| DOC-17 | Incidents are logged from detection to proof of recovery | review | Medium | BRIEF |

## Best practices for five topics (added in 0.6.0)

These come from published guidance, read in December 2026. **On trial** means the findings are shown but not counted, until enough of them have been judged to be right. `docs/trials.md` has the results so far.

The scanner uses the Power BI and GitHub Actions rules only when the project has those files. It reads a Power BI model only when it's saved as text (`.tmdl` or `.bim`).

### Data transformation and orchestration

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| REL-21 | DELETE and UPDATE say which rows they change | scan, on trial | High | PLAN |
| REL-22 | A table that's dropped or emptied is filled again | scan, on trial | High | PLAN |
| COR-21 | Every join says how its rows match | scan, on trial | High | PLAN |
| DBT-15 | Only staging models read raw tables | scan, on trial | Medium | DBT |
| DBT-16 | Staging models clean one table each, without joins or totals | scan, on trial | Medium | DBT |
| DBT-17 | Complicated dbt logic has a unit test | review | Medium | DBT |
| AIR-13 | A test loads every DAG | scan, on trial | Medium | AIR |
| AIR-14 | Tasks don't pass files to each other on one machine's disk | scan, on trial | Medium | AIR |

### Power BI and business intelligence

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| PBI-01 | Power BI reports are saved as a project, not only as a .pbix file | scan, on trial | Medium | MS |
| PBI-02 | Power BI's saved data and personal settings stay out of git | scan, on trial | High | MS |
| PBI-03 | Tables are linked one way, from the lookup table to the detail table | scan, on trial | Medium | MS |
| PBI-04 | Divisions in measures handle zero | scan, on trial | Medium | MS |
| PBI-05 | Ids, codes and years aren't added up | scan, on trial | Medium | MS |
| PBI-06 | The model has one date table of its own | scan, on trial | Medium | MS |
| PBI-07 | Servers and folders come from parameters | scan, on trial | Medium | MS |
| PBI-08 | Every measure has a number format | scan, on trial | Low | MS |
| PBI-09 | Every measure is described | scan, on trial | Low | MS |
| PBI-10 | Money columns in the model use a fixed decimal type | scan, on trial | Medium | MS |
| PBI-11 | The model is a star: detail tables linked to lookup tables | review | High | MS |
| PBI-12 | Figures in the report agree with the source | review | High | J |
| PBI-13 | Who can see which rows is decided, set up and tested | review | High | MS |
| PBI-14 | Each page answers a question and is easy to read | review | Medium | J |
| PBI-15 | The refresh is scheduled, and somebody hears when it fails | review | Medium | J |

### Data governance, quality and security

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| GOV-13 | Database access is given to named roles, not to everyone | scan, on trial | High | DBX |
| GOV-14 | Each table says how sensitive it is and who owns it | review | Medium | DBX |
| GOV-15 | It's recorded who read or changed sensitive data | review | Medium | DBX |
| DQ-16 | Data is checked before anybody can use it | review | High | WAP |
| DQ-17 | What each shared table promises is written down and checked | review | Medium | ODCS |
| DQ-18 | A failed data check stops the pipeline | scan, on trial | High | J |

### GitHub Actions

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| GHA-01 | Actions from other people are fixed to an exact version. GitHub's own may use a version number | scan, on trial | Medium | GH |
| GHA-02 | A workflow says what it may do in the repository | scan | Medium | GH |
| GHA-03 | Text from outside is never pasted into a command | scan, on trial | High | GH |
| GHA-04 | Code from strangers never runs with the project's secrets | scan, on trial | Critical | GH |
| GHA-05 | Workflow jobs have a time limit | scan | Low | GH |
| GHA-06 | A failed check stops the workflow | scan, on trial | High | J |
| GHA-07 | Changes go live only after the tests pass | scan, on trial | High | J |
| GHA-08 | Two deployments can't run at once | scan, on trial | Medium | GH |
| GHA-09 | Workflows log in to the cloud without a stored key | scan, on trial | Medium | GH |
| GHA-10 | A change is tried in a test environment and approved before it goes live | review | Medium | GH |

### Quality assurance

| ID | Rule | Check | Risk | Source |
|---|---|---|---|---|
| COR-22 | The code that changes data has tests | scan, on trial | Medium | QA |
| COR-23 | No test is skipped without a reason | scan, on trial | Medium | J |
| COR-24 | Tests use their own small data, never the live database | review | High | QA |
| COR-25 | One test runs the whole pipeline on a small sample | review | Medium | QA |

### Where they come from

- `PLAN`: the improvement plan. Several SQL checkers have the same rules, such as [JetBrains](https://jetbrains.com/help/inspectopedia/SqlWithoutWhere.html) for a missing WHERE.
- `DBT`: dbt's guides on [structure](https://docs.getdbt.com/best-practices/how-we-structure/2-staging) and [unit tests](https://docs.getdbt.com/docs/build/unit-tests).
- `AIR`: [Airflow's best practices](https://airflow.apache.org/docs/apache-airflow/stable/best-practices.html).
- `MS`: Microsoft's [Best Practice Analyzer rules](https://github.com/microsoft/Analysis-Services/tree/master/BestPracticeRules), and its pages on [project files](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-dataset), [star schemas](https://learn.microsoft.com/en-us/power-bi/guidance/star-schema), [two-way links](https://learn.microsoft.com/en-us/power-bi/guidance/relationships-bidirectional-filtering), [DIVIDE](https://learn.microsoft.com/en-us/dax/best-practices/dax-divide-function-operator) and [row-level security](https://learn.microsoft.com/en-us/power-bi/guidance/rls-guidance).
- `GH`: GitHub's guides on [secure workflows](https://docs.github.com/en/actions/reference/security/secure-use), [pull_request_target](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target) and [lockfiles](https://docs.github.com/en/actions/concepts/security/workflow-dependency-lockfiles).
- `DBX`: [Databricks on data governance](https://docs.databricks.com/aws/en/lakehouse-architecture/data-governance/best-practices). The advice isn't only for Databricks.
- `WAP`: the "write, audit, publish" pattern, as [described by AWS](https://aws.amazon.com/blogs/big-data/build-write-audit-publish-pattern-with-apache-iceberg-branching-and-aws-glue-data-quality).
- `ODCS`: the [Open Data Contract Standard](https://bitol-io.github.io/open-data-contract-standard/latest/).
- `QA`: [Thoughtworks on testing data pipelines](https://www.thoughtworks.com/en-ca/insights/blog/testing/testing-data-pipelines) and [Microsoft's testing strategy](https://learn.microsoft.com/en-us/training/modules/implement-development-lifecycle-processes-in-azure-databricks/4-implement-testing-strategy).

## One open question for each category

`COR-00`, `REL-00`, `DQ-00`, `GOV-00`, `STR-00`, `REP-00`, `READ-00` and `DOC-00` ask the AI review what the other rules missed. Each has the title "Nothing else wrong that the other rules don't cover" and a medium risk.

## Rules for your remaining labs

The AWS rules come once you have the brief.
