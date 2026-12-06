"""The developer docs (docs/, built with Sphinx) are generated from the code; these checks keep their sources complete.

Every rule here feeds a page of the docs site:
  * a module docstring for every Python module      -> backend map + API reference
  * a header comment for every frontend source file -> frontend map
  * every setting read in config.py is in .env.example, with a comment -> environment reference
  * every make target has a `## help` comment       -> make reference (and `make help`)
  * a ratchet on undocumented public functions and classes: the count may go down, never up

Runs without services and without the docs dependencies. See docs/contributing/documentation.md.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY_DIRS = [ROOT / "BE" / "src", ROOT / "BE" / "model_host", ROOT / "BE" / "scripts"]
FE_SRC = ROOT / "FE" / "src"
SKIP = {"__pycache__", "node_modules", ".venv", "dist"}

# Public functions, methods and classes without a docstring, across BE/src and BE/model_host. Lower it when you
# document more (the test tells you the new number); it must never go up: new public code comes with a docstring.
UNDOCUMENTED_BASELINE = 541


def _py_files(*dirs: Path) -> list[Path]:
    return sorted(p for d in dirs for p in d.rglob("*.py") if not SKIP & set(p.parts))


def test_every_python_module_has_a_docstring():
    missing = [str(p.relative_to(ROOT)) for p in _py_files(*PY_DIRS) if not ast.get_docstring(ast.parse(p.read_text()))]
    assert not missing, ("modules without a module docstring (it is their entry in the docs' backend map and API "
                         "reference; say why the module exists and how data flows through it):\n" + "\n".join(missing))


def test_every_python_package_is_a_regular_package():
    """A folder of modules without __init__.py is a namespace package, which the API reference skips."""
    missing = sorted({str(p.parent.relative_to(ROOT)) for p in _py_files(*PY_DIRS[:2])
                      if not (p.parent / "__init__.py").exists()})
    assert not missing, "add an __init__.py with a package docstring to:\n" + "\n".join(missing)


_IMPORT = re.compile(r"^[ \t]*import\b[^;]*?['\"][^'\"\n]+['\"];?[ \t]*$", re.M | re.S)


def _header_comment(text: str) -> str:
    """The first comment before any code; imports may come first."""
    text = _IMPORT.sub("", text).lstrip()
    if text.startswith("/*"):
        return text[2:text.find("*/")].strip(" *\n")
    return "\n".join(ln.lstrip()[2:] for ln in text.splitlines() if ln.lstrip().startswith("//")
                     ) if text.startswith("//") else ""


def test_every_frontend_file_has_a_header_comment():
    files = sorted(p for p in FE_SRC.rglob("*") if p.suffix in (".ts", ".tsx") and not p.name.endswith(".d.ts")
                   and not SKIP & set(p.parts))
    missing = [str(p.relative_to(ROOT)) for p in files if not _header_comment(p.read_text())]
    assert not missing, ("frontend files without a header comment (a /* ... */ block saying what the file is for; "
                         "it is the file's entry in the docs' frontend map):\n" + "\n".join(missing))


_ENV_READ = re.compile(r'(?:getenv|_int|_float|_bool)\(\s*"([A-Z][A-Z0-9_]*)"')
_ENV_LINE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.M)


def test_every_setting_is_in_env_example():
    read = set(_ENV_READ.findall((ROOT / "BE" / "src" / "retail_insights_copilot" / "config.py").read_text()))
    for p in _py_files(ROOT / "BE" / "src"):
        read |= set(re.findall(r'os\.getenv\(\s*"([A-Z][A-Z0-9_]*)"', p.read_text()))
    listed = set(_ENV_LINE.findall((ROOT / ".env.example").read_text()))
    missing = sorted(read - listed)
    assert not missing, (".env.example is the environment reference in the docs: add these settings with a comment "
                         "line above each (commented out if optional):\n" + "\n".join(missing))


def test_every_make_target_has_help():
    makefile = (ROOT / "Makefile").read_text()
    targets = set(re.findall(r"^([a-zA-Z][\w-]*):(?!=)", makefile, re.M))
    helped = set(re.findall(r"^([a-zA-Z][\w-]*):[^=\n]*?##", makefile, re.M))
    missing = sorted(targets - helped)
    assert not missing, "make targets without a `## help` comment (shown by `make help` and in the docs):\n" + \
        "\n".join(missing)


def _undocumented() -> list[str]:
    found: list[str] = []

    def walk(node: ast.AST, path: str, in_function: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not child.name.startswith("_") and not in_function and not ast.get_docstring(child):
                    found.append(f"{path}:{child.lineno} {child.name}")
                walk(child, path, in_function or not isinstance(child, ast.ClassDef))

    for p in _py_files(*PY_DIRS[:2]):
        walk(ast.parse(p.read_text()), str(p.relative_to(ROOT)), False)
    return found


def test_undocumented_public_api_only_goes_down():
    found = _undocumented()
    assert len(found) <= UNDOCUMENTED_BASELINE, (
        f"{len(found)} public functions / classes have no docstring, more than the baseline of "
        f"{UNDOCUMENTED_BASELINE}: give new public code a docstring. Undocumented now:\n" + "\n".join(found))
    assert len(found) >= UNDOCUMENTED_BASELINE - 20, (
        f"Nice: only {len(found)} undocumented public functions / classes left. Lower UNDOCUMENTED_BASELINE in "
        f"{Path(__file__).name} to {len(found)} so the gain is kept.")
