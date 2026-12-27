"""Small KiCad S-expression reader/writer; preserves quoted strings and atoms."""
import json
import re


class Atom(str):
    pass


def parse(text):
    tokens = re.finditer(r'\s+|;[^\n]*|[()]|"(?:\\.|[^"\\])*"|[^\s()";]+', text)
    stack, root, end = [], None, 0
    for match in tokens:
        if match.start() != end:
            raise ValueError(f"Malformed S-expression at character {end}")
        end = match.end()
        token = match.group()
        if token.isspace() or token.startswith(";"):
            continue
        if token == "(":
            node = []
            if stack:
                stack[-1].append(node)
            elif root is not None:
                raise ValueError("Multiple S-expression roots")
            else:
                root = node
            stack.append(node)
        elif token == ")":
            if not stack:
                raise ValueError("Unmatched closing parenthesis")
            stack.pop()
        else:
            if not stack:
                raise ValueError("Token outside S-expression")
            if token.startswith('"'):
                # KiCad strings escape quotes/backslashes; retain literal Unicode.
                value = re.sub(r'\\(.)', lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1]), token[1:-1])
            else:
                value = Atom(token)
            stack[-1].append(value)
    if end != len(text) or stack or root is None:
        raise ValueError("Incomplete S-expression")
    return root


def dumps(node, depth=0):
    if isinstance(node, Atom):
        return str(node)
    if isinstance(node, str):
        return json.dumps(node, ensure_ascii=False)
    if isinstance(node, (int, float)):
        return str(node)
    if not isinstance(node, list):
        raise TypeError(type(node))
    if not any(isinstance(item, list) for item in node):
        return "(" + " ".join(dumps(item) for item in node) + ")"
    result = "(" + " ".join(dumps(item) for item in node if not isinstance(item, list))
    for item in node:
        if isinstance(item, list):
            result += "\n" + "  " * (depth + 1) + dumps(item, depth + 1)
    return result + ")"


def children(node, tag):
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def child(node, tag):
    found = children(node, tag)
    if not found:
        raise ValueError(f"Missing {tag} in {node[0]}")
    return found[0]


def n(tag, *items):
    return [Atom(tag), *items]
