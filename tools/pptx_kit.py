"""pptx_kit — 极简幻灯片绘制工具。

约定：
- 所有几何参数都是 0–1 的**比例**（相对画布宽/高），字号用 pt。
- 一个页面 = 一个函数 build(prs) -> slide，放在 pages/pNNN.py。
- 中文默认微软雅黑，英文默认 Calibri。
"""

from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.oxml.ns import qn

EMU_PER_INCH = 914400
W_16_9 = int(13.333 * EMU_PER_INCH)
H_16_9 = int(7.5 * EMU_PER_INCH)

ALIGN = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
         "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY}
ANCHOR = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE,
          "bottom": MSO_ANCHOR.BOTTOM}
SHAPES = {
    "rect": MSO_SHAPE.RECTANGLE,
    "round": MSO_SHAPE.ROUNDED_RECTANGLE,
    "ellipse": MSO_SHAPE.OVAL,
    "oval": MSO_SHAPE.OVAL,
    "triangle": MSO_SHAPE.ISOSCELES_TRIANGLE,
    "rtriangle": MSO_SHAPE.RIGHT_TRIANGLE,
    "diamond": MSO_SHAPE.DIAMOND,
    "pentagon": MSO_SHAPE.PENTAGON,
    "hexagon": MSO_SHAPE.HEXAGON,
    "chevron": MSO_SHAPE.CHEVRON,
    "arrow": MSO_SHAPE.RIGHT_ARROW,
    "cyl": MSO_SHAPE.CAN,
    "star": MSO_SHAPE.STAR_5_POINT,
    "plus": MSO_SHAPE.MATH_PLUS,
    "blockarc": MSO_SHAPE.BLOCK_ARC,
    "donut": MSO_SHAPE.DONUT,
    "arc": MSO_SHAPE.ARC,
    "pie": MSO_SHAPE.PIE,
}


def new_deck(width=W_16_9, height=H_16_9):
    prs = Presentation()
    prs.slide_width = int(width)
    prs.slide_height = int(height)
    return prs


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def rgb(value):
    if isinstance(value, RGBColor):
        return value
    return RGBColor.from_string(str(value).lstrip("#").upper())


def _box(prs, box):
    W, H = prs.slide_width, prs.slide_height
    x, y, w, h = box
    return int(x * W), int(y * H), int(w * W), int(h * H)


def _paragraph_specs(content, runs):
    """把 content / runs 统一成 [[run_dict, ...], ...]，每个内层列表是一段。"""
    if runs is None:
        return [[{"text": line}] for line in str(content).split("\n")]
    paras = []
    for item in runs:
        if isinstance(item, (list, tuple)):
            paras.append([r if isinstance(r, dict) else {"text": str(r)} for r in item])
        elif isinstance(item, dict):
            paras.append([item])
        else:
            paras.append([{"text": str(item)}])
    return paras or [[{"text": ""}]]


def _style_run(run, size, bold, color, font, cjk, italic=False, spc=None, highlight=None):
    f = run.font
    f.size = Pt(size)
    f.bold = bool(bold)
    if italic:
        f.italic = True
    f.color.rgb = rgb(color)
    f.name = font
    rpr = run._r.get_or_add_rPr()
    if spc is not None:
        rpr.set("spc", str(int(round(spc))))  # 1/100 pt
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = rpr.makeelement(qn("a:ea"), {})
        rpr.append(ea)
    ea.set("typeface", cjk)
    if highlight:
        # a:highlight 必须排在填充之后、a:latin 之前（否则 PowerPoint 判 XML 非法）
        hl = rpr.makeelement(qn("a:highlight"), {})
        clr = rpr.makeelement(qn("a:srgbClr"), {"val": str(highlight).lstrip("#").upper()})
        hl.append(clr)
        latin = rpr.find(qn("a:latin"))
        if latin is not None:
            latin.addprevious(hl)
        else:
            rpr.insert(0, hl)


