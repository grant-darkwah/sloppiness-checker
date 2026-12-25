"""Python code as a tree. It's only read, never run."""

import ast
import sys
from collections.abc import Iterator

DEEPEST = 400  # the deepest real code seen has 28 levels, and a hundred calls in a chain have 200
# Python stops at 1,000 calls inside each other, and writing out code that deep takes a few calls for each level.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 5000))


def walk(tree: ast.AST) -> list[ast.AST]:
    """Every part of the code, in the same order as ast.walk. For a whole file it's kept, because many checks ask."""
    if "_parts" in tree.__dict__:
        return tree._parts
    parts, start, depth = [tree], 0, 0
    while start < len(parts):
        level, start, depth = parts[start:], len(parts), depth + 1
        for part in level:
            for name in part._fields:
                value = getattr(part, name, None)
                if isinstance(value, ast.AST):
                    parts.append(value)
                elif isinstance(value, list):
                    parts += [item for item in value if isinstance(item, ast.AST)]
    if isinstance(tree, ast.Module):
        tree._parts, tree._depth = parts, depth
    return parts


def read_code(text: str) -> ast.Module | None:
    """The code as a tree, or nothing when Python can't read it or it's nested too deeply to be real."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    walk(tree)
    return tree if tree._depth <= DEEPEST else None


def python_strings(tree: ast.AST) -> Iterator[tuple[ast.AST, str]]:
    """Yield each string in the code, with {placeholders} replaced by a plain name."""
    inside = {id(part) for node in walk(tree) if isinstance(node, ast.JoinedStr) for part in walk(node)}
    for node in walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = [part.value if isinstance(part, ast.Constant) else "placeholder" for part in node.values]
            yield node, "".join(parts)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
            yield node, node.value
