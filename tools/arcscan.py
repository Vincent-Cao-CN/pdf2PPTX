#!/usr/bin/env python3
"""页面级「弧形对象」扫描：不用看图，自动列出该页哪些色块是弧形/圆角/折线/矩形。

为什么需要它：`mean_blur` / `ink_*` 测不出曲率，worker 也不会主动去怀疑某个块是弧。
结果是——只有人眼发现"这里变形了"才回头修。本工具把这一步自动化：
派单前扫一遍，就知道本页有几个弧形对象、必须用 `trace_shape.py` 等弧长重采样。

用法：
  python3 tools/arcscan.py --workdir W --page 64
  python3 tools/arcscan.py --workdir W --page 64 --min-area 0.2 --json arcs.json

判据（对每个色块的轮廓，等弧长 3px 重采样后）：
  - 30px 弦的中位矢高 < 0.6px            → straight（直线/矩形/折线）
  - 中位矢高 ≥ 0.6px 且转角分散（无长直段）→ arc（弧形，必须稠密采样）
  - 中位矢高 ≥ 0.6px 但只在少数点集中    → rounded（圆角矩形/胶囊，可用 round+adjust）
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trace_shape as ts  # noqa: E402


def candidates(im, min_area_px, max_colors=14):
    """按 16 级量化找主要色块，返回 [(hex, mask)]，只保留足够大的区域。"""
    h, w, _ = im.shape
    q = (im // 16).reshape(-1, 3)
    key = q[:, 0] * 10000 + q[:, 1] * 100 + q[:, 2]
    uniq, cnt = np.unique(key, return_counts=True)
    order = np.argsort(-cnt)
    out = []
    for i in order[:max_colors]:
        if cnt[i] < min_area_px:
            continue
        sel = key == uniq[i]
        sub = im.reshape(-1, 3)[sel]
        med = np.median(sub, axis=0)
        hexc = "#%02X%02X%02X" % tuple(int(v) for v in med)
        m = ts.color_mask(im, hexc, 20)
        blob = ts.pick_blob(m, None)
        if blob.sum() < min_area_px:
            continue
        out.append((hexc, blob, int(blob.sum())))
    return out


def classify(blob):
    filled = ts.close_mask(ts.fill_holes(blob), 4)
    raw = ts.trace_contour(filled)
    if len(raw) < 30:
        return None
    P, perim = ts.resample(ts.smooth_closed(np.array(raw, float), 7), 3.0)
    turns = ts.turn_angles(P)
    sag = ts.sagitta(P, 30.0)
    sag_med, sag_p90 = float(np.median(sag)), float(np.percentile(sag, 90))
    corner = int((turns > 25).sum())
    arc_mass = float(((turns > 2) & (turns <= 20)).mean())

    if sag_med < 0.6 and sag_p90 < 1.5:
        kind = "straight"
    elif corner <= max(2, int(0.03 * len(P))) and arc_mass > 0.5:
        kind = "arc"
    elif corner >= 2 and sag_med >= 0.6:
        kind = "rounded"
    else:
        kind = "arc"
    return {
        "perimeter_px": round(float(perim), 1),
        "sagitta_median_px": round(sag_med, 2),
        "sagitta_p90_px": round(sag_p90, 2),
        "corner_points": corner,
        "arc_turn_ratio": round(arc_mass, 2),
        "kind": kind,
        "points_needed": int(len(P)),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--min-area", type=float, default=0.3, help="占页面面积百分比下限")
    ap.add_argument("--json")
    a = ap.parse_args()

    im, path = ts.load_hires(a.workdir, a.page)
    H, W, _ = im.shape
    min_px = a.min_area / 100.0 * W * H

    rows = []
    kept = []  # 去重：同一形状的阴影带/抗锯齿带会以"近似色"重复出现
    for hexc, blob, area in candidates(im, min_px):
        dup = False
        for kb, ka in kept:
            inter = (blob & kb).sum()
            small = min(area, ka)
            if small and inter / small > 0.55:
                dup = True
                break
        if dup:
            continue
        info = classify(blob)
        if not info:
            continue
        ys, xs = np.nonzero(blob)
        info.update({
            "color": hexc,
            "area_pct": round(100.0 * area / (W * H), 2),
            "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
            "center_norm": [round(float(xs.mean()) / W, 4), round(float(ys.mean()) / H, 4)],
            "seed_norm": [round(float(np.median(xs)) / W, 4), round(float(np.median(ys)) / H, 4)],
        })
        kept.append((blob, area))
        rows.append(info)

    rows.sort(key=lambda r: -r["area_pct"])
    arcs = [r for r in rows if r["kind"] in ("arc", "rounded")]
    out = {
        "page": a.page,
        "image": str(path),
        "size_px": [W, H],
        "regions": len(rows),
        "arc_like": len(arcs),
        "needs_trace": [f'{r["color"]} @ {r["seed_norm"]}  ({r["kind"]}, 面积 {r["area_pct"]}%)'
                        for r in arcs],
        "detail": rows,
    }
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({k: out[k] for k in ("page", "regions", "arc_like", "needs_trace")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
