"""Checks on dbt projects: models, tests, sources, snapshots and settings."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..model import Finding
from ..project import Project, SourceFile
from ..sqltext import Statement, exp, hide_comments, split_statements
from ..wording import plural
from ..yamltext import Mapping, entries, read_yaml, section
from .registry import by_file, check

MART = re.compile(r"(?i)(?:^|/)(?:\w*marts?|gold|reporting)/|/(?:fct|fact|dim|mart|kpi|agg|rpt)_[^/]*$")
CONFIG = re.compile(r"\{\{-?\s*config\s*\((.*?)\)\s*-?\}\}", re.S)
IF_INCREMENTAL = re.compile(r"\{%-?\s*if\b[^%]*is_incremental\(\).*?%\}(.*?)\{%-?\s*endif\s*-?%\}", re.S)
LOOKS_BACK = re.compile(r"(?i)interval|lookback|look_back|dateadd|date_sub|make_interval|::date\s*-|-\s*\d|var\s*\(")
ARRIVAL = re.compile(r"(?i)\w*(?:loaded|ingest|arriv|received|batch|extracted|landed)\w*")
TODAY = re.compile(r"(?i)\b(?:current_date|current_timestamp|localtimestamp|getdate\s*\(\s*\)|now\s*\(\s*\))")
AUDIT_NAME = re.compile(r"(?i)\bas\s+\"?\w*(?:_at|_ts|_on|loaded|updated|created|run|built|refreshed)\w*")
RAW_LAYER = re.compile(r"(?i)(?:^|[/_])(?:staging|stg|base|bronze|brz|raw|src|sources?|landing|snapshots?)(?=[/_.])")
STAGING = re.compile(r"(?i)(?:^|/)(?:staging|stg)/|/stg_[^/]*$")
SOURCE = re.compile(r"\{\{[^}]*\bsource\s*\(")
PASSWORDS = {"password", "pass", "token", "private_key"}


@dataclass
class DbtProject:
    """One dbt project, found by its dbt_project.yml."""

    root: str
    settings: Mapping
    models: list[SourceFile] = field(default_factory=list)
    snapshots: list[SourceFile] = field(default_factory=list)
    tests: list[SourceFile] = field(default_factory=list)
    yaml_files: list[SourceFile] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)

    def described(self, project: Project) -> dict[str, tuple[SourceFile, Mapping]]:
        """What the YAML files say about each model."""
        return {
            str(item.get("name")): (file, item)
            for file in self.yaml_files
            for item in entries(read_yaml(project, file), "models")
        }

    def option(self, project: Project, model: SourceFile, name: str) -> str:
        """A model's setting, from the model itself, its YAML entry or dbt_project.yml, in dbt's own order."""
        written = "\n".join(CONFIG.findall(model.text))
        match = re.search(rf"\b{name}\s*=\s*(\[[^\]]*\]|[^,\n]+)", written)
        if match:
            return match[1].strip(" '\"")
        _, entry = self.described(project).get(stem(model), (None, Mapping()))
        for place in (section(entry, "config"), entry):
            if place.get(name) is not None:
                return str(place[name])
        level, found = section(self.settings, "models"), ""
        inside = model.path.removeprefix(self.root).split("/")[1:-1]
        for part in [str(self.settings.get("name", "")), *inside]:
            for key in (f"+{name}", name):
                if level.get(key) is not None and not isinstance(level[key], dict):
                    found = str(level[key])
            level = section(level, part)
        for key in (f"+{name}", name):
            if level.get(key) is not None and not isinstance(level[key], dict):
                found = str(level[key])
        return found


def stem(file: SourceFile) -> str:
    return Path(file.path).stem


def dbt_projects(project: Project) -> list[DbtProject]:
    """Find every dbt project once."""
    cached = project.__dict__.get("_dbt")
    if cached is not None:
        return cached
    cached = []
    for settings in project.files:
        if settings.name not in ("dbt_project.yml", "dbt_project.yaml"):
            continue
        root = f"{settings.folder}/" if settings.folder else ""
        content = read_yaml(project, settings)

        def inside(key: str, usual: str, root: str = root, content: Mapping = content) -> tuple[str, ...]:
            paths = content.get(key)
            return tuple(f"{root}{str(p).strip('./')}/" for p in (paths if isinstance(paths, list) else [usual]))

        own_sql = [file for file in project.sql if file.path.startswith(root)]
        cached.append(
            DbtProject(
                root,
                content,
                models=[file for file in own_sql if file.path.startswith(inside("model-paths", "models"))],
                snapshots=[file for file in own_sql if file.path.startswith(inside("snapshot-paths", "snapshots"))],
                tests=[file for file in own_sql if file.path.startswith(inside("test-paths", "tests"))],
                yaml_files=[
                    file
                    for file in project.files
                    if file.path.startswith(root)
                    and file.suffix in (".yml", ".yaml")
                    and not project.is_supplied(file.path)
                ],
                seeds=[
                    path
                    for path in project.paths
                    if path.startswith(inside("seed-paths", "seeds")) and path.endswith(".csv")
                ],
            )
        )
    project.__dict__["_dbt"] = cached
    return cached


def each_model(project: Project) -> Iterator[tuple[DbtProject, SourceFile]]:
    for dbt in dbt_projects(project):
        for model in dbt.models:
            yield dbt, model


def query_of(file: SourceFile) -> Statement | None:
    return next(iter(split_statements(file.path, file.text)), None)


def line_matching(file: SourceFile, pattern: str) -> int:
    return next((number for number, line in enumerate(file.lines, 1) if re.search(pattern, line)), 1)


def is_incremental(project: Project, dbt: DbtProject, model: SourceFile) -> bool:
    return dbt.option(project, model, "materialized") == "incremental"


@check("DBT-01")
def incremental_without_key(project: Project) -> Iterator[Finding]:
    for dbt, model in each_model(project):
        strategy = dbt.option(project, model, "incremental_strategy")
        if not is_incremental(project, dbt, model) or strategy in ("insert_overwrite", "microbatch"):
            continue
        if not dbt.option(project, model, "unique_key"):
            message = "This incremental model has no unique_key, so rows read again are added again"
            line = line_matching(model, r"incremental")
            yield Finding("DBT-01", model.path, line, message, model.line(line).strip()[:90], "certain")


@check("DBT-02")
def incremental_without_lookback(project: Project) -> Iterator[Finding]:
    for dbt, model in each_model(project):
        if (
            not is_incremental(project, dbt, model)
            or dbt.option(project, model, "incremental_strategy") == "microbatch"
        ):
            continue
        blocks = list(IF_INCREMENTAL.finditer(model.text))
        if not blocks:
            message = "Nothing limits what this incremental model re-reads, so every run reads everything"
            yield Finding("DBT-02", model.path, line_matching(model, r"incremental"), message, "", "likely", "medium")
        for block in blocks:
            code = hide_comments(block[1])
            newest = re.search(r"(?i)max\s*\(\s*(?:\w+\.)?(\w+)", code)
            if not newest or LOOKS_BACK.search(code):
                continue
            # A filter on the time a row was loaded does pick up late rows, as long as loads don't overlap.
            by_arrival = ARRIVAL.fullmatch(newest[1]) is not None
            line = model.line_of(block.start(1) + newest.start())
            yield Finding(
                "DBT-02",
                model.path,
                line,
                f"Only rows newer than the latest {newest[1]} are read, so rows that arrive late are missed",
                model.line(line).strip()[:90],
                "possible" if by_arrival else "likely",
                "medium" if by_arrival else "",
            )


@check("DBT-03")
def tables_named_directly(project: Project) -> Iterator[Finding]:
    """A table written by name is missing from the lineage, and always points at one schema."""
    found = []
    for dbt in dbt_projects(project):
        for file in [*dbt.models, *dbt.snapshots]:
            query = query_of(file)
            if query is None or query.tree is None:
                continue
            steps = {step.alias for step in query.tree.find_all(exp.CTE)}
            for table in query.tree.find_all(exp.Table):
                if not table.db or table.name in steps or table.db.lower() in ("information_schema", "pg_catalog"):
                    continue
                message = f"'{table.db}.{table.name}' is named directly, not through ref() or source()"
                line = query.line_of(table)
                found.append(Finding("DBT-03", file.path, line, message, file.line(line).strip()[:90], "certain"))
    yield from by_file(found)


def output_columns(tree) -> list[str]:
    """The columns a query returns, following SELECT * back to an earlier step. Empty when it isn't clear."""
    steps = {step.alias: step.this for step in tree.find_all(exp.CTE)}
    current = tree
    for _ in range(10):
        if isinstance(current, exp.SetOperation):
            current = current.this
            continue
        if not isinstance(current, exp.Select):
            return []
        if not any(isinstance(column, exp.Star) or column.is_star for column in current.expressions):
            return [name for name in current.named_selects if name and name != "placeholder"]
        source = current.args.get("from_") or current.args.get("from")
        name = source.this.name if source and isinstance(source.this, exp.Table) else ""
        if len(current.expressions) != 1 or name not in steps or current.args.get("joins"):
            return []
        current = steps[name]
    return []


