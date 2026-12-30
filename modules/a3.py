"""出题模块。owner: C。

输入：spec、constraints（a2 产出）
输出：item dict（字段见 AGENTS §5「题目 item.json」）

职责边界（架构 §4.3）：
  - 按规格与约束生成一道题，必须声明 source_operator（四算子之一）
  - 不给自己的题打分、不判好坏 —— 那是 A5 的事

不读写文件、不建目录 —— 落盘只由 run.py 做。
提示词来自 prompts/a3_generate.md，用 B 的 llm.load_prompt 渲染。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .contracts import ContractError, normalize_item_texts, validate_item
from .llm import load_prompt

ROOT = Path(__file__).resolve().parent.parent
PROMPT = ROOT / "prompts" / "a3_generate.md"
FP_DB = ROOT / "data" / "exam_fingerprints.json"

MODEL_FIELDS = (
    "source_operator", "statement", "conditions", "subquestions",
    "reference_answer", "reference_solution", "trap_check", "fingerprint",
)

# 出题被 token 预算截断时的兜底阶梯（推理模型常把预算全花在思考上）：
# 先同档把 token 预算翻倍，仍不够再逐档降 reasoning effort，最多再试两次。
_EFFORT_DOWNGRADE: dict[str | None, str | None] = {"high": "medium", "medium": "low", "low": None}
_MAX_FALLBACK_TOKENS = 32000
_MAX_GENERATE_ATTEMPTS = 3


def _fallback_plan(
    effort: str | None, max_tokens: int, wall_clock: float | None
) -> list[tuple[str | None, int, float | None]]:
    """[(effort, max_tokens, wall_clock), ...]：第一次按用户配置，后两次是截断兜底。"""
    plan: list[tuple[str | None, int, float | None]] = [(effort, max_tokens, wall_clock)]
    cur_effort, cur_tokens, cur_wall = effort, max_tokens, wall_clock
    doubled = False
    while len(plan) < _MAX_GENERATE_ATTEMPTS:
        if not doubled and cur_tokens < _MAX_FALLBACK_TOKENS:
            cur_tokens = min(cur_tokens * 2, _MAX_FALLBACK_TOKENS)
            if cur_wall:
                cur_wall = int(cur_wall * 1.5)
            doubled = True
        elif cur_effort in _EFFORT_DOWNGRADE:
            cur_effort = _EFFORT_DOWNGRADE[cur_effort]
        else:
            break
        plan.append((cur_effort, cur_tokens, cur_wall))
    return plan


def _fp_overlap(a: dict[str, Any], b: dict[str, Any]) -> int:
    """数指纹重合项。formulas 按交集算一项，其余按值相等算。"""
    n = 0
    n += a.get("domain") == b.get("domain")
    n += bool(set(a.get("formulas") or []) & set(b.get("formulas") or []))
    n += a.get("skeleton") == b.get("skeleton")
    n += a.get("trap_type") == b.get("trap_type")
    n += a.get("question_form") == b.get("question_form")
    return n


def _novelty_warning(fp: dict[str, Any]) -> list[str]:
    """只标注，不打回。

    架构 §3.3 写「重合三项即判模板题，直接打回」，但拿 123 道广东真题自比，
    7.4%（557/7503）的题对会重合三项以上 —— 那批真题本身是正常题，硬打回会误杀。
    所以 a3 阶段只给 warning，最终判定权在 A5（见 data/EXAM_FINGERPRINTS.md §3）。
    """
    if not FP_DB.is_file():
        return []
    try:
        db = json.load(open(FP_DB, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    hits = [(r.get("fp_id"), _fp_overlap(fp, r)) for r in db]
    strong = [(i, n) for i, n in hits if n >= 4]
    if strong:
        top = sorted(strong, key=lambda x: -x[1])[:3]
        return [f"fingerprint 与真题 {i} 重合 {n} 项（>=4），请 A5 判结构新颖度" for i, n in top]
    weak = [(i, n) for i, n in hits if n == 3]
    if len(weak) >= 3:
        return [f"fingerprint 与 {len(weak)} 道真题重合 3 项，属常见结构，请注意"]
    return []


# ---------------------------------------------------------------- 参考素材
# 说明：a3 是 C 名下模块。为不依赖 B 的 run.py 改动，素材由 a3 自行从 data/ 读取，
# 仅读取本地 JSON、不落盘；读不到时静默退化为空素材，出题照常进行。
# 检索规则（用户 2026-12-24 要求）：
#   1. 教材：按 spec.knowledge_points 取 data/kp_excerpts.json 中对应节选；
#   2. 真题：必须同题型（spec.format → 指纹 qtype），且与规格知识点绑定公式
#      （spec.required_formulas + knowledge.formulas）有交集，最多 2 道；
#      知识点没有绑定公式时（概念课），退化为同领域且同题型，仍最多 2 道。
DATA_DIR = ROOT / "data"
EXCERPTS_DB = DATA_DIR / "kp_excerpts.json"
KNOWLEDGE_DB = DATA_DIR / "knowledge.json"
FORMULAS_DB = DATA_DIR / "formulas.json"
EXAMS_DIR = DATA_DIR / "exams_parsed"
MAX_EXAM_REFS = 2
MAX_TEXTBOOK_CHARS = 6000


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _allowed_qtypes(fmt: Any) -> set[str]:
    """把规格的 format 映射到真题指纹的 qtype（单选/多选/填空/解答）。"""
    f = str(fmt or "").strip().replace("题", "")
    if f == "单选":
        return {"单选"}
    if f == "多选":
        return {"多选"}
    if f == "选择":
        return {"单选", "多选"}
    if f == "填空":
        return {"填空"}
    if f in ("解答", "证明", "计算"):
        return {"解答"}
    return set()


def _paper_filename(year: int, paper: str) -> str:
    """指纹 (year, paper) → data/exams_parsed 文件名。"""
    p = str(paper or "")
    if year >= 2025 or "全国" in p:
        return f"{year}-national_paper_1.json"
    if "新高考1" in p or "新高考Ⅰ" in p or "新高考I" in p:
        return f"{year}-new_gaokao_paper_1.json"
    return ""


def _load_exam_item(year: int, paper: str, qno: Any) -> dict[str, Any] | None:
    fn = _paper_filename(year, str(paper or ""))
    if not fn:
        return None
    data = _read_json(EXAMS_DIR / fn)
    if not isinstance(data, dict):
        return None
    for it in data.get("items") or []:
        if str(it.get("qno")) == str(qno):
            return it
    return None


def _kp_entries(constraints: dict[str, Any] | None) -> list[dict[str, Any]]:
    if isinstance(constraints, dict):
        entries = constraints.get("knowledge_points")
        if isinstance(entries, list) and entries:
            return [e for e in entries if isinstance(e, dict)]
    return []


def build_reference_materials(
    spec: dict[str, Any], constraints: dict[str, Any] | None = None
) -> dict[str, Any]:
    """从本地数据底取教材节选与同题型真题（<=2 道），供 a3 放进提示词。"""
    kp_ids = [str(k) for k in (spec.get("knowledge_points") or []) if k]
    for e in _kp_entries(constraints):
        k = e.get("kp_id")
        if k and str(k) not in kp_ids:
            kp_ids.append(str(k))

    # 知识点条目（名称、绑定公式）来自 knowledge.json
    kb = _read_json(KNOWLEDGE_DB) or {}
    kb_items = kb.get("knowledge") if isinstance(kb, dict) else kb
    kp_by_id = {
        str(x.get("kp_id")): x for x in (kb_items or []) if isinstance(x, dict) and x.get("kp_id")
    }

    excerpts_db = _read_json(EXCERPTS_DB) or {}
    ex_items = excerpts_db.get("items") if isinstance(excerpts_db, dict) else {}
    ex_items = ex_items if isinstance(ex_items, dict) else {}
    textbook: list[dict[str, Any]] = []
    for kp_id in kp_ids:
        row = ex_items.get(kp_id)
        if not isinstance(row, dict) or not row.get("excerpt"):
            continue
        textbook.append(
            {
                "kp_id": kp_id,
                "name": row.get("name") or (kp_by_id.get(kp_id) or {}).get("name"),
                "book": row.get("book"),
                "sections": row.get("sections"),
                "excerpt": str(row.get("excerpt") or ""),
            }
        )
    # 多知识点时均分预算，避免总输入过长
    if textbook:
        per = max(1500, MAX_TEXTBOOK_CHARS // len(textbook))
        for row in textbook:
            if len(row["excerpt"]) > per:
                row["excerpt"] = row["excerpt"][:per].rstrip() + "…（节选截断）"

    # 规格知识点相关公式：知识点绑定公式 ∪ 规格必用公式
    target_formulas: set[str] = set(str(f) for f in (spec.get("required_formulas") or []))
    for kp_id in kp_ids:
        kp = kp_by_id.get(kp_id) or {}
        target_formulas.update(str(f) for f in (kp.get("formulas") or []))

    formulas_db = _read_json(FORMULAS_DB) or {}
    f_items = formulas_db.get("formulas") if isinstance(formulas_db, dict) else formulas_db
    formula_name = {
        str(x.get("formula_id")): x.get("name")
        for x in (f_items or [])
        if isinstance(x, dict) and x.get("formula_id")
    }

    qtypes = _allowed_qtypes(spec.get("format"))
    fp_db = _read_json(FP_DB) or []
    scored: list[tuple[tuple[int, int, int], dict[str, Any], list[str], str]] = []
    spec_domains = set(str(d) for d in (spec.get("domain") or []))
    for r in fp_db:
        if not isinstance(r, dict):
            continue
        if qtypes and str(r.get("qtype")) not in qtypes:
            continue
        if not qtypes:
            continue
        shared = sorted(target_formulas & set(str(f) for f in (r.get("formulas") or [])))
        if target_formulas:
            if not shared:
                continue
            basis = "shared_formula"
        else:
            # 概念课没有绑定公式：退化为同领域 + 同题型
            if str(r.get("domain")) not in spec_domains:
                continue
            basis = "same_domain"
        same_domain = 1 if str(r.get("domain")) in spec_domains else 0
        year = int(r.get("year") or 0)
        scored.append(((len(shared), same_domain, year), r, shared, basis))
    scored.sort(key=lambda x: x[0], reverse=True)

    refs: list[dict[str, Any]] = []
    for _, r, shared, basis in scored[:MAX_EXAM_REFS]:
        year = int(r.get("year") or 0)
        qno = r.get("qno")
        full = _load_exam_item(year, str(r.get("paper") or ""), qno) or {}
        ref: dict[str, Any] = {
            "fp_id": r.get("fp_id"),
            "year": year,
            "paper": r.get("paper"),
            "qno": qno,
            "qtype": r.get("qtype"),
            "domain": r.get("domain"),
            "skeleton": r.get("skeleton"),
            "question_form": r.get("question_form"),
            "digest": r.get("digest"),
            "match_basis": basis,
            "shared_formulas": [
                {"id": f, "name": formula_name.get(f, f)} for f in shared
            ],
        }
        if full:
            ref["stem"] = full.get("stem") or ""
            if full.get("choices"):
                ref["choices"] = full.get("choices")
            if full.get("answer"):
                ref["answer"] = full.get("answer")
            if full.get("solution"):
                sol = str(full.get("solution") or "")
                ref["solution"] = sol[:1200] + ("…" if len(sol) > 1200 else "")
        refs.append(ref)

    return {
        "retrieval_rule": (
            "教材节选按知识点编号取自人教版教材 md；真题参考必须同题型，"
            "且与规格知识点有共同绑定公式（无绑定公式的概念课按同领域），最多 2 道。"
        ),
        "textbook_excerpts": textbook,
        "exam_references": refs,
    }


def generate_item(
    spec: dict[str, Any],
    constraints: dict[str, Any],
    *,
    item_id: str,
    llm: Any,
    gen: dict[str, Any],
    round_no: int = 1,
    feedback: str | None = None,
    extra_trap: str | None = None,
    materials: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not PROMPT.is_file():
        raise ContractError(f"出题提示词不存在：{PROMPT}")

    # 参考素材（教材节选 + 同题型真题 <=2 道）：未显式传入时由本地数据底自动加载；
    # 放进 constraints_json 的副本里，不污染原始 constraints（不改 B 的调用签名）。
    if materials is None:
        try:
            materials = build_reference_materials(spec, constraints)
        except Exception:  # 素材是增强项，读取出错不阻断出题
            materials = {"textbook_excerpts": [], "exam_references": []}
    prompt_constraints = dict(constraints)
    prompt_constraints["reference_materials"] = materials

    user = load_prompt(
        PROMPT,
        spec_json=json.dumps(spec, ensure_ascii=False),
        constraints_json=json.dumps(prompt_constraints, ensure_ascii=False),
        round=round_no,
        feedback=feedback,
        extra_trap=extra_trap,
    )

    # 模型配置由 B 的 run.py 从 models.yaml 传进来，a3 不自己读配置
    model = gen.get("model") or os.getenv("A3_MODEL")
    if not model:
        raise ContractError("gen.model 缺失，无法调用出题模型")
    # run.py 把档位预算放在 gen["budget"]（{max_tokens, wall_clock_s, ...}）；
    # 只看 gen["max_tokens"] 会让 high 档也退回默认 4000，推理模型容易把预算全花在思考上
    budget = gen.get("budget") if isinstance(gen.get("budget"), dict) else {}
    max_tokens = int(gen.get("max_tokens") or budget.get("max_tokens") or 4000)
    wall_clock = gen.get("wall_clock_s") or budget.get("wall_clock_s")
    base_kwargs: dict[str, Any] = {
        "model": model,
        "user": user,
        "system": "你只输出一个 JSON 对象，不要输出任何解释或代码块标记。",
        "step": "generate",
    }
    if gen.get("temperature") is not None:
        base_kwargs["temperature"] = gen["temperature"]

    plan = _fallback_plan(gen.get("effort"), max_tokens, wall_clock)
    res = None
    meta = None
    for idx, (att_effort, att_tokens, att_wall) in enumerate(plan):
        kwargs = dict(base_kwargs, max_tokens=att_tokens)
        if att_effort:
            kwargs["effort"] = att_effort
        if att_wall:
            kwargs["timeout_s"] = att_wall
        res = llm.chat_json(**kwargs)
        meta = getattr(res, "meta", None)
        if not getattr(meta, "truncated", False) or idx + 1 >= len(plan):
            break
        nxt_effort, nxt_tokens, _ = plan[idx + 1]
        # 推理模型把预算耗光不是题错，是同档预算给少了：兜底重试并留痕，方便事后核对实际用量
        log_event = getattr(llm, "log_event", None)
        if callable(log_event):
            log_event(
                "generate",
                "budget_fallback",
                model=model,
                attempt=idx + 1,
                effort=att_effort,
                max_tokens=att_tokens,
                reasoning_tokens=getattr(meta, "reasoning_tokens", None),
                next_effort=nxt_effort,
                next_max_tokens=nxt_tokens,
            )

    data = dict(res.data or {})

    # 截断或空返回：显式报错，不让半成品流到盲解
    if getattr(meta, "truncated", False):
        rt = getattr(meta, "reasoning_tokens", None)
        tried = "、".join(f"{e or '默认'}档/{t}tokens" for e, t, _ in plan)
        last = f"；最后一次 reasoning_tokens={rt}" if rt is not None else ""
        raise ContractError(
            f"出题输出被 token 预算截断（已尝试 {tried}{last}），未得到完整 item；"
            "推理模型可降低出题档位，或调高 config/models.yaml 的 budget 上限"
        )
    if not data:
        raise ContractError("出题模型返回空 JSON；检查 key、预算与端点")

    missing = [k for k in MODEL_FIELDS if k not in data]
    if missing:
        raise ContractError(f"出题输出缺字段：{missing}")

    # ID 由程序补，模型不生成 —— 防它自己编一个和本次不一致的
    item: dict[str, Any] = {
        "item_id": item_id,
        "spec_id": spec.get("spec_id"),
        **{k: data[k] for k in MODEL_FIELDS},
    }
    item = normalize_item_texts(item)

    # 结构校验用 B 的公共层；返回的是 warnings，不阻断
    for warning in validate_item(item):
        # a3 不碰 IO，把警告挂在 item 上交给 run.py 记录
        item.setdefault("_warnings", []).append(warning)

    # 指纹新颖度：只标不打回，判定权在 A5
    warns = _novelty_warning(item.get("fingerprint") or {})
    if warns:
        item["novelty_warning"] = warns

    item["_generation"] = {
        "round": round_no,
        "model": model,
        "feedback_used": bool(feedback),
        "textbook_excerpts": [x.get("kp_id") for x in (materials.get("textbook_excerpts") or [])],
        "exam_references": [x.get("fp_id") for x in (materials.get("exam_references") or [])],
    }
    return item
