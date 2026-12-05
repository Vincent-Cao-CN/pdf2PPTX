#!/usr/bin/env python3
"""形状边界扫描：判断一块区域是矩形、折线多边形还是弧，并可直接输出多边形点列。

用法：
  python3 edgescan.py --workdir W --page 27 --color "#F0F7EE" --seed 1000,300
  python3 edgescan.py --workdir W --page 27 --color "#F0F7EE" --seed 1000,300 --emit-poly

输出：
  · 每条边（左/右/上/下）的起点、中点、终点 + 与轴对齐包围盒的最大偏差
  · 斜率是否恒定 → 判定矩形 / 折线（给出折点坐标）/ 疑似弧
  · --emit-poly 时打印可直接粘进模块的多边形点列

为什么需要它：设计稿里的大色块经常不是矩形（右缘外凸、底边右倾）。
肉眼看不出 15–20px 的偏差，而 mean_blur / diffmap 对这类错误几乎不敏感
（实测某页形状错 21px，mean_blur 只掉 0.02）。所以形状必须在画之前"测边"。
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


def find_run(mask_1d, seed, tol=12, min_len=60):
    runs, cur = [], None
    for i, v in enumerate(mask_1d):
        if v and cur is None:
            cur = i
        elif not v and cur is not None:
            runs.append((cur, i - 1)); cur = None
    if cur is not None:
        runs.append((cur, len(mask_1d) - 1))
    for r in runs:
        if r[0] - tol <= seed <= r[1] + tol and r[1] - r[0] >= min_len:
            return r
    return None


def robust_fit(pts):
    """对一条边做稳健直线拟合，返回 (斜率, 截距, rms, 内点)。"""
    xs = np.array([p for p, _ in pts], dtype=float)
    ys = np.array([v for _, v in pts], dtype=float)
    keep = np.ones(len(xs), bool)
    for _ in range(2):
        if keep.sum() < 4:
            break
        k, b = np.polyfit(xs[keep], ys[keep], 1)
        res = np.abs(ys - (k * xs + b))
        mad = np.median(res[keep]) or 1.0
        keep = res < max(3 * mad, 2.0)
    if keep.sum() < 4:
        return 0.0, float(np.median(ys)), float(1e9), keep
    k, b = np.polyfit(xs[keep], ys[keep], 1)
    rms = float(np.sqrt(((ys[keep] - (k * xs[keep] + b)) ** 2).mean()))
    return float(k), float(b), rms, keep


def edge_report(name, samples):
    """samples: [(pos, lo, hi)]；分别评估 lo/hi 两条边。"""
    if len(samples) < 5:
        return {"edge": name, "verdict": "样本不足"}
    out = {"edge": name}
    for tag, idx in (("lo", 1), ("hi", 2)):
        pts = [(smp[0], smp[idx]) for smp in samples]
        k, b, rms, keep = robust_fit(pts)
        vals = np.array([v for _, v in pts])
        out[tag] = {
            "slope": round(k, 3),
            "rms": round(rms, 1),
            "span": [round(float(vals.min()), 1), round(float(vals.max()), 1)],
            "kind": ("直线" if rms < 3 else "折线/弧"),
            "slanted": abs(k) > 0.03,
            "outliers": int((~keep).sum()),
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--color", required=True, help='"#RRGGBB" 目标填充色')
    ap.add_argument("--seed", required=True, help="x,y —— 该色块内部的一点（1080×608 基准）")
    ap.add_argument("--tol", type=int, default=12)
    ap.add_argument("--step", type=int, default=12)
    ap.add_argument("--emit-poly", action="store_true")
    ap.add_argument("--hires", action="store_true", help="用 2053px 高清裁片扫描（更准）")
    args = ap.parse_args()

    wd = Path(args.workdir).resolve()
    st = json.loads((wd / "STATE.json").read_text())
    entry = next(p for p in st["pages"] if p["page"] == args.page)
    path = wd / (entry["hires"] if args.hires else entry["src"])
    img = Image.open(path).convert("RGB")
    W, H = img.size
    scale = W / 1080.0
    a = np.asarray(img, dtype=np.int16)
    rgb = np.array([int(args.color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)])
    mask = (np.abs(a - rgb).max(axis=2) < args.tol)

    sx, sy = (float(v) for v in args.seed.split(","))
    seed_x, seed_y = int(sx * scale), int(sy * scale)

    rows = []
    for y in range(0, H, args.step):
        r = find_run(mask[y], seed_x, min_len=int(60 * scale))
        if r:
            rows.append((y / scale, r[0] / scale, r[1] / scale))
    cols = []
    for x in range(0, W, args.step):
        r = find_run(mask[:, x], seed_y, min_len=int(40 * scale))
        if r:
            cols.append((x / scale, r[0] / scale, r[1] / scale))

    print(f"页 {args.page}  颜色 {args.color}  种子 ({sx:.0f},{sy:.0f})  "
          f"{'hires' if args.hires else 'src'}  行样本 {len(rows)}  列样本 {len(cols)}")
    reports = [edge_report("左右缘（按 y 扫）", rows), edge_report("上下缘（按 x 扫）", cols)]
    straight_all, slanted_any = True, False
    for rep in reports:
        if rep.get("verdict") == "样本不足":
            print(f"  {rep['edge']}: 样本不足")
            continue
        for tag, cn in (("lo", "左/下缘"), ("hi", "右/上缘")):
            e = rep[tag]
            print(f"  {rep['edge']} {cn}: 斜率 {e['slope']:+.3f}  rms {e['rms']}px  "
                  f"范围 {e['span'][0]}..{e['span'][1]}  → {e['kind']}"
                  f"{'（斜边）' if e['slanted'] else ''}")
            if e["kind"] != "直线":
                straight_all = False
            if e["slanted"]:
                slanted_any = True

    if straight_all and not slanted_any:
        verdict = "四条边均为水平/垂直直线 → 矩形，可用 rect"
    elif straight_all:
        verdict = "四条边都是直线但存在斜边 → 梯形/平行四边形，用 _poly 四点"
    else:
        verdict = "存在折线/弧边 → 必须用 _poly（禁止用 rect/round 近似）"
    print(f"  判定：{verdict}")

    if args.emit_poly and rows:
        left = [(round(l, 1), round(y, 1)) for y, l, _ in rows]
        right = [(round(r, 1), round(y, 1)) for y, _, r in rows][::-1]
        pts = left + right
        step = max(1, len(pts) // 24)
        simp = [pts[i] for i in range(0, len(pts), step)]
        print("  _poly 点列（已抽稀，可直接粘贴）：")
        print("  " + ", ".join(f"({x:g}, {y:g})" for x, y in simp))


if __name__ == "__main__":
    main()
