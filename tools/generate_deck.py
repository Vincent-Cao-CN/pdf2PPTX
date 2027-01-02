#!/usr/bin/env python3
"""全 Deck 终极高保真页面生成器（标准规范推广版）。

严格遵循三大工程铁律与高质量标准：
1. 容器与文本彻底解耦：大方框、卡片、圆角矩形走原生 PPT 形状（k.shape），绝不当图标截图；
2. 文字层脱敏防截：聚类小图标提取时先执行 apply_redactions，彻底消灭双重文字重叠重影；
3. 原生位图带 SMask 纯净透明通道，椭圆人像走精确 DrawingML 遮罩；
4. 小矢量业务图标切片 6x 超采样 (432dpi) 纯净提取，严格 Z 序排列。
"""
import argparse
import io
import json
import math
import re
import sys
from pathlib import Path
import fitz
import numpy as np
from PIL import Image

def hexcolor(c):
    if c is None: return None
    if isinstance(c, (list, tuple)):
        r, g, b = [int(round(v * 255)) for v in c[:3]]
    else:
        r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
    return "#%02X%02X%02X" % (r, g, b)

def q(s): return json.dumps(s, ensure_ascii=False)

def bez(p1, p2, p3, p4, n=16):
    pts = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        x = u**3 * p1.x + 3 * u**2 * t * p2.x + 3 * u * t**2 * p3.x + t**3 * p4.x
        y = u**3 * p1.y + 3 * u**2 * t * p2.y + 3 * u * t**2 * p3.y + t**3 * p4.y
        pts.append((x, y))
    return pts

