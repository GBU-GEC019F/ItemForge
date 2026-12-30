# -*- coding: utf-8 -*-
"""核验教材 Markdown 图片引用并写入 _reports/md_image_audit.json。"""
import html, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TB = ROOT / "data" / "textbooks"
ASSETS = TB / "assets"
BOOKS = [("bx1", "必修第一册"), ("bx2", "必修第二册"), ("xb1", "选择性必修第一册"),
         ("xb2", "选择性必修第二册"), ("xb3", "选择性必修第三册")]
MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
IMG_RE = re.compile(r"<img\b[^>]*?>", re.I)
SRC_RE = re.compile(r'\bsrc="([^"]*)"', re.I)

per_file = {}
md_refs = img_tags = empty_tags = placeholders = 0
broken = []
unique = set()
for bk, cn in BOOKS:
    for md in sorted((TB / cn).glob("*.md")):
        txt = md.read_text(encoding="utf-8")
        key = f"{cn}\\{md.name}"
        mlinks = MD_RE.findall(txt)
        tags = IMG_RE.findall(txt)
        es = 0
        for tag in tags:
            sm = SRC_RE.search(tag)
            src = html.unescape(sm.group(1)) if sm else ""
            if not src:
                es += 1
                continue
            p = (md.parent / src).resolve()
            if not p.is_file():
                broken.append(f"{key}: {src}")
            else:
                unique.add(p.relative_to(ASSETS.resolve()).as_posix())
        ph = txt.count("*[图片]*")
        for alt, src in mlinks:
            p = (md.parent / html.unescape(src)).resolve()
            if not p.is_file():
                broken.append(f"{key}: {src}")
            else:
                unique.add(p.relative_to(ASSETS.resolve()).as_posix())
        per_file[key] = {"md_links": len(mlinks), "img_tags": len(tags), "empty_tags": es,
                         "placeholders": ph, "broken": 0}
        md_refs += len(mlinks); img_tags += len(tags); empty_tags += es; placeholders += ph

assets_png = sum(1 for _ in ASSETS.glob("*/*.png"))
old = json.loads((TB / "_reports" / "md_image_audit.json").read_text(encoding="utf-8"))
discarded = old.get("assets_discarded_png", 1209)
out = {
    "updated": "2026-12-25",
    "md_refs": md_refs,
    "img_tags": img_tags,
    "empty_img_tags": empty_tags,
    "broken": broken,
    "placeholder_md": placeholders,
    "unique_imgs": len(unique),
    "per_file": per_file,
    "assets_png": assets_png,
    "assets_discarded_png": discarded,
    "assets_total_png": assets_png + discarded,
    "assets_active_png": assets_png,
}
(TB / "_reports" / "md_image_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print({k: v for k, v in out.items() if k not in ("per_file", "broken")}, "broken", len(broken))