@check("DBT-04")
def marts_without_descriptions(project: Project) -> Iterator[Finding]:
    for dbt, model in each_model(project):
        if not MART.search(model.path):
            continue
        file, entry = dbt.described(project).get(stem(model), (None, None))
        if entry is None:
            yield Finding("DBT-04", model.path, 0, "This mart model isn't described in any YAML file", "", "certain")
            continue
        columns = {str(c.get("name", "")).lower(): str(c.get("description") or "") for c in entries(entry, "columns")}
        query = query_of(model)
        returned = output_columns(query.tree) if query and query.tree else []
        blank = [name for name in columns if not columns[name].strip()]
        blank += [name for name in returned if name.lower() not in columns]
        if not str(entry.get("description") or "").strip():
            message = f"The mart model '{stem(model)}' has no description"
            yield Finding("DBT-04", file.path, entry.line, message, stem(model), "certain")
        if blank:
            listed = ", ".join(blank[:5])
            count = "1 column" if len(blank) == 1 else f"{len(blank)} columns"
            message = f"No description for {count} of '{stem(model)}': {listed}"
            yield Finding("DBT-04", file.path, entry.line, message, stem(model), "certain")


def tests_on(item: Mapping) -> list[tuple[str, dict]]:
    """The tests listed for a model or column, as (name, settings)."""
    found = []
    for key in ("data_tests", "tests"):
        for test in item.get(key) if isinstance(item.get(key), list) else ():
            if isinstance(test, str):
                found.append((test, {}))
            elif isinstance(test, dict) and test:
                name = str(test.get("test_name") or next(iter(test)))
                found.append((name, test))
    return found


