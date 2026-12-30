#!/usr/bin/env python3
"""字号反推与排版体检（秒级，不渲染）。

一、字号反推（CJK 行宽法）
  汉字是全角等宽：1 个字宽 ≈ 1 em，所以  em ≈ 行宽 / 全角单位数。
  给定一行文字的实测宽度（像素或页面比例），反推字号 pt；先算再画，少一轮试错。
  实测（4 份中文矢量 PPT PDF、2400+ 行）：中文为主的行中位误差约 1%，
  95% 以上行在 ±5% 内；英文/数字为主的行误差 ±10% 以上，只作起点。

  用法：
    python3 typography.py --text "提升学生正向幸福感的课堂领导力" --width-px 336 --dpi 150
    python3 typography.py --text "核心结论" --width-frac 0.18            # 宽度占页宽比例
    python3 typography.py --text "..." --width-px 330 --image-width-px 2053   # 13.333in 宽图

二、排版体检（lint）
  动态执行页面模块的 build(prs)，记录每次 k.text(...) 调用（模板约定 import pptx_kit as k），检查：
    - 字号 < 6pt（--min-pt）
    - 预计换行/溢出：文字所需宽度（字宽）× 字号 超过文本框可容纳宽度 5% 以上（竖排看框高）
    - 正文全加粗：≥6 个文本框且 >85% 为粗体（--min-boxes / --bold-ratio）
  用法：
    python3 typography.py --lint W/pages/s012.py [--workdir W] [--strict] [--json]
    python3 typography.py W/pages/s012.py [--workdir W]
  退出码：0 无告警；1 --strict 下有告警，或模块执行失败。
"""

import argparse
import importlib.util
import inspect
import json
import sys
from pathlib import Path

SLIDE_WIDTH_IN = 13.333

# 半角字符的前进宽（em）；来自 NBLM2PPTX macos-app/crates/n2p-build/src/fontsize.rs
_NARROW = set("iljI!.,:;'\"|/\\")
_WIDE = set("mwMW")
_MEDIUM = set("frt()[]-\u2013")
WIDTH_TOLERANCE = 1.05  # 文字宽度超过框宽 5% 以上才提示，容忍估算误差


def half_advance(c):
    if c == " ":
        return 0.28
    if c in _NARROW:
        return 0.28
    if c in _WIDE:
        return 0.85
    if c in _MEDIUM:
        return 0.35
    if c.isascii() and c.isdigit():
        return 0.55
    if c.isascii() and c.isupper():
        return 0.62
    return 0.52


def is_fullwidth(c):
    o = ord(c)
    return (0x1100 <= o <= 0x115F or 0x2E80 <= o <= 0x303E or 0x3041 <= o <= 0x33FF
            or 0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF or 0xA000 <= o <= 0xA4CF
            or 0xAC00 <= o <= 0xD7A3 or 0xF900 <= o <= 0xFAFF or 0xFE30 <= o <= 0xFE4F
            or 0xFF00 <= o <= 0xFF60 or 0xFFE0 <= o <= 0xFFE6
            or 0x20000 <= o <= 0x3FFFD)


def fullwidth_units(text):
    """一行文字折合多少个全角字宽（≈ em）。"""
    total = 0.0
    for c in str(text):
        if c.isspace():
            if c == " ":
                total += 0.28
            continue
        if ord(c) < 32:
            continue
        total += 1.0 if is_fullwidth(c) else half_advance(c)
    return total


def fullwidth_ratio(text):
    chars = [c for c in str(text) if not c.isspace() and ord(c) >= 32]
    if not chars:
        return 0.0
    return sum(1 for c in chars if is_fullwidth(c)) / len(chars)


