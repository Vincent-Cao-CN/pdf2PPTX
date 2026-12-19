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


def text(prs, slide, box, content, size=18, bold=False, color="#000000",
         align="left", anchor="top", font="Calibri", cjk="Microsoft YaHei",
         spacing=1.0, margins=(0, 0, 0, 0), wrap=True):
    x, y, w, h = _box(prs, box)
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = wrap
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = [
        int(m * EMU_PER_INCH) for m in margins]
    tf.vertical_anchor = ANCHOR[anchor]
    for i, line in enumerate(str(content).split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = ALIGN[align]
        p.line_spacing = spacing
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        run = p.add_run()
        run.text = line
        f = run.font
        f.size = Pt(size)
        f.bold = bold
        f.color.rgb = rgb(color)
        f.name = font
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            ea = rpr.makeelement(qn("a:ea"), {})
            rpr.append(ea)
        ea.set("typeface", cjk)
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
