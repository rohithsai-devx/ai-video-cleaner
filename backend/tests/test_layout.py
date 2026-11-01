"""The backend layout rules (scripts/check_layout.py) hold."""

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_layout import APP, violations  # noqa: E402


def test_layout_has_no_violations() -> None:
    assert violations() == []


def test_app_imports_nothing_from_the_test_tree() -> None:
    """The fixture engines and stubs are tests-only; the app package has real providers only."""
    for path in sorted(APP.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules = [node.module]
            for name in modules:
                assert not name.startswith("tests"), f"{path.name} imports {name}: tests-only"
