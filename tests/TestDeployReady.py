"""
部署界面还没加载完（部署人形 0/0）时先等，不点「作战开始」（BaseGfTask._wait_deploy_ready）。
实录 2026-12-25 班组要务：0/0 时点了三次都没反应，人上场后没再点，4 分钟后被看门狗停掉。
"""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

source = Path(__file__).resolve().parents[1] / "src/core/BaseGfTask.py"
cls = next(
    n
    for n in ast.parse(source.read_text(encoding="utf-8")).body
    if isinstance(n, ast.ClassDef) and n.name == "BaseGfTask"
)
method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_wait_deploy_ready")


class DeployReadyTest(unittest.TestCase):
    def run_wait(self, counts):
        clock = {"t": 0.0}
        ns = {"time": SimpleNamespace(time=lambda: clock["t"])}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), "exec"), ns)
        task = Mock()
        reads = iter(counts)
        task._deploy_count.side_effect = lambda: next(reads)
        task.sleep.side_effect = lambda s: clock.__setitem__("t", clock["t"] + s)
        return ns["_wait_deploy_ready"](task), task

    def test_waits_until_units_are_on_the_field(self):
        ready, task = self.run_wait([(0, 0), (0, 0), (3, 5)])
        self.assertTrue(ready)
        self.assertEqual(2, task.sleep.call_count)

    def test_loaded_page_and_unread_count_do_not_wait(self):
        for count in ((4, 4), (0, 4), None):
            with self.subTest(count=count):
                ready, task = self.run_wait([count])
                self.assertTrue(ready)
                task.sleep.assert_not_called()

    def test_gives_up_after_time_out(self):
        ready, task = self.run_wait([(0, 0)] * 40)
        self.assertFalse(ready)
        self.assertEqual(30, task.sleep.call_count)


if __name__ == "__main__":
    unittest.main()
