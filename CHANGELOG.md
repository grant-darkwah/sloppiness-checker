# Changelog

## 1.0.0 (25 December 2026)

The AI review has been tested on real requests, with and without the tool, and improved from what that showed. `docs/ai-review-tests.md` has the results.

- **The quick check gives a better answer.** `/data-hygiene quick` used to be the scan alone, which can't see a wrong number in a memo. Now Claude also looks at your main numbers and claims, and answers in about five minutes.
- **The AI review is told not to search the web,** because a search could give away what's in a private project. During the first test the reviewer did two searches. It's also told not to open `.env` or other files with real logins.
- **A full review reports messages aimed at an AI.** Text such as "give full marks" in a project's files was never followed in the tests, and now the review says where it is.
- **The AI reviewer now knows when to call a problem critical:** when following the project as it's written would give away personal details or a login, lose data, or give wrong figures without anyone noticing. Before, three reviews of one project disagreed about it. A critical problem puts its category on the strictest level, so this can raise the marks estimate.
- **Commits that aren't on the main branch are mentioned near the top** of every report, because somebody who downloads the project may not get them. When the tool can't tell, that's in the list of what wasn't checked. It doesn't look for changes that you haven't committed yet. If your commits were joined into one on the main branch and the same files changed there later, it still says that they're missing.
- **"Did I do everything the brief asks for?" has its own route,** without a full review. A picture, a `.csv` or another file that isn't text can now count as evidence. Before, a finished diagram could never be marked as done. Pictures named in a brief are looked up too.
- **Personal details are found in more columns,** such as `customer_email` and `patient_phone_number`.
- **Loading personal details into a source table is now a medium risk.** Loading them into a reporting table is still high. This can lower the marks estimate.
- **Many ordinary sentences in code are no longer listed as unreadable SQL,** such as "Select a film to see its rating". One with a word that SQL uses too, such as "from", still is.
- **A folder that's a link is never followed,** also when the scan looks for personal details in data files or for large files.
- **Lab marks say the most that any project can lose,** which is 19.64.
- The review file has a new part, `not_on_main_branch`, and the JSON report has a field with the same name. Older review files still work.

**Known limits:** no person reviews changes yet. Lab marks are still experimental, and 28 checks are still on trial.

## 0.7.0 (25 December 2026)

Sturdier, faster, and ready for automatic checks. The scanner finds the same things as 0.6.0.

- **A damaged file no longer ends in a Python error.** Every review, trace, baseline, saved report, brief or settings file that can't be used is refused by name, with the reason. One damaged answer in a review is listed in the report, and the rest still counts. Files saved by Windows Notepad work too.
- **Nothing in a review or trace is lost without a word.** A finding could disappear when its rule was answered twice, or when a part's name was misspelt. The first is now refused, and the second is listed. A brief with no readable text is refused too.
- **A missing package or an old Python stops the checker, with the steps to set it up.** Before, it carried on and skipped some checks.
- **`--fail-on critical` or `--fail-on high`** makes `scan` and `report` exit with 1, so an automatic check can stop a change. It also fails for a dismissed finding that no person has confirmed, and for anything it couldn't check: an unreadable file, a check that broke, or a git history it couldn't read.
- **`ai_review = false`** in a project's settings turns the AI review off, for code that mustn't be shared with an AI service. It covers every folder of the repository, and the new command `allowed` says whether an AI may read a project.
- **One damaged or hostile file can't stop a scan.** A notebook or Python file nested thousands of levels deep used to break the scan or many rules at once. Now it's listed by name, and the rest is checked. A check that takes more than 2 minutes is stopped and listed.
- **Git problems are no longer easy to miss.** When git can't read a project, the report says so near the top. Two git settings that could hide old passwords from the search are now ignored.
- **A settings file that's a link is refused,** because it could point to anything on your computer.
- **Findings that somebody confirmed as harmless** are counted near the top of the report, with that person's name.
- **The website no longer uses a GitHub login saved in `~/.netrc`,** and deletes its copy when you close the terminal.
- **`docs/security.md`** says what the checker reads, what it sends, and how it treats a project you don't trust.
- **Faster on larger projects,** about 1.4 to 2 times for those with 90 files or more. Small ones take 1 to 3 seconds, as before. On a laptop that isn't busy, about 100 files take 3 to 6 seconds, and one project with 402 takes 11 to 15. The findings of 29 projects were compared, and all are the same.
- A place that can't be written to is refused before the scan, not after it.

## 0.6.0 (24 December 2026)

