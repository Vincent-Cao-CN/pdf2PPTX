#!/usr/bin/env python3
"""按颜色抠出「弧形/叶形/花瓣」轮廓，等弧长重采样后交给 freeform 画。

解决的问题：用「边扫描取交点 / 凸包」得到的少量顶点画自由轮廓时，长边会被拉成
一条弦、转角全挤在角上，视觉上就是折角（实测 11 个顶点、单点转角最大 104°）。
沿真实轮廓按弧长步长 ≤3px 重采样后，13.3in 画布上肉眼不可辨折角。

用法：
  # 打印可粘贴的归一化点列 + 转角/矢高报告
  python3 tools/trace_shape.py --workdir W --page 64 --color "#A02818" --seed 0.15,0.50

  # 只出诊断（不打印点列）
  python3 tools/trace_shape.py --workdir W --page 64 --color "#A02818" --seed 0.15,0.50 --check

  # 存 JSON 供后续脚本使用
  python3 tools/trace_shape.py ... --json out.json

判据（--check 会给结论）：
  - 单点转角 ≤15°（弧段不允许出现折角）
  - 30px 弦的矢高 ≤2px（弦离真实轮廓的最大距离）
"""

import argparse
import json
import math
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

NBRS = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]


def load_hires(workdir, page):
    state = json.loads((Path(workdir) / "STATE.json").read_text())
    for p in state["pages"]:
        if p["page"] == page:
            path = Path(workdir) / (p.get("hires") or p["src"])
            return np.asarray(Image.open(path).convert("RGB")).astype(int), path
    sys.exit(f"page {page} not in STATE.json")


def color_mask(im, hex_color, tol):
    c = np.array([int(hex_color[i:i + 2], 16) for i in (1, 3, 5)])
    return np.abs(im - c).max(axis=2) < tol


def pick_blob(mask, seed):
    """取包含 seed 的连通域（8 连通）；seed 给不到时退化为最大连通域。"""
    h, w = mask.shape
    seen = np.zeros((h, w), bool)
    if seed is not None:
        sy, sx = seed
        if not mask[sy, sx]:
            # 在 seed 附近 15px 内找一个前景点
            for r in range(1, 16):
                ys, xs = np.nonzero(mask[max(0, sy - r):sy + r + 1, max(0, sx - r):sx + r + 1])
                if len(ys):
                    sy = max(0, sy - r) + ys[0]
                    sx = max(0, sx - r) + xs[0]
                    break
            else:
                sys.exit("seed 处没有该颜色的像素，换个 seed 或调大 --tol")
        starts = [(sy, sx)]
    else:
        starts = [(int(y), int(x)) for y, x in zip(*np.nonzero(mask))]

    best = np.zeros((h, w), bool)
    best_n = 0
    for st in starts:
        if seen[st] or not mask[st]:
            continue
        q = deque([st])
        seen[st] = True
        cells = []
        while q:
            a, b = q.popleft()
            cells.append((a, b))
            for dy, dx in NBRS:
                na, nb = a + dy, b + dx
                if 0 <= na < h and 0 <= nb < w and mask[na, nb] and not seen[na, nb]:
                    seen[na, nb] = True
                    q.append((na, nb))
        if len(cells) > best_n:
            best_n = len(cells)
            ysc = np.array([c[0] for c in cells])
            xsc = np.array([c[1] for c in cells])
            best = np.zeros((h, w), bool)
            best[ysc, xsc] = True
        if seed is not None:
            break
    return best


def fill_holes(m):
    """把内部空洞（文字、图标）填平，只保留外轮廓。"""
    ys, xs = np.nonzero(m)
    if not len(ys):
        return m
    y0, y1, x0, x1 = ys.min() - 1, ys.max() + 1, xs.min() - 1, xs.max() + 1
    sub = m[y0:y1 + 1, x0:x1 + 1]
    h, w = sub.shape
    bg = np.zeros((h, w), bool)
    q = deque()
    for i in range(h):
        for j in (0, w - 1):
            if not sub[i, j] and not bg[i, j]:
                bg[i, j] = True
                q.append((i, j))
    for j in range(w):
        for i in (0, h - 1):
            if not sub[i, j] and not bg[i, j]:
                bg[i, j] = True
                q.append((i, j))
    while q:
        a, b = q.popleft()
        for dy, dx in NBRS:
            na, nb = a + dy, b + dx
            if 0 <= na < h and 0 <= nb < w and not sub[na, nb] and not bg[na, nb]:
                bg[na, nb] = True
                q.append((na, nb))
    out = np.zeros_like(m)
    out[y0:y1 + 1, x0:x1 + 1] = ~bg
    return out


