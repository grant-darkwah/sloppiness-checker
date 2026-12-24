# Data hygiene checker

Checks data engineering projects for sloppiness and production risks, and lists what it finds with the most serious first. It only reads the project: it never edits files or runs the project's code. Nothing about your project is sent anywhere. The website contacts GitHub, only to download the project you name.

## Set up

You need Python 3.11 or later (built and tested on 3.14) and Git.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Use the website

```bash
.venv/bin/python website/server.py
```

Your browser opens http://localhost:8765. Paste a public GitHub link, choose what to check, and read the problems with their suggested fixes. Press Ctrl+C in the terminal to stop it.

- It works only on this computer, and only on Linux, macOS or WSL.
- It can't read private projects. Check those from the command line, as below.
- It checks what's on GitHub, so push your latest work first.
- The downloaded copy is deleted after each check. Results are forgotten when you stop the website, so download any report you want to keep.
- It runs the scanner only. `grade` and the AI review still happen in Claude.

## Check a project from the command line

From this folder:

```bash
.venv/bin/python skills/data-hygiene/scripts/hygiene.py scan "../my-project" --supplied resources/
```

Use `--supplied` for anything the lab gave you, so it isn't judged as your work. `skills/data-hygiene/SKILL.md` lists the other options.

## Get the full review in Claude Code

Open your lab folder in Claude Code and type `/data-hygiene`, or ask "is this ready to submit?". Type `/data-hygiene quick` for the scan alone.

The full review runs the scanner, then has a fresh AI reviewer read the whole project and quote what it finds. Quotes that aren't in your files are dropped. You get the likely marks, the problems in risk order and a fix for each. Nothing is changed unless you agree. This works on private projects too, because it reads the folder on your computer.

Results are saved in `~/data-hygiene-reviews/`. When the real review comes back, ask Claude to compare the two.

To install the skill on a new computer, run this from here:

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/data-hygiene" ~/.claude/skills/data-hygiene
```

It's a link, so changes made here take effect straight away. Don't move or delete this folder, or the skill stops working.

`trace` checks your project against the lab brief.

## What it covers

- `docs/rules.md` lists 168 rules. The scanner checks 101 of them, and the AI review answers 72 questions; a few rules get both. The dbt and Airflow ones are used only when a project has those tools. Every report counts the rules it didn't check, so silence isn't a pass.
- Findings are likely problems, not verdicts. Look at the code before you change anything.
- `docs/scoring.md` has the scoring formula and the accuracy results.

## Run the tests

You also need `requirements-dev.txt` for the style check.

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check skills website tools tests
```

`docs/original-tool-review.md` explains what was kept from the tool that inspired this one, `kephas-here/zero-slopiness`.
