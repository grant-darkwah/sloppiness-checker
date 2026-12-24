"""Read a Power BI model saved as text, in either of Microsoft's formats (.tmdl or .bim). Nothing in it is run."""

import json
import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass, field

from .project import Project, SourceFile

KINDS = {
    "annotation", "calculationGroup", "calculationItem", "column", "culture", "database", "dataSource", "expression",
    "extendedProperty", "function", "hierarchy", "level", "measure", "model", "partition", "perspective",
    "relationship", "role", "table", "tablePermission", "variation",
}  # fmt: skip
HEADER = re.compile(r"(?P<kind>\w+)\s+(?P<name>'(?:[^']|'')*'|[^\s=:]+)\s*(?:=\s*(?P<value>.*))?$")
SETTING = re.compile(r"(?P<name>\w+)\s*(?:(?P<mark>[:=])\s*(?P<value>.*))?$")
FENCE = "```"
DEEPEST = 50  # a real model has about five levels
# Folders beside the model that hold translations or somebody's scratch work.
NOT_THE_MODEL = re.compile(r"/(?:cultures|perspectives|TMDLScripts|DAXQueries)/")
IN_BIM = {f"{kind}s": kind for kind in KINDS} | {"hierarchies": "hierarchy"}


@dataclass
class Part:
    """One thing in a model, such as a table, a column or a measure."""

    kind: str
    name: str
    line: int = 0
    value: str = ""  # a measure's formula, or whatever else follows the equals sign
    value_line: int = 0
    description: str = ""
    settings: dict[str, str] = field(default_factory=dict)
    parts: list["Part"] = field(default_factory=list)

    def all(self, *kinds: str) -> Iterator["Part"]:
        for part in self.parts:
            if part.kind in kinds:
                yield part
            yield from part.all(*kinds)

    @property
    def is_hidden(self) -> bool:
        return self.settings.get("isHidden") == "true"


@dataclass
class Model:
    """One Power BI model, whose parts can be spread over many files."""

    root: str
    files: list[tuple[SourceFile, Part]] = field(default_factory=list)

    def all(self, *kinds: str) -> Iterator[tuple[SourceFile, Part]]:
        for file, top in self.files:
            for part in top.all(*kinds):
                yield file, part


def read_tmdl(text: str) -> Part:
    """Turn indented TMDL into parts. Anything it doesn't know is skipped, never guessed."""
    top = Part("file", "")
    lines = text.split("\n")
    widths = [len(line) - len(line.lstrip(" ")) for line in lines if line.startswith(" ") and line.strip()]
    unit = min(widths, default=4)
    above: list[tuple[int, Part]] = [(-1, top)]
    notes: list[str] = []
    number = 0
    while number < len(lines):
        line = lines[number]
        number += 1
        content = line.strip()
        if not content:
            continue
        if content.startswith("///"):
            notes.append(content.lstrip("/ "))
            continue
        level = level_of(line, unit)
        if len(above) > DEEPEST:
            raise ValueError("nested too deeply to be a real model")
        while above[-1][0] >= level:
            above.pop()
        parent_level, parent = above[-1]
        header = HEADER.match(content)
        if header and header["kind"] in KINDS:
            part = Part(header["kind"], plain_name(header["name"]), number, description=" ".join(notes))
            parent.parts.append(part)
            above.append((level, part))
            value, value_line, number = read_value(lines, number, header["value"], level + 2, unit)
            part.value, part.value_line = value, value_line
        elif (setting := SETTING.match(content)) and parent is not top:
            value, _, number = read_value(
                lines, number, setting["value"] if setting["mark"] else "true", parent_level + 2, unit,
                spreads=setting["mark"] == "=",
            )  # fmt: skip
            parent.settings[setting["name"]] = value.strip().strip('"')
        notes = []
    return top


