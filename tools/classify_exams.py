# -*- coding: utf-8 -*-
"""把历年高考卷按梯队分级，产出台账。

梯队规则（C 与组内约定，基准时间 2026-12）：
  P0  广东用卷：2021 年广东首届新高考起，含「广东」的全部卷（2021-2026，6 份）
  P1  近五年（2022-2026）其他普通高考卷，含非广东的新高考卷
  P2  其余：2021 及以前、春季高考

P0 用来建指纹库与出题参照，P1 作补充，P2 只登记不处理——1952 年至今的卷子
格式与考纲都变了，拿来做「撞题判重」会把正常题误判成模板题。

用法：python tools/classify_exams.py [--src <目录>]
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.environ.get("GAOKAO_EXAM_SRC", os.path.join(ROOT, "external", "gaokaomath-main"))
RECENT_FROM = 2022   # 近五年：2022-2026
P0_FROM = 2021       # 广东首届新高考


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=DEFAULT_SRC)
    ap.add_argument("--out", default=os.path.join(ROOT, "data"))
    args = ap.parse_args()
    if not os.path.isdir(args.src):
        sys.exit(f"找不到试卷源目录：{args.src}；请用 --src 或环境变量 GAOKAO_EXAM_SRC 指定 gaokaomath-main 根目录")

    rows = []
    for track in ("普通高考", "春季高考"):
        base = os.path.join(args.src, track)
        if not os.path.isdir(base):
            continue
        for year_dir in sorted(os.listdir(base)):
            ydir = os.path.join(base, year_dir)
            if not os.path.isdir(ydir) or not year_dir.isdigit():
                continue
            year = int(year_dir)
            for f in sorted(os.listdir(ydir)):
                if not f.lower().endswith(".pdf"):
                    continue
                stem = f[:-4]
                paper = re.sub(r"^\d{4}", "", stem).strip() or "（无卷别）"
                has_gd = "广东" in paper
                if track == "春季高考":
                    tier = "P2"
                elif year >= P0_FROM and has_gd:
                    tier = "P0"
                elif year >= RECENT_FROM:
                    tier = "P1"
                else:
                    tier = "P2"
                rows.append({
                    "year": year, "track": track, "paper": paper,
                    "gd": has_gd, "tier": tier,
                    "path": os.path.relpath(os.path.join(ydir, f), args.src).replace("\\", "/"),
                    "kb": round(os.path.getsize(os.path.join(ydir, f)) / 1024),
                })

    c = Counter(r["tier"] for r in rows)
    print(f"共 {len(rows)} 份：P0 {c['P0']}、P1 {c['P1']}、P2 {c['P2']}")
    print()

    p0 = [r for r in rows if r["tier"] == "P0"]
    print("--- P0 广东现用卷 ---")
    for r in sorted(p0, key=lambda x: x["year"]):
        print(f"  {r['year']}  {r['paper'][:46]:<48} {r['kb']:>5} KB")

    p1 = [r for r in rows if r["tier"] == "P1"]
    print(f"\n--- P1 近五年其他卷（{len(p1)} 份，按年份）---")
    for y in range(RECENT_FROM, 2027):
        names = [r["paper"] for r in p1 if r["year"] == y]
        if names:
            short = [re.sub(r"\(.*?\)", "", n)[:18] for n in names]
            print(f"  {y}: " + "、".join(short))

    print(f"\n--- P2（{c['P2']} 份，只登记）---")
    ys = sorted({r["year"] for r in rows if r["tier"] == "P2"})
    print(f"  年份跨度 {ys[0]}–{ys[-1]}；含春季高考 {sum(1 for r in rows if r['track'] == '春季高考')} 份")

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "exam_index.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)

    md = ["# 高考真题台账", "",
          f"> 源：`{args.src}`　共 {len(rows)} 份 PDF。",
          "> P0 广东现用卷 → 建指纹库；P1 近五年其他卷 → 补充参照；P2 只登记不处理（考纲与格式已变，拿来做撞题判重会误伤）。", "",
          "## 梯队", "",
          "| 梯队 | 份数 | 处理 |", "|---|---|---|",
          f"| P0 广东现用卷 | {c['P0']} | 全部转 Markdown，逐题标指纹 |",
          f"| P1 近五年其他卷 | {c['P1']} | 按需转，用于跨卷撞题比对 |",
          f"| P2 其余 | {c['P2']} | 不处理，仅登记 |", "",
          "## P0 明细", "",
          "| 年份 | 卷别 | 大小 |", "|---|---|---|"]
    for r in sorted(p0, key=lambda x: x["year"]):
        md.append(f"| {r['year']} | {r['paper']} | {r['kb']} KB |")
    md += ["", "## P1 明细", "", "| 年份 | 卷别 |", "|---|---|"]
    for r in sorted(p1, key=lambda x: (x["year"], x["paper"])):
        md.append(f"| {r['year']} | {r['paper']} |")
    open(os.path.join(args.out, "EXAM_INDEX.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print(f"\n台账：data/EXAM_INDEX.md、data/exam_index.json")


if __name__ == "__main__":
    main()
