#!/usr/bin/env python3
"""缺失/多余墨迹定位（只输出数字，不给图）。

用法：
  python3 diffmap.py --page 8 [--grid 8] [--workdir .]

输出：按分块列出「源有但重建没有(缺)」与「重建有但源没有(多)」的占比，
并按缺失率降序给出前 8 块及其比例坐标，方便直接定位要补的元素。
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

CANVAS = (1280, 720)


def ink(arr, bg, tol=18):
    return (np.abs(arr - bg).max(axis=2) > tol)


def dilate(mask, r=2):
    p = np.pad(mask, r, constant_values=False)
    out = np.zeros_like(mask)
    h, w = mask.shape
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            out |= p[dy:dy + h, dx:dx + w]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--grid", type=int, default=8)
    ap.add_argument("--shift", action="store_true",
                    help="逐块搜索最优平移，定位「整块错位」")
    ap.add_argument("--colors", action="store_true", help="额外输出色块中值色差异（定位大色块偏色）")
    args = ap.parse_args()

    wd = Path(args.workdir).resolve()
    st = json.loads((wd / "STATE.json").read_text())
    entry = next(p for p in st["pages"] if p["page"] == args.page)

    src = Image.open(wd / entry["src"]).convert("RGB").resize(CANVAS, Image.LANCZOS)
    ren = Image.open(wd / "render" / f"p{args.page:03d}.png").convert("RGB").resize(CANVAS, Image.LANCZOS)
    a = np.asarray(src, dtype=np.int16)
    b = np.asarray(ren, dtype=np.int16)

    bg = np.median(np.concatenate([a[3:-3, 3], a[3:-3, -4], a[3], a[-4]]), axis=0)
    sa, rb = ink(a, bg), ink(b, bg)
    missing = sa & ~dilate(rb)
    extra = rb & ~dilate(sa)

    g = args.grid
    h, w = sa.shape
    rows = []
    for gy in range(g):
        for gx in range(g):
            y0, y1 = gy * h // g, (gy + 1) * h // g
            x0, x1 = gx * w // g, (gx + 1) * w // g
            s_ink = int(sa[y0:y1, x0:x1].sum())
            if s_ink == 0:
                continue
            m = 100 * missing[y0:y1, x0:x1].sum() / s_ink
            e = 100 * extra[y0:y1, x0:x1].sum() / max(1, int(rb[y0:y1, x0:x1].sum()))
            rows.append({"cell": f"r{gy + 1}c{gx + 1}", "missing_pct": round(float(m), 1),
                         "extra_pct": round(float(e), 1),
                         "box": [round(x0 / w, 3), round(y0 / h, 3), round(x1 / w, 3), round(y1 / h, 3)]})
    rows.sort(key=lambda r: -r["missing_pct"])
    print(f"P{args.page:03d} 源墨迹 {100 * sa.mean():.1f}% | 重建墨迹 {100 * rb.mean():.1f}% "
          f"| 未覆盖 {100 * missing.sum() / max(1, sa.sum()):.1f}% | 多余 {100 * extra.sum() / max(1, rb.sum()):.1f}%")
    print("缺失最重的块（先补这些）：")
    for r in rows[:8]:
        print(f"  {r['cell']} 缺 {r['missing_pct']:5.1f}%  多 {r['extra_pct']:5.1f}%  box={r['box']}")

    if args.shift:
        print("整块错位（「内容需移动」= 把重建内容按该位移改位置）：")
        found = 0
        for gy in range(g):
            for gx in range(g):
                y0, y1 = gy * h // g, (gy + 1) * h // g
                x0, x1 = gx * w // g, (gx + 1) * w // g
                pa = np.asarray(src, dtype=np.int16)[y0:y1, x0:x1]
                base = None
                best = None
                for dy in range(-6, 7, 2):
                    for dx in range(-6, 7, 2):
                        yy0, yy1 = max(0, y0 + dy), min(h, y1 + dy)
                        xx0, xx1 = max(0, x0 + dx), min(w, x1 + dx)
                        pb = np.asarray(ren, dtype=np.int16)[yy0:yy1, xx0:xx1]
                        pa2 = pa[:yy1 - yy0, :xx1 - xx0]
                        if pb.shape != pa2.shape or pb.size == 0:
                            continue
                        mae = float(np.abs(pa2 - pb).mean())
                        if base is None and dx == 0 and dy == 0:
                            base = mae
                        if best is None or mae < best[0]:
                            best = (mae, dx, dy)
                if base and best and best[0] < base * 0.85 and max(abs(best[1]), abs(best[2])) >= 3:
                    found += 1
                    print(f"  r{gy+1}c{gx+1} box=[{round(x0/w,3)},{round(y0/h,3)},"
                          f"{round(x1/w,3)},{round(y1/h,3)}] 内容需移动 dx={-best[1]} dy={-best[2]}px "
                          f"(mae {base:.1f}→{best[0]:.1f})")
        print(f"  合计 {found} 块")

    if args.colors:
        print("偏色最重的块（中值色差，定位大色块偏色）：")
        cs = []
        for gy in range(g):
            for gx in range(g):
                y0, y1 = gy * h // g, (gy + 1) * h // g
                x0, x1 = gx * w // g, (gx + 1) * w // g
                ma = np.median(a[y0:y1, x0:x1].reshape(-1, 3), axis=0)
                mb = np.median(b[y0:y1, x0:x1].reshape(-1, 3), axis=0)
                d = float(np.abs(ma - mb).mean())
                cs.append((d, gy, gx, ma, mb))
        cs.sort(reverse=True, key=lambda t: t[0])
        for d, gy, gx, ma, mb in cs[:8]:
            print(f"  r{gy+1}c{gx+1} Δ={d:5.1f} 源#{int(ma[0]):02X}{int(ma[1]):02X}{int(ma[2]):02X}"
                  f" 重建#{int(mb[0]):02X}{int(mb[1]):02X}{int(mb[2]):02X}")


if __name__ == "__main__":
    main()