def text(prs, slide, box, content, size=18, bold=False, color="#000000",
         align="left", anchor="top", font="Calibri", cjk="Microsoft YaHei",
         spacing=1.0, margins=(0, 0, 0, 0), wrap=True, runs=None, vert=None, italic=False):
    """文本框。

    runs：一框多段样式。顶层每项是一段：dict=单 run 段落，(list/tuple)=多 run 段落，
          str=普通段落；run 字段 text/size/bold/color/font/cjk/italic/spc/highlight，
          缺省继承函数参数。例：
            k.text(prs, s, box, "", size=20, runs=[
                [{"text": "2026", "color": "#1F7A3D"},
                 {"text": "年度目标", "color": "#555555"}],
                {"text": "第二行", "bold": True},
            ])
    vert：竖排中文传 "eaVert"（列从右往左排；框宽按一列字宽给）。
    """
    x, y, w, h = _box(prs, box)
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = wrap
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = [
        int(m * EMU_PER_INCH) for m in margins]
    tf.vertical_anchor = ANCHOR[anchor]

    body_pr = tf._txBody.bodyPr
    if wrap:
        body_pr.set("wrap", "square")
    body_pr.set("horzOverflow", "clip")
    body_pr.set("vertOverflow", "clip")
    if body_pr.find(qn("a:noAutofit")) is None:
        body_pr.append(body_pr.makeelement(qn("a:noAutofit"), {}))

    if vert:
        body_pr.set("vert", vert)
    for i, specs in enumerate(_paragraph_specs(content, runs)):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = ALIGN[align]
        p.line_spacing = spacing
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        for spec in specs:
            run = p.add_run()
            run.text = str(spec.get("text", ""))
            _style_run(run,
                       size=spec.get("size", size),
                       bold=spec.get("bold", bold),
                       color=spec.get("color", color),
                       font=spec.get("font", font),
                       cjk=spec.get("cjk", cjk),
                       italic=spec.get("italic", italic),
                       spc=spec.get("spc"),
                       highlight=spec.get("highlight"))
    return tb


def shape(prs, slide, box, kind="rect", fill=None, line=None, line_w=1.0,
          radius=None, rot=0, dash=None, alpha=None, adjust=None, bleed=0.0):
    """bleed：外扩比例（占画布宽/高的比例），用于抵消渲染取整造成的 1–2px 白缝。

    背景/大色块建议 bleed=0.002（约 0.2%）；细线、文字不要用。
    """
    if bleed:
        x, y, w, h = box
        box = (x - bleed, y - bleed, w + 2 * bleed, h + 2 * bleed)
    x, y, w, h = _box(prs, box)
    sp = slide.shapes.add_shape(SHAPES[kind], x, y, w, h)
    sp.shadow.inherit = False
    if fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = rgb(fill)
        if alpha is not None:
            _set_fill_alpha(sp, alpha)
    else:
        sp.fill.background()
    if line:
        sp.line.color.rgb = rgb(line)
        sp.line.width = Pt(line_w)
    else:
        sp.line.fill.background()
    if radius is not None and kind == "round":
        sp.adjustments[0] = float(radius)
    if adjust:
        for i, v in enumerate(adjust):
            try:
                sp.adjustments[i] = float(v)
            except Exception:
                pass
    if rot:
        sp.rotation = float(rot)
    if dash:
        _append_ln(sp, "a:prstDash", {"val": dash})
    return sp


def poly(prs, slide, points, fill=None, line=None, line_w=1.0, bleed=0.0, alpha=None):
    """自由多边形（freeform）。points 为 0–1 比例坐标 [(x,y),...]，首尾自动闭合。

    用于弧/异形轮廓：调用方负责等弧长采样（步长 ≤3–4px 等效），本函数只连线。
    bleed：整体绕质心外扩比例（同 shape 的 bleed，消白缝）。
    """
    pts = list(points)
    if bleed and pts:
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        pts = [(cx + (x - cx) * (1 + bleed), cy + (y - cy) * (1 + bleed))
               for (x, y) in pts]
    W, H = prs.slide_width, prs.slide_height
    emu = [(int(round(x * W)), int(round(y * H))) for (x, y) in pts]
    fb = slide.shapes.build_freeform(emu[0][0], emu[0][1], 1.0)
    fb.add_line_segments(emu[1:], close=True)
    sp = fb.convert_to_shape()
    sp.shadow.inherit = False
    if fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = rgb(fill)
        if alpha is not None:
            _set_fill_alpha(sp, alpha)
    else:
        sp.fill.background()
    if line:
        sp.line.color.rgb = rgb(line)
        sp.line.width = Pt(line_w)
    else:
        sp.line.fill.background()
    return sp


