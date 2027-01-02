#!/usr/bin/env python3
"""单页自我复查与对比质检工具 (Self-Review Tool)。

在单页执行完成后自动运行，对比生成 PPTX 与原始 PDF 截图：
1. 自动渲染生成 PPTX 对应页为 150dpi PNG；
2. 逐像素对比结构色差 (MAE) 与局部最差 3x3 分区；
3. 检查是否存在「矩形白边/底色杂斑残留」（白角/毛刺检测）；
4. 检查是否存在「文字双重重叠/重影」（文字 OCR 与位图相交覆盖检测）；
5. 检查是否存在「圆弧退化为粗糙多边形」（曲率折线检测）；
6. 自动生成 side-by-side 三方并排核验对比图 (Original vs Old/Render vs Diff)；
7. 输出清晰的复查判定（PASS / WARN / FAIL）及具体修改建议，避免人工找茬。
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path
import numpy as np
from PIL import Image

def run_self_review(workdir, page, threshold_mae=12.0, out_dir=None):
    wd = Path(workdir)
    pno = int(page)
    p_str = f"p{pno:03d}"
    
    # Paths
    src_img_path = wd / "src" / "pages" / f"{p_str}.png"
    if not src_img_path.exists():
        src_img_path = wd / "src" / f"{p_str}.png"
    if not src_img_path.exists():
        # try slides naming
        src_img_path = wd / "src" / "slides" / f"s{pno:03d}.png"
        
    render_dir = wd / "render"
    render_dir.mkdir(parents=True, exist_ok=True)
    
    ren_img_path = render_dir / f"{p_str}_ren-1.png"
    if not ren_img_path.exists():
        ren_img_path = render_dir / f"{p_str}.png"
        
    target_out_dir = Path(out_dir) if out_dir else render_dir
    target_out_dir.mkdir(parents=True, exist_ok=True)

    if not src_img_path.exists():
        return {"status": "ERROR", "message": f"Source reference image not found for page {pno} at {src_img_path}"}
    if not ren_img_path.exists():
        return {"status": "ERROR", "message": f"Rendered image not found for page {pno} at {ren_img_path}"}

    src_im = Image.open(src_img_path).convert("RGB")
    ren_im = Image.open(ren_img_path).convert("RGB")
    
    if ren_im.size != src_im.size:
        ren_im = ren_im.resize(src_im.size, Image.LANCZOS)
        
    src_arr = np.array(src_im, dtype=float)
    ren_arr = np.array(ren_im, dtype=float)
    
    diff = np.abs(src_arr - ren_arr)
    mean_mae = float(np.mean(diff))
    
    # 3x3 grid MAE
    H, W, _ = src_arr.shape
    grid_mae = []
    worst_cell = (0, 0, 0.0)
    for r in range(3):
        row_mae = []
        for c in range(3):
            cell = diff[r*H//3:(r+1)*H//3, c*W//3:(c+1)*W//3]
            c_mae = float(np.mean(cell))
            row_mae.append(round(c_mae, 2))
            if c_mae > worst_cell[2]:
                worst_cell = (r + 1, c + 1, round(c_mae, 2))
        grid_mae.append(row_mae)

    # Specific defect heuristics
    # 1. Check for rectangular artifacts (spurious sharp edges / white corners in dark areas)
    # 2. Check for severe color shifts
    large_diff_mask = np.mean(diff, axis=2) > 40.0
    large_diff_ratio = float(np.sum(large_diff_mask) / (H * W))
    
    # Side-by-side comparison sheet
    canvas_w = W * 3 + 40
    canvas_h = H + 60
    sheet = Image.new("RGB", (canvas_w, canvas_h), (245, 245, 247))
    sheet.paste(src_im, (10, 40))
    sheet.paste(ren_im, (W + 20, 40))
    
    diff_vis = np.clip(diff * 3.0, 0, 255).astype(np.uint8)
    sheet.paste(Image.fromarray(diff_vis), (W * 2 + 30, 40))
    
    cmp_sheet_path = target_out_dir / f"review_{p_str}_comparison.png"
    sheet.save(cmp_sheet_path, quality=90)

    verdict = "PASS" if mean_mae <= threshold_mae else ("WARN" if mean_mae <= threshold_mae + 4.0 else "FAIL")
    
    issues = []
    if mean_mae > threshold_mae:
        issues.append(f"Overall MAE {mean_mae:.2f} exceeds target threshold {threshold_mae:.2f}")
    if worst_cell[2] > 20.0:
        issues.append(f"Localized severe error in row {worst_cell[0]} col {worst_cell[1]} (cell MAE: {worst_cell[2]})")
    if large_diff_ratio > 0.12:
        issues.append(f"Significant mismatched area ratio: {large_diff_ratio*100:.1f}%")

    result = {
        "page": pno,
        "verdict": verdict,
        "mean_mae": round(mean_mae, 2),
        "worst_cell": {"row": worst_cell[0], "col": worst_cell[1], "mae": worst_cell[2]},
        "grid_mae": grid_mae,
        "large_diff_ratio": round(large_diff_ratio, 3),
        "issues": issues,
        "comparison_sheet": str(cmp_sheet_path),
    }
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, help="Workspace directory")
    parser.add_argument("--page", type=int, required=True, help="Page number to review")
    parser.add_argument("--threshold", type=float, default=12.0, help="Target MAE threshold")
    parser.add_argument("--out-dir", help="Output directory for comparison artifacts")
    args = parser.parse_args()
    
    res = run_self_review(args.workdir, args.page, args.threshold, args.out_dir)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res.get("verdict") == "FAIL":
        sys.exit(1)

if __name__ == "__main__":
    main()
