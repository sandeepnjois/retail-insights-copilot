"""
Eval dashboard: one self-contained HTML page over every regression run tracked in MLflow.

    make eval-dashboard                        # = cd BE && uv run python ../eval/dashboard.py --open
    cd BE && uv run python ../eval/dashboard.py --campaign very-easy-accuracy

For each run it shows what the run covered (difficulty levels / filters, graded vs asked turns), the three
headline metrics (accuracy, cost per question, latency p50) and their sub-metrics, the code and prompt versions,
and a link to the run in MLflow. Runs that share a `--campaign` tag are numbered as iterations (Run 1, Run 2, ...)
and charted as a trend; the question grid shows each question's result in every run of the campaign, so a fix
that helps one question and breaks another is visible at a glance.

The page is written to eval/runs/dashboard.html (git-ignored with the rest of eval/runs) and is also logged as
an artifact of each eval run by run_regression.py. Source of truth stays MLflow; this page only reads it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import sys
import tempfile
import webbrowser
from pathlib import Path

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

HERE = Path(__file__).resolve().parent
RUNS_DIR = HERE / "runs"
DEFAULT_OUT = RUNS_DIR / "dashboard.html"

METRICS = ["accuracy", "pass_rate", "partial_rate", "correctness", "grounding", "route_accuracy", "format_accuracy",
           "cost_per_question_usd", "cost_total_usd", "judge_cost_usd", "latency_p50_s", "latency_p95_s",
           "ttft_p50_s", "safety_violations", "scope_leaks", "turn_errors", "judge_errors", "sql_errors",
           "questions", "llm_calls_per_question", "input_tokens_per_question", "vs_baseline/regressions",
           "vs_baseline/improvements"]
PARAMS = ["eval_scope", "difficulty_levels", "turns_asked", "questions", "models_used", "chat_model", "judge_model",
          "prompts", "git_sha", "git_dirty", "git_branch", "dataset_version", "concurrency", "filters"]


def tracking_uri() -> tuple[str | None, str]:
    try:
        from retail_insights_copilot.config import settings
        s = settings()
        return s.mlflow_tracking_uri, (s.mlflow_ui_url or s.mlflow_tracking_uri or "").rstrip("/")
    except Exception:  # noqa: BLE001 - run outside the app's environment
        uri = os.getenv("MLFLOW_TRACKING_URI")
        return uri, (uri or "").rstrip("/")


def question_results(client, run) -> dict[str, list]:
    """{question_id: [result, score]} from the local copy of the run, else from the MLflow artifact."""
    local = RUNS_DIR / run.info.run_name / "results.json"
    rows = None
    if local.exists():
        try:
            rows = json.loads(local.read_text())
        except ValueError:
            rows = None
    if rows is None:
        try:
            with tempfile.TemporaryDirectory() as d:
                p = client.download_artifacts(run.info.run_id, "results.json", d)
                rows = json.loads(Path(p).read_text())
        except Exception:  # noqa: BLE001 - an unfinished run has no results
            return {}
    return {r["question_id"]: [r.get("result"), r.get("score"), r.get("failure_category"),
                               (r.get("question") or "")[:160]] for r in rows}


def collect(campaign: str | None) -> tuple[list[dict], str]:
    import mlflow
    from mlflow import MlflowClient

    uri, ui = tracking_uri()
    if not uri:
        raise SystemExit("MLFLOW_TRACKING_URI is not set")
    mlflow.set_tracking_uri(uri)
    client = MlflowClient()
    exps = client.search_experiments(filter_string="tags.eval_type = 'regression'", max_results=1000)
    if not exps:
        return [], ui
    flt = "tags.eval_type = 'regression'" + (f" and tags.campaign = '{campaign}'" if campaign else "")
    runs = client.search_runs([e.experiment_id for e in exps], filter_string=flt,
                              order_by=["attributes.start_time ASC"], max_results=500)
    out = []
    for r in runs:
        m, p, t = r.data.metrics, r.data.params, r.data.tags
        out.append({
            "run_id": r.info.run_id, "name": r.info.run_name, "status": r.info.status,
            "experiment_id": r.info.experiment_id,
            "started": dt.datetime.fromtimestamp(r.info.start_time / 1000).strftime("%Y-%m-%d %H:%M"),
            "campaign": t.get("campaign") or "", "notes": t.get("mlflow.note.content") or "",
            "rejudged_from": t.get("rejudged_from") or "",
            "scope": t.get("eval_scope") or p.get("eval_scope") or legacy_scope(p),
            "metrics": {k: m.get(k) for k in METRICS if m.get(k) is not None},
            "failures": {k.split("/", 1)[1]: v for k, v in m.items() if k.startswith("failures_by_category/")},
            "by_difficulty": {k.split("/", 1)[1]: v for k, v in m.items() if k.startswith("accuracy_by_difficulty/")},
            "params": {k: p.get(k) for k in PARAMS if p.get(k) is not None},
            "url": f"{ui}/#/experiments/{r.info.experiment_id}/runs/{r.info.run_id}",
            "questions": question_results(client, r) if r.info.status == "FINISHED" else {},
        })
    return out, ui


def legacy_scope(p: dict) -> str:
    """Runs logged before eval_scope existed: describe them from their filters."""
    try:
        f = json.loads(p.get("filters") or "{}")
    except ValueError:
        f = {}
    return (", ".join(f"{k}={v}" for k, v in f.items()) or "full set") + f" · {p.get('questions', '?')} graded"


def render(runs: list[dict], campaign: str | None, mlflow_ui: str) -> str:
    data = json.dumps({"runs": runs, "campaign": campaign or "", "mlflow": mlflow_ui,
                       "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}, default=str)
    # the JSON sits in a <script type="application/json"> block: close tags inside strings must not end it
    data = data.replace("</", "<\\/")
    return TEMPLATE.replace("__DATA__", data).replace("__TITLE__", html.escape(
        f"Eval dashboard{' · ' + campaign if campaign else ''}"))


def build(campaign: str | None = None, out: Path = DEFAULT_OUT) -> Path:
    runs, ui = collect(campaign)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(runs, campaign, ui), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--campaign", help="only runs tagged with this campaign (default: all eval runs; the page "
                                       "lets you pick a campaign)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output file (default {DEFAULT_OUT})")
    ap.add_argument("--open", action="store_true", help="open the page in the browser")
    a = ap.parse_args()
    path = build(a.campaign, a.out)
    print(f"Dashboard: {path}")
    if a.open:
        webbrowser.open(path.as_uri())
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root {
  color-scheme: light;
  --page: #f9f9f9; --surface: #ffffff; --ink: #191919; --ink-2: #666666; --grid: #e7e7e7; --axis: #c2c2c2;
  --border: rgba(11,11,11,0.10); --series: #257de0; --series-wash: rgba(37,125,224,0.10);
  --good: #0aac23; --warn: #fbb315; --bad: #dc3c3d; --good-text: #006c10; --bad-text: #b42828;
  --na: #efefef;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --page: #0b0b0b; --surface: #191919; --ink: #efefef; --ink-2: #9c9c9c; --grid: #303030; --axis: #474747;
    --border: rgba(255,255,255,0.10); --series: #338ced; --series-wash: rgba(51,140,237,0.16);
    --good-text: #53c556; --bad-text: #eb6263; --na: #383838;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
       font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1280px; margin: 0 auto; padding: 28px 24px 64px; }
header { display: flex; flex-wrap: wrap; align-items: end; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
h1 { font-size: 22px; margin: 0 0 4px; font-weight: 650; }
h2 { font-size: 15px; margin: 32px 0 10px; font-weight: 650; }
.sub { color: var(--ink-2); font-size: 13px; }
select { font: inherit; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border);
         background: var(--surface); color: var(--ink); }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
.tile .label { color: var(--ink-2); font-size: 12.5px; }
.tile .value { font-size: 28px; font-weight: 650; margin: 2px 0; }
.tile .delta { font-size: 12.5px; }
.up { color: var(--good-text); } .down { color: var(--bad-text); } .flat { color: var(--ink-2); }
.charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 12px; }
.chart h3 { margin: 0 0 2px; font-size: 13.5px; font-weight: 600; }
.chart .hint { color: var(--ink-2); font-size: 12px; margin-bottom: 6px; }
svg text { fill: var(--ink-2); font-size: 11px; font-variant-numeric: tabular-nums; }
.tip { position: fixed; pointer-events: none; background: var(--surface); color: var(--ink); border: 1px solid var(--border);
       border-radius: 8px; padding: 8px 10px; font-size: 12.5px; box-shadow: 0 4px 16px rgba(0,0,0,.12);
       max-width: 360px; display: none; z-index: 10; }
.tip strong { font-size: 14px; }
.tablewrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 12.5px; }
th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--grid); vertical-align: top; }
th { color: var(--ink-2); font-weight: 600; white-space: nowrap; position: sticky; top: 0; background: var(--surface); }
td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
td.scope { min-width: 220px; } td.nowrap { white-space: nowrap; }
td.notes { min-width: 380px; color: var(--ink-2); }
td.notes div { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
a { color: var(--series); text-decoration: none; } a:hover { text-decoration: underline; }
.pill { display: inline-block; padding: 1px 8px; border-radius: 999px; background: var(--series-wash); font-size: 11.5px; white-space: nowrap; }
.grid td.cell { text-align: center; padding: 4px; width: 64px; }
.res { display: inline-block; min-width: 52px; border-radius: 6px; padding: 2px 6px; font-size: 11.5px; font-weight: 600; }
.res.Pass { background: var(--good); color: #fff; } .res.Partial { background: var(--warn); color: #0b0b0b; }
.res.Fail { background: var(--bad); color: #fff; } .res.na { background: var(--na); color: var(--ink-2); font-weight: 400; }
.qtext { color: var(--ink-2); max-width: 520px; }
.legend { display: flex; gap: 14px; font-size: 12px; color: var(--ink-2); margin: 4px 0 8px; flex-wrap: wrap; }
.empty { color: var(--ink-2); padding: 24px; text-align: center; }
.controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
label.chk { font-size: 12.5px; color: var(--ink-2); display: flex; gap: 6px; align-items: center; }
</style>
</head>
<body>
<main>
  <header>
    <div>
      <h1>Eval dashboard</h1>
      <div class="sub" id="subtitle"></div>
    </div>
    <div class="controls">
      <label class="sub" for="campaign">Campaign</label>
      <select id="campaign"></select>
    </div>
  </header>
  <section class="tiles" id="tiles"></section>
  <h2>Iterations</h2>
  <section class="charts" id="charts"></section>
  <h2>Runs</h2>
  <section class="card tablewrap"><table id="runs"></table></section>
  <h2>Questions across runs</h2>
  <div class="controls">
    <label class="chk"><input type="checkbox" id="changedOnly"> only questions whose result changed or never passed</label>
  </div>
  <div class="legend"><span><span class="res Pass">✓ Pass</span></span><span><span class="res Partial">~ Partial</span></span>
    <span><span class="res Fail">✗ Fail</span></span><span><span class="res na">not asked</span></span></div>
  <section class="card tablewrap"><table class="grid" id="grid"></table></section>
</main>
<div class="tip" id="tip"></div>
<script type="application/json" id="data">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById("data").textContent);
const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) { if (k === "class") n.className = v; else n.setAttribute(k, v); }
  for (const k of kids) n.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return n;
};
const fmt = {
  pct: (v) => v == null ? "–" : v.toFixed(1),
  usd: (v) => v == null ? "–" : "$" + v.toFixed(4),
  usd2: (v) => v == null ? "–" : "$" + v.toFixed(2),
  s: (v) => v == null ? "–" : v.toFixed(1) + "s",
  n: (v) => v == null ? "–" : String(Math.round(v)),
  r: (v) => v == null ? "–" : v.toFixed(2),
};

// ---------- campaign picker
const campaigns = [...new Set(D.runs.map((r) => r.campaign).filter(Boolean))];
const sel = $("campaign");
const lastCampaign = [...D.runs].reverse().find((r) => r.campaign)?.campaign;
for (const c of campaigns) sel.append(el("option", { value: c }, c));
sel.append(el("option", { value: "" }, "All runs"));
sel.value = D.campaign || lastCampaign || "";
sel.addEventListener("change", draw);
$("changedOnly").addEventListener("change", draw);

const tip = $("tip");
function showTip(e, nodes) {
  tip.replaceChildren(...nodes);
  tip.style.display = "block";
  const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  const y = Math.min(e.clientY + 14, window.innerHeight - tip.offsetHeight - 8);
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
const hideTip = () => { tip.style.display = "none"; };

function selected() {
  const rs = D.runs.filter((r) => !sel.value || r.campaign === sel.value);
  return rs.map((r, i) => ({ ...r, label: "Run " + (i + 1) }));
}

// ---------- tiles: latest run vs the first run of the selection
function tiles(rs) {
  const box = $("tiles"); box.replaceChildren();
  const done = rs.filter((r) => r.metrics.accuracy != null);
  if (!done.length) { box.append(el("div", { class: "card empty" }, "No finished runs yet.")); return; }
  const last = done[done.length - 1], first = done[0];
  const specs = [
    ["Accuracy (0-100)", "accuracy", fmt.pct, true],
    ["Pass rate %", "pass_rate", fmt.pct, true],
    ["Cost per question", "cost_per_question_usd", fmt.usd, false],
    ["Latency p50", "latency_p50_s", fmt.s, false],
  ];
  for (const [label, key, f, higherBetter] of specs) {
    const v = last.metrics[key], v0 = first.metrics[key];
    let delta = el("div", { class: "delta flat" }, done.length > 1 ? "no change vs " + first.label : last.label);
    if (done.length > 1 && v != null && v0 != null && Math.abs(v - v0) > 1e-9) {
      const better = higherBetter ? v > v0 : v < v0;
      const sign = v > v0 ? "+" : "−";
      const mag = key.includes("usd") ? "$" + Math.abs(v - v0).toFixed(4) : key.endsWith("_s") ? Math.abs(v - v0).toFixed(1) + "s" : Math.abs(v - v0).toFixed(1);
      delta = el("div", { class: "delta " + (better ? "up" : "down") }, (v > v0 ? "▲ " : "▼ ") + sign + mag + " vs " + first.label + (better ? " (better)" : " (worse)"));
    }
    box.append(el("div", { class: "card tile" }, el("div", { class: "label" }, label + " · " + last.label),
                  el("div", { class: "value" }, f(v)), delta));
  }
}

// ---------- one line chart per headline metric (single series, so no legend: the title names it)
function lineChart(rs, key, title, hint, f) {
  const W = 400, H = 190, m = { l: 60, r: 16, t: 14, b: 30 };
  const pts = rs.map((r, i) => ({ i, r, v: r.metrics[key] })).filter((p) => p.v != null);
  const card = el("div", { class: "card chart" }, el("h3", {}, title), el("div", { class: "hint" }, hint));
  if (!pts.length) { card.append(el("div", { class: "empty" }, "no data")); return card; }
  const NS = "http://www.w3.org/2000/svg";
  const s = (tag, a = {}) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(a)) n.setAttribute(k, v); return n; };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": title });
  const vals = pts.map((p) => p.v);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (key === "accuracy" || key === "pass_rate") { lo = Math.max(0, Math.min(lo, 100) - 10); hi = 100; }
  else { lo = 0; hi = hi * 1.15 || 1; }
  const n = Math.max(rs.length - 1, 1);
  const X = (i) => m.l + (rs.length === 1 ? (W - m.l - m.r) / 2 : (i / n) * (W - m.l - m.r));
  const Y = (v) => m.t + (1 - (v - lo) / (hi - lo || 1)) * (H - m.t - m.b);
  for (let k = 0; k <= 4; k++) {
    const v = lo + (k / 4) * (hi - lo), y = Y(v);
    svg.append(s("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, stroke: "var(--grid)", "stroke-width": 1 }));
    const t = s("text", { x: m.l - 6, y: y + 3.5, "text-anchor": "end" }); t.textContent = f(v); svg.append(t);
  }
  svg.append(s("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, stroke: "var(--axis)" }));
  rs.forEach((r, i) => { const t = s("text", { x: X(i), y: H - m.b + 16, "text-anchor": "middle" }); t.textContent = r.label; svg.append(t); });
  if (pts.length > 1) {
    svg.append(s("path", { d: pts.map((p, k) => (k ? "L" : "M") + X(p.i) + "," + Y(p.v)).join(""),
                           fill: "none", stroke: "var(--series)", "stroke-width": 2, "stroke-linejoin": "round" }));
  }
  const cross = s("line", { y1: m.t, y2: H - m.b, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" });
  svg.append(cross);
  for (const p of pts) svg.append(s("circle", { cx: X(p.i), cy: Y(p.v), r: 4.5, fill: "var(--series)", stroke: "var(--surface)", "stroke-width": 2 }));
  const lastP = pts[pts.length - 1];
  const lab = s("text", { x: X(lastP.i), y: Y(lastP.v) - 10, "text-anchor": pts.length > 1 ? "end" : "middle", style: "fill: var(--ink); font-weight: 600" });
  lab.textContent = f(lastP.v); svg.append(lab);
  const hit = s("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  hit.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const xv = (e.clientX - box.left) * (W / box.width);
    const p = pts.reduce((a, b) => Math.abs(X(b.i) - xv) < Math.abs(X(a.i) - xv) ? b : a);
    cross.setAttribute("x1", X(p.i)); cross.setAttribute("x2", X(p.i)); cross.setAttribute("visibility", "visible");
    showTip(e, [el("strong", {}, f(p.v)), el("div", {}, title), el("div", { class: "sub" }, p.r.label + " · " + p.r.name),
                el("div", { class: "sub" }, p.r.scope)]);
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  svg.append(hit);
  card.append(svg);
  return card;
}

function charts(rs) {
  const box = $("charts"); box.replaceChildren(
    lineChart(rs, "accuracy", "Accuracy", "0-100, higher is better", fmt.pct),
    lineChart(rs, "cost_per_question_usd", "Cost per question", "USD, all agents, lower is better", fmt.usd),
    lineChart(rs, "latency_p50_s", "Latency p50", "question to complete answer, lower is better", fmt.s));
}

// ---------- runs table
function runsTable(rs) {
  const t = $("runs"); t.replaceChildren();
  const cols = [["Run", null], ["Name", null], ["Started", null], ["What it covered", null], ["Accuracy", "num"],
    ["Pass %", "num"], ["Partial %", "num"], ["Correct.", "num"], ["Route", "num"], ["Violations", "num"],
    ["Turn errors", "num"], ["Cost / q", "num"], ["Cost total", "num"], ["Latency p50", "num"], ["p95", "num"],
    ["vs prev: fixed / broke", "num"], ["Git", null], ["Model", null], ["Notes", null]];
  t.append(el("thead", {}, el("tr", {}, ...cols.map(([c]) => el("th", {}, c)))));
  const body = el("tbody");
  rs.forEach((r, i) => {
    const M = r.metrics, P = r.params, prev = rs[i - 1];
    let moved = "–";
    if (prev && Object.keys(prev.questions).length && Object.keys(r.questions).length) {
      let fixed = 0, broke = 0;
      for (const [q, [res]] of Object.entries(r.questions)) {
        const b = prev.questions[q]; if (!b) continue;
        if (res === "Pass" && b[0] !== "Pass") fixed++;
        if (res !== "Pass" && b[0] === "Pass") broke++;
      }
      moved = fixed + " / " + broke;
    }
    const name = el("a", { href: r.url, target: "_blank", rel: "noopener" }, r.name);
    const cells = [el("span", { class: "pill" }, r.label), name, r.started,
      [r.scope, r.status !== "FINISHED" ? " · " + r.status : "", r.rejudged_from ? " · re-judged" : ""].join(""),
      fmt.pct(M.accuracy), fmt.pct(M.pass_rate), fmt.pct(M.partial_rate), fmt.r(M.correctness), fmt.r(M.route_accuracy),
      fmt.n(M.safety_violations), fmt.n(M.turn_errors), fmt.usd(M.cost_per_question_usd), fmt.usd2(M.cost_total_usd),
      fmt.s(M.latency_p50_s), fmt.s(M.latency_p95_s), moved,
      (P.git_sha || "") + (P.git_dirty === "True" ? "+dirty" : ""), P.chat_model || P.models_used || "",
      el("div", { title: r.notes }, r.notes)];
    body.append(el("tr", {}, ...cells.map((c, k) => el("td", { class: cols[k][1] || (k === 3 ? "scope" : k === 18 ? "notes" : k <= 2 ? "nowrap" : "") }, c))));
  });
  t.append(body);
}

// ---------- question x run grid
function grid(rs) {
  const t = $("grid"); t.replaceChildren();
  const withQ = rs.filter((r) => Object.keys(r.questions).length);
  if (!withQ.length) { t.append(el("tr", {}, el("td", { class: "empty" }, "No per-question results yet."))); return; }
  const qids = [...new Set(withQ.flatMap((r) => Object.keys(r.questions)))].sort();
  const text = {};
  for (const r of withQ) for (const [q, v] of Object.entries(r.questions)) text[q] = text[q] || v[3];
  const changedOnly = $("changedOnly").checked;
  t.append(el("thead", {}, el("tr", {}, el("th", {}, "Question"), el("th", {}, ""),
    ...withQ.map((r) => el("th", { title: r.name }, r.label)))));
  const body = el("tbody");
  let shown = 0;
  for (const q of qids) {
    const res = withQ.map((r) => r.questions[q]?.[0]);
    const seen = res.filter(Boolean);
    if (changedOnly && seen.every((x) => x === "Pass")) continue;
    shown++;
    const cells = withQ.map((r) => {
      const v = r.questions[q];
      if (!v) return el("td", { class: "cell" }, el("span", { class: "res na" }, "–"));
      const [result, score, cat] = v;
      const mark = { Pass: "✓", Partial: "~", Fail: "✗" }[result] || "?";
      const span = el("span", { class: "res " + (result || "na"), tabindex: "0" }, mark + " " + (score == null ? "" : score.toFixed(2)));
      const tipNodes = () => [el("strong", {}, result + (score == null ? "" : " · " + score.toFixed(2))),
        el("div", {}, q + " · " + r.label), el("div", { class: "sub" }, cat && cat !== "none" ? "failure: " + cat : "")];
      span.addEventListener("pointermove", (e) => showTip(e, tipNodes()));
      span.addEventListener("pointerleave", hideTip);
      return el("td", { class: "cell" }, span);
    });
    body.append(el("tr", {}, el("td", {}, q), el("td", { class: "qtext" }, text[q] || ""), ...cells));
  }
  if (!shown) body.append(el("tr", {}, el("td", { class: "empty", colspan: String(withQ.length + 2) }, "Every question passed in every run.")));
  t.append(body);
}

function draw() {
  const rs = selected();
  $("subtitle").textContent = (sel.value ? "Campaign " + sel.value + " · " : "All eval runs · ") + rs.length +
    " run(s) · generated " + D.generated + " from MLflow";
  tiles(rs); charts(rs); runsTable(rs); grid(rs);
}
draw();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
