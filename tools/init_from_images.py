#!/usr/bin/env python3
"""从图片初始化工作区（图片 → 可编辑 PPTX 的入口）。

与 init_slide_objects.py 的关系：那条路线从 PDF 内容流里取 16:9 页面对象；
这条路线没有 PDF 结构可用，图片本身就是页面。两者**产出的 STATE.json 结构完全一致**，
因此 qa / diffmap / edgescan / layoutcheck / assemble 等下游工具不需要任何改动。

用法：
  python3 init_from_images.py --dir ./shots --workdir W --output out.pptx
  python3 init_from_images.py --images a.png,b.png --workdir W

注意：
  · 一张图 = 一页幻灯片，号码按文件名的自然顺序 s001…sNNN
  · 长截图（一张图里有多页）请先自行切分，或后续用 split_long.py
  · 画布按第一张图的长宽比推导：接近 16:9 用 13.333×7.5in；否则保持比例
  · hires 字段直接指向同一张图（没有更高清来源），下游工具会用 src 即可
"""

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

KIT = Path(__file__).resolve().parent / "pptx_kit.py"
EMU = 914400
W_STD = int(13.333 * EMU)
H_STD = int(7.5 * EMU)


def collect(args):
    if args.images:
        files = [Path(p.strip()).expanduser() for p in args.images.split(",") if p.strip()]
    else:
        d = Path(args.dir).expanduser()
        exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        files = [p for p in sorted(d.iterdir()) if p.suffix.lower() in exts]
    files = [f for f in files if f.exists()]
    if not files:
        sys.exit("没有找到图片：检查 --images / --dir")
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", help="逗号分隔的图片路径")
    ap.add_argument("--dir", help="目录（按文件名排序）")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--output")
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if not args.images and not args.dir:
        sys.exit("需要 --images 或 --dir")

    files = collect(args)
    workdir = Path(args.workdir).expanduser().resolve()
    output = Path(args.output).expanduser().resolve() if args.output else workdir / "out" / "images.pptx"

    if (workdir / "STATE.json").exists() and not args.force:
        sys.exit(f"工作区已存在：{workdir}\n继续请加 --force")

    for sub in ("src/slides", "pages", "qa", "crops", "render", "out", "assets"):
        (workdir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(KIT, workdir / "pptx_kit.py")
    ex = Path(__file__).resolve().parent.parent / "templates" / "page.py"
    if ex.exists():
        shutil.copy2(ex, workdir / "pages" / "_example.py")

    first = Image.open(files[0])
    aspect = first.width / first.height
    if 1.70 <= aspect <= 1.85:
        width, height, ratio = W_STD, H_STD, "16:9"
    else:
        width = W_STD
        height = int(width / aspect)
        ratio = f"image({aspect:.3f})"

    pages = []
    for i, f in enumerate(files, start=1):
        dst = workdir / "src" / "slides" / f"s{i:03d}.png"
        img = Image.open(f).convert("RGB")
        img.save(dst)
        pages.append({
            "page": i, "status": "todo", "score": None, "rounds": 0,
            "src": f"src/slides/s{i:03d}.png",
            "hires": f"src/slides/s{i:03d}.png",     # 图片没有更高清来源，直接复用
            "module": f"pages/s{i:03d}.py",
            "bbox": [0.0, 0.0, 1.0, 1.0], "region": None,
            "aspect": round(img.width / img.height, 4),
            "source_image": str(f), "note": "",
        })

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state = {
        "version": 2,
        "mode": "images",
        "source_pdf": None,
        "source_images": [str(f) for f in files],
        "output_pptx": str(output),
        "workdir": str(workdir),
        "dpi": None,
        "slide": {"width_emu": width, "height_emu": height, "ratio": ratio},
        "batch_size": args.batch_size,
        "page_count": len(pages),
        "skipped_objects": [],
        "created": now, "updated": now,
        "pages": pages, "history": [],
    }
    (workdir / "STATE.json").write_text(json.dumps(state, ensure_ascii=False, indent=1))

    print(json.dumps({
        "workdir": str(workdir),
        "mode": "images",
        "pages": len(pages),
        "slide": ratio,
        "canvas_in": [round(width / EMU, 2), round(height / EMU, 2)],
        "output": str(output),
        "order": [{"slide": p["page"], "image": p["source_image"]} for p in pages],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
