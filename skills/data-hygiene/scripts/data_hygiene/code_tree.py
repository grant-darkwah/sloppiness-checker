"""Python code as a tree. It's only read, never run."""

import ast
from collections.abc import Iterator


def walk(tree: ast.AST) -> list[ast.AST]:
    """Every part of the code, in the same order as ast.walk. For a whole file it's kept, because many checks ask."""
    if "_parts" in tree.__dict__:
        return tree._parts
    parts = [tree]
    for part in parts:  # the list grows while it's read
        for name in part._fields:
            value = getattr(part, name, None)
            if isinstance(value, ast.AST):
                parts.append(value)
            elif isinstance(value, list):
                parts += [item for item in value if isinstance(item, ast.AST)]
    if isinstance(tree, ast.Module):
        tree._parts = parts
    return parts


def python_strings(tree: ast.AST) -> Iterator[tuple[ast.AST, str]]:
    """Yield each string in the code, with {placeholders} replaced by a plain name."""
    inside = {id(part) for node in walk(tree) if isinstance(node, ast.JoinedStr) for part in walk(node)}
    for node in walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = [part.value if isinstance(part, ast.Constant) else "placeholder" for part in node.values]
            yield node, "".join(parts)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
            yield node, node.value
