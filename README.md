# pdf2PPTX — 把 PDF 里的 PPT 页面重建为可编辑 PPTX

一个给 AI Agent 用的技能（skill）：把 PDF（尤其是网页/文章打印稿里嵌着的幻灯片截图）**逐个页面对象**重建为 PowerPoint 原生可编辑页面——文字是文本框、图表是形状与连线，而不是把截图贴进 PPT。

## 它解决什么

| 常见做法 | 问题 | 本技能 |
|---|---|---|
| 把 PDF 每页当一张幻灯片 | 文章类 PDF 一页里往往并排塞了 2 张甚至 4 张 16:9 截图，按页建画布会把幻灯片压成 A4 竖版、字号降到 4–6pt，后续无论怎么调都不达标 | 解析 PDF 内容流，取每个图片对象的精确落点，**一个 16:9 对象 = 一张幻灯片** |
| 截图直接贴图 | 不可编辑，等于没转 | 文字全部真实文本框，图形用 shape/line，仅照片/插画/二维码保留位图 |
| 一次性跑整份 | 上下文把网关打爆（`failed to read request body`，400） | 主会话只调度，每批 1–2 页交给独立子会话，用数字指标代替看图 |

## 核心思路

```
init_slide_objects.py  →  识别 16:9 页面对象、切成独立源图、固定 16:9 画布
        ↓
子会话（1–2 页）      →  写 pages/sNNN.py（pptx_kit 比例坐标绘制）
        ↓
qa.py                 →  渲染 + 与源图比对，只输出数字（mean / pct / ink_recall / ink_precision）
        ↓
record.py / assemble.py →  记录状态、合并成品、字体规范化、低分页清单
```

**用数字代替看图**是关键：`qa.py` 给平均色差、超阈值像素占比、墨迹召回/精确率、3×3 网格最差区域、缺失主色。只有需要人工判断时才生成一张 ≤800px 的左右对照小图。

## 安装

```bash
git clone https://github.com/Vincent-Cao-CN/pdf2PPTX.git \
  ~/.agents/skills/pdf-to-editable-pptx
```

依赖：

```bash
pip install python-pptx numpy pillow pypdf
```

外部命令：`pdftoppm` / `pdfinfo`（poppler）、`soffice`（LibreOffice，用于渲染校验）。

## 快速开始

```bash
T=~/.agents/skills/pdf-to-editable-pptx/tools

# 1. 按 16:9 页面对象初始化工作区（文章类 PDF 用这个）
python3 $T/init_slide_objects.py --pdf in.pdf --workdir W --output out.pptx

# 2. 取下一批
python3 $T/next_batch.py --workdir W --size 2

# 3. 子会话写 W/pages/sNNN.py 后校验（只输出数字）
python3 $T/qa.py --workdir W --page 1

# 4. 记录 / 合并
python3 $T/record.py --workdir W --page 1 --status done --score 97.6 --rounds 2
python3 $T/assemble.py --workdir W
```

如果确认「PDF 一页 = 一张幻灯片」，改用 `init_workspace.py`（按页切分、支持 `--slide-size 16:9|4:3|source`）。

## 达标线

单页四项同时满足才算通过：

| 指标 | 阈值 | 含义 |
|---|---|---|
| `mean` | ≤ 6 | 平均像素色差（0–255） |
| `pct(>12)` | ≤ 12% | 色差超 12 的像素占比 |
| `ink_recall` | ≥ 95% | 源页墨迹被覆盖的比例，防「大片空白也高分」 |
| `ink_precision` | ≥ 90% | 重建墨迹落在源墨迹附近的比例，防「乱涂」 |

## 五条硬规则

1. **只转 PPT 页面对象**：文章正文、文末卡片、二维码、装饰小图一律跳过。
2. **每页 16:9**：画布 13.333×7.5in，与源对象同比例 1:1 映射，不拉伸。
3. **严格一对一**：一个页面对象 → 一张幻灯片，不合并、不重排。
4. **水印一律不画**：截图内的品牌条/角标、浏览器页眉页脚、页码、日期都不进成品。
5. **样板先行**：新任务先做前 2 页交人类确认，通过后才批量执行。

## 目录结构

```
SKILL.md              # 方法说明（给 Agent 读的主文档）
WORKER.md             # 单页子会话的作业说明模板
PROMPT.md             # 可直接粘贴的调用 prompt
tools/
  init_slide_objects.py  # 按 16:9 页面对象切分（文章类 PDF）
  init_workspace.py      # 按 PDF 页切分（页面即幻灯片）
  pptx_kit.py            # 比例坐标绘图工具（shape/text/line/picture）
  qa.py                  # 渲染 + 数字比对
  record.py              # 页状态记录（原子写）
  next_batch.py          # 批次调度
  assemble.py            # 合并 + 字体规范化 + 质量汇总
  crop.py                # 局部裁切对照图
templates/page.py     # 单页模块模板
```

## 已知边界

- 源截图里的极小字号（4–6pt 级）无法逐像素复刻，`mean` 会略高于 6；报告里会区分「版式偏差」与「按规则不画的元素（水印/页眉脚）」。
- 中文默认微软雅黑；若渲染端缺字体，LibreOffice 会自动替换，不影响成品在 PowerPoint 中的显示。
- 位图只用于照片、插画、二维码等像素内容，且不得含水印。
