# Data hygiene checker

Checks data engineering projects for sloppiness and production risks, and lists what it finds with the most serious first. It only reads the project: it never edits files or runs the project's code.

## What leaves your computer

- **The scanner:** nothing. It runs on this computer and has no network access of its own.
- **The website:** it contacts GitHub, only to download the project you name. It runs the scanner, not the AI review.
- **Any check in Claude Code, quick or full:** Claude reads your project's files, so their contents go to Anthropic. It's told not to search the web while it checks a project. If you aren't allowed to share the code, use the scanner alone, and put `ai_review = false` in the project's `.data-hygiene.toml`.

`docs/security.md` has the details, and how the checker treats a project you don't trust.

Reports are built to keep passwords out, in two ways:

- A line that names a password, or looks like a login, isn't quoted. You get its file and line number instead.
- Anything that looks like a generated key is hidden wherever it appears.

**This isn't a guarantee.** A password that's an ordinary word can still slip through when nothing near it says it's a password, such as `airflow / sunshine` in a table or `connect_db etl sunshine` in a script. Read a report before you share it, and use generated passwords.

## Set up

You need Python 3.11 or later (built and tested on 3.14) and Git, on Linux, macOS or WSL. You also need access to this private repository, and an SSH key saved in your GitHub account.

1. Get the checker, and go into its folder:

   ```bash
   git clone git@github.com:grant-darkwah/sloppiness-checker.git
   cd sloppiness-checker
   ```

2. Install the two packages it needs, in a folder of their own:

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

3. Check that it works. This prints its version:

   ```bash
   .venv/bin/python skills/data-hygiene/scripts/hygiene.py --version
   ```

On Ubuntu or Debian, step 2 may ask you to install `python3-venv` first. If something is missing later, the checker stops and shows these steps again.

## Use the website

```bash
.venv/bin/python website/server.py
```

Your browser opens http://localhost:8765. Paste a public GitHub link, choose what to check, and read the problems with their suggested fixes. Press Ctrl+C in the terminal to stop it.

- It works only on this computer.
- It can't read private projects. Check those from the command line, as below.
- It checks what's on GitHub, so push your latest work first.
- The downloaded copy is deleted after each check. Results are forgotten when you stop the website, so download any report you want to keep.
- It runs the scanner only. The AI review happens in Claude Code.

## Check a project from the command line

From this folder:

```bash
.venv/bin/python skills/data-hygiene/scripts/hygiene.py scan "../my-project" --supplied resources/
```

Use `--supplied` for anything the lab gave you, so it isn't judged as your work. `skills/data-hygiene/SKILL.md` lists the other options.

On a laptop, a project with 100 files takes about 5 seconds and one with 400 about 15. A busy or hot laptop can take three times as long, and so can a long git history or very large SQL files.

## Stop a change with serious problems

Add `--fail-on critical`, or `--fail-on high` to include high ones. This pushes your project only when nothing critical was found:

```bash
.venv/bin/python skills/data-hygiene/scripts/hygiene.py scan "../my-project" --fail-on critical && git -C "../my-project" push
```

| Exit code | Means |
|---|---|
| 0 | It ran, and nothing was serious enough to fail. Without `--fail-on`, it's 0 whatever it found |
| 1 | It ran, and `--fail-on` fails the project. The last line says why |
| 2 | It couldn't run. The message says what to fix |

- **It also fails when something serious could be hidden:** a dismissed finding that no person has confirmed, a file it couldn't read, a check that broke, a git history it couldn't read, or no files at all. If a file can't be read and doesn't matter, name it under `exclude` in the settings.
- **It doesn't fail** for findings on trial, for older ones hidden by a `--baseline`, or for excluded and supplied files. The report counts all of these near the top.
- **It doesn't fail when only part of the history was searched,** and the report says so. That happens with a copy that has only the newest commits, a very long history, or a folder inside a repository.
- **The project's own settings can dismiss a finding, and even say that a person confirmed it.** To check somebody else's change, give your own settings file with `--settings`.

