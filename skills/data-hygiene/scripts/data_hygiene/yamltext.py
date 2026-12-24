"""Read YAML files as plain data, keeping line numbers. Nothing in them is run."""

from collections.abc import Iterator

from .project import Project, SourceFile

try:
    import yaml
except ImportError:  # rules that need it are then reported as not checked
    yaml = None


class Mapping(dict):
    """A YAML mapping that remembers the line it starts on."""

    line = 0


if yaml:

    class Loader(yaml.SafeLoader):
        """Plain values only. Repeated references are refused, since a tiny file can expand into a huge one."""

        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise yaml.YAMLError("references aren't supported")
            return super().compose_node(parent, index)

    def _mapping(loader, node) -> Mapping:
        result = Mapping(loader.construct_mapping(node, deep=True))
        result.line = node.start_mark.line + 1
        return result

    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def read_yaml(project: Project, file: SourceFile) -> Mapping:
    """The file's content, or an empty mapping. A file that can't be read is listed in the report."""
    if yaml is None:
        return Mapping()
    if "_yaml" not in file.__dict__:
        content = None
        try:
            content = yaml.load(file.text, Loader=Loader)  # noqa: S506 - built on SafeLoader
        except (yaml.YAMLError, ValueError, RecursionError, IndexError, KeyError, AttributeError, TypeError):
            project.left_out.unread.setdefault(file.path, "its YAML can't be read")
        file.__dict__["_yaml"] = content if isinstance(content, Mapping) else Mapping()
    return file.__dict__["_yaml"]


def entries(content: object, key: str) -> Iterator[Mapping]:
    """The mappings listed under a key, skipping anything of another shape."""
    listed = content.get(key) if isinstance(content, dict) else None
    for item in listed if isinstance(listed, list) else ():
        if isinstance(item, Mapping):
            yield item


def section(content: object, key: str) -> Mapping:
    found = content.get(key) if isinstance(content, dict) else None
    return found if isinstance(found, Mapping) else Mapping()
