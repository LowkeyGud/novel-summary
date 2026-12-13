"""Static import-graph check across sidecar/ (Task 2a).

Verifies that every `from X import Y` in sidecar/*.py where X is a local
sidecar module actually resolves to an attribute/submodule in X, catching
stale or misspelled imports like `from browser_registry import detect_browsers`
before they ship in a frozen build.
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

SIDECAR_ROOT = Path(__file__).resolve().parent.parent


def _local_module_names() -> set[str]:
    names: set[str] = set()
    for p in SIDECAR_ROOT.iterdir():
        if p.name.startswith(".") or p.name in ("tests", "__pycache__", "build", "dist"):
            continue
        if p.is_file() and p.suffix == ".py":
            names.add(p.stem)
        elif p.is_dir() and (p / "__init__.py").exists():
            names.add(p.name)
    return names


def test_all_local_from_imports_resolve() -> None:
    if str(SIDECAR_ROOT) not in sys.path:
        sys.path.insert(0, str(SIDECAR_ROOT))

    local_roots = _local_module_names()
    errors: list[str] = []

    for py_file in sorted(SIDECAR_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SIDECAR_ROOT)
        if rel.parts[0] in ("tests", ".venv-build", "build", "dist", "__pycache__"):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(rel))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level != 0 or not node.module:
                continue
            top = node.module.split(".")[0]
            if top not in local_roots:
                continue
            try:
                mod = importlib.import_module(node.module)
            except Exception as exc:
                errors.append(f"{rel}:{node.lineno}: cannot import module {node.module!r}: {exc}")
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                if hasattr(mod, alias.name):
                    continue
                try:
                    importlib.import_module(f"{node.module}.{alias.name}")
                except Exception:
                    errors.append(
                        f"{rel}:{node.lineno}: cannot import name {alias.name!r} from {node.module!r}"
                    )

    assert not errors, "Broken local imports found:\n" + "\n".join(errors)
