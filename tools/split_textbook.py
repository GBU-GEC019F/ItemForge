# -*- coding: utf-8 -*-
"""人教A版教材：清洗后的整本 md → 按章切分，生成可入库的条目。

为什么不用 `## 第X章` 切：人教版的章首页是大号艺术字，MinerU 在部分册上没识别成标题
（实测必修一缺第二、四章，选必三缺第七章），而目录页的 `## 第一章…` 反而会被误当正文标题。
所以改成：**用小节号 `### N.M` 定位章边界，章名走固定表**。
识别结果只用来决定"章引言从哪开始"，不决定"这一章叫什么"。

输出：<out>/<书名>/NN-第X章 章名.md，每篇带合规 frontmatter。
教材 md、assets 与 PDF 均入库；重跑会覆盖现行 md，先备份再运行。
"""
import argparse
import os
import re
from collections import Counter
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BOOKS = {
    "math_bx1": ("必修第一册", "【人教版】高中必修 第一册数学电子课本.pdf"),
    "math_bx2": ("必修第二册", "【人教版】高中必修 第二册数学电子课本.pdf"),
    "math_xb1": ("选择性必修第一册", "【人教版】高中选择性必修 第一册数学电子课本.pdf"),
    "math_xb2": ("选择性必修第二册", "【人教版】高中选择性必修 第二册数学电子课本.pdf"),
    "math_xb3": ("选择性必修第三册", "【人教版】高中选择性必修 第三册数学电子课本.pdf"),
}

CHAP_NAMES = {
    "必修第一册": {
        1: "第一章 集合与常用逻辑用语", 2: "第二章 一元二次函数、方程和不等式",
        3: "第三章 函数的概念与性质", 4: "第四章 指数函数与对数函数", 5: "第五章 三角函数",
    },
    "必修第二册": {
        6: "第六章 平面向量及其应用", 7: "第七章 复数", 8: "第八章 立体几何初步",
        9: "第九章 统计", 10: "第十章 概率",
    },
    "选择性必修第一册": {
        1: "第一章 空间向量与立体几何", 2: "第二章 直线和圆的方程", 3: "第三章 圆锥曲线的方程",
    },
    "选择性必修第二册": {
        4: "第四章 数列", 5: "第五章 一元函数的导数及其应用",
    },
    "选择性必修第三册": {
        6: "第六章 计数原理", 7: "第七章 随机变量及其分布", 8: "第八章 成对数据的统计分析",
    },
}

CN = "一二三四五六七八九十"
SEC_RE = re.compile(r"^###\s*(\d+)\.(\d+)", re.M)
MAX_BYTES = 300 * 1024


def cn_num(n):
    return "十" if n == 10 else CN[n - 1]


def split_oversize(body, title):
    """一章超过 300 KB：按 H3 再切。"""
    marks = [m.start() for m in re.finditer(r"^###\s+", body, re.M)]
    if len(marks) < 2:
        return [(title, body)]
    cuts = [0] + marks[1:] + [len(body)]
    parts, buf = [], ""
    for i in range(len(cuts) - 1):
        seg = body[cuts[i]:cuts[i + 1]]
        if buf and len((buf + seg).encode()) > MAX_BYTES:
            parts.append(buf)
            buf = seg
        else:
            buf += seg
    if buf:
        parts.append(buf)
    if len(parts) == 1:
        return [(title, body)]
    return [(f"{title}（第{i+1}部分）", p) for i, p in enumerate(parts)]


def emit(book_title, chap_title, body, src, outdir, seq, today):
    fm = "\n".join([
        "---",
        f"id: tb-{book_title}-{seq:02d}",
        f"title: {book_title} · {chap_title}",
        "type: 素材",
        f"tags: [教材, 人教A版, {book_title}, 高中数学]",
        "status: 已入库",
        f"created: {today}",
        f"updated: {today}",
        f'source: "{src}"',
        "---",
        "",
        f"# {book_title} · {chap_title}",
        "",
    ])
    path = os.path.join(outdir, f"{seq:02d}-{chap_title.replace('/', '／')}.md")
    open(path, "w", encoding="utf-8").write(fm + body.strip() + "\n")
    return path, len(fm.encode()) + len(body.encode())


