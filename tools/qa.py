#!/usr/bin/env python3
"""单页质量校验：构建 → 渲染 → 与源页对比 → 输出数字指标（不输出大图）。"""

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from pptx import Presentation

CANVAS = (1280, 720)  # 默认 16:9；main() 会按 STATE.slide 比例覆盖
SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")


def load_state(workdir):
    return json.loads((Path(workdir) / "STATE.json").read_text())


def load_page(workdir, page):
    state = load_state(workdir)
    entry = next((p for p in state["pages"] if p["page"] == page), None)
    if entry is None:
        raise SystemExit(f"没有第 {page} 页")
    return state, entry


def build_page(workdir, entry, out_pptx):
    workdir = Path(workdir)
    sys.path.insert(0, str(workdir))
    module_path = workdir / entry["module"]
    if not module_path.exists():
        raise SystemExit(f"页面模块不存在：{module_path}")
    spec = importlib.util.spec_from_file_location(f"page_{entry['page']}", module_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    import pptx_kit as kit
    state = load_state(workdir)
    prs = kit.new_deck(state["slide"]["width_emu"], state["slide"]["height_emu"])
    before = len(prs.slides._sldIdLst)
    mod.build(prs)
    added = len(prs.slides._sldIdLst) - before
    if added != 1:
        raise SystemExit(f"build() 必须新增 1 张 slide，实际新增 {added} 张")
    prs.save(str(out_pptx))
    return out_pptx


def render_pptx(pptx, render_dir, page):
    if not SOFFICE:
        raise SystemExit("找不到 soffice，请安装 LibreOffice")
    render_dir = Path(render_dir)
    profile = tempfile.mkdtemp(prefix="lo_profile_")
    pdf = render_dir / f"p{page:03d}.pdf"
    subprocess.run([SOFFICE, "--headless", "--norestore",
                    f"-env:UserInstallation=file://{profile}",
                    "--convert-to", "pdf", "--outdir", str(render_dir), str(pptx)],
                   check=True, capture_output=True, text=True, timeout=180)
    png = render_dir / f"p{page:03d}.png"
    subprocess.run(["pdftoppm", "-r", "150", "-png", "-singlefile", str(pdf), str(png.with_suffix(""))],
                   check=True, capture_output=True, text=True)
    shutil.rmtree(profile, ignore_errors=True)
    return png


def canvas_for(state):
    """比对画布按幻灯片比例生成，避免竖版页被压成小黑块。"""
    w = float(state["slide"]["width_emu"]); h = float(state["slide"]["height_emu"])
    long_side = 1280
    if w >= h:
        return (long_side, max(1, int(round(long_side * h / w))))
    return (max(1, int(round(long_side * w / h))), long_side)


def contain(img, canvas=CANVAS):
    cw, ch = canvas
    want = cw / ch
    have = img.width / img.height
    if abs(have - want) / want <= 0.05:
        # 比例基本一致：直接拉伸到画布，源图与渲染图得到完全相同处理，指标才可比
        return img.resize((cw, ch), Image.LANCZOS)
    ratio = min(cw / img.width, ch / img.height)
    size = (max(1, int(img.width * ratio)), max(1, int(img.height * ratio)))
    resized = img.resize(size, Image.LANCZOS)
    # 补边用图像自身边缘色，避免 1px 白边把 ink 基准色带偏（源/渲染补边位置不同会导致指标失真）
    arr = np.asarray(img.convert("RGB"), dtype=np.int16)
    edge = np.concatenate([arr[0], arr[-1], arr[:, 0], arr[:, -1]])
    fill = tuple(int(v) for v in np.median(edge, axis=0))
    out = Image.new("RGB", canvas, fill)
    out.paste(resized, ((cw - size[0]) // 2, (ch - size[1]) // 2))
    return out


def blur_mean(a, b, radius=4):
    """模糊后的平均色差：剔除字形级高频噪声，只看版式/色块/位置是否对齐。"""
    ia = Image.fromarray(a.astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius))
    ib = Image.fromarray(b.astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius))
    return round(float(np.abs(np.asarray(ia, dtype=np.int16) - np.asarray(ib, dtype=np.int16)).mean()), 2)


def grid_stats(a, b, n=3):
    h, w = a.shape[:2]
    out = []
    for gy in range(n):
        row = []
        for gx in range(n):
            cell_a = a[gy * h // n:(gy + 1) * h // n, gx * w // n:(gx + 1) * w // n]
            cell_b = b[gy * h // n:(gy + 1) * h // n, gx * w // n:(gx + 1) * w // n]
            row.append(round(float(np.abs(cell_a - cell_b).mean()), 1))
        out.append(row)
    return out


def bg_from(arr, strip=3):
    """用内缩 strip 像素的边框条估计背景色，避开渲染产生的 1px 毛边。"""
    return np.median(np.concatenate([
        arr[strip:-strip, strip], arr[strip:-strip, -strip - 1],
        arr[strip], arr[-strip - 1]]), axis=0)


def ink_mask(arr, tol=18, bg=None):
    if bg is None:
        bg = bg_from(arr)
    return (np.abs(arr - bg).max(axis=2) > tol)


def dilate(mask, r=2):
    p = np.pad(mask, r, constant_values=False)
    out = np.zeros_like(mask)
    h, w = mask.shape
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            out |= p[dy:dy + h, dx:dx + w]
    return out


def ink_stats(a, b):
    bg = bg_from(a)          # 背景以源图为基准，两侧共用，避免各自取边导致口径不一致
    sa, rb = ink_mask(a, bg=bg), ink_mask(b, bg=bg)
    if sa.sum() == 0:
        return {"src_ink_pct": 0.0, "recall": 100.0, "precision": 100.0}
    recall = 100 * float((sa & dilate(rb)).sum()) / float(sa.sum())
    precision = 100.0 if rb.sum() == 0 else \
        100 * float((rb & dilate(sa)).sum()) / float(rb.sum())
    return {
        "src_ink_pct": round(100 * float(sa.mean()), 2),
        "recall": round(recall, 1),
        "precision": round(precision, 1),
    }


def top_colors(img, k=5, min_pct=1.0):
    a = np.asarray(img, dtype=np.uint16) >> 3
    q = (a[..., 0] * 32 + a[..., 1]) * 32 + a[..., 2]
    vals, counts = np.unique(q.ravel(), return_counts=True)
    order = np.argsort(-counts)[:k]
    total = q.size
    out = []
    for i in order:
        v = int(vals[i])
        r, g, b = (v // 1024) * 8, ((v // 32) % 32) * 8, (v % 32) * 8
        pct = 100 * counts[i] / total
        if pct >= min_pct:
            out.append({"rgb": f"#{r:02X}{g:02X}{b:02X}", "pct": round(float(pct), 2)})
    return out


def color_gaps(src_colors, ren_colors, tol=55):
    gaps = []
    for sc in src_colors:
        rgb = [int(sc["rgb"][i:i + 2], 16) for i in (1, 3, 5)]
        best = 999
        for rc in ren_colors:
            rgb2 = [int(rc["rgb"][i:i + 2], 16) for i in (1, 3, 5)]
            best = min(best, float(np.linalg.norm(np.array(rgb) - np.array(rgb2))))
        if best > tol:
            gaps.append({"src": sc["rgb"], "pct": sc["pct"], "nearest_dist": round(best, 1)})
    return gaps


def side_by_side(src_img, ren_img, out, width=800):
    half = width // 2 - 4
    def half_of(img):
        r = half / img.width
        return img.resize((half, max(1, int(img.height * r))), Image.LANCZOS)
    a, b = half_of(src_img), half_of(ren_img)
    label = 18
    sheet = Image.new("RGB", (width, max(a.height, b.height) + label), "white")
    d = ImageDraw.Draw(sheet)
    d.text((2, 3), "SOURCE", fill="black")
    d.text((half + 6, 3), "REBUILD", fill="black")
    sheet.paste(a, (0, label))
    sheet.paste(b, (half + 8, label))
    sheet.save(out, optimize=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--crop", help="x0,y0,x1,y1 比例；生成一张左右对照小图")
    ap.add_argument("--region", help="源页有效区域 x0,y0,x1,y1；默认用 STATE 里的 region/bbox")
    ap.add_argument("--save-region", action="store_true", help="把 --region 写回 STATE.json（等比钳制）")
    ap.add_argument("--threshold", type=int, default=12, help="像素色差阈值(0-255)")
    ap.add_argument("--pass-mean", type=float, default=6.0)
    ap.add_argument("--pass-pct", type=float, default=12.0)
    ap.add_argument("--pass-recall", type=float, default=95.0)
    ap.add_argument("--pass-precision", type=float, default=90.0)
    ap.add_argument("--pass-blur", type=float, default=4.0,
                    help="结构指标：模糊后平均色差阈值（密排页用它判断版式是否对齐）")
    args = ap.parse_args()

    workdir = Path(args.workdir).resolve()
    state, entry = load_page(workdir, args.page)

    if args.region:
        region = [float(v) for v in args.region.split(",")]
        if args.save_region:
            for p in state["pages"]:
                if p["page"] == args.page:
                    p["region"] = region
            tmp_state = workdir / "STATE.json.tmp"
            tmp_state.write_text(json.dumps(state, ensure_ascii=False, indent=1))
            import os
            os.replace(tmp_state, workdir / "STATE.json")
    else:
        region = entry.get("region") or entry["bbox"]

    render_dir = workdir / "render"
    render_dir.mkdir(exist_ok=True)

    pptx = render_dir / f"p{args.page:03d}.pptx"
    build_page(workdir, entry, pptx)
    png = render_pptx(pptx, render_dir, args.page)

    src = Image.open(workdir / entry["src"]).convert("RGB")
    x0, y0, x1, y1 = region
    src = src.crop((int(x0 * src.width), int(y0 * src.height),
                    int(x1 * src.width), int(y1 * src.height)))
    ren = Image.open(png).convert("RGB")

    canvas = canvas_for(state)
    src_c, ren_c = contain(src, canvas), contain(ren, canvas)
    a = np.asarray(src_c, dtype=np.int16)
    b = np.asarray(ren_c, dtype=np.int16)
    diff = np.abs(a - b)
    mean_abs = float(diff.mean())
    mean_blur = blur_mean(a, b)
    blur_cells = grid_stats(
        np.asarray(Image.fromarray(a.astype(np.uint8)).filter(ImageFilter.GaussianBlur(4)), dtype=np.int16),
        np.asarray(Image.fromarray(b.astype(np.uint8)).filter(ImageFilter.GaussianBlur(4)), dtype=np.int16))
    pct_over = float((diff.max(axis=2) > args.threshold).mean() * 100)
    cells = grid_stats(a, b)
    worst = sorted(
        ({"cell": f"r{r + 1}c{c + 1}", "mae": cells[r][c]} for r in range(3) for c in range(3)),
        key=lambda d: -d["mae"])[:3]
    for w in worst:
        r, c = int(w["cell"][1]) - 1, int(w["cell"][3]) - 1
        w["box"] = [round(c / 3, 3), round(r / 3, 3), round((c + 1) / 3, 3), round((r + 1) / 3, 3)]

    oob_names = out_of_bounds(Presentation(str(pptx)).slides[0])
    ratio = ink_ratio(a, b, bg_from(a))
    src_colors = top_colors(src_c)
    ren_colors = top_colors(ren_c)
    gaps = color_gaps(src_colors, ren_colors)
    ink = ink_stats(a, b)

    score = round(100 * (1 - mean_abs / 255), 1)
    passed = (mean_abs <= args.pass_mean and pct_over <= args.pass_pct
              and ink["recall"] >= args.pass_recall
              and ink["precision"] >= args.pass_precision)
    structural_ok = (mean_blur <= args.pass_blur and ink["recall"] >= args.pass_recall)

    result = {
        "page": args.page,
        "score": score,
        "mean_abs": round(mean_abs, 2),
        "mean_blur": mean_blur,
        "pct_over_threshold": round(pct_over, 2),
        "threshold": args.threshold,
        "passed": passed,
        "structural_ok": structural_ok,
        "grid_mae": cells,
        "grid_mae_blur": blur_cells,
        "worst_cells": worst,
        "worst_blur_cells": sorted(
            ({"cell": f"r{r + 1}c{c + 1}", "mae": blur_cells[r][c],
              "box": [round(c / 3, 3), round(r / 3, 3), round((c + 1) / 3, 3), round((r + 1) / 3, 3)]}
             for r in range(3) for c in range(3)), key=lambda d: -d["mae"])[:3],
        "source_colors": src_colors,
        "rebuild_colors": ren_colors,
        "color_gaps": gaps,
        "ink": ink,
        "ppt_shape_count": len(pptx_slide_shapes(pptx)),
        "out_of_bounds": oob_names,
        "ink_ratio": ratio,
    }
    qa_path = workdir / "qa" / f"p{args.page:03d}.json"
    prev_rounds = 0
    prev_metrics = None
    if qa_path.exists():
        try:
            prev = json.loads(qa_path.read_text())
            prev_rounds = int(prev.get("rounds", 0))
            prev_metrics = (prev.get("mean_blur"), prev.get("ink", {}).get("recall"))
        except Exception:
            prev_rounds, prev_metrics = 0, None
    result["rounds"] = prev_rounds + 1
    qa_path.parent.mkdir(exist_ok=True)
    qa_path.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    if result["rounds"] > 3:
        print(f"!! BUDGET_EXCEEDED page {args.page} rounds={result['rounds']} (>3)")

    # 无显著提升就停：避免为了 0.1 分反复重生（实测有页跑到 38 轮）
    if prev_metrics and prev_metrics[0] is not None and prev_metrics[1] is not None:
        db = prev_metrics[0] - mean_blur
        dr = ink["recall"] - prev_metrics[1]
        if db < 0.3 and dr < 1.0:
            print(f"!! NO_SIGNIFICANT_GAIN 本轮 mean_blur {db:+.2f} / recall {dr:+.1f}% "
                  f"（阈值：blur≥0.3 或 recall≥1%）→ 建议停止，别再迭代")

    print(f"P{args.page:03d} rounds={result['rounds']} score={score} mean={mean_abs:.2f} "
          f"mean_blur={mean_blur:.2f} pct>{args.threshold}={pct_over:.2f}% "
          f"ink_recall={ink['recall']}% ink_precision={ink['precision']}% "
          f"ink_ratio={ratio} oob={len(oob_names)} "
          f"pass={'yes' if passed else 'NO'} structural={'yes' if structural_ok else 'NO'} "
          f"shapes={result['ppt_shape_count']}")
    print("grid mae (3x3):")
    for row in cells:
        print("  " + " ".join(f"{v:5.1f}" for v in row))
    if worst:
        w = worst[0]
        print(f"worst cell {w['cell']} mae={w['mae']} box={w['box']}")
    print("blur mae (3x3, 结构误差):")
    for row in blur_cells:
        print("  " + " ".join(f"{v:5.1f}" for v in row))
    for g in gaps[:3]:
        print(f"color gap {g['src']} {g['pct']}% nearest={g['nearest_dist']}")
    if not gaps:
        print("color gap none (top5 matched)")

    if args.crop:
        bx = [float(v) for v in args.crop.split(",")]
        cs = src.crop((int(bx[0] * src.width), int(bx[1] * src.height),
                       int(bx[2] * src.width), int(bx[3] * src.height)))
        cr = ren.crop((int(bx[0] * ren.width), int(bx[1] * ren.height),
                       int(bx[2] * ren.width), int(bx[3] * ren.height)))
        out = workdir / "crops" / f"p{args.page:03d}_cmp.png"
        out.parent.mkdir(exist_ok=True)
        side_by_side(cs, cr, out)
        print(f"crop {out} {Image.open(out).size[0]}x{Image.open(out).size[1]} "
              f"{out.stat().st_size // 1024}KB")


def out_of_bounds(slide, tol=0.002):
    """统计越界形状：允许 0.2% 的容差（渲染取整）。"""
    W, H = slide.part.package.presentation_part.presentation.slide_width, \
        slide.part.package.presentation_part.presentation.slide_height
    bad = []
    for sh in slide.shapes:
        try:
            l, t, w, h = sh.left, sh.top, sh.width, sh.height
        except Exception:
            continue
        if l is None:
            continue
        if l < -tol * W or t < -tol * H or l + w > W * (1 + tol) or t + h > H * (1 + tol):
            bad.append(sh.name)
    return bad


def ink_ratio(a, b, bg, tol=18):
    """源/重建的墨量比：抓字重、字号、填充密度这类"形状对但分量不对"。"""
    sa = (np.abs(a - bg).max(axis=2) > tol)
    rb = (np.abs(b - bg).max(axis=2) > tol)
    if sa.sum() == 0:
        return None
    return round(float(rb.sum()) / float(sa.sum()), 2)


def pptx_slide_shapes(pptx):
    from pptx import Presentation
    prs = Presentation(str(pptx))
    return list(prs.slides[0].shapes)


if __name__ == "__main__":
    main()
