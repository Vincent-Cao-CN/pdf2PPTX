#!/usr/bin/env python3
"""输出下一批要做的页面（只读，输出很小，适合调度会话直接读）。"""

import argparse
import json
from pathlib import Path


def load(workdir):
    return json.loads((Path(workdir) / "STATE.json").read_text())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--size", type=int, default=None)
    ap.add_argument("--include-working", action="store_true")
    args = ap.parse_args()

    state = load(args.workdir)
    size = args.size or state.get("batch_size", 2)
    want = {"todo"} | ({"working"} if args.include_working else set())
    batch = [p for p in state["pages"] if p["status"] in want][:size]
    counts = {}
    for p in state["pages"]:
        counts[p["status"]] = counts.get(p["status"], 0) + 1

    print(json.dumps({
        "workdir": state["workdir"],
        "slide": state["slide"]["ratio"],
        "total": state["page_count"],
        "counts": counts,
        "remaining": counts.get("todo", 0),
        "batch": [{
            "page": p["page"],
            "src": str(Path(state["workdir"]) / p["src"]),
            "module": str(Path(state["workdir"]) / p["module"]),
            "aspect": p["aspect"],
            "bbox": p["bbox"],
        } for p in batch],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
