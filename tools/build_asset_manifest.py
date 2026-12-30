# -*- coding: utf-8 -*-
"""重建教材插图资产台账：manifest.json + 图片索引.csv。

扫描 data/textbooks/<中文册名>/*.md 中全部图片引用（Markdown 图片语法与表格内
<img src>），核对 data/textbooks/assets/<册简称>/ 下的 PNG 文件，并写出带引用位置的台账。
"""
import csv, html, json, os, re, sys
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
TB = ROOT / "data" / "textbooks"
ASSETS = TB / "assets"
BOOKS = [("bx1", "必修第一册"), ("bx2", "必修第二册"), ("xb1", "选择性必修第一册"),
         ("xb2", "选择性必修第二册"), ("xb3", "选择性必修第三册")]
BOOK_ORDER = {b: i for i, (b, _) in enumerate(BOOKS)}

MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
IMG_RE = re.compile(r"<img\b[^>]*?>", re.I)
SRC_RE = re.compile(r'\bsrc="([^"]+)"', re.I)
ALT_RE = re.compile(r'\balt="([^"]*)"', re.I)


def kind_of(fn):
    stem = fn.rsplit(".", 1)[0]
    if "_read_" in stem:
        return "阅读插图"
    tail = stem.split("_", 1)[1] if "_" in stem else ""
    key = re.match(r"[a-z]+", tail).group(0) if re.match(r"[a-z]+", tail) else ""
    return {"fig": "编号插图", "q": "题目插图", "ex": "题目插图", "extra": "补充插图",
            "know": "知识结构图", "tab": "表格插图"}.get(key, "其他插图")


def page_of(fn):
    m = re.match(r"p(\d+)_", fn)
    return int(m.group(1)) if m else None


def scan_refs():
    refs = {}
    for bk, cn in BOOKS:
        for md in sorted((TB / cn).glob("*.md")):
            rel_md = f"{cn}/{md.name}"
            for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
                found = []
                for m in MD_RE.finditer(line):
                    found.append((m.start(), m.group(2), html.unescape(m.group(1))))
                for m in IMG_RE.finditer(line):
                    tag = m.group(0)
                    sm = SRC_RE.search(tag)
                    if not sm:
                        continue
                    am = ALT_RE.search(tag)
                    found.append((m.start(), sm.group(1), html.unescape(am.group(1)) if am else ""))
                for _, src, alt in sorted(found):
                    src = html.unescape(src)
                    prefix = f"../assets/{bk}/"
                    if not src.startswith(prefix):
                        raise SystemExit(f"非法图片引用（应为相对路径 ../assets/{bk}/...）: {rel_md}:{lineno} {src}")
                    fn = src[len(prefix):]
                    refs.setdefault((bk, fn), []).append({"md": rel_md, "line": lineno, "alt": alt})
    return refs


def main():
    refs = scan_refs()
    assets = {}
    for bk, cn in BOOKS:
        for p in sorted((ASSETS / bk).glob("*.png")):
            assets[(bk, p.name)] = p
    missing = sorted(set(refs) - set(assets))
    unused = sorted(set(assets) - set(refs))
    if missing or unused:
        print("missing:", missing)
        print("unused:", unused)
        raise SystemExit("资产与引用不一致，未写入台账")

    items = []
    for (bk, fn), uses in refs.items():
        p = assets[(bk, fn)]
        with Image.open(p) as im:
            w, h = im.size
        label = next((u["alt"] for u in uses if u["alt"]), "")
        items.append({
            "file": fn, "book": bk, "book_name": dict(BOOKS)[bk], "page": page_of(fn),
            "label": label, "kind": kind_of(fn), "w": w, "h": h,
            "used": True, "uses": uses,
        })
    items.sort(key=lambda it: (BOOK_ORDER[it["book"]], it["page"] if it["page"] is not None else 9999, it["file"]))
    counts = {bk: sum(1 for it in items if it["book"] == bk) for bk, _ in BOOKS}
    manifest = {
        "version": "2026-12-25",
        "books": {bk: {"name": cn, "count": counts[bk]} for bk, cn in BOOKS},
        "items": items,
    }
    (ASSETS / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with (ASSETS / "图片索引.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["文件", "册", "册简称", "页", "图题", "类型", "宽", "高", "已引用", "引用位置", "alt"])
        for it in items:
            pos = "; ".join(f"{u['md'].split('/', 1)[1]}:{u['line']}" for u in it["uses"])
            alts = "; ".join(dict.fromkeys(u["alt"] for u in it["uses"] if u["alt"]))
            w.writerow([it["file"], it["book_name"], it["book"], it["page"], it["label"], it["kind"],
                        it["w"], it["h"], "是" if it["used"] else "否", pos, alts])

    print(f"items={len(items)} refs={sum(len(v) for v in refs.values())}")
    print("counts:", counts)
    kinds = {}
    for it in items:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    print("kinds:", kinds)
    print("labeled:", sum(1 for it in items if it["label"]))
    for bk, cn in BOOKS:
        print(f"  {cn} ({bk}): {counts[bk]}")


if __name__ == "__main__":
    main()
