"""数据结构契约与配置校验。owner: B。

只检查「形状」：字段在不在、枚举值合不合法、编号唯一不唯一。
不判断数学内容对错——那是 a5 的事。

字段名以 AGENTS.md §5 为准。C 和 D 改了字段名，这里当场抛 ContractError，
比第 6 天页面读到 None 好查。
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping

_LITERAL_NEWLINE = re.compile(r"\\n(?![A-Za-z])")


def normalize_literal_newlines(value: Any) -> Any:
    """把被多转义成字面量反斜杠-n 的换行还原成真实换行；后跟 ASCII 字母的 LaTeX 命令不动。"""
    if not isinstance(value, str):
        return value
    return _LITERAL_NEWLINE.sub("\n", value)


def normalize_item_texts(item: dict[str, Any]) -> dict[str, Any]:
    """对旧产物/模型输出里的字面量 \\n 做展示前的兜底还原（不改判定字段）。"""
    out = dict(item)
    for key in ("statement", "reference_answer"):
        if key in out:
            out[key] = normalize_literal_newlines(out[key])
    if isinstance(out.get("conditions"), list):
        out["conditions"] = [
            {**c, "text": normalize_literal_newlines(c.get("text"))} if isinstance(c, dict) else c
            for c in out["conditions"]
        ]
    for key in ("subquestions", "reference_solution"):
        if isinstance(out.get(key), list):
            out[key] = [normalize_literal_newlines(s) for s in out[key]]
    return out


# ---------------------------------------------------------------- 枚举

EFFORTS: tuple[str | None, ...] = ("low", "medium", "high", None)

CLASSES = (
    "pass",
    "broken_contradiction",
    "broken_ambiguous",
    "broken_out_of_scope",
    "subquestions_unrelated",
    "too_easy",
    "too_hard",
    "trap_dead",
)

SOLVE_VERDICTS = ("solved", "unsolved", "timeout")

CONDITION_ROLES = ("necessary", "redundant", "distractor")

OPERATORS = ("inverse_design", "transplant", "condition_swap", "extremize")

CROSS_MODEL_STATES = ("ok", "partial", "skipped")

# §6.5 路由表。由 class 查表得出，不让模型自己说该回哪。
ROUTE_TO: dict[str, str] = {
    "pass": "store",
    "broken_contradiction": "a3",
    "broken_ambiguous": "a3",
    "broken_out_of_scope": "a2",
    "subquestions_unrelated": "a3",
    "too_easy": "a1",
    "too_hard": "a1",
    "trap_dead": "a1",
}

# ---------------------------------------------------------------- 判定分层（角色 / 可下载 / 可重出）

# 数学上「错题」：条件矛盾解不出、非预期多解 → 不可下载，结果区标 falseDemo。
BROKEN_CLASSES: tuple[str, ...] = ("broken_contradiction", "broken_ambiguous")

# 可下载：题目数学上正确即可（含未达标、偏易/偏难、陷阱未触发、超纲、设问无引导）。
# 「好不好的评判标准很多」——质量层不拦下载，只在结果/导出里标注。
DOWNLOADABLE_CLASSES: tuple[str, ...] = (
    "pass", "too_easy", "too_hard", "trap_dead", "broken_out_of_scope", "subquestions_unrelated",
)

# 自动重出（A3 带反馈重做）的类别：a3 类题面问题 + 超纲（换解法）；
# 规格/陷阱/难度/设问引导等质量问题（a1 类 + subquestions_unrelated）不自动重出——规格没变，重出也白烧。
RETRYABLE_CLASSES: tuple[str, ...] = (
    "broken_contradiction", "broken_ambiguous", "broken_out_of_scope",
)


def is_downloadable_class(cls: str) -> bool:
    return cls in DOWNLOADABLE_CLASSES


def is_retryable_class(cls: str) -> bool:
    return cls in RETRYABLE_CLASSES


def verdict_role(cls: str) -> str:
    """结果区的角色：final=通过；falseDemo=错题（不可下载）；usable=正确但未达标（可下载）。"""
    if cls == "pass":
        return "final"
    if cls in BROKEN_CLASSES:
        return "falseDemo"
    return "usable"


# ---------------------------------------------------------------- 诱饵词表（内部规则）

BAIT_LEXICON_PATH = Path(__file__).resolve().parent.parent / "config" / "bait_lexicon.yaml"
_BAIT_TEXT_FIELDS = ("bait", "target_students", "expected_wrong_answer")
_REDUCE_COMPUTE_RE = re.compile(
    r"(?:减少|减低|降低|省去|避免|简化|绕过|摆脱)[^，。；,;\s]{0,8}?(?:计算|运算)"
)


@lru_cache(maxsize=1)
def _computation_words() -> tuple[str, ...]:
    try:
        import yaml

        raw = yaml.safe_load(BAIT_LEXICON_PATH.read_text(encoding="utf-8")) or {}
        return tuple(str(w).strip() for w in (raw.get("computation_heavy") or []) if str(w).strip())
    except Exception:  # noqa: BLE001 —— 词表缺失/损坏时退回普通判定
        return ()


def computation_heavy_trap(trap_spec: Any) -> bool:
    """诱饵是否属于「计算量/易算错」型（对盲解模型基本无效）。词表外置，属内部规则。"""
    if not isinstance(trap_spec, dict):
        return False
    words = _computation_words()
    if not words:
        return False
    text = " ".join(str(trap_spec.get(k) or "") for k in _BAIT_TEXT_FIELDS)
    text = _REDUCE_COMPUTE_RE.sub("", text)  # 剔掉"减少计算量"这类解法方向词
    return any(word in text for word in words)


def extra_trap_guidance(trap_spec: Any) -> str:
    """计算量型诱饵的折中处理：保留原诱饵，同时在出题时新增一个结构性陷阱。"""
    if not computation_heavy_trap(trap_spec):
        return ""
    return (
        "规格里的原诱饵偏「计算量型」（计算量大 / 运算繁琐 / 容易算错 / 粗心），这类诱饵对模型可能无效。\n"
        "- **保留原诱饵，不要删除或改写它**；题面里仍要体现这层诱饵。\n"
        "- **同时新增一个结构性陷阱**作为主陷阱：从隐含条件遗漏、分类不全、端点与开闭、定义域越界、"
        "方向误判、符号与绝对值、多选漏选里选一个与该知识点匹配的，让一种看似合理的错法明确违反某个条件编号。\n"
        "- 新增主陷阱写进 `trap_check`：`wrong_answer` 写新陷阱的预期错答，`violated_condition` 写被违反的"
        "条件编号，`why_wrong_path_tempting` 写它为什么诱人；`reference_solution` 走完正确路径并体现新陷阱被绕开。"
    )

# ---------------------------------------------------------------- 必填字段

ITEM_REQUIRED = (
    "item_id",
    "spec_id",
    "source_operator",
    "statement",
    "conditions",
    "reference_answer",
    "reference_solution",
)

SOLVE_REQUIRED = (
    "item_id",
    "model",
    "pool_version",
    "reasoning_effort",
    "answer",
    "first_reaction",
    "path",
    "conditions_used",
    "verdict",
    "usage",
    "truncated",
)

VERDICT_REQUIRED = (
    "item_id",
    "round",
    "class",
    "evidence",
    "route_to",
    "feedback",
    "flags",
    "elapsed_s",
)

FLAG_KEYS = ("gen_in_pool", "review_in_pool", "pool_single_model", "cross_model_consistency")

EVIDENCE_REQUIRED = ("independent_solve", "back_substitution", "trap_capture_rate")

USAGE_KEYS = ("steps", "tool_calls", "tokens_in", "tokens_out")


# ---------------------------------------------------------------- 异常

class ContractError(ValueError):
    """数据不符合契约。属于程序错，不该被静默兜底。"""


class ConfigError(ValueError):
    """配置不合法，或环境变量缺失。"""


# 开发者暗号：首页 URL 与 key 都写 admin 时，改用本机 .env + config 的凭据。
# 只用于本机开发，服务端凭据不回显；没有 .env 时沿用既有报错路径。
ADMIN_SENTINEL = "admin"


def is_admin_connection(value: Any) -> bool:
    """URL 和 key 都是 admin（忽略大小写与首尾空白）→ 开发者本机模式。"""
    if not isinstance(value, Mapping):
        return False
    base = str(value.get("base_url") or "").strip().lower()
    key = str(value.get("api_key") or "").strip().lower()
    return base == ADMIN_SENTINEL and key == ADMIN_SENTINEL


def normalize_connection(value: Any) -> dict[str, str]:
    """校验并规范化前端首页填的连接信息 {base_url, api_key}。

    用于网页凭据覆盖：留空的字段返回空串，由 LLMClient 回退到 .env / yaml。
    只收这两个键，多余键一律丢弃；**任何错误都不回显 api_key 的值**——
    日志和前端报错里都不能出现密钥本体。
    """
    if value is None:
        return {"base_url": "", "api_key": ""}
    if not isinstance(value, Mapping):
        raise ConfigError("connection 必须是 {base_url, api_key} 形式的对象")

    def clean_text(name: str) -> str:
        raw = value.get(name, "")
        if raw is None:
            return ""
        if not isinstance(raw, str):
            raise ConfigError(f"connection.{name} 必须是字符串")
        return raw.strip()

    base_url = clean_text("base_url")
    if base_url and not re.match(r"^https?://", base_url, flags=re.IGNORECASE):
        raise ConfigError("connection.base_url 必须以 http:// 或 https:// 开头")
    return {"base_url": base_url, "api_key": clean_text("api_key")}


class InvariantError(RuntimeError):
    """§6 五条硬性不变式被破（盲解泄露、评审偷看参考答案）。

    不是数据错，是程序错：不许降级成警告，不许注释掉。
    a4 的 BlindLeakError、a5 的 UntrustedReferenceError 都应继承它。
    """


# ---------------------------------------------------------------- 小工具

def _missing(obj: Mapping[str, Any], keys: Iterable[str]) -> list[str]:
    return [k for k in keys if k not in obj]


def _require_keys(obj: Any, keys: Iterable[str], what: str) -> None:
    if not isinstance(obj, Mapping):
        raise ContractError(f"{what} 必须是 dict，实际是 {type(obj).__name__}")
    miss = _missing(obj, keys)
    if miss:
        raise ContractError(f"{what} 缺字段：{', '.join(miss)}")


def _require_str(obj: Mapping[str, Any], key: str, what: str, allow_empty: bool = False) -> None:
    value = obj.get(key)
    if not isinstance(value, str):
        raise ContractError(f"{what}.{key} 必须是字符串，实际是 {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise ContractError(f"{what}.{key} 不能为空")


def _require_str_list(obj: Mapping[str, Any], key: str, what: str) -> None:
    value = obj.get(key)
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ContractError(f"{what}.{key} 必须是字符串数组")


# ---------------------------------------------------------------- 三份产物

def validate_item(item: Any) -> list[str]:
    """校验 item.json。返回警告（不阻断），硬错误直接抛。"""
    _require_keys(item, ITEM_REQUIRED, "item")
    what = f"item({item.get('item_id')})"
    warnings: list[str] = []

    for key in ("item_id", "spec_id", "reference_answer"):
        _require_str(item, key, what)
    _require_str(item, "statement", what)

    if item["source_operator"] not in OPERATORS:
        raise ContractError(
            f"{what}.source_operator 必须是 {OPERATORS} 之一，实际是 {item['source_operator']!r}"
        )

    conditions = item["conditions"]
    if not isinstance(conditions, list) or not conditions:
        raise ContractError(f"{what}.conditions 必须是非空数组")
    seen: list[str] = []
    for i, cond in enumerate(conditions, start=1):
        _require_keys(cond, ("id", "text", "role"), f"{what}.conditions[{i}]")
        _require_str(cond, "id", f"{what}.conditions[{i}]")
        _require_str(cond, "text", f"{what}.conditions[{i}]")
        if cond["role"] not in CONDITION_ROLES:
            raise ContractError(
                f"{what}.conditions[{i}].role 必须是 {CONDITION_ROLES} 之一，实际是 {cond['role']!r}"
            )
        if cond["id"] in seen:
            raise ContractError(f"{what}.conditions 里 {cond['id']} 重复，编号必须唯一")
        seen.append(cond["id"])

    expected = [f"C{i}" for i in range(1, len(seen) + 1)]
    if seen != expected:
        warnings.append(f"{what}.conditions 编号不是连续 C1..C{len(seen)}：{seen}")

    _require_str_list(item, "reference_solution", what)
    if not item["reference_solution"]:
        raise ContractError(f"{what}.reference_solution 不能是空数组")
    return warnings


def validate_solve(report: Any) -> list[str]:
    """校验一份 solve_<model>[_<effort>].json。"""
    _require_keys(report, SOLVE_REQUIRED, "solve")
    what = f"solve({report.get('model')})"

    _require_str(report, "item_id", what)
    _require_str(report, "model", what)
    _require_str(report, "pool_version", what)

    if report["reasoning_effort"] not in EFFORTS:
        raise ContractError(
            f"{what}.reasoning_effort 必须是 low/medium/high/null，实际是 {report['reasoning_effort']!r}"
        )
    if report["verdict"] not in SOLVE_VERDICTS:
        raise ContractError(
            f"{what}.verdict 必须是 {SOLVE_VERDICTS} 之一，实际是 {report['verdict']!r}"
            "（timeout 不许并进 unsolved）"
        )
    if not isinstance(report["truncated"], bool):
        raise ContractError(f"{what}.truncated 必须是布尔值")

    # answer 允许为空：超时和截断时没有答案。但 verdict 必须是 timeout。
    if not isinstance(report["answer"], str):
        raise ContractError(f"{what}.answer 必须是字符串（无答案时用空串）")
    if not report["answer"].strip() and report["verdict"] != "timeout":
        raise ContractError(f"{what} 没有答案，verdict 却写成了 {report['verdict']!r}")

    _require_str(report, "first_reaction", what)
    _require_str_list(report, "path", what)
    warnings: list[str] = []
    if not report["path"]:
        warnings.append(f"{what}.path 为空：难度与陷阱的证据全没了")

    _require_str_list(report, "conditions_used", what)

    usage = report["usage"]
    _require_keys(usage, USAGE_KEYS, f"{what}.usage")
    for key in USAGE_KEYS:
        if not isinstance(usage[key], int) or isinstance(usage[key], bool):
            raise ContractError(f"{what}.usage.{key} 必须是整数")
    return warnings


def validate_verdict(verdict: Any) -> list[str]:
    """校验 verdict.json。"""
    _require_keys(verdict, VERDICT_REQUIRED, "verdict")
    what = f"verdict({verdict.get('item_id')})"

    cls = verdict["class"]
    if cls not in CLASSES:
        raise ContractError(f"{what}.class 必须是八分类之一，实际是 {cls!r}；不许自创类别")

    expected_route = ROUTE_TO[cls]
    if verdict["route_to"] != expected_route:
        raise ContractError(
            f"{what}.route_to 与 class 不匹配：{cls} 应路由到 {expected_route}，实际 {verdict['route_to']!r}"
        )

    if not isinstance(verdict["round"], int) or verdict["round"] < 1:
        raise ContractError(f"{what}.round 必须是 >=1 的整数")
    if not isinstance(verdict["elapsed_s"], (int, float)) or isinstance(verdict["elapsed_s"], bool):
        raise ContractError(f"{what}.elapsed_s 必须是数字")
    _require_str(verdict, "feedback", what)
    if not verdict["feedback"].strip():
        raise ContractError(f"{what}.feedback 不能为空：打回时必须给定位，不能只说「有问题」")

    evidence = verdict["evidence"]
    _require_keys(evidence, EVIDENCE_REQUIRED, f"{what}.evidence")
    _require_str(evidence, "independent_solve", f"{what}.evidence")
    if evidence["trap_capture_rate"] is not None and not isinstance(
        evidence["trap_capture_rate"], (int, float)
    ):
        raise ContractError(f"{what}.evidence.trap_capture_rate 必须是数字或 null")

    subs = evidence["back_substitution"]
    if not isinstance(subs, list):
        raise ContractError(f"{what}.evidence.back_substitution 必须是数组")
    for i, sub in enumerate(subs, start=1):
        _require_keys(
            sub, ("model", "answer_satisfies_conditions", "violated"), f"{what}.evidence.back_substitution[{i}]"
        )
        if not isinstance(sub["answer_satisfies_conditions"], bool):
            raise ContractError(f"{what}.evidence.back_substitution[{i}].answer_satisfies_conditions 必须是布尔值")
        if sub["violated"] is not None and not isinstance(sub["violated"], str):
            raise ContractError(f"{what}.evidence.back_substitution[{i}].violated 必须是条件编号或 null")

    flags = verdict["flags"]
    _require_keys(flags, FLAG_KEYS, f"{what}.flags")
    for key in FLAG_KEYS[:3]:
        if not isinstance(flags[key], bool):
            raise ContractError(f"{what}.flags.{key} 必须是布尔值")
    if flags["cross_model_consistency"] not in CROSS_MODEL_STATES:
        raise ContractError(
            f"{what}.flags.cross_model_consistency 必须是 {CROSS_MODEL_STATES} 之一"
        )

    warnings: list[str] = []
    if cls != "pass" and not any(s["violated"] for s in subs):
        warnings.append(f"{what} 判为 {cls} 但没有任何 back_substitution 指得出违反的条件编号")
    return warnings


# ---------------------------------------------------------------- 配置

def validate_roles(cfg: Mapping[str, Any]) -> list[str]:
    """检查三个角色里的模型名和档位本身合不合法。"""
    errors: list[str] = []
    available = set(cfg.get("available") or [])
    defaults = cfg["defaults"]

    def check(member: Any, where: str) -> None:
        if not isinstance(member, Mapping):
            errors.append(f"{where} 必须是 {{model, effort}} 形式的字典")
            return
        model = member.get("model")
        if model not in available:
            errors.append(f"{where} 的模型 {model!r} 不在 available 里")
        if member.get("effort") not in EFFORTS:
            errors.append(f"{where} 的 effort 必须是 low/medium/high/null，实际是 {member.get('effort')!r}")

    check(defaults.get("generate"), "出题角色")
    check(defaults.get("review"), "评审角色")
    solve = defaults.get("solve")
    if not isinstance(solve, list):
        errors.append("defaults.solve 必须是数组（2 到 4 项）")
        return errors
    for i, member in enumerate(solve, start=1):
        check(member, f"解题池第 {i} 位")
    return errors


def check_combo(cfg: Mapping[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """硬校验 + 软标记。硬校验有错就跑不起来，软标记只往结果页挂提示。"""
    defaults = cfg["defaults"]
    gen = defaults["generate"]
    solve = defaults["solve"]
    review = defaults["review"]
    if not isinstance(solve, list):
        return ["defaults.solve 必须是数组（2 到 4 项）"], {}

    errors: list[str] = []
    if not 2 <= len(solve) <= 4:
        errors.append(f"解题模型需要 2 到 4 个，当前 {len(solve)} 个")

    pairs = [(m.get("model"), m.get("effort")) for m in solve]
    for j in range(len(pairs)):
        for i in range(j):
            if pairs[j] == pairs[i]:
                errors.append(f"第 {j + 1} 位和第 {i + 1} 位完全相同")

    # 只看模型：同模型换档位仍然是自我确认。
    if gen.get("model") == review.get("model"):
        errors.append("出题和评审不能是同一个模型")

    models = [m.get("model") for m in solve]
    flags: dict[str, Any] = {
        "gen_in_pool": gen.get("model") in models,
        "review_in_pool": review.get("model") in models,
        "pool_single_model": len(set(models)) == 1,
    }
    if flags["pool_single_model"]:
        # 全同模型时「多个模型错在同一处」这个判据根本不存在，不是样本少。
        flags["cross_model_consistency"] = "skipped"
    elif len(models) == 2:
        # 只能说「两个都错」，不能说「多个模型错在同一处」。
        flags["cross_model_consistency"] = "partial"
    else:
        flags["cross_model_consistency"] = "ok"

    return errors, flags


def derive_pool_version(gen: Mapping[str, Any], solve: list[Mapping[str, Any]], review: Mapping[str, Any]) -> str:
    """由生效配置派生池版本号。

    含档位、按 solve 顺序，不含预算——预算调整不改变「谁在解这道题」，
    但改了预算历史消耗也不可比，这一点靠日志里的 budget 回溯，不靠版本号。
    """
    payload = {
        "generate": {"model": gen.get("model"), "effort": gen.get("effort")},
        "solve": [{"model": m.get("model"), "effort": m.get("effort")} for m in solve],
        "review": {"model": review.get("model"), "effort": review.get("effort")},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "P-" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:8]


def budget_for(effort: str | None, budget_cfg: Mapping[str, Any]) -> dict[str, int]:
    """按档位合并预算：default 打底，档位覆盖。effort 为 null 时只用 default。"""
    merged = dict(budget_cfg["default"])
    if effort:
        merged.update(budget_cfg.get(effort) or {})
    for key in ("max_steps", "max_tool_calls", "max_tokens", "wall_clock_s"):
        if key not in merged:
            raise ConfigError(f"budget 缺 {key}：default 里必须有完整四项")
    return {k: int(merged[k]) for k in ("max_steps", "max_tool_calls", "max_tokens", "wall_clock_s")}


def role_budget(effort: str | None, budget_cfg: Mapping[str, Any], role: str) -> dict[str, int]:
    """角色预算：档位预算打底，`budget.<role>`（可选）按字段覆盖。

    评审的独立解 + 回代两阶段最费输出 token，用 budget.review 单列一档，
    不再跟出题、盲解抢同一个 high 档；没写该段时行为与 budget_for 完全一致。
    """
    merged = dict(budget_for(effort, budget_cfg))
    override = budget_cfg.get(role)
    if override is None:
        return merged
    if not isinstance(override, Mapping):
        raise ConfigError(f"budget.{role} 必须是字典")
    unknown = set(override) - set(merged)
    if unknown:
        raise ConfigError(f"budget.{role} 含未知字段：{sorted(unknown)}")
    for key, value in override.items():
        if type(value) is not int or value <= 0:
            raise ConfigError(f"budget.{role}.{key} 必须是正整数，实际是 {value!r}")
        merged[key] = value
    return merged


def solve_file_stem(model: str, effort: str | None) -> str:
    """solve_<model>_<effort>.json；effort 为 null 时省略后缀。

    不这样做，同一模型的两个档位会互相覆盖。
    """
    clean = model.replace("/", "_").replace("\\", "_")
    return f"solve_{clean}_{effort}" if effort else f"solve_{clean}"


# ---------------------------------------------------------------- 捕获率
# 规则写死在 AGENTS.md §5「捕获率与自愈率」。这里只做实现，a5 直接调用，
# 不许在别处再写一套——报告里的数是它算出来的。

_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ", "0123456789-+n")


def normalize_answer(text: Any) -> str:
    """归一化到可子串比对的形式。故意不转小写：数学里 A 和 a 不是一个东西。"""
    s = str(text or "").translate(_SUPERSCRIPT)
    for junk in ("$", "\\left", "\\right", "\\,", "\\;", "\\!", " ", "\u3000", "\n", "\t"):
        s = s.replace(junk, "")
    s = s.replace("×", "*").replace("\\cdot", "*")
    # ^{n+1} 与 ^n+1 视为同形
    return re.sub(r"\^\{([^{}]*)\}", r"^\1", s)


def capture_stats(reports: list[Mapping[str, Any]], expected_wrong_answer: str | None) -> dict[str, Any]:
    """按 AGENTS §5 的规则算捕获率与自愈率。

    - 最终 answer 命中 → captured
    - 仅 path 命中、最终 verdict=solved → captured + self_healed
    - expected_wrong_answer 为空 → 比率记 None，不参与均值（不是 0）
    """
    valid = len(reports)
    if not (expected_wrong_answer or "").strip():
        return {
            "valid_models": valid,
            "captured": 0,
            "self_healed": 0,
            "trap_capture_rate": None,
            "trap_self_heal_rate": None,
            "per_model": [],
            "note": "expected_wrong_answer 为空，本题不参与捕获率均值",
        }

    needle = normalize_answer(expected_wrong_answer)
    per_model: list[dict[str, Any]] = []
    captured = self_healed = 0
    for report in reports:
        in_answer = bool(needle) and needle in normalize_answer(report.get("answer"))
        in_path = any(needle in normalize_answer(step) for step in (report.get("path") or []))
        hit = in_answer or in_path
        healed = hit and not in_answer and report.get("verdict") == "solved"
        captured += int(hit)
        self_healed += int(healed)
        per_model.append(
            {
                "model": report.get("model"),
                "effort": report.get("reasoning_effort"),
                "captured": hit,
                "in_answer": in_answer,
                "in_path": in_path,
                "self_healed": healed,
            }
        )

    return {
        "valid_models": valid,
        "captured": captured,
        "self_healed": self_healed,
        "trap_capture_rate": round(captured / valid, 4) if valid else None,
        # 分母为零不是数据缺失，是真的没抓到：写 0.0，不写 null
        "trap_self_heal_rate": round(self_healed / captured, 4) if captured else 0.0,
        "per_model": per_model,
    }