def level_of(line: str, unit: int) -> int:
    space = line[: len(line) - len(line.lstrip())]
    return len(space.replace("\t", " " * unit)) // unit


def plain_name(name: str) -> str:
    return name[1:-1].replace("''", "'") if name.startswith("'") else name


def read_value(
    lines: list[str], number: int, first: str | None, deepest: int, unit: int, *, spreads: bool = True
) -> tuple[str, int, int]:
    """A value and the deeper lines that belong to it, the line it starts on, and the line to go on from."""
    if first is None:
        return "", number, number
    if first.strip().startswith(FENCE):
        start = number
        while number < len(lines) and not lines[number].strip().endswith(FENCE):
            number += 1
        return "\n".join(lines[start:number]), start + 1, number + 1
    if not spreads:
        return first, number, number
    start, found = number, [first]
    while number < len(lines) and (not lines[number].strip() or level_of(lines[number], unit) >= deepest):
        found.append(lines[number])
        number += 1
    if first.strip():
        return "\n".join(found), start, number
    return "\n".join(found[1:]), start + 1, number


def read_bim(text: str) -> Part:
    """The older format, which is one JSON file."""
    top, position = Part("file", ""), 0
    breaks = [match.start() for match in re.finditer("\n", text)]

    def convert(kind: str, item: dict) -> Part:
        nonlocal position
        name = str(item.get("name") or item.get("table") or "")
        found = text.find(json.dumps(name, ensure_ascii=False), position)
        position = found if found >= 0 else position
        part = Part(kind, name, bisect_left(breaks, position) + 1, description=joined(item.get("description")))
        part.value_line = part.line
        for key, value in item.items():
            if key in IN_BIM and isinstance(value, list):
                part.parts += [convert(IN_BIM[key], entry) for entry in value if isinstance(entry, dict)]
            elif key == "expression" or (key == "value" and kind == "annotation"):
                part.value = joined(value)
            elif key == "source" and isinstance(value, dict):
                part.settings["source"] = joined(value.get("expression"))
            elif isinstance(value, bool):
                part.settings[key] = str(value).lower()
            elif isinstance(value, str | int | list):
                part.settings[key] = joined(value)
        if kind == "relationship":
            for end in ("from", "to"):
                part.settings[f"{end}Column"] = f"{item.get(f'{end}Table')}.{item.get(f'{end}Column')}"
        return part

    model = json.loads(text).get("model")
    if isinstance(model, dict):
        top.parts.append(convert("model", model))
    return top


def joined(value: object) -> str:
    """Long texts are stored as a list of lines."""
    if isinstance(value, list):
        return "\n".join(str(line) for line in value)
    return "" if value is None else str(value)


def is_whole(model: "Model") -> bool:
    """Whether this is a model, and not a loose piece of one kept to paste elsewhere."""
    names = re.compile(r"(?i)\.bim$|(?:^|/)(?:model|database)\.tmdl$|\.(?:SemanticModel|Dataset)/")
    return any(names.search(file.path) for file, _ in model.files)


def models(project: Project) -> list[Model]:
    """Every Power BI model in the author's own files, read once."""
    cached = project.__dict__.get("_power_bi")
    if cached is not None:
        return cached
    found: dict[str, Model] = {}
    for file in project.files:
        if file.suffix not in (".tmdl", ".bim") or project.is_supplied(file.path):
            continue
        if NOT_THE_MODEL.search(f"/{file.path}"):
            continue
        root = re.sub(r"(?:/?definition)?(?:/tables|/roles)?$", "", file.folder)
        try:
            top = read_bim(file.text) if file.suffix == ".bim" else read_tmdl(file.text)
        except (ValueError, AttributeError, RecursionError):
            project.left_out.unread.setdefault(file.path, "the Power BI model in it is damaged")
            continue
        found.setdefault(root, Model(root)).files.append((file, top))
    project.__dict__["_power_bi"] = list(found.values())
    return project.__dict__["_power_bi"]
