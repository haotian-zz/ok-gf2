import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[1] / "src/tasks/daily/daily_activity_mixin.py"
NAMES = ("_close_furniture_showcase", "_layer_food_flow", "free_time_layer")


def load():
    node = next(n for n in ast.parse(SOURCE.read_text(encoding="utf-8")).body if isinstance(n, ast.ClassDef))
    methods = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name in NAMES]
    ns = {"re": re, "DRINK_ROUTE": "1.087-1.0-0.6"}
    exec(compile(ast.Module(body=methods, type_ignores=[]), str(SOURCE), "exec"), ns)
    return ns


NS = load()


class FurnitureShowcaseTest(unittest.TestCase):
    """实录 2026-12-27：进活动层弹「陈设精选」（右下角「前往购买」¥198），走位按键全被挡住。"""

    def screen(self, titles):
        """titles 是每次读标题区域读到的字；读到什么由待测代码自己的正则判断。"""
        task = Mock()
        task.box_of_screen.side_effect = lambda *bounds: bounds
        frames = iter(titles)

        def wait_ocr(*, match, **kwargs):
            return [SimpleNamespace(name=t) for t in next(frames) if match.search(t)]

        task.wait_ocr.side_effect = wait_ocr
        return task

    def test_closes_with_esc_and_never_clicks(self):
        task = self.screen([["陈设精选"], []])
        self.assertIs(True, NS["_close_furniture_showcase"](task))
        task.back.assert_called_once()
        task.click.assert_not_called()
        task.wait_click_ocr.assert_not_called()

    def test_no_popup_presses_nothing(self):
        # 活动层里按 ESC 会弹「是否离开活动层」，没弹窗时一个键都不能按。
        for texts in ([], ["解锁新家具"], ["陈设精选礼包已上架"]):
            with self.subTest(texts=texts):
                task = self.screen([texts])
                self.assertIs(False, NS["_close_furniture_showcase"](task))
                task.back.assert_not_called()

    def test_popup_that_stays_is_not_reported_closed(self):
        task = self.screen([["陈设精选"], ["陈设精选"]])
        self.assertIs(False, NS["_close_furniture_showcase"](task))
        task.back.assert_called_once()
        task.log_warning.assert_called_once()

    def test_title_box_covers_recorded_position(self):
        # 截图 1280x720 里标题在 (596,120)-(684,143)。
        task = self.screen([[]])
        NS["_close_furniture_showcase"](task)
        x1, y1, x2, y2 = task.box_of_screen.call_args.args
        self.assertTrue(x1 * 1280 < 596 and 684 < x2 * 1280 and y1 * 720 < 120 and 143 < y2 * 720)

    def flow(self, results, closed, entered=True):
        task = Mock()
        task.do_food_flow.side_effect = results
        task._close_furniture_showcase.side_effect = closed
        task._enter_free_time_layer.return_value = entered
        return task, NS["_layer_food_flow"](task, main_btn="制作")

    def test_popup_during_walk_reenters_layer_and_walks_again(self):
        task, result = self.flow(["entry", True], [False, True])
        self.assertIs(True, result)
        self.assertEqual(2, task.do_food_flow.call_count)
        task.ensure_main.assert_called_once()
        task._enter_free_time_layer.assert_called_once()

    def test_missing_entry_without_popup_is_not_retried(self):
        task, result = self.flow(["entry"], [False, False])
        self.assertEqual("entry", result)
        task.do_food_flow.assert_called_once()
        task.ensure_main.assert_not_called()

    def test_other_results_are_returned_as_is(self):
        for value in (True, "done", "button", "confirm"):
            with self.subTest(value=value):
                task, result = self.flow([value], [False])
                self.assertEqual(value, result)
                task.do_food_flow.assert_called_once()

    def test_failed_reentry_keeps_the_failure(self):
        task, result = self.flow(["entry"], [False, True], entered=False)
        self.assertEqual("entry", result)
        task.do_food_flow.assert_called_once()

    def test_layer_closes_popup_before_food_and_before_panel(self):
        task = Mock()
        task.config = {"活动层浇花": True}
        task.is_free_layer.return_value = True
        events = []
        task._layer_food_flow.side_effect = lambda **kw: events.append("food") or True
        task._close_furniture_showcase.side_effect = lambda: events.append("close") or False
        task.water_flowers.side_effect = lambda: events.append("water") or True
        self.assertIs(True, NS["free_time_layer"](task))
        self.assertEqual(["food", "food", "close", "water"], events)
        task.do_food_flow.assert_not_called()


if __name__ == "__main__":
    unittest.main()
