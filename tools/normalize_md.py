# -*- coding: utf-8 -*-
"""人教版教材 Markdown 清洗：修 VLM 的三个确定性问题。

1. 数学环境内的数字被逐位拆开：`1 0 3` → `103`，`\\frac {1}{1 6}` → `\\frac {1}{16}`
   —— 只在 $...$ / $$...$$ 内做，正文里的普通空格不动。
2. 标题层级被拉平：小节 `4.1 …` 与栏目 `思考/练习/探究` 同为 H2，装饰符 `## ● ●`
   —— 按规则重排，装饰行删除。
3. 书名被拆行：`# 选择性必修` + `第二册` → `# 选择性必修第二册`

用法：
    python tools/normalize_md.py <in.md> [-o <out.md>] [--report]
不给 -o 就原地改写，并打印改动计数。
"""
import argparse
import re
import sys

MATH_SPAN = re.compile(r"\$\$.+?\$\$|\$[^$\n]+\$", re.S)
DIGIT_GAP = re.compile(r"(?<=\d) (?=\d)")

# 栏目 / 习题 / 阅读材料：不是章节，降为 H4
SECTION_WORDS = (
    "思考", "探究", "归纳", "练习", "复习巩固", "综合运用", "拓广探索",
    "小结", "复习参考题", "习题", "阅读与思考", "探究与发现",
    "信息技术应用", "文献阅读与数学写作", "数学探究", "数学建模",
    "观察", "问题", "本册导引", "目录", "后记",
)
CH_CN = "一二三四五六七八九十"

DECOR = re.compile(r"^#{1,6}\s*([●○•·?\s]+)$")
HEADER_NOISE = re.compile(r"^#{1,2}\s*(人民教育出版社(\s*课程教材研究所)?|普通高中教科书)\s*$")
CN_ORDINAL = re.compile(r"^##\s*[一二三四五六七八九十]+、")


def fix_digit_gaps(text):
    n = 0

    def repl(m):
        nonlocal n
        s = m.group(0)
        new = DIGIT_GAP.sub("", s)
        if new != s:
            n += 1
        return new

    return MATH_SPAN.sub(repl, text), n


def fix_headings(lines):
    out, stats = [], {"section": 0, "column": 0, "decor": 0, "merged": 0, "noise": 0}
    i, n = 0, len(lines)

    def next_nonempty(j):
        while j < n and not lines[j].strip():
            j += 1
        return j

    while i < n:
        line = lines[i]
        s = line.strip()

        # 页眉噪声：# 人民教育出版社 / 普通高中教科书
        if HEADER_NOISE.match(s):
            stats["noise"] += 1
            i += 1
            continue

        # 书名被拆行：# 选择性必修 → 第二册（中间可能夹空行）
        if re.match(r"^#\s*选择性必修\s*$", s):
            j = next_nonempty(i + 1)
            if j < n and re.match(r"^第[一二三]册$", lines[j].strip()):
                out.append(f"# 选择性必修{lines[j].strip()}")
                stats["merged"] += 1
                i = j + 1
                continue

        # 章号与章名被拆开：## 第四章 / ## 数 列
        if re.match(r"^##\s*第[一二三四五六七八九十]+章\s*$", s):
            j = next_nonempty(i + 1)
            if j < n:
                nxt = lines[j].strip().lstrip("#").strip().replace(" ", "")
                if re.match(r"^[\u4e00-\u9fa5]{2,20}$", nxt):
                    out.append(f"## {s.lstrip('# ').strip()} {nxt}")
                    stats["merged"] += 1
                    i = j + 1
                    continue

        if DECOR.match(s):
            stats["decor"] += 1
            i += 1
            continue

        # 三级节 N.M.K（如 3.1.1 函数的概念）→ H4
        if re.match(r"^#{1,3}\s*\d+\.\d+\.\d+", s):
            out.append("#### " + re.sub(r"^#+\s*", "", s))
            stats["section"] += 1
            i += 1
            continue

        # 节 N.M（如 4.1 数列的概念）→ H3；源层级可能是 # / ## / ###
        if re.match(r"^#{1,3}\s*\d+\.\d+", s):
            out.append("### " + re.sub(r"^#+\s*", "", s))
            stats["section"] += 1
            i += 1
            continue

        # 栏目词 / 一、二、三、 → H4
        if s.startswith("## ") and (any(w in s[3:] for w in SECTION_WORDS) or CN_ORDINAL.match(s)):
            out.append("#### " + s[3:].strip())
            stats["column"] += 1
            i += 1
            continue

        out.append(line)
        i += 1
    return out, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out", default="")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()

    raw = open(args.src, encoding="utf-8").read()
    text, n_digit = fix_digit_gaps(raw)
    lines, hs = fix_headings(text.splitlines())
    text = "\n".join(lines)

    dst = args.out or args.src
    open(dst, "w", encoding="utf-8").write(text)

    print(f"{args.src} → {dst}")
    print(f"  数字空格合并：{n_digit} 处")
    print(f"  小节标题降级：{hs['section']} 个")
    print(f"  栏目降级：    {hs['column']} 个")
    print(f"  装饰行删除：  {hs['decor']} 行")
    print(f"  页眉噪声删除：{hs['noise']} 行")
    print(f"  标题合并：    {hs['merged']} 处")
    if args.report:
        heads = [l for l in text.splitlines() if l.startswith("#")]
        print(f"  处理后标题 {len(heads)} 个（H1 {sum(1 for h in heads if h.startswith('# '))}"
              f" / H2 {sum(1 for h in heads if h.startswith('## '))}"
              f" / H3 {sum(1 for h in heads if h.startswith('### '))}"
              f" / H4 {sum(1 for h in heads if h.startswith('#### '))}）")


if __name__ == "__main__":
    main()
