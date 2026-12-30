"""HTML 导出：模板 + Python 注入。owner: B。

交付物是一个自包含的单文件 HTML：
- 文本字段用这里的小型 Markdown 渲染器转成 HTML（段落、换行、列表、表格、粗斜体、行内代码）；
- 图像（`item.figures` 里的 svg 或正文中的 <svg>）原样内联，清洗掉脚本与事件属性；
- 样式沿用 `web/index.html` 的「植物标本册」色系；复制按钮的原文通过注入的 JSON 提供。

模板在 `web/export_template.html`，占位符用 `{{NAME}}` 形式，注入走 str.replace（不走 format，
避免 CSS/JS 的花括号被当成占位符）。
"""
from __future__ import annotations

import base64
import html
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "web" / "export_template.html"
VENDOR_KATEX = ROOT / "web" / "vendor" / "katex"
_FONT_FACE_SRC = re.compile(
    r'src:url\(fonts/([^)]+\.woff2)\) format\("woff2"\)(?:,url\([^)]+\) format\("[^"]+"\))*'
)

CLASS_TEXT = {
    "pass": "通过",
    "broken_contradiction": "条件互相矛盾",
    "broken_ambiguous": "答案不唯一",
    "broken_out_of_scope": "超出了学过的范围",
    "subquestions_unrelated": "前后设问无关",
    "too_easy": "太简单",
    "too_hard": "太难",
    "trap_dead": "陷阱没抓到人",
}


# ---------------------------------------------------------------- SVG 清洗

def _sanitize_svg(svg: str) -> str:
    """只留画图需要的部分：剔除 <script> 与 on* 事件属性，防止导出文件被塞脚本。"""
    svg = re.sub(r"(?is)<script\b.*?</script>", "", svg)
    svg = re.sub(r"(?i)\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", svg)
    svg = re.sub(r"(?i)javascript:", "", svg)
    return svg.strip()


# ---------------------------------------------------------------- Markdown

_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")


def _is_table_sep(line: str) -> bool:
    return bool(_TABLE_SEP.match(line))


def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _inline(text: str) -> str:
    """行内 Markdown（入参已 HTML 转义）：行内代码 / 粗体 / 斜体 / 链接。"""
    text = re.sub(r"`([^`\n]+)`", lambda m: f"<code>{m.group(1)}</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        text,
    )
    return text


def md_to_html(text: Any) -> str:
    """最小的 Markdown → HTML。够覆盖题面/答案里会出现的写法，不追求完整 CommonMark。"""
    if not isinstance(text, str) or not text.strip():
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    svg_buf: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        svg_buf.append(_sanitize_svg(m.group(0)))
        return f"\x00SVG{len(svg_buf) - 1}\x00"

    text = re.sub(r"(?is)<svg\b.*?</svg>", _stash, text)
    text = html.escape(text, quote=False)
    lines = text.split("\n")
    n = len(lines)
    out: list[str] = []

    def is_block_start(idx: int) -> bool:
        if idx >= n:
            return True
        line = lines[idx]
        if not line.strip():
            return True
        if line.strip().startswith("```"):
            return True
        if re.match(r"^#{1,6}\s+", line):
            return True
        if re.match(r"^\s*([-*_])\1{2,}\s*$", line):
            return True
        if line.lstrip().startswith(">"):
            return True
        if re.match(r"^\s*([-*+]|\d+[.)])\s+", line):
            return True
        if "|" in line and idx + 1 < n and _is_table_sep(lines[idx + 1]):
            return True
        return False

    i = 0
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        stripped = line.strip()

        if stripped.startswith("```"):
            i += 1
            buf: list[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            if i < n:
                i += 1
            out.append("<pre><code>" + "\n".join(buf) + "</code></pre>")
            continue

        if "|" in line and i + 1 < n and _is_table_sep(lines[i + 1]):
            header = _split_row(line)
            i += 2
            body: list[list[str]] = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                body.append(_split_row(lines[i]))
                i += 1
            tbl = ["<table><thead><tr>"]
            tbl += [f"<th>{_inline(c)}</th>" for c in header]
            tbl.append("</tr></thead><tbody>")
            for row in body:
                tbl.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in row) + "</tr>")
            tbl.append("</tbody></table>")
            out.append("".join(tbl))
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            out.append(f"<h{level}>{_inline(m.group(2))}</h{level}>")
            i += 1
            continue

        if re.match(r"^\s*([-*_])\1{2,}\s*$", line):
            out.append("<hr>")
            i += 1
            continue

        if line.lstrip().startswith(">"):
            buf_bq: list[str] = []
            while i < n and lines[i].lstrip().startswith(">"):
                buf_bq.append(lines[i].lstrip()[1:].lstrip())
                i += 1
            out.append("<blockquote>" + "<br>".join(_inline(x) for x in buf_bq) + "</blockquote>")
            continue

        if re.match(r"^\s*[-*+]\s+", line):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*+]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*+]\s+", "", lines[i]))
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(t)}</li>" for t in items) + "</ul>")
            continue

        if re.match(r"^\s*\d+[.)]\s+", line):
            items = []
            while i < n and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]))
                i += 1
            out.append("<ol>" + "".join(f"<li>{_inline(t)}</li>" for t in items) + "</ol>")
            continue

        buf_p = [line]
        i += 1
        while i < n and not is_block_start(i):
            buf_p.append(lines[i])
            i += 1
        out.append("<p>" + "<br>".join(_inline(x) for x in buf_p) + "</p>")

    result = "\n".join(out)
    for idx, svg in enumerate(svg_buf):
        result = result.replace(f"\x00SVG{idx}\x00", svg)
    return result


