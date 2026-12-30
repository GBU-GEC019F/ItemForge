"""离线回归：导出 HTML 右侧答案卡默认隐藏，可用按钮切换。"""
import re
import unittest

from modules import exporter


class ExportAnswerToggleTest(unittest.TestCase):
    def _render(self):
        entry = {
            "item": {
                "item_id": "Q-001", "statement": "题面", "reference_answer": "$x=1$",
                "reference_solution": ["步骤一"],
            },
            "verdict": {"class": "pass"},
        }
        return exporter.render_pass_export([entry])

    def test_answer_hidden_by_default_with_toggle_above(self):
        page = self._render()
        self.assertRegex(page, r'data-toggle-answer[^>]*aria-expanded="false"[^>]*>显示答案</button>')
        self.assertRegex(page, r'<div class="answer-body" id="answer-body-0" hidden>')
        self.assertRegex(page, r'data-copy="answer"[^>]*hidden>')
        self.assertLess(page.find("data-toggle-answer"), page.find('class="md answer"'))
        # 步骤列表也在隐藏容器内
        self.assertLess(page.find('id="answer-body-0"'), page.find('class="steps"'))

    def test_toggle_handler_wired(self):
        page = self._render()
        self.assertIn('closest("[data-toggle-answer]")', page)
        self.assertIn("隐藏答案", page)


if __name__ == "__main__":
    unittest.main()
