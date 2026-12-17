#!/usr/bin/env python3
"""曲率/轮廓保真检查：源图轮廓 vs 渲染轮廓的距离。

解决 `mean_blur` / `ink_*` 测不出的问题——把「圆角弧」画成「少数顶点折线」时，
几何偏差只有几 px、色差几乎不动，但人眼一眼看出折角。本工具直接量两条轮廓的距离。

用法（先跑过 qa.py，render/pNNN.png 存在即可）：
  python3 tools/curvecheck.py --workdir W --page 64 --color "#A42F1C" --seed 0.15,0.505

判据：
  mean ≤1.5px 且 max ≤3.0px  → ok（13.3in 画布上不可辨）
  max >3px                   → faceted（有折角 / 形状被拉直）
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trace_shape as ts  # noqa: E402


def contour_of(img, color, tol, seed):
    m = ts.color_mask(img, color, tol)
    blob = ts.pick_blob(m, seed)
    if blob.sum() < 30:
        return None
    f = ts.close_mask(ts.fill_holes(blob), 4)
    raw = ts.trace_contour(f)
    sm = ts.smooth_closed(np.array(raw, float), 7)
    P, _ = ts.resample(sm, 2.0)
    return P[:, ::-1]  # (x, y)


def min_dist_to(A, B, chunk=400):
    out = []
    for i in range(0, len(A), chunk):
        a = A[i:i + chunk]
        d = np.sqrt(((a[:, None, :] - B[None, :, :]) ** 2).sum(-1)).min(1)
        out.append(d)
    return np.concatenate(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--color", required=True)
    ap.add_argument("--seed", required=True, help="归一化 x,y（源图与渲染图共用）")
    ap.add_argument("--tol", type=int, default=26)
    ap.add_argument("--close", type=int, default=4, help="闭运算半径，弥合文字裂缝")
    ap.add_argument("--box", help="限定分析窗口 x0,y0,x1,y1（归一化），"
                                  "同色元素散落在多处时必须给")
    a = ap.parse_args()

    w = Path(a.workdir)
    src_img, _ = ts.load_hires(a.workdir, a.page)
    H, W, _ = src_img.shape
    rp = w / "render" / f"p{a.page:03d}.png"
    if not rp.exists():
        sys.exit(f"缺 {rp}，先跑 qa.py --page {a.page}")
    ren = np.asarray(Image.open(rp).convert("RGB").resize((W, H), Image.LANCZOS)).astype(int)

    sx, sy = [float(v) for v in a.seed.split(",")]
    seed = (int(round(sy * H)), int(round(sx * W)))

    if a.box:
        bx = [float(v) for v in a.box.split(",")]
        x0, y0 = int(bx[0] * W), int(bx[1] * H)
        x1, y1 = int(bx[2] * W), int(bx[3] * H)
        off = np.array([x0, y0], float)
        cs = contour_of(src_img[y0:y1, x0:x1], a.color, a.tol, (seed[0] - y0, seed[1] - x0))
        cr = contour_of(ren[y0:y1, x0:x1], a.color, a.tol, (seed[0] - y0, seed[1] - x0))
        cs = None if cs is None else cs + off
        cr = None if cr is None else cr + off
    else:
        cs = contour_of(src_img, a.color, a.tol, seed)
        cr = contour_of(ren, a.color, a.tol, seed)
    if cs is None or cr is None:
        sys.exit("某一侧找不到该颜色的连通域（调 --tol 或换 --seed）")

    d = min_dist_to(cr, cs)
    res = {
        "page": a.page,
        "color": a.color,
        "src_points": int(len(cs)),
        "ren_points": int(len(cr)),
        "mean_px": round(float(d.mean()), 2),
        "p95_px": round(float(np.percentile(d, 95)), 2),
        "max_px": round(float(d.max()), 2),
        "verdict": "ok" if (d.mean() <= 1.5 and d.max() <= 3.0) else "faceted",
    }
    print(json.dumps(res, ensure_ascii=False))
    if res["verdict"] != "ok":
        i = int(np.argmax(d))
        print(f"!! 最差点在 归一化 ({cr[i][0]/W:.4f}, {cr[i][1]/H:.4f})，偏差 {d.max():.1f}px",
              file=sys.stderr)


if __name__ == "__main__":
    main()
