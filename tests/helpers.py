"""Build small throwaway projects and scan them."""

import io
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/data-hygiene/scripts"))

from data_hygiene.cli import main  # noqa: E402 - needs the path above
from data_hygiene.scanner import scan  # noqa: E402

GIT_SETTINGS = {
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
}  # fmt: skip


def run(*arguments):
    """Run a command, and return its exit code, its output and its errors."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(item) for item in arguments])
    return code, out.getvalue(), err.getvalue()


def git(folder, *arguments):
    subprocess.run(["git", *arguments], cwd=folder, env={**os.environ, **GIT_SETTINGS}, check=True, capture_output=True)


def write(folder, files):
    for name, text in files.items():
        path = Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def commit(folder, message="feat: add the files"):
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-q", "--allow-empty", "-m", message)


@contextmanager
def project(files, commits=()):
    """Yield a folder with these files. With commits, it is also a git repository."""
    with tempfile.TemporaryDirectory() as folder:
        write(folder, files)
        if commits:
            git(folder, "init", "-q")
            for message in commits:
                commit(folder, message)
        yield Path(folder)


def broken_rules(files, commits=()):
    """Every rule this project breaks, including the ones on trial."""
    with project(files, commits) as folder:
        result = scan(folder)
    return {finding.rule_id for finding in [*result.findings, *result.trial]}
