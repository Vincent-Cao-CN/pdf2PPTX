#!/usr/bin/env python3
"""探测 PDF 结构：页面上的图片对象矩形 + 文字块（含字号/颜色）。

两种引擎：
  --engine auto（默认）  有 PyMuPDF 用 PyMuPDF，否则回退 pypdf + pdftotext
  --engine fitz / pypdf  强制指定

为什么值得装 PyMuPDF：矢量型 PDF（PPT 直接导出）里，文字是真正的文本对象，
fitz 能直接给出每个 span 的 bbox / 字号 / 颜色 —— 这些信息可以直接生成骨架代码，
不必靠看图估坐标。位图型 PDF（文章截图）里没有文字对象，两种引擎差别不大。

用法：
  python3 probe_pdf.py --pdf in.pdf --pages 15
  python3 probe_pdf.py --pdf in.pdf --pages 4-6 --json out.json
"""

import argparse
import json
import subprocess
from pathlib import Path


def hex_color(c):
    if isinstance(c, (int, float)):
        v = int(c * 255)
        return f"#{v:02X}{v:02X}{v:02X}"
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        return "#" + "".join(f"{max(0, min(255, int(v * 255))):02X}" for v in c[:3])
    return str(c)


def parse_pages(spec, total):
    if not spec:
        return list(range(1, total + 1))
    out = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return [p for p in out if 1 <= p <= total]


def _load_fitz():
    try:
        import pymupdf as fitz   # 新版包名
    except Exception:
        import fitz              # 旧版兼容
    return fitz


def probe_fitz(pdf, pages):
    fitz = _load_fitz()

    doc = fitz.open(pdf)
    result = []
    for pno in pages:
        page = doc[pno - 1]
        W, H = page.rect.width, page.rect.height
        images, texts = [], []
        for info in page.get_image_info():
            r = info["bbox"]
            w, h = r[2] - r[0], r[3] - r[1]
            images.append({"rect": [round(v, 1) for v in r], "w": round(w, 1),
                           "h": round(h, 1), "aspect": round(w / h, 4) if h else None,
                           "px": [info.get("width"), info.get("height")]})
        for blk in page.get_text("dict")["blocks"]:
            if blk.get("type") != 0:
                continue
            for line in blk["lines"]:
                for span in line["spans"]:
                    t = span["text"].strip()
                    if not t:
                        continue
                    texts.append({"text": t, "bbox": [round(v, 1) for v in span["bbox"]],
                                  "size": round(span["size"], 1),
                                  "font": span.get("font"), "color": hex_color(span.get("color"))})
        result.append({"page": pno, "size_pt": [round(W, 1), round(H, 1)],
                       "images": images, "texts": texts})
    return result


def probe_pypdf(pdf, pages):
    from pypdf import PdfReader

    reader = PdfReader(str(pdf))
    out = []
    for pno in pages:
        page = reader.pages[pno - 1]
        H = float(page.mediabox[3])
        txt = subprocess.run(["pdftotext", "-f", str(pno), "-l", str(pno), "-layout",
                              str(pdf), "-"], capture_output=True, text=True).stdout
        imgs = []
        for im in page.images:
            imgs.append({"name": im.name, "px": list(im.image.size)})
        out.append({"page": pno, "size_pt": [float(page.mediabox[2]), H],
                    "images": imgs, "text": txt[:2000]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--pages", default="")
    ap.add_argument("--engine", default="auto", choices=["auto", "fitz", "pypdf"])
    ap.add_argument("--json")
    args = ap.parse_args()

    pdf = Path(args.pdf).expanduser().resolve()
    engine = args.engine
    if engine == "auto":
        try:
            _load_fitz()
            engine = "fitz"
        except Exception:
            engine = "pypdf"

    if engine == "fitz":
        total = _load_fitz().open(pdf).page_count
    else:
        from pypdf import PdfReader
        total = len(PdfReader(str(pdf)).pages)

    pages = parse_pages(args.pages, total)
    data = probe_fitz(pdf, pages) if engine == "fitz" else probe_pypdf(pdf, pages)

    if args.json:
        Path(args.json).write_text(json.dumps({"engine": engine, "pages": data},
                                              ensure_ascii=False, indent=1))
        print(f"engine={engine} pages={len(pages)} → {args.json}")
        return

    print(f"engine={engine}  总页数={total}")
    for p in data:
        print(f"\n--- 第 {p['page']} 页  {p['size_pt'][0]}×{p['size_pt'][1]}pt")
        for im in p.get("images", []):
            if "rect" in im:
                tag = "16:9" if im["aspect"] and 1.70 <= im["aspect"] <= 1.85 else "非16:9"
                print(f"   图片 {im['rect']}  {im['w']}×{im['h']}pt  比例 {im['aspect']}  [{tag}]  "
                      f"像素 {im['px']}")
            else:
                print(f"   图片 {im.get('name')} 像素 {im.get('px')}")
        texts = p.get("texts")
        if texts:
            print(f"   文字块 {len(texts)} 个，前 5 条：")
            for t in texts[:5]:
                print(f"     {t['size']}pt {t['color']} 「{t['text'][:24]}」 @ {t['bbox']}")
        elif p.get("text"):
            head = [l for l in p["text"].splitlines() if l.strip()][:3]
            print(f"   文本层（pypdf 回退）前 3 行：{head}")


if __name__ == "__main__":
    main()
