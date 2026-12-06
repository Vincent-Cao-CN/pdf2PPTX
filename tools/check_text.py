#!/usr/bin/env python3
"""文字与模板一致性检查（不依赖整页看图，输出数字）。

三类检查：
A. 重复元素一致性：同一设计元素（页眉/页脚）在不同页的墨迹宽度应一致，偏离中位数 >5% 即报。
B. 文字溢出：按字符前进量估算每行文字宽度，超出文本框宽度即报（比渲染更早发现问题）。
C. 文字覆盖率：OCR 源图（tesseract chi_sim）后与模块里的文字比对，低于阈值即报「可能漏字/错字」。

用法：
  python3 check_text.py --workdir W                 # A+B
  python3 check_text.py --workdir W --ocr           # 加 C（较慢）
  python3 check_text.py --workdir W --band 18,64    # 自定义页眉带

注意：band 不要包含页眉下方的分隔线（本例 y=69 有一条通栏绿线），
否则每页都会量到整页宽度，产生"全部页都偏宽"的假阳性。
"""

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import difflib
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image

def is_wide(ch):
    # east_asian_width: W=Wide(中日韩), F=Fullwidth
    return unicodedata.east_asian_width(ch) in ("W", "F")


def text_width_pt(text, size, spc_pt=0.0):
    """粗略估计一行文字的宽度（pt）。"""
    w = 0.0
    for ch in text:
        if is_wide(ch):
            w += size
        elif ch == " ":
            w += size * 0.28
        else:
            w += size * 0.52
    if len(text) > 1:
        w += (len(text) - 1) * spc_pt
    return w