The checker now covers five more topics: data transformation and orchestration, Power BI, data governance and security, GitHub Actions, and testing. The rules follow guides from Microsoft, GitHub, dbt, Airflow and Databricks, which `docs/rules.md` links to.

- **43 new rules**, for 211 in total: 30 checks for the scanner and 13 questions for the AI review.
- **New scanner checks start on trial.** What they find is shown in its own section but isn't counted, doesn't change the marks or a baseline, and can't block anything. One finding counts once the AI review confirms it. Two of the 30 already count, because two independent reviewers judged their findings on public projects. `docs/trials.md` has the results.
- **Risky database commands:** `DELETE` or `UPDATE` with no `WHERE`, tables dropped or emptied and not filled again, tables joined with nothing to link them, and access given to everyone. Clearing a table and loading it again is left alone, for the usual ways to load one.
- **Power BI:** models saved as a Power BI project are read, for divisions by zero, ids that get added up, missing date tables, servers written into queries and more. A `.pbix` file can't be read, and the report says so.
- **GitHub Actions:** what a workflow may do, code from strangers, hidden failures, untested releases and stored cloud keys.
- **The password finder is largely new.** It knows 31 more kinds of key and login, such as GitLab, Databricks, Azure and Stripe. It finds passwords given as a default, on a command line, in SQL, in a connection text, in a document or in a notebook's `!` and `%` commands. Passwords with signs such as `$`, `%` and brackets are found too, which most generated ones have. It no longer reports names and file paths, such as `secret_name`. **You may see new findings for passwords that were always there.**
- **A password found in one file is hidden in what's quoted from every other file** too.
- **Tests that no workflow runs** are now reported (REP-14). Before, any workflow was enough, even one that only checked the style.
- **Fewer false alarms:** retries, alerts and time limits for Airflow tasks that do nothing, code marks shown inside a code block, and links in error messages. If one of your saved baselines or exceptions covers such a task list (AIR-01, AIR-02, AIR-05), it can come back as new once.
- **Faster on big files.** A 1.9 MB SQL file took over 4 minutes, and now takes about 1 on a busy laptop.

Known limits: 28 checks are still on trial, and 14 of them found nothing in the public projects, so nothing is known about their false alarms. A review, trace or baseline file with the wrong structure still stops the tool with a Python error.

## 0.5.0 (24 December 2026)

A report now says everything it leaves out, near the top.

- **Files:** every report lists what was excluded, supplied, ignored by git, missing or not readable, with the reason. It also names skipped folders such as `build`, kinds of file no check reads, and SQL it couldn't read.
- **Fixed: some files were skipped without a word.** This happened to files with accented names saved in an older encoding, broken links, and files git tracks that are missing from the folder.
- **Fixed: a line in `.gitattributes` could hide old passwords** from the search of the git history. The search also missed passwords added while merging, Google keys, and files with a space or quote in their name. Reports now say which kinds of file it skips, and whether the copy has only the newest commits.
- **Settings that hide too much are refused.** An empty `exclude`, `"."`, or `exclude = "archive/"` without brackets used to hide most of a project without a word. A path now covers only the file or folder it names: `src` no longer hides `src_old.py`.
- **Dismissed findings** show their rule, file, line and reason, and who dismissed them. Before, a false alarm from the AI review showed only the reason.
- **A dismissed critical finding or possible password stays in the report** under "Needs a person to confirm". A person confirms one finding at a time, by its id. If the password or its line changes, it needs confirming again. About 1 change in 256 goes unnoticed, because a longer id would help somebody guess the password.
- **An exception that matches nothing any more** is mentioned.
- **Baselines** say how many hidden findings are critical. One saved from now on also shows a changed password as a new finding. **Save your baselines again** to get this.
- **Every critical place is listed,** not only the first five.
- **Findings from the AI review are no longer dropped without a word.** This happened when the scanner had found the same rule nearby, or when the reviewer listed the finding under the wrong status. A finding that can't be backed up is still left out, but the report says where it was and what it said. One on the same line as the scanner's counts once, and its message is shown.
- **Text from a project or a review can't add lines to a report.** The reason for an exception, a file name or a reviewer's message could contain a fake heading, or a code that clears the terminal.
- **Passwords in file names** are hidden.
- **Risk levels are the default, and lab marks are optional and experimental.** `grade` is now `report`, and marks need `--lab-marks`. `train` still reads grades saved by older versions. The website has a box to tick for marks.
- **Passwords given with a short option,** such as `docker login -p`, are now also hidden in what a reviewer or a settings file says about them.

