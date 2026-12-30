"""FastAPI 服务，同时托管页面和接口。owner: B。

判定逻辑一行都不复制：这里只调 `run.py` 的 step_*，跟命令行走同一条链。
运行中状态放内存字典；任务索引落本地 SQLite（`web/store.py`），服务重启后可恢复历史。
新任务产物写在 out/_tasks/<task_id>/；旧题仍可以读取 out/<item_id>/。

字段形状以 `web/index.html` 顶部注释为准——页面先写好，后端对齐它，不是反过来。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config" / "models.yaml"
SCHEMA_PATH = BASE / "spec" / "spec_schema.json"

# 直接 `python web/app.py` 时 sys.path[0] 是 web/，得把仓库根加回来才能 import run
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import yaml  # noqa: E402
from fastapi import Body, FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, PlainTextResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

import run as pipeline  # noqa: E402
import modules.contracts as contracts  # noqa: E402
import modules.exporter as exporter  # noqa: E402
from modules.contracts import ConfigError, ContractError  # noqa: E402
from modules.runlog import read_json, write_json  # noqa: E402

try:
    from . import store  # noqa: E402
except ImportError:  # `python web/app.py` 直接跑时没有包上下文
    import store  # type: ignore[no-redef]  # noqa: E402

app = FastAPI(title="炼题工坊 ItemForge")

# 页面用 KaTeX 把公式选项渲染成数学排版，字体和脚本放在 web/vendor/katex。
# 只挂 vendor 一个目录，演示时断网也能渲染；目录不存在就不挂，页面会退回显示源码。
VENDOR_DIR = WEB_DIR / "vendor"
if VENDOR_DIR.is_dir():
    app.mount("/vendor", StaticFiles(directory=VENDOR_DIR), name="vendor")

_tasks: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()

# 启动恢复：SQLite 是任务索引的唯一真相源；未结束的旧任务标记为中断，不假装还在跑。
store.mark_interrupted()
store.backfill_from_out()  # 老版本没有台账，把 out/ 里已有的题补录进历史
_tasks.update({row["task_id"]: row for row in store.load_all()})


# ---------------------------------------------------------------- 静态页

@app.get("/")
def index() -> FileResponse:
    page = WEB_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(404, "web/index.html 不存在")
    return FileResponse(page, media_type="text/html; charset=utf-8")


# ---------------------------------------------------------------- 连接校验（首页用）

_YAML_PLAIN = re.compile(r"^[A-Za-z0-9_./-]+$")
_AVAILABLE_BLOCK = re.compile(r"(?m)^available:[ \t]*\n(?:[ \t]+-[^\n]*\n)+")
_DEFAULTS_BLOCK = re.compile(r"(?ms)^defaults:\s*\n.*?(?=^[A-Za-z_][\w-]*:)")


def _yaml_item(value: str) -> str:
    """模型 id 写进 yaml：纯安全字符不加引号，其余用 JSON 双引号转义。"""
    return value if _YAML_PLAIN.match(value) else json.dumps(value, ensure_ascii=False)


def _models_config_ok(available: list[str], defaults: Any) -> bool:
    cfg = {"available": available, "defaults": defaults}
    try:
        errs = contracts.validate_roles(cfg)
        combo_errs, _ = contracts.check_combo(cfg)
    except Exception:  # noqa: BLE001 —— 形状坏的 defaults 一律当作不可用
        return False
    return not errs and not combo_errs


def _fallback_defaults(old: Any, available: list[str]) -> dict[str, Any]:
    """端点换了一批模型、旧 defaults 对不上时，用新 available 拼一套合法默认。"""
    old = old if isinstance(old, dict) else {}

    def effort_of(member: Any, fallback: str) -> Any:
        e = member.get("effort") if isinstance(member, dict) else None
        return e if e in contracts.EFFORTS else fallback

    def model_of(member: Any) -> str | None:
        if isinstance(member, dict) and member.get("model") in available:
            return member["model"]
        return None

    gen_model = model_of(old.get("generate")) or available[0]
    gen = {"model": gen_model, "effort": effort_of(old.get("generate"), "high")}

    rev_model = model_of(old.get("review"))
    if rev_model == gen_model:
        rev_model = None
    if not rev_model:
        rev_model = next((m for m in available if m != gen_model), gen_model)
    rev = {"model": rev_model, "effort": effort_of(old.get("review"), "high")}

    solve: list[dict[str, Any]] = []
    seen: set[tuple[str, Any]] = set()
    old_solve = old.get("solve") if isinstance(old.get("solve"), list) else []
    for member in old_solve:
        if len(solve) >= 4:
            break
        m = model_of(member)
        if not m:
            continue
        e = effort_of(member, "low")
        if (m, e) in seen:
            continue
        seen.add((m, e))
        solve.append({"model": m, "effort": e})
    for m in available:
        if len(solve) >= 2:
            break
        for e in ("low", "medium", "high"):
            if (m, e) not in seen:
                seen.add((m, e))
                solve.append({"model": m, "effort": e})
                break
    while len(solve) < 2 and available:
        added = False
        for m in available:
            for e in ("low", "medium", "high"):
                if (m, e) not in seen:
                    seen.add((m, e))
                    solve.append({"model": m, "effort": e})
                    added = True
                    break
            if added:
                break
        if not added:
            break

    return {"generate": gen, "solve": solve, "review": rev}


def _sync_available_models(model_ids: list[str]) -> tuple[list[str], dict[str, Any]]:
    """把端点 `/models` 返回的 id 写回 config/models.yaml 的 available。

    只改 `available` 块；现有 defaults 的模型不在新列表里时，才顺带重写 defaults。
    保留文件里的注释与其它段落（api / budget 不动），也不记录 key。
    """
    available = sorted({str(m).strip() for m in model_ids if str(m).strip()})
    text = CONFIG_PATH.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise ConfigError("config/models.yaml 不是合法 YAML 字典")
    defaults = raw.get("defaults") or {}
    changed = False

    if available:
        block = "available:\n" + "".join(f"  - {_yaml_item(m)}\n" for m in available)
        new_text, n = _AVAILABLE_BLOCK.subn(block, text, count=1)
        if n != 1:
            raise ConfigError("config/models.yaml 里找不到 available 列表块")
        if new_text != text:
            text = new_text
            changed = True

        if not _models_config_ok(available, defaults):
            defaults = _fallback_defaults(defaults, available)
            dumped = yaml.safe_dump({"defaults": defaults}, allow_unicode=True, sort_keys=False)
            new_text, n = _DEFAULTS_BLOCK.subn(dumped + "\n", text, count=1)
            if n != 1:
                raise ConfigError("config/models.yaml 里找不到 defaults 块")
            text = new_text
            changed = True

    if changed:
        tmp = CONFIG_PATH.with_suffix(".yaml.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(CONFIG_PATH)
    return available, defaults


def _resolve_connection(value: Any) -> dict[str, str]:
    """把前端 connection 解析成本次实际用的 {base_url, api_key}。

    URL 与 key 都写 admin（忽略大小写）是开发者暗号：改用本机 .env + config 里的
    凭据，等价于命令行不带 connection 启动。没有 .env / 没配 key 时返回空串，
    沿用各端点既有的「请填写端点 URL 和密钥」报错，不另开反馈、不回显 key。
    """
    if contracts.is_admin_connection(value):
        from modules.llm import load_dotenv

        load_dotenv(BASE / ".env")
        raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        api_cfg = raw.get("api", {}) or {}
        base_url = str(api_cfg.get("base_url") or "").strip()
        key = ""
        for name in api_cfg.get("api_key_env") or []:
            candidate = os.environ.get(str(name), "").strip()
            if candidate:
                key = candidate
                break
        return {"base_url": base_url, "api_key": key}
    return contracts.normalize_connection(value)


@app.post("/connection/check")
def check_connection(payload: dict = Body(...)) -> dict[str, Any]:
    """首页「开始使用」用：拿填好的 base_url + key 调一次 /models 验证。

    不消耗推理额度。验证通过后把端点实际返回的模型 id 写回 config/models.yaml
    的 `available`（必要时补 defaults），之后前端拉 `/models` 就能选真实可用的模型。
    **任何错误都不回显 key**——只说能不能连、错误按类别说，不透传端点原文。
    """
    try:
        conn = _resolve_connection(payload)
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from exc

    base_url = conn["base_url"]
    api_key = conn["api_key"]
    if not base_url or not api_key:
        raise HTTPException(400, "请填写端点 URL 和密钥")

    try:
        import openai

        raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        timeout = float(raw.get("api", {}).get("timeout_s", 15))
        client = openai.OpenAI(
            base_url=base_url, api_key=api_key, timeout=min(timeout, 15), max_retries=0
        )
        items = client.models.list().data or []
        model_ids = []
        for item in items:
            mid = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
            if isinstance(mid, str) and mid.strip():
                model_ids.append(mid.strip())
    except Exception as exc:  # noqa: BLE001 —— 对外只给类别，不给原文
        name = type(exc).__name__
        if "Auth" in name or "401" in str(exc):
            raise HTTPException(400, "密钥无效或已过期，请检查后重试")
        raise HTTPException(400, f"连不上端点（{name}），请检查 URL 是否正确、网络是否可达")

    try:
        available, defaults = _sync_available_models(model_ids)
    except ConfigError as exc:
        raise HTTPException(500, f"模型列表已读取，但写入配置失败：{exc}") from exc

    return {"ok": True, "models": len(available), "available": available, "defaults": defaults}


@app.post("/connection/ping")
def ping_connection(payload: dict = Body(...)) -> dict[str, Any]:
    """轻量探活：只调端点 `/models` 判连通，**无副作用**——不改 models.yaml、不调模型。

    给主界面顶栏的状态标签定时刷新用（前端每 30 秒一次）。超时收紧到 5 秒，
    免得一次慢探活把请求挂住；任何错误都不回显 key，只给中文类别。
    """
    try:
        conn = _resolve_connection(payload)
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from exc

    base_url = conn["base_url"]
    api_key = conn["api_key"]
    if not base_url or not api_key:
        raise HTTPException(400, "请填写端点 URL 和密钥")

    try:
        import openai

        raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        timeout = float(raw.get("api", {}).get("timeout_s", 15))
        client = openai.OpenAI(
            base_url=base_url, api_key=api_key, timeout=min(timeout, 5), max_retries=0
        )
        items = client.models.list().data or []
    except Exception as exc:  # noqa: BLE001 —— 对外只给类别，不给原文
        name = type(exc).__name__
        if "Auth" in name or "401" in str(exc):
            raise HTTPException(400, "密钥无效或已过期，请检查后重试")
        raise HTTPException(400, f"连不上端点（{name}），请检查 URL 是否正确、网络是否可达")

    count = len(items or [])
    return {"ok": True, "models": count}


# ---------------------------------------------------------------- 配置与数据底

@app.get("/models")
def models() -> dict[str, Any]:
    raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    return {"available": raw.get("available", []), "defaults": raw.get("defaults", {})}


def _read_list(name: str) -> list[dict[str, Any]]:
    path = BASE / "data" / name
    if not path.is_file():
        raise HTTPException(503, f"缺 {path.name}（归 C），知识点与公式暂时读不到")
    data = read_json(path)
    if isinstance(data, dict):
        data = data.get(path.stem, [])
    if not isinstance(data, list):
        raise HTTPException(503, f"{path.name} 不是数组")
    return data


@app.get("/knowledge")
def knowledge() -> list[dict[str, Any]]:
    return [
        {"kp_id": k["kp_id"], "name": k.get("name", ""), "domain": k.get("domain", "")}
        for k in _read_list("knowledge.json")
        if k.get("kp_id")
    ]


@app.get("/formulas")
def formulas() -> list[dict[str, Any]]:
    return [
        {"formula_id": f["formula_id"], "latex": f.get("latex", "")}
        for f in _read_list("formulas.json")
        if f.get("formula_id")
    ]


@app.post("/spec/hint")
def spec_hint(payload: dict = Body(...)) -> dict[str, Any]:
    """出题简报里的轻量提示（只给前端展示，不进 feedback、不影响判定）。

    目前只有一条：诱饵命中「计算量型」词表 → 提示该陷阱可能不会被 AI 触发。
    """
    trap = payload.get("trap_spec") if isinstance(payload.get("trap_spec"), dict) else payload
    trap = {k: str(trap.get(k) or "") for k in ("bait", "target_students", "expected_wrong_answer")}
    hints: list[dict[str, str]] = []
    if contracts.computation_heavy_trap(trap):
        hints.append({
            "code": "computation_bait",
            "text": "该陷阱可能不会被 AI 触发",
            "detail": "建议再补一个结构性陷阱方向（如分类不全、隐含条件遗漏）。",
        })
    return {"hints": hints}


# ---------------------------------------------------------------- 校验

def _schema_default(path: tuple[str, ...], fallback: Any) -> Any:
    """从 schema 里取默认值，取不到就用 fallback。

    默认值只写在 `spec_spec_schema.json` 一处，页面和后端都不许再硬编码一份。
    """
    try:
        node: Any = read_json(SCHEMA_PATH)
        for key in path:
            node = node[key]
        return node
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return fallback


def _apply_spec_defaults(spec: dict[str, Any]) -> dict[str, Any]:
    """界面上不填、但流水线要有的字段，在这里补齐。

    目前只有目标难度分位：老师答不出「0.7 分位」是什么意思，MVP 也不做难度分档，
    所以表单里没有它，缺省值来自 schema 的 default。
    """
    quantile = _schema_default(
        ("properties", "difficulty_budget", "properties", "target_token_quantile", "default"), 0.7
    )
    budget = spec.get("difficulty_budget")
    if not isinstance(budget, dict):
        budget = {}
    budget.setdefault("target_token_quantile", quantile)
    spec["difficulty_budget"] = budget
    return spec


def _validate_spec(spec: dict[str, Any]) -> None:
    """schema 校验。前端已经拦过一轮，这里是防线。"""
    try:
        import jsonschema
    except ImportError:  # 没装就退化成必填键检查，不至于跑不起来
        for key in ("spec_id", "knowledge_points", "difficulty_class", "trap_spec"):
            if key not in spec:
                raise HTTPException(400, f"规格缺 {key}")
        return
    if not SCHEMA_PATH.is_file():
        raise HTTPException(503, "spec/spec_schema.json 不存在")
    schema = read_json(SCHEMA_PATH)
    try:
        jsonschema.validate(instance=spec, schema=schema)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "根"
        raise HTTPException(400, f"规格不符合模板（{where}）：{exc.message}") from exc


# ---------------------------------------------------------------- 运行

def _update(task_id: str, **fields: Any) -> None:
    with _lock:
        if task_id not in _tasks:
            return
        _tasks[task_id].update(fields)
    store.update_run(task_id, **fields)


def _worker(
    task_id: str,
    spec_path: Path,
    item_id: str,
    models: dict[str, Any],
    connection: dict[str, str],
) -> None:
    def progress(stage: str, message: str) -> None:
        _update(task_id, stage=stage, message=message)

    try:
        cfg = pipeline.load_config(CONFIG_PATH, models=models, connection=connection)
        # 当次生效的配置快照：证据得跟着产物走，不能只留在内存里
        snapshot = {
            "models": models,
            "pool_version": cfg["pool_version"],
            "flags": cfg["flags"],
            "budgets": cfg["budgets"],
        }
        out_dir = spec_path.parent
        (out_dir / "config.yaml").write_text(
            yaml.safe_dump(snapshot, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        _update(task_id, state="running", flags=cfg["flags"], message="出题中")
        entry = pipeline.run_rounds(
            spec_path=spec_path,
            cfg=cfg,
            run_id=task_id,
            item_id=item_id,
            progress=progress,
            out_dir=out_dir,
        )
        finished = datetime.now().isoformat(timespec="seconds")
        if entry.get("error"):
            _update(task_id, state="failed", error=entry["error"], message="没跑完",
                    finished_at=finished, verdict_class=entry.get("class"))
        else:
            _update(task_id, state="done", stage="review", message="跑完了",
                    finished_at=finished, verdict_class=entry.get("class"))
    except (ConfigError, ContractError) as exc:
        _update(task_id, state="failed", error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:  # noqa: BLE001 —— 线程里抛出去没人接，必须自己收住
        traceback.print_exc()
        _update(task_id, state="failed", error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now().isoformat(timespec="seconds"))


@app.post("/run")
def start_run(payload: dict = Body(...)) -> dict[str, str]:
    spec = payload.get("spec")
    models = payload.get("models")
    if not isinstance(spec, dict):
        raise HTTPException(400, "缺少 spec")
    if not isinstance(models, dict):
        raise HTTPException(400, "缺少 models")

    _validate_spec(spec)
    _apply_spec_defaults(spec)
    try:
        connection = _resolve_connection(payload.get("connection"))
        # 先校验配置，配错就别建任务——错误当场返回，别让页面等三秒才看到失败
        pipeline.load_config(CONFIG_PATH, models=models, connection=connection)
        item_id = pipeline.derive_item_id(Path("spec.json"), spec)
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ContractError as exc:
        raise HTTPException(400, str(exc)) from exc

    task_id = "T-" + uuid.uuid4().hex
    artifact_dir = f"_tasks/{task_id}"
    out_dir = _artifact_path({"id": task_id, "item_id": item_id, "artifact_dir": artifact_dir})
    out_dir.mkdir(parents=True, exist_ok=False)
    spec_path = out_dir / "spec.json"
    write_json(spec_path, spec)

    started_at = datetime.now().isoformat(timespec="seconds")
    with _lock:
        store.create_run(task_id, item_id, spec.get("spec_id"), models, started_at,
                         artifact_dir=artifact_dir)
        _tasks[task_id] = {
            "id": task_id,
            "state": "queued",
            "stage": None,
            "message": "排队中",
            "item_id": item_id,
            "artifact_dir": artifact_dir,
            "spec_id": spec.get("spec_id"),
            "flags": None,
            "error": None,
            "started_at": started_at,
        }

    threading.Thread(
        target=_worker, args=(task_id, spec_path, item_id, models, connection), daemon=True
    ).start()
    return {"id": task_id}


# ---------------------------------------------------------------- 进度

_ITEM_ID_RE = re.compile(r"^Q-[A-Za-z0-9_-]+$")
_TASK_ID_RE = re.compile(r"^T-[0-9a-f]{32}$")


def _artifact_path(task: dict[str, Any]) -> Path:
    root = pipeline.OUT.resolve()
    item_id = str(task.get("item_id") or "")
    if not _ITEM_ID_RE.fullmatch(item_id):
        raise HTTPException(400, "题目编号不合法")
    artifact = task.get("artifact_dir")
    if artifact is None:
        expected = root / item_id
    else:
        task_id = str(task.get("task_id") or task.get("id") or "")
        if not _TASK_ID_RE.fullmatch(task_id) or artifact != f"_tasks/{task_id}":
            raise HTTPException(400, "任务产物目录不合法")
        expected = root / "_tasks" / task_id
    if expected.resolve() != expected:
        raise HTTPException(400, "任务产物目录不合法")
    return expected


def _clean_verdict(verdict: Any) -> Any:
    """把 verdict 反馈里的字面量反斜杠-n 还原成换行；其余字段不动。"""
    if not isinstance(verdict, dict):
        return verdict
    out = dict(verdict)
    if isinstance(out.get("feedback"), str):
        out["feedback"] = contracts.normalize_literal_newlines(out["feedback"])
    return out


def _item_view(item_id: str, out_dir: Path) -> dict[str, Any]:
    """从 out/ 读产物拼页面要的形状。读到一半（文件还没写完）就返回空字段。"""
    view: dict[str, Any] = {
        "item_id": item_id,
        "statement": None,
        "conditions": [],
        "verdict": None,
        "failures": [],
        "novelty_warning": [],
    }
    try:
        if (out_dir / "item.json").is_file():
            item = contracts.normalize_item_texts(read_json(out_dir / "item.json"))
            view["statement"] = item.get("statement")
            view["conditions"] = item.get("conditions", [])
            view["novelty_warning"] = item.get("novelty_warning") or []
        if (out_dir / "verdict.json").is_file():
            view["verdict"] = _clean_verdict(read_json(out_dir / "verdict.json"))
        if (out_dir / "failures.json").is_file():
            raw = read_json(out_dir / "failures.json").get("failures", [])
            # 页面字段叫 reason，产物里叫 error：只在这里换一次名，别两头各记一套
            view["failures"] = [
                {"model": f.get("model"), "reason": f.get("reason") or f.get("error")} for f in raw
            ]
    except (json.JSONDecodeError, OSError):
        pass
    return view


def _round_views(item_id: str, out_dir: Path) -> list[dict[str, Any]]:
    """结果区按轮展示：每轮一个 item view（带 round / role: final | falseDemo | usable）。

    role：final=通过；falseDemo=错题（不可下载）；usable=题目正确但未达标（可下载）。
    旧产物没有 rounds/ 目录时退回单轮视图，role 由判定类别推出来。
    """
    rounds_dir = out_dir / "rounds"
    files = []
    if rounds_dir.is_dir():
        files = sorted(rounds_dir.glob("r*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    views: list[dict[str, Any]] = []
    for p in files:
        try:
            snap = read_json(p)
        except (OSError, ValueError):
            continue
        item = contracts.normalize_item_texts(snap.get("item") or {})
        views.append({
            "item_id": item_id,
            "statement": item.get("statement"),
            "conditions": item.get("conditions", []),
            "verdict": _clean_verdict(snap.get("verdict")),
            "failures": snap.get("failures") or [],
            "round": snap.get("round"),
            "role": snap.get("role"),
            "novelty_warning": item.get("novelty_warning") or [],
        })
    if views:
        return views
    view = _item_view(item_id, out_dir)
    verdict = view.get("verdict") or {}
    view["round"] = verdict.get("round", 1)
    cls = verdict.get("class")
    view["role"] = contracts.verdict_role(cls) if cls else None
    return [view]


@app.get("/status/{task_id}")
def status(task_id: str) -> dict[str, Any]:
    task = _task_or_404(task_id)
    return {
        "state": task["state"],
        "stage": task["stage"],
        "message": task["message"],
        "flags": task["flags"],
        "items": _round_views(task["item_id"], _artifact_path(task)),
        "error": task["error"],
    }


@app.get("/history")
def history(limit: int = 50) -> dict[str, Any]:
    """任务台账：新任务按独立目录读取，旧记录兼容原目录。"""
    result: list[dict[str, Any]] = []
    for row in store.list_runs(limit):
        item_id = row["item_id"]
        out_dir = _artifact_path(row)
        statement = None
        novelty_warning: list[str] = []
        item_path = out_dir / "item.json"
        if item_path.is_file():
            try:
                item_data = contracts.normalize_item_texts(read_json(item_path))
                statement = item_data.get("statement")
                novelty_warning = item_data.get("novelty_warning") or []
            except (OSError, ValueError):
                statement = None
                novelty_warning = []
        cls = (row.get("verdict_class") or _verdict_class(out_dir)) if row["state"] == "done" else None
        spec = None
        spec_path = out_dir / "spec.json"
        if spec_path.is_file():
            try:
                spec = read_json(spec_path)
            except (OSError, ValueError):
                spec = None
        result.append({
            "task_id": row["task_id"],
            "item_id": item_id,
            "spec_id": row.get("spec_id"),
            "state": row["state"],
            "stage": row.get("stage"),
            "message": row.get("message"),
            "error": row.get("error"),
            "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"),
            "verdict_class": cls,
            "role": contracts.verdict_role(cls) if cls else None,
            "statement": statement[:160] if isinstance(statement, str) else None,
            "novelty_warning": novelty_warning if isinstance(novelty_warning, list) else [],
            "spec": spec,
        })
    return {"runs": result}


@app.delete("/history/{task_id}")
def delete_history(task_id: str) -> dict[str, Any]:
    """只删除所选任务；共享旧目录仍被其它台账引用时保留文件。"""
    with _lock:
        task = store.get_run(task_id)
        if not task:
            raise HTTPException(404, "没有这个历史任务")
        item_id = task["item_id"]
        if _tasks.get(task_id, task).get("state") in ("queued", "running"):
            raise HTTPException(409, "这道题还在运行，等跑完后再删除")
        out_dir = _artifact_path(task)
        shared = task.get("artifact_dir") is None and store.legacy_reference_count(item_id) > 1
        if task.get("artifact_dir") is None and any(
            v.get("item_id") == item_id and v.get("artifact_dir") is None
            and v.get("state") in ("queued", "running") for v in _tasks.values()
        ):
            raise HTTPException(409, "共享旧目录还有任务在运行")
        trash_path: str | None = None
        if not shared and out_dir.is_dir():
            # 先移入暂存，避免删到其它任务，同时保留恢复机会。
            trash_root = pipeline.OUT.resolve() / ".trash"
            if trash_root.resolve() != trash_root:
                raise HTTPException(400, "暂存目录不合法")
            trash_root.mkdir(exist_ok=True)
            target = trash_root / f"{out_dir.name}-{uuid.uuid4().hex}"
            try:
                out_dir.rename(target)
            except OSError as exc:
                raise HTTPException(500, f"删除题目目录失败：{exc}") from exc
            trash_path = str(target)
        try:
            removed_runs = store.delete_run(task_id)
        except Exception:
            if trash_path:
                Path(trash_path).rename(out_dir)
            raise
        _tasks.pop(task_id, None)
    return {
        "ok": True, "task_id": task_id, "item_id": item_id,
        "removed_dir": bool(trash_path), "trashed": bool(trash_path),
        "trash_path": trash_path, "removed_runs": removed_runs,
        "shared_legacy": shared,
    }


# ---------------------------------------------------------------- 导出

def _markdown(text: str, filename: str) -> PlainTextResponse:
    """导出必须带 attachment。

    带了之后 `window.location = "/export/..."` 触发的是下载而不是跳转，
    页面不会因为响应体是 markdown 而被浏览器当网页渲染。
    """
    return PlainTextResponse(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _html_page(text: str, filename: str) -> PlainTextResponse:
    """HTML 导出也用 attachment，下载而不是在标签页里打开。"""
    return PlainTextResponse(
        text,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _verdict_class(out_dir: Path) -> str | None:
    path = out_dir / "verdict.json"
    if not path.is_file():
        return None
    try:
        return read_json(path).get("class")
    except (OSError, ValueError):
        return None


def _task_or_404(task_id: str) -> dict[str, Any]:
    with _lock:
        task = dict(_tasks.get(task_id) or {})
    if not task:
        row = store.get_run(task_id)
        if row:
            with _lock:
                _tasks[task_id] = row
            task = dict(row)
    if not task and _ITEM_ID_RE.fullmatch(task_id) and (_artifact_path({"item_id": task_id}) / "item.json").is_file():
        # 历史题目可以直接用 Q- 编号导出，不必知道当时的任务号
        cls = _verdict_class(_artifact_path({"item_id": task_id}))
        task = {
            "id": task_id, "state": "done", "stage": "review", "message": "历史题目",
            "item_id": task_id, "spec_id": None, "flags": None, "error": None,
            "verdict_class": cls, "started_at": None, "finished_at": None,
        }
    if not task:
        raise HTTPException(404, "没有这个任务或题目")
    return task


def _export_markdown(task_id: str) -> PlainTextResponse:
    """旧版 Markdown 导出，保留在 /export/md/{id} 兼容。"""
    task = _task_or_404(task_id)
    item_id = task["item_id"]
    filename = f"{item_id}.md"
    out_dir = _artifact_path(task)
    verdict_path = out_dir / "verdict.json"
    if task["state"] != "done" or not verdict_path.is_file():
        return _markdown("这次没有产出判定，无可导出内容。\n", filename)

    verdict = _clean_verdict(read_json(verdict_path))
    item = contracts.normalize_item_texts(
        read_json(out_dir / "item.json") if (out_dir / "item.json").is_file() else {}
    )

    cls = verdict.get("class")
    if not contracts.is_downloadable_class(cls):
        label = exporter.CLASS_TEXT.get(cls, str(cls))
        return _markdown(
            f"# {item_id} 未通过，不导出\n\n"
            f"判定：{label}（{cls}）\n\n理由：{verdict.get('feedback')}\n",
            filename,
        )

    lines = [
        f"# {item.get('item_id', task['item_id'])}（规格 {item.get('spec_id', '')}）",
        "",
    ]
    if cls != "pass":
        lines += [f"> 判定：{exporter.CLASS_TEXT.get(cls, cls)}（题目正确，未达通过标准，可下载）", ""]
    lines += [
        "## 题面",
        "",
        item.get("statement", ""),
        "",
        "## 条件",
        "",
    ]
    for cond in item.get("conditions", []):
        lines.append(f"- {cond.get('id')}：{cond.get('text')}（{cond.get('role')}）")
    lines += ["", "## 参考答案", "", item.get("reference_answer", ""), "", "## 参考解", ""]
    for i, step in enumerate(item.get("reference_solution", []), start=1):
        lines.append(f"{i}. {step}")

    evidence = verdict.get("evidence", {})
    lines += [
        "",
        "## 判定依据",
        "",
        f"- 独立对解：{evidence.get('independent_solve', '')}",
        f"- 答案唯一性：{evidence.get('uniqueness', '')}",
        f"- 陷阱捕获率：{evidence.get('trap_capture_rate')}",
        f"- 陷阱自愈率：{evidence.get('trap_self_heal_rate')}",
        "",
        "| 模型 | 答案满足全部条件 | 违反条件 |",
        "|---|---|---|",
    ]
    for row in evidence.get("back_substitution", []):
        ok = "是" if row.get("answer_satisfies_conditions") else "否"
        lines.append(f"| {row.get('model')} | {ok} | {row.get('violated') or '—'} |")
    lines += ["", f"评审意见：{verdict.get('feedback', '')}", ""]

    return _markdown("\n".join(lines), filename)


@app.get("/export/md/{task_id}", response_class=PlainTextResponse)
def export_md(task_id: str) -> PlainTextResponse:
    return _export_markdown(task_id)


@app.get("/export/{task_id}", response_class=PlainTextResponse)
def export(task_id: str) -> PlainTextResponse:
    """下载判定为 pass 的题目：单文件 HTML（Markdown 文本 + 内联 SVG，可复制题目/答案/图像）。"""
    task = _task_or_404(task_id)
    item_id = task["item_id"]
    filename = f"{item_id}.html"
    out_dir = _artifact_path(task)
    verdict_path = out_dir / "verdict.json"
    if task["state"] != "done" or not verdict_path.is_file():
        page = exporter.render_notice(
            "没有判定",
            "这次没有产出判定，无可导出内容。",
            stamp="无判定 · NO VERDICT",
            meta=f"{item_id} · 炼题工坊 ItemForge",
        )
        return _html_page(page, filename)

    verdict = _clean_verdict(read_json(verdict_path))
    item = contracts.normalize_item_texts(
        read_json(out_dir / "item.json") if (out_dir / "item.json").is_file() else {}
    )
    cls = verdict.get("class")
    if not contracts.is_downloadable_class(cls):
        label = exporter.CLASS_TEXT.get(cls, str(cls))
        page = exporter.render_notice(
            "未通过，不导出",
            f"**判定**：{label}（`{cls}`）\n\n**理由**：{verdict.get('feedback', '')}",
            stamp="未通过 · NOT PASSED",
            meta=f"{item_id} · 炼题工坊 ItemForge",
        )
        return _html_page(page, filename)

    page = exporter.render_pass_export(
        [{"item": item, "verdict": verdict, "out_dir": out_dir}]
    )
    return _html_page(page, filename)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
