"""A4 盲解模块。owner: D。

只把题面送给每个独立解题模型；不读写文件，落盘由 run.py 完成。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

from .contracts import ContractError, InvariantError, SOLVE_VERDICTS, validate_solve
from .llm import LLMError, LLMTimeout, load_prompt

ROOT = Path(__file__).resolve().parent.parent
PROMPT = ROOT / "prompts" / "a4_solve.md"

# A4 模型原始 JSON 的字段。程序字段由 solve_blind 统一补入，模型不得自报。
MODEL_FIELDS = frozenset(
    {
        "answer",
        "confidence",
        "first_reaction",
        "path",
        "stuck_at",
        "contradiction",
        "conditions_used",
        "conditions_unused",
        "verdict",
    }
)
MODEL_CONFIDENCES = frozenset({"high", "medium", "low"})
UNSOLVED_SENTINEL = "[UNSOLVED_NO_CANDIDATE]"

FORBIDDEN_KEYS = frozenset(
    {
        "spec",
        "spec_id",
        "reference_answer",
        "reference_solution",
        "trap_spec",
        "conditions",
        "forbidden_patterns",
    }
)


class BlindLeakError(InvariantError):
    """盲解入参里出现了不该出现的字段。这不是警告，是实验作废。"""


class ModelOutputError(LLMError):
    """模型回复虽然可传输，但不符合 A4 原始输出协议。"""


def _assert_blind(payload: str | dict[str, Any]) -> str:
    """守住「只能拿到题面」这条线。"""
    if isinstance(payload, str):
        if not payload.strip():
            raise BlindLeakError("题面为空")
        return payload
    if not isinstance(payload, dict):
        raise BlindLeakError(f"盲解入参只能是 str 或 dict，实际是 {type(payload).__name__}")
    hit = FORBIDDEN_KEYS & set(payload)
    if hit:
        raise BlindLeakError(f"盲解入参含 {sorted(hit)}，本次实验作废")
    statement = payload.get("statement")
    if not isinstance(statement, str) or not statement.strip():
        raise BlindLeakError("入参 dict 里没有可用的 statement")
    return statement


def _require_nonempty_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ModelOutputError(f"A4 模型输出 {key} 必须是非空字符串")
    return value


def _require_nullable_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise ModelOutputError(f"A4 模型输出 {key} 必须是字符串或 null")
    return value


def _require_str_list(data: Mapping[str, Any], key: str) -> list[str]:
    value = data.get(key)
    if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
        raise ModelOutputError(f"A4 模型输出 {key} 必须是字符串数组")
    return list(value)


def _validate_model_report(data: Any) -> dict[str, Any]:
    """验证模型原始 A4 JSON，不让模型越权提供程序层字段。"""
    if not isinstance(data, Mapping):
        raise ModelOutputError(f"A4 模型输出必须是 JSON 对象，实际是 {type(data).__name__}")

    keys = set(data)
    missing = MODEL_FIELDS - keys
    extra = keys - MODEL_FIELDS
    if missing:
        raise ModelOutputError(f"A4 模型输出缺字段：{sorted(missing)}")
    if extra:
        raise ModelOutputError(f"A4 模型输出含未允许字段：{sorted(extra)}")

    answer = _require_nonempty_str(data, "answer")
    confidence = _require_nonempty_str(data, "confidence")
    if confidence not in MODEL_CONFIDENCES:
        raise ModelOutputError(f"A4 模型输出 confidence 必须是 {sorted(MODEL_CONFIDENCES)} 之一")
    verdict = _require_nonempty_str(data, "verdict")
    if verdict not in SOLVE_VERDICTS:
        raise ModelOutputError(f"A4 模型输出 verdict 必须是 {list(SOLVE_VERDICTS)} 之一")
    if verdict == "timeout":
        raise ModelOutputError("A4 模型不得自行输出 timeout；timeout 只由程序层形成")

    report = {
        "answer": answer,
        "confidence": confidence,
        "first_reaction": _require_nonempty_str(data, "first_reaction"),
        "path": _require_str_list(data, "path"),
        "stuck_at": _require_nullable_str(data, "stuck_at"),
        "contradiction": _require_nullable_str(data, "contradiction"),
        "conditions_used": _require_str_list(data, "conditions_used"),
        "conditions_unused": _require_str_list(data, "conditions_unused"),
        "verdict": verdict,
    }
    if verdict == "unsolved":
        if answer != UNSOLVED_SENTINEL:
            raise ModelOutputError(
                f"A4 unsolved 的 answer 必须精确为 {UNSOLVED_SENTINEL!r}"
            )
        if not report["stuck_at"] or not report["stuck_at"].strip():
            raise ModelOutputError("A4 unsolved 必须提供非空 stuck_at")
    return report


def _usage_dict(result: Any) -> dict[str, int]:
    usage = getattr(result, "usage", None)
    as_dict = getattr(usage, "as_dict", None)
    if not callable(as_dict):
        raise ContractError("llm.chat_json() 返回值没有可用的 usage.as_dict()")
    value = as_dict()
    if not isinstance(value, dict):
        raise ContractError("llm.chat_json() 的 usage.as_dict() 没有返回 dict")
    return value


def _timeout_report(
    *,
    item_id: str,
    model: str,
    effort: str | None,
    pool_version: str,
    budget: dict[str, Any],
    truncated: bool,
    reason: str,
    usage: dict[str, int],
) -> dict[str, Any]:
    """程序层 timeout 报告；不把网络/预算问题伪造成数学未解。"""
    return {
        "item_id": item_id,
        "model": model,
        "pool_version": pool_version,
        "reasoning_effort": effort,
        "budget": dict(budget),
        "answer": "",
        "confidence": "low",
        "first_reaction": "未获得完整、可核查的盲解过程。",
        "path": [],
        "stuck_at": reason,
        "contradiction": None,
        "conditions_used": [],
        "conditions_unused": [],
        "truncated": truncated,
        "verdict": "timeout",
        "usage": usage,
    }


def _call_kwargs(
    *,
    model: str,
    user: str,
    effort: str | None,
    budget: Mapping[str, Any],
) -> dict[str, Any]:
    """集中固定公共客户端参数，预算只来自当前池成员。"""
    try:
        max_tokens = int(budget["max_tokens"])
        timeout_s = float(budget["wall_clock_s"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ContractError("A4 budget 必须含可转换的 max_tokens 和 wall_clock_s") from exc
    return {
        "model": model,
        "user": user,
        "system": "你只输出一个 JSON 对象，不要输出任何解释或代码块标记。",
        "effort": effort,
        "max_tokens": max_tokens,
        "timeout_s": timeout_s,
        "step": "solve",
    }


def solve_blind(
    payload: str | dict[str, Any],
    *,
    item_id: str,
    model: str,
    effort: str | None,
    pool_version: str,
    budget: dict[str, Any],
    llm: Any,
) -> dict[str, Any]:
    """对一个池成员做一次真正的、隔离的盲解并组装 SolveReport。"""
    statement = _assert_blind(payload)
    if not PROMPT.is_file():
        raise ContractError(f"盲解提示词不存在：{PROMPT}")
    user = load_prompt(
        PROMPT,
        statement=statement,
        budget_json=json.dumps(budget, ensure_ascii=False),
    )

    try:
        result = llm.chat_json(**_call_kwargs(model=model, user=user, effort=effort, budget=budget))
    except LLMTimeout as exc:
        # 客户端超时不会给 CallResult；四个整数是契约要求的不可得占位，非真实测量。
        report = _timeout_report(
            item_id=item_id,
            model=model,
            effort=effort,
            pool_version=pool_version,
            budget=budget,
            truncated=False,
            reason=f"真实传输超时；usage 未从客户端获得：{exc}",
            usage={"steps": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0},
        )
        validate_solve(report)
        return report

    meta = getattr(result, "meta", None)
    if bool(getattr(meta, "truncated", False)):
        # 必须早于读取 data：客户端预算截断时 data={} 且残片不构成数学报告。
        report = _timeout_report(
            item_id=item_id,
            model=model,
            effort=effort,
            pool_version=pool_version,
            budget=budget,
            truncated=True,
            reason="客户端 token 预算截断；未读取不完整模型输出。",
            usage=_usage_dict(result),
        )
        validate_solve(report)
        return report

    raw = _validate_model_report(getattr(result, "data", None))
    report = {
        "item_id": item_id,
        "model": model,
        "pool_version": pool_version,
        "reasoning_effort": effort,
        "budget": dict(budget),
        **raw,
        "truncated": False,
        "usage": _usage_dict(result),
    }
    validate_solve(report)
    return report


def _failure(member: Mapping[str, Any], exc: LLMError) -> dict[str, Any]:
    """run.py failures.json 所需的单模型失败证据。"""
    return {
        "model": member.get("model"),
        "effort": member.get("effort"),
        "reason": f"{type(exc).__name__}: {exc}",
    }


def solve_pool(
    statement: str,
    *,
    item_id: str,
    pool: list[dict[str, Any]],
    pool_version: str,
    llm: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """池内每个模型独立盲解；一个模型调用/协议失败不影响其余成员。"""
    if not isinstance(statement, str):
        raise BlindLeakError("solve_pool 只接收题面字符串")
    # 保留既有的单模型失败演练开关；默认真实运行未设置该变量。
    simulate = os.environ.get("ITEMFORGE_SIMULATE_FAILURE", "").strip()
    reports: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    for member in pool:
        model = member.get("model")
        if not isinstance(model, str) or not model:
            raise ContractError("solve_pool 的每个 pool 成员必须有非空 model")
        if model == simulate:
            failures.append(
                {
                    "model": model,
                    "effort": member.get("effort"),
                    "reason": "模拟失败（ITEMFORGE_SIMULATE_FAILURE）",
                }
            )
            continue
        try:
            report = solve_blind(
                statement,
                item_id=item_id,
                model=model,
                effort=member.get("effort"),
                pool_version=pool_version,
                budget=member.get("budget") or {},
                llm=llm,
            )
        except BlindLeakError:
            # 硬性不变式绝不降级为单模型失败。
            raise
        except LLMError as exc:
            failures.append(_failure(member, exc))
            continue
        reports.append(report)
    return reports, failures
