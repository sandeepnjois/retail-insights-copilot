"""House style: no em dashes in anything the user reads, and none in the repo's own text."""

from pathlib import Path

from retail_insights_copilot.typography import EM_DASH, no_em_dash, scrub

ROOT = Path(__file__).resolve().parents[2]
# Everything the app is built from or shows: code, prompts, use-case packs, seed content, docs.
CHECKED = ["FE/src", "FE/index.html", "BE/src", "BE/scripts", "BE/config", "BE/db", "BE/model_host", "BE/tests",
           "data", "usecases", "docs", "eval/golden_set", "README.md", "ROADMAP.md", "Makefile"]
SKIP_DIRS = {"node_modules", "__pycache__", ".venv", "dist", "_build"}   # _build: the generated docs site
TEXT = {".py", ".ts", ".tsx", ".css", ".html", ".md", ".yaml", ".yml", ".json", ".sql", ".csv", ".txt", ""}


def test_replaced_with_spaced_hyphen():
    assert no_em_dash(f"Tier 1 {EM_DASH} On Track") == "Tier 1 - On Track"
    assert no_em_dash(f"sales{EM_DASH}traffic") == "sales - traffic"
    assert no_em_dash("3.1 – 5.0% stays") == "3.1 – 5.0% stays"      # en dash ranges are fine


def test_scrub_walks_json_like_values():
    value = {"title": f"A {EM_DASH} B", "rows": [[f"x{EM_DASH}y", 3]], "n": 1.5, "png": b"\x00"}
    assert scrub(value) == {"title": "A - B", "rows": [["x - y", 3]], "n": 1.5, "png": b"\x00"}


def test_no_em_dash_in_the_repo():
    hits = []
    for entry in CHECKED:
        base = ROOT / entry
        files = [base] if base.is_file() else base.rglob("*") if base.exists() else []
        for f in files:
            if not f.is_file() or f.suffix not in TEXT or SKIP_DIRS & set(f.parts):
                continue
            for n, line in enumerate(f.read_text(errors="ignore").splitlines(), 1):
                if EM_DASH in line:
                    hits.append(f"{f.relative_to(ROOT)}:{n}")
    assert not hits, "em dashes (house style: use a comma, colon, parentheses or ' - '):\n" + "\n".join(hits[:50])
