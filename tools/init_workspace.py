#!/usr/bin/env python3
"""初始化工作区：渲染 PDF 每页、算内容外框、写 STATE.json。"""

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

KIT = Path(__file__).resolve().parent / "pptx_kit.py"
SLIDE_SIZES = {"16:9": (12192000, 6858000), "4:3": (9144000, 6858000)}


def pdf_page_count(pdf):
    try:
        out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if line.lower().startswith("pages:"):
                return int(line.split()[1])
    except FileNotFoundError:
        pass
    out = subprocess.run(["pdftoppm", "-l", "1", "-r", "10", "-png", str(pdf), "-"],
                         capture_output=True)
    if out.returncode != 0:
        sys.exit("无法读取 PDF 页数：请确认 pdfinfo / pdftoppm 可用")
    return 1


def pdf_page_size(pdf):
    try:
        out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if line.lower().startswith("page size:") and "pts" in line:
                nums = line.replace("Page size:", "").replace("pts", "").split()
                return float(nums[0]), float(nums[1])
    except Exception:
        pass
    return None


def content_bbox(img, tol=9):
    """用页面边框色（而非纯白）判背景，去掉四周的纯色留白。"""
    a = np.asarray(img.convert("RGB"), dtype=np.int16)
    h, w = a.shape[:2]
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(edge, axis=0)
    mask = (np.abs(a - bg).max(axis=2) > tol)
    if not mask.any():
        return (0.0, 0.0, 1.0, 1.0)
    ys, xs = np.where(mask)
    return (round(xs.min() / w, 4), round(ys.min() / h, 4),
            round((xs.max() + 1) / w, 4), round((ys.max() + 1) / h, 4))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--workdir")
    ap.add_argument("--output")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--slide-size", default="16:9", help="16:9 | 4:3 | source | 宽x高(英寸)")
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    pdf = Path(args.pdf).expanduser().resolve()
    if not pdf.exists():
        sys.exit(f"源文件不存在：{pdf}")
    stem = pdf.stem
    workdir = Path(args.workdir).expanduser().resolve() if args.workdir else \
        Path.home() / "Downloads/temporary_test/pdf2pptx_work" / stem
    output = Path(args.output).expanduser().resolve() if args.output else pdf.with_suffix(".pptx")

    state_path = workdir / "STATE.json"
    if state_path.exists() and not args.force:
        sys.exit(f"工作区已存在：{workdir}\n继续请加 --force（会重置状态，页面模块保留）")

    for sub in ("src/pages", "pages", "qa", "crops", "render", "out"):
        (workdir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(KIT, workdir / "pptx_kit.py")
    example = Path(__file__).resolve().parent.parent / "templates" / "page.py"
    if example.exists():
        shutil.copy2(example, workdir / "pages" / "_example.py")

    n = pdf_page_count(pdf)
    tmp = workdir / "src" / "_raw"
    tmp.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["pdftoppm", "-r", str(args.dpi), "-png", str(pdf), str(tmp / "p")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"pdftoppm 失败：{r.stderr.strip()[:400]}")

    pages = []
    for i, raw in enumerate(sorted(tmp.glob("p-*.png")), start=1):
        dst = workdir / "src" / "pages" / f"p{i:03d}.png"
        raw.replace(dst)
        img = Image.open(dst)
        w, h = img.size
        pages.append({
            "page": i,
            "status": "todo",
            "score": None,
            "rounds": 0,
            "src": str(dst.relative_to(workdir)),
            "module": f"pages/p{i:03d}.py",
            "bbox": list(content_bbox(img)),
            "region": None,
            "aspect": round(w / h, 4),
            "note": "",
        })
    tmp.rmdir()

    if args.slide_size == "source":
        size = pdf_page_size(pdf)
        if not size:
            sys.exit("读不到页面尺寸，无法用 --slide-size source")
        ratio = size[0] / size[1]
        width = 12192000
        height = int(width / ratio)
        ratio_name = f"source({ratio:.3f})"
    elif args.slide_size in SLIDE_SIZES:
        width, height = SLIDE_SIZES[args.slide_size]
        ratio_name = args.slide_size
    else:
        try:
            wi, hi = [float(v) for v in args.slide_size.lower().split("x")]
        except ValueError:
            sys.exit("--slide-size 只支持 16:9 / 4:3 / source / 宽x高(英寸)")
        width, height = int(wi * 914400), int(hi * 914400)
        ratio_name = f"{wi}x{hi}in"

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state = {
        "version": 1,
        "source_pdf": str(pdf),
        "output_pptx": str(output),
        "workdir": str(workdir),
        "dpi": args.dpi,
        "slide": {"width_emu": width, "height_emu": height, "ratio": ratio_name},
        "batch_size": args.batch_size,
        "page_count": len(pages),
        "created": now,
        "updated": now,
        "pages": pages,
        "history": [],
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1))

    aspects = np.array([p["aspect"] for p in pages])
    print(json.dumps({
        "workdir": str(workdir),
        "pages": len(pages),
        "slide": ratio_name,
        "source_page_aspect_median": round(float(np.median(aspects)), 4),
        "output": str(output),
        "batch": args.batch_size,
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
