"""
回主页按 ESC 之前的判断（BaseGfTask._hold_esc / esc_hold_state）。
实录 2026-12-25：主页入口淡入到一半就按 ESC，退成个人信息页，来回循环到超时。
实录 2026-12-24：登录后的圣诞贺卡整屏没有文字，ESC 关不掉。
"""

import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

source = Path(__file__).resolve().parents[1] / "src/core/BaseGfTask.py"
tree = ast.parse(source.read_text(encoding="utf-8"))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BaseGfTask")
methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_hold_esc"]
names = ("home_nav_names", "HOME_FADE_HOLD", "NO_TEXT_HOLD")
module = [
    n
    for n in tree.body
    if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in n.targets))
    or (isinstance(n, ast.FunctionDef) and n.name == "esc_hold_state")
]
ns = {"re": re}
exec(compile(ast.Module(body=module + methods, type_ignores=[]), str(source), "exec"), ns)
hold_esc, state = ns["_hold_esc"], ns["esc_hold_state"]

FADING = [
    "ELMO",
    "Campaign",
    "定向采购",
    "巡录",
    "编队",
    "活动委托",
    "班组",
]  # 13:38:11 那一帧，两个入口被 OCR 连成一个框
PROFILE = ["个人信息", "资源", "设置", "助战人形", "领取", "加密", "更换名片"]
CARD = ["BING", "SEDYWIAYAUL"]


def make_task(texts):
    task = Mock(spec=["ocr", "sleep", "click", "swipe_relative", "log_info", "debug_shot"])
    task.ocr.side_effect = lambda *a, **k: [SimpleNamespace(name=t) for t in texts]
    return task


class EscHoldTest(unittest.TestCase):
    def test_states(self):
        self.assertEqual("fading", state(FADING))
        self.assertEqual("no_text", state(CARD))
        self.assertEqual("no_text", state([]))
        self.assertIsNone(state(PROFILE))
        # 只有一个「活动」的普通页面不算主页
        self.assertIsNone(state(["活动", "领取"]))

    def test_fading_home_waits_then_gives_up(self):
        task = make_task(FADING)
        results = [hold_esc(task) for _ in range(ns["HOME_FADE_HOLD"] + 1)]
        self.assertEqual([True] * ns["HOME_FADE_HOLD"] + [False], results)
        task.click.assert_not_called()

    def test_card_is_tapped_and_dragged_between_esc(self):
        task = make_task(CARD)
        results = [hold_esc(task) for _ in range(6)]
        self.assertEqual([True, True, False, True, False, True], results)
        task.click.assert_called_once_with(0.5, 0.5, after_sleep=2)
        task.swipe_relative.assert_called_once()

    def test_normal_page_uses_esc_and_resets_count(self):
        texts = list(CARD)
        task = make_task(texts)
        hold_esc(task)
        texts[:] = PROFILE
        self.assertFalse(hold_esc(task))
        texts[:] = CARD
        self.assertTrue(hold_esc(task))
        self.assertEqual(1, task._esc_hold_count)


if __name__ == "__main__":
    unittest.main()