A GitHub workflow can use it in the same way. It first has to download this private repository, which needs a key of its own, and `actions/checkout` needs `fetch-depth: 0` to get the whole history.

## Get the full review in Claude Code

First install the skill, from this folder. Use a released version, as listed in `CHANGELOG.md`:

```bash
tools/install.sh v1.0.0
```

It puts each version in its own folder in `~/.local/share/data-hygiene-versions`, with its own packages, and links Claude Code to it once it works. Changes made here don't reach the installed skill until you run it again. To go back, run it with the older version.

Then open your lab folder in Claude Code and type `/data-hygiene`, or ask "is this ready to submit?". Type `/data-hygiene quick` for a short answer in about five minutes: the scan, and a look at your main numbers and claims.

The full review runs the scanner, then has a fresh AI reviewer read the whole project and quote what it finds. Quotes that aren't in your files are dropped. You get the problems in risk order and a fix for each. Nothing is changed unless you agree. This works on private projects too, because it reads the folder on your computer.

A full review takes about 10 to 20 minutes. Results are saved in `~/data-hygiene-reviews/`. `docs/ai-review-tests.md` says how the review was tested, how much two reviews of one project can differ, and when Claude does just as well without the tool.

**Lab marks are optional and experimental.** Ask "how many marks would I lose?" and the report adds an estimate. When the real review comes back, ask Claude to compare the two.

To check your project against the lab brief, ask "did I do everything the brief asks for?" and give the brief as a `.md`, `.txt` or `.docx` file.

## What a report tells you it left out

A project's own settings can leave files out or dismiss findings, so every report says so near the top, and gives the details below:

- **Files:** excluded, supplied by the lab, ignored by git, missing or not readable, each with the reason. A setting that would cover the whole project is refused.
- **Parts it couldn't check:** pieces of SQL it can't read, and the kinds of file whose git history isn't searched for old passwords.
- **Dismissed findings:** the rule, file, line and reason, and whether the settings file or the AI review dismissed it.
- **Dismissed critical findings and possible passwords:** these stay under "Needs a person to confirm" until somebody checks that one finding and adds their name. If the password or its line changes later, it needs confirming again. About 1 change in 256 goes unnoticed, because a longer id would help somebody guess the password.
- **Findings hidden by a baseline:** how many, and how many of them are critical.
- **New checks on trial:** what they found is listed in a section of its own, and isn't in any count. See below.

`skills/data-hygiene/SKILL.md` shows the settings.

## What it covers

- `docs/rules.md` lists 211 rules. The scanner checks 131 of them, and the AI review answers 85 questions; a few rules get both. Every report counts the rules it didn't check, so silence isn't a pass.
- The rules for dbt, Airflow, Power BI and GitHub Actions are used only when a project has those tools. A Power BI model can be read only when it's saved as a Power BI project (`.pbip`), not as a `.pbix` file.
- **New scanner checks start on trial.** Their findings are shown but never counted, and they can't change the marks or a baseline. One counts once the AI review confirms it. A check leaves the trial when its false alarms have been measured and are at most 1 in 5. `docs/trials.md` has the results.
- Findings are likely problems, not verdicts. Look at the code before you change anything.
- `docs/scoring.md` has the scoring formula and the accuracy results.

## Run the tests

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
./check
```

`check` runs the style check and every test file at the same time, in about a minute.

## Make a change

1. Work on a branch, and add a test that fails before the change and passes after it.
2. Run `./check`, then `tools/baseline.py` if you have the reviewed projects. It shows what changed in their findings.
3. Open a pull request. GitHub runs `check` on Python 3.11 and 3.14, and looks for known security problems in the packages the tool uses.
4. Have a fresh AI reviewer read the change, one that didn't help to write it.

**Open gap:** no person reviews changes yet. An AI review isn't a replacement for one.

`docs/original-tool-review.md` explains what was kept from the tool that inspired this one, `kephas-here/zero-slopiness`.

## Licence

For the owner's personal use only. `PERMISSION.md` says what the original author agreed to. Keep this repository private, and ask the author again before sharing the tool or using it at work.