def estimate(text, width_px=None, dpi=None, image_width_px=None, width_frac=None,
             slide_width_in=SLIDE_WIDTH_IN):
    lines = [ln for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        raise ValueError("--text 不能为空")
    line = max(lines, key=fullwidth_units)
    units = fullwidth_units(line)
    em_px = None
    if width_px is not None:
        if dpi is not None:
            eff_dpi = float(dpi)
        elif image_width_px is not None:
            eff_dpi = float(image_width_px) / slide_width_in
        else:
            raise ValueError("--width-px 需要同时给 --dpi 或 --image-width-px")
        width_pt = float(width_px) * 72.0 / eff_dpi
        em_px = float(width_px) / units
    elif width_frac is not None:
        width_pt = float(width_frac) * slide_width_in * 72.0
    else:
        raise ValueError("需要 --width-px（配 --dpi/--image-width-px）或 --width-frac")
    pt = width_pt / units
    ratio = fullwidth_ratio(line)
    if ratio >= 0.5:
        confidence = "高（中文为主，实测中位误差约 1%）"
    elif ratio >= 0.2:
        confidence = "中（中英混排，约 ±5–10%）"
    else:
        confidence = "低（英文/数字为主，±10% 以上，只作起点）"
    return {"line": line, "units": round(units, 2), "width_pt": round(width_pt, 2),
            "em_px": round(em_px, 2) if em_px is not None else None,
            "pt": round(pt, 2), "pt_rounded": round(pt * 2) / 2,
            "fullwidth_ratio": round(ratio, 2), "confidence": confidence}


def _round_half(x):
    return round(float(x) * 2) / 2


def _paragraph_texts(content, runs):
    if runs is None:
        return str(content).split("\n")
    lines = []
    for item in runs:
        if isinstance(item, (list, tuple)):
            lines.append("".join(str(r.get("text", "")) if isinstance(r, dict) else str(r)
                                 for r in item))
        elif isinstance(item, dict):
            lines.append(str(item.get("text", "")))
        else:
            lines.append(str(item))
    return lines or [""]


def _run_specs(content, runs):
    if runs is None:
        return None
    specs = []
    for item in runs:
        if isinstance(item, (list, tuple)):
            specs.extend(r if isinstance(r, dict) else {"text": str(r)} for r in item)
        elif isinstance(item, dict):
            specs.append(item)
        else:
            specs.append({"text": str(item)})
    return specs


def lint_module(module_path, workdir=None, min_pt=6.0, bold_ratio=0.85, min_boxes=6):
    module_path = Path(module_path).expanduser().resolve()
    if not module_path.exists():
        raise SystemExit(f"模块不存在：{module_path}")
    wd = Path(workdir).expanduser().resolve() if workdir else module_path.parent.parent
    if not (wd / "pptx_kit.py").exists():
        raise SystemExit(f"找不到 {wd / 'pptx_kit.py'}（用 --workdir 指定工作区）")
    sys.path.insert(0, str(wd))
    import pptx_kit as kit

    calls = []
    orig_text = kit.text
    sig = inspect.signature(orig_text)

    def recording(*args, **kwargs):
        try:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            calls.append(dict(bound.arguments))
        except TypeError:
            pass
        return orig_text(*args, **kwargs)

    kit.text = recording
    result = {"module": str(module_path), "workdir": str(wd), "error": None,
              "boxes": 0, "warnings": []}
    try:
        prs = kit.new_deck()
        spec = importlib.util.spec_from_file_location(f"_typo_lint_{module_path.stem}", module_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        mod.build(prs)
    except Exception as e:  # 模块自身报错同样算体检失败
        result["error"] = f"{type(e).__name__}: {e}"
        return result
    finally:
        kit.text = orig_text

    sw_in, sh_in = prs.slide_width / 914400.0, prs.slide_height / 914400.0
    texts = []
    for c in calls:
        content, runs = c.get("content"), c.get("runs")
        lines = _paragraph_texts(content, runs)
        joined = " / ".join(lines).strip()
        if not joined.strip():
            continue
        size = float(c.get("size", 18))
        base_bold = bool(c.get("bold", False))
        specs = _run_specs(content, runs)
        if specs is None:
            item_bold = base_bold
        else:
            item_bold = bool(specs) and all(bool(s.get("bold", base_bold)) for s in specs)
        texts.append({"text": joined, "size": size, "bold": item_bold})
        snippet = joined[:36] + ("…" if len(joined) > 36 else "")
        if size < min_pt:
            result["warnings"].append({
                "kind": "small_font", "text": snippet, "size": size,
                "message": f"字号 {size:g}pt < {min_pt:g}pt：{snippet!r}"})
        box = c.get("box")
        if box is None or len(box) != 4:
            continue
        bw, bh = float(box[2]), float(box[3])
        margins = c.get("margins") or (0, 0, 0, 0)
        if c.get("vert"):
            avail_pt = (bh * sh_in - margins[2] - margins[3]) * 72.0
        else:
            avail_pt = (bw * sw_in - margins[0] - margins[1]) * 72.0
        if avail_pt <= 0 or size <= 0:
            continue
        need_units = max(fullwidth_units(ln) for ln in lines)
        capacity_units = avail_pt / size
        if need_units > capacity_units * WIDTH_TOLERANCE:
            wrap = bool(c.get("wrap", True))
            result["warnings"].append({
                "kind": "wrap_risk" if wrap else "overflow", "text": snippet,
                "size": size, "need_units": round(need_units, 1),
                "capacity_units": round(capacity_units, 1),
                "message": (f"文字约 {need_units:.1f} 字宽 > 框可容纳 {capacity_units:.1f} 字"
                            f"（{size:g}pt，{'预计换行' if wrap else '会溢出'}）：{snippet!r}；"
                            f"可参考字号 {_round_half(avail_pt / need_units):g}pt 或加宽文本框")})

    if len(texts) >= min_boxes:
        n_bold = sum(1 for t in texts if t["bold"])
        ratio = n_bold / len(texts)
        if ratio > bold_ratio:
            result["warnings"].append({
                "kind": "all_bold", "bold": n_bold, "total": len(texts),
                "message": (f"{n_bold}/{len(texts)} 个文本框为粗体（{ratio:.0%} > {bold_ratio:.0%}）："
                            "正文默认常规，只有标题/重点词加粗")})

    sizes = [t["size"] for t in texts]
    result.update({
        "boxes": len(texts),
        "size_min": min(sizes) if sizes else None,
        "size_max": max(sizes) if sizes else None,
        "bold_count": sum(1 for t in texts if t["bold"]),
    })
    return result


def main():
    ap = argparse.ArgumentParser(
        description="字号反推（CJK 行宽法）与排版体检（不渲染）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("module", nargs="?", help="lint 模式：页面模块 W/pages/sNNN.py")
    ap.add_argument("--lint", action="store_true", help="lint 模式（也可省略，直接给模块路径）")
    ap.add_argument("--workdir", help="工作区（默认取模块的上上级目录）")
    ap.add_argument("--min-pt", type=float, default=6.0)
    ap.add_argument("--bold-ratio", type=float, default=0.85)
    ap.add_argument("--min-boxes", type=int, default=6)
    ap.add_argument("--strict", action="store_true", help="有告警时退出码 1")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--text", help="estimate 模式：要估算字号的一行（或多行，取最长行）文字")
    ap.add_argument("--width-px", type=float, help="实测行宽（像素）")
    ap.add_argument("--dpi", type=float, help="该图的等效 dpi（如 hires=154、src=81）")
    ap.add_argument("--image-width-px", type=float, help="页面图宽度（像素，按 13.333in 画布换算 dpi）")
    ap.add_argument("--width-frac", type=float, help="实测行宽占页宽的比例（0–1）")
    ap.add_argument("--slide-width-in", type=float, default=SLIDE_WIDTH_IN)
    args = ap.parse_args()

    if args.text is not None:
        try:
            r = estimate(args.text, width_px=args.width_px, dpi=args.dpi,
                         image_width_px=args.image_width_px, width_frac=args.width_frac,
                         slide_width_in=args.slide_width_in)
        except ValueError as e:
            ap.error(str(e))
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0
        px = f"{r['em_px']:g}px/字" if r["em_px"] is not None else "—"
        print(f"最长行: {r['line']!r}")
        print(f"全角单位: {r['units']:g} 字（中文字符占比 {r['fullwidth_ratio']:.0%}，{px}）")
        print(f"行宽: {r['width_pt']:g}pt")
        print(f"反推字号: {r['pt']:g}pt  →  取整 {r['pt_rounded']:g}pt")
        print(f"可信度: {r['confidence']}")
        return 0

    if not args.module:
        ap.error("需要 --text ...（反推字号）或给页面模块路径（体检）")
    r = lint_module(args.module, workdir=args.workdir, min_pt=args.min_pt,
                    bold_ratio=args.bold_ratio, min_boxes=args.min_boxes)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    elif r["error"]:
        print(f"排版体检失败：{r['module']}\n  模块执行报错：{r['error']}", file=sys.stderr)
    else:
        sizes = (f"{r['size_min']:g}–{r['size_max']:g}pt" if r["boxes"] else "—")
        ratio = f"{r['bold_count']}/{r['boxes']} ({r['bold_count'] / r['boxes']:.0%})" if r["boxes"] else "—"
        print(f"排版体检 {Path(r['module']).name}")
        print(f"  文本框 {r['boxes']} 个；字号 {sizes}；粗体 {ratio}")
        if r["warnings"]:
            print(f"  ⚠ {len(r['warnings'])} 条：")
            for w in r["warnings"]:
                print(f"   - [{w['kind']}] {w['message']}")
        else:
            print("  ✓ 未发现字号过小 / 预计换行 / 正文全加粗")
    if r["error"] or (args.strict and r["warnings"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
