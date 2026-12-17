#!/usr/bin/env python3
"""从「会议共享截图」里裁出幻灯片区域（并自动纠正 90° 旋转）。

为什么需要：Teams/Zoom 共享截图包含工具栏、缩略图栏、参会者浮层；直接当页面用会把 UI 也画进去。
幻灯片与编辑器底色都是白色，只能靠**幻灯片那圈 1px 灰色边框线**定位。

做法：
  1. 竖图先比两种 90° 旋转，用 OCR 的中文字数选正确方向
  2. 用「细线检测」找幻灯片边界：某列/行在内容带内大部分是 180–238 的灰线、两侧是白
  3. 裁切并校验比例（1.4–2.0 之间视为合理）

用法：
  python3 crop_screenshot.py --src IMG.PNG --out slide.png
  python3 crop_screenshot.py --dir ./shots --outdir ./pages
"""

import argparse
import os
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image


def cjk_score(img):
    try:
        r = subprocess.run(["tesseract", "stdin", "stdout", "-l", "chi_sim", "--psm", "6"],
                           input=img.tobytes(), capture_output=True, timeout=90)
        txt = r.stdout.decode("utf-8", "ignore")
        return sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
    except Exception:
        return 0


def upright(img):
    """竖图尝试两个方向，取 OCR 中文更多的那个。"""
    if img.width >= img.height:
        return img, 0
    a = img.rotate(-90, expand=True)
    b = img.rotate(90, expand=True)
    sa = cjk_score(a.resize((a.width // 2, a.height // 2)))
    sb = cjk_score(b.resize((b.width // 2, b.height // 2)))
    return (a, -90) if sa >= sb else (b, 90)


def line_candidates(a):
    g = a.mean(axis=2)
    h, w = g.shape
    y0, y1 = int(h * 0.15), int(h * 0.85)
    band = g[y0:y1]
    # 竖线：列内 180–240 灰像素占比高，且左右邻列更亮
    mid = ((band > 175) & (band < 242))
    cover = mid.mean(axis=0)
    left = np.roll(g.mean(axis=0), 1)
    right = np.roll(g.mean(axis=0), -1)
    bright = g.mean(axis=0)
    vcols = [x for x in range(2, w - 2)
             if cover[x] > 0.55 and bright[x] + 6 < left[x] + right[x]]
    # 横线
    band2 = g[:, int(w * 0.2):int(w * 0.8)]
    mid2 = ((band2 > 175) & (band2 < 242))
    cover2 = mid2.mean(axis=1)
    rowsb = g.mean(axis=1)
    up = np.roll(rowsb, 1); dn = np.roll(rowsb, -1)
    hrows = [y for y in range(2, h - 2)
             if cover2[y] > 0.55 and rowsb[y] + 6 < up[y] + dn[y]]
    return vcols, hrows


def cluster(v):
    if not v:
        return []
    out, run = [], [v[0]]
    for x in v[1:]:
        if x - run[-1] <= 4:
            run.append(x)
        else:
            out.append(int(np.mean(run))); run = [x]
    out.append(int(np.mean(run)))
    return out


def content_bbox(a):
    """非白、非纯灰的内容（彩色/深色）包围盒，用作锚点。"""
    mx = a.max(axis=2); mn = a.min(axis=2)
    sat = mx - mn
    mask = (sat > 26) & (mx > 60)   # 只认彩色（绿/金/橙），排除深色 UI 与文字
    ys, xs = np.where(mask)
    if not len(ys):
        return None
    return xs.min(), ys.min(), xs.max(), ys.max()


def crop_slide(path):
    img = Image.open(path).convert("RGB")
    img, rot = upright(img)
    a = np.asarray(img, dtype=np.float32)
    vcols, hrows = line_candidates(a)
    vc, hr = cluster(vcols), cluster(hrows)
    cb = content_bbox(a)
    if len(vc) < 2 or len(hr) < 2 or cb is None:
        return img, None, rot, "未找到边框线"
    cx0, cy0, cx1, cy1 = cb
    lefts = [x for x in vc if x < cx0 - 2]
    rights = [x for x in vc if x > cx1 + 2]
    tops = [y for y in hr if y < cy0 - 2]
    bots = [y for y in hr if y > cy1 + 2]
    x0 = max(lefts) if lefts else cx0
    x1 = min(rights) if rights else cx1
    y0 = max(tops) if tops else cy0
    y1 = min(bots) if bots else cy1
    if x1 - x0 < img.width * 0.4 or y1 - y0 < img.height * 0.3:
        return img, None, rot, f"边框线间距过小 ({x1-x0}x{y1-y0})"
    pad = 2
    box = (max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad))
    return img.crop(box), box, rot, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src")
    ap.add_argument("--out")
    ap.add_argument("--dir")
    ap.add_argument("--outdir")
    args = ap.parse_args()

    if args.src:
        img, box, rot, msg = crop_slide(args.src)
        img.save(args.out)
        print(f"{os.path.basename(args.src)}: rot={rot} box={box} -> {img.size} "
              f"aspect {img.width/img.height:.3f} [{msg}]")
        return

    files = [p for p in sorted(Path(args.dir).iterdir())
             if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    Path(args.outdir).mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(files, 1):
        img, box, rot, msg = crop_slide(f)
        out = Path(args.outdir) / f"s{i:03d}.png"
        img.save(out)
        print(f"{f.name}: rot={rot} box={box} -> {img.size} aspect {img.width/img.height:.3f} [{msg}]")


if __name__ == "__main__":
    main()
