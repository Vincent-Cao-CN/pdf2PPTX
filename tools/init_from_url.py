#!/usr/bin/env python3
"""从网页初始化工作区：抓取页面里的幻灯片图片，产出与 PDF/图片两条路线一致的 STATE。

用法：
  python3 init_from_url.py --url https://example.com/article --workdir W --output out.pptx
  python3 init_from_url.py --url ... --workdir W --min-width 700 --aspect 1.5,2.1

只依赖标准库（urllib + html.parser）。适用与限制：
  · 适用：文章页/图文页把幻灯片作为 <img> 嵌入（微信公众号、博客、企业站都常见）
  · 不适用：图片由 JS 动态渲染（SPA）——这时抓不到，改用浏览器另存或截图

筛选规则（可调）：
  · 宽度 ≥ --min-width（默认 700）
  · 长宽比在 --aspect 区间内（默认 1.45~2.15，覆盖 16:9 / 16:10 / 5:3）
  · 去重（同一 URL 只下一次）
被跳过的图片及原因都会打印出来，便于人工确认。
"""

import argparse
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path

from PIL import Image

KIT = Path(__file__).resolve().parent / "pptx_kit.py"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
W_STD = int(13.333 * 914400)
H_STD = int(7.5 * 914400)


class ImgParser(HTMLParser):
    """按文档顺序收集 <img> 的候选地址。"""

    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "img":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        cand = None
        for key in ("data-src", "data-original", "data-lazy-src", "src"):
            v = a.get(key, "").strip()
            if v and not v.startswith("data:"):
                cand = v
                break
        srcset = a.get("srcset", "").strip()
        if srcset:
            parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
            if parts:
                cand = parts[-1]
        if cand:
            self.urls.append(cand)


def fetch(url, referer=None, timeout=40):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer or url,
        "Accept": "*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--output")
    ap.add_argument("--min-width", type=int, default=700)
    ap.add_argument("--aspect", default="1.45,2.15", help="长宽比区间 lo,hi")
    ap.add_argument("--min-kb", type=int, default=20)
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    lo, hi = (float(v) for v in args.aspect.split(","))
    workdir = Path(args.workdir).expanduser().resolve()
    output = Path(args.output).expanduser().resolve() if args.output else workdir / "out" / "web.pptx"

    if (workdir / "STATE.json").exists() and not args.force:
        sys.exit(f"工作区已存在：{workdir}\n继续请加 --force")

    print(f"抓取页面：{args.url}")
    html = fetch(args.url).decode("utf-8", "ignore")
    p = ImgParser(); p.feed(html)
    cands, seen = [], set()
    for src in p.urls:
        u = urllib.parse.urljoin(args.url, src)
        if u in seen:
            continue
        seen.add(u)
        cands.append(u)
    print(f"页面内 <img> 去重后 {len(cands)} 个")

    for sub in ("src/slides", "pages", "qa", "crops", "render", "out", "assets"):
        (workdir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(KIT, workdir / "pptx_kit.py")
    ex = Path(__file__).resolve().parent.parent / "templates" / "page.py"
    if ex.exists():
        shutil.copy2(ex, workdir / "pages" / "_example.py")

    kept, skipped = [], []
    for u in cands:
        try:
            raw = fetch(u, referer=args.url)
        except Exception as e:
            skipped.append({"url": u, "reason": f"下载失败 {type(e).__name__}"})
            continue
        if len(raw) < args.min_kb * 1024:
            skipped.append({"url": u, "reason": f"体积过小 {len(raw)//1024}KB"})
            continue
        try:
            im = Image.open(BytesIO(raw)).convert("RGB")
        except Exception:
            skipped.append({"url": u, "reason": "非图片"})
            continue
        w, h = im.size
        ar = w / h
        if w < args.min_width:
            skipped.append({"url": u, "reason": f"宽 {w} < {args.min_width}"})
            continue
        if not (lo <= ar <= hi):
            skipped.append({"url": u, "reason": f"比例 {ar:.3f} 不在 {lo}~{hi}"})
            continue
        kept.append((u, im, ar))

    if not kept:
        sys.exit("没有符合条件的图片：可能是 JS 动态渲染，请改用浏览器另存/截图后走图片路线")

    aspects = [k[2] for k in kept]
    med = sorted(aspects)[len(aspects) // 2]
    if 1.70 <= med <= 1.85:
        width, height, ratio = W_STD, H_STD, "16:9"
    else:
        width = W_STD
        height = int(width / med)
        ratio = f"web({med:.3f})"

    pages = []
    for i, (u, im, ar) in enumerate(kept, start=1):
        dst = workdir / "src" / "slides" / f"s{i:03d}.png"
        im.save(dst)
        pages.append({
            "page": i, "status": "todo", "score": None, "rounds": 0,
            "src": f"src/slides/s{i:03d}.png",
            "hires": f"src/slides/s{i:03d}.png",
            "module": f"pages/s{i:03d}.py",
            "bbox": [0.0, 0.0, 1.0, 1.0], "region": None,
            "aspect": round(ar, 4),
            "source_url": u, "note": "",
        })

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state = {
        "version": 2, "mode": "web", "source_url": args.url, "source_pdf": None,
        "output_pptx": str(output), "workdir": str(workdir), "dpi": None,
        "slide": {"width_emu": width, "height_emu": height, "ratio": ratio},
        "batch_size": args.batch_size, "page_count": len(pages),
        "skipped_objects": skipped,
        "created": now, "updated": now, "pages": pages, "history": [],
    }
    (workdir / "STATE.json").write_text(json.dumps(state, ensure_ascii=False, indent=1))

    print(f"\n保留 {len(pages)} 张（比例中位 {med:.3f}），跳过 {len(skipped)} 张")
    for pg in pages[:40]:
        print(f"  s{pg['page']:03d}  {pg['aspect']:.3f}  {pg['source_url'][:88]}")
    if len(pages) > 40:
        print(f"  … 其余 {len(pages)-40} 张见 STATE.json")
    if skipped:
        print("  跳过示例：")
        for s in skipped[:5]:
            print(f"    {s['reason']}  {s['url'][:80]}")
    print(f"\n工作区：{workdir}\n成品：{output}")


if __name__ == "__main__":
    main()
