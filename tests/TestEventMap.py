"""
往期活动推图（2026-10-22 用户需求）：活动列表的纯函数，OCR 文本用实机记录（2560x1440）。
纯函数从 EventMapTask 源码抠出来跑，不依赖 ok 框架。
"""

import ast
import re
import unittest
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

source = Path(__file__).resolve().parents[1] / "src/tasks/EventMapTask.py"
tree = ast.parse(source.read_text(encoding="utf-8"))
nodes = [
    n
    for n in tree.body
    if (isinstance(n, ast.FunctionDef))
    or (isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) and (t.id.isupper() or t.id.endswith("_re")) for t in n.targets))
]
ns = {"re": re, "SequenceMatcher": SequenceMatcher}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), ns)
event_cards, pick_event, same_event, event_title_on_map = (
    ns["event_cards"],
    ns["pick_event"],
    ns["same_event"],
    ns["event_title_on_map"],
)
W, H = 2560, 1440


def boxes(rows):
    return [SimpleNamespace(name=n, x=x, y=y, width=150, height=40) for n, x, y in rows]


# 实录 2026-10-22 01:50：往期活动 → 活动剧情 列表最左边
LIST = [
    ("剧情战役", 1389, 45),
    ("往期活动", 1680, 45),
    ("Supply Missions", 1968, 42),
    ("模拟作战", 2261, 45),
    ("活动剧情", 69, 193),
    ("悖论操演", 67, 323),
    ("03", 1605, 304),
    ("模拟习练", 67, 458),
    ("狂想四重奏", 667, 1083),
    ("拂晓的回响", 1205, 1081),
    ("密米尔的返演·上篇", 1691, 1085),
    ("密米尔的返演·下篇", 2235, 1088),
    ("完成度0%", 691, 1141),
    ("完成度0%", 1235, 1141),
    ("完成度0%", 1779, 1141),
    ("完成度0%", 2323, 1141),
]


class EventListTest(unittest.TestCase):
    def test_pairs_title_with_percent(self):
        cards = event_cards(boxes(LIST), W, H)
        self.assertEqual(
            [(t.name, p) for t, p in cards],
            [("狂想四重奏", 0), ("拂晓的回响", 0), ("密米尔的返演·上篇", 0), ("密米尔的返演·下篇", 0)],
        )

    def test_left_menu_and_tabs_are_not_cards(self):
        names = [t.name for t, _ in event_cards(boxes(LIST), W, H)]
        self.assertNotIn("活动剧情", names)
        self.assertNotIn("往期活动", names)

    def test_pick_first_unfinished_skipping_done(self):
        rows = [("完成度100%", 691, 1141) if r == ("完成度0%", 691, 1141) else r for r in LIST]
        cards = event_cards(boxes(rows), W, H)
        self.assertEqual(pick_event(cards, [])[0].name, "拂晓的回响")
        self.assertEqual(pick_event(cards, ["拂晓的回晌"])[0].name, "密米尔的返演·上篇")
        self.assertIsNone(pick_event([(c[0], 100) for c in cards], []))

    def test_percent_with_spaces(self):
        cards = event_cards(boxes([("狂想四重奏", 667, 1083), ("完成度 57 %", 691, 1141)]), W, H)
        self.assertEqual(cards[0][1], 57)

    def test_same_event_tolerates_ocr_typo(self):
        self.assertTrue(same_event("狂想四重秦", "狂想四重奏"))  # 实录：地图顶上的活动名
        self.assertFalse(same_event("密米尔的返演·上篇", "狂想四重奏"))
        self.assertFalse(same_event("", "狂想四重奏"))

    def test_upper_and_lower_part_are_different_events(self):
        # 上篇 / 下篇只差一个字，相似度很高；必须挑没推过的那个
        cards = event_cards(boxes(LIST), W, H)
        hit = pick_event(cards, ["狂想四重奏", "拂晓的回响", "密米尔的返演·上篇"])
        self.assertEqual(hit[0].name, "密米尔的返演·下篇")

    def test_title_on_map(self):
        # 实录 01:51：活动地图顶上「狂想四重秦」（OCR 错字）+「活动剧情」
        rows = [("狂想四重秦", 1213, 42), ("活动剧情", 1192, 79), ("MA-1-1", 968, 683)]
        self.assertEqual(event_title_on_map(boxes(rows), W, H), "狂想四重秦")

    def test_title_split_into_two_boxes(self):
        # 实录 2026-10-22：「密米尔的返演·上篇」只读出前半截，上篇被拆到另一个框
        rows = [("·上篇", 1330, 45), ("密米尔的返演", 1170, 42), ("活动剧情", 1192, 79)]
        title = event_title_on_map(boxes(rows), W, H)
        self.assertEqual(title, "密米尔的返演·上篇")
        self.assertFalse(same_event(title, "密米尔的返演·下篇"))

    def test_decorative_line_above_title(self):
        # 实录 2026-10-22 08:56：「前进吧，王牌配送员！」上面还有一行装饰字「SAKURA」，只取最上一行会读成空
        rows = [("SAKURA", 1180, 4), ("前进吧，王牌配送员！", 1150, 48), ("活动剧情", 1192, 90)]
        self.assertEqual(event_title_on_map(boxes(rows), W, H), "前进吧，王牌配送员！")
        self.assertIsNone(event_title_on_map(boxes([("SAKURA", 1180, 4), ("活动剧情", 1192, 90)]), W, H))


