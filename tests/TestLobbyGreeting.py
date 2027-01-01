import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from src.core.BaseGfTask import BaseGfTask
from src.core.lobby_greeting import greeting_page


def card():
    frame = np.zeros((900, 1600, 3), dtype=np.uint8)
    frame[555:630, 530:890] = (60, 90, 190)
    frame[280:335, 974:1026] = (80, 147, 185)
    frame[420:475, 940:990] = (70, 143, 184)
    return frame


def dialogue():
    frame = np.zeros((900, 1600, 3), dtype=np.uint8)
    frame[32:53, 29:57] = 255
    for y in (37, 43, 49):
        frame[y : y + 3, 38:55] = 0
    frame[850:860, 650:675] = (98, 195, 231)
    frame[850:860, 690:815] = 255
    return frame


class LobbyGreetingTest(unittest.TestCase):
    def test_requires_card_seal_and_dimmed_background(self):
        frame = card()
        self.assertEqual(greeting_page(frame), "card")
        frame[420:475, 940:990] = 0
        self.assertIsNone(greeting_page(frame))
        frame = card()
        frame[:, :400] = 220
        self.assertIsNone(greeting_page(frame))

    def test_requires_menu_and_caption(self):
        frame = dialogue()
        self.assertEqual(greeting_page(frame), "dialog")
        frame[850:860] = 0
        self.assertIsNone(greeting_page(frame))
        frame = dialogue()
        frame[:100] = 0
        self.assertIsNone(greeting_page(frame))

    def test_never_clicks_choice_or_exceeds_budget(self):
        task = SimpleNamespace(frame=card(), ocr=Mock(return_value=[]), log_info=Mock(), click_relative=Mock())
        self.assertTrue(BaseGfTask._hold_esc(task))
        task.click_relative.assert_called_once_with(0.604, 0.495, after_sleep=1.5)
        task.frame = dialogue()
        task.ocr.return_value = [SimpleNamespace(name="请选择")]
        self.assertFalse(BaseGfTask._hold_esc(task))
        task.ocr.return_value = []
        task._greeting_steps = 36
        self.assertFalse(BaseGfTask._hold_esc(task))
        task.click_relative.assert_called_once()
