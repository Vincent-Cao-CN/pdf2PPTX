---
name: pdf-to-editable-pptx
description: 把 PDF（每页为 PPT 页面截图）重建为可编辑 PPTX 的分批执行方法。适用于 PDF→可编辑 PPT、逐页 1:1 复刻、按图重建幻灯片、python-pptx 页面重建、PDF/PPT 视觉校对。关键词：PDF 转 PPT、PDF 转可编辑 PPTX、复刻幻灯片、逐页对齐。内置防 400 协议：主会话只做调度，每批 1-2 页交给子会话，禁止把整页渲染图读进上下文（否则 IBM ICA 网关会返回 failed to read request body）。
---

# PDF → 可编辑 PPTX：分批重建方法

## 0.0 单元判定（2026-11-29 修正，最高优先级）

**工作单元是「PPT 页面对象」，不是「PDF 页」。** 源 PDF 常常是文章/网页的打印稿：
一页 PDF 里可能上下并排嵌了 2 张甚至更多 16:9 的幻灯片截图，还夹着正文、
浏览器页眉页脚、公众号水印。按 PDF 页建画布 = 把多张幻灯片压进一张 A4 竖版里，
字号被压到 4–6pt，`ink_recall` 永远不达标——2026-11-28 的一次 22 页任务就是这样翻车的。

开工第一件事永远是：

```bash
python3 tools/init_slide_objects.py --pdf SRC.pdf --workdir W --output OUT.pptx
```

它用 PDF 内容流的 CTM 取每个图片对象的精确落点，按视觉顺序（页升序→页内自上而下）
切成独立页面，画布固定 16:9（13.333×7.5in），并额外导出 300dpi 高清裁片供读字。
只有在源 PDF 确认「一页 = 一张幻灯片」时，才用 `init_workspace.py`。

硬规则：
1. **只转 PPT 页面对象**：文章正文、文末卡片、二维码、装饰小图一律跳过（`STATE.skipped_objects` 有记录）。
2. **页码重新编号**：忽略源 PDF 页码，按新顺序 `s001…sNNN`，幻灯片序号与之对齐。
3. **新文件替换旧文件**：不留副本；输出目录只留一份同名文件。
4. **水印一律不画**：截图内的品牌条/角标/二维码、浏览器页眉页脚、页码日期都不进成品；必须保留位图的区域要裁掉或遮盖水印部分。
5. **样板先行**：每个新任务先做第 1、2 个页面对象，交用户目视确认后才批量。

## 0. 为什么必须分批（背景）

2026-11 的三次实测（Codex 2 条 + OpenCode 2 条会话）全部死在同一个错误上：

```
HTTP 400  litellm.BadRequestError: Hosted_vllmException -
{"error":{"message":"failed to read request body","code":400}}
```

共同点：会话把 PDF 页面图、渲染图反复读进上下文 → 单次请求 5–28 MB / 134K–616K token
→ 请求在网关侧卡 127–147 秒后被断开。**模型上下文是 1M，但网关先撑不住。**

结论：能否做完整个文件，取决于**每个请求的体量**，不取决于模型上下文。所以：
**隔离会话 + 每批 1–2 页 + 用数字代替看图。**

## 1. 角色与硬性预算（不可协商）

| 角色 | 上下文里允许出现 | 绝对禁止 | 预算 |
|---|---|---|---|
| 主会话（调度） | `STATE.json`、`next_batch` 的 JSON、子会话 ≤10 行汇报 | 读 `*.png`/`*.pdf`/`*.pptx`；读整页渲染图 | 每批 ≤1K token |
| 子会话（1–2 页） | 源码、该页源图（**最多 2 次**、≤800px 小图）、`qa` 输出的数字 | 反复整页比对；一次读多张全页图 | ≤40K token / 单页 ≤3 轮 |
| 收尾会话（QA） | 只跑脚本 + 读汇总表 | 逐页看图 | 同子会话 |

触发熔断（任一满足即停手写盘，返回 `need_more`）：
- 读图 ≥3 次或累计图片 >2 张；
- 同一页已改 3 轮仍不达标；
- 感觉"再看一眼整页"——这是最危险的冲动。

## 2. 工作区结构（由脚本生成）

```
<workdir>/
├── STATE.json            # 唯一状态源（调度器只读它）
├── pptx_kit.py           # 页面绘制工具（比例坐标 0–1，字号 pt）
├── src/pages/p001.png    # PDF 每页原图（init 渲染，150dpi）
├── pages/p001.py         # 每页的构建模块：build(prs) → slide
├── qa/p001.json          # 数字指标（脚本产出，不给模型看图）
├── crops/p001_cmp.png    # 需要时生成的左右对照小图（≤800px）
├── render/               # 临时渲染
└── out/<文件名>.pptx     # 最终产物（默认输出到源文件同目录）
```

