"""Swiss spelling: the app never writes a sharp s."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARP_S = "ß"


def test_no_sharp_s_in_the_app():
    checked = 0
    paths = [ROOT / "README.md", *(ROOT / "pdf_forms").rglob("*"), *(ROOT / "deploy").rglob("*"), *(ROOT / "docs").rglob("*")]
    for path in paths:
        if path.is_file() and path.suffix in (".py", ".html", ".js", ".css", ".md", ".sh", ".service", ".conf", ".nft"):
            checked += 1
            assert SHARP_S not in path.read_text(encoding="utf-8"), path
    assert checked > 5