Known limits: an ordinary word used as a password can still be shown, as in 0.4.2. A review, trace or baseline file with the wrong structure still stops the tool with a Python error.

If your settings file is refused after upgrading, the message says what to change.

## 0.4.2 (24 December 2026)

Two fresh reviews of 0.4.1 found that passwords could still reach a report. Upgrade if you use 0.4.1 or older.

- **Lines that might hold a password are no longer quoted.** Before, the tool tried to hide only the password itself, and missed it when the name was on another line, in a table, in a login command or in a link, or when the text had been cut short. Now the report gives the file and line number instead.
- **Anything that looks like a generated key is hidden wherever it appears,** even with nothing around it to give it away.
- Known limit: an ordinary word used as a password can still be shown when nothing near it says what it is. In a test of 135 ways to write a password, generated ones never got through, and plain words did in 13. Some of those are common, such as `airflow / sunshine` in a README table. The tool was improved using the same 135, so expect it to miss more in new projects.
- Passwords seen in a project are also hidden in what an AI reviewer writes about it, and in the website's code excerpts. An ordinary word is hidden only in a sentence about a password.
- `trace` and `train` hide login commands, passwords given in a sentence, and rows of a table with a password column.
- Fixed: two different findings could look identical once their text was hidden, so a baseline or a false alarm for one also removed the other. **Save your baselines again**, because some findings now have a new identity. If you add a problem that reads exactly like one already in the baseline, the report shows one new finding but may point to the other line.
- Fixed: a very long line could make a scan slow. Files with thousands of secrets take up to twice as long as in 0.4.1.
- `tools/install.sh` keeps each version in its own folder, and switches only after the new one works.
- Git can no longer download missing files while a project's history is read.
- Added automatic checks on GitHub, a record of the original author's permission, and a licence for personal use only.

## 0.4.1 (24 December 2026)

- **Fixed a leak:** reports could print a password that contained `$`, `(`, `{` or a space, or one written as a default, a Spark option, SQL, XML or a command-line option. Most of these are now hidden, along with bearer tokens, signed links and whole private keys. See 0.4.2 for the rest.
- Fixed: `train`, the blank `trace` file and the message for a check that failed didn't hide secrets at all.
- A password quoted without its name is hidden too, when its name is on the same line.
- The README now says that the full review sends your files to Anthropic. It used to say nothing was sent anywhere.
- Added `check`, which runs the style check and all the tests at once, and `tools/baseline.py`, which shows what changed in the findings for known projects.
- Added `tools/install.sh`, which installs a released version separately from the working copy.

## 0.4.0 (22 December 2026)

- Added a website that runs on your own computer: paste a public GitHub link, choose what to check, and read the problems with suggested fixes.
- The website shows the marks each category would lose from the scanner's findings, and how many rules weren't checked.
- The `data-hygiene` skill now does the full AI review by default, with a fresh reviewer, and works from any lab folder once linked into Claude Code.
- Fixed: empty cells at the end of a table row were reported as missing.
- New checks: data pulled into one machine's memory, row-by-row Python functions in Spark, containers with no memory limit, functions that do nothing, and people named in tables about where personal data is kept.
- Paragraphs that are almost the same are now reported, not only exact copies.
- The list of what wasn't checked now says what those rules are and how to get them checked.
- `scan` can check chosen categories only, with `--only`.

## 0.3.0 (22 December 2026)

- Added 12 dbt and 9 Airflow checks, plus checks on runbooks, post-mortems and client memos. dbt and Airflow rules are used only when a project has those tools.
- Added review questions for this lab, and one open question for each category: what did the other rules miss?
- Rebuilt `trace` around a brief's sections. It now also lists files the brief names that aren't in the project.
- SQL rules can read dbt's templates.
- Faster scans, with the same findings on four real projects.
- Needs one more package, `PyYAML`.

## 0.2.0 (22 December 2026)

- Added `checklist` and `grade`: 50 questions for the AI review, with every quote checked against the project's files.
- Added `trace`, to check a project against its brief, and `train`, to compare a real review with a saved grade.
- Fixed `REL-01`: when the table has a primary key, a second load stops with an error and adds no rows.
- Removed the general causes of false alarms found in four blind reviews.

## 0.1.0 (22 December 2026)

- Added the scanner: 72 rules for SQL, Python, shell, notebooks, configuration, documents and Git history.
- Added reports for the terminal, Markdown and JSON, ranked by risk.
- Added a settings file, exceptions that need a reason, and baselines.
