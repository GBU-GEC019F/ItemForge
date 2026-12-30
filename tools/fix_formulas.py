# -*- coding: utf-8 -*-
"""公式审计修正：按数学含义逐条核对后的 8 处修正。

2026-12-11 全量核对 127 条，结果：
  语法层面 0 问题（花括号、left/right 都平衡）
  数学错误 2、前提缺失 3、内容不全 3

修正表写成脚本而不是直接改 JSON，是为了可追溯：
每条都保留 before/after，跑之前检查 before 是否匹配，不匹配就报错（防止重复执行或数据已被改过）。

用法：python tools/fix_formulas.py [--check]
  --check 只检查不写盘
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "data", "formulas.json")

FIXES = [
    {
        "id": "F-SOLID-012",
        "kind": "数学错误",
        "why": "二面角平面角取 [0,π]，法向量夹角取决于取向，余弦的绝对值才等于法向量夹角余弦；"
               "同组的 F-SOLID-011（线面角）和 F-SOLID-013（点面距）都带了绝对值，这条漏了",
        "before": r"\cos\theta = \dfrac{\vec{n}_{1}\cdot\vec{n}_{2}}{|\vec{n}_{1}|\,|\vec{n}_{2}|}",
        "after": r"|\cos\theta| = \dfrac{|\vec{n}_{1}\cdot\vec{n}_{2}|}{|\vec{n}_{1}|\,|\vec{n}_{2}|}",
    },
    {
        "id": "F-SEQ-006",
        "kind": "数学错误",
        "why": "等比中项只要求 a,c 同号（ac>0），b 可正可负。反例：1, -2, 4 公比 -2，是等比数列，但三者不同号",
        "before": r"b^{2} = ac \quad (a,b,c \text{ 同号且非零})",
        "after": r"b^{2} = ac \quad (ac>0,\ b=\pm\sqrt{ac})",
    },
    {
        "id": "F-FUNC-017",
        "kind": "内容不全",
        "why": "名称是「对数的积与商法则」，但只给了积的公式，漏了商",
        "before": r"\log_{a}(MN) = \log_{a} M + \log_{a} N",
        "after": r"\log_{a}(MN) = \log_{a} M + \log_{a} N,\quad \log_{a}\dfrac{M}{N} = \log_{a} M - \log_{a} N",
    },
    {
        "id": "F-FUNC-021",
        "kind": "前提缺失",
        "why": "零点存在定理必须假设 f 在 [a,b] 上连续，否则结论不成立",
        "before": r"f(a)\,f(b) < 0 \Rightarrow \exists x_{0} \in (a,b),\ f(x_{0}) = 0",
        "after": r"f \text{ 在 } [a,b] \text{ 连续},\ f(a)\,f(b)<0 \Rightarrow \exists x_{0}\in(a,b),\ f(x_{0})=0",
    },
    {
        "id": "F-PROB-007",
        "kind": "前提缺失",
        "why": "全概率公式要求 A_i 两两互斥且并为样本空间，缺前提会被误用",
        "before": r"P(B) = \sum_{i=1}^{n} P(A_{i})\,P(B \mid A_{i})",
        "after": r"P(B) = \sum_{i=1}^{n} P(A_{i})\,P(B \mid A_{i}) \quad (A_i \text{ 两两互斥，且 } \bigcup_i A_i = \Omega)",
    },
    {
        "id": "F-TRIG-011",
        "kind": "内容不全",
        "why": "辅助角公式不给出 φ 的确定方式，φ 就不唯一，用起来会出错",
        "before": r"a\sin x + b\cos x = \sqrt{a^{2}+b^{2}}\,\sin(x+\varphi)",
        "after": r"a\sin x + b\cos x = \sqrt{a^{2}+b^{2}}\,\sin(x+\varphi),\quad \tan\varphi=\dfrac{b}{a}",
    },
    {
        "id": "F-STAT-006",
        "kind": "内容不全",
        "why": "经验回归方程只给了斜率 â 之外的 b̂，没给 â 的求法，学生无法独立算出截距",
        "before": r"\hat{y} = \hat{b}x + \hat{a},\quad \hat{b} = \dfrac{\sum_{i=1}^{n}(x_{i}-\bar{x})(y_{i}-\bar{y})}{\sum_{i=1}^{n}(x_{i}-\bar{x})^{2}}",
        "after": r"\hat{y} = \hat{b}x + \hat{a},\quad \hat{b} = \dfrac{\sum_{i=1}^{n}(x_{i}-\bar{x})(y_{i}-\bar{y})}{\sum_{i=1}^{n}(x_{i}-\bar{x})^{2}},\quad \hat{a} = \bar{y} - \hat{b}\bar{x}",
    },
    {
        "id": "F-SOLID-018",
        "kind": "前提缺失",
        "why": "空间向量基本定理要求三个基向量不共面，否则表示不唯一",
        "before": r"\vec{p} = x\vec{a} + y\vec{b} + z\vec{c}",
        "after": r"\vec{p} = x\vec{a} + y\vec{b} + z\vec{c} \quad (\vec{a},\vec{b},\vec{c} \text{ 不共面})",
    },
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    data = json.load(open(PATH, encoding="utf-8"))
    idx = {x["formula_id"]: x for x in data}

    problems = []
    for f in FIXES:
        if f["id"] not in idx:
            problems.append(f"{f['id']} 不存在")
            continue
        actual = idx[f["id"]]["latex"]
        if actual == f["after"]:
            continue                      # 已经修过，幂等
        if actual != f["before"]:
            problems.append(f"{f['id']} 与 before 不符，实际：{actual}")
    if problems:
        for p in problems:
            print("FAIL", p)
        sys.exit(1)

    changed = 0
    for f in FIXES:
        if idx[f["id"]]["latex"] == f["after"]:
            continue
        idx[f["id"]]["latex"] = f["after"]
        changed += 1
        print(f"[{f['kind']}] {f['id']}")
        print(f"  before: {f['before']}")
        print(f"  after : {f['after']}")
        print(f"  依据  : {f['why']}")

    if args.check:
        print(f"\n--check：{changed} 处待修，未写盘")
        return
    if changed:
        with open(PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(f"\n已修 {changed} 处（重复执行不会改动）")


if __name__ == "__main__":
    main()
