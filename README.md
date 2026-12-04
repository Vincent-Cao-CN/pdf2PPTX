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

## 达标线（2026-12 修正：结构指标与字形指标分开）

只有 `mean` 不够用：源图是柔化截图 + 偏压缩中文字体，密排页 `mean` 天然 12–18，
做多准都过不了 `≤6`，于是「字体不可得」会掩盖真实的版式错。所以分两个口径：

| 指标 | 阈值 | 含义 |
|---|---|---|
| **`mean_blur`**（结构） | ≤ 6.5（密排页 ≤ 8.5） | 高斯模糊 4px 后的色差，只反映**版式/色块/位置** |
| `ink_recall` | ≥ 85% | 源页墨迹被覆盖比例（剔除底部水印行） |
| `mean`（参考） | 12–18 属正常 | 原始像素色差，受字形影响大，**别为它反复折腾** |
| 越界检查 | 0 条 | 所有 shape 满足 `x+w≤1, y+h≤1` |

`qa.py` 会打印 `mean_blur` 的 3×3 分区表；`diffmap.py` 进一步细到 8×8，并给出偏色块：

```bash
python3 tools/diffmap.py --page 7 --colors
```

判读：**缺≈100% 且多≈0%** = 没画；**缺≈100% 且多≈100%** = 错位；最底一行多为水印，忽略。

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
  qa.py                  # 渲染 + 数字比对（mean / mean_blur / ink / 轮次）
  diffmap.py             # 8×8 分块定位「缺失/多余/偏色」，不用看图
  record.py              # 页状态记录（原子写）
  next_batch.py          # 批次调度
  assemble.py            # 合并 + 字体规范化 + 质量汇总
  crop.py                # 局部裁切对照图
templates/page.py     # 单页模块模板
```

## 成本控制（实测，按收益排序）

一次 35 页任务的实际消耗里，**90% 以上是上下文反复重发**，不是「读了多少图」。
以下措施合计可省 50–70%：

1. **开工第一分钟跑 `pdfimages -list` 定单元**：判断错单元 = 整版作废，实测占掉约 1/3 预算。
2. **样板选「最难的一页」**（不是封面）：一次把验收口径定死，避免中途改指标导致全量返工。
3. **有文字层的 PDF 先抽文本**（`pdftotext -f N -l N -layout`）：worker 直接读文本，不靠看图猜字。
4. **用 `diffmap --colors` 代替看图**：实测把单页返工从 8 轮压到 2 轮。
5. **并发固定 2–3 路**：实测 5–6 路时网关开始批量返回 400，重派 = 重复读图 + 重复推理。
6. **子会话读图预算写死在 prompt 里**：累计 ≤2 次、每次 ≤600px 局部裁片。

## 已知边界

- 源截图里的极小字号（4–6pt 级）无法逐像素复刻，`mean` 会略高于 6；报告里会区分「版式偏差」与「按规则不画的元素（水印/页眉脚）」。
- 中文默认微软雅黑；若渲染端缺字体，LibreOffice 会自动替换，不影响成品在 PowerPoint 中的显示。
- 位图只用于照片、插画、二维码等像素内容，且不得含水印。
