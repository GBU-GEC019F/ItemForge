"""炼题工坊 ItemForge —— 入口。owner: B。

这里只做三件事：读文件、排顺序、写文件。
判定、数学、提示词全在 modules/ 里；本文件不许出现一句「这道题好不好」的逻辑。

三步各自可单跑，下游不替上游补（例外见 step_review 里的 constraints 重算）。
"""
from __future__ import annotations

import argparse
import importlib
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

from modules import contracts
from modules.contracts import ConfigError, ContractError, InvariantError
from modules.llm import LLMClient, LLMError
from modules.runlog import RunLog, now_iso, read_json, write_json

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
DATA = ROOT / "data"
SPEC_DIR = ROOT / "spec"

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_CONTRACT = 3
EXIT_INVARIANT = 4
EXIT_STEP = 5

# 自动重出的轮数上限：非 pass 用 verdict.feedback 重来，直到 pass 或跑满。
MAX_ROUNDS = 3


class StepPrerequisiteError(RuntimeError):
    """上游产物没准备好。消息里必须写清缺哪个文件、该跑哪一步。"""


# ---------------------------------------------------------------- 配置

def load_config(
    path: str | Path,
    models: dict[str, Any] | None = None,
    connection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """读 models.yaml，跑硬校验，派生 pool_version 与各档预算。

    `models` 是界面选完的那三段（generate / solve / review），传了就覆盖 `defaults`，
    只作用于本次运行——**不回写仓库里的 yaml**。前端是体验，这里的校验才是防线。

    `connection` 是首页填的 {base_url, api_key}，规范化后单独放 cfg["connection"]，
    不混进 cfg["api"]、不进快照、不进 pool_version。留空则由 LLMClient 回退 .env。
    """
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} 不是合法的 YAML 字典")
    if raw.get("version") != 2:
        raise ConfigError(f"{path} 的 version 应为 2，实际是 {raw.get('version')!r}")

    for key in ("available", "defaults", "api", "budget"):
        if key not in raw:
            raise ConfigError(f"{path} 缺 {key} 段")

    if models:
        missing = [k for k in ("generate", "solve", "review") if k not in models]
        if missing:
            raise ConfigError(f"models 缺 {missing}")
        raw = {**raw, "defaults": models}

    errors = contracts.validate_roles(raw)
    combo_errors, flags = contracts.check_combo(raw)
    errors += combo_errors
    if errors:
        # 一次报全，别让人改一个跑一次
        raise ConfigError("配置不合法：\n- " + "\n- ".join(errors))

    defaults = raw["defaults"]
    gen, solve, review = defaults["generate"], defaults["solve"], defaults["review"]
    budgets = {effort: contracts.budget_for(effort, raw["budget"]) for effort in contracts.EFFORTS}

    solve_pool = [
        {
            "model": m["model"],
            "effort": m.get("effort"),
            "budget": budgets[m.get("effort")],
            "stem": contracts.solve_file_stem(m["model"], m.get("effort")),
        }
        for m in solve
    ]

    return {
        "raw": raw,
        "api": raw["api"],
        "connection": contracts.normalize_connection(connection),
        # 角色的预算跟 effort 走：high 档给足，别拿 default 一刀切
        "roles": {
            "generate": {**gen, "budget": budgets[gen.get("effort")]},
            "solve": [{**m, "budget": budgets[m.get("effort")]} for m in solve],
            "review": {**review, "budget": contracts.role_budget(review.get("effort"), raw["budget"], "review")},
        },
        "solve_pool": solve_pool,
        "budgets": budgets,
        "pool_version": contracts.derive_pool_version(gen, solve, review),
        "flags": flags,
    }


def load_kb(data_dir: Path | None = None) -> dict[str, Any]:
    """把 data/ 读成一个 dict 交给 a2。模块不碰文件，读盘全在这里。"""
    base = Path(data_dir) if data_dir is not None else DATA
    files = {"formulas": base / "formulas.json", "knowledge": base / "knowledge.json"}
    missing = [str(p) for p in files.values() if not p.is_file()]
    if missing:
        raise StepPrerequisiteError(f"缺数据底：{', '.join(missing)}（归 C）")
    kb: dict[str, Any] = {}
    for key, path in files.items():
        data = read_json(path)
        # 允许 {"formulas": [...]} 或直接 [...]
        if isinstance(data, dict) and key in data:
            data = data[key]
        if not isinstance(data, list):
            raise ContractError(f"{path} 应该是数组，实际是 {type(data).__name__}")
        kb[key] = data
    return kb


