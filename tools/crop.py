#!/usr/bin/env python3
"""把任意图片切一块并缩到 <=800px，输出体积很小，供模型少量看图。"""

import argparse
from pathlib import Path

from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", required=True, help="x0,y0,x1,y1 比例(0-1)")
    ap.add_argument("--out")
    ap.add_argument("--max-width", type=int, default=800)
    args = ap.parse_args()

    src = Path(args.image).expanduser()
    img = Image.open(src).convert("RGB")
    W, H = img.size
    x0, y0, x1, y1 = [float(v) for v in args.box.split(",")]
    crop = img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
    if crop.width > args.max_width:
        ratio = args.max_width / crop.width
        crop = crop.resize((args.max_width, max(1, int(crop.height * ratio))), Image.LANCZOS)

    out = Path(args.out) if args.out else \
        src.with_name(f"{src.stem}_crop_{int(x0*100)}_{int(y0*100)}_{int(x1*100)}_{int(y1*100)}.png")
    crop.save(out, optimize=True)
    print(f"{out} {crop.width}x{crop.height} {out.stat().st_size//1024}KB")


if __name__ == "__main__":
    main()
