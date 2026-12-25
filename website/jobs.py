"""Download a public GitHub project, check it in the background, then delete the copy."""

import contextlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

WORKER = Path(__file__).with_name("worker.py")
LINK = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<repo>[\w.-]{1,100}?)"
    r"(?:\.git)?(?:/tree/(?P<branch>[\w.-]{1,200}))?/?(?:[?#].*)?",
    re.ASCII,
)
DOWNLOAD_SECONDS = 180
CHECK_SECONDS = 300
MAX_DOWNLOAD_BYTES = 500 * 1024**2
MAX_WAITING = 5
MAX_KEPT = 20
POLL_SECONDS = 0.3
FINISHED = ("done", "failed", "cancelled")


class BadRequest(ValueError):
    """The request can't be used, with a message the person can act on."""


class Stopped(Exception):
    """The check ended early. An empty message means the person cancelled it."""


@dataclass
class Job:
    """One check of one project."""

    owner: str
    repo: str
    branch: str
    categories: list[str]
    supplied: list[str]
    lab_marks: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    state: str = "waiting"
    done: int = 0
    total: int = 0
    megabytes: int = 0
    error: str = ""
    result: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}"

    def for_page(self) -> dict:
        shown = {key: value for key, value in self.result.items() if key != "markdown"}
        return {
            "id": self.id, "name": f"{self.owner}/{self.repo}", "url": self.url, "branch": self.branch,
            "state": self.state, "done": self.done, "total": self.total, "megabytes": self.megabytes,
            "error": self.error, "result": shown,
        }  # fmt: skip


def read_link(text: str) -> tuple[str, str, str]:
    """Split a GitHub link into owner, project and branch. Nothing else is ever downloaded."""
    match = LINK.fullmatch(text.strip())
    if not match or match["repo"] in (".", ".."):
        if "/tree/" in text or "/blob/" in text:
            raise BadRequest("That link goes to one file or folder. Use the link to the project's main page.")
        raise BadRequest("That isn't a GitHub project link. It should look like https://github.com/owner/project")
    branch = match["branch"] or ""
    if branch.startswith((".", "-")) or ".." in branch:
        raise BadRequest("That branch name can't be used.")
    return match["owner"], match["repo"], branch


def clean_environment(home: Path) -> dict[str, str]:
    """Keep the person's own git settings and passwords out of it, so only public projects can be read.

    Git also takes logins from ~/.netrc, so it's told that home is another folder.
    """
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SSH_", "GITHUB_", "GH_"))}
    return {
        **kept, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ASKPASS": "", "LC_ALL": "C.UTF-8", "HOME": str(home),
    }  # fmt: skip


def folder_size(folder: Path) -> int:
    total = 0
    for place, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.lstat(os.path.join(place, name)).st_size
            except OSError:  # git moves its files about while it works
                continue
    return total