# ---------------------------------------------------------------- 结构化数据

def _collect_figures(item: dict[str, Any], out_dir: Path | None = None) -> list[dict[str, str]]:
    """取 item.figures 里的图。兼容字符串、{svg}、{svg_file}（相对 out_dir）。"""
    raw = item.get("figures")
    if isinstance(raw, dict):
        raw = [raw]
    figs: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return figs
    for f in raw:
        svg = ""
        caption = ""
        if isinstance(f, str):
            svg = f
        elif isinstance(f, dict):
            svg = str(f.get("svg") or "")
            caption = str(f.get("caption") or f.get("title") or "")
            if not svg and out_dir and isinstance(f.get("svg_file"), str):
                p = (out_dir / f["svg_file"]).resolve()
                try:
                    p.relative_to(out_dir.resolve())
                    svg = p.read_text(encoding="utf-8")
                except (OSError, ValueError):
                    svg = ""
        svg = _sanitize_svg(svg) if isinstance(svg, str) else ""
        if svg.lower().startswith("<svg"):
            figs.append({"svg": svg, "caption": caption})
    return figs


def _steps_html(item: dict[str, Any]) -> str:
    steps = [str(s).strip() for s in (item.get("reference_solution") or []) if str(s).strip()]
    if not steps:
        return ""
    items = "".join(
        f"<li>{_inline(html.escape(step, quote=False)).replace(chr(10), '<br>')}</li>"
        for step in steps
    )
    return f'<ol class="steps">{items}</ol>'


