"""The platform names no use case: no pack's domain words in the backend, the web app or the prompt templates.

Every pack lists the words that would give it away (`leak_terms` in its usecase.yaml); this test fails when one of
them shows up in platform code. Domain content belongs in the pack (usecases/<name>/)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
PLATFORM = [REPO / "BE" / "src", REPO / "FE" / "src", REPO / "FE" / "index.html"]
SUFFIXES = {".py", ".md", ".sql", ".ts", ".tsx", ".css", ".html", ".json", ".yaml"}
# generic technical phrases that contain a pack word ("object store", "stores the file", ...)
ALLOWED = re.compile(r"object[ _-]?store|task[ _]?store|\bstores? (?:the|it|a|an|its|their|them|PNG)\b|\.store\(|"
                     r"def store\(|cache store|vector store|key[- ]value store|\bstore it\b", re.IGNORECASE)


def _packs() -> list[Path]:
    return sorted(p.parent for p in [*(REPO / "usecases").glob("*/usecase.yaml"),
                                     *(REPO / "BE" / "tests" / "fixtures").glob("*/usecase.yaml")])


def _files():
    for root in PLATFORM:
        for f in ([root] if root.is_file() else root.rglob("*")):
            if f.is_file() and f.suffix in SUFFIXES and "__pycache__" not in f.parts:
                yield f


@pytest.mark.parametrize("pack", _packs(), ids=lambda p: p.name)
def test_platform_code_names_no_use_case(pack: Path):
    terms = (yaml.safe_load((pack / "usecase.yaml").read_text()) or {}).get("leak_terms") or []
    if not terms:
        pytest.skip("pack lists no leak_terms")
    word = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(map(re.escape, terms)) + r")(?![A-Za-z0-9])", re.IGNORECASE)
    hits = []
    for f in _files():
        for i, line in enumerate(f.read_text(errors="ignore").splitlines(), 1):
            if word.search(ALLOWED.sub("", line)):
                hits.append(f"{f.relative_to(REPO)}:{i}: {line.strip()[:120]}")
    assert not hits, f"{pack.name} words in platform code ({len(hits)}):\n" + "\n".join(hits[:60])