def line(prs, slide, p1, p2, color="#000000", width=1.0, dash=None,
         arrow=False, both=False):
    W, H = prs.slide_width, prs.slide_height
    x1, y1 = int(p1[0] * W), int(p1[1] * H)
    x2, y2 = int(p2[0] * W), int(p2[1] * H)
    cn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, x1, y1, x2, y2)
    cn.line.color.rgb = rgb(color)
    cn.line.width = Pt(width)
    if dash:
        _append_ln(cn, "a:prstDash", {"val": dash})
    if arrow or both:
        _append_ln(cn, "a:tailEnd", {"type": "triangle", "w": "med", "len": "med"})
    if both:
        _append_ln(cn, "a:headEnd", {"type": "triangle", "w": "med", "len": "med"})
    return cn


def picture(prs, slide, box, path, crop=None):
    x, y, w, h = _box(prs, box)
    pic = slide.shapes.add_picture(path, x, y, w, h)
    if crop:
        l, t, r, b = crop
        pic.crop_left, pic.crop_top = float(l), float(t)
        pic.crop_right, pic.crop_bottom = float(r), float(b)
    return pic


def svg(prs, slide, box, svg_path):
    """嵌入 Office 2016+ 原生透明矢量 SVG（asvg:svgBlip 规范），附带透明回退图。"""
    import io
    from pathlib import Path
    from PIL import Image
    from pptx.opc.package import Part
    from pptx.oxml import parse_xml

    x, y, w, h = _box(prs, box)
    png_buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(png_buf, format="PNG")
    png_buf.seek(0)
    pic = slide.shapes.add_picture(png_buf, x, y, w, h)

    svg_blob = Path(svg_path).read_bytes()
    pkg = prs.part.package
    partname = pkg.next_partname("/ppt/media/image%d.svg")
    svg_part = Part(
        partname=partname,
        content_type="image/svg+xml",
        blob=svg_blob,
        package=pkg
    )
    svg_rid = slide.part.relate_to(
        svg_part, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    )

    blip = pic._element.find(f".//{qn('a:blip')}")
    if blip is not None:
        ext_xml = f'''
        <a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
          <a:ext uri="{{96DAC542-7CC2-4435-9C75-9610FA602F8E}}">
            <asvg:svgBlip xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main"
                          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                          r:embed="{svg_rid}"/>
          </a:ext>
        </a:extLst>
        '''
        blip.append(parse_xml(ext_xml))
    return pic


def fit(prs, box, aspect=16 / 9):
    """把给定比例的内容"contain"进 box，返回新的比例坐标。"""
    W, H = prs.slide_width, prs.slide_height
    x, y, w, h = box
    bx, by, bw, bh = x * W, y * H, w * W, h * H
    if bw / bh > aspect:
        nw, nh = bh * aspect, bh
    else:
        nw, nh = bw, bw / aspect
    nx, ny = bx + (bw - nw) / 2, by + (bh - nh) / 2
    return nx / W, ny / H, nw / W, nh / H


def _append_ln(sp, tag, attrs):
    ln = sp.line._get_or_add_ln()
    el = ln.makeelement(qn(tag), attrs)
    ln.append(el)
    return el


def _set_fill_alpha(sp, alpha):
    solid = sp.fill._xPr.find(qn("a:solidFill"))
    if solid is None:
        return
    clr = solid[0]
    el = clr.makeelement(qn("a:alpha"), {"val": str(int(alpha * 100000))})
    clr.append(el)


def save(prs, path):
    prs.save(str(path))
