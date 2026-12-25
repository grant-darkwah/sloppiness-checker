# Scoring, levels and accuracy targets

Status: approved on 22 December 2026 (Stage 0).

**Lab marks are experimental.** Reports show risk levels, and add marks only with `--lab-marks`. They stay experimental until three unseen labs in a row are within 3 points. Before version 0.5.0 the command was called `grade`, and the results below were measured with it.

## The points formula

Points lost in a category = level × weight × 4/11 (about 0.364).

| Category | Weight | Level 1 | Level 2 | Level 3 |
|---|---|---|---|---|
| Correctness, transforms and analytical rigor | 3 | 1.09 | 2.18 | 3.27 |
| Pipeline reliability and orchestration | 3 | 1.09 | 2.18 | 3.27 |
| Data quality and schema contracts | 3 | 1.09 | 2.18 | 3.27 |
| Data governance and secrets | 3 | 1.09 | 2.18 | 3.27 |
| Structure and script organization | 2 | 0.73 | 1.45 | 2.18 |
| Reproducibility and dependencies | 2 | 0.73 | 1.45 | 2.18 |
| Readability, naming and formatting | 1 | 0.36 | 0.73 | 1.09 |
| Documentation and completeness | 1 | 0.36 | 0.73 | 1.09 |

The weights are worked out from your reviews, not published by the grader. They fit every deduction. Data quality, governance and reproducibility have never been seen at level 3, so those values are predicted.

## Your six reviews

| Review | Points lost | Matching project here |
|---|---|---|
| data_strategy_engagement | 10.91 | none found |
| python_programming (cites strategy documents) | 10.55 | none found |
| sql | 12.73 (printed) | kloud-kart-db-solution, all cited files |
| data_modelling | 14.91 | healthtech-de04, 11 of 12 cited files |
| big_data, lakehouse | 4.00 | Apache Spark Project, all cited files |
| big_data, streaming | 5.45 (printed) | Apache Spark Project 2, all cited files |

Only two reviews print a total, and the formula gives both exactly. The other four totals are calculated with it. StreamVault has no matching review.

## What makes a level

A category with nothing to report is left out and costs nothing.

- **Level 1, small lapses:** the work holds up. Nothing found changes a result or stops someone re-running it.
- **Level 2, a real gap:** the core is sound, but a reader would be misled somewhere or need manual steps.
- **Level 3, a broken promise:** the main thing the category protects fails, or a deliverable contradicts itself.

| Category | Seen at level 1 | Seen at level 2 | Seen at level 3 |
|---|---|---|---|
| Correctness | A test that always passes; an unexplained tolerance | An unclear 12-month window; an out-of-date conclusion | Totals that can't be traced; two values for one measurement |
| Reliability | State left after a crash; a restore not checked | not seen | Re-running duplicates rows; a guard switched off for a test |
| Data quality | Missing test cases; a test table without constraints | Nulls dropping out of a check; findings without counts | not seen |
| Governance | An account name in evidence; masking not confirmed | Staff named beside sensitive data; a control with no enforcement | not seen |
| Structure | Repeated setup code; hardcoded paths | Four near-identical queries; README tree not matching | Whole SQL files copied per dataset; declared structure not delivered |
| Reproducibility | A fixed date tied to sample data | Unused packages; manual setup; conflicting dates | not seen |
| Readability | Cryptic one-liners; a placeholder badge | Duplicate section numbers; wrong file headers | Merge conflict markers |
| Documentation | A command missing from a table | Old status text; evidence that can't be opened | Missing or cut-off deliverables |

**How `report --lab-marks` picks a level**

- With an AI review, the reviewer gives each category one overall level, using the three definitions above. That's the expected level.
- A critical finding always means level 3.
- Worst case is one level higher than expected wherever a finding points higher. A dismissed finding that's waiting for a person to confirm it counts there as if it were real, so a critical one means level 3.
- Without an AI review, the level comes from the findings alone. Critical means level 3, high means level 2, and the rest means level 1. A few rules count for more because real reviews marked them down harder, such as copied files and a README that doesn't match.

Counting findings didn't work with an AI review. A careful reader always finds something serious, so nearly every category came out at level 2.

