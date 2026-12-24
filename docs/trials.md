# New checks on trial

Status: in use. Last measured on 24 December 2026, for 0.6.0.

A new scanner check starts on trial. Reports show what it finds in a section of its own, but it isn't counted, doesn't change the marks or a baseline, and can't block anything. A finding counts once the AI review confirms it.

## When a check leaves the trial

All of these have to be true:

- Two reviewers who didn't write the check judged at least **5** of its findings.
- Those findings came from at least **3 different projects**. Several copies of one mistake in one project prove little.
- At most **1 in 5** was a false alarm. When the reviewers disagree, it counts as a false alarm.

To let a check count, remove `trial` from its entry in `rules.json` and "on trial" from `docs/rules.md`, and add the result below.

## How the first round was done

- The new checks were tried on 18 public projects, and what was wrong was fixed.
- They then ran on 20 other public projects that nobody had opened. They gave 94 findings.
- Two fresh AI reviewers each judged 98 findings on their own: up to 10 for each new check, and 20 from older checks mixed in. They weren't told which checks were new, or what result was hoped for.
- They agreed on 95 of the 98.

**These are AI reviewers, not people.** The projects are mostly demos and templates, so a check may do better or worse on real work.

## Results

| Check | Judged | Projects | False alarms | Result |
|---|---|---|---|---|
| GHA-02 workflow permissions | 10 | 7 | 0 | **Counts from 0.6.0** |
| GHA-05 workflow time limits | 10 | 8 | 0 | **Counts from 0.6.0** |
| PBI-09 measure descriptions | 10 | 2 | 0 | On trial: too few projects |
| PBI-07 servers written into queries | 9 | 1 | 0 | On trial: too few projects |
| GHA-01 actions on an exact version | 10 | 5 | 5 | On trial: too many false alarms. Changed since |
| PBI-06 one date table | 5 | 2 | 2 | On trial: too many false alarms. Changed since |
| AIR-13 a test loads the DAGs | 4 | 4 | 0 | On trial: too few findings |
| COR-22 code has tests | 4 | 4 | 0 | On trial: too few findings |
| GHA-08 deployments at the same time | 3 | 3 | 0 | On trial: too few findings |
| PBI-05 ids added up | 2 | 2 | 0 | On trial: too few findings |
| PBI-10 money types | 2 | 1 | 0 | On trial: too few findings |
| PBI-08 number formats | 1 | 1 | 0 | On trial: too few findings |
| DBT-15 raw tables | 2 | 2 | 1 | On trial: too few findings |
| PBI-01 `.pbix` files | 2 | 2 | 1 | On trial: too few findings |
| GHA-06 hidden failures | 2 | 1 | 2 | On trial: too few findings. Changed since |
| REL-22 dropped tables | 2 | 1 | 2 | On trial: too few findings. Changed since |

The other 14 found nothing in those 20 projects, so nothing is known about their false alarms: REL-21, COR-21, COR-23, DQ-18, GOV-13, DBT-16, AIR-14, PBI-02, PBI-03, PBI-04, GHA-03, GHA-04, GHA-07 and GHA-09.

The 3-project condition was added after the results were in, because all 9 findings for PBI-07 were one server name in one project. It keeps PBI-07 and PBI-09 on trial, which would have passed without it.

## Older checks aren't perfect either

Of the 20 findings mixed in from older checks, 10 were judged false alarms by at least one reviewer, and 8 by both. That's too few to give a rate for any one check, but it's more than hoped for. Those checks were built around four projects, and public ones are written differently.

Fixed because of it: retries asked for on tasks that do nothing (AIR-01, AIR-02 and AIR-05), code marks shown inside a code block (DOC-02), and a link in an error message taken for a connection (GOV-12).

Not fixed yet: copies that are kept the same on purpose, and similar files whose percentage reads too high (STR-02), example code in an `archive` folder, files written by another program (READ-11), and a warning about shared tables for a DAG that writes to none (AIR-07).

## The password finder and Gitleaks

[Gitleaks](https://github.com/gitleaks/gitleaks) is a well-known tool for finding passwords. Two fresh AI reviewers each made up their own passwords, keys and harmless lines before they read this tool's code, and tried version 8.30.1 and this tool on the same files:

| Round | Planted | This tool | Gitleaks |
|---|---|---|---|
| 1, before the finder was rewritten | 162 passwords and keys | 108 | 53 |
| | 87 harmless lines (lower is better) | 9 | 2 |
| 2, after it was rewritten | 128 passwords and keys | 113 | 49 |
| | 132 harmless lines (lower is better) | 5 | 0 |

By kind, round 2 found 34 of 38 service keys (Gitleaks 32), 54 of 60 generated passwords (16) and 25 of 30 ordinary ones such as `Accra2024!` (1). The common misses and false alarms from round 2 were fixed afterwards and are now tests, but nobody independent has measured it again since.

Gitleaks raises fewer false alarms and knows many more services. It isn't used here, because it misses most ordinary passwords, and it would be another program for everybody to install.

**Still missed:**

- files of a kind that isn't opened, such as `.pem`, `.ps1`, `.java` and `Dockerfile.prod`, and files that aren't UTF-8. The report counts or lists them
- a password with no password-like name near it, such as `("etl", "...")`
- one in a table in a document, or shorter than 6 characters
- old ones in the git history of `.json`, `.csv` and `.ipynb` files
