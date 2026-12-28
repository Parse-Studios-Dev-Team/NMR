"""Shipped UI copy and demo seed stay free of build-note markers."""

from pathlib import Path

_MARKERS = ("CURSOR_AGENT", "cursor.com/agents", "<picture", "pytest")

_REPO = Path(__file__).resolve().parents[2]
_SCAN_ROOTS = (
    _REPO / "frontend" / "src",
    _REPO / "backend" / "app" / "demo_seed.py",
)
_SKIP_PARTS = {"node_modules", "dist"}
_SKIP_SUFFIXES = {".test.js", ".test.jsx", ".test.ts", ".test.tsx"}


def _shipped_files() -> list[Path]:
    found: list[Path] = []
    for root in _SCAN_ROOTS:
        if root.is_file():
            found.append(root)
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if any(part in _SKIP_PARTS for part in path.parts):
                continue
            if any(path.name.endswith(suffix) for suffix in _SKIP_SUFFIXES):
                continue
            found.append(path)
    return found


def test_shipped_frontend_and_seed_have_no_build_note_markers() -> None:
    hits: list[str] = []
    for path in _shipped_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for marker in _MARKERS:
            if marker in text:
                hits.append(f"{path.relative_to(_REPO)}: {marker}")
    assert hits == []
