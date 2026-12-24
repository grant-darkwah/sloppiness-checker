# Changelog

## 0.4.1 (24 December 2026)

- **Fixed a leak:** reports could print a password that contained `$`, `(`, `{` or a space, or one written as a default, a Spark option, SQL, XML or a command-line option. Anything given to a password-like name is now hidden, along with bearer tokens, account keys, signed links and whole private keys.
- Fixed: `train`, `trace` and the message for a check that failed didn't hide secrets at all.
- A password quoted without its name is hidden too, by looking at the line it came from.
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
