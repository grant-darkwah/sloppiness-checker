# What happens to each part of the original tool

Status: draft for approval (Stage 0).

Source: [kephas-here/zero-slopiness](https://github.com/kephas-here/zero-slopiness) at commit `305f1f2`. It has no licence file. Its author gave permission for personal use only: see `PERMISSION.md`.

- **Keep:** the same idea, unchanged.
- **Adapt:** the same idea, rewritten for Python, SQL and data work.
- **Drop:** Java-only, already covered, or not wanted.

## Rules (34: keep 13, adapt 19, drop 2)

| Original | Topic | Decision | Now in |
|---|---|---|---|
| R1 | README matches the repo and evidence | Keep | DOC-09, DOC-10, STR-01 |
| R2 | Fix known weaknesses | Keep | STR-05 |
| R3 | No floating point for money | Adapt | COR-08 |
| R4 | One output channel, exit codes | Adapt | REL-19 |
| R5 | Validate every entry point | Adapt | REL-20 |
| R6 | Prove behaviour is unchanged | Keep | COR-18 |
| R7 | Wiring and settings in one place | Adapt | STR-08, STR-03 |
| R8 | No leftover type checks | Drop | Java class design |
| R9 | Test interactions and edges | Keep | COR-19 |
| R10 | Custom errors can't escape | Adapt | REL-13 |
| R11 | One build path | Adapt | REP-03 |
| R12 | No machine-specific files | Keep | REP-15 |
| R13 | Clean commit history | Keep | GIT-01 (not scored) |
| R14 | Java package names | Drop | Java only |
| R15 | Scope coverage tools honestly | Adapt | Quality assurance pack |
| R16 | Full-word names | Keep | READ-08 |
| R17 | One source for constants | Keep | STR-04 |
| R18 | Handle every failure path | Adapt | REL-18 |
| R19 | Clear error messages | Adapt | REL-19 |
| R20 | Independent, stable tests | Adapt | COR-20 |
| R21 | Docs, config and code agree | Keep | DOC-09 |
| R22 | Technical claims confirmed | Keep | COR-16 |
| R23 | Validate input, report the right error | Adapt | REL-20 |
| R24 | Catch errors narrowly | Adapt | REL-13 |
| R25 | One job per class | Adapt | STR-07 |
| R26 | Tests assert precisely | Adapt | COR-03 |
| R27 | No random ids inside records | Adapt | REL-01 |
| R28 | Protect personal data | Adapt | GOV-03 |
| R29 | Deliverables explicit and verifiable | Keep | STR-11, SLOP-05 |
| R30 | Consistent whitespace | Keep | READ-11 |
| R31 | Guard destructive steps | Adapt | REL-12 |
| R32 | State what a service exposes | Adapt | GOV-11 |
| R33 | Documents render correctly | Keep | READ-09, READ-10 |
| R34 | Complete ignore file, consistent pins | Adapt | GOV-02, REP-01 |

## Scanner patterns (45: keep 11, adapt 17, drop 17)

**Keep:** `todo-marker`, `hardcoded-secret`, `placeholder-text`, `personal-path`, `ai-tell-phrase`, `trailing-whitespace`, `python-multi-import`, `python-broad-except`, `truncated-table-row`, `python-silenced-log`, `python-open-no-encoding`

**Adapt:** `not-implemented`, `empty-catch`, `generic-exception`, `floating-point-money`, `wildcard-import`, `ignored-exception-comment`, `relative-file-path`, `debug-output`, `single-letter-name`, `random-identity`, `journal-comment`, `line-too-long`, `python-print`, `cli-arg-parse`, `system-exit`, `bare-assert-throws`, `noop-rethrow`

**Drop:**

- Java only: `unbraced-control`, `raw-thread`, `member-prefix`, `null-unsafe-cause-message`, `exception-as-control-flow`, `narrowing-conversion`, `windows-classpath`, `generic-package`, `type-check`, `large-repeated-test`, `global-stdout-in-test`, `noise-word-name`, `multi-variable-declaration`
- Already covered by a Python check: `console-output`, `broad-catch`
- Too noisy: `banner-comment`
- Not wanted: `ai-attribution` (see below)

## Built-in checks (21: keep 13, adapt 4, drop 4)

**Keep:** `big-file`, `commented-out-code`, `double-blank-line`, `emoji`, `no-readme`, `thin-readme`, `trailing-blank-lines`, `broken-build-commit`, `duplicate-commit`, `long-commit-subject`, `mislabelled-prefix`, `no-conventional-prefix`, `vague-commit`

**Adapt:**

- `docs-contradict-pom`: compare the README with Python, Docker and `.env.example` settings instead.
- `no-build-file`: look for a pinned Python dependency file instead.
- `env-file`: flag `.env` only when git tracks it. An ignored local `.env` is correct.
- `empty-file`: allow `.gitkeep` and `__init__.py`.

**Drop:** `two-build-paths`, `merge-commit`, `rename-fix-commit`, `ai-attribution-commit`

## Why the AI attribution checks are dropped

The original tells the AI to remove AI credit from commits, overriding its other instructions, and marks such credit as a high-severity problem. None of your six reviews deducted for it. This tool leaves commit credits to you and checks only that AI use is described honestly where the brief asks (DOC-12).

## Other parts

| Part | Decision |
|---|---|
| Skill layout, commands, training loop | Keep the design, new name and text |
| `Scan.java` | Replace with a Python scanner |
| Grader profile and scoring | Replace with [scoring.md](scoring.md) |
| Java coding standards | Drop |
| AI usage guide | Adapt into the review checklist |
| `fix` and `readme` commands | Drop: this tool reports and never edits |
| Landing page (`site/`) | Drop |
