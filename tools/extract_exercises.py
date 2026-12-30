# -*- coding: utf-8 -*-
"""从清洗后的教材 Markdown 里提取课后题，按块归类。

教材课后题分两类，难度档不同：
  #### 练习            —— 节内练习（刚学完这一节）
  #### 习题N.M         —— 章末习题，下面再分三档：
      #### 复习巩固    基础
      #### 综合运用    中档
      #### 拓广探索    拔高
这三档对 a3 定"难度参照"很有用：同一个知识点，教材自己给了三道不同难度的样板。

两个坑（都踩过）：
  1. 章名**不能从 md 里的 `## 第X章` 取**——清洗后有整章的 H2 丢失（必修一第二、四章）。
     文件名 `NN-第X章 ….md` 是切章时自己生成的，才是权威。
  2. 同一节里有多个「练习」区块（3.1 有四组），题号都从 1 开始，
     所以 ID 必须带区块序号，否则 206 组撞车。

输出：data/textbook_exercises.json
"""
import argparse
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TB = os.path.join(ROOT, "data", "textbooks")

BOOKS = {
    "必修第一册": "bx1", "必修第二册": "bx2",
    "选择性必修第一册": "xb1", "选择性必修第二册": "xb2", "选择性必修第三册": "xb3",
}
H2 = re.compile(r"^##\s+(.+)$")
H3 = re.compile(r"^###\s+(.+)$")
H4 = re.compile(r"^####\s+(.+)$")
QNO = re.compile(r"^(\d{1,2})[.．]\s*(.*)$")
IMAGE_MARK = re.compile(r"!\[[^\]]*\]\([^)]+\)|<img\b[^>]*>|\*\[图片\]\*")
SECNO = re.compile(r"(\d+\.\d+)")

LEVELS = {"复习巩固": "基础", "综合运用": "中档", "拓广探索": "拔高"}
CONTAINERS = ("习题", "复习参考题")
PRACTICE = ("练习",)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "textbook_exercises.json"))
    args = ap.parse_args()

    rows = []
    for book, abbr in BOOKS.items():
        d = os.path.join(TB, book)
        if not os.path.isdir(d):
            print(f"缺 {d}")
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".md") or f.startswith("00-"):
                continue
            # 章名以文件名为准：01-第一章 集合与常用逻辑用语.md
            chapter = os.path.splitext(f)[0]
            chapter = re.sub(r"^\d+-", "", chapter)

            section = ""
            block = ""           # 习题3.2 / 练习
            level = ""           # 基础 / 中档 / 拔高 / 课内练习
            block_idx = 0        # 本节内第几个题块
            cur = None
            block_key_prev = None

            for line in open(os.path.join(d, f), encoding="utf-8"):
                s = line.rstrip("\n")
                m2, m3, m4 = H2.match(s), H3.match(s), H4.match(s)

                # H2 一律忽略：章名已从文件名取，正文里的 `## 列举法` `## 描述法` 是噪声，
                # 一旦拿来清空 section，整节的题都会掉到 "x" 里（实测 758 题掉过）。
                if m2:
                    continue
                if m3:
                    name = m3.group(1).strip()
                    if re.match(r"^\d+\.\d+\s", name):      # 只认 1.1 / 4.2 这种真节号
                        section, block, level, cur = name, "", "", None
                        block_idx = 0
                    continue
                if m4:
                    name = m4.group(1).strip()
                    if name.startswith(CONTAINERS) or name in LEVELS or name in PRACTICE:
                        key = f"{block}|{name}"
                        if name.startswith(CONTAINERS):
                            block, level = name, ""
                            key = None
                        elif name in LEVELS:
                            level = LEVELS[name]
                        else:
                            block, level = name, "课内练习"
                        if key is not None:
                            block_idx += 1
                        cur = None
                        block_key_prev = key
                    else:
                        # 思考 / 探究 / 归纳 / 3.1.1 ……
                        # 这类标题出现，说明上一个题块已经结束。若只忽略而不清 block，
                        # 栏目里的引导问题（"你认为可以按照怎样的路径研究？"）会被算成习题。
                        block, level, cur = "", "", None
                    continue

                if not block and not level:
                    continue

                # 例题是正文，不是课后题。练习题后面常紧跟"例 5"，不截断会整段吞进来。
                if cur is not None and re.match(r"^(例|例题)\s*\d", s.strip()):
                    cur = None
                    continue

                m = QNO.match(s)
                if m:
                    cur = {
                        "ex_id": "", "book": book, "chapter": chapter, "section": section,
                        "block": block, "level": level, "block_idx": block_idx,
                        "qno": int(m.group(1)), "stem": m.group(2).strip(),
                        "has_figure": False, "latex": 0,
                    }
                    if IMAGE_MARK.search(m.group(2)):
                        cur["has_figure"] = True
                    rows.append(cur)
                elif cur is not None and s.strip():
                    cur["stem"] += "\n" + s.strip()
                    if IMAGE_MARK.search(s):
                        cur["has_figure"] = True
                    cur["latex"] += len(re.findall(r"\$[^$]+\$", s))

    # 先落 ID，才能按 ID 去重
    for r in rows:
        sec = SECNO.search(r["section"])
        tag = sec.group(1) if sec else "x"
        r["ex_id"] = f"{BOOKS[r['book']]}-{tag}-{r['block_idx']}-{r['qno']:02d}"

    # 同 ID 合并：OCR 偶尔把长题拆成两段并重复题号（实测 3 组/1693），取题干完整的那条
    best = {}
    for r in rows:
        k = r["ex_id"]
        if k not in best:
            best[k] = r
        else:
            keep, _ = (r, best[k]) if len(r["stem"]) > len(best[k]["stem"]) else (best[k], r)
            keep["merged"] = keep.get("merged", 1) + 1
            best[k] = keep
    rows = list(best.values())

    json.dump(rows, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    from collections import Counter
    ids = Counter(r["ex_id"] for r in rows)
    dup = sum(1 for v in ids.values() if v > 1)
    print(f"共 {len(rows)} 题 → {args.out}")
    print("按册：" + "、".join(f"{k} {v}" for k, v in Counter(r["book"] for r in rows).items()))
    print("按难度档：" + "、".join(f"{k} {v}" for k, v in Counter(r["level"] or "未标" for r in rows).most_common()))
    print(f"ID 重复 {dup} 组；缺章 {sum(1 for r in rows if not r['chapter'])}；缺节 {sum(1 for r in rows if not r['section'])}")
    print(f"含图 {sum(1 for r in rows if r['has_figure'])} 题；题干<8字 {sum(1 for r in rows if len(r['stem']) < 8)} 题")


if __name__ == "__main__":
    main()
