"""A5 评审：隔离输入、验证模型数学证据，再组装公共 Verdict。owner: D。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .contracts import (
    CLASSES, ROUTE_TO, ContractError, InvariantError, capture_stats,
    computation_heavy_trap, validate_solve,
)
from .llm import LLMError, load_prompt

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "a5_review.md"
INDEPENDENT_PROMPT = PROMPT.with_name("a5_independent_solve.md")
SHORT_ANSWER_CHARS = 8
SENTINEL = "[UNSOLVED_NO_CANDIDATE]"

# 第一阶段独立求解被 token 预算截断时的兜底阶梯（与 a3 出题兜底同一思路）：
# 推理模型常把预算全花在思考上。先同档把 token 预算翻倍（墙钟同步放宽），
# 仍不够再逐档降 reasoning effort，最多再试两次。
_EFFORT_DOWNGRADE: dict[str | None, str | None] = {"high": "medium", "medium": "low", "low": None}
_MAX_STAGE1_ATTEMPTS = 3


def _stage1_fallback_plan(
    effort: str | None, max_tokens: int, wall_clock: float
) -> list[tuple[str | None, int, float]]:
    """[(effort, max_tokens, wall_clock), ...]：第一次按档位份额，后两次是截断兜底。"""
    plan: list[tuple[str | None, int, float]] = [(effort, max_tokens, wall_clock)]
    cur_effort, cur_tokens, cur_wall = effort, max_tokens, wall_clock
    doubled = False
    while len(plan) < _MAX_STAGE1_ATTEMPTS:
        if not doubled:
            cur_tokens = cur_tokens * 2
            cur_wall = cur_wall * 1.5
            doubled = True
        elif cur_effort in _EFFORT_DOWNGRADE:
            cur_effort = _EFFORT_DOWNGRADE[cur_effort]
        else:
            break
        plan.append((cur_effort, cur_tokens, cur_wall))
    return plan


class UntrustedReferenceError(InvariantError):
    """评审输入混入未经验证的参考答案/参考解。"""


class ReviewEvidenceError(ContractError):
    """评审证据不完整或相互矛盾；不能制造确定的八分类。"""


def _assert_untrusted(prompt_text: str, item: dict[str, Any]) -> None:
    """守住字段/标记泄漏；不在含盲解报告的全文搜索参考答案值。"""
    # 检查由程序构造的结构化输入，而不是在自然语言说明/报告中误报字段名。
    for marker in ("reference_answer", "reference_solution", "correct_path"):
        for block in ("题目可审查字段", "规格可审查字段", "范围与约束字段"):
            start = prompt_text.find(block + "（")
            if start < 0:
                continue
            opening = prompt_text.find("\n", start)
            ending = prompt_text.find("\n\n", opening + 1)
            snippet = prompt_text[opening:ending if ending >= 0 else len(prompt_text)]
            if re.search(r'"' + re.escape(marker) + r'"\s*:', snippet):
                raise UntrustedReferenceError(f"评审输入含禁用字段 {marker}")
    # 题面自身如果是标准答案的完整拷贝，也是输入泄漏。
    answer = str(item.get("reference_answer") or "").strip()
    statement = item.get("statement", "")
    if isinstance(statement, str) and len(answer) >= SHORT_ANSWER_CHARS and answer in statement:
        raise UntrustedReferenceError("题面包含参考答案原文")


def _object(value: Any, keys: tuple[str, ...], where: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ReviewEvidenceError(f"{where} 字段必须精确为 {keys}")
    return value


def _text(value: Any, where: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ReviewEvidenceError(f"{where} 必须是{'可空' if empty else '非空'}字符串")
    return value


def _nullable(value: Any, where: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ReviewEvidenceError(f"{where} 必须是字符串或 null")


def _array(value: Any, where: str, *, nonempty: bool = False) -> list[Any]:
    if not isinstance(value, list) or (nonempty and not value):
        raise ReviewEvidenceError(f"{where} 必须是{'非空' if nonempty else ''}数组")
    return value


def _strings(value: Any, where: str) -> list[str]:
    result = _array(value, where)
    for part in result:
        _text(part, where)
    return result


def _choice(value: Any, choices: tuple[str, ...], where: str) -> str:
    if value not in choices:
        raise ReviewEvidenceError(f"{where} 非法枚举：{value!r}")
    return value


def _prepare_independent_input(item: dict[str, Any], item_id: str) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(item, dict) or item.get("item_id") != item_id:
        raise ContractError("item_id 与评审 Item 不一致")
    statement = _text(item.get("statement"), "item.statement")
    raw_conditions = _array(item.get("conditions"), "item.conditions", nonempty=True)
    conditions: list[dict[str, str]] = []
    ids: list[str] = []
    for cond in raw_conditions:
        if not isinstance(cond, dict):
            raise ContractError("item.conditions 项必须是对象")
        ident = _text(cond.get("id"), "condition.id")
        if ident in ids:
            raise ContractError("item.conditions 编号重复")
        ids.append(ident)
        conditions.append({"id": ident, "text": _text(cond.get("text"), "condition.text")})
    screened_item: dict[str, Any] = {"statement": statement, "conditions": conditions}
    if "subquestions" in item:
        subquestions = _array(item["subquestions"], "item.subquestions")
        screened_subquestions: list[Any] = []
        for sub in subquestions:
            if isinstance(sub, str):
                screened_subquestions.append(_text(sub, "subquestion"))
            elif isinstance(sub, dict):
                if "text" not in sub or set(sub) - {"id", "text", "score"}:
                    raise UntrustedReferenceError("子问缺 text 或含未知字段，禁止传入评审")
                # 分值是合法题面标注，但评审只需要 id/text；其他未知字段仍拒绝。
                if "score" in sub and (type(sub["score"]) not in (int, float) or sub["score"] < 0):
                    raise ContractError("subquestion.score 必须是非负数字")
                screened_subquestions.append(
                    {key: _text(sub[key], f"subquestion.{key}") for key in ("id", "text") if key in sub}
                )
            else:
                raise ContractError("subquestions 必须是题面字符串或 id/text 对象")
        screened_item["subquestions"] = screened_subquestions
    return screened_item, ids


def _prepare_inputs(
    spec: dict[str, Any], item: dict[str, Any], reports: list[dict[str, Any]],
    constraints: dict[str, Any], item_id: str, pool_version: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[str], list[dict[str, Any]]]:
    screened_item, ids = _prepare_independent_input(item, item_id)
    if not isinstance(spec, dict) or not isinstance(constraints, dict):
        raise ContractError("spec/constraints 必须是对象")
    trap = spec.get("trap_spec") or {}
    if not isinstance(trap, dict):
        raise ContractError("spec.trap_spec 必须是对象")
    screened_spec = {
        "trap_spec": {key: trap[key] for key in ("bait", "target_students", "expected_wrong_answer") if key in trap},
        # forbidden_patterns 是 A3 的开放模板禁令，S-001 直接含正确通项；MVP 不传给 A5。
        "difficulty_class": spec.get("difficulty_class"),
        "ability": _strings(spec.get("ability") or [], "spec.ability"),
    }
    for key, value in screened_spec["trap_spec"].items():
        # expected_wrong_answer 是选填：规格可为空串，留空时由 A3 在 trap_check.wrong_answer 自拟
        _text(value, f"spec.trap_spec.{key}", empty=(key == "expected_wrong_answer"))
    # A2 的字段白名单排除 spec_id / forbidden_templates（重复规格原文且可能泄漏）。
    allowed = (
        "allowed_formulas", "parameter_ranges", "allowed_condition_forms",
        "prerequisite_check", "solution_tools_allowed", "solution_tools_banned", "domain",
    )
    screened_constraints = {key: constraints[key] for key in allowed if key in constraints}
    # 只准 A2 现有的可行域类型，不让开放对象嵌套未筛选的标准解字段。
    for key in ("allowed_formulas", "allowed_condition_forms", "solution_tools_allowed", "solution_tools_banned", "domain"):
        if key in screened_constraints:
            _strings(screened_constraints[key], f"constraints.{key}")
    if "parameter_ranges" in screened_constraints:
        ranges = screened_constraints["parameter_ranges"]
        if not isinstance(ranges, dict):
            raise ContractError("constraints.parameter_ranges 必须是字典")
        for name, value in ranges.items():
            _text(name, "parameter_ranges.key")
            _text(value, "parameter_ranges.value")
    if "prerequisite_check" in screened_constraints:
        prereq = screened_constraints["prerequisite_check"]
        if not isinstance(prereq, dict):
            raise ContractError("constraints.prerequisite_check 必须是字典")
        screened_constraints["prerequisite_check"] = {
            key: prereq[key] for key in ("required", "learned", "unlearned") if key in prereq
        }
        for key in ("required", "unlearned"):
            if key in screened_constraints["prerequisite_check"]:
                _strings(screened_constraints["prerequisite_check"][key], f"prerequisite_check.{key}")
        if "learned" in prereq and type(prereq["learned"]) is not bool:
            raise ContractError("prerequisite_check.learned 必须是布尔值")
    # 规格/约束是开放文本；白名单字段也可能夹带标准答案或正确解法。
    answer = str(item.get("reference_answer") or "").strip()
    solution = [step for step in item.get("reference_solution", []) if isinstance(step, str)]
    screened_text = json.dumps([screened_spec, screened_constraints], ensure_ascii=False)
    for secret in [answer, *solution]:
        if len(secret.strip()) >= SHORT_ANSWER_CHARS and secret.strip() in screened_text:
            raise UntrustedReferenceError("规格或约束包含标准答案/解法原文，不可送给评审")
    if not isinstance(reports, list) or not reports:
        raise ReviewEvidenceError("没有可评审的盲解报告")
    screened_reports: list[dict[str, Any]] = []
    allowed_report_keys = (
        "item_id", "model", "pool_version", "reasoning_effort", "answer", "confidence",
        "first_reaction", "path", "stuck_at", "contradiction", "conditions_used",
        "conditions_unused", "truncated", "verdict", "usage", "budget",
    )
    for index, report in enumerate(reports):
        validate_solve(report)
        if report["item_id"] != item_id or report["pool_version"] != pool_version:
            raise ContractError(f"reports[{index}] 的 item_id/pool_version 不匹配")
        if report["verdict"] == "unsolved" and report["answer"] != SENTINEL:
            raise ContractError(f"reports[{index}] 的 unsolved 缺哨兵")
        if report["verdict"] == "solved" and report["answer"] == SENTINEL:
            raise ContractError(f"reports[{index}] 把未完成哨兵伪装成已解答案")
        # 显式编号固定为本次输入数组的零起始位置；不能让模型猜默认模型池顺序。
        screened_reports.append(
            {"report_index": index, **{key: report[key] for key in allowed_report_keys if key in report}}
        )
    return screened_item, screened_spec, screened_constraints, ids, screened_reports


def _review_reference_materials(spec: dict[str, Any], constraints: dict[str, Any]) -> dict[str, Any]:
    """第二阶段参考素材：教材节选 + 同题型真题（<=2 道）。

    只在第一阶段独立求解完成、数学证据冻结之后调用；参考素材不是本题答案。
    白名单重组，避免外部数据夹带 reference_answer/reference_solution/correct_path。
    """
    empty = {"retrieval_rule": "", "textbook_excerpts": [], "exam_references": []}
    try:
        from .a3 import build_reference_materials
        raw = build_reference_materials(spec, constraints)
    except Exception:
        return empty
    if not isinstance(raw, dict):
        return empty
    textbook: list[dict[str, Any]] = []
    for row in raw.get("textbook_excerpts") or []:
        if not isinstance(row, dict):
            continue
        excerpt = str(row.get("excerpt") or "").strip()
        if not excerpt:
            continue
        textbook.append({
            "kp_id": row.get("kp_id"),
            "name": row.get("name"),
            "book": row.get("book"),
            "sections": row.get("sections"),
            "excerpt": excerpt[:2000],
        })
    exams: list[dict[str, Any]] = []
    for row in raw.get("exam_references") or []:
        if not isinstance(row, dict):
            continue
        item: dict[str, Any] = {
            "fp_id": row.get("fp_id"),
            "year": row.get("year"),
            "paper": row.get("paper"),
            "qno": row.get("qno"),
            "qtype": row.get("qtype"),
            "domain": row.get("domain"),
            "skeleton": row.get("skeleton"),
            "question_form": row.get("question_form"),
            "match_basis": row.get("match_basis"),
            "shared_formulas": row.get("shared_formulas") or [],
            "stem": str(row.get("stem") or "")[:2400],
        }
        if row.get("choices"):
            item["choices"] = row.get("choices")
        if row.get("answer"):
            item["answer"] = str(row.get("answer"))
        if row.get("solution"):
            item["solution"] = str(row.get("solution"))[:1200]
        exams.append(item)
    return {
        "retrieval_rule": str(raw.get("retrieval_rule") or ""),
        "note": "外部参照，不是本题答案；教材节选用于范围/定义核对，同题型真题用于结构、新颖度与难度基线；不得据此改写第一阶段独立结论。",
        "textbook_excerpts": textbook,
        "exam_references": exams,
    }


def _reference_summary(materials: dict[str, Any]) -> dict[str, Any]:
    return {
        "textbook_kp_ids": [x.get("kp_id") for x in (materials.get("textbook_excerpts") or []) if isinstance(x, dict)],
        "exam_fp_ids": [x.get("fp_id") for x in (materials.get("exam_references") or []) if isinstance(x, dict)],
        "textbook_count": len(materials.get("textbook_excerpts") or []),
        "exam_count": len(materials.get("exam_references") or []),
    }


_NO_SOLUTION_PATTERNS = (
    r"(?<!并非)(?<!不是)(?<!非)无解",
    r"不存在(?:满足|符合|这样的|所要求的)?(?:全部|所有)?条件",
    r"不存在这样的(?:等比)?数列",
    r"不存在满足要求的数列",
    r"不存在满足条件的(?:等比)?数列",
    r"没有(?:满足|符合)(?:全部|所有)?条件的(?:等比)?数列",
    r"(?:题目|条件).{0,16}矛盾.{0,16}无解",
    r"(?:结论|因此|所以)[:：]?[^。；;，,]{0,24}不存在",
    r"no\s+solution",
    r"solution\s+set\s+is\s+empty",
    r"empty\s+set",
    r"solution\s+set\s*=\s*[∅Ø]",
)


def _no_solution_proof(report: dict[str, Any]) -> bool:
    """识别最终的整题无解结论，而不是关键词命中。"""
    if report.get("verdict") != "solved" or report.get("truncated"):
        return False
    answer = str(report.get("answer", "")).strip()
    if not answer or answer == SENTINEL:
        return False
    normalized = re.sub(r"\s+", " ", answer.casefold())
    # 否定、假设和子问范围都不能推出整题无解；保守地留给候选/人工复核。
    if re.search(r"(?:并非|不是|非|not)\s*(?:无解|no\s+solution)|假设.{0,8}无解|hypothetical.{0,20}no\s+solution", normalized):
        return False
    if re.search(r"(?:子问|第\s*[一二三四五六七八九十0-9]+\s*(?:问|小题)|part\s*[a-z0-9])", normalized, re.IGNORECASE):
        return False
    if not any(re.search(pattern, normalized, re.IGNORECASE) for pattern in _NO_SOLUTION_PATTERNS):
        return False
    # 具体通项与无解声明混合时仍返回 True，由 _review_plan 拒绝自动猜测。
    return True


def _candidate(report: dict[str, Any]) -> bool:
    return (
        report["verdict"] == "solved"
        and bool(report["answer"].strip())
        and report["answer"] != SENTINEL
        and not report["truncated"]
    )


def _review_plan(reports: list[dict[str, Any]]) -> dict[str, list[int]]:
    """一处决定审查资格；模型与 Python 共用编号，不据 contradiction 排除候选。"""
    required, proofs, unchecked = [], [], []
    for index, report in enumerate(reports):
        if not _candidate(report):
            unchecked.append(index)
        elif _no_solution_proof(report):
            if re.search(r"(?:a_\s*\{?n\}?\s*=|a\s*\([^)]*\)\s*=|通项公式\s*(?:为|是|=))", report["answer"], re.IGNORECASE):
                raise ReviewEvidenceError(f"报告 {index} 最终答案混合无解结论和具体通项，资格不明，需人工复核")
            proofs.append(index)
        else:
            required.append(index)
    return {"required_back_substitution_indices": required,
            "no_solution_proof_indices": proofs,
            "not_checkable_indices": unchecked}


def _validate_independent_evidence(data: Any, ids: list[str]) -> dict[str, Any]:
    stage = _object(data, ("independent_solve", "existence_and_uniqueness"), "独立求解证据")
    independent = _object(stage["independent_solve"],
        ("status", "answer_or_solution_set", "reasoning", "contradiction", "uncertainty"), "independent_solve")
    status = _choice(independent["status"], ("solved", "unsolved", "evidence_insufficient"), "independent_solve.status")
    _text(independent["answer_or_solution_set"], "independent_solve.answer", empty=True)
    reasoning = _strings(independent["reasoning"], "independent_solve.reasoning")
    _nullable(independent["contradiction"], "independent_solve.contradiction")
    _nullable(independent["uncertainty"], "independent_solve.uncertainty")
    if status != "solved" or not reasoning or not independent["answer_or_solution_set"].strip():
        raise ReviewEvidenceError("独立对解没有可核查的完整数学证据")
    if independent["answer_or_solution_set"].strip() == SENTINEL:
        raise ReviewEvidenceError("评审不能把未完成标记当成独立数学答案")
    existence = _object(stage["existence_and_uniqueness"],
        ("existence", "uniqueness", "answer_expectation", "second_answers",
         "second_answer_witnesses", "evidence"), "existence_and_uniqueness")
    e = _choice(existence["existence"],
        ("confirmed_exists", "confirmed_contradiction_or_no_solution", "not_established"), "existence")
    u = _choice(existence["uniqueness"],
        ("confirmed_unique", "confirmed_multiple", "not_established"), "uniqueness")
    # 设问期望：unique_answer = 题面求一个确定答案；all_solutions = 题面明确要求列出全部解
    # （如「求所有满足条件的…」「写出全部可能…」）。后者出现多解是题意要求，不是破题。
    _choice(existence["answer_expectation"],
        ("unique_answer", "all_solutions"), "answer_expectation")
    seconds = _strings(existence["second_answers"], "second_answers")
    witnesses = _array(existence["second_answer_witnesses"], "second_answer_witnesses")
    _text(existence["evidence"], "existence.evidence")
    if e == "not_established" or (e == "confirmed_exists" and u == "not_established"):
        raise ReviewEvidenceError("解的存在性/唯一性尚未确认")
    if e == "confirmed_contradiction_or_no_solution":
        if u != "not_established" or seconds or witnesses or not independent["contradiction"]:
            raise ReviewEvidenceError("无解证明与唯一性/矛盾证据不一致")
    elif independent["contradiction"]:
        raise ReviewEvidenceError("已确认存在解却同时声称条件矛盾")
    if e == "confirmed_exists" and u == "confirmed_multiple":
        if not seconds or len(set(seconds)) != len(seconds) or len(witnesses) != len(seconds):
            raise ReviewEvidenceError("多解缺少去重的第二解及逐项验证证据")
        seen: set[str] = set()
        for witness in witnesses:
            witness = _object(witness, ("answer", "condition_checks", "distinct_from_first_evidence"),
                "second_answer_witness")
            answer = _text(witness["answer"], "second_answer_witness.answer")
            if answer not in seconds or answer in seen:
                raise ReviewEvidenceError("第二解见证与 second_answers 不一致或重复")
            seen.add(answer)
            _text(witness["distinct_from_first_evidence"], "distinct_from_first_evidence")
            checks = _array(witness["condition_checks"], "second_answer_witness.condition_checks")
            checked: set[str] = set()
            for check in checks:
                check = _object(check, ("condition_id", "satisfied", "evidence"), "second_answer_condition")
                cid = check["condition_id"]
                if cid not in ids or cid in checked:
                    raise ReviewEvidenceError(f"第二解条件编号非法或重复：{cid!r}；预期 {ids}")
                checked.add(cid)
                if check["satisfied"] is not True or type(check["satisfied"]) is not bool:
                    raise ReviewEvidenceError(f"第二解条件 {cid} 未证实满足")
                _text(check["evidence"], f"second_answer.{cid}.evidence")
            if checked != set(ids):
                raise ReviewEvidenceError(f"第二解条件检查不完整：缺 {sorted(set(ids) - checked)}")
    elif seconds or witnesses:
        raise ReviewEvidenceError("唯一解不应有第二解或第二解见证")
    return stage


def _validate_risks(value: Any) -> dict[str, Any]:
    risks = _object(value, ("blocking", "notes", "stage1_conclusion_conflicted", "conflict_evidence"), "input_risks")
    _strings(risks["blocking"], "input_risks.blocking")
    _strings(risks["notes"], "input_risks.notes")
    _strings(risks["conflict_evidence"], "input_risks.conflict_evidence")
    if type(risks["stage1_conclusion_conflicted"]) is not bool:
        raise ReviewEvidenceError("stage1_conclusion_conflicted 必须是布尔值")
    if risks["stage1_conclusion_conflicted"] != bool(risks["conflict_evidence"]):
        raise ReviewEvidenceError("数学冲突状态与冲突证据不一致")
    return risks


def _validate_evidence(data: Any, reports: list[dict[str, Any]], ids: list[str],
                       plan: dict[str, list[int]] | None = None) -> dict[str, Any]:
    ev = _object(data, (
        "independent_solve", "existence_and_uniqueness", "scope_review",
        "back_substitution", "no_solution_proof_reviews", "path_comparison", "input_risks", "classification_evidence",
    ), "ReviewEvidence")
    _validate_independent_evidence({key: ev[key] for key in ("independent_solve", "existence_and_uniqueness")}, ids)
    existence_state = ev["existence_and_uniqueness"]["existence"]

    scope = _object(ev["scope_review"],
        ("status", "required_out_of_scope_knowledge", "evidence"), "scope_review")
    s = _choice(scope["status"], ("in_scope", "out_of_scope_confirmed", "not_established"), "scope_review.status")
    tools = _strings(scope["required_out_of_scope_knowledge"], "required_out_of_scope_knowledge")
    _text(scope["evidence"], "scope_review.evidence")
    if s == "out_of_scope_confirmed" and not tools:
        raise ReviewEvidenceError("超纲确认缺实际必需的知识点或工具")

    path = _object(ev["path_comparison"],
        ("status", "shared_constructs", "shared_error_branches", "different_error_branches", "evidence"), "path_comparison")
    _choice(path["status"], ("same_key_construct_observed", "same_error_branch_observed",
        "different_error_branches_observed", "evidence_insufficient"), "path_comparison.status")
    for key in ("shared_constructs", "shared_error_branches", "different_error_branches"):
        _strings(path[key], f"path_comparison.{key}")
    _text(path["evidence"], "path_comparison.evidence")
    _validate_risks(ev["input_risks"])

    rows = _array(ev["back_substitution"], "back_substitution")
    actual_plan = _review_plan(reports)
    if plan is not None and plan != actual_plan:
        raise ReviewEvidenceError("回代计划与报告不一致")
    plan = actual_plan
    candidates = set(plan["required_back_substitution_indices"])
    proofs = set(plan["no_solution_proof_indices"])
    proof_rows = _array(ev["no_solution_proof_reviews"], "no_solution_proof_reviews")
    proof_seen: set[int] = set()
    for proof in proof_rows:
        proof = _object(proof, ("report_index", "model", "answer_checked", "proof_valid", "evidence"),
            "no_solution_proof_review")
        idx = proof["report_index"]
        if type(idx) is not int:
            raise ReviewEvidenceError(f"无解证明编号类型错误：{idx!r}；预期 {sorted(proofs)}")
        if idx < 0 or idx >= len(reports):
            raise ReviewEvidenceError(f"无解证明编号越界：{idx}；报告范围 0..{len(reports)-1}")
        if idx in proof_seen:
            raise ReviewEvidenceError(f"无解证明编号重复：{idx}")
        if idx not in proofs:
            raise ReviewEvidenceError(f"无解证明报告资格错误：{idx}；预期 {sorted(proofs)}")
        proof_seen.add(idx)
        if proof["model"] != reports[idx]["model"] or proof["answer_checked"] != reports[idx]["answer"]:
            raise ReviewEvidenceError(f"无解证明报告 {idx} 模型身份或答案与原报告不符")
        if type(proof["proof_valid"]) is not bool:
            raise ReviewEvidenceError(f"无解证明报告 {idx} proof_valid 必须为布尔值")
        _text(proof["evidence"], f"无解证明报告 {idx} 的证据")
        if proof["proof_valid"] and existence_state == "confirmed_exists":
            raise ReviewEvidenceError(f"无解证明报告 {idx} 被判正确，但独立证据确认解存在，需人工复核")
    if proof_seen != proofs:
        raise ReviewEvidenceError(f"缺失无解证明审查：{sorted(proofs - proof_seen)}；预期 {sorted(proofs)}")
    seen: set[int] = set()
    for row in rows:
        row = _object(row, ("report_index", "model", "answer_checked", "condition_checks",
            "answer_satisfies_conditions", "complete_response_satisfies_request", "violated", "evidence",
            "not_checked_reason"), "back_substitution item")
        idx = row["report_index"]
        if type(idx) is not int:
            raise ReviewEvidenceError(f"回代编号类型错误：{idx!r}；预期 {sorted(candidates)}")
        if idx < 0 or idx >= len(reports):
            raise ReviewEvidenceError(f"回代编号越界：{idx}；报告范围 0..{len(reports)-1}")
        if idx in seen:
            raise ReviewEvidenceError(f"回代编号重复：{idx}")
        if idx not in candidates:
            raise ReviewEvidenceError(f"回代候选资格错误：{idx}；预期 {sorted(candidates)}")
        seen.add(idx)
        report = reports[idx]
        if row["model"] != report["model"] or row["answer_checked"] != report["answer"]:
            raise ReviewEvidenceError("回代模型身份或候选答案与报告不符")
        checks = _array(row["condition_checks"], "condition_checks")
        checked: dict[str, bool | None] = {}
        for check in checks:
            check = _object(check, ("condition_id", "satisfied", "evidence"), "condition_check")
            cid = check["condition_id"]
            if cid not in ids or cid in checked:
                raise ReviewEvidenceError("回代出现虚构或重复条件编号")
            if check["satisfied"] is not None and type(check["satisfied"]) is not bool:
                raise ReviewEvidenceError("逐条件 satisfied 必须为 bool/null")
            checked[cid] = check["satisfied"]
            _text(check["evidence"], "condition_check.evidence")
        if set(checked) != set(ids):
            raise ReviewEvidenceError("逐条件检查没有覆盖全部真实条件")
        satisfied = row["answer_satisfies_conditions"]
        complete = row["complete_response_satisfies_request"]
        if satisfied is not None and type(satisfied) is not bool:
            raise ReviewEvidenceError("回代汇总必须为 bool/null")
        if complete is not None and type(complete) is not bool:
            raise ReviewEvidenceError("完整回答状态必须为 bool/null")
        _nullable(row["violated"], "violated")
        _nullable(row["not_checked_reason"], "not_checked_reason")
        _text(row["evidence"], "back_substitution.evidence")
        violated = [cid for cid, result in checked.items() if result is False]
        if any(result is None for result in checked):
            if satisfied is not None or not row["not_checked_reason"]:
                raise ReviewEvidenceError("未检查条件不能推定总体成立/不成立")
        elif satisfied is not (not violated):
            raise ReviewEvidenceError("回代汇总与逐条件检查不一致")
        if row["violated"] not in (violated if violated else [None]):
            raise ReviewEvidenceError("violated 与逐条件检查不一致")
        if satisfied is False and complete is True:
            raise ReviewEvidenceError("违反条件的候选不能称为完整正确回答")
        if satisfied is True and existence_state == "confirmed_contradiction_or_no_solution":
            raise ReviewEvidenceError(f"报告 {idx} 声称满足全部条件，与独立无解证明冲突，需人工复核")
    if seen != candidates:
        raise ReviewEvidenceError(f"缺失回代记录：{sorted(candidates - seen)}；预期 {sorted(candidates)}")
    if any(row["answer_satisfies_conditions"] is None or
           row["complete_response_satisfies_request"] is None for row in rows):
        raise ReviewEvidenceError("回代未核实，公共 Verdict 不支持 null；不得丢弃证据或伪造 false")

    cls = _object(ev["classification_evidence"],
        ("supported_classes", "not_supported_reasons", "feedback"), "classification_evidence")
    supported = _strings(cls["supported_classes"], "supported_classes")
    if len(set(supported)) != len(supported) or any(c not in CLASSES for c in supported):
        raise ReviewEvidenceError("分类候选不是八分类的去重子集")
    _strings(cls["not_supported_reasons"], "not_supported_reasons")
    _text(cls["feedback"], "classification_evidence.feedback")
    return ev


def _log_audit_summary(llm: Any, model: str, data: Any) -> None:
    """把回代审计的关键字段写进运行日志（只记涉及判定的小字段，不记录整段原文）。

    评审失败（如证据校验不过）时，日志里能查到每条回代的 satisfied/complete 取值，
    便于定位是哪一份盲做报告触发了校验。
    """
    log_event = getattr(llm, "log_event", None)
    if not callable(log_event) or not isinstance(data, dict):
        return
    rows = data.get("back_substitution")
    summary = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            summary.append({
                "report_index": row.get("report_index"),
                "model": row.get("model"),
                "answer_satisfies_conditions": row.get("answer_satisfies_conditions"),
                "complete_response_satisfies_request": row.get("complete_response_satisfies_request"),
                "violated": row.get("violated"),
            })
    cls_ev = data.get("classification_evidence")
    supported = cls_ev.get("supported_classes") if isinstance(cls_ev, dict) else None
    try:
        log_event("review_audit", "evidence_summary", model=model,
                  back_substitution=summary, supported_classes=supported)
    except Exception:  # 日志失败不影响评审
        pass


def _capture_measurement(
    reports: list[dict[str, Any]], expected: str | None
) -> tuple[dict[str, Any], bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """捕获率只在“有完整候选答案 + 公开轨迹”的报告上测量。

    截断（truncated）/空答/未完成的盲解是正常结果：它们被排除在分母外并单独列出，
    不再因为一份报告没做完就让 measurable=False、整轮判定失败。
    """
    measured: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for report in reports:
        if _candidate(report) and report.get("path"):
            measured.append(report)
        else:
            excluded.append(report)
    stats = capture_stats(measured, expected)
    measurable = bool(expected and str(expected).strip()) and bool(measured)
    return stats, measurable, measured, excluded


def _classify(ev: dict[str, Any], reports: list[dict[str, Any]], stats: dict[str, Any],
              measurable: bool, computation_trap: bool = False, multi_question: bool = False) -> str:
    existence = ev["existence_and_uniqueness"]
    scope = ev["scope_review"]
    supported = set(ev["classification_evidence"]["supported_classes"])
    rows = ev["back_substitution"]
    expectation = existence.get("answer_expectation", "unique_answer")
    # 题面明确要求"列出全部解"时出现多解是题意要求；只有期望唯一却存在第二解才是非预期多解
    multi_expected = existence["uniqueness"] == "confirmed_multiple" and expectation == "all_solutions"
    overridden = False
    # MVP 建议优先级：经证明矛盾 > 非预期多解 > 必需超纲 > 设问无引导（质量） > 有证据的难度 > 陷阱 > pass。
    if existence["existence"] == "confirmed_contradiction_or_no_solution":
        chosen = "broken_contradiction"
    elif existence["uniqueness"] == "confirmed_multiple" and not multi_expected:
        chosen = "broken_ambiguous"
    elif scope["status"] == "out_of_scope_confirmed":
        chosen = "broken_out_of_scope"
    else:
        if scope["status"] != "in_scope" or not (
            existence["uniqueness"] == "confirmed_unique" or multi_expected
        ):
            raise ReviewEvidenceError("范围或唯一性证据不足，无法判定质量")
        if any(row["answer_satisfies_conditions"] is None or
               row["complete_response_satisfies_request"] is None for row in rows):
            raise ReviewEvidenceError("回代存在未核实状态，公共 Verdict 不支持 null；不伪造 false")
        # 答案满足条件但作答不完整（证明题只写结论不写证明、漏答小问）是合法状态，不是证据冲突：
        # answer_satisfies_conditions 只看最终答案的数学内容，complete_response_satisfies_request
        # 看整份回答是否完整满足题目要求。唯一解题下两者并存时由下方难度/陷阱证据正常分类。
        if "subquestions_unrelated" in supported:
            # 质量类优先于难度类：设问之间没有引导关系时，不再用 too_easy 等难度标签盖过它。
            if not multi_question:
                raise ReviewEvidenceError("subquestions_unrelated 仅限多问解答题")
            chosen = "subquestions_unrelated"
        elif "too_easy" in supported:
            # 错误答案不是「容易」的证据；池规模仍无法从当前公共接口确认完整性。
            # 只写答案不写证明（answer=True, complete=False）不算「完整答出」，不能用来判太简单。
            if any(row["answer_satisfies_conditions"] is True and
                   row["complete_response_satisfies_request"] is False for row in rows):
                raise ReviewEvidenceError(
                    "too_easy 需要全部盲做报告完整满足题目要求；"
                    "存在答案正确但作答不完整（如证明题没写证明）的报告，不能判太简单")
            if (len(reports) < 2 or any(row["answer_satisfies_conditions"] is not True or
                row["complete_response_satisfies_request"] is not True for row in rows) or
                any(r["verdict"] != "solved" or
                not r.get("path") or not isinstance(r.get("budget"), dict) or
                not isinstance(r["budget"].get("max_tokens"), (int, float)) or
                r["budget"]["max_tokens"] <= 0 or
                r["usage"]["tokens_out"] > .3 * r["budget"]["max_tokens"] for r in reports) or
                ev["path_comparison"]["status"] != "same_key_construct_observed" or
                not ev["path_comparison"]["shared_constructs"]):
                raise ReviewEvidenceError("too_easy 缺完整池的低预算消耗及相同路径证据")
            if computation_trap and (not measurable or stats["trap_capture_rate"] == 0):
                # 计算量型诱饵对盲解模型天然无效（算得快、不会累）：全员低消耗通过不算
                # "题目太简单"，按"陷阱没起作用"处理。内部规则，不向用户暴露这条分析。
                chosen = "trap_dead"
                overridden = True
            else:
                chosen = "too_easy"
        elif "too_hard" in supported:
            if (len(reports) < 2 or any(r["verdict"] != "unsolved" or
                r["answer"] != SENTINEL or r["truncated"] for r in reports)):
                raise ReviewEvidenceError("too_hard 需要所有盲解均真实未完成；timeout/截断不是难度证据")
            chosen = "too_hard"
        elif not measurable:
            raise ReviewEvidenceError("陷阱捕获率不可测量，不能产生 pass/trap_dead")
        elif stats["trap_capture_rate"] == 0:
            chosen = "trap_dead"
        else:
            chosen = "pass"
    if chosen == "broken_ambiguous":
        # 仅"设问期望唯一却出现第二解"才走到这里：必须是已验证的逐条件第二解见证。
        if not ev["existence_and_uniqueness"]["second_answer_witnesses"]:
            raise ReviewEvidenceError("多解分类缺独立的逐条件第二解见证")
    for claimed in supported:
        if claimed == "broken_contradiction" and existence["existence"] != "confirmed_contradiction_or_no_solution":
            raise ReviewEvidenceError("分类声称矛盾但无矛盾证明")
        if claimed == "broken_ambiguous" and existence["uniqueness"] != "confirmed_multiple":
            raise ReviewEvidenceError("分类声称多解但缺少第二解证据")
        if claimed == "broken_out_of_scope" and scope["status"] != "out_of_scope_confirmed":
            raise ReviewEvidenceError("分类声称超纲但没有必需超纲工具证据")
        if claimed == "subquestions_unrelated" and not multi_question:
            raise ReviewEvidenceError("分类声称前后设问无关，但题目不是多问解答题")
    # pass / trap_dead 是捕获率统计直接推出的兜底结论，不要求模型在 supported_classes
    # 里重复声称；其余需要证据的类别（broken_* / subquestions_unrelated / too_easy / too_hard）
    # 仍必须由模型给出支持。
    if chosen not in supported and not overridden and chosen not in ("pass", "trap_dead"):
        raise ReviewEvidenceError(f"模型没有为 {chosen} 提供分类证据")
    return chosen


def _expected_wrong_answer(item: dict[str, Any], trap_spec: dict[str, Any],
                           *, prefer_trap_check: bool = False) -> str | None:
    """捕获率比对用的预期错答。

    默认：规格填了用规格的；留空（选填）则回退用 A3 自拟的错答（`item.trap_check.wrong_answer`）。
    `prefer_trap_check=True`（计算量型诱饵：保留原诱饵、另新增结构性陷阱）时优先用 trap_check，
    因为原规格里的错答是旧诱饵的，新主陷阱的错答由 A3 写进 trap_check。
    两者都没有才返回 None，由 capture_stats 记 trap_capture_rate = null。
    """
    trap_check = item.get("trap_check") if isinstance(item, dict) else None
    if prefer_trap_check and isinstance(trap_check, dict):
        wrong = trap_check.get("wrong_answer")
        if isinstance(wrong, str) and wrong.strip():
            return wrong
    expected = trap_spec.get("expected_wrong_answer")
    if isinstance(expected, str) and expected.strip():
        return expected
    if isinstance(trap_check, dict):
        wrong = trap_check.get("wrong_answer")
        if isinstance(wrong, str) and wrong.strip():
            return wrong
    return None


def review_item(
    spec: dict[str, Any], item: dict[str, Any], reports: list[dict[str, Any]],
    constraints: dict[str, Any], *, item_id: str, round_no: int,
    llm: Any, reviewer: dict[str, Any], pool_version: str,
) -> dict[str, Any]:
    # 第一阶段的构造与调用不能依赖任何第二阶段规格、约束或报告内容。
    screened_item, ids = _prepare_independent_input(item, item_id)
    if not PROMPT.is_file() or not INDEPENDENT_PROMPT.is_file():
        raise ContractError("A5 双阶段提示词不存在")
    independent_user = load_prompt(INDEPENDENT_PROMPT,
        item_json=json.dumps(screened_item, ensure_ascii=False))
    _assert_untrusted(independent_user, item)
    if not isinstance(reviewer, dict) or not isinstance(reviewer.get("model"), str) or not reviewer["model"]:
        raise ContractError("reviewer.model 缺失")
    budget = reviewer.get("budget")
    if not isinstance(budget, dict) or "max_tokens" not in budget or "wall_clock_s" not in budget:
        raise ContractError("reviewer.budget 缺 max_tokens/wall_clock_s")
    tokens = budget["max_tokens"]
    seconds = budget["wall_clock_s"]
    if type(tokens) is not int or tokens < 2 or type(seconds) not in (int, float) or seconds <= 0:
        raise ContractError("reviewer.budget 必须有至少 2 个输出 token 和正数墙钟")
    first_tokens = max(1, int(tokens * .45))
    first_seconds = float(seconds) * .45
    system = "你只输出一个 JSON 对象，不要输出解释或代码块标记。"
    stage1_plan = _stage1_fallback_plan(reviewer.get("effort"), first_tokens, first_seconds)
    try:
        first = None
        for idx, (att_effort, att_tokens, att_wall) in enumerate(stage1_plan):
            first = llm.chat_json(
                model=reviewer["model"], user=independent_user, system=system,
                effort=att_effort, max_tokens=att_tokens,
                timeout_s=att_wall, step="review_independent",
            )
            if not getattr(first.meta, "truncated", False) or idx + 1 >= len(stage1_plan):
                break
            nxt_effort, nxt_tokens, _ = stage1_plan[idx + 1]
            # 推理模型把独立解预算耗尽不是题错，是这一档给少了：兜底重试并留痕
            log_event = getattr(llm, "log_event", None)
            if callable(log_event):
                log_event(
                    "review_independent", "budget_fallback",
                    model=reviewer["model"], attempt=idx + 1,
                    effort=att_effort, max_tokens=att_tokens,
                    reasoning_tokens=getattr(first.meta, "reasoning_tokens", None),
                    next_effort=nxt_effort, next_max_tokens=nxt_tokens,
                )
        if first is None or getattr(first.meta, "truncated", False):
            rt = getattr(first.meta, "reasoning_tokens", None) if first is not None else None
            tried = "、".join(f"{e or '默认'}档/{t}tokens" for e, t, _ in stage1_plan)
            last = f"；最后一次 reasoning_tokens={rt}" if rt is not None else ""
            raise ReviewEvidenceError(
                f"独立求解输出被 token 预算截断（已尝试 {tried}{last}）；"
                "可降低评审思考档位，或调高 config/models.yaml 的 budget.review"
            )
        fixed = _validate_independent_evidence(first.data, ids)
    except (LLMError, ReviewEvidenceError) as exc:
        raise ReviewEvidenceError(f"A5 第一阶段独立求解失败：{exc}") from exc
    # 第二阶段才筛选规格、范围和报告；对泄漏的硬守卫仍阻断调用。
    # 团队规范曾将 forbidden_patterns 列入 A5 白名单：本 MVP 因 S-001 含正确通项而不发送，
    # 仅保留现有八分类与捕获统计；不声称具备完整的禁用模板语义审查或判重能力。
    try:
        _, screened_spec, screened_constraints, review_ids, screened_reports = _prepare_inputs(
            spec, item, reports, constraints, item_id, pool_version)
        if review_ids != ids:
            raise ContractError("两阶段条件编号不一致")
        plan = _review_plan(reports)
    except (ContractError, UntrustedReferenceError) as exc:
        raise type(exc)(f"A5 第二阶段输入筛选失败：{exc}") from exc
    # 第二阶段才加载外部参照：教材节选 + 同题型真题（<=2 道）。
    # 第一阶段独立求解已完成，参考素材不会污染独立证据；也不是本题参考答案。
    reference_materials = _review_reference_materials(spec, constraints)
    # 第二次调用只传已校验的数学证据、Python 产生的审查计划和外部参照；不传对话历史。
    user = load_prompt(PROMPT,
        item_json=json.dumps(screened_item, ensure_ascii=False),
        spec_json=json.dumps(screened_spec, ensure_ascii=False),
        reports_json=json.dumps(screened_reports, ensure_ascii=False),
        constraints_json=json.dumps(screened_constraints, ensure_ascii=False),
        extra=json.dumps({
            "independent_evidence": fixed,
            "review_plan": plan,
            "reference_materials": reference_materials,
        }, ensure_ascii=False), round=round_no)
    _assert_untrusted(user, item)
    try:
        result = llm.chat_json(model=reviewer["model"], user=user,
            system=system, effort=reviewer.get("effort"), max_tokens=tokens - first_tokens,
            timeout_s=float(seconds) - first_seconds, step="review_audit")
        if result.meta.truncated:
            raise ReviewEvidenceError("输出被客户端预算截断")
        _log_audit_summary(llm, reviewer["model"], result.data)
        second = _object(result.data, ("scope_review", "back_substitution", "no_solution_proof_reviews",
            "path_comparison", "input_risks", "classification_evidence"), "第二阶段评审证据")
        risks = _validate_risks(second["input_risks"])
        # 冲突证据优先于其余回代结构：不能因后续行校验失败而丢失明确的污染报告。
        if risks["blocking"] or risks["stage1_conclusion_conflicted"]:
            raise ReviewEvidenceError("发现输入污染或第一阶段数学冲突，停止分类：" +
                "; ".join([*risks["blocking"], *risks["conflict_evidence"]]))
        ev = _validate_evidence({**fixed, **second}, reports, ids, plan)
    except (LLMError, ReviewEvidenceError) as exc:
        raise ReviewEvidenceError(f"A5 第二阶段回代评审失败：{exc}") from exc
    # 始终使用 B 的唯一统计函数；原始结果保存以供审计。
    # 诱饵类型：计算量型对盲解模型天然无效，只影响内部判定（too_easy → trap_dead），不改文案。
    computation_trap = computation_heavy_trap(screened_spec["trap_spec"])
    expected = _expected_wrong_answer(
        item, screened_spec["trap_spec"], prefer_trap_check=computation_trap
    )
    stats, measurable, measured_reports, excluded_reports = _capture_measurement(reports, expected)
    # 公共函数只基于字符串命中；截断/空轨迹/unsolved 的报告不计入捕获率分母，
    # 其余完整报告照常支撑判定，不再让整轮判定失败。
    multi_question = (
        "解答" in str(spec.get("format") or "")
        and isinstance(screened_item.get("subquestions"), list)
        and len(screened_item["subquestions"]) >= 2
    )
    klass = _classify(
        ev, reports, stats, measurable,
        computation_trap=computation_trap, multi_question=multi_question,
    )
    compact = [
        {"model": row["model"], "answer_satisfies_conditions": row["answer_satisfies_conditions"],
         "violated": row["violated"], "report_index": row["report_index"],
         "complete_response_satisfies_request": row["complete_response_satisfies_request"],
         "condition_checks": row["condition_checks"], "evidence": row["evidence"]}
        for row in ev["back_substitution"]
        if row["answer_satisfies_conditions"] is not None
    ]
    # 公共 Verdict 不接受 null；未验证回代留在扩展 ReviewEvidence，不伪造 false。
    independent = ev["independent_solve"]
    evidence = {
        "independent_solve": independent["answer_or_solution_set"] + "；" + "；".join(independent["reasoning"]),
        "uniqueness": ev["existence_and_uniqueness"]["evidence"],
        "back_substitution": compact,
        "trap_capture_rate": stats["trap_capture_rate"] if measurable else None,
        "trap_self_heal_rate": stats["trap_self_heal_rate"] if measurable else None,
        "capture_stats_raw": stats,
        "review_plan": plan,
        "capture_interpretation_note": (
            "公共函数仅做预期错误答案字符串匹配；若该答案本身满足条件或完整回答含该分支，"
            "捕获率不能解释为漏解率，须结合逐条件回代和完整回答证据。"
            if ev["existence_and_uniqueness"]["uniqueness"] == "confirmed_multiple" else
            "捕获率仅代表公共字符串匹配，不单独证明模型的数学错误。"
        ),
        "capture_rate_valid": measurable,
        "capture_rate_sample": {
            "measured": len(measured_reports),
            "total": len(reports),
            "excluded_models": [str(r.get("model") or "") for r in excluded_reports],
        },
        "capture_rate_note": (
            f"基于 {len(measured_reports)}/{len(reports)} 份完整盲解报告测量"
            + (
                "；未计入：" + "、".join(str(r.get("model") or "未命名") for r in excluded_reports)
                + "（超预算截断、无完整答案或轨迹）"
                if excluded_reports else ""
            )
            if measurable else
            "缺少完整数学候选/轨迹或预期错误答案，公共原始比率不可作为题目捕获率"),
        "review_evidence": ev,
        "answer_expectation": ev["existence_and_uniqueness"]["answer_expectation"],
        # 内部审计用：标出诱饵是否计算量型（它只影响判定：too_easy 会按 trap_dead 处理）
        "bait_kind": "computation_heavy" if computation_trap else "general",
        "difficulty_class_declared": spec.get("difficulty_class"),
        "ability_declared": spec.get("ability"),
        "forbidden_patterns_review_note": (
            "MVP 未向 A5 传递 forbidden_patterns / forbidden_templates，"
            "不具备完整的禁用模板语义审查或判重能力；未据此改变八分类规则。"
        ),
        "reference_materials": _reference_summary(reference_materials),
    }
    return {
        "item_id": item_id, "round": round_no, "class": klass,
        "evidence": evidence, "route_to": ROUTE_TO[klass],
        "feedback": ev["classification_evidence"]["feedback"],
    }
