#!/usr/bin/env python3
"""按「16:9 页面对象」初始化工作区（而非按 PDF 页）。

用于：PDF 是文章/网页打印稿，一页里嵌了多个 16:9 的幻灯片截图。
本脚本用 PDF 内容流的 CTM 取得每个图片对象的精确落点，按视觉顺序
（上→下）切成独立页面，写 STATE.json，结构对 qa.py / assemble.py 完全兼容。

用法：
  python3 init_slide_objects.py --pdf SRC.pdf --workdir W --output OUT.pptx
"""

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream

KIT = Path(__file__).resolve().parent / "pptx_kit.py"
W_16_9 = (12192000, 6858000)


def mul(m, n):
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2,
            c * a2 + d * c2, c * b2 + d * d2,
            e * a2 + f * c2 + e2, e * b2 + f * d2 + f2)


def page_image_boxes(page, reader):
    """返回 [(y_top_pt, x0_pt, w_pt, h_pt, xobj_name)]。

    页面内容流以 [1,0,0,-1,0,H] 翻转坐标系（y 轴向下），此处把合成后的
    矩阵还原成「距页顶 pt」：y_top = H - f - h。
    """
    page_h = float(page.mediabox[3])
    cs = ContentStream(page.get_contents(), reader)
    xobjects = page["/Resources"].get("/XObject", {})
    ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    stack, out = [], []
    for operands, op in cs.operations:
        if op == b"q":
            stack.append(ctm)
        elif op == b"Q":
            ctm = stack.pop() if stack else ctm
        elif op == b"cm":
            ctm = mul(tuple(float(v) for v in operands), ctm)
        elif op == b"Do":
            name = str(operands[0])
            obj = xobjects.get(name)
            if obj is None or obj.get("/Subtype") != "/Image":
                continue
            a, b, c, d, e, f = ctm
            w, h = abs(a), abs(d)
            out.append((round(page_h - f - h, 2), e, w, h, name))
    return out


def page_image_pixels(page):
    """用 pypdf 取出该页所有图片对象：{"/X119": PIL.Image}。"""
    out = {}
    for im in page.images:
        out["/" + im.name.rsplit(".", 1)[0]] = im.image
    return out


def render_page(pdf, page_no, dpi, out_png):
    subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-singlefile",
                    "-f", str(page_no), "-l", str(page_no), str(pdf),
                    str(out_png.with_suffix(""))], check=True, capture_output=True)
    return out_png


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--workdir")
    ap.add_argument("--output")
    ap.add_argument("--min-aspect", type=float, default=1.70)
    ap.add_argument("--max-aspect", type=float, default=1.85)
    ap.add_argument("--hires-dpi", type=int, default=300)
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    pdf = Path(args.pdf).expanduser().resolve()
    stem = pdf.stem
    workdir = Path(args.workdir).expanduser().resolve() if args.workdir else \
        Path.home() / "Downloads/temporary_test/pdf2slides_work" / stem
    output = Path(args.output).expanduser().resolve() if args.output else pdf.with_suffix(".pptx")

    if (workdir / "STATE.json").exists() and not args.force:
        sys.exit(f"工作区已存在：{workdir}\n继续请加 --force")

    for sub in ("src/slides", "src/hires", "src/raw", "pages", "qa", "crops", "render", "out", "assets"):
        (workdir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(KIT, workdir / "pptx_kit.py")
    ex = Path(__file__).resolve().parent.parent / "templates" / "page.py"
    if ex.exists():
        shutil.copy2(ex, workdir / "pages" / "_example.py")

    reader = PdfReader(str(pdf))
    slides, skipped = [], []
    for pno, page in enumerate(reader.pages, start=1):
        boxes = page_image_boxes(page, reader)
        pixels = page_image_pixels(page)
        for idx, (y_top, x0, w, h, name) in enumerate(boxes):
            aspect = w / h
            if not (args.min_aspect <= aspect <= args.max_aspect):
                skipped.append({"pdf_page": pno, "xobj": name,
                                "aspect": round(aspect, 3), "size_pt": [round(w, 1), round(h, 1)],
                                "reason": "非 16:9 页面对象"})
                continue
            img = pixels.get(name)
            if img is None:
                skipped.append({"pdf_page": pno, "xobj": name, "reason": "取不到位图"})
                continue
            slides.append({"pdf_page": pno, "y_top": round(y_top, 2), "xobj": name,
                           "img": img.convert("RGB"), "name": name,
                           "box_pt": [x0, y_top, w, h]})
    # 视觉顺序：页升序 → 页内自上而下
    slides.sort(key=lambda s: (s["pdf_page"], s["y_top"]))

    pages = []
    hires_cache = {}
    for i, s in enumerate(slides, start=1):
        dst = workdir / "src" / "slides" / f"s{i:03d}.png"
        s["img"].save(dst)
        w, h = s["img"].size
        pno = s["pdf_page"]
        if pno not in hires_cache:
            hp = render_page(pdf, pno, args.hires_dpi,
                             workdir / "src" / "raw" / f"hires{pno:03d}.png")
            hires_cache[pno] = (hp, Image.open(hp).width / 612.0)
        hp, scale = hires_cache[pno]
        x0, y_top, bw, bh = s["box_pt"]
        hi = workdir / "src" / "hires" / f"s{i:03d}.png"
        Image.open(hp).crop((int(x0 * scale), int(y_top * scale),
                             int((x0 + bw) * scale), int((y_top + bh) * scale))).save(hi)
        pages.append({
            "page": i, "status": "todo", "score": None, "rounds": 0,
            "src": f"src/slides/s{i:03d}.png",
            "hires": f"src/hires/s{i:03d}.png",
            "module": f"pages/s{i:03d}.py",
            "bbox": [0.0, 0.0, 1.0, 1.0], "region": None,
            "aspect": round(w / h, 4),
            "pdf_page": s["pdf_page"], "y_top_pt": s["y_top"], "note": "",
        })
        s["raw_path"] = str(dst)
    for f in (workdir / "src" / "raw").glob("*.png"):
        f.unlink()

    if not pages:
        sys.exit("没有找到 16:9 页面对象，请检查 --min-aspect/--max-aspect")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state = {
        "version": 2,
        "mode": "slide_objects",
        "source_pdf": str(pdf),
        "output_pptx": str(output),
        "workdir": str(workdir),
        "dpi": args.hires_dpi,
        "slide": {"width_emu": W_16_9[0], "height_emu": W_16_9[1], "ratio": "16:9"},
        "batch_size": args.batch_size,
        "page_count": len(pages),
        "skipped_objects": skipped,
        "created": now, "updated": now,
        "pages": pages, "history": [],
    }
    (workdir / "STATE.json").write_text(json.dumps(state, ensure_ascii=False, indent=1))

    first_hi = Image.open(workdir / pages[0]["hires"])
    eff_dpi = round(first_hi.width / 13.333)
    print(json.dumps({
        "hires_size": list(first_hi.size),
        "hires_effective_dpi": eff_dpi,
        "hires_pt_per_px": round(72.0 / eff_dpi, 4),
        "workdir": str(workdir),
        "pdf_pages": len(reader.pages),
        "slide_objects": len(pages),
        "skipped": len(skipped),
        "slide": "16:9 13.333x7.5in",
        "order": [{"slide": p["page"], "pdf_page": p["pdf_page"], "y_top": p["y_top_pt"]}
                  for p in pages],
        "output": str(output),
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
