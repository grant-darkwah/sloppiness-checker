"""Link each requirement in a lab brief to the evidence that it was met."""

import lzma
import re
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path

from .inputs import MISSHAPEN, InputError, part, read_json, read_text, unknown_parts
from .project import Project
from .quotes import quote_problem, said, source_of
from .redact import HIDDEN, names_a_secret, redact
from .secret_lines import TABLE_RULE, redact_brief
from .wording import json_text, one_line

PARTS = ("version", "how_to_answer", "named_files", "requirements")
STATUSES = ("met", "partly", "missing", "not_checked")
MADE_BY = "the 'trace' command"
DAMAGED_ZIP = (
    zipfile.BadZipFile, KeyError, RuntimeError, NotImplementedError, EOFError, zlib.error, lzma.LZMAError,
)  # fmt: skip
MAX_BRIEF_BYTES = 5_000_000
ASKS = re.compile(
    r"(?i)\b(?:must|should|need(?:s|ed)? to|required?|deliver(?:able|ables)?|submit|include|provide|create|build|write"
    r"|implement|design|document|explain|show|prove|test|load|produce|identify|calculate|compare|ensure|do not"
    r"|don't|never)\b"
)
# Words that ask for something even while the brief is only setting the scene.
FIRM = re.compile(r"(?i)\b(?:must|cannot|can't|never|do not|don't|has to|have to)\b")
ASKING_SECTION = re.compile(
    r"(?i)deliverable|requirement|constraint|rubric|criteria|task|objective|submission|what to (?:do|build|submit)"
    r"|change request|incident|drill|acceptance|your (?:work|job)|to do"
)
BACKGROUND_SECTION = re.compile(
    r"(?i)background|instruction|introduction|overview|problem statement|scenario|context|resource|provided|given"
    r"|about|welcome"
)
TITLE = re.compile(r"[A-Z][\w'&-]*(?: [\w'&-]+){0,4}")
RUBRIC_HEADER = re.compile(r"(?i)criteri(?:on|a)\s*[\t|]")
NAMED_FILE = re.compile(
    r"(?<![\w/.])(?:[\w-]+/)*[\w-]+\.(?:md|sql|py|sh|ya?ml|csv|ipynb|pdf|docx|pptx|xlsx|txt|html|pbix|pbip|json|toml|tf|png|jpe?g|svg|gif"
    r"|drawio|dbml|parquet)\b"
    r"|(?<![\w/.])[a-z][\w-]{2,}/(?=[\s).,;:]|$)"
)
SHOWN_PICTURE = re.compile(r"(?i)!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>")  # part of the brief itself, not work to hand in
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)]|\[[ x]\])\s+")
COMMON = {
    "about", "after", "also", "and", "any", "are", "been", "before", "each", "every", "file",
    "files", "from", "have", "into", "must", "need", "needs", "not", "only", "project", "should",
    "that", "the", "their", "then", "this", "through", "use", "used", "using", "when", "which",
    "will", "with", "within", "work", "your", "you", "create", "write", "include", "provide",
    "show", "explain", "document", "submit", "deliver",
}  # fmt: skip


@dataclass
class Requirement:
    number: int
    line: int
    text: str
    status: str = "not_checked"
    note: str = ""
    evidence: list[str] = field(default_factory=list)


def read_brief(path: Path) -> str:
    if path.is_file() and path.stat().st_size > MAX_BRIEF_BYTES:
        raise InputError(f"{path} is too large to be a brief")
    if path.suffix.lower() == ".docx" and path.is_file():
        text = "\n".join(word_lines(path))
    elif path.is_file() and path.suffix.lower() not in (".md", ".txt"):
        raise InputError("The brief has to be a .md, .txt or .docx file. Save a PDF as text first.")
    else:
        text = read_text(path)
    if not any(letter.isalnum() for letter in text):
        raise InputError(f"{path} has no text that can be read, so there's nothing to check against")
    return text