# ---------------------------------------------------------------- 模块装载

def _need(module: str, func: str, owner: str) -> Callable[..., Any]:
    """模块还没实现时给一句人话，而不是 AttributeError。"""
    mod = importlib.import_module(f"modules.{module}")
    fn = getattr(mod, func, None)
    if fn is None:
        raise StepPrerequisiteError(f"modules/{module}.py 里还没有 {func}()（归 {owner}）")
    return fn


# ---------------------------------------------------------------- 三步

def step_generate(
    *,
    spec_path: Path,
    item_id: str,
    cfg: dict[str, Any],
    llm: LLMClient,
    log: RunLog,
    round_no: int = 1,
    feedback: str | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    spec = read_json(spec_path)
    out_dir = out_dir if out_dir is not None else OUT / item_id

    constraints = _need("a2", "build_constraints", "C")(spec, load_kb())
    write_json(out_dir / "constraints.json", constraints)
    log.event("generate", "artifact", files=["constraints.json"])

    # 计算量型诱饵（内部词表命中）：保留原诱饵，同时在出题时要求新增一个结构性陷阱
    extra_trap = contracts.extra_trap_guidance(spec.get("trap_spec") or {})

    item = _need("a3", "generate_item", "C")(
        spec,
        constraints,
        item_id=item_id,
        llm=llm,
        gen=cfg["roles"]["generate"],
        round_no=round_no,
        feedback=feedback,
        extra_trap=extra_trap,
    )

    if item.get("item_id") != item_id:
        raise ContractError(f"a3 返回的 item_id={item.get('item_id')!r} 与本次的 {item_id!r} 不一致")
    for warning in contracts.validate_item(item):
        log.event("generate", "contract_warning", detail=warning)

    write_json(out_dir / "item.json", item)
    log.event("generate", "artifact", files=["item.json"], source_operator=item.get("source_operator"))
    return item


def step_solve(
    *,
    item_id: str,
    cfg: dict[str, Any],
    llm: LLMClient,
    log: RunLog,
    round_no: int = 1,
    out_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    out_dir = out_dir if out_dir is not None else OUT / item_id
    item_path = out_dir / "item.json"
    if not item_path.is_file():
        raise StepPrerequisiteError(f"缺 {item_path}，先跑 --step generate")

    item = read_json(item_path)
    statement = item["statement"]

    reports, failures = _need("a4", "solve_pool", "D")(
        statement,
        item_id=item_id,
        pool=cfg["solve_pool"],
        pool_version=cfg["pool_version"],
        llm=llm,
    )

    written: list[str] = []
    for report in reports:
        for warning in contracts.validate_solve(report):
            log.event("solve", "contract_warning", model=report.get("model"), detail=warning)
        stem = contracts.solve_file_stem(report["model"], report["reasoning_effort"])
        write_json(out_dir / f"{stem}.json", report)
        written.append(f"{stem}.json")

    if failures:
        # 失败是证据，不是噪音：单独一份文件，跨轮累加，不许被下一轮覆盖
        _append_failures(out_dir, item_id, round_no, failures)

    log.event(
        "solve",
        "artifact",
        files=written,
        failed=[f.get("model") for f in failures],
        pool_version=cfg["pool_version"],
    )
    if not reports:
        raise StepPrerequisiteError("池内所有模型都失败了，没有任何盲解报告可评审")
    return reports, failures


def step_review(
    *,
    spec_path: Path,
    item_id: str,
    cfg: dict[str, Any],
    llm: LLMClient,
    log: RunLog,
    round_no: int = 1,
    item_started_at: float | None = None,
    out_dir: Path | None = None,
    reports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out_dir = out_dir if out_dir is not None else OUT / item_id
    item_path = out_dir / "item.json"
    if not item_path.is_file():
        raise StepPrerequisiteError(f"缺 {item_path}，先跑 --step generate")

    if reports is None:
        reports = [read_json(p) for p in sorted(out_dir.glob("solve_*.json"))]
    if not reports:
        raise StepPrerequisiteError(f"{out_dir} 里没有 solve_*.json，先跑 --step solve")

    spec = read_json(spec_path)
    constraints_path = out_dir / "constraints.json"
    if constraints_path.is_file():
        constraints = read_json(constraints_path)
    else:
        # a2 不调模型、同输入同输出，现场重算比报错更有用
        constraints = _need("a2", "build_constraints", "C")(spec, load_kb())
        write_json(constraints_path, constraints)
        log.event("review", "constraints_rebuilt")

    verdict = _need("a5", "review_item", "D")(
        spec,
        read_json(item_path),
        reports,
        constraints,
        item_id=item_id,
        round_no=round_no,
        llm=llm,
        reviewer=cfg["roles"]["review"],
        pool_version=cfg["pool_version"],
    )

    # 这三个字段属于运行层，不该让评委模型去编
    verdict.setdefault("item_id", item_id)
    verdict.setdefault("round", round_no)
    verdict["flags"] = cfg["flags"]
    verdict["elapsed_s"] = round(time.monotonic() - (item_started_at or time.monotonic()), 1)

    for warning in contracts.validate_verdict(verdict):
        log.event("review", "contract_warning", detail=warning)

    target = out_dir / "verdict.json"
    if target.is_file():
        # 不覆盖历史判定：上一轮改名留档；同名已有就再挂时间戳，绝不就地丢证据
        keep = out_dir / (f"verdict.r{round_no - 1}.json" if round_no > 1 else "verdict.prev.json")
        if keep.exists():
            keep = out_dir / f"{keep.stem}.{datetime.now():%H%M%S}.json"
        target.replace(keep)
        log.event("review", "verdict_archived", file=keep.name)

    write_json(target, verdict)
    log.event("review", "verdict", **{"class": verdict["class"]}, route_to=verdict["route_to"])
    return verdict


def _append_failures(
    out_dir: Path, item_id: str, round_no: int, failures: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """failures.json 跨轮累加。

    同一个模型只在同一轮去重：第 2 轮又挂一次要留下，说明它一直不稳，
    那不是噪音，是「池里有个模型常年调不通」的证据。
    """
    path = out_dir / "failures.json"
    existing = read_json(path) if path.is_file() else {"item_id": item_id, "failures": []}
    dropped = {(f.get("model"), f.get("effort")) for f in failures}
    records = [
        r
        for r in existing.get("failures", [])
        if not (r.get("round") == round_no and (r.get("model"), r.get("effort")) in dropped)
    ]
    for failure in failures:
        records.append({"round": round_no, "ts": now_iso(), **failure})
    write_json(path, {"item_id": item_id, "failures": records})
    return records


# ---------------------------------------------------------------- 编排

def derive_item_id(spec_path: Path, spec: dict[str, Any] | None = None) -> str:
    """S-001 → Q-001。确定性映射，重跑落在同一目录，靠 round 区分。"""
    spec_id = (spec or {}).get("spec_id") or spec_path.stem
    if not isinstance(spec_id, str) or not spec_id.startswith("S-"):
        raise ContractError(f"spec_id 应以 S- 开头，实际是 {spec_id!r}（{spec_path.name}）")
    return "Q-" + spec_id[2:]


def resolve_specs(args: argparse.Namespace) -> list[Path]:
    if args.spec:
        path = Path(args.spec)
        if not path.is_file():
            raise StepPrerequisiteError(f"规格文件不存在：{path}")
        return [path]
    found = sorted(SPEC_DIR.glob("S-*.json"))
    if not found:
        raise StepPrerequisiteError(f"{SPEC_DIR} 里没有 S-*.json（规格由 A 提供）")
    return found


def _classify(exc: BaseException) -> int:
    if isinstance(exc, ConfigError):
        return EXIT_CONFIG
    if isinstance(exc, InvariantError):
        return EXIT_INVARIANT
    if isinstance(exc, ContractError):
        return EXIT_CONTRACT
    return EXIT_STEP


def run_item(
    *,
    spec_path: Path,
    cfg: dict[str, Any],
    run_id: str,
    item_id: str | None = None,
    step: str = "all",
    round_no: int = 1,
    feedback: str | None = None,
    progress: Callable[[str, str], None] | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """跑一道题。任何异常都在这里收住，由调用方决定要不要继续下一题。

    `progress(stage, message)` 给界面报进度用；命令行不传，就不回调。
    编排只有这一份，页面和 `python run.py` 走同一条链，不许各写一套。
    """
    item_id = item_id or derive_item_id(spec_path, read_json(spec_path))
    out_dir = out_dir if out_dir is not None else OUT / item_id
    log = RunLog(out_dir / "run.log.jsonl", run_id, item_id)
    started = time.monotonic()

    def stage(name: str, message: str) -> None:
        if progress:
            progress(name, message)
        log.event("run", "stage", stage=name, message=message)

    log.event(
        "run", "item_start",
        spec=spec_path.name, run_step=step, round=round_no,
        pool_version=cfg["pool_version"],
    )

    entry: dict[str, Any] = {
        "item_id": item_id,
        "spec": spec_path.name,
        "class": None,
        "route_to": None,
        "error": None,
        "usage": None,
    }

    llm: LLMClient | None = None
    reports: list[dict[str, Any]] | None = None
    try:
        llm = LLMClient(cfg["api"], log, connection=cfg.get("connection"))
        if step in ("generate", "all"):
            stage("generate", "出题中")
            step_generate(
                spec_path=spec_path, item_id=item_id, cfg=cfg, llm=llm, log=log,
                round_no=round_no, feedback=feedback, out_dir=out_dir,
            )
        if step in ("solve", "all"):
            stage("solve", "盲解中")
            reports, _ = step_solve(item_id=item_id, cfg=cfg, llm=llm, log=log,
                                    round_no=round_no, out_dir=out_dir)
        if step in ("review", "all"):
            stage("review", "评审中")
            verdict = step_review(
                spec_path=spec_path, item_id=item_id, cfg=cfg, llm=llm, log=log,
                round_no=round_no, item_started_at=started, out_dir=out_dir, reports=reports,
            )
            entry["class"] = verdict["class"]
            entry["route_to"] = verdict["route_to"]
        entry["usage"] = dict(llm.totals)
        log.event("run", "item_end", ok=True, **entry["usage"])
        entry["exit"] = EXIT_OK
    except Exception as exc:  # 一题失败不拖垮整批；KeyboardInterrupt 除外
        entry["usage"] = dict(llm.totals) if llm else {"tokens_in": 0, "tokens_out": 0, "calls": 0}
        entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["exit"] = _classify(exc)
        log.event(
            "run", "item_failed",
            error=entry["error"][:500], exc_type=type(exc).__name__, **entry["usage"],
        )
        if not isinstance(exc, (ConfigError, ContractError, InvariantError, StepPrerequisiteError, LLMError)):
            traceback.print_exc()
    return entry


def _round_snapshot(out_dir: Path, round_no: int, *, role: str) -> dict[str, Any]:
    """把本轮产物快照到 out/<item>/rounds/r{n}.json，供结果区按轮展示（final / falseDemo / usable）。"""
    item = read_json(out_dir / "item.json") if (out_dir / "item.json").is_file() else None
    verdict = read_json(out_dir / "verdict.json") if (out_dir / "verdict.json").is_file() else None
    failures: list[dict[str, Any]] = []
    if (out_dir / "failures.json").is_file():
        raw = read_json(out_dir / "failures.json").get("failures", [])
        failures = [
            {"model": f.get("model"), "reason": f.get("reason") or f.get("error")}
            for f in raw
            if f.get("round") == round_no
        ]
    snapshot = {
        "round": round_no,
        "role": role,
        "item": item,
        "verdict": verdict,
        "failures": failures,
    }
    write_json(out_dir / "rounds" / f"r{round_no}.json", snapshot)
    return snapshot


def run_rounds(
    *,
    spec_path: Path,
    cfg: dict[str, Any],
    run_id: str,
    item_id: str | None = None,
    max_rounds: int = MAX_ROUNDS,
    progress: Callable[[str, str], None] | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """出题→盲解→评审；只有「题面级/范围级」问题才带 verdict.feedback 重出，最多 max_rounds 轮。

    重出分流（contracts.RETRYABLE_CLASSES）：broken_contradiction / broken_ambiguous /
    broken_out_of_scope 自动重出；pass 或规格/质量类（too_easy / too_hard / trap_dead /
    subquestions_unrelated）立即停——规格没变，让 A3 重出也白烧。
    每轮完成后写一份 rounds/r{n}.json 快照（role: final=通过 | falseDemo=错题不可下载 |
    usable=正确但未达标可下载）；顶层 item.json / verdict.json 始终保持最后一轮。
    返回最后一轮的 run_item entry。
    """
    item_id = item_id or derive_item_id(spec_path, read_json(spec_path))
    out_dir = out_dir if out_dir is not None else OUT / item_id
    # 重跑同一题时先清掉旧的轮次快照，避免历史轮次混进来
    rounds_dir = out_dir / "rounds"
    if rounds_dir.is_dir():
        for p in rounds_dir.glob("r*.json"):
            p.unlink()

    feedback: str | None = None
    last: dict[str, Any] = {}
    for round_no in range(1, max(1, max_rounds) + 1):
        def round_progress(stage: str, message: str, rn: int = round_no) -> None:
            if progress:
                progress(stage, f"第 {rn} 轮 · {message}")

        last = run_item(
            spec_path=spec_path,
            cfg=cfg,
            run_id=run_id,
            item_id=item_id,
            step="all",
            round_no=round_no,
            feedback=feedback,
            progress=round_progress,
            out_dir=out_dir,
        )
        if last.get("error"):
            break
        verdict_path = out_dir / "verdict.json"
        verdict = read_json(verdict_path) if verdict_path.is_file() else {}
        klass = verdict.get("class")
        role = contracts.verdict_role(klass)
        _round_snapshot(out_dir, round_no, role=role)
        if not contracts.is_retryable_class(klass):
            break
        feedback = verdict.get("feedback") or None
        if not feedback:
            break
    return last


def run_one(args: argparse.Namespace, spec_path: Path, cfg: dict[str, Any], run_id: str) -> dict[str, Any]:
    """命令行包装：参数名和 CLI 对齐。"""
    return run_item(
        spec_path=spec_path,
        cfg=cfg,
        run_id=run_id,
        item_id=args.item,
        step=args.step,
        round_no=args.round,
        feedback=args.feedback,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="炼题工坊 ItemForge")
    parser.add_argument("--spec", help="规格文件，例如 spec/S-001.json；省略则跑 spec/S-*.json 全部")
    parser.add_argument("--item", help="题目编号，例如 Q-001；默认由 spec_id 派生")
    parser.add_argument("--step", choices=["generate", "solve", "review", "all"], default="all")
    parser.add_argument("--round", type=int, default=1, help="第几轮；重跑时递增")
    parser.add_argument("--feedback", help="上一轮 verdict 的定位意见，人工触发重跑时用")
    parser.add_argument("--config", default=str(ROOT / "config" / "models.yaml"))
    args = parser.parse_args(argv)

    if args.item and not args.spec:
        print("--item 需要配合 --spec 使用（批量跑时编号由 spec_id 派生）", file=sys.stderr)
        return EXIT_CONFIG

    try:
        cfg = load_config(args.config)
        specs = resolve_specs(args)
    except (ConfigError, ContractError, StepPrerequisiteError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return _classify(exc)

    run_id = "R-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    print(f"run_id={run_id}  pool_version={cfg['pool_version']}  题目数={len(specs)}")
    flags = cfg["flags"]
    if flags["pool_single_model"]:
        print("注意：解题池全是同一个模型，跨模型一致性判据不成立（skipped）")
    elif flags["cross_model_consistency"] == "partial":
        print("注意：解题池只有 2 个模型，只能说「两个都错」，不能说「多个模型错在同一处」")

    results = [run_one(args, spec_path, cfg, run_id) for spec_path in specs]

    write_json(
        OUT / "_batch" / f"{run_id}.json",
        {
            "run_id": run_id,
            "finished_at": now_iso(),
            "pool_version": cfg["pool_version"],
            "flags": flags,
            "roles": cfg["roles"],
            "items": results,
        },
    )

    print()
    print(f"{'题目':<8}{'规格':<12}{'判定':<22}{'tokens_in':>11}{'tokens_out':>11}")
    for entry in results:
        cls = entry["class"] or ("失败" if entry["error"] else "-")
        usage = entry["usage"] or {}
        print(
            f"{entry['item_id']:<8}{entry['spec']:<12}{cls:<22}"
            f"{usage.get('tokens_in', 0):>11}{usage.get('tokens_out', 0):>11}"
        )
        if entry["error"]:
            print(f"  └ {entry['error']}")
    print(f"\n汇总：out/_batch/{run_id}.json")

    codes = [entry["exit"] for entry in results]
    return max(codes) if codes else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