def has_key_test(entry: Mapping) -> bool:
    if any("unique" in name for name, _ in tests_on(entry)):
        return True
    for item in [entry, *entries(entry, "columns")]:
        if any(str(rule.get("type")) in ("primary_key", "unique") for rule in entries(item, "constraints")):
            return True
    return any({"unique", "not_null"} <= {name for name, _ in tests_on(column)} for column in entries(entry, "columns"))


@check("DBT-05")
def weak_tests(project: Project) -> Iterator[Finding]:
    for dbt in dbt_projects(project):
        described = dbt.described(project)
        for model in dbt.models:
            file, entry = described.get(stem(model), (None, None))
            if MART.search(model.path) and not (entry and has_key_test(entry)):
                message = f"No test checks that '{stem(model)}' has one row per key"
                yield Finding(
                    "DBT-05", file.path if entry else model.path, entry.line if entry else 0, message, stem(model)
                )
        used = {name for file, entry in described.values() for name, _ in all_tests(entry)}
        for file in dbt.yaml_files:
            for source in entries(read_yaml(project, file), "sources"):
                used |= {name for table in entries(source, "tables") for name, _ in all_tests(table)}
        if dbt.models and not dbt.tests and used <= {"unique", "not_null"}:
            what = "The only tests are unique and not_null" if used else "This dbt project has no tests"
            message = f"{what}, so wrong values such as bad fares, dates or categories would pass"
            yield Finding("DBT-05", f"{dbt.root}dbt_project.yml", 0, message, "", "certain")


def all_tests(entry: Mapping) -> list[tuple[str, dict]]:
    return [test for item in [entry, *entries(entry, "columns")] for test in tests_on(item)]


@check("DBT-06")
def sources_without_freshness(project: Project) -> Iterator[Finding]:
    any_limits, found = False, []
    for dbt in dbt_projects(project):
        for file in dbt.yaml_files:
            for source in entries(read_yaml(project, file), "sources"):
                for table in entries(source, "tables"):
                    limits = freshness_of(source, table)
                    any_limits = any_limits or bool(limits)
                    missing = [name for name in ("warn_after", "error_after") if name not in limits]
                    name = f"{source.get('name')}.{table.get('name')}"
                    if len(missing) == 2:
                        message = f"Nothing checks how old '{name}' is"
                        found.append(Finding("DBT-06", file.path, table.line, message, name, "certain"))
                    elif missing:
                        message = f"'{name}' has no {missing[0]} limit"
                        found.append(Finding("DBT-06", file.path, table.line, message, name, "certain", "medium"))
    yield from by_file(found)
    if any_limits:
        yield from freshness_never_run(project)


