# -*- coding: utf-8 -*-
"""探测 PDF 形态：文字版还是扫描版、每页文本量。

用途：批量转 Markdown 之前先分流——
  文字版 → MinerU basic/standard 都可，公式质量好
  扫描版 → 必须 standard/advanced（VLM 整页识别），慢且可能出错字

用法（需要装了 pypdfium2 的 Python 环境）：
    python tools/probe_pdf.py <文件或目录> [--limit 30]
"""
import argparse
import os
import sys

try:
    import pypdfium2 as pdfium
except ImportError:
    sys.exit("需要 pypdfium2：请在装有该依赖的 Python 环境中运行")


def probe(path):
    pdf = pdfium.PdfDocument(path)
    pages = len(pdf)
    texts = []
    for i in range(pages):
        page = pdf[i]
        try:
            tp = page.get_textpage()
            texts.append(len(tp.get_text_range().strip()))
        except Exception:
            texts.append(0)
        page.close()
    total = sum(texts)
    empty = sum(1 for t in texts if t < 20)
    if total < pages * 50:
        kind = "扫描版"
    elif empty > pages * 0.3:
        kind = "文字+大图交替"
    else:
        kind = "文字版"
    pdf.close()
    return {
        "file": os.path.basename(path), "pages": pages, "text": total,
        "empty": empty, "kind": kind, "kb": round(os.path.getsize(path) / 1024),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if os.path.isdir(args.path):
        files = sorted(os.path.join(r, f) for r, _, fs in os.walk(args.path) for f in fs
                       if f.lower().endswith(".pdf"))
        if args.limit:
            files = files[:args.limit]
    else:
        files = [args.path]
    if not files:
        sys.exit("没有 PDF")

    print(f"{'文件':<40}{'页':>4}{'文本':>9}{'空页':>5}{'KB':>7}  形态")
    print("-" * 78)
    stat = {}
    for f in files:
        try:
            r = probe(f)
        except Exception as e:
            print(f"{os.path.basename(f):<40}  解析失败：{type(e).__name__}")
            continue
        stat[r["kind"]] = stat.get(r["kind"], 0) + 1
        name = r["file"] if len(r["file"]) <= 38 else r["file"][:36] + ".."
        print(f"{name:<40}{r['pages']:>4}{r['text']:>9}{r['empty']:>5}{r['kb']:>7}  {r['kind']}")
    print("-" * 78)
    print("合计：" + "、".join(f"{k} {v}" for k, v in stat.items()))


if __name__ == "__main__":
    main()