def dilate(m, r):
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dy == 0 and dx == 0:
                continue
            out |= np.roll(np.roll(m, dy, 0), dx, 1)
    return out


def erode(m, r):
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dy == 0 and dx == 0:
                continue
            out &= np.roll(np.roll(m, dy, 0), dx, 1)
    return out


def close_mask(m, r=3):
    """闭运算：弥合被文字/细线切开的裂缝（否则轮廓会沿裂缝向形内拐）。"""
    return erode(dilate(m, r), r) if r > 0 else m


def trace_contour(m, max_steps=2_000_000):
    """Moore 邻域轮廓跟踪，返回顺时针有序边界点 [(y,x)]。"""
    ys, xs = np.nonzero(m)
    i = int(np.argmin(ys * 100000 + xs))
    start = (int(ys[i]), int(xs[i]))
    contour = [start]
    cur, back = start, (0, -1)
    for _ in range(max_steps):
        k0 = NBRS.index(back)
        nxt = None
        for k in range(8):
            idx = (k0 + k) % 8
            dy, dx = NBRS[idx]
            ny, nx = cur[0] + dy, cur[1] + dx
            if 0 <= ny < m.shape[0] and 0 <= nx < m.shape[1] and m[ny, nx]:
                nxt = (ny, nx)
                back = NBRS[(idx - 1) % 8]
                break
        if nxt is None:
            break
        cur = nxt
        if cur == start and len(contour) > 2:
            break
        contour.append(cur)
    return contour


def smooth_closed(P, win):
    """闭合轮廓滑动平均，去掉栅格阶梯（1px 阶跃会产生 45° 假转角）。"""
    if win < 3:
        return P
    P = np.asarray(P, float)
    n = len(P)
    k = np.ones(win) / win
    out = np.empty_like(P)
    for d in range(2):
        col = P[:, d]
        pad = np.concatenate([col[-win:], col, col[:win]])
        out[:, d] = np.convolve(pad, k, mode="same")[win:win + n]
    return out


def resample(pts, step):
    """按弧长等步长重采样（闭合）。"""
    P = np.array(pts, float)
    P = np.vstack([P, P[:1]])
    d = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(d)])
    total = s[-1]
    n = max(8, int(round(total / step)))
    targets = np.linspace(0, total, n, endpoint=False)
    out = []
    j = 0
    for t in targets:
        while j < len(s) - 2 and s[j + 1] < t:
            j += 1
        seg = s[j + 1] - s[j]
        w = 0 if seg == 0 else (t - s[j]) / seg
        out.append(P[j] + w * (P[j + 1] - P[j]))
    return np.array(out), total


def turn_angles(P):
    n = len(P)
    out = []
    for i in range(n):
        a, b, c = P[i - 1], P[i], P[(i + 1) % n]
        v1, v2 = b - a, c - b
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if l1 < 1e-6 or l2 < 1e-6:
            continue
        cross = v1[0] * v2[1] - v1[1] * v2[0]
        dot = float(np.dot(v1, v2))
        out.append(abs(math.degrees(math.atan2(cross, dot))))
    return np.array(out)