def freshness_of(source: Mapping, table: Mapping) -> Mapping:
    """The limits for one table. A table's own setting wins over its source's, even when it switches them off."""
    for place in (section(table, "config"), table, section(source, "config"), source):
        if "freshness" in place:
            return section(place, "freshness")
    return Mapping()


def freshness_never_run(project: Project) -> Iterator[Finding]:
    """`dbt build` doesn't check freshness, so something has to run it."""
    command = re.compile(r"(?:source[\"',\s]+(?:snapshot-)?freshness|dbt[\"',\s]+freshness)\b")
    code = [*project.python, *project.shell, *(f for f in project.files if f.suffix in (".yml", ".yaml", ".toml"))]
    if any(command.search(file.text) for file in code):
        return
    message = "The freshness limits are never checked: no task or script runs 'dbt source freshness'"
    place = next(dbt.root for dbt in dbt_projects(project))
    yield Finding("DBT-06", f"{place}dbt_project.yml", 0, message, "", "likely")


@check("DBT-07")
def reference_data_without_history(project: Project) -> Iterator[Finding]:
    for dbt in dbt_projects(project):
        in_yaml = any(read_yaml(project, file).get("snapshots") for file in dbt.yaml_files)
        # Some projects load their raw data as seeds, and that isn't reference data.
        lookups = [seed for seed in dbt.seeds if not re.search(r"(?i)/(?:raw|sample|test)[^/]*$", seed)]
        if lookups and not dbt.snapshots and not in_yaml:
            message = "No snapshot keeps the old values of this reference data when it changes"
            yield Finding("DBT-07", lookups[0], 0, message, "", "likely")


@check("DBT-08")
def tests_switched_off(project: Project) -> Iterator[Finding]:
    off = re.compile(r"(?i)^\s*(?:-\s*)?\+?enabled\s*:\s*['\"]?false|\benabled\s*=\s*false")
    warn = re.compile(r"(?i)^\s*(?:-\s*)?\+?severity\s*:\s*['\"]?warn|\bseverity\s*=\s*['\"]warn")
    for dbt in dbt_projects(project):
        settings = [file for file in project.files if file.path == f"{dbt.root}dbt_project.yml"]
        found = []
        for file in {f.path: f for f in [*settings, *dbt.yaml_files, *dbt.models, *dbt.tests]}.values():
            mark = "--" if file.suffix == ".sql" else "#"
            for number, line in enumerate(file.lines, 1):
                kind = "off" if off.search(line) else "warn" if warn.search(line) else ""
                if not kind or line.strip().startswith(mark):
                    continue
                explained = mark in line or file.line(number - 1).strip().startswith(mark)
                message = (
                    "This is switched off"
                    if kind == "off"
                    else "This test only warns, so bad data still reaches the marts"
                )
                found.append(
                    Finding(
                        "DBT-08",
                        file.path,
                        number,
                        message + ("" if explained else ", with no reason given"),
                        line.strip()[:90],
                        "possible" if explained else "likely",
                        "medium" if explained or kind == "warn" else "",
                    )
                )
        yield from by_file(found)


@check("DBT-09")
def starter_files_left_in(project: Project) -> Iterator[Finding]:
    for dbt in dbt_projects(project):
        examples = [
            f.path
            for f in dbt.models
            if "/example/" in f.path or stem(f).startswith("my_") and "dbt" in f.path.rsplit("/", 1)[-1]
        ]
        if examples:
            message = "dbt's own example models are still in the project"
            yield Finding("DBT-09", examples[0], 0, message, ", ".join(examples[:3]), "certain")
        readme = project.find(f"{dbt.root}README.md")
        if readme and "Welcome to your new dbt project" in readme.text:
            line = line_matching(readme, "Welcome to your new dbt project")
            yield Finding(
                "DBT-09", readme.path, line, "This is still dbt's starter README", readme.line(line), "certain"
            )