def end(process: subprocess.Popen) -> None:
    """Stop a program and anything it started."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


class Runner:
    """Runs one check at a time, so the computer stays usable."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.waiting: queue.Queue[Job | None] = queue.Queue()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def add(self, job: Job) -> Job:
        with self.lock:
            unfinished = [other for other in self.jobs.values() if other.state not in FINISHED]
            if len(unfinished) >= MAX_WAITING:
                raise BadRequest("Several checks are already waiting. Try again when one has finished.")
            finished = [other for other in self.jobs.values() if other.state in FINISHED]
            for old in finished[: max(0, len(self.jobs) + 1 - MAX_KEPT)]:
                del self.jobs[old.id]
            self.jobs[job.id] = job
        self.waiting.put(job)
        return job

    def close(self) -> None:
        """Stop everything and wait for the temporary copy to be deleted."""
        for job in list(self.jobs.values()):
            job.cancel.set()
        self.waiting.put(None)
        self.thread.join(timeout=15)

    def _work(self) -> None:
        while (job := self.waiting.get()) is not None:
            folder = Path(tempfile.mkdtemp(prefix="hygiene-"))
            try:
                self._check(job, folder)
                job.state = "done"
            except Stopped as stopped:
                job.error = str(stopped)
                job.state = "failed" if job.error else "cancelled"
            except Exception as error:  # noqa: BLE001 - one bad project mustn't stop the next
                print(f"check failed: {type(error).__name__}: {error}", file=sys.stderr)
                job.error, job.state = (
                    "Something went wrong in the checker itself. Its window has the details.",
                    "failed",
                )
            finally:
                shutil.rmtree(folder, ignore_errors=True)

    def _check(self, job: Job, folder: Path) -> None:
        if job.cancel.is_set():
            raise Stopped
        job.state = "downloading"
        copy = folder / job.repo
        self._download(job, copy, folder / "git.log")
        job.state = "checking"
        output, progress = folder / "result.json", folder / "progress"
        command = [sys.executable, str(WORKER), str(copy), "--output", str(output), "--progress", str(progress)]
        command += [f"--only={name}" for name in job.categories] + [f"--supplied={path}" for path in job.supplied]
        command += ["--lab-marks"] if job.lab_marks else []

        def watch() -> None:
            if progress.exists() and len(numbers := progress.read_text(encoding="utf-8").split()) == 2:
                job.done, job.total = int(numbers[0]), int(numbers[1])

        too_slow = "The checks took more than 5 minutes, so they were stopped. Try fewer categories."
        code = self._run(job, command, folder / "worker.log", CHECK_SECONDS, too_slow, watch)
        if code != 0 or not output.exists():
            print((folder / "worker.log").read_text(encoding="utf-8", errors="replace")[-2000:], file=sys.stderr)
            raise Stopped("The checker stopped unexpectedly on this project. Its window has the details.")
        job.result = json.loads(output.read_text(encoding="utf-8"))
        if job.result.get("error"):
            raise Stopped(job.result["error"])

    def _download(self, job: Job, copy: Path, log: Path) -> None:
        # Hooks, saved logins and every way of connecting except https are switched off.
        settings = (
            "core.hooksPath=/dev/null",
            "credential.helper=",
            "protocol.allow=never",
            "protocol.https.allow=always",
        )
        command = ["git", *(part for setting in settings for part in ("-c", setting)), "clone", "--quiet", "--no-tags",
                   "--single-branch", "--no-recurse-submodules", "--template="]  # fmt: skip
        command += [f"--branch={job.branch}"] if job.branch else []
        command += ["--", f"{job.url}.git", str(copy)]

        def watch() -> None:
            size = folder_size(copy)
            job.megabytes = size // 1024**2
            if size > MAX_DOWNLOAD_BYTES:
                raise Stopped("This project is larger than 500 MB, which is more than the website downloads.")

        too_slow = "The download took more than 3 minutes, so it was stopped."
        if self._run(job, command, log, DOWNLOAD_SECONDS, too_slow, watch) == 0:
            return
        said = log.read_text(encoding="utf-8", errors="replace")
        if "Remote branch" in said:
            raise Stopped(f"This project has no branch called '{job.branch}'.")
        if "could not read Username" in said or "not found" in said or "Authentication failed" in said:
            raise Stopped(
                "GitHub can't find this project. Check the link. If the project is private, this page can't read it."
            )
        if "Could not resolve host" in said or "Failed to connect" in said:
            raise Stopped("GitHub can't be reached. Check your internet connection and try again.")
        print(said[-2000:], file=sys.stderr)
        raise Stopped("The download failed. The checker's window has the details.")

    def _run(self, job: Job, command: list[str], log: Path, seconds: int, too_slow: str, watch) -> int:
        """Run a program until it ends, the person cancels, or it takes too long."""
        started = time.monotonic()
        with log.open("wb") as out:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=clean_environment(log.parent),
                cwd=log.parent,
                start_new_session=True,
            )  # fmt: skip
            try:
                while process.poll() is None:
                    if job.cancel.wait(POLL_SECONDS):
                        raise Stopped
                    if time.monotonic() - started > seconds:
                        raise Stopped(too_slow)
                    watch()
                return process.returncode
            finally:
                if process.poll() is None:
                    end(process)
