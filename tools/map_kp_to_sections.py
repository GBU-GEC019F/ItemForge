# -*- coding: utf-8 -*-
"""把 knowledge.json 的知识点（当前 81 个）对到教材的具体小节（### N.M），产出校准报告。

为什么不用公式字符串匹配：教材里大量定义是文字叙述（"A 中任意一个元素都是 B 的元素"），
LaTeX 骨架永远对不上，实测在当时 127 条公式里只有 14 条命中，那个数字证明不了任何事。
知识点名称与小节标题才是同一层级的东西——两者都是"这一节讲什么"。

匹配用字符二元组（bigram）相似度，取本章内得分最高的小节；分数过低的不硬凑，列为待人工确认。
输出 data/KP_SECTIONS.md，人工确认后再回填 knowledge.json 的 chapter。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TB = os.path.join(ROOT, "data", "textbooks")
SEC_RE = re.compile(r"^###\s*(\d+\.\d+)\s*(.+?)\s*$", re.M)

# 相似度判不出来的，按教材原文人工定（改了这里要写清依据）
MANUAL = {
    "K-PROB-001": ("10.1", "随机事件与概率（古典概型在 10.1.3）"),
    "K-ANAL-006": ("3.3", "教材无独立节，内容散在 3.3.2 与复习参考题"),
}


def bigrams(s):
    s = re.sub(r"[\s·—\-（）()、，,。.0-9]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def sim(a, b):
    A, B = bigrams(a), bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def sections_of(book, chap_cn):
    d = os.path.join(TB, book)
    if not os.path.isdir(d):
        return None
    for f in os.listdir(d):
        if f.endswith(".md") and chap_cn in f:
            raw = open(os.path.join(d, f), encoding="utf-8").read()
            return [(m.group(1), m.group(2)) for m in SEC_RE.finditer(raw)]
    return None


def main():
    kps = json.load(open(os.path.join(ROOT, "data", "knowledge.json"), encoding="utf-8"))
    rows, weak = [], []

    for k in kps:
        book, _, rest = k["chapter"].partition(" · ")
        m = re.search(r"第[一二三四五六七八九十]+章", rest)
        secs = sections_of(book, m.group(0)) if m else None
        if not secs:
            weak.append((k["kp_id"], k["name"], k["chapter"], "找不到章节文件", ""))
            continue
        best = max(secs, key=lambda s: sim(k["name"], s[1]))
        score = sim(k["name"], best[1])
        if k["kp_id"] in MANUAL:
            code, name = MANUAL[k["kp_id"]]
            rows.append((k["kp_id"], k["name"], book, code, name, 1.0))
            continue
        rows.append((k["kp_id"], k["name"], book, best[0], best[1], score))
        if score < 0.34:
            weak.append((k["kp_id"], k["name"], k["chapter"], f"{best[0]} {best[1]}", f"{score:.2f}"))

    rows.sort(key=lambda r: (r[2], r[3]))
    out = ["# 知识点 → 教材小节 校准报告", "",
           "> 由 `tools/map_kp_to_sections.py` 生成。匹配分低于 0.34 的列为待人工确认，" ,
           "> **不要直接采信低分项**——教材节名常与知识点名用词不同（如「函数的零点与二分法」对「4.5 函数的应用」）。", "",
           "| kp_id | 知识点 | 册次 | 节 | 节名 | 分 |", "|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]:.2f} |")

    out += ["", f"## 待人工确认（{len(weak)} 项）", "",
            "| kp_id | 知识点 | 现 chapter | 最相近小节 | 分 |", "|---|---|---|---|---|"]
    for w in weak:
        out.append(f"| {w[0]} | {w[1]} | {w[2]} | {w[3]} | {w[4]} |")

    p = os.path.join(ROOT, "data", "KP_SECTIONS.md")
    open(p, "w", encoding="utf-8").write("\n".join(out) + "\n")

    good = len(rows) - len(weak)
    print(f"已匹配 {len(rows)} 个知识点，其中 {good} 个高置信（≥0.34），{len(weak)} 个待确认")
    print(f"报告：{p}")
    print("\n待确认明细：")
    for w in weak:
        print(f"  {w[0]:<12} {w[1]:<22} → {w[3]}  ({w[4]})")


if __name__ == "__main__":
    main()