## 3. 执行流程

### 阶段 A：初始化（主会话，1 次）

```bash
python3 <skill>/tools/init_workspace.py --pdf "<源文件.pdf>" [--workdir DIR] [--dpi 150]
python3 <skill>/tools/next_batch.py --workdir DIR
```

`init` 会：渲染每页、算内容外框（去掉白边）、写 `STATE.json`、复制 `pptx_kit.py`。
把 `next_batch` 输出的页数/比例/批次**汇报给用户一次**，然后进入循环。

### 阶段 B：循环（每批 1–2 页，一个独立子会话）

```
1. next_batch → 取 2 页
2. 派发子会话（模板见 WORKER.md），只给它：源图路径、模块路径、页码、预算
3. 子会话：看一眼源页 → 用 qa.py --region ... --save-region 固定"有效区域"（去掉页眉页脚/水印）
   → 写 pages/pNNN.py → qa.py（数字）→ 必要时生成 1 张 cmp 小图 → 再改
4. 子会话达标后：record.py 标记 done，返回 ≤10 行汇报（页码/分数/文件/遗留）
5. 主会话更新状态（脚本），取下一批
```

**达标线**（四个一起满足，缺一不算过）：
`mean ≤ 6`、`pct(>12) ≤ 12%`、`ink_recall ≥ 95%`、`ink_precision ≥ 90%`
`ink_recall` 是"源页墨迹被覆盖的比例"，专门防"大片空白也算高分"。

每批**必须新开子会话**；同一子会话不得跨批复用（否则又变成大上下文）。

### 阶段 C：收尾（主会话）

```bash
python3 <skill>/tools/assemble.py --workdir DIR
```

校验：页数 == `STATE.json.page_count`、可重新打开、文件大小合理、对象可编辑（文本+形状计数）。
最后把输出路径与 qa 汇总表交给用户；**收尾会话不逐页看图**。

停止规则：
- 全部页 `done` → 收尾；
- 某页 3 轮不达标 → 标 `blocked` 并记录原因，继续其它页，最后统一汇报；
- 子会话返回 400 → 直接丢弃该子会话，**新开**一个同页子会话（不要重试同一条）。

## 4. 视觉校对规则（关键）

**用数字代替看图。** `qa.py` 会给：平均色差、超阈值像素占比、**ink 覆盖率**、3×3 网格色差、最差区域坐标、缺失主色。
优先按数字定位区域，再针对该区域生成 **一张** `cmp` 小图（源/渲染左右并排、总宽 ≤800px）做人工判断。

`region`（有效区域）：PDF 页面常带页眉、页码、水印和大量白边。首次检查时用
`qa.py --region x0,y0,x1,y1 --save-region` 把真正的页面内容框固定下来，
之后所有对比都用这个框；确认过一次就不要再整页看图。

字体：中文 `Microsoft YaHei`（微软雅黑），英文 `Calibri`。
可编辑性：文字用文本框、图形用 shape；照片/插画/3D 图/复杂装饰保留位图。
去掉水印与页脚（用户明确要求时）。

## 5. 故障处理

| 现象 | 处理 |
|---|---|
| 子会话 400 `failed to read request body` | 丢弃该子会话，新开一个只含 1 页的子会话 |
| 主会话 400 | 结束当前调度会话，新开调度会话，读 `STATE.json` 续跑（状态全在盘上） |
| 单页 token/读图超预算 | 写盘后返回 `need_more`，由主会话拆成更小的续跑子会话 |
| 渲染失败 | 检查 `soffice` 是否可用；`qa.py` 会打印 stderr 摘要 |
| 某页版式与页面比例冲突 | 以 `STATE.json.slide` 为画布，内容按比例重排，不强行拉伸 |

## 6. 一次性配置（可选，强烈建议）

两个前端都把上下文声明成 1,048,576，导致**永不自动压缩**，直接撞网关：

- `~/.config/opencode/opencode.json` → 该模型 `limit.context` 改 `131072`
- `~/.codex/ibm-model-catalog.json` → 该模型 `context_window`/`max_context_window` 改 `131072`

改后两端会在约 9 万 token 自动压缩，等于多一道保险。改前先备份。

## 7. 命令速查

```bash
T=<skill>/tools
python3 $T/init_workspace.py --pdf SRC.pdf [--workdir W] [--dpi 150] [--slide-size 16:9]
python3 $T/next_batch.py --workdir W [--size 2]
python3 $T/qa.py --workdir W --page 5 [--region 0.05,0.03,0.95,0.66 --save-region] [--crop 0.1,0.2,0.6,0.5]
python3 $T/crop.py --image IMG --box x0,y0,x1,y1 [--max-width 800]
python3 $T/record.py --workdir W --page 5 --status done --score 97.2 --rounds 2 --note "..."
python3 $T/assemble.py --workdir W
```
