import unittest
from pathlib import Path

from modules.a5 import ReviewEvidenceError, _classify

ROOT = Path(__file__).resolve().parent.parent


def _evidence(supported, rows, *, uniqueness="confirmed_unique"):
    return {
        "existence_and_uniqueness": {
            "existence": "confirmed_solution",
            "uniqueness": uniqueness,
            "answer_expectation": "unique_answer",
            "second_answer_witnesses": [],
            "evidence": "唯一解",
        },
        "scope_review": {"status": "in_scope"},
        "back_substitution": rows,
        "classification_evidence": {
            "supported_classes": supported,
            "not_supported_reasons": [],
            "feedback": "feedback",
        },
        "path_comparison": {"status": "evidence_insufficient", "shared_constructs": []},
    }


def _row(model="m1", satisfied=True, complete=False):
    return {
        "report_index": 0,
        "model": model,
        "answer_satisfies_conditions": satisfied,
        "complete_response_satisfies_request": complete,
        "violated": None,
        "condition_checks": [],
        "evidence": "答案对但没写证明",
    }


class CompleteResponseSemanticsTest(unittest.TestCase):
    def test_answer_right_but_incomplete_is_not_evidence_conflict(self):
        """证明题只写答案不写证明 → 唯一解下 (True, False) 合法，不再抛证据冲突。"""
        ev = _evidence(["trap_dead"], [_row(complete=False)])
        chosen = _classify(
            ev, [_report()], {"trap_capture_rate": 0.0}, True,
        )
        self.assertEqual(chosen, "trap_dead")

    def test_incomplete_answer_still_can_reach_pass_when_trap_captured(self):
        ev = _evidence(["pass"], [_row(complete=False)])
        chosen = _classify(
            ev, [_report()], {"trap_capture_rate": 0.5}, True,
        )
        self.assertEqual(chosen, "pass")

    def test_too_easy_rejected_when_any_answer_incomplete(self):
        ev = _evidence(["too_easy"], [_row(complete=False)])
        with self.assertRaises(ReviewEvidenceError) as ctx:
            _classify(ev, [_report(), _report("m2")], {"trap_capture_rate": 0.0}, True)
        self.assertIn("作答不完整", str(ctx.exception))

    def test_prompt_defines_complete_as_whole_request(self):
        text = (ROOT / "prompts" / "a5_review.md").read_text(encoding="utf-8")
        self.assertIn("整份盲解报告（`path` + `answer` 合起来看）是否完整满足题目要求", text)
        self.assertIn("证明过程写在 `path` 是正常分工", text)
        self.assertIn("A4 约定 `answer` 只写最终答案/结论", text)


def _report(model="m1"):
    return {
        "model": model,
        "verdict": "solved",
        "answer": "答案",
        "path": ["step1"],
        "budget": {"max_tokens": 4000},
        "usage": {"tokens_out": 100},
        "truncated": False,
    }


if __name__ == "__main__":
    unittest.main()
