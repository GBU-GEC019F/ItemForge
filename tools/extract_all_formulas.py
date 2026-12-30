# -*- coding: utf-8 -*-
"""提取教材里的**全部真正公式**，并给每条打上下文标签。

和 `extract_textbook_formulas.py` 的区别：
  那个只提带 \\tag{} 的编号公式（127 条，且含例题具体式）。
  这个扫全部 `$...$` 与 `$$...$$`，过滤掉纯符号（$x$、$A$），保留含关系/运算的式子，
  并标清它出现在哪儿——这是用户要的重点：课后题、扩展栏目单独可筛。

上下文标签 context：
  正文        普通定义/定理/讲解
  例题        `例1` 段落内
  课内练习    #### 练习
  基础        #### 复习巩固（习题 N.M 内）
  中档        #### 综合运用
  拔高        #### 拓广探索
  扩展栏目    #### 阅读与思考 / 探究与发现 / 信息技术应用 / 文献阅读… / 数学建模…
  扩展阅读    ## 函数概念的发展历程 / 牛顿法 / 杨辉三角…（H2 级阅读材料）
  章首导引    章开头、目录页

另外三个布尔标记便于直接筛：
  in_exercise   属于课后题（练习/基础/中档/拔高）
  in_extension  属于扩展栏目或扩展阅读
  is_example    属于例题

输出：data/textbook_all_formulas.json（含教材正文，不入库）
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
EXAMPLE = re.compile(r"^例\s*\d+")
SECNO = re.compile(r"^(\d+\.\d+)")

LEVELS = {"复习巩固": "基础", "综合运用": "中档", "拓广探索": "拔高"}
CONTAINERS = ("习题", "复习参考题")
EXT_H4 = ("阅读与思考", "探究与发现", "信息技术应用", "文献阅读", "数学建模", "数学探究",
          "探究的内容", "数学活动", "数学文化", "数学史", "阅读与探究")
# 不能用 ("探究",) 这种短词做子串匹配：正文里到处是 `#### 探究` 小栏目，
# 会把它们全算成扩展材料。必须整名匹配或长词前缀。
EXT_H2 = ("发展历程", "发明", "创立", "方法", "应用", "性质", "欧几里得", "牛顿法",
          "贝叶斯", "数学家", "杨辉三角", "微积分", "导引", "小结", "词汇索引", "后记")

# 行内式至少要有一个关系符或运算命令，才算"公式"，$x$ 这种纯符号不算
FORMULA_SIGN = re.compile(r"[=<>]|\\(?:frac|dfrac|sum|int|sin|cos|tan|log|ln|lim|vec|sqrt|subseteq|cap|cup|in)\b")


def parse_file(path, book, abbr):
    raw = open(path, encoding="utf-8").read()
    chapter = re.sub(r"^\d+-", "", os.path.splitext(os.path.basename(path))[0])
    rows = []
    section = block = context = ""
    in_example = False
    chunk_start = 0

    # 把全文按"结构行"分块，块内统一继承同一个上下文
    lines = raw.splitlines(keepends=True)
    chunks = []          # (context_start_line, text, section, block)
    cur_lines, cur_ctx = [], "章首导引"
    cur_sec, cur_blk = "", ""
    start_line = 1

    for i, line in enumerate(lines, 1):
        s = line.strip()
        m2, m3, m4 = H2.match(s), H3.match(s), H4.match(s)
        if m2 or m3 or m4 or EXAMPLE.match(s):
            if cur_lines:
                chunks.append(("".join(cur_lines), cur_ctx, cur_sec, cur_blk, start_line))
                cur_lines = []
            start_line = i
            if m2:
                name = m2.group(1).strip()
                ext = any(w in name for w in EXT_H2) or any(w in name for w in EXT_H4)
                cur_ctx = "扩展阅读" if ext else "正文"
                cur_sec, cur_blk = section, ""
            elif m3:
                name = m3.group(1).strip()
                if SECNO.match(name):
                    section = name
                    cur_sec, cur_blk, cur_ctx = name, "", "正文"
                else:
                    cur_sec, cur_blk, cur_ctx = section, name, "正文"
            elif m4:
                name = m4.group(1).strip()
                if re.match(r"^\d+\.\d+\.\d+", name):
                    # 三级节（如 1.4.2 充要条件）被 MinerU 标成了 H4 —— 它不是题块，
                    # 必须重置块，否则上一块「练习」会一直延续到后面的正文里
                    section, cur_sec, cur_blk, cur_ctx = name, name, "", "正文"
                elif name.startswith(CONTAINERS):
                    cur_blk, cur_ctx = name, "正文"
                elif name in LEVELS:
                    cur_blk, cur_ctx = cur_blk, LEVELS[name]
                elif name in ("练习",):
                    cur_blk, cur_ctx = name, "课内练习"
                elif any(w in name for w in EXT_H4):
                    cur_blk, cur_ctx = name, "扩展栏目"
                else:
                    # 思考 / 归纳 / 观察等正文小栏目：块名必须清空，
                    # 否则上一块「练习」会一直挂到后面的性质/定理正文上
                    cur_blk, cur_ctx = "", "正文"
            else:
                cur_ctx, in_example = "例题", True
        cur_lines.append(line)
    if cur_lines:
        chunks.append(("".join(cur_lines), cur_ctx, cur_sec, cur_blk, start_line))

    n = 0
    for text, ctx, sec, blk, lineno in chunks:
        # 块公式
        for m in re.finditer(r"\$\$(.+?)\$\$", text, re.S):
            latex = re.sub(r"\\tag\{[^}]*\}", "", m.group(1)).strip()
            if not latex or not FORMULA_SIGN.search(latex):
                continue
            n += 1
            secno = SECNO.search(sec)
            rows.append({
                "f_id": f"TA-{abbr}-{n:04d}", "book": book, "chapter": chapter,
                "section": sec, "sec_no": secno.group(1) if secno else "",
                "block": blk, "context": ctx, "kind": "block",
                "latex": latex, "line": lineno + text[:m.start()].count("\n"),
                "in_exercise": ctx in ("课内练习", "基础", "中档", "拔高"),
                "in_extension": ctx in ("扩展栏目", "扩展阅读"),
                "is_example": ctx == "例题",
            })
        # 行内公式（去掉块公式部分）
        rest = re.sub(r"\$\$.+?\$\$", "", text, flags=re.S)
        for m in re.finditer(r"(?<!\$)\$([^$\n]+)\$", rest):
            latex = m.group(1).strip()
            if len(latex) < 3 or not FORMULA_SIGN.search(latex):
                continue
            n += 1
            secno = SECNO.search(sec)
            rows.append({
                "f_id": f"TA-{abbr}-{n:04d}", "book": book, "chapter": chapter,
                "section": sec, "sec_no": secno.group(1) if secno else "",
                "block": blk, "context": ctx, "kind": "inline",
                "latex": latex, "line": lineno + text[:m.start()].count("\n"),
                "in_exercise": ctx in ("课内练习", "基础", "中档", "拔高"),
                "in_extension": ctx in ("扩展栏目", "扩展阅读"),
                "is_example": ctx == "例题",
            })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "textbook_all_formulas.json"))
    args = ap.parse_args()

    rows = []
    for book, abbr in BOOKS.items():
        d = os.path.join(TB, book)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith(".md") and not f.startswith("00-"):
                rows.extend(parse_file(os.path.join(d, f), book, abbr))

    # 自检：这几种组合出现就说明上下文传播出错了
    leaked = [r for r in rows if r["context"] == "正文" and r["block"] == "练习"]
    if leaked:
        sys.exit(f"自检失败：{len(leaked)} 条正文公式仍挂着「练习」块名，"
                 f"检查 H4 分支是否清空了块（首例 line={leaked[0]['line']}）")
    for r in rows:
        if not set((r["in_exercise"], r["in_extension"], r["is_example"])) <= {True, False}:
            sys.exit(f"自检失败：布尔标记异常 {r['f_id']}")
    if not any(r["in_extension"] for r in rows):
        sys.exit("自检失败：扩展部分 0 条，检查 EXT_H2 / EXT_H4 词表")

    json.dump(rows, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("自检通过：正文无残留练习块，扩展部分非空")

    from collections import Counter
    print(f"全部公式 {len(rows)} 条 → {args.out}")
    print("按上下文：" + "、".join(f"{k} {v}" for k, v in Counter(r["context"] for r in rows).most_common()))
    print("按册：" + "、".join(f"{k} {v}" for k, v in Counter(r["book"] for r in rows).items()))
    print(f"课后题内 {sum(1 for r in rows if r['in_exercise'])} 条；"
          f"扩展栏目 {sum(1 for r in rows if r['in_extension'])} 条；"
          f"例题 {sum(1 for r in rows if r['is_example'])} 条")
    print("\n扩展部分样本：")
    for r in [x for x in rows if x["in_extension"]][:8]:
        print(f"  [{r['context']}] {r['block'][:14]:<14} {r['latex'][:66]}")
    print("\n课后题内样本：")
    for r in [x for x in rows if x["in_exercise"]][:8]:
        print(f"  [{r['context']}] {r['sec_no']:>4} {r['latex'][:66]}")


if __name__ == "__main__":
    main()
