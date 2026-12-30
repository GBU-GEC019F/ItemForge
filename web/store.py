"""本地 SQLite 台账：记录网页每次出题任务的索引与状态。owner: B。

网页新任务写在 `out/_tasks/<task_id>/`，旧题保留在 `out/<item_id>/`，
这里只存"哪次任务跑了哪道题、什么时候、什么状态"，让服务重启后还能找回历史。
不碰 a2~a5 的纯函数边界：它们不读写文件，也不 import 本模块。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "out" / "itemforge.db"

_LOCK = threading.RLock()
_CONN: sqlite3.Connection | None = None

_COLUMNS = (
    "task_id", "item_id", "spec_id", "artifact_dir", "state", "stage", "message", "error",
    "flags_json", "models_json", "verdict_class", "started_at", "finished_at", "updated_at",
)
_JSON_FIELDS = {"flags_json", "models_json"}
_DECODED = {"flags": "flags_json", "models": "models_json"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    global _CONN
    if _CONN is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CONN = sqlite3.connect(DB_PATH, check_same_thread=False)
        _CONN.row_factory = sqlite3.Row
        _CONN.execute(
            """
            CREATE TABLE IF NOT EXISTS runs (
                task_id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                spec_id TEXT,
                artifact_dir TEXT,
                state TEXT NOT NULL,
                stage TEXT,
                message TEXT,
                error TEXT,
                flags_json TEXT,
                models_json TEXT,
                verdict_class TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        # 原台账就地新增可空列，不移动旧文件或覆盖记录。
        if "artifact_dir" not in {row[1] for row in _CONN.execute("PRAGMA table_info(runs)")}:
            _CONN.execute("ALTER TABLE runs ADD COLUMN artifact_dir TEXT")
        _CONN.execute("CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC)")
        _CONN.commit()
    return _CONN


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    out = {key: row[key] for key in row.keys()}
    for friendly, raw in _DECODED.items():
        value = out.pop(raw, None)
        try:
            out[friendly] = json.loads(value) if value else None
        except (TypeError, ValueError):
            out[friendly] = None
    out["id"] = out.get("task_id")
    return out


def create_run(
    task_id: str,
    item_id: str,
    spec_id: str | None,
    models: dict[str, Any] | None,
    started_at: str | None = None,
    *,
    artifact_dir: str | None = None,
) -> None:
    """新建任务记录；重复任务号拒绝，不覆盖历史。"""
    now = started_at or _now()
    with _LOCK:
        conn = _connect()
        conn.execute(
            """
            INSERT INTO runs
                (task_id, item_id, spec_id, artifact_dir, state, stage, message, error,
                 flags_json, models_json, verdict_class, started_at, finished_at, updated_at)
            VALUES (?, ?, ?, ?, 'queued', NULL, '排队中', NULL, NULL, ?, NULL, ?, NULL, ?)
            """,
            (task_id, item_id, spec_id, artifact_dir, json.dumps(models or {}, ensure_ascii=False), now, now),
        )
        conn.commit()


def update_run(task_id: str, **fields: Any) -> None:
    """更新任务字段；只接受白名单列，dict 字段自动 JSON 化。"""
    allowed = [k for k in fields if k in _COLUMNS and k != "task_id"]
    if not allowed:
        return
    values: list[Any] = []
    sets: list[str] = []
    for key in allowed:
        value = fields[key]
        if key in _JSON_FIELDS and value is not None and not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        sets.append(f"{key} = ?")
        values.append(value)
    sets.append("updated_at = ?")
    values.append(_now())
    values.append(task_id)
    with _LOCK:
        conn = _connect()
        conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE task_id = ?", values)
        conn.commit()


def get_run(task_id: str) -> dict[str, Any] | None:
    with _LOCK:
        row = _connect().execute("SELECT * FROM runs WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _connect().execute(
            "SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (max(1, min(limit, 200)),)
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def delete_run(task_id: str) -> int:
    """仅删除指定台账记录，不按逻辑题号级联。"""
    with _LOCK:
        conn = _connect()
        cur = conn.execute("DELETE FROM runs WHERE task_id = ?", (task_id,))
        conn.commit()
        return cur.rowcount


def legacy_reference_count(item_id: str) -> int:
    with _LOCK:
        return _connect().execute(
            "SELECT COUNT(*) FROM runs WHERE item_id = ? AND artifact_dir IS NULL",
            (item_id,),
        ).fetchone()[0]


def load_all() -> list[dict[str, Any]]:
    with _LOCK:
        rows = _connect().execute("SELECT * FROM runs ORDER BY started_at DESC, rowid DESC").fetchall()
    return [_row_to_dict(row) for row in rows]


def backfill_from_out() -> int:
    """把 out/ 里已有但台账没有的题目补录为历史（task_id 用 H-<item_id>）。

    老版本没有台账，题目文件却一直在；补录后它们也能在历史列表里看到、载入、导出。
    已经补过的不会重复写。
    """
    out_dir = ROOT / "out"
    if not out_dir.is_dir():
        return 0
    added = 0
    for item_dir in sorted(out_dir.glob("Q-*")):
        item_id = item_dir.name
        if not item_dir.is_dir() or not (item_dir / "item.json").is_file():
            continue
        task_id = "H-" + item_id
        with _LOCK:
            exists = _connect().execute(
                "SELECT 1 FROM runs WHERE item_id = ? AND artifact_dir IS NULL", (item_id,)
            ).fetchone()
        if exists:
            continue

        def _read_json(path: Path) -> dict[str, Any]:
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                return value if isinstance(value, dict) else {}
            except (OSError, ValueError):
                return {}

        spec_id = _read_json(item_dir / "spec.json").get("spec_id") if (item_dir / "spec.json").is_file() else None
        verdict_class = (
            _read_json(item_dir / "verdict.json").get("class")
            if (item_dir / "verdict.json").is_file() else None
        )
        finished = datetime.fromtimestamp(item_dir.stat().st_mtime).isoformat(timespec="seconds")
        create_run(task_id, item_id, spec_id, {}, finished)
        update_run(task_id, state="done", stage="review", message="历史题目（补录）",
                   verdict_class=verdict_class, finished_at=finished)
        added += 1
    return added


def mark_interrupted() -> int:
    """服务重启时把未结束的任务标成失败（带明确原因），不伪装成仍在运行。"""
    now = _now()
    with _LOCK:
        conn = _connect()
        cur = conn.execute(
            """
            UPDATE runs
               SET state = 'failed', stage = NULL, message = '服务重启，任务未跑完',
                   error = '服务重启导致任务中断', finished_at = ?, updated_at = ?
             WHERE state IN ('queued', 'running')
            """,
            (now, now),
        )
        conn.commit()
        return cur.rowcount
