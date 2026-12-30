"""离线回归：评审第一阶段独立解超预算时的兜底阶梯与角色预算覆盖。

不调用模型：用假 LLM 验证「截断→翻倍→降档」重试路径只走数据流转。
"""
import unittest
from types import SimpleNamespace

from modules import contracts
from modules.a5 import ReviewEvidenceError, _stage1_fallback_plan, review_item


class _FakeResult:
    def __init__(self, truncated: bool, data=None, reasoning_tokens=None):
        self.data = data or {}
        self.meta = SimpleNamespace(truncated=truncated, reasoning_tokens=reasoning_tokens)


class _FakeLLM:
    def __init__(self):
        self.calls = []
        self.events = []

    def chat_json(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResult(True, reasoning_tokens=77)

    def log_event(self, step, event, **fields):
        self.events.append((step, event, fields))


class A5BudgetFallbackTest(unittest.TestCase):
    def test_stage1_plan_doubles_then_downgrades(self):
        plan = _stage1_fallback_plan("high", 14400, 270.0)
        self.assertEqual(plan, [
            ("high", 14400, 270.0),
            ("high", 28800, 405.0),
            ("medium", 28800, 405.0),
        ])
        # effort 为 null 时没有档位可降，只做一次翻倍
        self.assertEqual(_stage1_fallback_plan(None, 100, 10.0), [(None, 100, 10.0), (None, 200, 15.0)])

    def test_review_stage1_retries_then_fails_with_budget_message(self):
        fake = _FakeLLM()
        item = {
            "item_id": "Q-T",
            "statement": "已知 x>0，求 x 的最小值。",
            "conditions": [{"id": "C1", "text": "x>0"}],
        }
        reviewer = {
            "model": "deepseek-v4-pro",
            "effort": "high",
            "budget": {"max_steps": 15, "max_tool_calls": 5, "max_tokens": 48000, "wall_clock_s": 900},
        }
        with self.assertRaises(ReviewEvidenceError) as ctx:
            review_item(
                {}, item, [], {}, item_id="Q-T", round_no=1,
                llm=fake, reviewer=reviewer, pool_version="P-x",
            )
        msg = str(ctx.exception)
        self.assertIn("A5 第一阶段独立求解失败", msg)
        self.assertIn("token 预算截断", msg)
        self.assertIn("已尝试", msg)
        # 第一次 45% 份额；截断后翻倍；再截断后降 effort
        self.assertEqual([c["max_tokens"] for c in fake.calls], [21600, 43200, 43200])
        self.assertEqual([c["effort"] for c in fake.calls], ["high", "high", "medium"])
        self.assertEqual([c["timeout_s"] for c in fake.calls], [405.0, 607.5, 607.5])
        # 每次兜底留痕，且记了下一次的档位/预算
        self.assertEqual(len(fake.events), 2)
        self.assertEqual(fake.events[0][:2], ("review_independent", "budget_fallback"))
        self.assertEqual(fake.events[0][2]["next_max_tokens"], 43200)
        self.assertEqual(fake.events[1][2]["next_effort"], "medium")


class RoleBudgetTest(unittest.TestCase):
    cfg = {
        "default": {"max_steps": 15, "max_tool_calls": 5, "max_tokens": 8000, "wall_clock_s": 240},
        "low": {"max_tokens": 4000, "wall_clock_s": 180},
        "high": {"max_tokens": 32000, "wall_clock_s": 600},
    }

    def test_without_override_matches_budget_for(self):
        self.assertEqual(
            contracts.role_budget("high", self.cfg, "review"),
            contracts.budget_for("high", self.cfg),
        )
        self.assertEqual(
            contracts.role_budget(None, self.cfg, "review"),
            contracts.budget_for(None, self.cfg),
        )

    def test_override_merges_over_effort_budget(self):
        cfg = {**self.cfg, "review": {"max_tokens": 48000, "wall_clock_s": 900}}
        b = contracts.role_budget("high", cfg, "review")
        self.assertEqual(b, {"max_steps": 15, "max_tool_calls": 5, "max_tokens": 48000, "wall_clock_s": 900})
        # 未写 review 的角色不受影响
        self.assertEqual(contracts.role_budget("high", cfg, "generate")["max_tokens"], 32000)

    def test_bad_override_rejected(self):
        with self.assertRaises(contracts.ConfigError):
            contracts.role_budget("high", {**self.cfg, "review": {"max_tokens": 0}}, "review")
        with self.assertRaises(contracts.ConfigError):
            contracts.role_budget("high", {**self.cfg, "review": {"nope": 1}}, "review")
        with self.assertRaises(contracts.ConfigError):
            contracts.role_budget("high", {**self.cfg, "review": "48000"}, "review")


if __name__ == "__main__":
    unittest.main()
