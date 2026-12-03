"""Terminal client for the chat API: send a message and watch the SSE stream (agents in action).

  uv run python scripts/chat_cli.py --user <username> "<question>"
  uv run python scripts/chat_cli.py --conversation <id> "And what should I do about it?"   # follow-up
  uv run python scripts/chat_cli.py --json ...   # print the final answer event as JSON (for tests)
"""

from __future__ import annotations

import argparse
import json
import signal
import threading
import sys
import time

import httpx

from insights_copilot.usecase import usecase
from insights_copilot.config import settings

DIM, BOLD, RST = "\033[2m", "\033[1m", "\033[0m"
COL = {"copilot": "\033[34m", "data_analyst": "\033[33m", "knowledge_advisor": "\033[32m"}


def events(resp: httpx.Response):
    event, data = None, []
    for line in resp.iter_lines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
        elif not line and event:
            yield event, json.loads("\n".join(data) or "{}")
            event, data = None, []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("message")
    ap.add_argument("--user", default=None, help="username (default: the use-case pack's dev.user)")
    ap.add_argument("--conversation")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--stop-after", type=float, metavar="SECONDS",
                    help="press Stop after this many seconds (Ctrl-C also stops the answer; a second Ctrl-C quits)")
    ap.add_argument("--cache", choices=["use", "refresh", "off"], default="use",
                    help="answer cache for a chat's first question: use (default), refresh (answer anew), off")
    a = ap.parse_args()
    base = f"http://127.0.0.1:{settings().api_port}/api"
    from insights_copilot.accounts.repository import mint_session_sync
    from insights_copilot.accounts.router import COOKIE

    a.user = a.user or (usecase().raw.get("dev") or {}).get("user")
    if not a.user:
        raise SystemExit("Pass --user (the use-case pack sets no dev.user).")
    cookies = {COOKIE: mint_session_sync(a.user, purpose="chat_cli")}   # local only: needs database access
    with httpx.Client(timeout=httpx.Timeout(300, connect=5), cookies=cookies) as c:
        cid = a.conversation or c.post(f"{base}/conversations", json={}).raise_for_status().json()["conversation_id"]
        print(f"{DIM}conversation {cid}  user {a.user}{RST}\n{BOLD}You:{RST} {a.message}\n")

        def stop(*_) -> None:          # the Stop button: the turn ends with `turn.cancelled`, the stream with `done`
            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGINT, signal.default_int_handler)   # a second Ctrl-C quits
            r = httpx.post(f"{base}/conversations/{cid}/stop", cookies=cookies, timeout=10)
            print(f"\n{DIM}stop requested: HTTP {r.status_code} {r.text[:120]}{RST}")

        signal.signal(signal.SIGINT, stop)
        if a.stop_after:
            threading.Timer(a.stop_after, stop).start()
        t0, answer, final = time.time(), "", None
        with c.stream("POST", f"{base}/conversations/{cid}/messages", json={"content": a.message, "cache": a.cache}) as r:
            if r.status_code != 200:
                print(f"HTTP {r.status_code}: {r.read().decode()}")
                return 1
            for ev, d in events(r):
                if ev == "turn.started":
                    ctx = d["context"]
                    print(f"{DIM}context: {ctx['messages']} previous messages from {ctx['source']}{RST}")
                elif ev == "agent.step":
                    ind = "    " if d.get("parent_id") else "  "
                    mark = {"running": "…", "done": "✓", "error": "✗"}[d["status"]]
                    extra = f"  → {', '.join(d['source_ids'])}" if d.get("source_ids") else ""
                    print(f"{ind}{COL.get(d['agent'], '')}{mark} [{d['agent']}] {d['label']}{RST}{DIM}{extra}{RST}")
                elif ev == "chart":
                    ch = d["chart"]
                    print(f"  \033[35m▤ chart {ch['id']} (Vega-Lite) from {ch.get('source_ids')}: {ch['title']}\033[0m")
                elif ev == "file":
                    f = d["file"]
                    print(f"  \033[36m⬇ file {f['filename']} ({f['format'].upper()}, {f['size_bytes']:,} bytes)"
                          f" {f.get('meta') or ''}\033[0m")
                elif ev == "answer.delta":
                    if not answer:
                        print(f"\n{BOLD}Copilot:{RST} ", end="")
                    answer += d["text"]
                    print(d["text"], end="", flush=True)
                elif ev == "answer.reset":
                    if answer:
                        print(f"\n{DIM}(preamble discarded){RST}")
                    answer = ""
                elif ev == "answer.completed":
                    final = d["message"]
                    if cache := (final.get("metadata") or {}).get("cache"):
                        print(f"\n{DIM}answer cache: reused the answer from {cache['cached_at'][:16]} "
                              f"(similarity {cache['similarity']}){RST}")
                elif ev == "turn.cancelled":
                    final = d["message"]
                    print(f"\n{BOLD}(stopped){RST} {DIM}saved as {final['status']} after "
                          f"{(final.get('metadata') or {}).get('stopped', {}).get('after_ms')} ms{RST}")
                elif ev == "conversation.title":
                    print(f"\n{DIM}title: {d['title']}{RST}", end="")
                elif ev == "error":
                    print(f"\nERROR: {d}")
        print()
        if final:
            cites = [b for b in final["content"] if b["type"] == "citation"]
            print(f"\n{BOLD}Sources{RST} ({time.time() - t0:.1f}s, {final.get('input_tokens')}/{final.get('output_tokens')} tokens)")
            for ci in cites:
                where = ci.get("heading_path") or ", ".join(ci.get("tables", []))
                print(f"  [{ci['id']}]{'' if ci.get('cited') else ' (not cited)'} {ci['title']}  {DIM}{where}{RST}")
            if a.json:
                print(json.dumps({"conversation_id": cid, "message": final}, default=str))
        return 0 if final else 1


if __name__ == "__main__":
    sys.exit(main())
