# -*- coding: utf-8 -*-
"""把教材切分产物写入 DSH 知识库（纯 Markdown 文件层）。

约束（按 DSH 知识库的 Markdown 文件规范）：
  - frontmatter 七字段齐全：id/title/type/tags/status/created/updated/source
  - 单条 <= 300 KB
  - 图片使用相对 `../assets/<册简称>/<文件>` 路径引用（无内联 base64；0 占位）
  - 同步把 `data/textbooks/assets/<册简称>/*.png` 复制到 `kb_root/assets/<册简称>/`，保证相对路径可用
  - 分类放 40-素材资源/教材/数学/
  - id 生成后不手改

本会话没有 kb_* 工具，所以只能写文件；索引重建要在 DSH 里跑 kb_check({rebuild:true})。

用法：python tools/install_textbooks_to_kb.py --kb-root <知识库目标目录> [--dry]
"""
import argparse
import hashlib
import os
import shutil
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = str(ROOT / "data" / "textbooks")
PDF_ROOT = str(ROOT / "data" / "textbooks" / "pdf")
ASSETS_ROOT = os.path.join(SRC_ROOT, "assets")
ASSET_BOOKS = ("bx1", "bx2", "xb1", "xb2", "xb3")
DEFAULT_KB_ROOT = os.environ.get("ITEMFORGE_KB_ROOT", os.path.join(os.path.expanduser("~"), "知识库", "40-素材资源", "教材", "数学", "人教A版2019"))
PDF_MAP = {
    "必修第一册": "【人教版】高中必修 第一册数学电子课本.pdf",
    "必修第二册": "【人教版】高中必修 第二册数学电子课本.pdf",
    "选择性必修第一册": "【人教版】高中选择性必修 第一册数学电子课本.pdf",
    "选择性必修第二册": "【人教版】高中选择性必修 第二册数学电子课本.pdf",
    "选择性必修第三册": "【人教版】高中选择性必修 第三册数学电子课本.pdf",
}


def make_id(book, fname):
    raw = f"{book}/{fname}".encode("utf-8")
    return "kb-" + hashlib.md5(raw).hexdigest()[:8]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb-root", default=DEFAULT_KB_ROOT, help="知识库目标目录（默认取 ITEMFORGE_KB_ROOT 或用户目录下的知识库/40-素材资源/教材/数学/人教A版2019）")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    kb_root = args.kb_root

    today = date.today().isoformat()
    rows = []
    for book in PDF_MAP:
        src_dir = os.path.join(SRC_ROOT, book)
        if not os.path.isdir(src_dir):
            print(f"缺 {src_dir}")
            continue
        dst_dir = os.path.join(kb_root, book)
        if not args.dry:
            os.makedirs(dst_dir, exist_ok=True)
            for old in os.listdir(dst_dir):
                if old.endswith(".md"):
                    os.remove(os.path.join(dst_dir, old))
        pdf = os.path.join(PDF_ROOT, PDF_MAP[book])
        pdf_source = f"data/textbooks/pdf/{PDF_MAP[book]}"

        for f in sorted(os.listdir(src_dir)):
            if not f.endswith(".md"):
                continue
            raw = open(os.path.join(src_dir, f), encoding="utf-8").read()
            # 已有 frontmatter（切章脚本生成的）就替换掉，统一用知识库规范
            if raw.startswith("---"):
                raw = raw.split("---", 2)[2].lstrip("\n")
            title = os.path.splitext(f)[0]
            title = f"{book} · {re.sub(r'^\d+-', '', title)}" if not title.startswith("00-") else f"{book} · 目录与本册导引"
            fm = "\n".join([
                "---",
                f"id: {make_id(book, f)}",
                f"title: {title}",
                "type: 素材",
                f"tags: [教材, 人教A版, {book}, 高中数学]",
                "status: 已入库",
                f"created: {today}",
                f"updated: {today}",
                f'source: "{pdf_source}"',
                "---",
                "",
            ])
            body = fm + raw.strip() + "\n"
            kb = len(body.encode("utf-8")) / 1024
            if kb > 300:
                print(f"  超限跳过 {f}: {kb:.0f} KB")
                continue
            dst = os.path.join(dst_dir, f)
            if not args.dry:
                open(dst, "w", encoding="utf-8").write(body)
            rows.append((book, f, kb))

    from collections import Counter
    asset_count = 0
    for bk in ASSET_BOOKS:
        src_assets = os.path.join(ASSETS_ROOT, bk)
        if not os.path.isdir(src_assets):
            print(f"缺 {src_assets}")
            continue
        pngs = sorted(f for f in os.listdir(src_assets) if f.endswith(".png"))
        dst_assets = os.path.join(kb_root, "assets", bk)
        if not args.dry:
            os.makedirs(dst_assets, exist_ok=True)
            for old in os.listdir(dst_assets):
                if old.endswith(".png"):
                    os.remove(os.path.join(dst_assets, old))
            for f in pngs:
                shutil.copy2(os.path.join(src_assets, f), os.path.join(dst_assets, f))
        asset_count += len(pngs)

    print(f"{'[预演] ' if args.dry else ''}写入 {len(rows)} 条 → {kb_root}")
    print(f"{'[预演] ' if args.dry else ''}同步图片 {asset_count} 张 → {os.path.join(kb_root, 'assets')}")
    for book, n in Counter(r[0] for r in rows).items():
        print(f"  {book}: {n} 条")
    print(f"最大单条 {max(r[2] for r in rows):.0f} KB（上限 300 KB）")
    if args.dry:
        for r in rows[:3]:
            print(f"  样本 {r[0]} / {r[1]} / {r[2]:.0f} KB")


if __name__ == "__main__":
    main()
