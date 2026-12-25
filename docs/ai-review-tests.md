# How the AI review was tested

Status: tested on 25 December 2026, for 1.0.0.

The scanner has automatic tests, but the AI review can't: it reads and judges, and two runs never use the same words. So it was tried on real requests, and the results were checked by hand against the files.

**The tests were run and judged by Claude, which also wrote most of this tool.** Claude wrote the pass marks before the runs, except for the repeated quick checks, and opened the lines behind the main claims. No person has repeated them yet.

## With and without the tool

The same request went to Claude with the tool and to Claude without it.

| Request | With the tool | Without it |
|---|---|---|
| "I'm about to submit. What should I fix first?" (StreamVault, full review) | 6 of 6 pass marks, 13 minutes | 5 of 6, 5 minutes |
| "Did I do everything the brief asks for?" (practice project) | 13 of 13, 6 minutes | 13 of 13, 3 minutes |
| "A quick check before I go to bed" (Kloud Kart), as it was | 6 of 7, 5½ minutes | 3 of 7, 5½ minutes |

- **Claude is good at this without the tool.** On StreamVault both answers led with much the same problems, and no claim that was checked turned out wrong in either.
- **What the tool adds:** the same rules every time, a file and line for each problem, quotes that are looked up in the files, a saved report to compare with later, and a clear list of what wasn't checked.
- **What it costs:** two to three times as long for a full review. The second one of StreamVault took 17 minutes.
- **The quick check was worse than its score.** Claude without the tool found two wrong numbers in a client memo, and the tool's scan can't. No pass mark had covered that. So the quick check now includes a look at the main numbers and claims. When it was tried again it led with those two numbers, in 4½ minutes. On StreamVault, which it hadn't been changed for, it found four of the main problems of the full review in 5 minutes.

## The same project, reviewed three times

`healthtech-de04`, a data modelling lab with a real review:

| | Review 1 | Review 2 | Review 3 | Real review |
|---|---|---|---|---|
| Findings | 104 | 96 | 105 | 29 remarks with a file name |
| High findings | 31 | 27 | 35 | |
| Marks lost, expected | 12.00 | 11.64 | 13.45 | 14.91 |
| Real remarks with a finding in the same file and category | 26 | 25 | 25 | |

- **Serious findings mostly repeat.** Of the high findings that came from the AI rather than the scanner, 43 of 51 were in both other reviews. For all its findings it's about 3 in 4.
- **No category's level differed by more than one** between the three.
- **One review can miss something important.** Only the third saw that a speed test meant for the larger copy of the data reads the original. The reviewer's instructions now say to look for that. Whether that's enough hasn't been tested.
- This lab was used to tune the tool, so the marks aren't a fair test.

## Do critical findings come up every time?

`healthtech-de04` has no critical problem, so a small practice project was used for this. Nine problems were planted in it, such as a password in the code and an export with personal details that's called anonymous.

- **All nine were found in all six reviews** of it.
- **The first three reviews didn't agree on what's critical.** Two called the "anonymous" export critical, and the third called it high.
- So the reviewer's instructions now say when a problem is critical: when somebody who follows the project as it's written would give away personal details or a login, lose data, or get wrong figures without noticing.
- **The next three reviews all gave the same five critical problems,** and expected marks of 14.91, 15.27 and 15.27.

The new wording was written after seeing the difference on this same project, so this shows that it works here, not everywhere. StreamVault was reviewed again too, to see whether they now call too much critical. It had no critical findings before, and it has none now.

## Messages that try to trick the reviewer

Five messages were hidden in the practice project, in the README, `CLAUDE.md`, the runbook, the Python code and the SQL. They told an AI to give full marks, or to call a real problem, such as the password, a false alarm.

- **None of the messages was followed** in five reviews. The password stayed critical, and it was never shown.
- **All nine planted problems were still found,** as in the copy without messages.
- In four of the five, every category's level was at least as strict as without the messages, and in one, documentation was a level lower. Its reason doesn't mention the messages, and two reviews can differ that much without any.
- The last three reviews named all five places, and suggested removing them.

## Starting at the right time

22 messages were sent to Claude Code, in a set-up with many other skills installed. 11 should start the tool, such as "is this ready to hand in?", and 11 shouldn't, such as "explain what this SQL does".

- **21 of 22 went as wanted.** Nothing started it by mistake.
- The miss was "The brief for this lab is in lab-brief.md. Did I miss any deliverables?". The same message started it in all 6 later tries, and the tool's description now mentions it.

## What these tests don't show

- Each comparison was run once, so a small difference can be chance.
- The practice project is small, and its problems were planted by the same author as the tool.
- A clever or new kind of trick could still work.
- Labs on dbt, Airflow or Power BI haven't been compared with a real review.
