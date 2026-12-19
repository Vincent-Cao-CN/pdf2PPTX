#!/usr/bin/env python3
"""版式原型查询：开工前先选一个原型，别从零发明版式。

用法：
  python3 layouts.py --list                 # 全部原型：id / 名称 / 何时用
  python3 layouts.py --show table_5col      # 某原型的完整参数（分区、列宽、字号档位、坑）
  python3 layouts.py --match "表格"          # 按关键词找
  python3 layouts.py --check                # 校验 JSON 完整性（缺字段会报错）
"""

import argparse
import json
import sys
from pathlib import Path

JSON_PATH = Path(__file__).resolve().parent.parent / "templates" / "layouts.json"
REQUIRED = ("id", "name", "use_when", "zones", "size_tiers", "primitives", "pitfalls")


def load():
    return json.loads(JSON_PATH.read_text())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--show")
    ap.add_argument("--match")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而不是可读文本")
    args = ap.parse_args()

    data = load()
    arcs = data["archetypes"]

    if args.check:
        bad = []
        for a in arcs:
            miss = [k for k in REQUIRED if k not in a]
            if miss:
                bad.append((a.get("id", "?"), miss))
        print(f"原型 {len(arcs)} 个；缺字段 {len(bad)} 个")
        for i, m in bad:
            print(f"  {i}: 缺 {m}")
        sys.exit(1 if bad else 0)

    if args.show:
        a = next((x for x in arcs if x["id"] == args.show), None)
        if not a:
            sys.exit(f"没有这个原型：{args.show}\n可用：{', '.join(x['id'] for x in arcs)}")
        if args.json:
            print(json.dumps(a, ensure_ascii=False, indent=1))
            return
        print(f"【{a['id']}】{a['name']}")
        print(f"  何时用：{a['use_when']}")
        if a.get("avoid_when"):
            print(f"  避免用：{a['avoid_when']}")
        print(f"  分区：{json.dumps(a['zones'], ensure_ascii=False)}")
        print(f"  列：{json.dumps(a.get('columns'), ensure_ascii=False)}")
        print(f"  字号档位：{json.dumps(a['size_tiers'], ensure_ascii=False)}")
        if a.get("line_pitch"):
            print(f"  行距：{a['line_pitch']} 倍字号")
        print(f"  图元：{', '.join(a['primitives'])}")
        print("  坑：")
        for p in a["pitfalls"]:
            print(f"    · {p}")
        if a.get("example"):
            print(f"  参考页：{a['example']}")
        return

    if args.match:
        kw = args.match
        hits = [x for x in arcs if kw in json.dumps(x, ensure_ascii=False)]
        if not hits:
            sys.exit(f"没有匹配「{kw}」的原型")
        for x in hits:
            print(f"{x['id']:22s} {x['name']}  —— {x['use_when']}")
        return

    # 默认 --list
    print(f"{len(arcs)} 个版式原型（坐标均为画布比例 0–1）：")
    for x in arcs:
        print(f"  {x['id']:22s} {x['name']:16s} {x['use_when']}")
    print("\n看某个原型的完整参数：  python3 layouts.py --show <id>")


if __name__ == "__main__":
    main()