try:
    import cv2
    import numpy as np
except ImportError:  # mac 开发机没装 cv2，这组只在 Windows 上跑
    cv2 = None


@unittest.skipIf(cv2 is None, "需要 cv2")
class EventTabTest(unittest.TestCase):
    """实录 2026-10-22 密米尔的返演·上篇：物资还锁着，点了不切；不能看关卡名变没变，要看哪个按钮是实心的。"""

    def setUp(self):
        clear = ast.parse((Path(__file__).resolve().parents[1] / "src/tasks/ClearMapTask.py").read_text(encoding="utf-8"))
        extra = [
            n
            for n in clear.body
            if (isinstance(n, ast.FunctionDef) and n.name == "difficulty_fill")
            or (
                isinstance(n, ast.Assign)
                and any(isinstance(x, ast.Name) and x.id in ("DIFFICULTY_FILL", "DIFFICULTY_MIN_FILL") for x in n.targets)
            )
        ]
        ns["cv2"] = cv2
        exec(compile(ast.Module(body=extra, type_ignores=[]), "ClearMapTask", "exec"), ns)

    def frame(self, filled, color=(0, 110, 240)):
        img = np.full((H, W, 3), 30, np.uint8)  # 暗底
        for x in (2128, 2379):
            img[1320:1395, x - 40 : x + 160] = (79, 79, 79)  # 没选中的灰按钮（实测 V≈79）
        x = 2128 if filled == "剧情" else 2379
        img[1320:1395, x - 40 : x + 160] = color  # 默认橙色实心按钮（BGR）
        return img

    def test_filled_button_is_selected(self):
        tabs = boxes([("剧情", 2128, 1339), ("物资", 2379, 1339)])
        for want in ("剧情", "物资"):
            self.assertEqual(ns["selected_event_tab"](self.frame(want), tabs, H), want)

    def test_muted_green_button_is_selected(self):
        """实录 2026-10-22 纪念日礼赞：选中的「剧情」是灰绿色（HSV S≈70 V≈174），S>90 认不出，被当成切不过去先推了物资。"""
        tabs = boxes([("剧情", 2128, 1339), ("物资", 2379, 1339)])
        muted = cv2.cvtColor(np.uint8([[[60, 70, 174]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
        for want in ("剧情", "物资"):
            self.assertEqual(ns["selected_event_tab"](self.frame(want, muted), tabs, H), want)

    def test_bluish_gray_button_is_selected(self):
        """实录 2026-10-22 沉没夜潮：选中的「剧情」是蓝灰色（S≈26 V≈129），没颜色，只比没选中的（V≈79）亮。"""
        tabs = boxes([("剧情", 2128, 1339), ("物资", 2379, 1339)])
        for want in ("剧情", "物资"):
            self.assertEqual(ns["selected_event_tab"](self.frame(want, (129, 118, 110)), tabs, H), want)

    def test_single_tab_falls_back_to_fill(self):
        tab = boxes([("剧情", 2128, 1339)])
        self.assertEqual(ns["selected_event_tab"](self.frame("剧情"), tab, H), "剧情")
        self.assertIsNone(ns["selected_event_tab"](self.frame("物资"), tab, H))

    def test_no_filled_button(self):
        img = np.full((H, W, 3), 60, np.uint8)
        self.assertIsNone(ns["selected_event_tab"](img, boxes([("剧情", 2128, 1339), ("物资", 2379, 1339)]), H))


class EventListDragTest(unittest.TestCase):
    """实录 2026-10-22：拖列表甩出惯性，从「逃离赛博格…烟火迎春归」一下挪到「…乐园 / 沉没夜潮」，中间的「镜茧与囚蝶」被跳过。"""

    def setUp(self):
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EventMapTask")
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ("drag_event_list", "swipe_event_list")]
        self.methods = dict(ns)
        exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), self.methods)

    def run_drag(self, screens, direction=1, still=False):
        """screens：每次读列表看到的活动名，从左到右每张隔 600；still=True 表示卡片都没挪（到头了）。"""
        task = Mock()
        task.width = W
        screens = [
            [(SimpleNamespace(name=n, x=600 * i + (0 if still else 150 * k)), 0) for i, n in enumerate(names)]
            for k, names in enumerate(screens)
        ]
        task.read_event_cards.side_effect = screens
        task.swipe_event_list.side_effect = lambda d, scale=1.0: self.methods["swipe_event_list"](task, d, scale)
        return task, self.methods["drag_event_list"](task, direction)

    def test_partial_edge_cards_still_count_as_moved(self):
        """实录 2026-10-22 10:34：前后都只配上中间三张、名字相同，但卡片挪了一张的位置，不能当成到头。"""
        before = [(SimpleNamespace(name=n, x=x), 100) for n, x in (("纪念日礼赞", 1210), ("共诉隐匿时", 1755), ("烟火迎春归", 2300))]
        after = [(SimpleNamespace(name=n, x=x), 100) for n, x in (("纪念日礼赞", 660), ("共诉隐匿时", 1205), ("烟火迎春归", 1750))]
        self.assertTrue(ns["list_moved"](before, after, W))
        self.assertFalse(ns["list_moved"](before, [(SimpleNamespace(name=t.name, x=t.x + 8), p) for t, p in before], W))

    def swipes(self, task):
        return [c.args[:3:2] for c in task.swipe_relative.call_args_list]

    def test_drag_taken_as_click_returns_to_list_and_drags_again(self):
        """实录 2026-10-22 13:29：拖动被当成点击进了「共诉隐匿时」，不能当成列表到头。"""
        task = Mock()
        task.width = W
        screens = [
            [(SimpleNamespace(name=n, x=600 * i), 0) for i, n in enumerate(["纪念日礼赞", "共诉隐匿时", "烟火迎春归", "素银匿信"])],
            [],
            [(SimpleNamespace(name=n, x=600 * i), 0) for i, n in enumerate(["共诉隐匿时", "烟火迎春归", "素银匿信", "镜茧与囚蝶"])],
        ]
        task.read_event_cards.side_effect = screens
        task.on_event_list.return_value = False
        task.swipe_event_list.side_effect = lambda d, scale=1.0: self.methods["swipe_event_list"](task, d, scale)
        cards = self.methods["drag_event_list"](task, 1)
        self.assertEqual("镜茧与囚蝶", cards[-1][0].name)
        task.open_event_list.assert_called_once()

    def test_overshoot_drags_back_half(self):
        task, cards = self.run_drag(
            [
                ["逃离赛博格", "纪念日礼赞", "共诉隐匿时", "烟火迎春归"],
                ["欢乐园", "沉没夜潮", "前进吧，王牌配送员！", "虚境新始"],
                ["烟火迎春归", "镜茧与囚蝶", "欢乐园", "沉没夜潮"],
            ]
        )
        self.assertEqual([t.name for t, _ in cards], ["烟火迎春归", "镜茧与囚蝶", "欢乐园", "沉没夜潮"])
        (a1, b1), (a2, b2) = self.swipes(task)
        self.assertGreater(a1, b1)  # 先往右挪（手往左拖）
        self.assertLess(a2, b2)  # 再往回拖
        self.assertAlmostEqual(abs(a2 - b2), abs(a1 - b1) / 2)
        for c in task.swipe_relative.call_args_list:
            self.assertGreater(c.kwargs["settle_time"], 0)  # 停一下再松手，不甩惯性

    def test_normal_drag_keeps_overlap(self):
        task, cards = self.run_drag([["狂想四重奏", "拂晓的回响", "密米尔的返演·上篇"], ["密米尔的返演·上篇", "密米尔的返演·下篇", "逃离赛博格"]])
        self.assertEqual(len(self.swipes(task)), 1)
        self.assertEqual(cards[0][0].name, "密米尔的返演·上篇")

    def test_list_end_returns_none(self):
        task, cards = self.run_drag([["瑞骋迎春至", "月下安魂曲"], ["瑞骋迎春至", "月下安魂曲"]], still=True)
        self.assertIsNone(cards)


# 实录 2026-11-12 当期活动「热寂悖论」挑战模式（2560x1440）整屏 OCR：卡片上的 DT-1-1～1-5 一个都没读出来
CHALLENGE_PAGE = [
    ("热寂悖论", 1229, 45),
    ("挑战模式", 1194, 82),
    ("-", 2173, 604),
    ("断罪审判", 285, 871),
    ("断罪审判川", 741, 871),
    ("断罪审判", 1197, 871),
    ("断罪审判IV", 1653, 871),
    ("断罪审判V", 2117, 871),
    ("需要完成前置关卡", 707, 966),
    ("挑战模式仅在当前活动期间内开放", 32, 1324),
    ("号英雄难度", 2224, 1331),
]
# 同一活动的主页：右下三个模式入口（不是地图）
EVENT_HOME = [
    ("热寂悖论", 72, 180),
    ("火线突围", 248, 889),
    ("取证日程", 299, 1030),
    ("挑战模式", 1280, 1241),
    ("物资模式", 1629, 1236),
    ("剧情模式", 1987, 1241),
    ("完成度0%", 1285, 1297),
]
# 物资模式：标题是花体字只读出「模」
SUPPLY_PAGE = [("模", 1275, 90), ("已达上限", 2368, 101), ("DF-1-3", 512, 680), ("DF-1-4", 1130, 686)]
# 往期活动地图：顶上是「活动剧情」
PAST_MAP = [("SAKURA", 1270, 20), ("前进吧，王牌配送员！", 1280, 45), ("活动剧情", 1280, 82), ("MA-1-1", 500, 700)]


class LimitedEventTest(unittest.TestCase):
    def test_challenge_page_is_limited_event(self):
        self.assertEqual(ns["limited_event_mode"](boxes(CHALLENGE_PAGE), H), "挑战模式")

    def test_title_alone_is_enough(self):
        page = [row for row in CHALLENGE_PAGE if "仅在" not in row[0]]
        self.assertEqual(ns["limited_event_mode"](boxes(page), H), "挑战模式")

    def test_notice_alone_is_enough(self):
        page = [row for row in CHALLENGE_PAGE if row[0] != "挑战模式"]
        self.assertEqual(ns["limited_event_mode"](boxes(page), H), "挑战模式")

    def test_mode_buttons_on_event_home_do_not_count(self):
        self.assertIsNone(ns["limited_event_mode"](boxes(EVENT_HOME), H))

    def test_past_event_map_and_unreadable_title(self):
        self.assertIsNone(ns["limited_event_mode"](boxes(PAST_MAP), H))
        self.assertIsNone(ns["limited_event_mode"](boxes(SUPPLY_PAGE), H))

    def test_back_to_map_marks_include_challenge_notice(self):
        """打完一关回到挑战模式页，整屏 OCR 读不到关卡名，只能靠左下提示认出回到了选关页。"""
        notice = next(b for b in boxes(CHALLENGE_PAGE) if "仅在" in b.name)
        self.assertTrue(ns["challenge_notice_re"].search(notice.name))


class LimitedEventSweepTest(unittest.TestCase):
    """停在当期活动挑战模式上启动：只推这一页，推完不去往期活动列表（实录 2026-11-12 去找列表时在活动主页乱点跳过）。"""

    def setUp(self):
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EventMapTask")
        names = ("_run_sweep", "push_limited_event")
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.methods = dict(ns)
        exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), self.methods)

    def make_task(self, screen):
        task = Mock()
        task.width, task.height = W, H
        task.crash_resume = False
        task.config = {}
        task.host_task = None
        task.scan_maps.return_value = [(SimpleNamespace(name="DT-1-2"), {"DT-1-2"})]
        task.ocr.side_effect = lambda *a, **k: boxes(screen)
        task.clear_chapter.return_value = (1, ["DT-1-3"])
        task.push_limited_event.side_effect = lambda mode: self.methods["push_limited_event"](task, mode)
        return task

    def test_limited_event_only_pushes_current_page(self):
        task = self.make_task(CHALLENGE_PAGE)
        self.methods["_run_sweep"](task)
        task.prepare_chapter.assert_called_once()
        task.clear_chapter.assert_called_once()
        task.finish_chapter.assert_not_called()
        task.enter_next_event.assert_not_called()
        task.collect_event_rewards.assert_not_called()
        task.open_event_list.assert_not_called()

    def test_past_event_map_keeps_old_flow(self):
        task = self.make_task(PAST_MAP)
        task.finish_chapter.return_value = (0, [])
        task.config = {"推完继续下一个活动": False}
        self.methods["_run_sweep"](task)
        task.push_limited_event.assert_not_called()
        task.finish_chapter.assert_called_once()


