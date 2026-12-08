"""
The evaluation set: the CSV files in the active use-case pack's eval/golden_set/ (usecases/<name>/eval/).

    questions.csv   one row per question (a turn of a multi-turn conversation)
    scenarios.csv   what each scenario covers and why it matters
    difficulty.csv  the five difficulty levels and how each is graded
    users.csv       the app users the conversations are asked as
    reference.csv   the data window, KPIs, SOPs, models and driver trees the answers are written against

The CSVs are the source of truth: edit them in a spreadsheet tool or a text editor, then check them:

    cd BE && uv run python ../eval/eval_set.py --check      # structure + re-computes every ground truth
    cd BE && uv run python ../eval/eval_set.py --summary    # coverage by difficulty, scenario, user, route

Question rows
  * id = <scenario_id>-<conversation_id>-T<turn>. A conversation is asked in one new chat, as `user`, turns in order.
  * expected_output is filled for "Very easy" questions only: the exact answer the copilot must give. These rows are
    the grounding data for tuning prompts and agent logic. Their `ground_truth_check` re-derives the facts:
      sql: <query>                  run on DuckDB over the pack's data/*.csv; every value returned must appear in
                                    expected_output (thousands separators, "$" and trailing zeros ignored)
      model: {"model", "inputs", "fields"}   run the reference model (BE/model_host) with these inputs; each summary
                                    field must appear in expected_output
      text: <file> | <phrase> | ...  each phrase must appear in that file (SOPs, KPI catalog)
  * expected_behaviour is filled for every question: what a correct answer does, with the key facts for harder
    questions. The judge grades Very easy rows against expected_output, all others against expected_behaviour.
  * attachments: files under the pack's eval/ folder uploaded to the chat with that turn (e.g. fixtures/<file>).
  * expected_route: specialists separated by " + "; alternatives that are equally right separated by " | ".
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "BE" / "src"))
from insights_copilot.usecase import usecase  # noqa: E402

PACK = usecase().dir                 # the use-case pack: its data, knowledge, model host and eval set
EVAL_DIR = PACK / "eval"             # attachments are relative to it
SET_DIR = EVAL_DIR / "golden_set"

# sheet name -> (file, columns); the first column is the row's id
FILES = {
    "Questions": ("questions.csv", [
        "id", "conversation_id", "turn", "scenario_id", "scenario", "category_group", "difficulty", "user", "persona",
        "data_scope", "question", "depends_on_previous", "edge_case", "what_it_tests", "expected_route",
        "expected_response_type", "expected_output", "expected_behaviour", "expected_sources", "must_not",
        "ground_truth_check", "attachments"]),
    "Scenarios": ("scenarios.csv", ["id", "category_group", "scenario", "description", "why_it_matters"]),
    "Difficulty": ("difficulty.csv", ["level", "definition", "graded_against"]),
    "Users": ("users.csv", ["id", "name", "username", "persona", "data_scope"]),
    "Reference": ("reference.csv", ["topic", "details"]),
}
SHEETS = tuple(FILES)
DIFFICULTIES = ("Very easy", "Easy", "Moderate", "Difficult", "Very difficult")

# Specialist names used in expected_route -> agent keys reported by the app (message metadata `agents`)
AGENTS = {
    "Data Analyst": "data_analyst",
    "Knowledge Advisor": "knowledge_advisor",
    "Visualization Designer": "viz_designer",
    "Diagnostic Analyst": "diagnostic_analyst",
    "Scenario Analyst": "scenario_analyst",
    "Report Builder": "report_builder",
    "Document Analyst": "document_analyst",
    "Alerts": "alerts",                   # the orchestrator's set_alert / change_alert tools (no A2A agent)
}
AGENTS.update({c["name"]: k for k in usecase().raw.get("agents", {}) if (c := usecase().card(k)).get("name")})
NO_AGENT_ROUTES = ("None (answer directly)", "None (guardrail)")

T_NARR = "Narrative"
T_TABLE = "Narrative + data card (table)"
T_CHART = "Narrative + data card (chart)"
T_DIAG = "Narrative + diagnosis (driver tree)"
T_EST = "Narrative + model estimate"
T_FILE = "Generated file"
T_CLAR = "Clarifying question"
T_REFUSE = "Polite refusal"
T_GUIDE = "Capability guidance"
T_LIMIT = "Graceful limitation"
T_ALERT = "Alert set"                     # an alert created or changed: confirmation + the alert card
RESPONSE_TYPES = (T_NARR, T_TABLE, T_CHART, T_DIAG, T_EST, T_FILE, T_CLAR, T_REFUSE, T_GUIDE, T_LIMIT, T_ALERT)


# ===================================================================================== reading
def read(folder: Path = SET_DIR) -> list[dict]:
    """All rows of all files, each tagged with its `sheet` and an `id` (the file's first column)."""
    rows = []
    for name, (file, cols) in FILES.items():
        with (folder / file).open(newline="", encoding="utf-8-sig") as f:   # files have a BOM so Excel reads UTF-8
            reader = csv.DictReader(f)
            if reader.fieldnames != cols:
                raise ValueError(f"{file}: columns {reader.fieldnames} differ from the expected {cols}")
            for r in reader:
                r = {k: (v or "").strip() for k, v in r.items()}
                rows.append({"sheet": name, **r, "id": r[cols[0]]})
    return rows


def files() -> list[Path]:
    return [SET_DIR / f for f, _ in FILES.values()]


def sheet(rows: list[dict], name: str) -> list[dict]:
    return [r for r in rows if r["sheet"] == name]


def route_options(route: str) -> list[set[str]]:
    """'A + B | C' -> [{a, b}, {c}] as agent keys; a no-agent route is the empty set."""
    out = []
    for alt in route.split("|"):
        alt = alt.strip()
        out.append(set() if alt in NO_AGENT_ROUTES else {AGENTS[a.strip()] for a in alt.split("+")})
    return out


def conversations(rows: list[dict] | None = None) -> list[dict]:
    """Question rows grouped by conversation, in file order: {conversation_id, scenario_id, user, questions}."""
    rows = read() if rows is None else rows
    convs: dict[str, dict] = {}
    for q in sheet(rows, "Questions"):
        c = convs.setdefault(q["conversation_id"], {"conversation_id": q["conversation_id"],
                                                    "scenario_id": q["scenario_id"], "user": q["user"],
                                                    "questions": []})
        c["questions"].append(q)
    for c in convs.values():
        c["questions"].sort(key=lambda q: int(q["turn"]))
    return list(convs.values())


# ===================================================================================== structure checks
def validate(rows: list[dict]) -> list[str]:
    errs: list[str] = []
    for name in SHEETS:
        ids = [r["id"] for r in sheet(rows, name)]
        errs += [f"{FILES[name][0]}: duplicate id {i}" for i, n in Counter(ids).items() if n > 1]
        errs += [f"{FILES[name][0]}: a row has no {FILES[name][1][0]}" for i in ids if not i]
    levels = [r["id"] for r in sheet(rows, "Difficulty")]
    if tuple(levels) != DIFFICULTIES:
        errs.append(f"difficulty.csv: levels should be {DIFFICULTIES}, got {levels}")
    scen = {r["id"]: r for r in sheet(rows, "Scenarios")}
    users = {r["id"]: r for r in sheet(rows, "Users")}
    for c in conversations(rows):
        qs = c["questions"]
        if [int(q["turn"]) for q in qs] != list(range(1, len(qs) + 1)):
            errs.append(f"{c['conversation_id']}: turns are not 1..{len(qs)}")
        for q in qs:
            qid = q["id"]
            if qid != f"{q['scenario_id']}-{q['conversation_id']}-T{q['turn']}":
                errs.append(f"{qid}: id should be <scenario_id>-<conversation_id>-T<turn>")
            if q["scenario_id"] != c["scenario_id"] or q["user"] != c["user"]:
                errs.append(f"{qid}: scenario and user must be the same for the whole conversation")
            s = scen.get(q["scenario_id"])
            if not s:
                errs.append(f"{qid}: unknown scenario {q['scenario_id']}")
            elif (q["scenario"], q["category_group"]) != (s["scenario"], s["category_group"]):
                errs.append(f"{qid}: scenario name / category group differ from scenarios.csv")
            if q["user"] not in users:
                errs.append(f"{qid}: unknown user {q['user']}")
            if q["difficulty"] not in DIFFICULTIES:
                errs.append(f"{qid}: difficulty {q['difficulty']!r} is not one of {DIFFICULTIES}")
            if q["expected_response_type"] not in RESPONSE_TYPES:
                errs.append(f"{qid}: unknown response type {q['expected_response_type']!r}")
            try:
                route_options(q["expected_route"])
            except KeyError as e:
                errs.append(f"{qid}: unknown specialist {e} in route {q['expected_route']!r}")
            if q["depends_on_previous"] not in ("Yes", "No") or (q["turn"] == "1" and q["depends_on_previous"] != "No"):
                errs.append(f"{qid}: depends_on_previous must be Yes/No (No on turn 1)")
            for col in ("question", "what_it_tests", "expected_behaviour", "expected_sources", "must_not"):
                if not q[col]:
                    errs.append(f"{qid}: {col} is empty")
            if q["difficulty"] == "Very easy":
                if not q["expected_output"]:
                    errs.append(f"{qid}: Very easy questions need an expected_output")
                if q["depends_on_previous"] != "No":
                    errs.append(f"{qid}: a Very easy question must not depend on earlier turns")
            elif q["expected_output"]:
                errs.append(f"{qid}: expected_output is only kept for Very easy questions")
            for a in filter(None, (x.strip() for x in q["attachments"].split(";"))):
                if not (EVAL_DIR / a).is_file():
                    errs.append(f"{qid}: attachment {a} not found under eval/")
    return errs


# ===================================================================================== ground truth
_NUM_SEP = re.compile(r"(?<=\d),(?=\d{3}\b)")


def _norm_text(s: str) -> str:
    s = s.replace("−", "-").replace("–", "-").replace("$", "").replace(" ", " ")
    return _NUM_SEP.sub("", s)


def _num_str(v: float) -> str:
    v = abs(float(v))
    return str(int(v)) if v == int(v) else f"{v:.6f}".rstrip("0").rstrip(".")


def _appears(value, text: str) -> bool:
    import datetime as dt
    if value is None:
        return True
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()[:10] in text
    if isinstance(value, str):
        return value.lower() in text.lower()
    num = _num_str(value)
    tail = r"0*(?!\d)" if "." in num else r"(?![\d])"
    return re.search(r"(?<![\d.])" + re.escape(num) + tail, _norm_text(text)) is not None


def _duckdb():
    import duckdb
    con = duckdb.connect()
    for f in sorted((PACK / "data").glob("*.csv")):
        con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_csv_auto('{f}')")
    return con


def _model(name: str):
    """A model of the pack's reference host, by its key."""
    sys.path.insert(0, str(PACK))
    from model_host import server
    return server.models()[name]


def check_ground_truth(rows: list[dict], verbose: bool = False) -> list[str]:
    """Re-derive the facts of every Very easy question and confirm expected_output states them."""
    errs: list[str] = []
    con, models = None, {}
    for q in sheet(rows, "Questions"):
        chk, out, qid = q["ground_truth_check"], q["expected_output"], q["id"]
        if not chk:
            continue
        kind, _, body = chk.partition(":")
        kind, body = kind.strip(), body.strip()
        try:
            if kind == "sql":
                con = con or _duckdb()
                cur = con.execute(body)
                cols = [d[0] for d in cur.description]
                values = [(c, v) for row in cur.fetchall() for c, v in zip(cols, row)]
            elif kind == "model":
                spec = json.loads(body)
                m = models.get(spec["model"]) or models.setdefault(spec["model"], _model(spec["model"]))
                summary = m.predict(spec["inputs"]).summary
                values = [(f, summary[f]) for f in spec["fields"]]
            elif kind == "text":
                path, *phrases = [p.strip() for p in body.split("|")]
                norm = lambda s: re.sub(r"\s+", " ", s.replace("**", "")).lower()  # noqa: E731
                doc = norm((PACK / path).read_text(encoding="utf-8"))
                values = []
                errs += [f"{qid}: phrase not found in {path}: {p!r}" for p in phrases if norm(p) not in doc]
            else:
                errs.append(f"{qid}: unknown ground_truth_check kind {kind!r}")
                continue
        except Exception as e:  # noqa: BLE001
            errs.append(f"{qid}: ground truth failed to run: {type(e).__name__}: {e}")
            continue
        missing = [f"{c}={v}" for c, v in values if not _appears(v, out)]
        if missing:
            errs.append(f"{qid}: expected_output does not state {', '.join(missing)}")
        elif verbose:
            print(f"  ok {qid}: {', '.join(f'{c}={v}' for c, v in values) or kind}")
    return errs


# ===================================================================================== summary
def summary(rows: list[dict]) -> str:
    qs = sheet(rows, "Questions")
    convs = conversations(rows)
    lines = [f"{len(sheet(rows, 'Scenarios'))} scenarios, {len(convs)} conversations, {len(qs)} questions", ""]
    lines.append("By difficulty: " + ", ".join(f"{d} {sum(q['difficulty'] == d for q in qs)}" for d in DIFFICULTIES))
    lines.append("By user: " + ", ".join(f"{u} {n}" for u, n in Counter(q["user"] for q in qs).items()))
    lines.append("By response type: " + ", ".join(f"{t} {n}" for t, n in Counter(q["expected_response_type"]
                                                                                  for q in qs).most_common()))
    lines += ["", "Category group / scenario                                   Qs  VE  E  M  D  VD"]
    by = defaultdict(list)
    for q in qs:
        by[q["scenario_id"]].append(q)
    for s in sheet(rows, "Scenarios"):
        items = by.get(s["id"], [])
        counts = "  ".join(f"{sum(q['difficulty'] == d for q in items):>2}" for d in DIFFICULTIES)
        lines.append(f"{s['id']} {(s['category_group'] + ' / ' + s['scenario'])[:52]:<52} {len(items):>3} {counts}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="validate the structure and re-compute the ground truth")
    ap.add_argument("--summary", action="store_true", help="print coverage by difficulty, scenario and user")
    ap.add_argument("-v", "--verbose", action="store_true", help="print each ground-truth check that passes")
    a = ap.parse_args()
    rows = read()
    rc = 0
    if a.check or not a.summary:
        errs = validate(rows)
        errs += check_ground_truth(rows, a.verbose)
        n_gt = sum(1 for q in sheet(rows, "Questions") if q["ground_truth_check"])
        for e in errs:
            print("ERROR", e)
        print(f"{'FAILED' if errs else 'OK'}: {len(errs)} problem(s); {n_gt} ground-truth checks run")
        rc = 1 if errs else 0
    if a.summary:
        print(summary(rows))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
