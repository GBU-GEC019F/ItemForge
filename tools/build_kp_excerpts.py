#!/usr/bin/env python3
"""按知识点从已定稿的教材 Markdown 抽取出题参考节选（v2，2026-12-25）。

v2 相对 v1 的修补（均来自 v1 产物审计）：
  1. 遇到「部分中英文词汇索引 / 后记 / 附录 / 建立统计模型进行预测」等书末内容立即停止，
     不再把索引/后记塞进末尾小节；
  2. 例题整段（例N + 分析/解/答案/计算式）跳过，直到下一个理论陈述句或标题；
     单独的「解：/分析：」块不再入选；
  3. 独立公式块必须带理论上下文（定义/定理/公式/法则/「其中」）才高优先，
     前面是「所以/因此/解得/代入」的例题计算式降权，避免例题数值式挤掉定义公式；
  4. 「步骤如下：」后面的编号步骤块加权，避免方法步骤只剩引导句；
  5. 跨节综合知识点（KP_SECTIONS 备注里的 K-ANAL-006 / K-SEQ-012 / K-SEQ-006 等）
     按知识点关键词加权，避免整章均匀切片却切不到考点。

输入：
  - data/KP_SECTIONS.md（知识点 -> 册次/小节 人工校准表）
  - data/textbooks/<册>/NN-第X章.md（已核验的教材 md）
输出：
  - data/kp_excerpts.json（离线预生成，a3/run.py 只读 JSON，不解析 md）
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if not (ROOT / "data" / "KP_SECTIONS.md").is_file():
    raise SystemExit("找不到 data/KP_SECTIONS.md；请在仓库内运行 tools/build_kp_excerpts.py")
DATA = ROOT / "data"
TB = DATA / "textbooks"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else DATA / "kp_excerpts.json"

MAX_TOTAL_CHARS = 3200
SKIP_HEAD = re.compile(
    r"^#{2,4}\s*(?:习题\s*\d|练习(?:\s|$)|复习参考题|复习巩固|综合运用|拓广探索|"
    r"阅读与思考|探究与发现|数学探究|数学建模|信息技术应用|小结|本章小结|本章回顾|知识结构|复习题)"
)
BROAD_SKIP = re.compile(
    r"^#{2,4}\s*(?:阅读与思考|探究与发现|数学探究|数学建模|信息技术应用|小结|本章小结|本章回顾|知识结构|复习题|复习参考题)"
)
# 书末/附录类标题：读到就停止解析该文件
END_HEAD = re.compile(
    r"^#{1,4}\s*(?:部分中英文词汇索引|中英文词汇索引|词汇索引|索引|后记|附录|参考文献|"
    r"建立统计模型进行预测|数学建模活动)"
)
# 错位的题号标题（如「## (第8题)」）
CAPTION_HEAD = re.compile(r"^#{2,4}\s*[（(]?第\s*\d+\s*题[）)]?\s*$")
EXERCISE_SUBHEAD = re.compile(r"^#{2,4}\s*\d+\s*[.．、]?\s*(?:选择题|填空题|解答题|判断题|计算题|简答题)")
ACT_HEAD = re.compile(r"^####\s*(?:思考|探究|观察|归纳)\s*$")
QUESTION_HEAD = re.compile(r"^(?:问题|例题)")
SEC_RE = re.compile(r"^###\s+(\d+(?:\.\d+)*)\\?\*?\s*(.*)$")
SUB_RE = re.compile(r"^####\s+(\d+(?:\.\d+)*)\\?\*?\s*(.*)$")
SUB_HEAD_RE = re.compile(r"^####\s+(\d+\.\d+\.\d+)\\?\*?\s*(.*)$")
IMAGE_RE = re.compile(r"^(?:!\[.*\]\(.*\)|<img\b.*>|\*\[图片\]\*|图\s*\d+\.\d+-\d+)\s*$")
HEADING_RE = re.compile(r"^#{2,4}\s+\S")
EX_CUE = re.compile(r"^(?:例\s*\d|例[（(]|例\s+|\d+\s*[.．、]|[（(]\d+[）)])")
EXAMPLE_START = re.compile(r"^(?:例\s*\d|例(?:\s|$|[（(])|例题\s*\d)")
PROBLEM_START = re.compile(r"^(?:问题\s*\d|问题\s+\S|探究\s*[:：]?\s|观察\s*[:：]?\s)")
SOL_CUE = re.compile(r"^(?:解\s*[:：]|证明\s*[:：]|分析\s*[:：]|解\s|证明\s|分析\s|答案\s*[:：]|答\s*[:：])")
DEF_CUE = re.compile(r"叫做|称为|定义为|记作|统称为|简称为")
THM_CUE = re.compile(r"定理|性质|公式|法则|当且仅当|等价于|充要条件|判定定理|推论|关系式|可以得到|可得|得到如下|推导")
GEN_CUE = re.compile(r"一般地|通常|我们规定|规定|注意|特别地|类似地|从上述|由此|因此")
FOLLOW_CUE = re.compile(r"^(?:其中|这里|此公式|上式|该公式|这个公式|这就是|也就是说|即)")
PAGE_HEAD = re.compile(r"^#{1,4}\s*\d+\s+第[一二三四五六七八九十]+章")
EXAMPLE_PROOF_START = re.compile(r"^(?:观察例\s*\d|怎样证明|下面我们证明|证明这个结论)")
THEORY_STRONG = re.compile(r"一般地|定义|叫做|称为|定义为|记作|统称为|简称为|我们称|称[^。！？\n]{0,24}为|定理|性质|公式|法则|当且仅当|等价于|充要条件|判定定理|推论|关系式|我们规定|规定")
BAD_FORMULA_PREV = re.compile(r"^(?:所以|因此|于是|从而|故|解得|代入|计算得|可得|即得|答\s*[:：]|解\s*[:：]|分析\s*[:：]|证明\s*[:：])")
METHOD_INTRO = re.compile(r"(?:步骤|方法|方法如下|步骤如下|方法如下所示|步骤如?下|满足|如下|条件如下|要点|得到|可得)[:：]?$")

# 跨节/综合知识点的检索关键词（人工补，避免均匀切片切不到考点）
KP_KEYWORDS: dict[str, list[str]] = {
    "K-ANAL-006": ["位置关系", "联立", "判别式", "弦长", "交点", "相切", "相交", "弦", "中点"],
    "K-SEQ-012": ["递推", "通项", "构造", "a_{n+1}", "a_n", "前n项和", "项和"],
    "K-SEQ-006": ["求和", "前n项和", "倒序相加", "错位相减", "裂项", "分组求和", "并项求和"],
    "K-DERIV-023": ["实际应用", "利润", "成本", "面积", "体积", "最大", "最小", "最优化", "实际"],
    "K-DERIV-022": ["最大值", "最小值", "最值", "闭区间", "连续不断", "最大（小）值"],
    "K-FUNC-011": ["最大值", "最小值", "单调", "最值"],
    "K-TRIG-006": ["A\\sin", "\\omega", "\\varphi", "振幅", "周期", "初相", "图象变换"],
    "K-PROB-010": ["均值", "方差", "数字特征", "E(X)", "D(X)", "期望", "标准差"],
}


def load_kp_table() -> list[dict]:
    rows: list[dict] = []
    for line in (DATA / "KP_SECTIONS.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| K-"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append({
            "kp_id": cells[0], "name": cells[1], "domain": cells[2],
            "book": cells[3], "secs": cells[4], "secname": cells[5], "note": cells[6],
        })
    return rows


def clean_blocks(lines: list[str]) -> list[str]:
    """把一节/一小节的原文切成段落级块；跳过题块和图片/表格噪声。"""
    raw_blocks: list[str] = []
    cur: list[str] = []

    def flush():
        nonlocal cur
        if cur:
            raw_blocks.append("\n".join(cur).strip())
            cur = []

    skipping = False
    skip_mode = ""
    for line in lines:
        s = line.strip()
        is_section_boundary = bool(SEC_RE.match(s)) or bool(SUB_RE.match(s) and "." in SUB_RE.match(s).group(1))
        if SKIP_HEAD.match(s) or CAPTION_HEAD.match(s):
            flush()
            skipping = True
            skip_mode = "broad" if (BROAD_SKIP.match(s) or CAPTION_HEAD.match(s)) else "exercise"
            continue
        if skipping:
            if is_section_boundary:
                skipping = False
            elif skip_mode == "broad":
                continue
            elif s.startswith("#") and not EXERCISE_SUBHEAD.match(s):
                skipping = False
            else:
                continue
        if PAGE_HEAD.match(s):
            flush()
            continue
        if ACT_HEAD.match(s):
            flush()
            continue
        if s.startswith("#"):
            flush()
            raw_blocks.append(s)
            continue
        if not s:
            flush()
            continue
        cur.append(line.rstrip())
    flush()

    out: list[str] = []
    for b in raw_blocks:
        lines_b = [x for x in b.splitlines() if x.strip() and not IMAGE_RE.match(x.strip())]
        if not lines_b:
            continue
        if any(x.lstrip().startswith("|") for x in lines_b):
            continue
        if re.search(r"<table|<img|<td|<tr", "\n".join(lines_b)):
            continue
        out.append("\n".join(lines_b).strip())
    return out


def parse_book(book: str) -> dict[str, dict]:
    """返回 {节号: {title, file, blocks}}；blocks 保留 #### N.M.K 标题块。"""
    sections: dict[str, dict] = {}
    for f in sorted((TB / book).glob("0[1-9]-*.md")):
        lines = f.read_text(encoding="utf-8").splitlines()
        cur_code = None
        buf: list[str] = []
        for line in lines:
            s = line.strip()
            if END_HEAD.match(s):
                break  # 书末附录/索引/后记不属于任何知识点
            m = SEC_RE.match(s)
            if m:
                if cur_code:
                    sections[cur_code]["blocks"] = clean_blocks(buf)
                cur_code = m.group(1)
                buf = []
                sections[cur_code] = {"code": cur_code, "title": m.group(2).strip(), "file": f.name}
                continue
            if cur_code:
                buf.append(line)
        if cur_code:
            sections[cur_code]["blocks"] = clean_blocks(buf)
    return sections