# 实录 2026-12-25 天命终轨活动主页（文本是日志里的 OCR 结果，卡名位置按进度框 (544,1328) 往上排）
CURRENT_HOME = [
    ("挑战模式·上篇", 1700, 1250),
    ("挑战模式·下篇", 2150, 1250),
    ("天命终轨", 120, 1180),
    ("天命终轨·上篇", 470, 1270),
    ("天命终轨·下篇", 1000, 1270),
    ("剧情0%物资0%", 470, 1310),
    ("剧情0%物资09", 1000, 1310),
    ("未开启", 1000, 1350),
    ("驶离既定的终轨，无需再向命运追问前路。", 60, 1380),
]


class MilestoneTest(unittest.TestCase):
    def test_only_dated_unlocked_challenges(self):
        screen = boxes([("12.22 - 01.26", 190, 830), ("挑战模式・上篇", 190, 870),
                        ("未开启", 2200, 830), ("挑战模式·下篇", 2200, 870),
                        ("英雄难度", 900, 870), ("挑战模式·中篇", 980, 650)])
        self.assertEqual(list(ns["open_challenges"](screen, W, H)), ["挑战模式·上篇"])
        self.assertEqual(ns["open_challenges"](screen + boxes([("未开启", 180, 838)]), W, H), {})
        split = boxes([("12.22", 140, 830), ("-01.26", 250, 830)]) + screen[1:]
        self.assertEqual(list(ns["open_challenges"](split, W, H)), ["挑战模式·上篇"])
        self.assertFalse(ns["open_challenges"](split[1:], W, H))

    def setUp(self):
        self.page = boxes([("剧情模式·上篇", 120, 180), ("物资模式·上篇", 120, 320), ("1/1", 1570, 200)])
        self.claim = boxes([("一键领取", 2220, 1310)])

    def test_requires_mode_list_rows_and_bottom_right(self):
        check = ns["milestone_claim"]
        self.assertEqual(check(self.page + self.claim, W, H), (True, self.claim[0]))
        self.assertEqual(check(self.page, W, H), (True, None))
        self.assertEqual(check(self.page + boxes([("领取", 2240, 190)]), W, H), (False, None))
        cropped = boxes([("领取", 2240, 190), ("键领取", 2220, 1310)])
        self.assertEqual(check(self.page + cropped, W, H), (True, cropped[-1]))
        self.assertEqual(check(cropped, W, H), (False, None))
        for page in (self.page[:2], self.page[1:], self.page + boxes([("消耗", 300, 80)]), self.page + self.claim):
            self.assertEqual(check(page + self.claim, W, H), (False, None))
        self.assertIsNone(check(self.page + boxes([("一键领取", 400, 60)]), W, H)[1])

    def test_single_click_requires_popup_and_clear_page(self):
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "collect_current_milestones")
        methods = dict(ns)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), "exec"), methods)
        for popup, remains, ok in [(True, False, True), (True, True, False), (False, False, False)]:
            task = Mock(config={}, width=W, height=H)
            task.wait_ocr.side_effect = [[object()], [object()] if popup else []]
            task.ocr.side_effect = [self.page + self.claim, self.page + (self.claim if remains else []), []]
            self.assertEqual(methods["collect_current_milestones"](task, 0), ok)
            self.assertEqual(task.click.call_count, 2)


