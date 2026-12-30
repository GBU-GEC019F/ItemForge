"""模型客户端与提示词渲染。owner: B。

C 和 D 只用 `LLMClient.chat_json(...)` 和 `render/load_prompt`，
不碰底下的传输、流式拼接、重试、JSON 修复。

实测结论（2026-12-05，ailab.gbu.edu.cn）：
- `gpt-6-*` 只支持 `openai-response` 协议，`chat/completions` 直接 400；
- `/v1/responses` 强制 `stream: true`，不给流式会报 `Stream must be set to true`；
- effort 走 `reasoning: {"effort": ...}` 对象，不是顶层 `reasoning_effort`；
- token 数在 `usage.input_tokens / output_tokens`，推理数在 `usage.output_tokens_details.reasoning_tokens`；
- **`max_output_tokens` 被端点忽略**：给 8 仍吐 500 token，`status` 还是 `completed`。
  所以截断只能事后按 token 数判，`truncated` 不从这里取（见 AGENTS §5）。
- **超时必须靠传输层**：预算里的 `wall_clock_s` 通过 `timeout_s` 传给 SDK，否则调用会一直跑到端点自己放弃。
- 该端点不返回思考摘要文本，`reasoning_text` 通常是空串，不是代码 bug。

所以这里统一走 Responses 流式，一条通道到底，不按模型分叉。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

try:  # 允许不装 openai 也能 import 本模块跑纯逻辑单测
    import openai
except ImportError:  # pragma: no cover
    openai = None  # type: ignore[assignment]

from .contracts import ConfigError
from .runlog import NullLog

# ---------------------------------------------------------------- 异常

class LLMError(RuntimeError):
    """模型调用失败的基类。a4 只捕获它，别让 traceback 冒到 run.py。"""


class LLMTimeout(LLMError):
    """超时或连接重试耗尽。要记成 verdict=timeout，不许并进 unsolved。"""


class LLMHTTPError(LLMError):
    def __init__(self, message: str, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class LLMFormatError(LLMError):
    """修格式重打一次之后仍不是 JSON。"""


class LLMTransient(LLMError):
    """端点临时抽风（网关 overloaded / 连接中断 / 5xx），传输层退避重发即可。"""


class PromptError(ValueError):
    """提示词占位符有问题。属于代码错，不是模型错。"""


# ---------------------------------------------------------------- 返回值

@dataclass(frozen=True)
class Usage:
    """契约里的 usage 就这四个字段。耗时和 reasoning token 不进这里。"""
    steps: int = 1
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "steps": self.steps,
            "tool_calls": self.tool_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
        }


@dataclass(frozen=True)
class CallMeta:
    """不进契约、但日志和截断判定要用的元信息。"""
    status: str | None = None
    truncated: bool = False
    duration_ms: int = 0
    request_id: str | None = None
    reasoning_tokens: int | None = None
    reasoning_text: str = ""


@dataclass(frozen=True)
class CallResult:
    data: dict[str, Any]
    usage: Usage
    meta: CallMeta


# ---------------------------------------------------------------- 提示词

# 只认这些名字。别的花括号一律原样保留——提示词里全是 LaTeX 的 {a_n}，
# 用宽匹配会把公式当占位符吃出 PromptError。
KNOWN_VARS = frozenset(
    {
        "statement",
        "spec_json",
        "item_json",
        "reports_json",
        "constraints_json",
        "budget_json",
        "feedback",
        "round",
        "extra",
        "extra_trap",
    }
)

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def render(template: str, **values: Any) -> str:
    """字面量替换 `{name}`。不走 str.format，省得把 JSON 花括号写成 {{ }}。"""
    unknown = set(values) - KNOWN_VARS
    if unknown:
        raise PromptError(f"未登记的占位符：{sorted(unknown)}；要新增请先改 KNOWN_VARS")

    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", "" if value is None else str(value))

    leftover = sorted({m.group(1) for m in _PLACEHOLDER.finditer(out) if m.group(1) in KNOWN_VARS})
    if leftover:
        raise PromptError(f"提示词里还有没赋值的占位符：{leftover}")
    return out


def load_prompt(path: str | Path, **values: Any) -> str:
    path = Path(path)
    if not path.is_file():
        raise PromptError(f"提示词文件不存在：{path}")
    return render(path.read_text(encoding="utf-8"), **values)


def load_dotenv(path: str | Path = ".env") -> None:
    """把 .env 里的键补进环境变量，已有的不覆盖。

    仓库里没有 python-dotenv，手写这几行够了。.env 已被 .gitignore 覆盖。
    """
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# ---------------------------------------------------------------- JSON 解析

def _repair_latex_escapes(s: str) -> str:
    """把模型在 JSON 字符串里漏转义的 LaTeX 反斜杠补成合法 JSON。

    提示词要求输出 `$...$` + LaTeX 命令后，模型常写出 `$\\vec{S}$`（裸反斜杠），
    `json.loads` 会判 Invalid \\escape。只在严格解析失败后才调本函数，且只动
    字符串字面量内部：合法的 `\\"` `\\\\` `\\/` `\\uXXXX` 与控制转义原样保留。
    """
    # 以 \b \f \n \r \t 开头、但实际是 LaTeX 命令的常见写法（用于区分真换行/制表符）
    control_cmds = (
        "beta", "bar", "begin", "binom", "big", "bigl", "bigr", "boldsymbol", "boxed", "bmod", "bullet",
        "frac", "forall", "flat", "fbox", "footnotesize",
        "neq", "ne", "nabla", "natural", "nolimits", "newline", "nmid", "not", "notin", "nleq", "ngeq",
        "nsubseteq", "nsupseteq", "nu",
        "right", "rho", "rangle", "rceil", "rfloor", "rm", "rightarrow", "Rightarrow", "rbrace", "rbrack",
        "rvert", "rVert",
        "times", "theta", "tau", "tan", "text", "textbf", "textit", "textrm", "tiny", "tilde", "to", "top",
        "triangle", "tfrac", "triangleleft", "triangleright",
    )
    out: list[str] = []
    in_str = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        if ch == '"':
            out.append(ch)
            in_str = False
            i += 1
            continue
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = s[i + 1] if i + 1 < n else ""
        if nxt in ('"', "\\", "/"):
            out.append(ch)
            out.append(nxt)
            i += 2
            continue
        if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", s[i + 2 : i + 6] or ""):
            out.append(s[i : i + 6])
            i += 6
            continue
        # 合法控制转义 \n \t \r \b \f：后面不是 ASCII 字母时按换行/制表等原样保留；
        # 只有后跟 ASCII 字母的（\vec、\frac、\right、\times、\neq 等 LaTeX 命令）才补双反斜杠
        if nxt in ("b", "f", "n", "r", "t"):
            m = re.match(r"[A-Za-z]+", s[i + 1 :])
            run = m.group(0) if m else ""
            is_latex_cmd = any(run == cmd or run.startswith(cmd) for cmd in control_cmds)
            if not is_latex_cmd:
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
        # 其余（\vec、\frac 等 LaTeX 命令）一律补成合法 JSON 转义
        out.append("\\\\")
        i += 1
    return "".join(out)


def _loads_object(s: str) -> dict[str, Any]:
    """严格解析；失败则先截 {..}，仍失败再修 LaTeX 转义兜底。"""
    try:
        obj = json.loads(s)
    except json.JSONDecodeError as first:
        i, j = s.find("{"), s.rfind("}")
        if i < 0 or j <= i:
            raise first
        candidate = s[i : j + 1]
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            obj = json.loads(_repair_latex_escapes(candidate))
    if not isinstance(obj, dict):
        raise ValueError(f"要的是 JSON 对象，拿到的是 {type(obj).__name__}")
    return obj


def extract_json(text: str) -> dict[str, Any]:
    """剥围栏、截 {..}，尽力拿到一个 dict。拿不到就抛 ValueError。"""
    s = text.strip()
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    return _loads_object(s)


@dataclass(frozen=True)
class StreamOutcome:
    text: str
    final: Any = None
    reasoning: str = ""
    aborted: bool = False
    counted_tokens: int = 0


# ---------------------------------------------------------------- 分词（预算用）

_ENCODER: Any = None
_ENCODER_TRIED = False


def _encoder() -> Any:
    """cl100k 分词器。装不上就返回 None，退化成字符估算。

    第一次要下载词表（十几秒），之后走本地缓存。它只用于流式预算计数，
    不追求和模型分词器完全一致——宁可偏保守，也不能让预算形同虚设。
    """
    global _ENCODER, _ENCODER_TRIED
    if not _ENCODER_TRIED:
        _ENCODER_TRIED = True
        try:
            import tiktoken

            _ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:  # 没装 / 下不到词表，都不该让整条链挂掉
            _ENCODER = None
    return _ENCODER


def _count_tokens(text: str) -> int:
    if not text:
        return 0
    enc = _encoder()
    if enc is not None:
        return len(enc.encode(text, disallowed_special=()))
    # 退路：中文数学文本约 1 token/字，按 1.2 字一个 token 保守估
    return max(1, int(len(text) / 1.2))


# ---------------------------------------------------------------- 客户端

class LLMClient:
    """一个 item 一个实例：日志按题分文件，构造本身不花钱。"""

    def __init__(
        self,
        api: Mapping[str, Any],
        log: Any = None,
        connection: Mapping[str, Any] | None = None,
    ) -> None:
        """`connection` 是前端首页填的 {base_url, api_key}，只作用于本实例。

        优先级：connection > .env/环境变量 > yaml。留空就回退，CLI 不用改。
        前端的 key 只存进 `self._key`，**不写回 self._api**——那样万一有人
        dump cfg["api"] 也不会泄露。日志同样不记 key（见本文件各处 log.event）。
        """
        if openai is None:
            raise ConfigError("没装 openai：先建虚拟环境，再 pip install -r requirements.txt")

        self._api = dict(api)
        self._log = log or NullLog()
        self._send_temperature = True
        conn = dict(connection or {})
        override_key = str(conn.get("api_key") or "").strip()
        override_base = str(conn.get("base_url") or "").strip()

        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
        # 前端留空时回退到 env；.env 也没有就是真没配，报错仍指向老办法
        self._key = override_key or self._resolve_key(self._api.get("api_key_env") or [])
        base_url = override_base or str(self._api["base_url"])
        self.totals = {"tokens_in": 0, "tokens_out": 0, "calls": 0}

        self._client = openai.OpenAI(
            base_url=base_url,
            api_key=self._key,
            timeout=float(self._api.get("timeout_s", 180)),
            max_retries=0,  # 重试自己管：好记日志，也好把 4xx 和超时分开
        )

    @staticmethod
    def _resolve_key(names: list[str]) -> str:
        for name in names:
            value = os.environ.get(name, "").strip()
            if value:
                return value
        raise ConfigError(f"环境变量里没有 {names} 中的任何一个，先写进 .env 或 export 一个")

    # -- 单次流式调用（不含重试）

    def _stream_once(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float | None,
        effort: str | None,
        timeout_s: float | None = None,
        token_budget: int | None = None,
    ) -> StreamOutcome:
        """流式收一次。

        `token_budget` 是**真预算**：边收边数，超了立刻断流。
        端点忽略 max_output_tokens（实测），所以预算只能自己拿捏；
        断流后拿不到最终 usage，用累计数代替，并标 truncated。
        """
        kwargs: dict[str, Any] = {
            "model": model,
            "input": messages,
            "max_output_tokens": max_tokens,
            "stream": True,
        }
        if effort:
            # Responses 协议用 reasoning 对象，不是顶层 reasoning_effort
            kwargs["reasoning"] = {"effort": effort}
        if temperature is not None and self._send_temperature:
            kwargs["temperature"] = temperature

        client = self._client if timeout_s is None else self._client.with_options(timeout=timeout_s)
        try:
            stream = client.responses.create(**kwargs)
            chunks: list[str] = []
            reasoning: list[str] = []
            final: Any = None
            counted = 0
            aborted = False
            for event in stream:
                etype = getattr(event, "type", "")
                if etype == "response.output_text.delta":
                    delta = getattr(event, "delta", "") or ""
                    chunks.append(delta)
                    counted += _count_tokens(delta)
                elif etype == "response.reasoning_summary_text.delta":
                    reasoning.append(getattr(event, "delta", "") or "")
                elif etype in ("response.completed", "response.incomplete"):
                    final = getattr(event, "response", None)
                    break
                if token_budget is not None and counted >= token_budget:
                    aborted = True
                    break
            if aborted:
                _close(stream)
        except openai.BadRequestError as exc:  # 400
            body = str(exc).lower()
            # 推理模型常常不收 temperature：关掉再试一次，别为它改调用方代码
            if "temperature" in body and self._send_temperature:
                self._send_temperature = False
                self._log.event("llm", "temperature_dropped", model=model)
                return self._stream_once(
                    model=model, messages=messages, max_tokens=max_tokens,
                    temperature=None, effort=effort, timeout_s=timeout_s,
                    token_budget=token_budget,
                )
            raise LLMHTTPError(f"400 {model}: {exc}", 400, body) from exc
        except openai.APITimeoutError as exc:
            raise LLMTimeout(f"超时 {model}: {exc}") from exc
        except openai.APIConnectionError as exc:
            raise LLMTransient(f"连接失败 {model}: {exc}") from exc
        except openai.APIStatusError as exc:
            raise LLMHTTPError(f"{exc.status_code} {model}: {exc}", exc.status_code) from exc
        except openai.APIError as exc:
            # 网关偶发 "Our servers are currently overloaded" 等没有标准 status 的错误：
            # 属于临时故障，退避重发；4xx 认证/参数错误会先被 APIStatusError 接走。
            raise LLMTransient(f"端点临时错误 {model}: {exc}") from exc

        if not aborted and final is None:
            raise LLMError(f"{model} 的流没有给出 response.completed，拿不到 usage")
        return StreamOutcome(
            text="".join(chunks),
            final=final,
            reasoning="".join(reasoning),
            aborted=aborted,
            counted_tokens=counted,
        )

    # -- 对外

    def log_event(self, step: str, event: str, **fields: Any) -> None:
        """给调用方留痕用（不记 key，由调用方保证字段安全）。"""
        if self._log is not None:
            self._log.event(step, event, **fields)

    def chat_json(
        self,
        *,
        model: str,
        user: str,
        system: str | None = None,
        effort: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 4000,
        timeout_s: float | None = None,
        step: str = "",
    ) -> CallResult:
        """发一次请求并解析成 JSON 对象。失败抛 LLMError 的子类。

        `max_tokens` 是**真预算**：流式累加，超了立刻断流，返回 `data={}` + `truncated=True`。
        `timeout_s` 是硬截断：传 budget 里的 `wall_clock_s`，别指望端点自己停。
        调用方拿到的 `meta.truncated` 为真时，a4 应记 `verdict="timeout"`，别当成答错。
        """
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})

        started = time.monotonic()
        retries = int(self._api.get("request_retries", 1))
        # 端点硬限流 5 请求/分钟，而一次完整流水线要 6 次调用。429 是 HTTP 层
        # 可恢复错误，退避重发即可；跟 §2 禁止的「题目不合格自动重拟」是两回事。
        rate_retries = int(self._api.get("rate_limit_retries", 4))
        rate_backoff = float(self._api.get("rate_limit_backoff_s", 15))
        # 端点偶发 overloaded / 连接中断 / 5xx：临时故障，短退避重发，避免一次抖动让整题失败
        transient_retries = int(self._api.get("transient_retries", 2))
        transient_backoff = float(self._api.get("transient_backoff_s", 3))
        outcome: StreamOutcome | None = None
        timeout_left, rate_left, transient_left = retries, rate_retries, transient_retries

        while True:
            try:
                outcome = self._stream_once(
                    model=model, messages=messages, max_tokens=max_tokens,
                    temperature=temperature, effort=effort, timeout_s=timeout_s,
                    token_budget=max_tokens,
                )
                break
            except LLMTimeout as exc:
                # 只对超时重发；仍超时就交给 a4 记 timeout，不许并进 unsolved
                if timeout_left > 0:
                    timeout_left -= 1
                    self._log.event(step, "retry", model=model, reason="timeout")
                    continue
                self._log.event(step, "llm_timeout", model=model, error=str(exc)[:200])
                raise
            except LLMHTTPError as exc:
                # 429 限流：退避后重发；其余 4xx（401/400…）是永久错误，照旧当场失败
                if exc.status == 429 and rate_left > 0:
                    rate_left -= 1
                    self._log.event(
                        step, "retry", model=model,
                        reason="rate_limit", backoff_s=rate_backoff,
                    )
                    time.sleep(rate_backoff)
                    continue
                if (exc.status or 0) >= 500 and transient_left > 0:
                    transient_left -= 1
                    self._log.event(
                        step, "retry", model=model,
                        reason="server_error", status=exc.status, backoff_s=transient_backoff,
                    )
                    time.sleep(transient_backoff)
                    continue
                raise
            except LLMTransient as exc:
                if transient_left > 0:
                    transient_left -= 1
                    self._log.event(
                        step, "retry", model=model,
                        reason="transient", backoff_s=transient_backoff, error=str(exc)[:160],
                    )
                    time.sleep(transient_backoff)
                    continue
                raise

        assert outcome is not None
        duration_ms = int((time.monotonic() - started) * 1000)

        if outcome.aborted:
            # 超预算被我们掐断：拿不到最终 usage，用累计数记账，tokens_in 记 0 并在日志注明
            usage = Usage(steps=1, tool_calls=0, tokens_in=0, tokens_out=outcome.counted_tokens)
            self.totals["tokens_out"] += usage.tokens_out
            self.totals["calls"] += 1
            self._log.event(
                step,
                "budget_abort",
                model=model,
                effort=effort,
                budget=max_tokens,
                counted_tokens=outcome.counted_tokens,
                partial_chars=len(outcome.text),
                duration_ms=duration_ms,
                tokens_in="unknown（断流早于 usage 返回）",
            )
            return CallResult(
                data={},
                usage=usage,
                meta=CallMeta(
                    status="aborted_budget",
                    truncated=True,
                    duration_ms=duration_ms,
                    reasoning_text=outcome.reasoning,
                ),
            )

        usage = self._measure(outcome.final)
        status, truncated = _status_of(outcome.final)
        meta = CallMeta(
            status=status,
            truncated=truncated,
            duration_ms=duration_ms,
            request_id=getattr(outcome.final, "id", None),
            reasoning_tokens=_reasoning_tokens(outcome.final),
            reasoning_text=outcome.reasoning,
        )

        self._log.event(
            step,
            "llm_call",
            model=model,
            effort=effort,
            ok=True,
            duration_ms=duration_ms,
            usage=usage.as_dict(),
            status=status,
            truncated=truncated,
            reasoning_tokens=meta.reasoning_tokens,
            prompt_chars=len(user) + len(system or ""),
        )

        try:
            data = extract_json(outcome.text)
        except (json.JSONDecodeError, ValueError) as exc:
            if truncated:
                # 输出被 max_output_tokens 截断（常见于推理模型把预算全花在 reasoning，
                # 最终文本为空）：不是格式错，再修格式只会再烧一遍预算，交给调用方按截断处理
                self._log.event(
                    step, "format_skipped_truncated", model=model,
                    error=str(exc)[:200], reasoning_tokens=meta.reasoning_tokens,
                )
                return CallResult(data={}, usage=usage, meta=meta)
            self._log.event(step, "format_retry", model=model, error=str(exc)[:200])
            data, usage = self._repair(
                model=model, system=system, user=user, bad_text=outcome.text,
                effort=effort, max_tokens=max_tokens, usage=usage, step=step, timeout_s=timeout_s,
            )

        return CallResult(data=data, usage=usage, meta=meta)

    # -- 内部

    def _measure(self, final: Any) -> Usage:
        raw = getattr(final, "usage", None)
        t_in = int(getattr(raw, "input_tokens", 0) or 0) if raw else 0
        t_out = int(getattr(raw, "output_tokens", 0) or 0) if raw else 0
        usage = Usage(steps=1, tool_calls=0, tokens_in=t_in, tokens_out=t_out)
        self.totals["tokens_in"] += t_in
        self.totals["tokens_out"] += t_out
        self.totals["calls"] += 1
        return usage

    def _repair(
        self,
        *,
        model: str,
        system: str | None,
        user: str,
        bad_text: str,
        effort: str | None,
        max_tokens: int,
        usage: Usage,
        step: str,
        timeout_s: float | None = None,
    ) -> tuple[dict[str, Any], Usage]:
        """修格式重打一次。token 计入总消耗，steps 仍记 1——这不是第二步推理。"""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        messages.append({"role": "assistant", "content": bad_text[:4000]})
        messages.append(
            {
                "role": "user",
                "content": "上一次的输出不是合法 JSON。只输出一个 JSON 对象，不要解释、不要代码围栏。",
            }
        )
        try:
            outcome = self._stream_once(
                model=model, messages=messages, max_tokens=max_tokens,
                temperature=0.0, effort=effort, timeout_s=timeout_s,
                token_budget=max_tokens,
            )
            if outcome.aborted:
                raise LLMFormatError(f"{model} 修格式时又超预算，放弃")
            status, truncated = _status_of(outcome.final)
            if truncated:
                rt = _reasoning_tokens(outcome.final)
                note = f"，reasoning_tokens={rt}" if rt is not None else ""
                raise LLMFormatError(
                    f"{model} 修格式时再次被 token 预算截断（max_tokens={max_tokens}{note}）"
                )
            data = extract_json(outcome.text)
        except LLMFormatError:
            raise
        except (LLMError, json.JSONDecodeError, ValueError) as exc:
            raise LLMFormatError(f"{model} 两次都没给出合法 JSON：{exc}") from exc

        extra = self._measure(outcome.final)
        merged = Usage(
            steps=usage.steps,
            tool_calls=usage.tool_calls,
            tokens_in=usage.tokens_in + extra.tokens_in,
            tokens_out=usage.tokens_out + extra.tokens_out,
        )
        self._log.event(step, "format_repaired", model=model)
        return data, merged


def _close(stream: Any) -> None:
    """掐断连接。不吞异常；关不掉也不能让预算失效。"""
    for name in ("close", "aclose"):
        fn = getattr(stream, name, None)
        if callable(fn):
            try:
                fn()
            except Exception:  # noqa: BLE001 —— 关流失败不影响主流程
                pass
            return


def _status_of(final: Any) -> tuple[str | None, bool]:
    """截断与超时分开记：预算给小了不等于模型不会做。"""
    status = getattr(final, "status", None)
    details = getattr(final, "incomplete_details", None)
    reason = getattr(details, "reason", None) if details is not None else None
    if isinstance(details, dict):
        reason = details.get("reason")
    return status, status == "incomplete" and reason in ("max_output_tokens", "max_tokens")


def _reasoning_tokens(final: Any) -> int | None:
    raw = getattr(final, "usage", None)
    details = getattr(raw, "output_tokens_details", None) if raw else None
    if details is None:
        return None
    value = details.get("reasoning_tokens") if isinstance(details, dict) else getattr(details, "reasoning_tokens", None)
    # 0 是「这题没触发推理」，None 是「端点没给这个字段」，两者不能混
    return None if value is None else int(value)


# ---------------------------------------------------------------- 自检入口

def _probe(args: argparse.Namespace) -> int:
    """python -m modules.llm --model gpt-6-astra --effort high

    确认四件事：key 能用、effort 收不收、usage 怎么给、截断怎么标。
    每个组员拿到 key 后先跑这个，别等整条链拼好再排查。
    """
    import yaml

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    client = LLMClient(cfg["api"])
    started = time.monotonic()
    try:
        result = client.chat_json(
            model=args.model,
            user='只输出一个 JSON 对象：{"ok": true}',
            effort=args.effort,
            max_tokens=args.max_tokens,
            step="probe",
        )
    except LLMError as exc:
        print(f"失败：{type(exc).__name__}: {exc}")
        return 1
    print(json.dumps(
        {
            "data": result.data,
            "usage": result.usage.as_dict(),
            "meta": {
                "status": result.meta.status,
                "truncated": result.meta.truncated,
                "reasoning_tokens": result.meta.reasoning_tokens,
                "reasoning_text_chars": len(result.meta.reasoning_text),
                "duration_ms": int((time.monotonic() - started) * 1000),
            },
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="模型端点自检")
    parser.add_argument("--config", default="config/models.yaml")
    parser.add_argument("--model", default="gpt-6-astra")
    parser.add_argument("--effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--max-tokens", type=int, default=64)
    raise SystemExit(_probe(parser.parse_args()))