def build_deck(workdir, state):
    """把指定页构建成 deck，返回 {page: slide}。"""
    sys.path.insert(0, str(workdir))
    import pptx_kit as kit
    prs = kit.new_deck(state["slide"]["width_emu"], state["slide"]["height_emu"])
    out = {}
    for entry in state["pages"]:
        mod_path = workdir / entry["module"]
        if not mod_path.exists():
            continue
        spec = importlib.util.spec_from_file_location(f"m{entry['page']}", mod_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        before = len(prs.slides._sldIdLst)
        mod.build(prs)
        if len(prs.slides._sldIdLst) - before == 1:
            out[entry["page"]] = prs.slides[-1]
    return out


def ink_span(img_path, y0, y1, dark=150):
    a = np.asarray(Image.open(img_path).convert("RGB").resize((1080, 608), Image.LANCZOS),
                   dtype=np.int16)
    band = a[y0:y1]
    m = band.max(axis=2) < dark
    xs = np.where(m.any(axis=0))[0]
    return (int(xs.min()), int(xs.max())) if len(xs) else None


def check_consistency(workdir, state, band, tol=0.05):
    """同一元素：源图与重建的墨迹宽度对比 + 重建跨页一致性。"""
    y0, y1 = band
    rows = []
    for e in state["pages"]:
        rp = workdir / "render" / f"p{e['page']:03d}.png"
        sp = ink_span(workdir / e["src"], y0, y1)
        rn = ink_span(rp, y0, y1) if rp.exists() else None
        if sp and rn:
            sw = sp[1] - sp[0] + 1
            rw = rn[1] - rn[0] + 1
            rows.append((e["page"], sw, rw))
    if not rows:
        return [], 0, []
    ren = [r[2] for r in rows]
    med = float(np.median(ren))
    drift = []
    for p, sw, rw in rows:
        d_src = (rw - sw) / sw
        if abs(d_src) > tol:
            drift.append((p, sw, rw, round(100 * d_src, 1)))
    return drift, med, rows


def check_overflow(deck):
    issues = []
    for page, slide in deck.items():
        for sh in slide.shapes:
            if not sh.has_text_frame or not sh.text_frame.text.strip():
                continue
            if sh.rotation:
                continue
            bodyPr = sh.text_frame._txBody.find("{http://schemas.openxmlformats.org/drawingml/2006/main}bodyPr")
            if bodyPr is not None and bodyPr.get("vert"):
                continue
            if sh.text_frame.word_wrap is False:
                continue
            box_w = sh.width / 12700.0
            for para in sh.text_frame.paragraphs:
                line = "".join(r.text for r in para.runs)
                if len(line.strip()) < 2:
                    continue
                size = None
                spc = 0.0
                for r in para.runs:
                    if r.font.size:
                        size = r.font.size.pt
                    try:
                        rpr = r.font._rPr
                        if rpr is not None and rpr.get("spc"):
                            spc = int(rpr.get("spc")) / 100.0
                    except Exception:
                        pass
                if not size:
                    continue
                w = text_width_pt(line, size, spc)
                if w > box_w * 1.04:   # 估计器对 CJK 前进量略高估，4% 内视为噪声
                    issues.append({"page": page, "text": line[:24],
                                   "est_w": round(w, 1), "box_w": round(box_w, 1),
                                   "ratio": round(w / box_w, 2)})
    return issues


def ocr_text(img_path):
    try:
        r = subprocess.run(["tesseract", str(img_path), "stdout", "-l", "chi_sim+eng",
                            "--psm", "6"], capture_output=True, text=True, timeout=120)
        return r.stdout
    except Exception:
        return ""


def norm(s):
    s = re.sub(r"\s+", "", s)
    return "".join(ch for ch in s if is_wide(ch) or ch.isalnum())


def edit1(a, b):
    """编辑距离 ≤1 判定（OCR 常把 6 认成 8、0 认成 8，1 位差异不可信）。"""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if len(a) > len(b):
        a, b = b, a
    i = j = diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1; j += 1
        else:
            diff += 1; j += 1
            if diff > 1:
                return False
    return True


def digi_set(txt):
    """提取长度 ≥2 的数字串，用于抓「2024 vs 2026」这类字符级错误。"""
    return set(re.findall(r"\d{2,}", txt.replace("，", "").replace(",", "")))


def module_lines(slide):
    out = []
    for sh in slide.shapes:
        if not sh.has_text_frame:
            continue
        for para in sh.text_frame.paragraphs:
            t = "".join(r.text for r in para.runs).strip()
            if len(norm(t)) >= 4:
                out.append(t)
    return out


def check_text_diff(workdir, state, deck, min_ratio=0.55):
    """逐行 OCR 比对 + 数字校验。返回 (可疑行, 数字缺失页)。"""
    bad_lines, bad_digits = [], []
    for e in state["pages"]:
        slide = deck.get(e["page"])
        if slide is None:
            continue
        src = workdir / e["hires"] if (workdir / e["hires"]).exists() else workdir / e["src"]
        ocr_raw = ocr_text(src)
        o_lines = [l.strip() for l in ocr_raw.splitlines()
                   if sum(1 for ch in l if "\u4e00" <= ch <= "\u9fff") >= 6]
        m_lines = module_lines(slide)
        if not o_lines or not m_lines:
            continue

        used = set()
        for ol in o_lines:
            best, best_i = 0.0, -1
            for i, ml in enumerate(m_lines):
                if i in used:
                    continue
                r = difflib.SequenceMatcher(None, norm(ol), norm(ml)).ratio()
                if r > best:
                    best, best_i = r, i
            if best < min_ratio:
                bad_lines.append({"page": e["page"], "ratio": round(best, 2),
                                  "ocr": ol[:40], "model": (m_lines[best_i][:40] if best_i >= 0 else "—")})
            elif best_i >= 0:
                used.add(best_i)

        d_ocr = digi_set(" ".join(o_lines))
        d_mod = digi_set(" ".join(m_lines))
        # 只有「长度≥3 且与模块里任何数字都差 ≥2 位」才报——1 位差异视为 OCR 误读
        missing = sorted(n for n in d_ocr
                         if len(n) >= 3 and not any(edit1(n, m) for m in d_mod))
        if missing:
            bad_digits.append({"page": e["page"], "missing": missing,
                               "ocr_has": sorted(d_ocr), "model_has": sorted(d_mod)})
    return bad_lines, bad_digits


def check_ocr(workdir, state, deck, min_cov=0.85):
    rows = []
    for e in state["pages"]:
        page = e["page"]
        slide = deck.get(page)
        if slide is None:
            continue
        model = norm(" ".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame))
        src = workdir / e["hires"] if (workdir / e["hires"]).exists() else workdir / e["src"]
        ocr = norm(ocr_text(src))
        if not ocr:
            continue
        got = set(model)
        cov = len(set(ocr) & got) / len(set(ocr))
        rows.append((page, round(100 * cov, 1), len(ocr), len(model)))
    return [r for r in rows if r[1] < 100 * min_cov], rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--band", default="18,64", help="重复元素带 y0,y1（像素，1080×608 基准）")
    ap.add_argument("--tol", type=float, default=0.05)
    ap.add_argument("--ocr", action="store_true")
    ap.add_argument("--min-cov", type=float, default=0.85)
    args = ap.parse_args()

    wd = Path(args.workdir).resolve()
    state = json.loads((wd / "STATE.json").read_text())
    band = tuple(int(v) for v in args.band.split(","))

    print("== A. 重复元素一致性（页眉带墨迹宽度）")
    out, med, allrows = check_consistency(wd, state, band, args.tol)
    print(f"   重建中位宽度 {med:.0f}px；与源图偏差 >{args.tol*100:.0f}% 的页：{len(out)}")
    for p, sw, rw, d in out:
        print(f"   第 {p} 页 源 {sw}px → 重建 {rw}px ({d:+.1f}%)")

    print("== B. 文字溢出（估算宽度 > 文本框宽度）")
    deck = build_deck(wd, state)
    ov = check_overflow(deck)
    print(f"   可疑 {len(ov)} 处")
    for o in ov[:20]:
        print(f"   第 {o['page']} 页 宽 {o['est_w']}/{o['box_w']}pt (×{o['ratio']})  「{o['text']}」")

    if args.ocr:
        print("== C. 文字覆盖率（OCR vs 模块文本）")
        bad, allrows = check_ocr(wd, state, deck, args.min_cov)
        print(f"   低于 {args.min_cov*100:.0f}% 的页：{len(bad)}")
        for p, cov, n_ocr, n_model in bad:
            print(f"   第 {p} 页 覆盖 {cov}%  (OCR {n_ocr} 字 / 模块 {n_model} 字)")

        print("== D. 逐行文本比对 + 数字校验")
        bad_lines, bad_digits = check_text_diff(wd, state, deck)
        print(f"   相似度 <0.55 的行：{len(bad_lines)}")
        for b in bad_lines[:8]:
            print(f"   第 {b['page']} 页 相似度 {b['ratio']}  OCR「{b['ocr']}」 vs 模块「{b['model']}」")
        print(f"   数字疑似不一致的页：{len(bad_digits)}")
        for b in bad_digits[:6]:
            print(f"   第 {b['page']} 页 源有但模块缺 {b['missing']}  (源 {b['ocr_has']} / 模块 {b['model_has']})")
        inv = sorted(digi_set(" ".join(module_lines(deck[list(deck)[0]]))))
        if inv:
            print(f"   提示：本页模块里的数字 {inv} —— 建议人工扫一眼与源图是否一致（OCR 对数字不可靠）")

    print("\n完成。")


if __name__ == "__main__":
    main()