class CurrentEventCardsTest(unittest.TestCase):
    def test_reads_story_cards_only(self):
        home = [b for b in CURRENT_HOME if b[0] != "未开启"]
        cards = ns["current_event_cards"](boxes(home), W, H)
        self.assertEqual([(c[0], c[2], c[3]) for c in cards], [("天命终轨·上篇", 0, 0), ("天命终轨·下篇", 0, 0)])

    def test_card_marked_not_open_is_skipped(self):
        """实录 2026-12-25：下篇卡写着「未开启」，点了没反应，停在活动主页等了 2 分钟。"""
        cards = ns["current_event_cards"](boxes(CURRENT_HOME), W, H)
        self.assertEqual([c[0] for c in cards], ["天命终轨·上篇"])

    def test_closed_side_mode_does_not_hide_a_card(self):
        home = [("剧情0%物资0%", 470, 1310), ("未开启", 1700, 1180), ("未开启", 470, 1000)]
        self.assertEqual(len(ns["current_event_cards"](boxes(home), W, H)), 1)

    def test_percent_misread_as_nine(self):
        for text, want in (("09", 0), ("0", 0), ("100", 100), ("509", 50), ("36", 36)):
            self.assertEqual(ns["clamp_percent"](text), want)

    def test_missing_title_still_returns_card(self):
        cards = ns["current_event_cards"](boxes([("剧情75% 物资100%", 470, 1310)]), W, H)
        self.assertEqual([(c[0], c[2], c[3]) for c in cards], [("第1张", 75, 100)])


