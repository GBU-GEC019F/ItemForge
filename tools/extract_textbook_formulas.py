# -*- coding: utf-8 -*-
"""从教材 Markdown 提取公式，区分「通用公式」与「例题具体式」。

教材给公式编号（`\\tag{①}`）不代表它就是通用公式：
  s = 350t                     ← 例题里的具体关系式，也编号
  \\sqrt{ab} \\leqslant \\frac{a+b}{2}   ← 真正的通用公式，也编号
a3 的 `allowed_formulas` 只能吃后者。所以这里不自动筛选，而是把两者都提出来、
用 `numeric` 字段标出可疑项，让人对着原文判。

输出：data/textbook_formulas.json
"""
import argparse
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TB = os.path.join(ROOT, "data", "textbooks")
BOOKS = ["必修第一册", "必修第二册", "选择性必修第一册", "选择性必修第二册", "选择性必修第三册"]

H2 = re.compile(r"^##\s+(.+)$")
H3 = re.compile(r"^###\s+(.+)$")
H4 = re.compile(r"^####\s+(.+)$")
BLOCK = re.compile(r"\$\$(.+?)\$\$", re.S)


def numeric_density(latex):
    """去掉下标、指数后数阿拉伯数字，多于 2 个的多半是例题具体值。"""
    s = re.sub(r"[_^]\s*\{?[^}]*\}?", "", latex)
    return len(re.findall(r"\d", s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "textbook_formulas.json"))
    args = ap.parse_args()

    rows = []
    for book in BOOKS:
        d = os.path.join(TB, book)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".md") or f.startswith("00-"):
                continue
            chapter = re.sub(r"^\d+-", "", os.path.splitext(f)[0])
            section, block = "", ""
            raw = open(os.path.join(d, f), encoding="utf-8").read()
            for m in BLOCK.finditer(raw):
                # 取公式前面最近的三级标题，作为归属
                head = raw[:m.start()]
                secs = H3.findall(head)
                sec = secs[-1].strip() if secs else ""
                body = m.group(1).strip()
                if "\\tag{" not in body:
                    continue
                tag = re.search(r"\\tag\{([^}]*)\}", body)
                clean = re.sub(r"\\tag\{[^}]*\}", "", body).strip()
                rows.append({
                    "book": book, "chapter": chapter, "section": sec,
                    "tag": tag.group(1) if tag else "",
                    "latex": clean,
                    "numeric": numeric_density(clean),
                    "len": len(clean),
                })

    for i, r in enumerate(rows, 1):
        sec = re.match(r"(\d+\.\d+)", r["section"])
        r["f_id"] = f"TF-{i:03d}"
        r["sec_no"] = sec.group(1) if sec else ""
        r["probably_generic"] = r["numeric"] <= 2

    json.dump(rows, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    from collections import Counter
    gen = sum(1 for r in rows if r["probably_generic"])
    print(f"编号公式 {len(rows)} 条 → {args.out}")
    print(f"  疑似通用（数字≤2）：{gen}　疑似例题具体式：{len(rows)-gen}")
    print("  按册：" + "、".join(f"{k} {v}" for k, v in Counter(r["book"] for r in rows).items()))
    print("\n通用公式样本：")
    for r in [x for x in rows if x["probably_generic"]][:8]:
        print(f"  [{r['sec_no']:>4}] {r['latex'][:70]}")
    print("\n被判为具体式的样本：")
    for r in [x for x in rows if not x["probably_generic"]][:6]:
        print(f"  [{r['sec_no']:>4}] {r['latex'][:70]}")


if __name__ == "__main__":
    main()