def sub_blocks(blocks: list[str], sub_code: str) -> list[str]:
    """从整节块中截出一个小节（含标题块）。"""
    out: list[str] = []
    inside = False
    for b in blocks:
        m = SUB_HEAD_RE.match(b)
        if m:
            if inside:
                break
            if m.group(1) == sub_code:
                inside = True
                out.append(b)
                continue
        elif inside:
            out.append(b)
    return out


def is_formula_block(text: str) -> bool:
    return "$$" in text and not HEADING_RE.match(text)


def is_label_formula(text: str) -> bool:
    """$$(C_{(α-β)})$$ 这类纯公式编号块，不是公式本体，不选。"""
    if "$$" not in text:
        return False
    inner = text.replace("$$", "").strip()
    return len(inner) <= 60 and "=" not in inner and not re.search(r"[\u4e00-\u9fff]", inner)


def prev_text_block(blocks: list[str], i: int) -> str:
    j = i - 1
    while j >= 0:
        b = blocks[j]
        if not is_formula_block(b) and not HEADING_RE.match(b):
            return b
        j -= 1
    return ""


def next_text_block(blocks: list[str], i: int) -> str:
    j = i + 1
    while j < len(blocks):
        b = blocks[j]
        if not is_formula_block(b) and not HEADING_RE.match(b):
            return b
        j += 1
    return ""