@check("DBT-10")
def passwords_in_profiles(project: Project) -> Iterator[Finding]:
    for file in project.files:
        if file.name not in ("profiles.yml", "profiles.yaml") or project.is_supplied(file.path):
            continue
        for number, line in enumerate(file.lines, 1):
            match = re.match(r"\s*(\w+)\s*:\s*(\S.*)", line)
            if match and match[1] in PASSWORDS and "env_var" not in match[2] and not match[2].startswith("#"):
                message = f"The {match[1]} is written in the file, not read with env_var()"
                yield Finding("DBT-10", file.path, number, message, "[hidden]", "certain")


@check("DBT-11")
def packages_not_pinned(project: Project) -> Iterator[Finding]:
    for dbt in dbt_projects(project):
        lists = [f for f in dbt.yaml_files if f.path in (f"{dbt.root}packages.yml", f"{dbt.root}dependencies.yml")]
        listed = [(file, item) for file in lists for item in entries(read_yaml(project, file), "packages")]
        names = " ".join(str(item.get("package") or item.get("git") or item.get("local")) for _, item in listed)
        for file, item in listed:
            if "local" in item:
                continue
            branch = str(item.get("revision", "")) in ("", "main", "master", "HEAD")
            if ("git" in item and branch) or ("package" in item and not item.get("version")):
                name = str(item.get("package") or item.get("git"))
                yield Finding("DBT-11", file.path, item.line, f"'{name}' has no fixed version", name, "certain")
        used = {}
        for file in [*dbt.models, *dbt.tests, *dbt.yaml_files]:
            for match in re.finditer(r"\b(dbt_utils|dbt_expectations|codegen|audit_helper|dbt_date)\.\w+", file.text):
                used.setdefault(match[1], (file, file.line_of(match.start())))
        for name, (file, line) in used.items():
            if name not in names:
                message = f"'{name}' is used but isn't listed in packages.yml, so a fresh copy won't build"
                yield Finding("DBT-11", file.path, line, message, file.line(line).strip()[:90], "certain", "high")


@check("DBT-12")
def results_that_depend_on_today(project: Project) -> Iterator[Finding]:
    found = []
    for _, model in each_model(project):
        for number, line in enumerate(hide_comments(model.text).splitlines(), 1):
            if TODAY.search(line) and not AUDIT_NAME.search(line):
                message = "This result depends on the day it runs, so the same input can give another answer"
                found.append(Finding("DBT-12", model.path, number, message, line.strip()[:90], "likely"))
    yield from by_file(found)


@check("DBT-15")
def raw_tables_read_late(project: Project) -> Iterator[Finding]:
    """dbt's guide: only the staging layer touches raw tables, so each one is cleaned in one place."""
    for dbt in dbt_projects(project):
        layer = any(RAW_LAYER.search(model.path) for model in dbt.models)
        direct = [
            (model, match.start())
            for model in dbt.models
            if (match := SOURCE.search(hide_comments(model.text))) and not RAW_LAYER.search(model.path)
        ]
        for model, place in direct if layer else direct[:1]:
            line = model.line_of(place)
            message = "This model reads a raw table directly, so the cleaning in the staging layer is skipped"
            if not layer:
                message = f"There's no staging layer: {plural(len(direct), 'model')} read raw tables directly"
            sure = "likely" if MART.search(model.path) else "possible"
            yield Finding("DBT-15", model.path, line, message, model.line(line).strip()[:90], sure)


@check("DBT-16")
def staging_does_too_much(project: Project) -> Iterator[Finding]:
    for _, model in each_model(project):
        # dbt allows a join in staging when small "base" models have cleaned each part first.
        if not STAGING.search(model.path) or re.search(r"(?i)(?:^|/)base/|\bbase_\w+", f"{model.path} {model.text}"):
            continue
        query = query_of(model)
        if query is None or query.tree is None:
            continue
        joins = [join for join in query.tree.find_all(exp.Join) if join.args.get("on") or join.args.get("using")]
        groups = list(query.tree.find_all(exp.Group))
        if joins or groups:
            what = "joins tables" if joins else "groups rows"
            line = line_matching(model, r"(?i)\bjoin\b" if joins else r"(?i)\bgroup\s+by\b")
            message = f"This staging model {what}, so other models can't reuse the cleaned rows"
            yield Finding("DBT-16", model.path, line, message, model.line(line).strip()[:90])
