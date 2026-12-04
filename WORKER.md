# 单页重建作业说明（子会话模板）

> 主会话派发时整段复制，只替换 `<WORKDIR>` / `<NNN>`。
> 本文件是**踩坑总结**，不是可选项：下面每一条都是真实返工换来的。

## 任务
把 PDF 里的**一个 PPT 页面对象**（16:9 截图）重建成 PowerPoint 的一页。

- 工作区 `W = <WORKDIR>`
- 源图 `W/src/slides/s<NNN>.png`（1080×608，**颜色以此为准**）
- 高清参考 `W/src/hires/s<NNN>.png`（**读小字、量坐标用这张**）
- 模块 `W/pages/s<NNN>.py`（`build(prs)` 必须恰好新增 1 张 slide 并返回）
- 画布：`STATE.json` 的 slide = **13.333×7.5in（16:9）**，与源图同比例，坐标 1:1、不缩放不重排

## 达标线
- **`mean_blur`（结构指标，模糊 4px 后色差）：≤ 6.5**（密排页放宽到 8.5）
- **`ink_recall`：≥ 85%**（剔除底部水印行后）
- **零越界**：所有 shape 满足 `x≥0, y≥0, x+w≤1, y+h≤1`
- `mean`（原始色差）只作参考：密排页 12–18 属正常，**不要为了压 `mean` 反复折腾**

## 四条硬规则
1. **一页 = 一个页面对象**，不合并、不重排、不扩写。
2. **水印一律不画**：公众号品牌条/角标、二维码、页码、`N of 22`、日期都不复刻。
   （例外：页面自带的版权/说明**正文**属于幻灯片内容，应当画上。）
3. **文字必须是真文本**：禁止把文字画成图片；图形用 `k.shape`/`k.line`。
   **照片/插画/UI 截图允许 `k.picture`**——手机屏、产品截图、人物插画用位图既准又省事，别硬画矢量。
4. **先用数字，再看图**：`qa.py` + `diffmap.py` 能定位 80% 的问题，看图是最后手段。

## 绘图 API：`W/pptx_kit.py`（比例坐标 0–1，字号 pt，中文 Microsoft YaHei）

```python
import pptx_kit as k

def build(prs):
    s = k.blank(prs)
    k.shape(prs, s, (0, 0, 1, 1), fill="#FFFFFF")
    k.shape(prs, s, (x, y, w, h), kind="round", fill="#1F2937",
            line="#3B82F6", line_w=1, radius=0.15, dash="dash", rot=0)
    k.text(prs, s, (x, y, w, h), "文字\n可多行", size=14, bold=False,
           color="#FFFFFF", align="left", anchor="top", spacing=1.0)
    k.line(prs, s, (x1, y1), (x2, y2), color="#111111", width=1, arrow=True)
    return s
```

`kind`：`rect round ellipse triangle rtriangle diamond pentagon hexagon chevron arrow cyl star plus`

**字号换算**（别算错，错一次要返工一轮）：
- `src/slides/s<NNN>.png` 1080px 宽 ↔ 13.333in → ≈81dpi → **1px ≈ 0.889pt**
- `src/hires/s<NNN>.png` 2053px 宽 ↔ 13.333in → ≈154dpi → **1px ≈ 0.4675pt**（不是 300dpi）
- 渲染图 `render/p<NNN>.png` 2001px 宽 → **1px ≈ 0.4796pt**

## 工具（都只输出数字，不产生大图）

```bash
# 结构/墨迹/轮次
python3 <SKILL>/tools/qa.py --workdir W --page <NNN>
# 按 8×8 分块报「缺失% / 多余% / box」+ 偏色
python3 <SKILL>/tools/diffmap.py --page <NNN> --colors
```

`diffmap` 判读：
- **缺≈100% 且 多≈0%** → 真缺失，补元素
- **缺≈100% 且 多≈100%** → 元素错位，按 box 对齐
- **最底一行（r8）通常是水印 → 忽略**
- `--colors` 报 `Δ>10` 的块 → **大色块填错**，先改这些

## 实战经验（每条都对应一次返工）

1. **字重默认是常规（Regular），不是粗体。** 误用 bold 会让墨量翻倍、结构误差从 6 涨到 10。
2. **标题常是「双色 + 双字号」两段**（如绿 38pt + 灰 28pt），要拆两个 run 分别设色/字号/基线。
3. **不要臆造渐变。** 先逐行/逐列取中值色，`dmax≈0` 就是平涂；造渐变只会把 `mean_blur` 推高。真有渐变的用 6–15 段实测色分层近似。
4. **字号按墨迹高度实测，宽度用负字距 `spc`（1/100 pt）校准。** 不要靠缩字号去对宽度——会把字压小、版面变空。
5. **浅色底不能用近白/纯白。** 与背景差 <18 会被判为"没有内容"，是 `mean_blur` 偏高最常见的原因（一次能差出 20%+ 的未覆盖率）。
6. **多数卡片没有投影。** 实测空白是纯白就别加；只有实测到 `#E3E3E3/#CFCFCF` 细线时才补。
7. **"颜色不对"经常是几何错。** 柱图基线高 13px 会让整条填充带的中值色变粉；先查位置，再改色值。
8. **禁止越界**，写完自查 `x+w>1 or y+h>1` 的条目必须为 0。
9. **禁止并发写同一模块**：一个模块同时只有一个写入方，否则文件会混成两版。

## 预算 / 熔断
- **读图累计 ≤2 次，每次 ≤600px 宽局部裁片**；禁止读整页大图、禁止读 PDF/pptx/其它页渲染图。
- 单页最多 3 轮；不达标就写盘返回 `blocked` 并说明卡在哪一格。
- token 明显偏大立即停手，返回 `need_more`（主会话会拆成更小的会话，别硬撑——撑过头会吃 400）。

## 返回格式（严格，≤10 行）
```
P<NNN> status=done|blocked|need_more mean_blur=<x.x> recall=<xx> 未覆盖=<xx>% rounds=<n>
changed: <一句话>
left: <遗留问题，没有就写 none>
```