class CurrentEventSweepTest(unittest.TestCase):
    def setUp(self):
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EventMapTask")
        names = (
            "_run_sweep", "push_current_events", "push_current_card", "reenter_from_chapter_select",
            "check_current_rewards", "verify_current_reward_tab", "push_current_challenge",
        )
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.methods = dict(ns)
        self.methods.update(REWARD_LABEL_BOX=(0, 0.86, 0.2, 1), claim_label_re=re.compile("可领取"))
        exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), self.methods)

    def make_task(self, homes, counts):
        """homes: 每次打开活动主页读到的 [(卡名, 剧情%, 物资%)]，[] 表示没有更多活动。"""
        task = Mock()
        homes = iter(homes)
        task.read_open_challenges.return_value = {}
        task.open_current_event_home.side_effect = lambda index=0: [
            (n, SimpleNamespace(name=n), s, w) for n, s, w in next(homes)
        ]
        task.find_current_card.side_effect = lambda cards, name: next((c for c in cards if c[0] == name), None)
        task.enter_current_card.return_value = True
        task.clear_chapter.side_effect = [(c, []) for c in counts]
        task.push_current_card.side_effect = lambda index, name: self.methods["push_current_card"](task, index, name)
        return task

    def test_challenge_does_not_act_on_wrong_map(self):
        task = self.make_task([[("上篇", 100, 100)]], [])
        task.read_open_challenges.return_value = {"挑战模式·上篇": object()}
        task.ocr.return_value = boxes([("剧情模式", 1250, 80)])
        task.current_unfinished, task.height = [], H
        self.assertEqual(self.methods["push_current_challenge"](task, 0, "挑战模式·上篇"), 0)
        self.assertEqual(task.current_unfinished, ["挑战模式·上篇"])
        task.clear_chapter.assert_not_called()

    def test_push_until_full_then_next_card(self):
        task = self.make_task(
            [
                [("上篇", 0, 0), ("下篇", 0, 0)],
                [("上篇", 0, 0), ("下篇", 0, 0)],
                [("上篇", 100, 100), ("下篇", 0, 0)],
                [("上篇", 100, 100), ("下篇", 0, 0)],
                [("上篇", 100, 100), ("下篇", 100, 100)],
                [],
            ],
            [10, 8],
        )
        self.methods["push_current_events"](task)
        self.assertEqual(task.clear_chapter.call_count, 2)
        self.assertEqual([c.args[1] for c in task.check_current_rewards.call_args_list], ["上篇", "下篇"])
        self.assertIsNone(task.current_event)

    def test_full_card_checks_both_rewards_without_battling(self):
        task = self.make_task([[("上篇", 100, 100)], [("上篇", 100, 100)], []], [])
        task.config = {}
        task.check_current_rewards.side_effect = lambda i, n: self.methods["check_current_rewards"](task, i, n)
        task.verify_current_reward_tab.side_effect = [True, False]
        self.methods["push_current_events"](task)
        self.assertEqual([c.args[0] for c in task.switch_event_tab.call_args_list], ["剧情", "物资"])
        self.assertEqual(task.current_unfinished, ["上篇"])
        self.assertIsNone(task.current_event)
        task.clear_chapter.assert_not_called()

    def test_respects_disabled_rewards_and_stale_card(self):
        task = self.make_task([[("下篇", 100, 100)]], [])
        task.config = {"领取章节奖励": False}
        self.assertTrue(self.methods["check_current_rewards"](task, 0, "上篇"))
        task.open_current_event_home.assert_not_called()
        task.config = {}
        self.assertFalse(self.methods["check_current_rewards"](task, 0, "上篇"))
        task.enter_current_card.assert_not_called()

    def test_reward_requires_confirmation_after_claim(self):
        for text, ok in [("章节奖励已全部领取", True), ("15/15 可领取", False), ("", False), ("未全部领取", False)]:
            with self.subTest(text=text):
                task = Mock()
                task.ocr.return_value = boxes([(text, 50, 1370)]) if text else []
                self.assertEqual(self.methods["verify_current_reward_tab"](task), ok)
                task.claim_chapter_reward.assert_called_once()

    def test_stops_when_a_round_pushes_nothing(self):
        task = self.make_task([[("上篇", 75, 0)], [("上篇", 75, 0)]], [0])
        self.assertEqual(self.methods["push_current_card"](task, 0, "上篇"), 0)
        self.assertEqual(task.clear_chapter.call_count, 1)

    def test_locked_card_is_left_alone(self):
        task = self.make_task([[("下篇", 0, 0)]], [])
        task.enter_current_card.return_value = False
        self.assertEqual(self.methods["push_current_card"](task, 0, "下篇"), 0)
        task.clear_chapter.assert_not_called()

    def test_only_current_scope_never_touches_past_list(self):
        task = Mock()
        task.config = {"推哪些活动": "只推当期"}
        task.host_task = None
        self.methods["_run_sweep"](task)
        task.push_current_events.assert_called_once()
        task.enter_next_event.assert_not_called()

    def test_unfinished_cards_are_reported(self):
        """满进度只查奖励，不再打关卡。一关都没推动的算未完成。"""
        task = self.make_task(
            [
                [("上篇", 100, 100), ("中篇", 0, 0), ("下篇", 75, 0)],
                [("中篇", 0, 0)],
                [("中篇", 100, 100)],
                [("下篇", 75, 0)],
                [("下篇", 75, 0)],
                [],
            ],
            [5, 0],
        )
        self.methods["push_current_events"](task)
        self.assertEqual(task.current_cards, ["上篇", "中篇", "下篇"])
        self.assertEqual(task.current_unfinished, ["下篇"])
        self.assertEqual([c.args[1] for c in task.push_current_card.call_args_list], ["中篇", "下篇"])

    def test_daily_host_forces_current_scope(self):
        """一键日常带着跑时只推当期，不管「推哪些活动」选了什么。"""
        task = Mock()
        task.config = {"推哪些活动": "只推往期"}
        task.host_task = object()
        self.methods["_run_sweep"](task)
        task.push_current_events.assert_called_once()
        task.enter_next_event.assert_not_called()

    def test_recovery_goes_back_to_current_card(self):
        """推当期活动时丢了地图：点回活动主页上的同一张卡，不去往期活动列表。"""
        task = Mock()
        task.current_event = (0, "上篇")
        task.read_current_cards.return_value = [("上篇", SimpleNamespace(name="x"), 10, 0)]
        task.find_current_card.side_effect = lambda cards, name: cards[0]
        task.enter_current_card.return_value = True
        self.assertTrue(self.methods["reenter_from_chapter_select"](task))
        task.on_event_list.assert_not_called()