def chapter_spans(raw, names):
    """返回 [(章号, 起点, 终点)]。起点优先用正文里的 `## 第X章`，落在小节前 3000 字符内才算数。"""
    secs = [(m.start(), int(m.group(1))) for m in SEC_RE.finditer(raw)]
    if not secs:
        return []
    starts = {}
    for pos, no in secs:
        starts.setdefault(no, pos)

    spans = []
    for no, first_sec in starts.items():
        if no not in names:
            continue
        pat = re.compile(r"^##\s*第%s章" % cn_num(no), re.M)
        cands = [m.start() for m in pat.finditer(raw)]
        start = first_sec
        for c in cands:
            if 0 <= first_sec - c <= 3000:
                start = c
        spans.append((no, start))
    spans.sort(key=lambda x: x[1])
    return [(no, s, (spans[i + 1][1] if i + 1 < len(spans) else len(raw)))
            for i, (no, s) in enumerate(spans)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(ROOT, "data", "textbooks", "_md_clean"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "textbooks"))
    args = ap.parse_args()

    today = date.today().isoformat()
    rows = []

    for stem, (book_title, pdf_name) in BOOKS.items():
        pdf_src = f"../pdf/{pdf_name}"
        path = os.path.join(args.src, stem + ".md")
        if not os.path.exists(path):
            print(f"缺少 {path}，跳过")
            continue
        raw = open(path, encoding="utf-8").read()
        names = CHAP_NAMES[book_title]
        outdir = os.path.join(args.out, book_title)
        os.makedirs(outdir, exist_ok=True)
        for old in os.listdir(outdir):
            if old.endswith(".md"):
                os.remove(os.path.join(outdir, old))

        spans = chapter_spans(raw, names)
        seq = 0
        head_end = spans[0][1] if spans else len(raw)
        p, n = emit(book_title, "目录与本册导引", raw[:head_end], pdf_src, outdir, seq, today)
        rows.append((book_title, p, n))
        seq += 1

        got = []
        for no, s, e in spans:
            got.append(no)
            title = names[no]
            for t, seg in split_oversize(raw[s:e], title):
                p, n = emit(book_title, t, seg, pdf_src, outdir, seq, today)
                rows.append((book_title, p, n))
                seq += 1

        missing = sorted(set(names) - set(got))
        flag = f"  缺章 {missing}" if missing else ""
        print(f"{book_title}: {seq} 条（章 {sorted(got)}）{flag} → {outdir}")

    idx = ["# 教材数据底索引（人教A版 2019）", "",
           "> 教材转换版 md、`assets/` 与 `pdf/` 原件均已入库；旧备份和中间目录不入库。",
           "> 本表只登记册次、章节条数、转换参数与产物位置，供 A 填规格、A5 判超纲时定位。", "",
           "## 转换参数", "",
           "| 项 | 值 |", "|---|---|",
           "| 解析器 | MinerU 4.0.12（VLM 走 llama.cpp） |",
           "| 档位 | standard |",
           "| 图片 | `data/textbooks/assets/`（896 张，全部被正文引用；0 占位、0 坏链） |",
           "| 后处理 | `tools/normalize_md.py`（数字拆散、标题层级、页眉）+ 2026-12-24 核验修补 |",
           "| 核验修补 | 2026-12-25：KaTeX 20,849 段 0 错误、结构体检 23 文件 0 问题、图片 896 张 0 坏链；详见 `_reports/核对报告.md` |",
           "| 切分 | `tools/split_textbook.py`（按小节号定位，章名走固定表） |",
           "| 节选素材 | `tools/build_kp_excerpts.py` → `data/kp_excerpts.json`（v2） |", "",
           "## 条目", "", "| 册次 | 文件 | 字节 |", "|---|---|---|"]
    for b, p, n in rows:
        idx.append(f"| {b} | `{os.path.basename(p)}` | {n} |")
    open(os.path.join(args.out, "INDEX.md"), "w", encoding="utf-8").write("\n".join(idx) + "\n")

    c = Counter(b for b, _, _ in rows)
    print(f"\n总计 {len(rows)} 条：" + "、".join(f"{b} {c[b]}" for b in c))
    print(f"索引：{os.path.join(args.out, 'INDEX.md')}")


if __name__ == "__main__":
    main()