def word_lines(path: Path) -> Iterator[str]:
    """Each paragraph of a Word document, with a dash before the ones in a list."""
    try:
        with zipfile.ZipFile(path) as bundle:
            size = bundle.getinfo("word/document.xml").file_size
            markup = "" if size > MAX_BRIEF_BYTES * 4 else bundle.read("word/document.xml").decode("utf-8", "replace")
    except (*DAMAGED_ZIP, ValueError, OSError) as error:
        advice = "Open it in Word and save it again, without a password, or save it as text"
        raise InputError(f"{path} isn't a Word document that can be read. {advice}") from error
    if size > MAX_BRIEF_BYTES * 4:
        raise InputError(f"{path} is too large to be a brief")
    for piece in markup.split("</w:p>")[:-1]:
        if start := re.search(r"<w:p[ >]", piece):
            paragraph = piece[start.start() :]
            text = unescape(re.sub(r"<[^<>]+>", "", paragraph))
            yield f"- {text}" if re.search(r"<w:numPr\b", paragraph) else text


def section_kind(title: str) -> str:
    """Whether a section lists the work ("asks"), sets the scene ("background"), or neither ("")."""
    if ASKING_SECTION.search(title):
        return "asks"
    return "background" if BACKGROUND_SECTION.search(title) else ""


def sections(brief: str) -> Iterator[tuple[int, str, str]]:
    """Yield (line number, kind of section, text) for each line that isn't a heading."""
    kind, depth = "", 0
    for number, line in enumerate(brief.splitlines(), 1):
        heading = re.match(r"\s*(#+)\s+(.*)", line)
        text = BULLET.sub("", line).strip(" *|")
        if heading:
            found = section_kind(heading[2])
            # A plain sub-heading belongs to the section above it.
            if found or len(heading[1]) <= depth or not depth:
                kind, depth = found, len(heading[1])
            continue
        # Pasted briefs lose their heading marks, so a short line with a well-known title counts as one.
        if not BULLET.match(line) and TITLE.fullmatch(text) and section_kind(text):
            kind, depth = section_kind(text), 0
            continue
        if text:
            yield number, kind, text
        if text.endswith(":") and re.search(r"(?i)success|criteria|deliver|submit|hand in", text):
            kind = "asks"


def requirements_in(brief: str) -> list[Requirement]:
    """Lines that ask for something. Each has to be read by a person too, since briefs vary."""
    found: list[Requirement] = []
    bullets = {number for number, line in enumerate(brief.splitlines(), 1) if BULLET.match(line)}
    for number, kind, text in sections(brief):
        if text.endswith(":") and len(text.split()) < 12:
            continue  # it only introduces the lines below it
        if RUBRIC_HEADER.match(text):
            continue
        if kind == "asks":
            wanted = len(text.split()) > 1
        elif kind == "background":
            wanted = FIRM.search(text) is not None
        else:
            wanted = len(text.split()) > 2 and (ASKS.search(text) is not None or number in bullets)
        if wanted:
            found.append(Requirement(len(found) + 1, number, re.sub(r"\s*\t\s*", " | ", text)))
    return found


def named_files(brief: str) -> dict[str, int]:
    """Files and folders the brief names as work to hand in, with the line that names each."""
    found: dict[str, int] = {}
    for number, kind, text in sections(brief):
        if kind == "background":
            continue
        for match in NAMED_FILE.finditer(SHOWN_PICTURE.sub(" ", text)):
            found.setdefault(match[0].strip("`"), number)
    return found


def places_for(name: str, project: Project) -> list[str]:
    """Where the project has this file or folder. Capitals don't matter."""
    wanted = name.strip("/").lower()
    known = {*project.paths, *project.left_out.excluded_files}  # an excluded file isn't a missing one
    if name.endswith("/"):
        known = {parent.as_posix() for path in known for parent in Path(path).parents} - {"."}
    return [path for path in sorted(known) if path.lower() == wanted or path.lower().endswith("/" + wanted)]


def likely_files(requirement: Requirement, project: Project, limit: int = 4) -> list[str]:
    """Files that share the requirement's less common words. A place to start looking, not proof."""
    words = {word for word in re.findall(r"[a-z]{4,}", requirement.text.lower()) if word not in COMMON}
    scores = []
    for file in project.files:
        text, name = file.text.lower(), file.path.lower()
        score = sum((word in text) + 2 * (word in name) for word in words)
        if score > 1:
            scores.append((-score, file.path))
    return [path for _, path in sorted(scores)[:limit]]


def password_rows(brief: str) -> set[int]:
    """Rows of any table with a password column, since each could give one."""
    lines, rows, inside = brief.splitlines(), set(), False
    for number, line in enumerate(lines, 1):
        if "|" not in line and "\t" not in line:
            inside = False
        elif inside and not TABLE_RULE.fullmatch(line):
            rows.add(number)
        elif names_a_secret(line) and not inside:
            inside = True
    return rows


