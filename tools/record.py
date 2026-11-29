#!/usr/bin/env python3
"""记录单页状态（原子写 STATE.json）。"""

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--status", required=True,
                    choices=["todo", "working", "done", "blocked", "skipped"])
    ap.add_argument("--score", type=float)
    ap.add_argument("--rounds", type=int)
    ap.add_argument("--note", default="")
    args = ap.parse_args()

    path = Path(args.workdir) / "STATE.json"
    state = json.loads(path.read_text())
    page = next((p for p in state["pages"] if p["page"] == args.page), None)
    if page is None:
        raise SystemExit(f"没有第 {args.page} 页")

    page["status"] = args.status
    if args.score is not None:
        page["score"] = args.score
    if args.rounds is not None:
        page["rounds"] = args.rounds
    if args.note:
        page["note"] = args.note
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state["updated"] = now
    state["history"].append({"page": args.page, "status": args.status,
                             "score": args.score, "at": now})
    state["history"] = state["history"][-200:]

    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    os.replace(tmp, path)

    counts = {}
    for p in state["pages"]:
        counts[p["status"]] = counts.get(p["status"], 0) + 1
    print(json.dumps({"page": args.page, "status": args.status,
                      "counts": counts, "total": state["page_count"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
