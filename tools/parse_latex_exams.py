# -*- coding: utf-8 -*-
"""解析 Gaokao-Math-Problems-Compilation 的 LaTeX 源码 → 结构化 JSON。

它比 MinerU 转 PDF 强在**题目边界是显式的**：
    \\section{单选题}
    \\begin{problem} ... \\end{problem}
    \\begin{answer} ... \\end{answer}
    \\begin{solution} ... \\end{solution}
所以不需要猜题号、猜选项、猜答案在哪。

用法：
    python tools/parse_latex_exams.py --file content/2026/national_paper_1.tex
    python tools/parse_latex_exams.py --all --root <Gaokao-Math-Problems-Compilation>/content --out data/exams_parsed

默认从环境变量 GAOKAO_LATEX_ROOT 读取 LaTeX 源目录；未设置时使用
仓库下的 external/Gaokao-Math-Problems-Compilation/content（不随仓库分发）。
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROOT = os.environ.get("GAOKAO_LATEX_ROOT", os.path.join(ROOT, "external", "Gaokao-Math-Problems-Compilation", "content"))

PROBLEM = re.compile(r"\\begin\{problem\}(.*?)\\end\{problem\}", re.S)
ANSWER = re.compile(r"\\begin\{answer\}(.*?)\\end\{answer\}", re.S)
SOLUTION = re.compile(r"\\begin\{solution\}(.*?)\\end\{solution\}", re.S)
SECTION = re.compile(r"\\section\{([^}]*)\}")
CHAPTER = re.compile(r"\\chapter\{([^}]*)\}")


def split_choices(body):
    """从 problem 正文里拆出 \\choices 的若干个平衡花括号组。"""
    i = body.find("\\choices")
    if i < 0:
        return body.strip(), []
    stem = body[:i].strip()
    rest = body[i + len("\\choices"):]
    opts, j = [], 0
    while j < len(rest):
        if rest[j] == "{":
            depth, k = 1, j + 1
            while k < len(rest) and depth:
                if rest[k] == "{":
                    depth += 1
                elif rest[k] == "}":
                    depth -= 1
                k += 1
            opts.append(rest[j + 1:k - 1].strip())
            j = k
        elif rest[j] in " \t\r\n":
            j += 1
        else:
            break
    return stem, opts


def source_label(path, root):
    p = os.path.abspath(path)
    r = os.path.abspath(root)
    try:
        if os.path.commonpath([p, r]) == r:
            return "content/" + os.path.relpath(p, r).replace(os.sep, "/")
    except ValueError:
        pass
    return os.path.basename(path)


def parse(path):
    raw = open(path, encoding="utf-8").read()
    chap = CHAPTER.search(raw)
    title = chap.group(1).strip() if chap else os.path.basename(path)

    # 按 \\section 切块，记录每题属于哪一类
    bounds = [(m.start(), m.group(1).strip()) for m in SECTION.finditer(raw)]
    probs = [(m.start(), m.end(), m.group(1)) for m in PROBLEM.finditer(raw)]

    def qtype_of(pos):
        cur = "未分类"
        for b, name in bounds:
            if b < pos:
                cur = name
            else:
                break
        return cur

    ans = {m.start(): m.group(1).strip() for m in ANSWER.finditer(raw)}
    sol = {m.start(): m.group(1).strip() for m in SOLUTION.finditer(raw)}

    items = []
    for n, (s, e, body) in enumerate(probs, 1):
        # 答案/解析紧跟在本 problem 之后、下一个 problem 之前
        nxt = probs[n][0] if n < len(probs) else len(raw)
        a = next((v for k, v in ans.items() if s < k < nxt), "")
        q = next((v for k, v in sol.items() if s < k < nxt), "")
        stem, opts = split_choices(body)
        items.append({
            "qno": n,
            "qtype": qtype_of(s),
            "stem": stem,
            "choices": opts,
            "answer": a,
            "solution": q,
        })
    return {"title": title, "source": path, "count": len(items), "items": items}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "exams_parsed"))
    args = ap.parse_args()

    if args.file:
        r = parse(args.file)
        r["source"] = source_label(args.file, args.root) if os.path.isdir(args.root) else os.path.basename(args.file)
        print(json.dumps(r, ensure_ascii=False, indent=2)[:3000])
        print(f"\n... 共 {r['count']} 题")
        return

    if not args.all:
        sys.exit("用法：--file <tex> 或 --all")
    if not os.path.isdir(args.root):
        sys.exit(f"找不到 LaTeX 源目录：{args.root}；请用 --root 或环境变量 GAOKAO_LATEX_ROOT 指定 content 目录")

    os.makedirs(args.out, exist_ok=True)
    total, files = 0, 0
    for root, _, fs in os.walk(args.root):
        for f in fs:
            if not f.endswith(".tex"):
                continue
            p = os.path.join(root, f)
            try:
                r = parse(p)
            except Exception as ex:
                print(f"跳过 {p}：{type(ex).__name__}")
                continue
            r["source"] = source_label(p, args.root)
            year = os.path.basename(os.path.dirname(p))
            name = f"{year}-{os.path.splitext(f)[0]}.json"
            json.dump(r, open(os.path.join(args.out, name), "w", encoding="utf-8"),
                      ensure_ascii=False, indent=1)
            total += r["count"]
            files += 1
    print(f"解析 {files} 个 tex，共 {total} 题 → {args.out}")


if __name__ == "__main__":
    main()
