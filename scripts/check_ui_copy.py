#!/usr/bin/env python3
"""Fail a change that adds explanatory UI text longer than one phone line.

C-ROW (docs/architecture/ui-design-components.md): text under a heading, group
or row is one line on a phone, about 44 characters; a row's ``detail`` about 45.

Most of that text is built in Python and drawn by shared components, where the
JavaScript UI checks cannot see it. This reads both. Only text that the change
adds or edits is checked, so existing long text is not a failure until touched.

Not seen: text held in a variable or returned by a function, and templates.

Usage: python3 scripts/check_ui_copy.py [base]   (default: $UI_ARCH_BASE or origin/latest)
"""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

LIMITS = {"help": 44, "intro": 44, "note": 44, "detail": 45}
PYTHON_ROOTS = ("src/app/", "src/users/", "src/integrations/", "src/lists/")
SCRIPT_ROOTS = ("frontend/", "expo/app/")
SKIP = ("/tests/", "/migrations/", "/management/", ".test.")
# Longer text needs the maintainer's approval; only they add lines here.
APPROVED = Path("docs/ui/approved-long-copy.txt")
SUFFIXES = (".py", ".js", ".jsx", ".mjs")
# What a filled-in name or count is assumed to take.
FILLED = 8

_TRANSLATE = {"_", "gettext", "gettext_lazy", "_lazy"}
_PLURAL = {"ngettext", "ngettext_lazy"}
_PLACEHOLDER = re.compile(r"%\([a-z_]+\)[sd]|%[sd]|\{[a-z_]*\}")
_SCRIPT = re.compile(
    r"""(?<![\w.-])(help|intro|note|detail)\s*(?:=\s*\{?|:)\s*"""
    r"""(?:t\(\s*)?(["'`])((?:\\.|(?!\2).)*)\2""",
)


def _filled(text):
    return _PLACEHOLDER.sub("x" * FILLED, text)


def _texts(node):
    """Return the strings an expression can show, one per alternative."""
    if isinstance(node, ast.Constant):
        return [_filled(node.value)] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        parts = (
            part.value if isinstance(part, ast.Constant) else "x" * FILLED
            for part in node.values
        )
        return ["".join(parts)]
    if isinstance(node, ast.IfExp):
        return _texts(node.body) + _texts(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [text for value in node.values for text in _texts(value)]
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Mod):
            return _texts(node.left)
        left, right = _texts(node.left), _texts(node.right)
        if left and right:
            return [a + b for a in left for b in right]
        return left + right
    if isinstance(node, ast.Call):
        return _call_texts(node)
    return []


def _call_texts(node):
    name = getattr(node.func, "id", getattr(node.func, "attr", ""))
    if name in _TRANSLATE | {"str"} and node.args:
        return _texts(node.args[0])
    if name in _PLURAL:
        return [text for arg in node.args[:2] for text in _texts(arg)]
    if name == "format":
        return _texts(node.func.value)
    if name == "join" and node.args:
        # " ".join([a, b]) or " ".join(filter(None, [a, b])): all of it shows.
        items = node.args[0]
        if isinstance(items, ast.Call) and items.args:
            items = items.args[-1]
        if isinstance(items, (ast.List, ast.Tuple)):
            parts = [max(found, key=len) for e in items.elts if (found := _texts(e))]
            return [" ".join(parts)] if parts else []
    return []


def _python_copy(source):
    """Yield (key, line, text) for explanatory text in one module."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            pairs = zip(node.keys, node.values, strict=True)
        elif isinstance(node, ast.Assign):
            pairs = [
                (target.slice, node.value)
                for target in node.targets
                if isinstance(target, ast.Subscript)
            ]
        elif isinstance(node, ast.Call):
            pairs = [(ast.Constant(k.arg), k.value) for k in node.keywords]
        else:
            continue
        for key, value in pairs:
            if isinstance(key, ast.Constant) and key.value in LIMITS:
                for text in _texts(value):
                    yield key.value, value.lineno, text


def _script_copy(source):
    for match in _SCRIPT.finditer(source):
        line = source.count("\n", 0, match.start()) + 1
        yield match[1], line, _filled(re.sub(r"\$\{[^}]*\}", "{}", match[3]))


def long_copy(path, source):
    """Return {text: (key, line)} for each over-long string in one file."""
    if any(part in f"/{path}" for part in SKIP):
        return {}
    if path.endswith(".py") and path.startswith(PYTHON_ROOTS):
        found = _python_copy(source)
    elif path.endswith((".js", ".jsx", ".mjs")) and path.startswith(SCRIPT_ROOTS):
        found = _script_copy(source)
    else:
        return {}
    return {
        text: (key, line) for key, line, text in found if len(text) > LIMITS[key]
    }


def _git(*args):
    return subprocess.run(  # noqa: S603
        ["git", *args], capture_output=True, text=True, check=True  # noqa: S607
    ).stdout


def main(argv):
    """Compare over-long text before and after, and report what is new."""
    base = argv[1] if len(argv) > 1 else os.environ.get("UI_ARCH_BASE", "origin/latest")
    try:
        start = _git("merge-base", base, "HEAD").strip()
    except subprocess.CalledProcessError:
        start = base  # A shallow CI checkout may hold the commit but no history.
    changed = _git("diff", "--name-status", "--no-renames", start).splitlines()
    changed += [
        f"A\t{path}"
        for path in _git("ls-files", "--others", "--exclude-standard").splitlines()
    ]
    before, after = set(), []
    for row in changed:
        status, path = row.split("\t", 1)
        source = Path(path)
        if source.suffix not in SUFFIXES:
            continue  # Images and other binaries cannot be read as text.
        if status != "A":
            before |= long_copy(path, _git("show", f"{start}:{path}")).keys()
        if status != "D":
            found = long_copy(path, source.read_text(encoding="utf-8"))
            after += [(path, text, *where) for text, where in found.items()]
    approved = set(APPROVED.read_text().splitlines()) if APPROVED.exists() else set()
    new = [row for row in after if row[1] not in before | approved]
    for path, text, key, line in sorted(new, key=lambda row: (row[0], row[3])):
        print(  # noqa: T201
            f"{path}:{line}: {key} is {len(text)} characters "
            f"(limit {LIMITS[key]}): {text}"
        )
    if new:
        print(  # noqa: T201
            "\nC-ROW: shorten it, or show the facts as short label and value rows. "
            f"Longer text needs the maintainer's approval, recorded in {APPROVED}."
        )
        return 1
    print("UI copy: no new explanatory text over the C-ROW limit")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
