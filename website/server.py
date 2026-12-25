#!/usr/bin/env python3
"""Start the checker's website on this computer: python website/server.py"""

import argparse
import json
import signal
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/data-hygiene/scripts"))

from data_hygiene import needs  # noqa: E402 - needs the path above

needs.stop_if_missing()

from data_hygiene.checks import covered_rules  # noqa: E402 - needs the path above
from data_hygiene.model import CATEGORIES, rules  # noqa: E402
from data_hygiene.settings import SettingsError, named_places  # noqa: E402
from jobs import BadRequest, Job, Runner, read_link  # noqa: E402

PAGES = {
    "/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript"),
}  # fmt: skip
MAX_REQUEST_BYTES = 20_000
MAX_SUPPLIED = 50
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def available_checks() -> list[dict]:
    """What the scanner can check today, so new rules appear on the page by themselves."""
    covered = covered_rules()
    return [
        {
            "key": key,
            "name": name,
            "rules": [
                {"id": rule.id, "title": rule.title, "risk": rule.risk, "tool": rule.pack}
                for rule in rules().values()
                if rule.category == name and rule.id in covered
            ],
        }
        for key, name in CATEGORIES.items()
    ]


def read_request(content: object) -> Job:
    """Turn what the page sent into a job, or say what's wrong with it."""
    if not isinstance(content, dict):
        raise BadRequest("The request isn't in the expected form.")
    link, chosen, supplied = content.get("link"), content.get("categories"), content.get("supplied", [])
    if not isinstance(link, str) or not link.strip():
        raise BadRequest("Paste the link to a GitHub project.")
    owner, repo, branch = read_link(link)
    if not isinstance(chosen, list) or not chosen:
        raise BadRequest("Choose at least one thing to check.")
    if not all(isinstance(key, str) and key in CATEGORIES for key in chosen):
        raise BadRequest("One of the chosen checks doesn't exist.")
    if not isinstance(supplied, list) or not all(isinstance(path, str) for path in supplied):
        raise BadRequest("The list of supplied files isn't in the expected form.")
    if len(supplied) > MAX_SUPPLIED or any(len(path) > 300 for path in supplied):
        raise BadRequest("The list of supplied files is too long.")
    try:
        paths = named_places([path for path in supplied if path.strip()], "supplied")
    except SettingsError as error:
        raise BadRequest(f"Name the supplied files one by one: {error}") from error
    if not isinstance(lab_marks := content.get("lab_marks", False), bool):
        raise BadRequest("The choice about lab marks isn't in the expected form.")
    return Job(owner, repo, branch, chosen, list(paths), lab_marks)


class Handler(BaseHTTPRequestHandler):
    """Answers this computer's own browser, and nobody else."""

    server_version = "hygiene"
    sys_version = ""
    timeout = 20

    def do_GET(self) -> None:
        if not self._is_own_page():
            return
        path = urlsplit(self.path).path
        if path in PAGES:
            name, kind = PAGES[path]
            self._send(200, (Path(__file__).with_name("pages") / name).read_bytes(), f"{kind}; charset=utf-8")
        elif path == "/api/checks":
            self._send_json(200, available_checks())
        elif job := self._job(path, ""):
            self._send_json(200, job.for_page())
        elif (job := self._job(path, "/report")) and job.result.get("markdown"):
            name = f'attachment; filename="{job.repo}-report.md"'
            self._send(200, job.result["markdown"].encode(), "text/markdown; charset=utf-8", name)
        else:
            self._send_json(404, {"error": "This check is no longer kept. Run it again."})

    def do_POST(self) -> None:
        if not self._is_own_page():
            return
        # Another website can't send this header here, so it can't start or cancel a check.
        if self.headers.get("X-Hygiene") != "1":
            self._send_json(403, {"error": "This request didn't come from the checker's own page."})
            return
        path = urlsplit(self.path).path
        if job := self._job(path, "/cancel"):
            job.cancel.set()
            self._send_json(200, {"id": job.id})
        elif path == "/api/jobs":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_REQUEST_BYTES:
                    raise BadRequest("The request is empty or too long.")
                job = self.server.runner.add(read_request(json.loads(self.rfile.read(length))))
                self._send_json(202, {"id": job.id})
            except BadRequest as error:
                self._send_json(400, {"error": str(error)})
            except ValueError:
                self._send_json(400, {"error": "The request isn't in the expected form."})
        else:
            self._send_json(404, {"error": "There's nothing here."})

    def _job(self, path: str, ending: str) -> Job | None:
        parts = path.removesuffix(ending).split("/") if path.endswith(ending) else []
        return self.server.runner.jobs.get(parts[3]) if len(parts) == 4 and parts[:3] == ["", "api", "jobs"] else None

    def _is_own_page(self) -> bool:
        """Refuse other names for this computer, which is how a hostile website could reach it."""
        port = self.server.server_address[1]
        own = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in own and (origin is None or origin in {f"http://{name}" for name in own}):
            return True
        self._send_json(403, {"error": "Open the page at the address shown in the checker's window."})
        return False

    def _send_json(self, status: int, content: object) -> None:
        self._send(status, json.dumps(content).encode(), "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, kind: str, disposition: str = "") -> None:
        self.send_response(status)
        for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(body))}.items():
            self.send_header(name, value)
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        """Keep the window quiet. Problems are printed where they happen."""


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.runner = Runner()
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="don't open the page by itself")
    options = parser.parse_args()
    try:
        server = make_server(options.port)
    except OSError as error:
        print(f"The website can't use port {options.port} ({error.strerror}). Try --port 8766.", file=sys.stderr)
        return 2
    address = f"http://localhost:{server.server_address[1]}"
    print(f"The checker is ready at {address}\nPress Ctrl+C to stop it.", flush=True)
    # Also when the terminal is closed, so the downloaded copy is always deleted.
    for ending in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, ending):
            signal.signal(getattr(signal, ending), signal.default_int_handler)
    if not options.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping, and deleting any downloaded copy.")
    finally:
        server.runner.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
