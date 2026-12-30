#!/usr/bin/env python3
"""合并所有页面模块为最终 PPTX，并做基本校验。"""

import argparse
import re
import importlib.util
import json
import sys
from pathlib import Path

import zipfile
import os

from pptx import Presentation

CJK_FONT = "Microsoft YaHei"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--output")
    ap.add_argument("--strict", action="store_true", help="存在 blocked/todo 页时报错")
    args = ap.parse_args()

    workdir = Path(args.workdir).resolve()
    state = json.loads((workdir / "STATE.json").read_text())
    sys.path.insert(0, str(workdir))
    import pptx_kit as kit

    todo = [p["page"] for p in state["pages"] if p["status"] in ("todo", "working", "blocked")]
    if args.strict and todo:
        raise SystemExit(f"还有未完成/阻塞的页：{todo}")

    modules = sorted(list((workdir / "pages").glob("p[0-9][0-9][0-9].py")) +
                     list((workdir / "pages").glob("s[0-9][0-9][0-9].py")),
                     key=lambda x: (-1 if x.stem[0] == "p" else 1, x.stem))
    if not modules:
        raise SystemExit("pages/ 下没有 pNNN.py")

    prs = kit.new_deck(state["slide"]["width_emu"], state["slide"]["height_emu"])
    built = []
    for path in modules:
        spec = importlib.util.spec_from_file_location(f"page_{path.stem}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        before = len(prs.slides._sldIdLst)
        mod.build(prs)
        added = len(prs.slides._sldIdLst) - before
        if added != 1:
            raise SystemExit(f"{path.name} 新增了 {added} 张 slide（应恰好 1 张）")
        built.append(int(path.stem[1:]))

    out = Path(args.output).expanduser().resolve() if args.output else Path(state["output_pptx"])
    out.parent.mkdir(parents=True, exist_ok=True)
    # 原子交付：先写临时文件，校验通过才替换正式文件；失败时旧成品保持不动
    partial = out.with_name(f".{out.name}.partial")
    try:
        prs.save(str(partial))
        normalize_fonts(partial)
        ooxml_errors = validate_ooxml(partial)
        if ooxml_errors:
            print("\n".join(ooxml_errors[:20]), file=sys.stderr)
            raise SystemExit(f"OOXML 校验失败：{len(ooxml_errors)} 处（PowerPoint 会提示修复）")
        os.replace(partial, out)
    finally:
        for leftover in (partial, Path(str(partial) + ".tmp")):
            if leftover.exists():
                leftover.unlink()
    check = Presentation(str(out))
    shapes = sum(len(s.shapes) for s in check.slides)
    texts = sum(1 for s in check.slides for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip())
    print(json.dumps({
        "output": str(out),
        "slides": len(check.slides),
        "pages_built": built,
        "missing_pages": [p["page"] for p in state["pages"] if p["page"] not in built],
        "shapes_total": shapes,
        "text_shapes": texts,
        "size_kb": out.stat().st_size // 1024,
        "ooxml_errors": 0,
        "quality": qa_summary(workdir),
        "stale_modules": stale_modules(workdir, out),
    }, ensure_ascii=False, indent=1))


def stale_modules(workdir, out):
    """列出比成品更新的页面模块——存在即说明改完没重新合并。"""
    if not out.exists():
        return []
    t = out.stat().st_mtime
    return sorted(p.stem for p in (workdir / "pages").glob("[ps][0-9][0-9][0-9].py")
                  if p.stat().st_mtime > t)


def normalize_fonts(pptx_path, font=CJK_FONT):
    """把所有 a:ea 字体名统一为中文正文字体（渲染端缺失字体会自动替换）。"""
    src = zipfile.ZipFile(pptx_path)
    tmp = str(pptx_path) + ".tmp"
    out = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
    changed = 0
    for item in src.infolist():
        data = src.read(item.filename)
        if item.filename.startswith("ppt/slides/slide") and item.filename.endswith(".xml"):
            t = data.decode("utf-8")
            for old in ("Arial Unicode MS", "ArialUnicodeMS", "SimSun", "宋体"):
                if f'typeface="{old}"' in t and old != font:
                    changed += t.count(f'typeface="{old}"')
                    t = t.replace(f'typeface="{old}"', f'typeface="{font}"')
            data = t.encode("utf-8")
        out.writestr(item, data)
    out.close()
    src.close()
    os.replace(tmp, pptx_path)
    return changed


def validate_ooxml(pptx_path):
    """交付前结构校验：单例元素重复、spPr 子元素顺序、XML 能否解析。

    PowerPoint 对这类问题零容忍（会弹「修复并移除内容」），LibreOffice 却照常渲染，
    所以必须在合并后、交付前强制检查。
    """
    from lxml import etree
    from collections import Counter

    max1 = {"spPr", "rPr", "pPr", "txBody", "bodyPr", "solidFill", "effectLst"}
    order = ["xfrm", "custGeom", "prstGeom", "noFill", "solidFill", "gradFill",
             "blipFill", "pattFill", "grpFill", "ln", "effectLst", "effectDag",
             "scene3d", "sp3d", "extLst"]
    errs = []
    with zipfile.ZipFile(pptx_path) as z:
        for name in z.namelist():
            if not name.endswith(".xml"):
                continue
            try:
                root = etree.fromstring(z.read(name))
            except Exception as e:
                errs.append(f"{name}: XML 解析失败 {e}")
                continue
            for el in root.iter():
                tag = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
                kids = [c.tag.split("}")[-1] for c in el if isinstance(c.tag, str)]
                dup = {k for k, v in Counter(kids).items() if v > 1} & max1
                if dup:
                    errs.append(f"{name}: <{tag}> 重复子元素 {sorted(dup)}")
                if tag == "spPr":
                    idx = [order.index(k) for k in kids if k in order]
                    if idx != sorted(idx):
                        errs.append(f"{name}: spPr 子元素顺序错误 {kids}")
    return errs


def qa_summary(workdir):
    """汇总 qa/*.json，列出未达标页。"""
    rows = []
    for f in sorted((workdir / "qa").glob("*.json")):
        if not re.fullmatch(r"[ps]\d{3}\.json", f.name):
            continue
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        rows.append({"page": d.get("page"), "score": d.get("score"),
                     "mean": d.get("mean_abs"), "recall": d.get("ink", {}).get("recall"),
                     "precision": d.get("ink", {}).get("precision"),
                     "passed": d.get("passed"), "rounds": d.get("rounds")})
    bad = [r for r in rows if r["passed"] is False]
    scores = [r["score"] for r in rows if r["score"] is not None]
    return {
        "pages_with_qa": len(rows),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "min_score": min(scores) if scores else None,
        "below_threshold": [{"page": r["page"], "mean": r["mean"],
                             "recall": r["recall"], "precision": r["precision"]} for r in bad],
    }


if __name__ == "__main__":
    main()
