#!/usr/bin/env python3
"""模式 3：整体无损徽标/图标切片提取工具。

针对卡片业务徽标（例如「绿底圆 + 白色耳机」复合图标）或复杂非标小图标：
直接从 PDF 矢量流中以 6x 超采样（432 dpi）提取无损切片，外圈施加亚像素抗锯齿蒙版，
避免代码强制拟合折线带来的尖刺、变形与锯齿。

用法：
  # 提取单个圆形徽标（按圆心与半径，支持 0-1 归一化或 pt 坐标）
  python3 tools/extract_badge.py --pdf SRC.pdf --page 13 --center 112.2,181.4 --radius 21.7 --out assets/card1_headset.png

  # 归一化坐标示例（0~1）
  python3 tools/extract_badge.py --pdf SRC.pdf --page 13 --center 0.1168,0.3359 --radius 0.0226 --norm --out assets/badge.png

  # 批量提取（从 JSON 配置文件）
  python3 tools/extract_badge.py --pdf SRC.pdf --page 13 --batch badges.json --workdir W
"""

import argparse
import json
import sys
from pathlib import Path
import numpy as np
from PIL import Image

def _load_fitz():
    try:
        import pymupdf as fitz
    except Exception:
        import fitz
    return fitz

def extract_badge(page, center_pt, radius_pt, out_path, scale=6.0, is_circle=True):
    fitz = _load_fitz()
    cx, cy = center_pt
    r = radius_pt
    
    # Clip rect with 1pt margin
    clip_r = fitz.Rect(cx - r - 1.0, cy - r - 1.0, cx + r + 1.0, cy + r + 1.0)
    mat = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, clip=clip_r, alpha=True)
    im = Image.frombytes("RGBA", [pix.width, pix.height], pix.samples)
    
    if is_circle:
        w, h = im.size
        # Local center in pixel coordinates
        mcx = (cx - clip_r.x0) * scale
        mcy = (cy - clip_r.y0) * scale
        mr = r * scale
        
        y, x = np.ogrid[:h, :w]
        d = np.sqrt((x - mcx) ** 2 + (y - mcy) ** 2)
        # 1px smooth subpixel feathering
        mask = np.clip(mr + 0.5 - d, 0.0, 1.0)
        
        arr = np.array(im, dtype=float)
        arr[:, :, 3] *= mask
        out_im = Image.fromarray(arr.astype(np.uint8))
    else:
        out_im = im

    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_im.save(out_p)
    return out_p

def extract_rect(page, rect_pt, out_path, scale=6.0):
    fitz = _load_fitz()
    r = fitz.Rect(rect_pt)
    mat = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, clip=r, alpha=True)
    out_im = Image.frombytes("RGBA", [pix.width, pix.height], pix.samples)
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_im.save(out_p)
    return out_p

def main():
    ap = argparse.ArgumentParser(description="模式 3 整体无损徽标/图标切片提取")
    ap.add_argument("--pdf", required=True, help="源 PDF 路径")
    ap.add_argument("--page", type=int, required=True, help="PDF 页码（1-based）")
    ap.add_argument("--center", help="圆心 x,y（默认 pt，加 --norm 为 0~1）")
    ap.add_argument("--radius", type=float, help="半径 r（默认 pt，加 --norm 为 0~1）")
    ap.add_argument("--rect", help="矩形区域 x0,y0,x1,y1")
    ap.add_argument("--norm", action="store_true", help="传入的坐标为 0~1 归一化坐标")
    ap.add_argument("--scale", type=float, default=6.0, help="超采样倍率（默认 6.0，即 432 dpi）")
    ap.add_argument("--out", help="输出图片路径")
    ap.add_argument("--workdir", help="工作区目录")
    ap.add_argument("--batch", help="批量提取 JSON 规范文件")
    a = ap.parse_args()

    fitz = _load_fitz()
    doc = fitz.open(a.pdf)
    page = doc[a.page - 1]
    W, H = page.rect.width, page.rect.height

    if a.batch:
        batch_data = json.loads(Path(a.batch).read_text())
        assets_dir = (Path(a.workdir) / "assets") if a.workdir else Path("assets")
        assets_dir.mkdir(parents=True, exist_ok=True)
        results = []
        for item in batch_data:
            name = item["name"]
            out_p = assets_dir / f"{name}.png"
            if "center" in item and "radius" in item:
                cx, cy = item["center"]
                r = item["radius"]
                if item.get("norm", False):
                    cx, cy = cx * W, cy * H
                    r = r * W
                extract_badge(page, (cx, cy), r, out_p, a.scale, is_circle=True)
                box = (round((cx - r) / W, 5), round((cy - r) / H, 5), round(2 * r / W, 5), round(2 * r / H, 5))
            elif "rect" in item:
                x0, y0, x1, y1 = item["rect"]
                if item.get("norm", False):
                    x0, y0, x1, y1 = x0 * W, y0 * H, x1 * W, y1 * H
                extract_rect(page, (x0, y0, x1, y1), out_p, a.scale)
                box = (round(x0 / W, 5), round(y0 / H, 5), round((x1 - x0) / W, 5), round((y1 - y0) / H, 5))
            else:
                continue
            results.append({"name": name, "path": str(out_p), "box": box})
            print(f"k.picture(prs, s, {box}, {repr(str(out_p))})  # {name}")
        return

    if a.center and a.radius:
        cx, cy = [float(v) for v in a.center.split(",")]
        r = a.radius
        if a.norm:
            cx, cy = cx * W, cy * H
            r = r * W
        out_p = a.out or "badge.png"
        extract_badge(page, (cx, cy), r, out_p, a.scale, is_circle=True)
        box = (round((cx - r) / W, 5), round((cy - r) / H, 5), round(2 * r / W, 5), round(2 * r / H, 5))
        print(f"提取完成: {out_p}")
        print(f"代码建议: k.picture(prs, s, {box}, {repr(str(out_p))})")
    elif a.rect:
        x0, y0, x1, y1 = [float(v) for v in a.rect.split(",")]
        if a.norm:
            x0, y0, x1, y1 = x0 * W, y0 * H, x1 * W, y1 * H
        out_p = a.out or "rect_icon.png"
        extract_rect(page, (x0, y0, x1, y1), out_p, a.scale)
        box = (round(x0 / W, 5), round(y0 / H, 5), round((x1 - x0) / W, 5), round((y1 - y0) / H, 5))
        print(f"提取完成: {out_p}")
        print(f"代码建议: k.picture(prs, s, {box}, {repr(str(out_p))})")
    else:
        ap.print_help()

if __name__ == "__main__":
    main()
