#!/usr/bin/env python3
"""生成缩略图墙（族分类用）。

按 STATE.json 里的 hires 图批量出小图，供 scout 子会话一次扫完全册、
判断「模板族 / 是否含微型图表 / 最小字号档」。

用法：
  python3 tools/thumbs.py --workdir W [--width 300] [--out thumbs300]
"""

import argparse
import json
from pathlib import Path

from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--width", type=int, default=300)
    ap.add_argument("--out", default="thumbs300")
    ap.add_argument("--quality", type=int, default=72)
    a = ap.parse_args()

    w = Path(a.workdir)
    state = json.loads((w / "STATE.json").read_text())
    dst = w / a.out
    dst.mkdir(exist_ok=True)

    for p in state["pages"]:
        src = w / p["hires"]
        out = dst / (Path(p["hires"]).stem + ".jpg")
        im = Image.open(src).convert("RGB")
        im.thumbnail((a.width, a.width), Image.LANCZOS)
        im.save(out, quality=a.quality)

    print(json.dumps({
        "out": str(dst),
        "count": len(state["pages"]),
        "width": a.width,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