def _copy_answer_text(item: dict[str, Any]) -> str:
    ref = str(item.get("reference_answer") or "").strip()
    steps = [str(s).strip() for s in (item.get("reference_solution") or []) if str(s).strip()]
    parts: list[str] = []
    if ref:
        parts.append("参考答案：" + ref)
    if steps:
        parts.append("解题步骤：\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)))
    return "\n\n".join(parts)


@lru_cache(maxsize=1)
def _katex_assets() -> tuple[str, str]:
    """读出本地 KaTeX 的 CSS 与 JS，字体转成 data URI，随导出 HTML 内联（离线单文件）。
    缺文件时返回空串，模板里公式退回原始文本，不影响其它功能。"""
    css_path = VENDOR_KATEX / "katex.min.css"
    js_path = VENDOR_KATEX / "katex.min.js"
    if not css_path.is_file() or not js_path.is_file():
        return "", ""

    def _inline_font(m: re.Match[str]) -> str:
        font = VENDOR_KATEX / "fonts" / m.group(1)
        if not font.is_file():
            return m.group(0)
        b64 = base64.b64encode(font.read_bytes()).decode("ascii")
        return f'src:url(data:font/woff2;base64,{b64}) format("woff2")'

    css = _FONT_FACE_SRC.sub(_inline_font, css_path.read_text(encoding="utf-8"))
    js = js_path.read_text(encoding="utf-8")
    return css, js


def _fill_template(*, title: str, meta: str, stamp: str, content: str, data: dict[str, Any],
                   with_katex: bool = True) -> str:
    tpl = TEMPLATE.read_text(encoding="utf-8")
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    css, js = _katex_assets() if with_katex else ("", "")
    return (
        tpl.replace("{{KATEX_CSS}}", css)
        .replace("{{KATEX_JS}}", js)
        .replace("{{TITLE}}", html.escape(title, quote=True))
        .replace("{{META}}", html.escape(meta, quote=True))
        .replace("{{STAMP}}", html.escape(stamp, quote=True))
        .replace("{{CONTENT}}", content)
        .replace("{{DATA_JSON}}", data_json)
    )


def render_pass_export(entries: list[dict[str, Any]]) -> str:
    """entries: [{item, verdict, out_dir?}]；返回整页 HTML。

    可下载的题不只 pass：未达标（太简单/太难/陷阱没抓到/超纲）但题目数学正确的也导出，
    卡片上标明判定类别；只有 broken_*（错题）被导出路由挡在外面。
    """
    if not entries:
        return render_notice("未通过，不导出", "没有可导出的题目。")

    parts: list[str] = []
    data_items: list[dict[str, Any]] = []
    ids: list[str] = []
    total = len(entries)
    for idx, entry in enumerate(entries):
        item = entry.get("item") or {}
        out_dir = entry.get("out_dir")
        cls = (entry.get("verdict") or {}).get("class") or "pass"
        label = CLASS_TEXT.get(cls, cls)
        item_stamp = "审核通过" if cls == "pass" else f"{label} · 未达标"
        item_id = str(item.get("item_id") or f"Q-{idx + 1:03d}")
        specs = str(item.get("spec_id") or "")
        ids.append(item_id)
        statement = str(item.get("statement") or "")
        figures = _collect_figures(item, out_dir)
        statement_html = md_to_html(statement) or '<p class="muted">（没有题面）</p>'
        answer_html = md_to_html(str(item.get("reference_answer") or "")) or '<p class="muted">（没有参考答案）</p>'
        steps_html = _steps_html(item)

        fig_html = ""
        for f_idx, fig in enumerate(figures):
            caption = html.escape(fig["caption"]) if fig["caption"] else ""
            fig_html += (
                f'<figure class="fig" data-idx="{idx}" data-fig="{f_idx}">'
                f'<div class="fig-svg">{fig["svg"]}</div>'
                f'<figcaption><span class="fig-no">图 {f_idx + 1}</span>{caption}</figcaption>'
                f'<div class="fig-tools">'
                f'<button type="button" class="btn-mini" data-copy="figure" data-idx="{idx}" data-fig="{f_idx}">复制图像</button>'
                f'</div></figure>'
            )

        spec_chip = f'<span class="q-spec">规格 {html.escape(specs)}</span>' if specs else ""
        order_chip = f'<span class="q-order">{idx + 1:02d} / {total:02d}</span>' if total > 1 else ""
        parts.append(
            f'<article class="question" data-idx="{idx}">'
            f'<div class="q-head">'
            f'<span class="q-num">{html.escape(item_id)}</span>{spec_chip}{order_chip}'
            f'<span class="q-stamp">{html.escape(item_stamp)}</span>'
            f'</div>'
            f'<div class="q-grid">'
            f'<section class="col q-left">'
            f'<div class="col-head"><h2 class="col-title">题目</h2>'
            f'<button type="button" class="btn-mini" data-copy="statement" data-idx="{idx}">复制题目</button></div>'
            f'<div class="md statement">{statement_html}</div>'
            f'{fig_html}'
            f'</section>'
            f'<section class="col q-right">'
            f'<div class="col-head"><h2 class="col-title">答案</h2>'
            f'<button type="button" class="btn-mini" data-toggle-answer data-idx="{idx}" '
            f'aria-expanded="false" aria-controls="answer-body-{idx}">显示答案</button>'
            f'<button type="button" class="btn-mini" data-copy="answer" data-idx="{idx}" hidden>复制答案</button></div>'
            f'<div class="answer-body" id="answer-body-{idx}" hidden>'
            f'<div class="md answer">{answer_html}</div>'
            f'{steps_html}'
            f'</div>'
            f'</section>'
            f'</div>'
            f'</article>'
        )
        data_items.append({
            "item_id": item_id,
            "statement": statement,
            "answer": _copy_answer_text(item),
            "figures": [{"caption": f["caption"], "svg": f["svg"]} for f in figures],
        })

    meta = " · ".join(ids) + " / 炼题工坊 ItemForge"
    all_pass = all(((e.get("verdict") or {}).get("class") or "pass") == "pass" for e in entries)
    stamp = "审核通过 · PASS" if all_pass else "可下载 · 含未达标"
    return _fill_template(
        title="题目导出 · 炼题工坊 ItemForge",
        meta=meta,
        stamp=stamp,
        content="".join(parts),
        data={"items": data_items},
    )


def render_notice(title: str, message_md: str, *, stamp: str = "", meta: str = "") -> str:
    """非 pass / 无判定时的说明页。"""
    content = (
        f'<article class="notice">'
        f'<h2 class="notice-title">{html.escape(title)}</h2>'
        f'<div class="md notice-body">{md_to_html(message_md)}</div>'
        f'</article>'
    )
    return _fill_template(
        title="题目导出 · 炼题工坊 ItemForge",
        meta=meta or "炼题工坊 ItemForge",
        stamp=stamp or "未通过 · NOT PASSED",
        content=content,
        data={"items": []},
        with_katex=False,
    )
