# -*- coding: utf-8 -*-
"""Markdown 产物体检：公式密度、base64 残留、乱码率、标题结构、页眉噪声。

用法：
    python tools/check_md.py data/textbooks/_md
    python tools/check_md.py <dir> --math        # 数学类，公式少直接判 FAIL

不合格的产出不要进库——半成品混进去，后面所有检索与出题都会被污染。
"""
import argparse
import os
import re
import sys
import unicodedata
from collections import Counter

INLINE_MATH = re.compile(r"(?<!\$)\$(?!\$)[^$\n]{1,200}\$(?!\$)")
BLOCK_MATH = re.compile(r"\$\$(.+?)\$\$", re.S)
LATEX_CMD = re.compile(r"\\(frac|dfrac|sqrt|sum|int|lim|cdot|times|alpha|beta|theta|pi|le|ge|ne|Rightarrow)")
BASE64 = re.compile(r"data:image/[a-zA-Z]+;base64,")
HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.M)


def scan(path):
    raw = open(path, "r", encoding="utf-8", errors="replace").read()
    n_chars = len(raw)
    lines = raw.splitlines()

    # 页眉页脚：反复出现的短行（页码、"第 x 页"、书名）
    short = [l.strip() for l in lines if 0 < len(l.strip()) <= 30]
    repeated = {t: c for t, c in Counter(short).items() if c >= 5}

    return {
        "file": os.path.basename(path),
        "kb": round(os.path.getsize(path) / 1024),
        "chars": n_chars,
        "lines": len(lines),
        "h1": len([m for m in HEADING.finditer(raw) if len(m.group(1)) == 1]),
        "h2": len([m for m in HEADING.finditer(raw) if len(m.group(1)) == 2]),
        "block": len(BLOCK_MATH.findall(raw)),
        "inline": len(INLINE_MATH.findall(raw)),
        "latex": len(LATEX_CMD.findall(raw)),
        "base64": len(BASE64.findall(raw)),
        "bad": raw.count("\ufffd"),
        "repeated": len(repeated),
        "top_repeat": max(repeated.values()) if repeated else 0,
    }


def judge(r, math_book):
    fails, warns = [], []
    if r["base64"]:
        fails.append(f"base64 残留 {r['base64']} 处")
    if r["kb"] < 30:
        fails.append(f"体积仅 {r['kb']} KB，疑似半成品")
    if math_book and r["block"] + r["inline"] == 0:
        fails.append("零公式，数学书不可能")
    if r["chars"]:
        rate = r["bad"] / r["chars"]
        if rate > 0.001:
            fails.append(f"乱码率 {rate:.2%}")
        elif rate > 0.0002:
            warns.append(f"乱码率 {rate:.2%}")
    if r["h2"] < 5:
        warns.append(f"二级标题仅 {r['h2']} 个，章节结构可能没出来")
    if r["top_repeat"] >= 8:
        warns.append(f"有一行重复 {r['top_repeat']} 次，可能是页眉页脚")
    if math_book and r["block"] + r["inline"] < 50:
        warns.append(f"公式仅 {r['block'] + r['inline']} 处，密度偏低")
    return ("FAIL" if fails else "WARN" if warns else "PASS"), fails + warns


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--math", action="store_true", help="按数学教材的标准判（要求有公式）")
    args = ap.parse_args()

    if not os.path.isdir(args.dir):
        sys.exit(f"目录不存在：{args.dir}")

    files = sorted(f for f in os.listdir(args.dir) if f.lower().endswith(".md") and not f.startswith("_"))
    if not files:
        print(f"{args.dir} 下还没有 md")
        return

    print(f"{'file':<22}{'KB':>7}{'字符':>9}{'H2':>4}{'块公式':>7}{'行内':>6}{'LaTeX':>6}{'base64':>7}{'乱码':>6}  判定")
    print("-" * 92)
    bad = 0
    for f in files:
        r = scan(os.path.join(args.dir, f))
        verdict, notes = judge(r, args.math)
        if verdict == "FAIL":
            bad += 1
        print(f"{r['file']:<22}{r['kb']:>7}{r['chars']:>9}{r['h2']:>4}{r['block']:>7}"
              f"{r['inline']:>6}{r['latex']:>6}{r['base64']:>7}{r['bad']:>6}  {verdict}")
        for n in notes:
            print(f"{'':<22}  - {n}")
    print("-" * 92)
    print(f"共 {len(files)} 本，FAIL {bad} 本。不合格的别进库。")


if __name__ == "__main__":
    main()
