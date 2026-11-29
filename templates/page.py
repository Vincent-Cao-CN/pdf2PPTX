"""单页模块模板：复制成 pages/pNNN.py 后修改。

契约：build(prs) 必须新增且只新增一张 slide，并返回它。
坐标一律用 0–1 比例（x, y, w, h），字号用 pt。
"""

import pptx_kit as k

# 与源图一致的配色常量放在这里，便于逐项核对
INK = "#1F3864"
ACCENT = "#C00000"


def build(prs):
    s = k.blank(prs)
    k.shape(prs, s, (0, 0, 1, 1), fill="#FFFFFF")
    k.text(prs, s, (0.06, 0.06, 0.88, 0.10), "标题占位", size=28, bold=True, color=INK)
    k.shape(prs, s, (0.06, 0.18, 0.12, 0.008), fill=ACCENT)
    return s
