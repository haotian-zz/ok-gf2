"""旧的数字任务计划必须保持原来的索引，隐藏任务也参与索引。

fork 在 ClearMapTask 后多了 EventMapTask、TestTask 后多了 DebugTask，索引按 fork 的顺序。
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ok import OK
from ok.task.DiagnosisTask import DiagnosisTask as FrameworkDiagnosisTask
from ok.util.clazz import init_class_by_name

from src.config import config


class DebugTaskRegistrationTest(unittest.TestCase):
    def test_legacy_schedule_targets_and_visibility(self):
        registrations = config["onetime_tasks"]
        self.assertEqual(
            [name for _, name in registrations[:8]],
            [
                "DailyTask",
                "WeeklyTask",
                "ClearMapTask",
                "EventMapTask",
                "TestStartGame",
                "TestTask",
                "DebugTask",
                "DiagnosisTask",
            ],
        )
        for debug in (False, True):
            with self.subTest(debug=debug):
                executor = SimpleNamespace(debug=debug, scene=None)
                executor.onetime_tasks = [
                    init_class_by_name(module, name, executor=executor, app=None) for module, name in registrations[:8]
                ]
                runtime = SimpleNamespace(task_executor=executor)
                retired = OK.get_onetime_task(runtime, 6)
                self.assertFalse(retired.visible)
                self.assertFalse(retired.support_schedule_task)
                self.assertFalse(getattr(retired, "support_multi_account", False))
                with patch.object(retired, "log_warning") as warning:
                    retired.run()
                    warning.assert_called_once()

                diagnosis = OK.get_onetime_task(runtime, 8)
                self.assertIsInstance(diagnosis, FrameworkDiagnosisTask)
                self.assertEqual(diagnosis.visible, debug)
                self.assertTrue(all(task.visible for task in executor.onetime_tasks[:5]))

                monitor = init_class_by_name(*config["trigger_tasks"][0], executor=executor, app=None)
                self.assertEqual(monitor.visible, debug)
