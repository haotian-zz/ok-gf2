"""断线弹窗后方可见主页，不代表当前会话仍可继续执行日常。"""

import re
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.core.exceptions import SessionStopException
from src.tasks.DailyTaskRunner import DailyTaskRunner
from tests.TestActivityNavigation import method
from tests.TestDailyRecovery import Task


def base_module_constants():
    """fork 的 is_main/ensure_main 用到模块级常量（main_marks、剧情跳过正则等），从源码里只取赋值语句载入。"""
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "src/core/BaseGfTask.py"
    ns = {"re": re}
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            try:
                exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
            except Exception:
                pass
    return {k: v for k, v in ns.items() if not k.startswith("__")}


def base_method(name):
    """载入 BaseGfTask 的方法，并补上 fork 版本依赖的 time 和模块级常量。"""
    import time

    func = method("src/core/BaseGfTask.py", name)
    func.__globals__["time"] = time
    func.__globals__.update({k: v for k, v in base_module_constants().items() if k not in func.__globals__})
    return func


class HomeConnectionTest(unittest.TestCase):
    def home_screen(self, dialog="", markers=None):
        """保留主页背景标识，并独立控制中央连接提示的可见性。"""
        check = method("src/core/BaseGfTask.py", "is_main")
        check.__globals__["fL"] = SimpleNamespace(dog_icon="dog", message_icon="message")
        check.__globals__["SessionStopException"] = SessionStopException
        check.__globals__.update({k: v for k, v in base_module_constants().items() if k not in check.__globals__})
        task = Mock()
        task.find_one.return_value = None
        # fork 的 is_main 先处理重启/初始化失败弹窗，这里都没有
        task._handle_restart_required.return_value = False
        task._handle_init_failed.return_value = False
        markers = tuple(markers or ("整备室", "活动层", "招募"))

        def read(*, match, **kwargs):
            """将主页导航和中央断线提示作为不同识别结果。"""
            if isinstance(match, list):
                return [SimpleNamespace(name=name) for name in markers]
            if isinstance(match, re.Pattern) and match.search(dialog):
                return [SimpleNamespace(name=dialog)]
            return []

        task.ocr.side_effect = read
        task.is_main = lambda **kwargs: check(task, **kwargs)
        task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        return task

    def test_disconnect_overlay_is_not_a_usable_home(self):
        """重连失败覆盖主页时中止，不点击背景入口或返回键。"""
        task = self.home_screen("重连失败，即将返回登录界面")
        ensure_main = base_method("ensure_main")
        with self.assertRaisesRegex(SessionStopException, "重连失败"):
            ensure_main(task)
        task.click.assert_not_called()
        task.back.assert_not_called()

    def test_disconnect_overlay_is_detected_without_two_home_markers(self):
        """主页标识不足两个时，断线提示仍立即中止。"""
        task = self.home_screen("重连失败，即将返回登录界面", markers=("整备室",))
        ensure_main = base_method("ensure_main")
        with self.assertRaisesRegex(SessionStopException, "重连失败"):
            ensure_main(task)
        task.click.assert_not_called()
        task.back.assert_not_called()

    def test_normal_home_is_still_accepted(self):
        """没有断线提示的主页继续通过识别。"""
        self.assertTrue(self.home_screen().is_main())

    def test_disconnect_before_task_preserves_unprocessed_items_and_stops_later_tasks(self):
        """任务前断线保留当前及后续未处理项，并停止后续执行。"""
        screen = self.home_screen("重连失败，即将返回登录界面")
        ensure_main = base_method("ensure_main")
        task = Task()
        task.config = {"班组": True, "领任务": True}
        task.ensure_main = lambda **kwargs: ensure_main(screen, **kwargs)
        guild, rewards = Mock(), Mock()
        runner = DailyTaskRunner(task, [("班组", guild), ("领任务", rewards)])

        with self.assertRaisesRegex(SessionStopException, "重连失败"):
            runner.run()

        summary = runner.final_summary["per_round"][0]
        self.assertEqual([], summary["failed"])
        self.assertEqual(["班组", "领任务"], summary["all"])
        self.assertEqual(2, len(summary["all"]))
        self.assertEqual([], runner.final_summary["all_fail_tasks"])
        self.assertNotIn("班组", runner.failure_details.get("", {}))
        self.assertIn("重连失败", runner.final_summary["exception"])
        guild.assert_not_called()
        rewards.assert_not_called()


if __name__ == "__main__":
    unittest.main()
