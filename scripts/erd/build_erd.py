#!/usr/bin/env python3
"""Build docs/db/index.html: an interactive, offline ERD explorer.

Merges the tbls schema.json of each documented schema (tables, columns, comments, keys,
indexes, real and virtual relations) and inlines it into scripts/erd/template.html.
The output is one self-contained HTML file with no external resources.

Run via scripts/gen_db_docs.sh (after `tbls doc`), or directly: python3 scripts/erd/build_erd.py
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if len(sys.argv) > 1:              # the use-case pack whose docs/db to build (gen_db_docs.sh passes it)
    ROOT = pathlib.Path(sys.argv[1]).resolve()
SOURCES = [ROOT / "docs/db/tenant/schema.json", ROOT / "docs/db/app/schema.json"]
TEMPLATE = pathlib.Path(__file__).with_name("template.html")
OUT = ROOT / "docs/db/index.html"
DB_NAME = sys.argv[2] if len(sys.argv) > 2 else "insights_copilot"
PLACEHOLDER = "/*__DATA__*/null"


def main() -> int:
    tables: dict[str, dict] = {}
    relations: dict[tuple, dict] = {}
    for src in SOURCES:
        if not src.exists():
            print(f"missing {src.relative_to(ROOT)}: run tbls doc first", file=sys.stderr)
            return 1
        doc = json.loads(src.read_text())
        for t in doc.get("tables", []):
            tables.setdefault(t["name"], t)  # first source wins (its own schema's full definition)
        for r in doc.get("relations", []):
            key = (r["table"], tuple(r["columns"]), r["parent_table"], tuple(r["parent_columns"]))
            relations.setdefault(key, r)

    data = {"name": DB_NAME, "tables": list(tables.values()), "relations": list(relations.values())}
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    template = TEMPLATE.read_text()
    if PLACEHOLDER not in template:
        print(f"placeholder {PLACEHOLDER!r} not found in {TEMPLATE}", file=sys.stderr)
        return 1
    OUT.write_text(template.replace(PLACEHOLDER, payload, 1))
    print(f"wrote {OUT.relative_to(ROOT)} ({len(tables)} tables, {len(relations)} relations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
