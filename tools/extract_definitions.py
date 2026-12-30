# -*- coding: utf-8 -*-
"""从教材提取「定义 / 定理 / 性质」句，用于核对知识点覆盖。

教材里的知识点有三类硬标志：
  一般地，……叫做/称为……     定义
  ……定理 / ……性质            定理
  若……则……                    推论
提出来按小节归属，再和 knowledge.json 当前知识点（81 个）对照，看哪些概念教材讲了但我们没录。

输出：data/textbook_definitions.json
"""
import argparse
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TB = os.path.join(ROOT, "data", "textbooks")
BOOKS = ["必修第一册", "必修第二册", "选择性必修第一册", "选择性必修第二册", "选择性必修第三册"]

H3 = re.compile(r"^###\s+(.+)$")
H4 = re.compile(r"^####\s+(.+)$")
PAT = re.compile(r"(一般地[，,].{0,120}?(叫做|称为|叫作)|[^。]{0,40}(叫做|称为|叫作)[^。]{0,40}|[^。]{2,20}(定理|性质)[：:]?|定义[：:])")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "textbook_definitions.json"))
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
            section = ""
            for line in open(os.path.join(d, f), encoding="utf-8"):
                s = line.strip()
                m3 = H3.match(s)
                if m3 and re.match(r"^\d+\.\d+\s", m3.group(1).strip()):
                    section = m3.group(1).strip()
                    continue
                if not s or s.startswith("#") or len(s) < 12:
                    continue
                if s.startswith(("*[图片]*", "|", "![", "<img", "<table", "<td", "<tr")):
                    continue
                for m in PAT.finditer(s):
                    frag = m.group(0).strip()
                    if len(frag) < 10:
                        continue
                    rows.append({"book": book, "chapter": chapter, "section": section,
                                 "text": frag[:160]})

    # 同一节里重复的句子只留一次
    seen, uniq = set(), []
    for r in rows:
        k = (r["section"], r["text"][:40])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    for i, r in enumerate(uniq, 1):
        sec = re.match(r"(\d+\.\d+)", r["section"])
        r["d_id"] = f"TD-{i:03d}"
        r["sec_no"] = sec.group(1) if sec else ""

    json.dump(uniq, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    from collections import Counter
    print(f"定义/定理句 {len(uniq)} 条（原始 {len(rows)}，去重 {len(rows)-len(uniq)}）→ {args.out}")
    print("按册：" + "、".join(f"{k} {v}" for k, v in Counter(r["book"] for r in uniq).items()))
    print(f"覆盖小节 {len(set(r['section'] for r in uniq))} 个")
    kp = json.load(open(os.path.join(ROOT, "data", "knowledge.json"), encoding="utf-8"))
    secs_with_def = {r["sec_no"] for r in uniq if r["sec_no"]}
    kp_secs = set()
    for k in kp:
        m = re.search(r"(\d+\.\d+)", k.get("chapter", ""))
    print(f"\n有定义句的小节：{len(secs_with_def)}　（知识点表里只有章级归属，可比性有限）")
    print("\n样本：")
    for r in uniq[:8]:
        print(f"  [{r['sec_no']:>4}] {r['text'][:80]}")


if __name__ == "__main__":
    main()