def block_score(text: str, idx: int, blocks: list[str], keywords: list[str]) -> int:
    if HEADING_RE.match(text) and len(text) <= 90:
        return 50
    s = 0
    if EX_CUE.match(text):
        s -= 5
    if SOL_CUE.match(text):
        s -= 4
    if DEF_CUE.search(text):
        s += 4
    if THM_CUE.search(text):
        s += 3
    if GEN_CUE.search(text):
        s += 2
    if "$$" in text:
        s += 2
    # 跨节/综合知识点关键词
    for kw in keywords:
        if kw and kw in text:
            s += 2
    # 「步骤如下：」后的编号步骤
    prev = prev_text_block(blocks, idx)
    nxt_first = text.lstrip()[:3]
    if prev and METHOD_INTRO.search(prev.strip()) and re.match(r"^[（(]?\d+[）).．、]", nxt_first):
        s += 5
    # 带「例N / 例4」引用的叙述块多半是例题转场
    if re.search(r"例\s*\d", text) and not EXAMPLE_START.match(text):
        s -= 4
    # 设问/观察/作图活动句降权
    if re.match(r"^(?:观察|思考|探究|请|你能|如图|从图|画出|作出)", text.lstrip()):
        s -= 2
    return s


def pick_blocks(blocks: list[str], budget: int, title: str, keywords: list[str] | None = None) -> tuple[str, bool]:
    """返回 (节选正文, 是否截断)。blocks 首块通常是标题块。"""
    keywords = keywords or []
    if not blocks:
        return f"### {title}", False
    raw_total = len("\n\n".join(blocks))
    has_examples = any(
        EXAMPLE_START.match(b) or PROBLEM_START.match(b) or SOL_CUE.match(b)
        for b in blocks if not HEADING_RE.match(b)
    )
    if raw_total <= budget and not has_examples:
        txt = "\n\n".join(blocks)
        if not txt.lstrip().startswith("#"):
            txt = f"### {title}\n\n{txt}"
        return txt, False

    scores = [block_score(b, i, blocks, keywords) for i, b in enumerate(blocks)]

    # 遍历状态：跳过例题/问题整段与解答块；跟踪步骤/条件列举
    example_mode = False
    method_mode = False
    for i, b in enumerate(blocks):
        if HEADING_RE.match(b):
            method_mode = False
            head_text = re.sub(r"^#{2,4}\s*", "", b.strip())
            if QUESTION_HEAD.match(head_text) or EXAMPLE_START.match(head_text):
                scores[i] = -99
                example_mode = True
                continue
            example_mode = False
            continue
        if EXAMPLE_START.match(b) or PROBLEM_START.match(b) or EXAMPLE_PROOF_START.match(b):
            example_mode = True
            scores[i] = -99
            continue
        if example_mode:
            safe_theory = bool(THEORY_STRONG.search(b) or DEF_CUE.search(b))
            if safe_theory and not SOL_CUE.match(b) and not EXAMPLE_START.match(b):
                example_mode = False  # 从例题转回理论陈述
            else:
                scores[i] = -99
                continue
        if SOL_CUE.match(b) and not HEADING_RE.match(b):
            scores[i] = -99
            continue
        if re.match(r"^(?:分析|解|证明|答案|答)\s*[:：]", b) and not HEADING_RE.match(b):
            scores[i] = -99
            continue
        # 步骤/条件列举：引导句之后连续的编号块保持加分
        if METHOD_INTRO.search(b.strip()) and len(b) <= 180:
            method_mode = True
        elif method_mode and is_formula_block(b):
            pass
        elif method_mode and re.match(r"^[（(]?\d+[）).．、]", b.strip()):
            scores[i] = max(scores[i], 5) + 5
        elif method_mode and b.strip():
            method_mode = False

    seen_math: set[str] = set()
    for i, b in enumerate(blocks):
        if not is_formula_block(b):
            continue
        if scores[i] == -99:
            continue
        if is_label_formula(b):
            scores[i] = -99
            continue
        key = re.sub(r"\s+", "", b)
        if key in seen_math:
            scores[i] = -99
            continue
        seen_math.add(key)
        prev = prev_text_block(blocks, i)
        nxt = next_text_block(blocks, i)
        prev_head = prev.strip()[:28]
        # 例题计算式：前一块是「所以/因此/解得/代入」或「例」/「解」，或公式后面跟「所以/因此」
        bad_ctx = bool(BAD_FORMULA_PREV.match(prev.strip())) or bool(re.search(r"例\s*\d", prev)) or bool(SOL_CUE.match(prev.strip()))
        if not bad_ctx and nxt and re.match(r"^(?:所以|因此|于是|从而|故|代入|解得)", nxt.strip()):
            bad_ctx = True
        # 理论上下文：定义/定理/公式/法则/「其中」/冒号结尾/「得到如下」
        good_ctx = bool(THEORY_STRONG.search(prev)) or bool(
            re.search(r"[:：]$|称为|叫做|记作|公式|定理|性质|法则|定义|如下|满足|表示为|关系式|可以得到|其中|分别为|分别表示|则称|称$", prev)
        )
        has_numbers = bool(re.search(r"\d{2,}", b)) or bool(re.search(r"\d+\.\d+", b))
        if bad_ctx:
            scores[i] = 0 if len(b) <= 120 else -2
            continue
        if good_ctx:
            if has_numbers and not (THM_CUE.search(prev) or DEF_CUE.search(prev) or "\\tag" in b):
                scores[i] = 4
            elif "=" in b or re.search(r"\\le|\\ge|\\neq|\\leqslant|\\geqslant|<|>", b) or "\\tag" in b:
                scores[i] = 12 if len(b) <= 320 else 7
            else:
                scores[i] = 8
            continue
        # 无明确上下文：无具体数字的短公式才保留低优先
        if has_numbers:
            scores[i] = 0
        elif "=" in b or re.search(r"\\le|\\ge|\\neq|\\leqslant|\\geqslant|<|>", b):
            scores[i] = 3 if len(b) <= 200 else 1
        else:
            scores[i] = 1

    chosen: set[int] = set()
    used = 0
    for i, b in enumerate(blocks):
        if HEADING_RE.match(b) and len(b) <= 90:
            _ht = re.sub(r"^#{2,4}\s*", "", b.strip())
            if not QUESTION_HEAD.match(_ht) and not EXAMPLE_START.match(_ht):
                chosen.add(i)
            used += len(b) + 1

    order = sorted([i for i in range(len(blocks)) if i not in chosen],
                   key=lambda i: (-scores[i], i))

    def add_with_context(i: int) -> None:
        nonlocal used
        b = blocks[i]
        if i in chosen:
            return
        chosen.add(i)
        used += len(b) + 2
        # 公式块自动带上前面的短引导句（定义句/定理句）与后面的「其中」句
        if is_formula_block(b):
            j = i - 1
            while j >= 0 and is_formula_block(blocks[j]):
                j -= 1
            if j >= 0 and j not in chosen:
                prev = blocks[j]
                if (len(prev) <= 90 and not EX_CUE.match(prev) and not SOL_CUE.match(prev)
                        and not HEADING_RE.match(prev) and not EXAMPLE_START.match(prev)
                        and scores[j] >= 0):
                    if used + len(prev) + 2 <= budget:
                        chosen.add(j)
                        used += len(prev) + 2
            if i + 1 < len(blocks) and (i + 1) not in chosen:
                nxt = blocks[i + 1]
                if FOLLOW_CUE.match(nxt) and len(nxt) <= 140:
                    if used + len(nxt) + 2 <= budget:
                        chosen.add(i + 1)
                        used += len(nxt) + 2

    for i in order:
        if i in chosen or scores[i] <= 0:
            continue
        if used + len(blocks[i]) + 2 > budget:
            continue
        add_with_context(i)

    # 预算仍富余时，只补有信息量的普通说明句，绝不补例题/解答/编号小问
    for i in range(len(blocks)):
        if i in chosen or scores[i] < 0 or len(blocks[i]) < 30:
            continue
        b = blocks[i]
        if used + len(b) + 2 > budget:
            continue
        if EXAMPLE_START.match(b) or SOL_CUE.match(b):
            continue
        chosen.add(i)
        used += len(b) + 2

    text = "\n\n".join(blocks[i] for i in sorted(chosen))
    if not text.lstrip().startswith("#"):
        text = f"### {title}\n\n{text}"
    return text, True


