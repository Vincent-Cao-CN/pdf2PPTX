# 子会话（Worker）Prompt 模板

主会话派发时**整段复制**，只替换 `<>` 占位符。

```
【任务】重建 PDF 第 <N> 页（本批 <K> 页：<N1,N2>）
【工作区】<WORKDIR>
【源图】<WORKDIR>/src/pages/p<NNN>.png
【模块】<WORKDIR>/pages/p<NNN>.py（新建或修改）
【画布】<WORKDIR>/STATE.json 的 slide（宽高已定，不要改）
【目标】四个指标同时满足：mean ≤6、pct(>12) ≤12%、ink_recall ≥95%、ink_precision ≥90%

【绘图 API】<WORKDIR>/pptx_kit.py（比例坐标 0–1，字号 pt）
  import pptx_kit as k
  def build(prs):
      s = k.blank(prs)
      k.shape(prs, s, (x,y,w,h), fill="#RRGGBB", ...)
      k.text(prs, s, (x,y,w,h), "文字", size=18, color="#RRGGBB", cjk="Microsoft YaHei")
      return s

【流程】
1. 只看这一页源图 1 次；用 qa.py --region ... --save-region 固定有效区域（去掉页眉/页码/水印）
   需要细节时用 crop.py 取局部小图，不要整页反复读
2. 写/改 pages/p<NNN>.py
3. 跑 qa.py，按返回的"最差区域 + 缺失主色 + ink 覆盖"改；最多 3 轮
4. 达标后 record.py 标记 done
5. 返回 ≤10 行汇报

【硬性预算】
- 读图 ≤2 次，且每张 ≤800px 宽
- 本会话 token 明显偏大时立即停下，写盘并返回 need_more
- 禁止读 PDF、禁止读整份 pptx、禁止读其它页的渲染图

【返回格式（严格）】
P<NNN> status=done|blocked score=<xx.x> mean=<x.x> rounds=<n>
changed: <改了哪些对象，一句话>
left: <遗留问题，没有就写 none>
```

## 主会话如何使用返回值

- `done` → `record.py --status done --score ...`，取下一批。
- `blocked` → 记录原因，跳过该页继续，最后一并汇报。
- `need_more` → 把该页拆成 1 页的续跑子会话（新会话，不是重试）。
- 子会话报 400 → 丢弃，新开同页子会话。
