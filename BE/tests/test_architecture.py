"""Architecture fitness tests: the hexagon's dependency rules, checked on every module's imports.

  1. Only adapters/ (and the composition root's adapter catalog lookup) may import adapters.
  2. Core code may not import the SDKs that adapters wrap: swapping a vendor must never touch the core.
  3. Ports depend on nothing but the standard library and each other (TYPE_CHECKING-only imports aside).
  4. Every built-in adapter implements its port completely.

If one of these fails, the fix is almost always "add or extend a port", not "add an exception here".
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

import retail_insights_copilot
from retail_insights_copilot.adapters import BUILTIN
from retail_insights_copilot.infrastructure import PORTS, adapter_class

PKG = Path(retail_insights_copilot.__file__).parent
NAME = "retail_insights_copilot"

# SDKs that belong behind a port. psycopg is not listed: the app repositories are Postgres code in this release
# (see config/infrastructure.yaml: app_database).
VENDOR_SDKS = {"openai", "langchain_openai", "boto3", "botocore", "redis", "mlflow", "pgvector"}
# The composition root may name the adapter catalog; db.py is the app database's connection helper.
COMPOSITION = {"infrastructure.py"}


def _modules():
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG)
        yield rel, ast.parse(path.read_text(), filename=str(path))


def _type_checking_nodes(tree: ast.AST) -> set[int]:
    """ids of import nodes inside `if TYPE_CHECKING:` blocks (no runtime dependency)."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            out |= {id(n) for b in node.body for n in ast.walk(b)}
    return out


def _imports(tree: ast.AST, runtime_only: bool = False) -> list[str]:
    skip = _type_checking_nodes(tree) if runtime_only else set()
    names = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def _is_adapter(rel: Path) -> bool:
    return rel.parts[0] == "adapters"


def test_core_never_imports_adapters():
    offenders = [f"{rel}: {m}" for rel, tree in _modules() if not _is_adapter(rel) and str(rel) not in COMPOSITION
                 for m in _imports(tree) if m == f"{NAME}.adapters" or m.startswith(f"{NAME}.adapters.")]
    assert not offenders, "core imports an adapter (go through infra() and a port):\n" + "\n".join(offenders)


def test_core_never_imports_vendor_sdks():
    offenders = [f"{rel}: {m}" for rel, tree in _modules() if not _is_adapter(rel)
                 for m in _imports(tree) if m.split(".")[0] in VENDOR_SDKS]
    assert not offenders, "core imports a vendor SDK (move it into an adapter):\n" + "\n".join(offenders)


def test_ports_depend_only_on_the_standard_library_and_each_other():
    allowed_third_party = {"langchain_core"}           # BaseChatModel, under TYPE_CHECKING only
    offenders = []
    for rel, tree in _modules():
        if rel.parts[0] != "ports":
            continue
        for m in _imports(tree, runtime_only=True):
            top = m.split(".")[0]
            if m.startswith(f"{NAME}.ports") or top == "__future__" or top in allowed_third_party:
                continue
            if top == NAME or not _is_stdlib(top):
                offenders.append(f"{rel}: {m}")
    assert not offenders, "ports must not depend on core modules or third-party packages:\n" + "\n".join(offenders)


def _is_stdlib(top: str) -> bool:
    import sys

    return top in sys.stdlib_module_names


@pytest.mark.parametrize("port,name", [(p, n) for p, m in BUILTIN.items() for n in m])
def test_builtin_adapters_implement_their_port(port, name):
    cls = adapter_class(port, name)
    assert issubclass(cls, PORTS[port])
    assert not inspect.isabstract(cls), f"{cls.__name__} leaves abstract methods: {sorted(cls.__abstractmethods__)}"


def test_every_port_has_at_least_one_adapter():
    assert set(PORTS) <= set(BUILTIN), f"ports without an adapter: {sorted(set(PORTS) - set(BUILTIN))}"