def build():
    rows = load_kp_table()
    cache: dict[str, dict] = {}
    items: dict[str, dict] = {}
    missing: list[str] = []
    for r in rows:
        book = r["book"]
        if book not in cache:
            cache[book] = parse_book(book)
        sections = cache[book]
        codes = re.findall(r"\d+(?:\.\d+)+", r["secs"])
        units: list[tuple[str, list[str]]] = []
        files: list[str] = []
        for code in codes:
            if code in sections:
                src = sections[code]
                if src["file"] not in files:
                    files.append(src["file"])
                units.append((f"{code} {src['title']}", src["blocks"]))
            else:
                parent, _, _sub = code.rpartition(".")
                if parent in sections:
                    src = sections[parent]
                    blks = sub_blocks(src["blocks"], code)
                    if blks:
                        if src["file"] not in files:
                            files.append(src["file"])
                        sub_title = blks[0].lstrip("# ").split(" ", 1)[-1]
                        units.append((f"{code} {sub_title}", blks))
                        continue
                missing.append(f"{r['kp_id']}:{code}")
        expanded: list[tuple[str, list[str]]] = []
        for utitle, blks in units:
            has_sub = any(SUB_HEAD_RE.match(b) for b in blks)
            if not has_sub:
                expanded.append((utitle, blks))
                continue
            cur_title, cur = utitle, []
            for b in blks:
                m = SUB_HEAD_RE.match(b)
                if m:
                    if cur:
                        expanded.append((cur_title, cur))
                    cur_title = f"{m.group(1)} {m.group(2).strip()}"
                    cur = [b]
                else:
                    cur.append(b)
            if cur:
                expanded.append((cur_title, cur))
            # 第一个三级小节之前若有整节导语，并入第一个正式小节，不单独占预算
            if len(expanded) >= 2 and not SUB_HEAD_RE.match(expanded[0][1][0] if expanded[0][1] else ""):
                intro_blocks = expanded[0][1]
                rest = expanded[1:]
                rest[0] = (rest[0][0], intro_blocks + rest[0][1])
                expanded = rest
        if not expanded:
            missing.append(f"{r['kp_id']}:EMPTY")
            continue
        n = len(expanded)
        per = max(420, MAX_TOTAL_CHARS // n)
        keywords = KP_KEYWORDS.get(r["kp_id"], [])
        parts: list[str] = []
        truncated_any = False
        for utitle, blks in expanded:
            txt, tr = pick_blocks(blks, per, utitle, keywords)
            parts.append(txt.strip())
            truncated_any = truncated_any or tr
        excerpt = "\n\n".join(parts).strip()
        items[r["kp_id"]] = {
            "kp_id": r["kp_id"],
            "name": r["name"],
            "domain": r["domain"],
            "book": book,
            "sections": codes,
            "source_files": [f"{book}/{x}" for x in files],
            "char_count": len(excerpt),
            "truncated": truncated_any,
            "excerpt": excerpt,
        }
    payload = {
        "version": 2,
        "generated_at": date.today().isoformat(),
        "source": "data/KP_SECTIONS.md + data/textbooks/<册>/NN-第X章.md（已核验 md）",
        "max_chars_per_kp": MAX_TOTAL_CHARS,
        "count": len(items),
        "missing": missing,
        "items": items,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT} kp={len(items)} missing={len(missing)} size={OUT.stat().st_size}")
    if missing:
        print("MISSING:", missing[:20])
    lens = sorted(v["char_count"] for v in items.values())
    print("chars min/median/max:", lens[0], lens[len(lens)//2], lens[-1], "truncated:", sum(v["truncated"] for v in items.values()))


if __name__ == "__main__":
    build()