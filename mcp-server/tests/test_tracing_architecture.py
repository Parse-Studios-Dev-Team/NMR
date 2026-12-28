"""Only the tracing gateways may construct/import the SDK.

MCP tools go through mcp-server/src/tracing.py. Backend RAG, LLM, and embedder
calls go through backend/app/domain/tracing.py. Every other module uses one of
those gates.
"""

import ast
import os
from pathlib import Path
import subprocess

import pytest


def _sdk_bypasses(source: str) -> list[int]:
    violations = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or '']
            if any(name == 'langfuse' or name.startswith('langfuse.') for name in modules):
                violations.add(node.lineno)
        if isinstance(node, ast.Call):
            fn = node.func
            if (isinstance(fn, ast.Name) and fn.id == 'Langfuse') or (
                isinstance(fn, ast.Attribute) and fn.attr == 'Langfuse'
            ):
                violations.add(node.lineno)
            if (isinstance(fn, ast.Attribute) and fn.attr == 'get_client'
                    and isinstance(fn.value, ast.Name) and fn.value.id == 'langfuse'):
                violations.add(node.lineno)
            dynamic_import = (isinstance(fn, ast.Name) and fn.id == '__import__') or (
                isinstance(fn, ast.Attribute) and fn.attr == 'import_module'
            )
            if dynamic_import and node.args and isinstance(node.args[0], ast.Constant):
                module = node.args[0].value
                if isinstance(module, str) and (module == 'langfuse' or module.startswith('langfuse.')):
                    violations.add(node.lineno)
    return sorted(violations)


@pytest.mark.parametrize("source", [
    "from langfuse import get_client",
    "from langfuse import get_client as client_factory",
    "from langfuse import Langfuse as LF",
    "from langfuse import *",
    "import langfuse as sdk; sdk.get_client()",
    "from langfuse._client.client import Langfuse",
    "Langfuse()",
    "sdk.Langfuse()",
    "langfuse.get_client()",
    "__import__('langfuse')",
    "importlib.import_module('langfuse._client.client')",
])
def test_architecture_gate_detects_direct_sdk_entry_points(source):
    assert _sdk_bypasses(source)


@pytest.mark.parametrize("source", [
    "import tracing; tracing.get_client()",
    "from tracing import get_client; get_client()",
    "from unrelated_service import get_client; get_client()",
    "text = 'from langfuse import get_client'",
])
def test_architecture_gate_allows_sanctioned_gateway_and_unrelated_clients(source):
    assert _sdk_bypasses(source) == []


def _python_modules(root: Path):
    if (root / '.git').exists():
        result = subprocess.run(
            ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '--', '*.py'],
            cwd=root, check=True, capture_output=True, text=True,
        )
        yield from (root / name for name in sorted(set(result.stdout.splitlines())))
        return
    # Extracted test snapshots have no Git metadata; still scan every module.
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {'.git', '.venv', 'venv', '__pycache__', 'node_modules'}]
        yield from (Path(folder) / name for name in files if name.endswith('.py'))


def _gateways(mcp_root: Path, parent: Path, full_repo: bool) -> set[Path]:
    allowed = {(mcp_root / 'src' / 'tracing.py').resolve()}
    if full_repo:
        backend_gateway = parent / 'backend' / 'app' / 'domain' / 'tracing.py'
        if backend_gateway.is_file():
            allowed.add(backend_gateway.resolve())
    return allowed


def test_no_module_bypasses_tracing_sdk_gateway():
    mcp_root = Path(__file__).resolve().parents[1]
    parent = mcp_root.parent
    full_repo = (parent / '.git').exists() or ((parent / 'AGENTS.md').exists() and (parent / 'backend').is_dir())
    root = parent if full_repo else mcp_root
    allowed = _gateways(mcp_root, parent, full_repo)
    violations = [
        f'{path.relative_to(root)}:{line}'
        for path in _python_modules(root) if path.resolve() not in allowed
        for line in _sdk_bypasses(path.read_text())
    ]
    assert violations == [], 'Direct Langfuse access outside tracing.py: ' + ', '.join(violations)
