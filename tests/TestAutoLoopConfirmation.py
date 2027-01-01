"""兼容有无开始确认框的两种循环流程，正文和付费提示不能触发确认。"""

import unittest
from unittest.mock import patch

from src.tasks.daily.daily_public_mixin import DailyPublicMixin
from tests.TestAutoLoop import make_task


class AutoLoopConfirmationTest(unittest.TestCase):
    def test_direct_start(self):
        task = make_task(screens=[{}, {}, {"full": ["循环结束"]}])
        self.assertTrue(DailyPublicMixin.auto_loop(task))
        task.click.assert_called_once()
        task.ensure_main.assert_called_once()

    def test_delayed_confirmation_ignores_body_text(self):
        task = make_task(screens=[{}, {"center": ["请确认设置"]}, {}, {"center": ["确 认"]}, {"full": ["循环结束"]}])
        self.assertTrue(DailyPublicMixin.auto_loop(task))
        self.assertEqual(["开始循环", "确 认"], [call.args[0][0].name for call in task.click.call_args_list])
        self.assertIsNone(task.wait_click_ocr.call_args.kwargs["match"].search("确认设置"))

    def test_paid_confirmation_stops(self):
        task = make_task(screens=[{}, {"center": ["购买晶条", "确 认", "取消"]}])
        self.assertFalse(DailyPublicMixin.auto_loop(task))
        task.click.assert_called_once()
        task.ensure_main.assert_not_called()

    def test_timeout_does_not_mark_queue_complete(self):
        task = make_task()
        task._auto_loop_items = None
        with patch("src.tasks.daily.daily_public_mixin.AUTO_LOOP_TIMEOUT", 0):
            self.assertFalse(DailyPublicMixin.auto_loop(task))
        self.assertIsNone(task._auto_loop_items)
        task.screenshot.assert_called_with("auto_loop_timeout")
