#!/usr/bin/env python3
"""分级放大查看：只裁指定区域并放大，用于辨认小图标/小字。

用法：
  python3 inspect.py --page 23 --box 0.03,0.30,0.36,0.44 --zoom 3
  python3 inspect.py --page 23 --box ... --zoom 3 --from src   # 用 1080 原始位图

输出一张小图到 crops/inspect_p<NNN>.png，并把尺寸/有效像素密度打印出来。

为什么要分级：
- 整页图（800px 宽）里，一个 30×30px 的图标只有约 22px，模型基本看不清轮廓；
- 把该区域裁出来放大 3 倍，图标变成 70~90px，轮廓/描边/颜色才可辨；
- 但**放大不会增加信息**：信息上限是该页在 PDF 里的原始位图宽度（本例 1080px）。
  放大只是让同一份像素占更多画面，便于视觉模型识别。
"""

import argparse
import json
from pathlib import Path

from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--box", required=True, help="x0,y0,x1,y1 比例")
    ap.add_argument("--zoom", type=float, default=2.0, help="放大倍数，建议 2–4")
    ap.add_argument("--max-width", type=int, default=1400)
    ap.add_argument("--from", dest="src_kind", default="hires", choices=["hires", "src"],
                    help="hires=300dpi 页面裁片(154dpi)；src=PDF 内嵌原始位图(1080 宽)")
    ap.add_argument("--workdir", default=".")
    args = ap.parse_args()

    wd = Path(args.workdir).resolve()
    st = json.loads((wd / "STATE.json").read_text())
    entry = next(p for p in st["pages"] if p["page"] == args.page)
    path = wd / (entry["hires"] if args.src_kind == "hires" else entry["src"])
    img = Image.open(path).convert("RGB")

    x0, y0, x1, y1 = (float(v) for v in args.box.split(","))
    box = (int(x0 * img.width), int(y0 * img.height), int(x1 * img.width), int(y1 * img.height))
    crop = img.crop(box)

    w = min(int(crop.width * args.zoom), args.max_width)
    h = max(1, int(crop.height * w / crop.width))
    out_img = crop.resize((w, h), Image.LANCZOS)

    out = wd / "crops" / f"inspect_p{args.page:03d}.png"
    out.parent.mkdir(exist_ok=True)
    out_img.save(out, optimize=True)

    # 有效像素密度：换算到 13.333in 幻灯片上的等效 dpi
    eff = round(crop.width / (13.333 * (x1 - x0)))
    print(f"{out} {w}x{h} {out.stat().st_size // 1024}KB | 源区块 {crop.width}x{crop.height}px "
          f"| 等效 {eff}dpi @ zoom={args.zoom}")


if __name__ == "__main__":
    main()