def blank_trace(brief: str, project: Project) -> str:
    rows = password_rows(brief)
    content = {
        "version": 1,
        "how_to_answer": [
            "Read the brief yourself first. Add any requirement missing here, and delete lines that ask for nothing.",
            "status: met, partly, missing or not_checked. Every status except not_checked needs a note.",
            "status: missing also covers work that's there but breaks the requirement, such as a password in a file.",
            "evidence: for met and partly, a list of {path, line, quote}. The tool checks each quote is in the file.",
            "A picture, a .csv or another file that isn't text: open it yourself, and leave line and quote empty.",
            "Say in the note what it shows, because the tool only checks that it's there.",
            "places_to_look only shares words with the requirement. It proves nothing.",
        ],
        "named_files": [
            {"name": redact(name), "brief_line": line, "in_project": places_for(name, project)}
            for name, line in named_files(brief).items()
        ],
        "requirements": [
            {
                "number": item.number, "brief_line": item.line,
                "text": HIDDEN if item.line in rows else redact_brief(item.text),
                "places_to_look": likely_files(item, project), "status": "not_checked", "note": "", "evidence": [],
            }
            for item in requirements_in(brief)
        ],
    }  # fmt: skip
    return json_text(content, indent=1)


def file_name(entry: object) -> str:
    """The name in one entry of named_files. Some people write only the name."""
    name = entry.get("name") if isinstance(entry, dict) else entry
    return name if isinstance(name, str) else ""


def files_not_found(path: Path, project: Project) -> list[str]:
    """Files the brief names that still aren't in the project, looked up again rather than trusted."""
    names = map(file_name, part(path, read_json(path, MADE_BY), "named_files", list))
    return [redact(name) for name in names if name and not places_for(name, project)]


def there_but_not_text(project: Project, path: str) -> bool:
    """Whether this is a file with something in it that no quote can be checked against, such as a picture."""
    if path not in project.paths or source_of(project, path) or not project.is_inside(path):
        return False
    file = project.root / path
    return file.is_file() and file.stat().st_size > 0


def load_trace(path: Path, project: Project) -> tuple[list[Requirement], list[str]]:
    """Read a filled-in trace. A claim whose evidence doesn't hold up goes back to 'not checked'."""
    content = read_json(path, MADE_BY, version=1)
    if "requirements" not in content:
        raise InputError(f"{path} isn't a file made by {MADE_BY}: it has no 'requirements'")
    items, rejected = [], [said(project, problem) for problem in unknown_parts(content, PARTS)]
    for number, entry in enumerate(part(path, content, "named_files", list), 1):
        if not file_name(entry):
            rejected.append(f"named file {number} {MISSHAPEN}, so nobody looked for it")
    for number, entry in enumerate(part(path, content, "requirements", list), 1):
        if not isinstance(entry, dict):
            rejected.append(f"requirement {number} {MISSHAPEN}")
            continue
        item = Requirement(number, entry.get("brief_line") or 0, redact_brief(str(entry.get("text", ""))))
        item.note = one_line(redact(str(entry.get("note") or ""), project.secret_values))
        proofs = entry.get("evidence") or []
        for proof in proofs if isinstance(proofs, list) else [proofs]:
            if not isinstance(proof, dict):
                rejected.append(f"requirement {number}: its evidence {MISSHAPEN}")
                continue
            place, line = str(proof.get("path", "")), proof.get("line")
            line = line if isinstance(line, int) else 0
            quote = str(proof.get("quote") or "")
            if not quote.strip() and there_but_not_text(project, place):
                item.evidence.append(f"{place} (it's there, but the tool didn't look inside)")
            elif problem := quote_problem(project, place, line, quote):
                rejected.append(f"requirement {number}: {problem}")
            else:
                item.evidence.append(f"{place}:{line}")
        status = entry.get("status")
        if status not in STATUSES:
            rejected.append(f"requirement {number}: '{said(project, status)}' isn't a valid status")
        elif status != "not_checked" and not item.note:
            rejected.append(f"requirement {number}: '{status}' has no note")
        elif status in ("met", "partly") and not item.evidence:
            rejected.append(f"requirement {number}: '{status}' has no evidence that holds up")
        else:
            item.status = status
        items.append(item)
    return items, rejected
