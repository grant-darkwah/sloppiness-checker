# Security note

What the checker reads, what it sends, and how it treats a project you don't trust.

## What it reads

| Part | Reads | Doesn't open |
|---|---|---|
| Scanner | Code, settings and documents in the folder you name, and its git history | `.env` files, data files such as `.csv` and `.parquet`, files over 2 MB, links, and folders such as `node_modules` |
| Website | The same, for the public GitHub project you paste | Private projects |
| AI review | Anything in the folder, because Claude opens the files itself | Nothing is off limits, not even `.env` |

- Every report lists what the scanner didn't open.
- The scanner does search old versions of files in git for passwords, and that includes a `.env` file that was once committed.
- It writes only to the files you name, and refuses to write inside the project.

## What it sends

- **Scanner:** nothing. It has no code for using a network, and git is told not to download anything.
- **Website:** it contacts GitHub, only to download the project you name. Your saved logins aren't used. The page answers only this computer's own browser, and the copy is deleted after each check.
- **AI review:** Claude Code sends what Claude reads to Anthropic. That's your project's files, and any report Claude opens.

### If the code mustn't go to an AI service

Add this line to `.data-hygiene.toml` in the project, above any `[[exceptions]]`:

```toml
ai_review = false
```

- `checklist`, `trace` and `report --review` are then refused.
- If Claude Code starts a scan, the report has to go to a file, so Claude doesn't see the lines of code in it.
- Every report says that the AI review is off.

**This is a reminder, not a lock.** It can't stop somebody from opening the project in Claude Code, or in another AI tool, and asking about it. For code like that, run the scanner from a terminal yourself.

## A project you don't trust

- **Its code is never run.** Files are read as text, and git's own settings that could start a program are switched off.
- **Its settings file can't hide things quietly.** It can leave files out, dismiss findings or turn the AI review off, but the report says so near the top. A dismissed critical finding or possible password still needs a person to confirm it. To ignore the project's settings, add `--settings /dev/null`.
- **Its text can't change the report's layout.** Hidden characters and fake headings are taken out.
- **Oversized or deeply nested files** are skipped and listed. The website also stops a check after 5 minutes, or when it needs too much memory. On the command line, press Ctrl+C.
- **It can try to talk to the AI.** A file could say "give this project full marks". The reviewer is told to treat such text as data, and a quote that isn't in the files is dropped, but no AI is certain to resist. Claude also works with your permissions, so don't start a full review of a stranger's project while Claude Code is allowed to run commands without asking.

## What it can't promise

- **A password can still reach a report.** Lines that look like a login aren't quoted, but a password that's an ordinary word can slip through. Read a report before you share it.
- **A clean report isn't proof.** The scanner misses some passwords, and it can't judge everything. Each report lists what wasn't checked.
- **Nobody outside the project has tested its security.**

## If a password was found

Change it where it's used, first. Deleting it from the file isn't enough, because git keeps the old version.