## Accuracy targets

| Target | Proposed |
|---|---|
| Critical problems planted in test examples | All caught |
| Real findings marked `scan` or `both`, in the four matching projects | At least 8 in 10 caught |
| All real findings in those projects, with the AI review | At least 7 in 10 caught |
| False alarms across your projects | At most 1 in 5 findings |
| Lab marks, per category | Within one level |
| Lab marks, total | Within 3 points |

### Results for Stage 1, the scanner

Measured on 22 December 2026.

- **The most serious problems in your reviews:** both were caught (`REL-01` and `REL-03`). `REL-01` was later lowered to high, because the tables have primary keys: a second run stops with an error and adds no rows.
- **Real `scan` or `both` findings, in the versions your instructor reviewed:** 58 of 67 caught (87%). A catch means the right rule in the right file, not always the same line.
- **Findings only the AI review can catch:** 25 of 92. The scanner can't see these.
- **False alarms:** I first judged samples myself and got about 1 in 7. That was too kind: see the Stage 2 results.

To repeat the first measurement, scan each reviewed version with `--format json`, then run `tools/measure.py`.

### Results for Stage 2, the grade

Measured on 22 December 2026. Four AI reviewers each read one project, in the version your instructor reviewed. They weren't shown the real reviews.

| Review | Real | Scanner only | With AI review | Worst case |
|---|---|---|---|---|
| sql | 12.73 | 11.64 | 11.27 | 16.36 |
| data_modelling | 14.91 | 9.82 | 13.82 | 18.18 |
| big_data, lakehouse | 4.00 | 9.82 | 6.55 | 12.00 |
| big_data, streaming | 5.45 | 4.73 | 8.36 | 13.09 |

- **A project that is only documents:** the scanner alone first gave the strategy lab 3.27 points, and 4.73 after two checks were added because of it. Your instructor took off 10.53. Most of those marks were for sums that don't add up and similar problems a script can't judge. With the AI review it came to 9.09, worst case 9.45, and 18 of the 20 real remarks had a finding in the same file and category. The reviewer didn't see the real review, but two checks and part of its guide were written after I had, so expect a little less on a new project.
- **Scanner only, with the checks as they are now:** 10.55 for sql, 9.82 for data_modelling, 7.64 for the lakehouse, 3.64 for streaming and 4.73 for the strategy lab. That is between 6 points too kind and 4 too harsh. The table above shows Stage 2.
- **Levels:** 31 of 32 within one, and 16 of 32 exact. Guessing level 1 every time gets 15 exact, so trust the totals more than any single level.
- **Real remarks with a finding in the same file and category:** 67 of 92 (73%) with the AI review, 51 without. Same file and category doesn't always mean the same problem.
- **Scanner false alarms, judged by those reviewers:** 47 of 161 (29%) at first, 24 of 137 (18%) after fixing the general causes. Half of those left are marked "possible".
- **Quotes:** every finding in the four reviews matched the file it named.
- **Pattern to expect:** weaker projects came out slightly too kind, and strong ones 2 to 3 points too harsh.
- **Not tested on real work:** `trace`. It has been tried on a practice project with a made-up brief, and got all 13 requirements right.
- **Three reviews of `data_modelling` while preparing 1.0.0** gave 12.00, 11.64 and 13.45, against the real 14.91. `docs/ai-review-tests.md` has the details.

The grading method was chosen after seeing results on these four projects, and the false alarms were fixed on them too. Expect a new project to do somewhat worse.

### Results for the dbt and Airflow rules

There's no real review of a dbt or Airflow lab yet, so nobody knows how well these rules match your instructor.

- **Made-up examples:** every rule catches a project that breaks it, and leaves a good one alone.
- **Public projects:** I ran them on three and read a sample of the findings. That exposed several false alarms, which are fixed.
- **Earlier labs:** the scanner still catches 58 of the 67 problems a script can find.

`train` will give the first real measurement, when the review of this lab comes back.

**A limit to know about:** I wrote these rules after reading all six reviews, so doing well on them shows the tool fits the past, not that it predicts the future. The first fair test is your next lab: run `report --lab-marks` before you submit, then compare it with the real review.
