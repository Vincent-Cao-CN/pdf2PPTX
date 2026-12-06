#!/usr/bin/env python3
"""版式几何检查：分隔线位置、文字行距/基线、四边裁切（只输出数字）。

三项检查，都针对"像素色差抓不到、但肉眼一看就不对"的问题：

A. 分隔线一致性：页内的竖向分隔线，源图与重建的 x 位置是否一致（容差 3px）。
   典型问题：四条分栏线全画错位，`mean_blur` 几乎不动。

B. 文字行带：把页面当"行剖面"，找出每一行文字的墨迹带，比较行数、
   行中心偏移、平均行距。用于抓"行距被压""整体上下移"。

C. 四边裁切：检查图像最外 2px 是否有内容（贴边/被裁），分左右上下报告。

用法：
  python3 layoutcheck.py --workdir W --page 22
  python3 layoutcheck.py --workdir W --page 22 --rules vertical
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

W_BASE, H_BASE = 1080, 608


def load(path):
    return np.asarray(Image.open(path).convert("RGB").resize((W_BASE, H_BASE), Image.LANCZOS),
                      dtype=np.int16)


def dark_mask(a, thr=160):
    return a.max(axis=2) < thr


def vertical_rules(mask, min_cover=0.35, max_width=4):
    """返回竖线的 x 中心列表（连续列合并）。虚线用"内容带内覆盖率"判定。"""
    band = mask[int(mask.shape[0] * 0.08):int(mask.shape[0] * 0.92)]
    cover = band.mean(axis=0)
    cols = cover > min_cover
    out, run = [], None
    for x in range(len(cols)):
        if cols[x] and run is None:
            run = x
        elif not cols[x] and run is not None:
            if x - run <= max_width:
                out.append(round((run + x - 1) / 2, 1))
            run = None
    if run is not None and len(cols) - run <= max_width:
        out.append(round((run + len(cols) - 1) / 2, 1))
    return out


def text_bands(mask, min_rows=2, min_pixels=6):
    """按行剖面找文字带，返回 [(y_start, y_end, y_center)]。"""
    prof = mask.sum(axis=1)
    bands, run = [], None
    for y in range(len(prof)):
        v = prof[y] >= min_pixels
        if v and run is None:
            run = y
        elif not v and run is not None:
            if y - run >= min_rows:
                bands.append((run, y - 1, (run + y - 1) / 2))
            run = None
    if run is not None and len(prof) - run >= min_rows:
        bands.append((run, len(prof) - 1, (run + len(prof) - 1) / 2))
    return bands


def edge_clip(a, bg, band=2, tol=18):
    """四边各自最外 band 像素里，与背景差异明显的内容占比。"""
    m = (np.abs(a - bg).max(axis=2) > tol)
    return {
        "left": round(float(m[:, :band].mean()) * 100, 2),
        "right": round(float(m[:, -band:].mean()) * 100, 2),
        "top": round(float(m[:band, :].mean()) * 100, 2),
        "bottom": round(float(m[-band:, :].mean()) * 100, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--rules", default="vertical", choices=["vertical", "horizontal", "both"])
    ap.add_argument("--tol", type=float, default=3.0, help="位置容差（px）")
    ap.add_argument("--min-cover", type=float, default=0.35,
                    help="竖线判定：该列在内容带内被判为墨迹的行占比（虚线也可用）")
    args = ap.parse_args()

    wd = Path(args.workdir).resolve()
    st = json.loads((wd / "STATE.json").read_text())
    e = next(p for p in st["pages"] if p["page"] == args.page)
    src = load(wd / e["src"])
    ren_img = Image.open(wd / "render" / f"p{args.page:03d}.png")
    ren = np.asarray(ren_img.convert("RGB").resize((W_BASE, H_BASE), Image.LANCZOS), dtype=np.int16)

    ms, mr = dark_mask(src), dark_mask(ren)
    print(f"页 {args.page}")

    # A. 分隔线
    for axis in (["vertical"] if args.rules == "vertical" else
                 ["horizontal"] if args.rules == "horizontal" else ["vertical", "horizontal"]):
        if axis == "vertical":
            rs, rr = vertical_rules(ms, args.min_cover), vertical_rules(mr, args.min_cover)
        else:
            rs, rr = vertical_rules(ms.T, args.min_cover), vertical_rules(mr.T, args.min_cover)
        print(f"  A. {axis} 分隔线：源 {rs}")
        print(f"                 重建 {rr}")
        if len(rs) == len(rr):
            diffs = [round(b - a, 1) for a, b in zip(rs, rr)]
            bad = [d for d in diffs if abs(d) > args.tol]
            print(f"                 逐条偏差 {diffs}  → {'OK' if not bad else f'{len(bad)} 条超差'}")
        else:
            print(f"                 数量不一致（{len(rs)} vs {len(rr)}）→ 需人工核对")

    # B. 文字行带
    bs, br = text_bands(ms), text_bands(mr)
    print(f"  B. 文字行带：源 {len(bs)} 行 / 重建 {len(br)} 行")
    if len(bs) > 1 and len(br) > 1:
        # 按最近邻配对，避免「行带合并不一致」导致按序号错配
        cs = [b[2] for b in bs]; cr = [b[2] for b in br]
        pairs = [(c, min(cr, key=lambda v: abs(v - c))) for c in cs]
        d = [round(b - a, 1) for a, b in pairs]
        worst = max(d, key=abs)
        unmatched = len([1 for c in cs if min(abs(v - c) for v in cr) > 12])
        sp_s = round(float(np.mean(np.diff(cs))), 1)
        sp_r = round(float(np.mean(np.diff(cr))), 1)
        print(f"                 行中心偏差 {d}（最大 {worst}px，未配对 {unmatched} 行）")
        print(f"                 平均行距 源 {sp_s}px / 重建 {sp_r}px（比 {sp_r/sp_s if sp_s else 0:.2f}）")
        print(f"                 → {'OK' if abs(worst) <= 8 and unmatched == 0 else '超差：行带整体偏移或漏行'}")
    else:
        print("                 行数不足，无法比较")

    # D. 页面外框（源图四边最外 2px 若是统一浅色线，说明有一圈描边）
    def frame(a, band=2):
        out = {}
        for name, strip in (("上", a[:band]), ("下", a[-band:]), ("左", a[:, :band]), ("右", a[:, -band:])):
            v = strip.reshape(-1, 3).astype(float)
            m, sd = v.mean(axis=0), v.std(axis=0).mean()
            out[name] = (tuple(int(x) for x in m), round(float(sd), 1))
        return out
    fs, fr = frame(src), frame(ren)
    print(f"  D. 页面外框  源 {fs}")
    print(f"               重建 {fr}")
    has_frame = [k for k, (m, sd) in fs.items() if sd < 8 and min(m) < 250]
    lost = [k for k in has_frame if min(fr[k][0]) >= 253]
    if has_frame:
        print(f"                 源图有边缘线：{has_frame} → 重建丢失：{lost if lost else '无'}")
    else:
        print("                 源图无边缘线")

    # C. 四边裁切
    bg = np.median(np.concatenate([src[3:-3, 3], src[3:-3, -4], src[3], src[-4]]), axis=0)
    cs, cr = edge_clip(src, bg), edge_clip(ren, bg)
    print(f"  C. 四边内容占比(%)  源 {cs}")
    print(f"                     重建 {cr}")
    over = {k: v for k, v in cr.items() if v > cs[k] + 5}
    print(f"                 → {'无异常' if not over else f'疑似贴边/被裁：{over}'}")


if __name__ == "__main__":
    main()
