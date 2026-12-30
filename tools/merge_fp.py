# -*- coding: utf-8 -*-
"""合并真题指纹：data/_fp/*.json → data/exam_fingerprints.json

按年份分文件标注，一次性合并。合并时：
  - 去掉 source 字段（路径由 data/exam_index.json 按 year+paper 关联，避免每条重复长路径）
  - 按 fp_id 去重（后读的覆盖先读的；已有合并结果里的 note 等补充字段会保留）
  - 按 年份、题号 排序
"""
import json
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "exam_fingerprints.json")
SRC = os.path.join(ROOT, "data", "_fp")


def load(path):
    data = json.load(open(path, encoding="utf-8"))
    for it in data:
        it.pop("source", None)
    return data


def main():
    merged = {}
    files = sorted(glob.glob(os.path.join(SRC, "*.json")))
    if not files:
        sys.exit(f"{SRC} 下没有标注文件")
    for f in files:
        for it in load(f):
            merged[it["fp_id"]] = it
    if os.path.exists(OUT):
        for it in load(OUT):
            cur = merged.get(it["fp_id"])
            if cur is None:
                merged[it["fp_id"]] = it
            else:
                for k, v in it.items():
                    cur.setdefault(k, v)

    rows = sorted(merged.values(), key=lambda x: (x["year"], x["qno"]))
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    from collections import Counter
    c = Counter(r["year"] for r in rows)
    print(f"合并 {len(files)} 个文件 → {len(rows)} 条")
    print("  " + "、".join(f"{y}: {c[y]}" for y in sorted(c)))


if __name__ == "__main__":
    main()
