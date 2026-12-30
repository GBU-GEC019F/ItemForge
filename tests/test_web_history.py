"""离线回归：用临时目录和模拟流水线验证真实 Web 路由，不调用模型。"""
import copy
import importlib
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from modules.runlog import read_json, write_json
import run as pipeline
from web import store


class HistoryIsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # 在导入 app（会恢复 SQLite）之前切换到临时目录。
        if store._CONN is not None:
            store._CONN.close()
            store._CONN = None
        for obj, name, val in ((pipeline, "OUT", self.root / "out"),
                               (store, "ROOT", self.root),
                               (store, "DB_PATH", self.root / "out/itemforge.db")):
            p = patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.close_db)
        self.web = importlib.import_module("web.app")
        self.web = importlib.reload(self.web)
        self.client = TestClient(self.web.app)
        self.addCleanup(self.client.close)
        self.config = {"pool_version": "mock", "flags": {}, "budgets": {}}
        self.spec = read_json(Path(__file__).resolve().parents[1] / "spec/S-001.json")

    def close_db(self):
        if store._CONN is not None:
            store._CONN.close()
            store._CONN = None

    def test_history_independent_requests_restart_delete(self):
        barrier = threading.Barrier(2)
        def fake_rounds(*, spec_path, cfg, run_id, item_id, progress, out_dir):
            barrier.wait(timeout=5)
            statement = read_json(spec_path)["trap_spec"]["bait"]
            item = {"item_id": item_id, "statement": statement, "conditions": [],
                    "reference_answer": statement, "reference_solution": []}
            verdict = {"class": "pass", "evidence": {}, "round": 1}
            write_json(out_dir / "item.json", item)
            write_json(out_dir / "verdict.json", verdict)
            write_json(out_dir / "rounds/r1.json", {"round": 1, "role": "final",
                       "item": item, "verdict": verdict, "failures": []})
            return {"class": "pass"}
        ids = []
        with patch.object(pipeline, "load_config", return_value=self.config), \
             patch.object(self.web, "_resolve_connection", return_value={}), \
             patch.object(pipeline, "run_rounds", side_effect=fake_rounds):
            for bait in ("first-item-7A", "second-item-8B"):
                spec = copy.deepcopy(self.spec)
                spec["trap_spec"]["bait"] = bait
                res = self.client.post("/run", json={"spec": spec, "models": {}})
                self.assertEqual(res.status_code, 200, res.text)
                ids.append(res.json()["id"])
            for _ in range(200):
                statuses = [self.client.get("/status/" + tid).json() for tid in ids]
                if all(s["state"] == "done" for s in statuses):
                    break
                time.sleep(.01)
            self.assertEqual([s["state"] for s in statuses], ["done", "done"])
        self.assertNotEqual(*ids)
        first, second = ids
        self.assertEqual(len({store.get_run(t)["item_id"] for t in ids}), 1)
        self.assertNotEqual(*[store.get_run(t)["artifact_dir"] for t in ids])
        self.close_db()
        self.web = importlib.reload(self.web)
        with TestClient(self.web.app) as restarted:
            rows = {row["task_id"]: row for row in restarted.get("/history").json()["runs"]}
            self.assertEqual(set(rows), set(ids))
            for tid, bait, other in zip(ids, ("first-item-7A", "second-item-8B"), ("second-item-8B", "first-item-7A")):
                self.assertEqual(rows[tid]["spec"]["trap_spec"]["bait"], bait)
                self.assertEqual(rows[tid]["statement"], bait)
                self.assertEqual(restarted.get("/status/" + tid).json()["items"][0]["statement"], bait)
                for route in ("/export/", "/export/md/"):
                    res = restarted.get(route + tid)
                    self.assertEqual(res.status_code, 200)
                    self.assertIn(bait, res.text)
                    self.assertNotIn(other, res.text)
            deleted = restarted.delete("/history/" + first)
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(deleted.json()["removed_runs"], 1)
            self.assertTrue(deleted.json()["trashed"])
            self.assertTrue((Path(deleted.json()["trash_path"]) / "item.json").is_file())
            self.assertEqual(restarted.get("/status/" + first).status_code, 404)
            self.assertIn("second-item-8B", restarted.get("/export/" + second).text)
            self.assertEqual([r["task_id"] for r in restarted.get("/history").json()["runs"]], [second])

    def test_existing_legacy_schema_and_shared_delete(self):
        self.close_db()
        store.DB_PATH.unlink()
        with closing(sqlite3.connect(store.DB_PATH)) as conn:
            conn.execute("""CREATE TABLE runs (task_id TEXT PRIMARY KEY, item_id TEXT NOT NULL,
                spec_id TEXT, state TEXT NOT NULL, stage TEXT, message TEXT, error TEXT,
                flags_json TEXT, models_json TEXT, verdict_class TEXT, started_at TEXT NOT NULL,
                finished_at TEXT, updated_at TEXT NOT NULL)""")
            for task_id in ("T-old", "H-Q-001", "T-registered"):
                conn.execute("INSERT INTO runs (task_id,item_id,state,started_at,updated_at) VALUES (?, ?,'done','2026-12-01','2026-12-01')", (task_id, "Q-002" if task_id == "T-registered" else "Q-001"))
            conn.commit()
        legacy = pipeline.OUT / "Q-001"
        write_json(legacy / "item.json", {"statement": "legacy"})
        write_json(legacy / "spec.json", self.spec)
        write_json(pipeline.OUT / "Q-999/item.json", {"statement": "orphan"})
        write_json(pipeline.OUT / "Q-002/item.json", {"statement": "registered"})
        self.web = importlib.reload(self.web)
        self.assertIsNone(store.get_run("T-old")["artifact_dir"])
        self.assertEqual(store.backfill_from_out(), 0)
        self.assertEqual({r["task_id"] for r in store.load_all()}, {"T-old", "H-Q-001", "H-Q-999", "T-registered"})
        result = self.web.delete_history("T-old")
        self.assertTrue(result["shared_legacy"])
        self.assertTrue(legacy.is_dir())
        self.assertIsNotNone(store.get_run("H-Q-001"))
        self.assertIsNone(store.get_run("T-old"))
        result = self.web.delete_history("H-Q-001")
        self.assertTrue(result["trashed"])
        self.assertFalse(legacy.exists())
        self.assertEqual(store.backfill_from_out(), 0)


    def test_all_stages_pass_current_reports_and_explicit_path(self):
        from unittest.mock import Mock
        out_dir = pipeline.OUT / "_tasks" / "synthetic"
        out_dir.mkdir(parents=True)
        spec_path = out_dir / "spec.json"
        write_json(spec_path, self.spec)
        write_json(out_dir / "solve_old.json", {"model": "old"})
        report = {"model": "new"}
        llm = Mock(totals={"tokens_in": 0, "tokens_out": 0, "calls": 0})
        with patch.object(pipeline, "LLMClient", return_value=llm), \
             patch.object(pipeline, "step_generate") as generate, \
             patch.object(pipeline, "step_solve", return_value=([report], [])) as solve, \
             patch.object(pipeline, "step_review", return_value={"class": "pass", "route_to": None}) as review:
            result = pipeline.run_item(spec_path=spec_path, cfg={"api": {}, "pool_version": "mock"},
                                       run_id="test", item_id="Q-001", out_dir=out_dir)
        self.assertIsNone(result["error"])
        self.assertEqual(generate.call_args.kwargs["out_dir"], out_dir)
        self.assertEqual(solve.call_args.kwargs["out_dir"], out_dir)
        self.assertEqual(review.call_args.kwargs["out_dir"], out_dir)
        self.assertEqual(review.call_args.kwargs["reports"], [report])
        self.assertTrue((out_dir / "run.log.jsonl").is_file())
        self.assertFalse((pipeline.OUT / "Q-001").exists())


if __name__ == "__main__":
    unittest.main()