def sagitta(P, chord_px=30.0):
    """沿闭合折线取定长弧窗，算窗口内各点到窗口弦的最大距离（弦高）。"""
    n = len(P)
    seg = np.linalg.norm(np.diff(np.vstack([P, P[:1]]), axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    total = cum[-1]
    vals = []
    for t0 in np.arange(0, total - chord_px, max(2.0, chord_px / 6)):
        # 取 [t0, t0+chord] 内的点
        idx = [i for i in range(n) if t0 <= cum[i % n] <= t0 + chord_px] if t0 + chord_px <= total else []
        if len(idx) < 3:
            continue
        pts = P[np.array(idx) % n]
        A, B = pts[0], pts[-1]
        d = B - A
        L = np.linalg.norm(d)
        if L < 1e-6:
            continue
        nvec = np.array([-d[1], d[0]]) / L
        vals.append(float(np.abs((pts - A) @ nvec).max()))
    return np.array(vals) if vals else np.array([0.0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--color", required=True, help='例如 "#A02818"')
    ap.add_argument("--seed", help="归一化坐标 x,y（0–1），指向该形状内部一点")
    ap.add_argument("--tol", type=int, default=24)
    ap.add_argument("--step", type=float, default=3.0, help="弧长采样步长(px)，≤3")
    ap.add_argument("--close", type=int, default=4,
                    help="闭运算半径，弥合被文字/细线切开的裂缝；细长飘带可用 6–8")
    ap.add_argument("--smooth", type=int, default=7,
                    help="轮廓平滑窗口(px)，去掉栅格阶梯；0=关")
    ap.add_argument("--box", help="限定搜索窗口 x0,y0,x1,y1（归一化）；同色元素散落多处时必须给")
    ap.add_argument("--check", action="store_true", help="只出诊断，不打印点列")
    ap.add_argument("--json", help="把点列与诊断写到该文件")
    ap.add_argument("--decimals", type=int, default=5)
    a = ap.parse_args()

    im, path = load_hires(a.workdir, a.page)
    H, W, _ = im.shape
    offx = offy = 0
    if a.box:
        bx = [float(v) for v in a.box.split(",")]
        offx, offy = int(bx[0] * W), int(bx[1] * H)
        im = im[offy:int(bx[3] * H), offx:int(bx[2] * W)]
    mask = color_mask(im, a.color, a.tol)

    seed = None
    if a.seed:
        sx, sy = [float(v) for v in a.seed.split(",")]
        seed = (int(round(sy * H)) - offy, int(round(sx * W)) - offx)

    blob = pick_blob(mask, seed)
    if blob.sum() == 0:
        sys.exit("没有找到该颜色的连通域")
    filled = close_mask(fill_holes(blob), a.close)
    raw = trace_contour(filled)
    sm = smooth_closed(np.array(raw, float), a.smooth)
    P, perim = resample(sm, a.step)
    turns = turn_angles(P)
    sag = sagitta(P, 30.0)

    diag = {
        "page": a.page,
        "color": a.color,
        "image": str(path),
        "size_px": [W, H],
        "blob_area_px": int(filled.sum()),
        "perimeter_px": round(float(perim), 1),
        "points": int(len(P)),
        "step_px": a.step,
        "max_turn_deg": round(float(turns.max()), 1),
        "turn_gt15": int((turns > 15).sum()),
        "sagitta_max_px": round(float(sag.max()), 2),
        "sagitta_p95_px": round(float(np.percentile(sag, 95)), 2),
        "smooth_win": a.smooth,
        "verdict": "ok" if (turns.max() <= 15 and np.percentile(sag, 95) <= 2.0) else "faceted",
    }

    pts_norm = [(round((float(x) + offx) / W, a.decimals), round((float(y) + offy) / H, a.decimals))
                for y, x in [(p[0], p[1]) for p in P]]

    if a.json:
        Path(a.json).write_text(json.dumps(
            {**diag, "points_norm": pts_norm}, ensure_ascii=False, indent=1))
        print(f"written {a.json}")

    print(json.dumps(diag, ensure_ascii=False))
    if not a.check:
        print(f"# {len(pts_norm)} 点，弧长步长 {a.step}px；粘贴到 poly() 的 pts 列表：")
        rows = []
        for i in range(0, len(pts_norm), 4):
            rows.append("    " + ", ".join(f"({x}, {y})" for x, y in pts_norm[i:i + 4]) + ",")
        print("\n".join(rows))
    if diag["verdict"] != "ok":
        print("!! 仍有折角：单点转角 >15° 或矢高 >2px，检查 --tol/--seed 是否串到相邻元素，"
              "或把 --step 调小（1.5–2px）", file=sys.stderr)


if __name__ == "__main__":
    main()