class DailyHostTest(unittest.TestCase):
    """一键日常带着推图：进展要转给一键日常，不然它的看门狗 4 分钟后会把整个日常停掉。"""

    def setUp(self):
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EventMapTask")
        names = ("push_current_for_daily", "_touch_progress", "start_watchdog")
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.calls = calls = []

        class Base:
            def _touch_progress(self):
                calls.append("touch")

            def start_watchdog(self):
                calls.append("watchdog")

        node = ast.ClassDef(name="Push", bases=[ast.Name("Base", ast.Load())], keywords=[], body=body, decorator_list=[])
        scope = {"Base": Base}
        module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        exec(compile(module, str(source), "exec"), scope)
        self.task = scope["Push"]()
        self.task.host_task = None

    def test_progress_goes_to_host_and_own_watchdog_stays_off(self):
        host = Mock()

        def run(cls):
            self.assertIs(cls, type(self.task))
            self.task.start_watchdog()
            self.task._touch_progress()
            self.task.current_cards.append("上篇")

        host.run_task_by_class.side_effect = run
        self.assertEqual(self.task.push_current_for_daily(host), (["上篇"], []))
        host._touch_progress.assert_called_once()
        self.assertEqual(self.calls, ["touch"])
        self.assertIsNone(self.task.host_task)

    def test_host_is_released_after_an_error(self):
        host = Mock()
        host.run_task_by_class.side_effect = RuntimeError("打输了")
        with self.assertRaises(RuntimeError):
            self.task.push_current_for_daily(host)
        self.assertIsNone(self.task.host_task)

    def test_standalone_run_keeps_its_watchdog(self):
        self.task.start_watchdog()
        self.assertEqual(self.calls, ["watchdog"])


if __name__ == "__main__":
    unittest.main()