class DeckPageGenerator:
    def __init__(self, doc, pno, workdir, pdf_path):
        self.doc = doc
        self.pno = pno
        self.page = doc[pno - 1]
        self.pdf_path = pdf_path
        self.wd = Path(workdir)
        self.W = self.page.rect.width
        self.H = self.page.rect.height
        self.assets = self.wd / "assets"
        self.assets.mkdir(parents=True, exist_ok=True)

        # 收集页面所有文字区域用于卡片排查
        self.text_boxes = []
        td = self.page.get_text("dict")
        for blk in td["blocks"]:
            if blk.get("type") == 0:
                for ln in blk["lines"]:
                    for sp in ln["spans"]:
                        if sp["text"].strip():
                            self.text_boxes.append(fitz.Rect(sp["bbox"]))

    def rx(self, v): return round(v / self.W, 5)
    def ry(self, v): return round(v / self.H, 5)
    def rbox(self, r):
        return (self.rx(r.x0), self.ry(r.y0), self.rx(r.width), self.ry(r.height))

    def get_clipped_images(self):
        clipped = {}
        for x in self.page.get_contents():
            s = self.doc.xref_stream(x).decode('latin1', 'ignore')
            for m in re.finditer(r'/(\w+)\s+Do', s):
                name = m.group(1)
                start_pos = max(0, m.start() - 600)
                prefix = s[start_pos:m.start()]
                if 'W*' in prefix or ' W ' in prefix:
                    pos_q = prefix.rfind('q\r')
                    if pos_q == -1: pos_q = prefix.rfind('q\n')
                    if pos_q == -1: pos_q = prefix.rfind('q ')
                    clip_segment = prefix[pos_q:] if pos_q != -1 else prefix
                    c_count = len(re.findall(r'\bc\b', clip_segment))
                    if c_count == 4:
                        clipped[name] = 'oval'
                    elif 'W*' in clip_segment or ' W ' in clip_segment:
                        clipped[name] = 'clip'
        return clipped

    def cluster_small_icons(self, drawings):
        candidates = []
        for idx, d in enumerate(drawings):
            r = d['rect']
            items = d['items']
            kinds = [it[0] for it in items]
            
            # 1. 过滤全屏底板或大容器
            if (r.width * r.height) / (self.W * self.H) >= 0.15:
                continue

            # 2. 严格剔除包含文字的矩形/方框容器（文字与容器解耦铁律）
            r_area = r.width * r.height
            has_inner_text = False
            for tb in self.text_boxes:
                inter = r & tb
                if not inter.is_empty and inter.width * inter.height > 0.4 * (tb.width * tb.height):
                    has_inner_text = True
                    break
            if has_inner_text:
                continue

            # 3. 严格剔除单独的标准几何形状（圆形、圆角矩形、单条矩形线）
            if len(items) == 1 and kinds == ['re']:
                continue
            if len(items) == 4 and kinds == ['c', 'c', 'c', 'c'] and abs(r.width - r.height) < 1.5 and r.width > 28:
                continue
            if kinds.count('c') == 4 and kinds.count('l') >= 4 and len(kinds) <= 10 and r.width > 40:
                continue

            # 仅允许真实的小图标（尺寸 ≤ 80pt，且包含曲线或复合笔画）
            if max(r.width, r.height) <= 80.0 and len(items) >= 2:
                candidates.append((idx, r))

        clusters = []
        used = set()
        for idx1, r1 in candidates:
            if idx1 in used: continue
            group = [idx1]
            used.add(idx1)
            cur_rect = fitz.Rect(r1)
            changed = True
            while changed:
                changed = False
                for idx2, r2 in candidates:
                    if idx2 in used: continue
                    exp = fitz.Rect(cur_rect.x0 - 6, cur_rect.y0 - 6, cur_rect.x1 + 6, cur_rect.y1 + 6)
                    if not (exp & r2).is_empty:
                        comb = cur_rect | r2
                        if max(comb.width, comb.height) <= 95.0:
                            group.append(idx2)
                            used.add(idx2)
                            cur_rect = comb
                            changed = True
            clusters.append((cur_rect, sorted(group)))

        cluster_by_trigger = {}
        all_cluster_drawing_ids = set()
        for c_idx, (c_rect, group) in enumerate(clusters, 1):
            trigger_idx = max(group)
            cluster_by_trigger[trigger_idx] = (c_idx, c_rect, group)
            all_cluster_drawing_ids.update(group)

        return cluster_by_trigger, all_cluster_drawing_ids

    def emit_drawings(self):
        drawings = self.page.get_drawings()
        cluster_by_trigger, all_cluster_drawing_ids = self.cluster_small_icons(drawings)
        bg, fg = [], []

        # 准备一个无文字图层的副本 PDF 用于小图标切片（文字层彻底脱敏，绝不截入重影）
        doc_copy = None
        p_copy = None
        if cluster_by_trigger:
            doc_copy = fitz.open(self.pdf_path)
            p_copy = doc_copy[self.pno - 1]
            for tb in self.text_boxes:
                p_copy.add_redact_annot(tb)
            p_copy.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE, text=fitz.PDF_REDACT_TEXT_REMOVE)

        for idx, d in enumerate(drawings):
            if idx in all_cluster_drawing_ids:
                if idx in cluster_by_trigger:
                    c_idx, c_rect, group = cluster_by_trigger[idx]
                    scale = 6.0
                    clip_r = fitz.Rect(c_rect.x0 - 1.0, c_rect.y0 - 1.0, c_rect.x1 + 1.0, c_rect.y1 + 1.0)
                    pix = p_copy.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip_r, alpha=True)
                    fn = self.assets / f"p{self.pno:03d}_cluster_{c_idx}.png"
                    im = Image.frombytes("RGBA", [pix.width, pix.height], pix.samples)
                    im.save(fn)
                    box = (self.rx(clip_r.x0), self.ry(clip_r.y0), self.rx(clip_r.width), self.ry(clip_r.height))
                    fg.append((c_rect, 0.0, None, None, f"k.picture(prs, s, {box}, str(ASSETS / {q(fn.name)}))  # clean icon {c_idx}"))
                continue

            r = d['rect']
            if r is None or (r.width < 0.5 and r.height < 0.5):
                continue
            fill = hexcolor(d.get("fill"))
            stroke = hexcolor(d.get("color"))
            lw = d.get("width") or 0.0
            fo = d.get("fill_opacity")
            area_frac = (r.width * r.height) / (self.W * self.H)
            out = bg if area_frac >= 0.50 else fg

            dash_arg = ""
            dashes = d.get("dashes")
            if dashes:
                try:
                    on, off = float(dashes[0]), float(dashes[1])
                    if on <= 0.01: dash_arg = ", dash='sysDot'"
                    elif off > 0 and on / off >= 2.5: dash_arg = ", dash='lgDash'"
                    elif off > 0 and abs(on - off) / max(on, off) <= 0.5: dash_arg = ", dash='dash'"
                    else: dash_arg = ", dash='sysDash'"
                except Exception: pass

            box = self.rbox(r)
            items = d['items']
            kinds = [it[0] for it in items]

            # 1. Circle
            if len(items) == 4 and kinds == ['c', 'c', 'c', 'c'] and abs(r.width - r.height) < 1.5:
                args = ["prs", "s", str(box), "'oval'"]
                if fill: args.append(f"fill={q(fill)}")
                if stroke and lw > 0: args.append(f"line={q(stroke)}, line_w={lw:.2f}{dash_arg}")
                out.append((r, area_frac, fill, fo, f"k.shape({', '.join(args)})  # circle d{idx}"))
                continue

            # 2. Round rect
            if kinds.count('c') == 4 and kinds.count('l') >= 4 and len(kinds) <= 10:
                args = ["prs", "s", str(box), "'round'"]
                if fill: args.append(f"fill={q(fill)}")
                if stroke and lw > 0: args.append(f"line={q(stroke)}, line_w={lw:.2f}{dash_arg}")
                out.append((r, area_frac, fill, fo, f"k.shape({', '.join(args)})  # roundrect d{idx}"))
                continue

            # 3. Simple rect (Cards and Dividers)
            if len(items) == 1 and kinds == ['re']:
                if fill is None and stroke is None: continue
                args = ["prs", "s", str(box), "'rect'"]
                if fill: args.append(f"fill={q(fill)}")
                if stroke and lw > 0: args.append(f"line={q(stroke)}, line_w={lw:.2f}{dash_arg}")
                out.append((r, area_frac, fill, fo, f"k.shape({', '.join(args)})  # rect d{idx}"))
                continue

            # 4. Pure straight lines
            if set(kinds) == {'l'} and fill is None:
                for it in items:
                    p1, p2 = it[1], it[2]
                    out.append((r, area_frac, None, None, f"k.line(prs, s, ({self.rx(p1.x)}, {self.ry(p1.y)}), ({self.rx(p2.x)}, {self.ry(p2.y)}), color={q(stroke or '#000000')}, width={lw:.2f}{dash_arg})"))
                continue

            # 5. Filled triangles / small polygons
            if set(kinds) == {'l'} and fill is not None:
                pts = [(self.rx(it[1].x), self.ry(it[1].y)) for it in items]
                pts_s = ",".join(f"({x}, {y})" for x, y in pts)
                kws = [f"fill={q(fill)}"]
                if stroke and lw > 0: kws.append(f"line={q(stroke)}, line_w={lw:.2f}")
                out.append((r, area_frac, fill, fo, f"k.poly(prs, s, [{pts_s}], {', '.join(kws)})  # filled poly d{idx}"))
                continue

            # 6. General freeform curves
            subpaths = []
            cur = None
            pen = None
            for it in items:
                k = it[0]
                if k == "re":
                    r_it = it[1]
                    if cur: subpaths.append(cur); cur = None
                    subpaths.append([(r_it.x0, r_it.y0), (r_it.x1, r_it.y0), (r_it.x1, r_it.y1), (r_it.x0, r_it.y1)])
                    pen = None
                elif k == "l":
                    p1, p2 = (it[1].x, it[1].y), (it[2].x, it[2].y)
                    if cur is None: cur = [p1]
                    cur.append(p2)
                    pen = p2
                elif k == "c":
                    start = pen if pen else (it[1].x, it[1].y)
                    if cur is None: cur = [start]
                    arc_len = math.hypot(it[3].x - start[0], it[3].y - start[1])
                    n = max(8, min(24, int(arc_len / 2.0)))
                    cur += bez(fitz.Point(*start), it[1], it[2], it[3], n=n)
                    pen = (it[3].x, it[3].y)
            if cur: subpaths.append(cur)

            for sp in subpaths:
                ded = []
                for p in sp:
                    if not ded or (abs(p[0] - ded[-1][0]) > 1e-6 or abs(p[1] - ded[-1][1]) > 1e-6):
                        ded.append(p)
                if len(ded) < 2: continue
                rp = [(self.rx(x), self.ry(y)) for (x, y) in ded]
                pts_s = ",".join(f"({x}, {y})" for (x, y) in rp)
                kws = []
                if fill: kws.append(f"fill={q(fill)}")
                if stroke and lw > 0: kws.append(f"line={q(stroke)}, line_w={lw:.2f}")
                kw_s = (", " + ", ".join(kws)) if kws else ""
                out.append((r, area_frac, fill, fo, f"k.poly(prs, s, [{pts_s}]{kw_s})  # freeform d{idx}"))

        if doc_copy:
            doc_copy.close()

        return bg, fg

    def emit_images(self):
        imgs = []
        seen = set()
        clips = self.get_clipped_images()
        for img in self.page.get_images(full=True):
            xref = img[0]
            smask = img[1]
            name = img[7]
            if xref in seen: continue
            seen.add(xref)
            rects = self.page.get_image_rects(xref)
            if not rects: continue
            area = sum(r.width * r.height for r in rects) / (self.W * self.H)
            if area < 0.0004: continue
            try:
                info = self.doc.extract_image(xref)
                base_im = Image.open(io.BytesIO(info['image']))
                if base_im.mode not in ('RGB', 'RGBA'):
                    base_im = base_im.convert('RGB')
                
                # 1. 严格合成 smask 透明通道
                actual_smask = info.get('smask') or smask
                if actual_smask:
                    sinfo = self.doc.extract_image(actual_smask)
                    mask_im = Image.open(io.BytesIO(sinfo['image'])).convert('L')
                    if mask_im.size != base_im.size:
                        mask_im = mask_im.resize(base_im.size, Image.LANCZOS)
                    base_im = base_im.convert('RGBA')
                    base_im.putalpha(mask_im)
                
                # 2. 椭圆人像裁剪
                clip_type = clips.get(name)
                if clip_type == 'oval':
                    w, h = base_im.size
                    cx, cy = w / 2.0, h / 2.0
                    rx, ry = w / 2.0, h / 2.0
                    y, x = np.ogrid[:h, :w]
                    dist = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                    feather = 2.0 / min(rx, ry)
                    oval_alpha = np.clip((1.0 + feather - dist) / (2 * feather), 0.0, 1.0)
                    
                    arr = np.array(base_im.convert('RGBA'), dtype=float)
                    arr[:, :, 3] *= oval_alpha
                    base_im = Image.fromarray(arr.astype(np.uint8))

                fn = self.assets / f"p{self.pno:03d}_x{xref}.png"
                base_im.save(fn)
            except Exception: continue
            for r in rects:
                if r.width < 1 or r.height < 1: continue
                box = self.rbox(r)
                if clip_type == 'oval':
                    imgs.append((r, f"sp = k.picture(prs, s, {box}, str(ASSETS / {q(fn.name)})); prst = sp._element.spPr.find('{{http://schemas.openxmlformats.org/drawingml/2006/main}}prstGeom'); prst.set('prst', 'ellipse') if prst is not None else None  # oval portrait x{xref}"))
                else:
                    imgs.append((r, f"k.picture(prs, s, {box}, str(ASSETS / {q(fn.name)}))  # img x{xref}"))
        return imgs

    def emit_text(self):
        td = self.page.get_text("dict")
        tlines = []
        for blk in td["blocks"]:
            if blk.get("type") != 0: continue
            for ln in blk["lines"]:
                for sp in ln["spans"]:
                    txt = sp["text"].strip()
                    if not txt: continue
                    b = sp["bbox"]
                    bw, bh = b[2] - b[0], b[3] - b[1]
                    if bw < 0.5 or bh < 0.5: continue
                    size = round(sp["size"], 1)
                    col = hexcolor(sp["color"])
                    flags = sp.get("flags", 0)
                    fname = re.sub(r"^[A-Z]{6}\+", "", sp.get("font", ""))
                    bold = bool(flags & 16) or "Bold" in fname or "Black" in fname or "Semibold" in fname
                    italic = bool(flags & 2) or "Italic" in fname or "Oblique" in fname
                    box = (self.rx(b[0]), self.ry(b[1] - bh*0.1), self.rx(bw), self.ry(min(self.H-b[1], bh*1.5)))
                    ital_arg = ", italic=True" if italic else ""
                    tlines.append(f"k.text(prs, s, {box}, {q(txt)}, size={size}, bold={bold}, color={q(col or '#000000')}, wrap=False{ital_arg})")
        return tlines

    def generate(self, out_path):
        bg, fg = self.emit_drawings()
        imgs = self.emit_images()
        texts = self.emit_text()

        lines = [
            f"# p{self.pno:03d} 高保真页面重构模块（原生形状解耦+脱敏纯净切片+严格Z序）",
            "from pathlib import Path",
            "import pptx_kit as k",
            "",
            "ASSETS = Path(__file__).resolve().parent.parent / 'assets'",
            "",
            "def build(prs):",
            "    s = k.blank(prs)",
            "    k.shape(prs, s, (0.0, 0.0, 1.0, 1.0), 'rect', fill='#FFFFFF')",
        ]
        for e in bg: lines.append(f"    {e[4]}")
        for e in imgs: lines.append(f"    {e[1]}")
        for e in fg: lines.append(f"    {e[4]}")
        for t in texts: lines.append(f"    {t}")

        Path(out_path).write_text("\n".join(lines), encoding="utf-8")
        return len(lines)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--pages", default="all")
    a = ap.parse_args()

    doc = fitz.open(a.pdf)
    total = len(doc)
    if a.pages == "all":
        pnos = list(range(1, total + 1))
    else:
        pnos = []
        for part in a.pages.split(","):
            if "-" in part:
                s, e = map(int, part.split("-"))
                pnos.extend(range(s, e + 1))
            else:
                pnos.append(int(part))

    pages_dir = Path(a.workdir) / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    print(f"Starting standard generation for {len(pnos)} pages...")
    for pno in pnos:
        out_f = pages_dir / f"p{pno:03d}.py"
        gen = DeckPageGenerator(doc, pno, a.workdir, a.pdf)
        n = gen.generate(out_f)
        print(f"Page {pno:03d} generated -> {out_f.name} ({n} lines)")

if __name__ == "__main__":
    main()
