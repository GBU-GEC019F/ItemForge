"""日志与原子写盘。owner: B。

一题一份 jsonl，只追加不改写。选 JSON Lines 的理由：
追加不重写历史、崩在第 N 行时前 N-1 行仍然完整、jq 能直接聚合出总 token。
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


def now_iso() -> str:
    """带时区的本地时间，报告里要能直接看出是几点跑的。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path: str | Path) -> Any:
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def write_json(path: str | Path, obj: Any) -> Path:
    """原子写：先写同目录 .tmp，再 os.replace。

    中途 Ctrl-C 不会留下半截 JSON 让人误读成「跑完了」。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


class NullLog:
    """不写盘的日志。给测试和自检脚本用，避免到处 if log is not None。"""

    def event(self, step: str, event: str, **fields: Any) -> None:
        return None


class RunLog:
    """out/<item_id>/run.log.jsonl 的写入器。

    每次 event 即一行，字段固定前缀 ts / run_id / item_id / step / event，
    其余由调用方补充（model、usage、error、files ...）。
    """

    def __init__(self, path: str | Path, run_id: str, item_id: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.item_id = item_id

    def event(self, step: str, event: str, **fields: Any) -> None:
        record: dict[str, Any] = {
            "ts": now_iso(),
            "run_id": self.run_id,
            "item_id": self.item_id,
            "step": step,
            "event": event,
        }
        record.update(fields)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
