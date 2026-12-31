import importlib.util
import unittest
from pathlib import Path

from modules.a5 import _capture_measurement, _classify

ROOT = Path(__file__).resolve().parent.parent


def _report(model="m1", *, truncated=False, answer="答案", path=None, verdict="solved"):
    return {
        "model": model,
        "verdict": verdict,
        "answer": answer,
        "path": ["step1"] if path is None else path,
        "budget": {"max_tokens": 32000},
        "usage": {"tokens_out": 100},
        "truncated": truncated,
    }


def _evidence(supported):
    return {
        "existence_and_uniqueness": {
            "existence": "confirmed_solution",
            "uniqueness": "confirmed_unique",
            "answer_expectation": "unique_answer",
            "second_answer_witnesses": [],
            "evidence": "唯一解",
        },
        "scope_review": {"status": "in_scope"},
        "back_substitution": [],
        "classification_evidence": {
            "supported_classes": supported,
            "not_supported_reasons": [],
            "feedback": "feedback",
        },
        "path_comparison": {"status": "evidence_insufficient", "shared_constructs": []},
    }


class TruncatedReportToleranceTest(unittest.TestCase):
    def test_truncated_report_excluded_from_denominator_not_fatal(self):
        reports = [
            _report("a", truncated=True, answer="", path=[]),
            _report("b", answer="错误答案", path=["step"]),
            _report("c", answer="正确", path=["step"]),
        ]
        stats, measurable, measured, excluded = _capture_measurement(reports, "错误答案")
        self.assertTrue(measurable)
        self.assertEqual([r["model"] for r in measured], ["b", "c"])
        self.assertEqual([r["model"] for r in excluded], ["a"])
        self.assertEqual(stats["valid_models"], 2)
        self.assertEqual(stats["captured"], 1)
        self.assertEqual(stats["trap_capture_rate"], 0.5)

    def test_all_truncated_still_unmeasurable(self):
        reports = [_report("a", truncated=True, answer="", path=[])]
        stats, measurable, measured, excluded = _capture_measurement(reports, "错误答案")
        self.assertFalse(measurable)
        self.assertEqual(measured, [])
        self.assertEqual(len(excluded), 1)

    def test_trap_dead_without_model_claim_is_allowed(self):
        """捕获率为 0 时由统计直接判 trap_dead，不要求模型在 supported_classes 重复声称。"""
        reports = [_report("m1"), _report("m2")]
        chosen = _classify(_evidence([]), reports, {"trap_capture_rate": 0.0}, True)
        self.assertEqual(chosen, "trap_dead")

    def test_pass_without_model_claim_is_allowed(self):
        reports = [_report("m1"), _report("m2")]
        chosen = _classify(_evidence([]), reports, {"trap_capture_rate": 0.5}, True)
        self.assertEqual(chosen, "pass")

    def test_claim_for_pass_not_required_but_invalid_claim_still_rejected(self):
        """pass/trap_dead 无需声称，但模型声称 broken_contradiction 时仍要验证据。"""
        reports = [_report("m1"), _report("m2")]
        ev = _evidence(["broken_contradiction"])
        with self.assertRaises(Exception) as ctx:
            _classify(ev, reports, {"trap_capture_rate": 0.5}, True)
        self.assertIn("分类声称矛盾但无矛盾证明", str(ctx.exception))


class BudgetDecouplingTest(unittest.TestCase):
    def test_all_effort_tiers_share_same_budget(self):
        """思考档位只决定深度，预算不再随档位递减。"""
        spec = importlib.util.spec_from_file_location("run_cfg", ROOT / "run.py")
        run_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run_mod)
        cfg = run_mod.load_config(str(ROOT / "config" / "models.yaml"))
        budgets = cfg["budgets"]
        self.assertEqual(
            {b["max_tokens"] for b in budgets.values()}, {32000}
        )
        self.assertEqual(
            {b["wall_clock_s"] for b in budgets.values()}, {600}
        )


if __name__ == "__main__":
    unittest.main()
