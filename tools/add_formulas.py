# -*- coding: utf-8 -*-
"""增补公式（网络多源交叉核对 + 教材章节归属），维护双向引用。

当前只补两个真题标注时发现的缺口：
  F-SOLID-019 棱台体积       —— 2022-4（水库）、2023-14（正四棱台）
  F-SOLID-020 圆锥侧面积     —— 2021-3（侧面展开半圆求母线）

来源核对（2026-12-11）：
  棱台体积 V = h/3·(S₁ + √(S₁S₂) + S₂)
    - 51jiaoxi 讲义：写成 V = (1/3)(S' + √SS' + S)h  → 一致
    - 作业帮：OCR 坏成 √(S1²)/2 → 不采用
  圆锥侧面积 S = πrl（r 底半径，l 母线）
    - 作业帮「高中数学会考必背公式」与 51jiaoxi 讲义一致

注意：脚本幂等，已存在就跳过；两个 JSON 同时写，写完跑 validate_data.py 验双向一致。
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F_PATH = os.path.join(ROOT, "data", "formulas.json")
K_PATH = os.path.join(ROOT, "data", "knowledge.json")

ADDS = [
    {
        "formula_id": "F-SOLID-019",
        "name": "棱台的体积公式",
        "latex": r"V = \dfrac{h}{3}\left(S_{1} + \sqrt{S_{1}S_{2}} + S_{2}\right)",
        "domain": "立体几何",
        "kp_refs": ["K-SOLID-007"],
    },
    {
        "formula_id": "F-SOLID-020",
        "name": "圆锥的侧面积公式",
        "latex": r"S_{\text{侧}} = \pi r l \quad (r\ \text{为底面半径},\ l\ \text{为母线长})",
        "domain": "立体几何",
        "kp_refs": ["K-SOLID-007"],
    },
]


def main():
    f = json.load(open(F_PATH, encoding="utf-8"))
    k = json.load(open(K_PATH, encoding="utf-8"))
    fmap = {x["formula_id"]: x for x in f}
    kmap = {x["kp_id"]: x for x in k}

    changed = 0
    for a in ADDS:
        fid = a["formula_id"]
        if fid in fmap:
            print(f"已存在，跳过 {fid}")
            continue
        f.append(dict(a))
        for kid in a["kp_refs"]:
            if kid in kmap and fid not in kmap[kid]["formulas"]:
                kmap[kid]["formulas"].append(fid)
        changed += 1
        print(f"新增 {fid}: {a['name']}")
        print(f"  {a['latex']}")
        print(f"  挂到 {a['kp_refs']}")

    if changed:
        json.dump(f, open(F_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        open(F_PATH, "a", encoding="utf-8").write("\n")
        json.dump(k, open(K_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        open(K_PATH, "a", encoding="utf-8").write("\n")
    print(f"\n新增 {changed} 条")


if __name__ == "__main__":
    main()
