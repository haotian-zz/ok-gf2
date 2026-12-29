"""
往期活动推图：主页「战役推进」→ 右上「往期活动」→ 左边「活动剧情」，活动卡片从左到右排，卡片下面写「完成度 xx%」。
找第一个完成度不到 100% 的活动点进去，进去后的关卡地图、关卡面板和主线一样（MA-1-1 / MS-1-1 …，「挑战 / 观看」），
所以每关怎么推、阵容怎么整理都直接沿用 ClearMapTask，这里只换「章节」层的导航：
- 主线的「章节选择页 + 章节进度」换成「活动列表 + 卡片上的完成度」；
- 「进下一章」换成「回列表找下一个完成度不到 100% 的活动」。
"""

import re
from difflib import SequenceMatcher
from typing import ClassVar

from src.core.BaseGfTask import BattleLost, map_re, nav_tabs_re
from src.core.chapter_reward import REWARD_LABEL_BOX, card_has_badge, claim_label_re, event_badges
from src.core.stage_card import challenge_page_cleared
from src.tasks.ClearMapTask import (
    BACK_TO_MAP,
    DIFFICULTY_FILL,
    DIFFICULTY_MIN_FILL,
    ClearMapTask,
    campaign_re,
    difficulty_fill,
)

event_percent_re = re.compile(r"完\s*成\s*度\s*(\d{1,3})\s*%")
event_tab_re = re.compile(r"^往期活动$")
event_story_re = re.compile(r"^活动剧情$")
map_tab_re = re.compile(r"^(剧\s*情|物\s*资)$")  # 活动地图右下的页签
# 当期活动（主页「限时开启」进去的）地图顶上正中的模式名；往期活动的地图顶上是「活动剧情」
limited_mode_re = re.compile(r"^(挑战|剧情|物资)模式$")
challenge_notice_re = re.compile(r"挑战模式仅在当前活动期间")  # 当期活动挑战模式页左下的提示
LIMITED_MODE_MAX_Y = 0.12  # 模式名在画面最上面这一条里（画面高的比例）
EVENT_TITLE_DX = 0.08  # 活动名在「完成度」正上方：中心 x 相差不超过画面宽的这个比例
EVENT_TITLE_DY = (0.02, 0.07)  # 活动名中心在「完成度」中心上方多远（画面高的比例）
# 当期活动主页（主页「限时开启」→「开启中」）上，每张剧情卡下面写「剧情0%物资0%」，卡名在它上面一点
current_percent_re = re.compile(r"剧\s*情\s*(\d{1,3})\s*[%9]?\s*物\s*资\s*(\d{1,3})\s*%?")
CURRENT_TITLE_DY = (0.0, 0.09)  # 卡名中心在进度中心上方多远（画面高的比例）
CURRENT_CLOSED_DY = 0.07  # 卡片还没开放时，进度上方或下方这么近有「未开启」
CURRENT_TITLE_DX = 0.12  # 卡名和进度中心 x 相差不超过画面宽的这个比例
CURRENT_ROUNDS = 3  # 一张卡最多推几轮（每轮推完回主页核对百分比）
EVENT_SCOPES = ("只推往期", "只推当期", "先当期后往期")
EVENT_LIST_DRAG = (0.75, 0.35)  # 拖活动列表时按住的起止 x（相对宽），一次挪两张多卡片，不会跳过
EVENT_LIST_Y = 0.45  # 拖列表的高度：卡片立绘中间
EVENT_LIST_SAME_X = 0.02  # 拖列表前后同一张卡片 x 差不超过画面宽的这个比例，算没挪动
EVENT_LIST_HOLD = 0.5  # 拖到位停多久再松手（秒），不停会甩出惯性
EVENT_LIST_MAX_DRAGS = 30  # 拖到位停住后一次只挪一张卡片（实测），18 个活动、一屏 4 张要拖 14 次
EVENT_MAX = 40  # 一次最多推多少个活动（防止死循环）
EVENT_TABS = ("剧情", "物资")  # 活动地图右下的两个页签，各是一张关卡地图
EVENT_TAB_MIN_S = 50  # 只看到一个页签时，算「实心」的饱和度门槛：纪念日礼赞的选中按钮是灰绿色（S≈70），难度按钮用的 90 认不出
EVENT_TAB_MIN_DV = 20  # 两个页签都在时，选中的要比另一个亮多少（HSV 的 V）：实测选中 129～177，没选中 74～100


def _center(b):
    return b.x + b.width / 2, b.y + b.height / 2


def event_cards(boxes, width, height):
    """
    活动列表上的卡片：每个「完成度 xx%」配上它正上方的活动名，返回 [(活动名框, 完成度)]，按 x 从左到右。
    实录 2026-10-22（2560x1440）：「狂想四重奏」(667,1083)，「完成度0%」(691,1141)。
    """
    titles = [
        b
        for b in boxes
        if not event_percent_re.search(b.name or "") and re.search(r"[一-鿿]{2,}", b.name or "")
    ]
    out = []
    for p in boxes:
        m = event_percent_re.search(p.name or "")
        if not m:
            continue
        px, py = _center(p)
        above = [
            t
            for t in titles
            if abs(_center(t)[0] - px) < EVENT_TITLE_DX * width
            and EVENT_TITLE_DY[0] * height < py - _center(t)[1] < EVENT_TITLE_DY[1] * height
        ]
        if above:
            title = min(above, key=lambda t: py - _center(t)[1])
            out.append((title, min(int(m.group(1)), 100)))
    return sorted(out, key=lambda c: c[0].x)


def clamp_percent(text):
    """
    进度百分数。「%」常被读成 9（实录 2026-12-25「物资0%」读成「物资09」）：带前导 0 的一律是 0，
    超过 100 的去掉末位（「50%」读成「509」）。
    """
    if text.startswith("0"):
        return 0
    value = int(text)
    return value // 10 if value > 100 else value


def current_event_cards(boxes, width, height):
    """
    当期活动主页上的剧情卡：每个「剧情x%物资y%」配上它上面最近的卡名，返回 [(卡名, 进度框, 剧情%, 物资%)]，按 x 从左到右。
    同一页还有「挑战模式·上篇」这类卡，没有这种进度，不会配进来。
    实录 2026-12-25「天命终轨」（2560x1440）：「天命终轨·上篇」「天命终轨·下篇」，都是「剧情0%物资0%」。
    还没开放的卡（进度旁边写着「未开启」，下篇就是）不返回：点它进不了地图，会停在活动主页干等 2 分钟。
    """
    out = []
    closed = [_center(t) for t in boxes if "未开启" in (t.name or "")]
    for p in boxes:
        m = current_percent_re.search(p.name or "")
        if not m:
            continue
        px, py = _center(p)
        if any(abs(x - px) < CURRENT_TITLE_DX * width and abs(y - py) < CURRENT_CLOSED_DY * height for x, y in closed):
            continue
        above = [
            t
            for t in boxes
            if re.search(r"[\u4e00-\u9fff]{2,}", t.name or "")
            and not re.search(r"\d+\s*%|未开启|挑战模式", t.name or "")
            and abs(_center(t)[0] - px) < CURRENT_TITLE_DX * width
            and CURRENT_TITLE_DY[0] * height < py - _center(t)[1] < CURRENT_TITLE_DY[1] * height
        ]
        title = min(above, key=lambda t: py - _center(t)[1]).name.strip() if above else f"第{len(out) + 1}张"
        out.append((title, p, clamp_percent(m.group(1)), clamp_percent(m.group(2))))
    return sorted(out, key=lambda c: c[1].x)


def open_challenges(boxes, width, height):
    """当期主页上挑战模式与剧情进度分开。只选上方带日期的入口，旁边有未开启则跳过。"""
    found = {}
    for box in boxes:
        name = re.sub(r"\s", "", box.name or "").replace("・", "·")
        if not re.fullmatch(r"挑战模式·[上中下]篇", name):
            continue
        x, y = _center(box)
        nearby = [
            re.sub(r"\s", "", b.name or "") for b in boxes
            if abs(_center(b)[0] - x) < 0.09 * width and 0 < y - _center(b)[1] < 0.055 * height
        ]
        if any("未开启" in s for s in nearby):
            continue
        # 实录 12-29 全屏识别把 12.22 和 -01.26 读成了两个框，半屏能读成一条。
        date = r"\d{1,2}\.\d{1,2}"
        if any(re.fullmatch(date + r"[-~至]" + date, s) for s in nearby) or (
            any(re.fullmatch(date, s) for s in nearby)
            and any(re.fullmatch(r"[-~至]" + date, s) for s in nearby)
        ):
            found[name] = box
    return found


def milestone_claim(boxes, width, height):
    """奠基纪行页限定：左侧模式页签、任务目标与右下按钮必须同时出现。"""
    tabs, buttons, rows = set(), [], False
    for b in boxes:
        text = re.sub(r"\s", "", b.name or "")
        x, y = _center(b)
        if re.search("购买|付费|消耗|兑换|自选|解锁高级", text):
            return False, None
        if x < 0.2 * width and re.match(r"^(剧情|物资|挑战)模式", text):
            tabs.add(text[:2])
        if 0.2 * width < x < 0.7 * width and re.search(r"通关(剧情|物资|挑战)模式关卡|^[01]/1$", text):
            rows = True
        # 12-29 实录：整屏和右下角都稳定读成了「键领取」，行内按钮则是「领取」。
        if re.fullmatch(r"[一—-]?键领取", text) and x > 0.8 * width and y > 0.85 * height:
            buttons.append(b)
    if len(tabs) < 2 or not rows or len(buttons) > 1:
        return False, None
    if not buttons and any(
        (b.name or "").strip() == "领取" and _center(b)[0] > 0.8 * width for b in boxes
    ):
        return False, None  # 单行还有可领取提示，不能记成没有奖励
    return True, buttons[0] if buttons else None


def same_event(a, b):
    """活动名 OCR 常错一两个字（实录「狂想四重奏」读成「狂想四重秦」），按相似度比；上 / 中 / 下篇不同算两个。"""
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b:
        return False
    pa, pb = re.search(r"[上中下]篇", a), re.search(r"[上中下]篇", b)
    if pa and pb and pa.group(0) != pb.group(0):
        return False  # 「密米尔的返演·上篇 / 下篇」只差一个字，是两个活动
    return a in b or b in a or SequenceMatcher(None, a, b).ratio() >= 0.6


def list_moved(before, after, width):
    """
    拖活动列表前后的卡片 [(活动名框, 完成度)]：有同一个活动 x 挪了、或者一张都对不上，算挪动了；同名卡片都还在原位算没挪（到头了）。
    实录 2026-10-22：一次只挪一张时，边上半张卡片读成「离赛博格 / 成度100%」配不上对，新露出的「素银匿信」只读到「完成度」，
    前后都只剩中间三张、名字一样，按名字比被当成到头，后面三个活动没推就收工了。
    """
    if not before or not after:
        return [t.name for t, _ in before] != [t.name for t, _ in after]
    shared = [(a, b) for a, _ in after for b, _ in before if same_event(a.name, b.name)]
    return not shared or any(abs(a.x - b.x) > EVENT_LIST_SAME_X * width for a, b in shared)


def pick_event(cards, skip):
    """第一个完成度不到 100%、这次还没放弃过的活动。"""
    for title, percent in cards:
        if percent < 100 and not any(same_event(title.name, s) for s in skip):
            return title, percent
    return None


def limited_event_mode(boxes, height):
    """
    停着的是不是当期活动的地图，是就返回模式名（挑战模式 / 剧情模式 / 物资模式），不是返回 None。
    当期活动地图顶上正中是「活动名 / 挑战模式」，挑战模式左下还有「挑战模式仅在当前活动期间内开放」；
    往期活动地图顶上是「活动名 / 活动剧情」。
    实录 2026-11-12 热寂悖论挑战模式（2560x1440）：「挑战模式」(1194,82)，左下提示 (32,1324)；
    物资模式的标题是花体字，只读出「模」，这种认不出就按往期活动处理。
    """
    for b in boxes:
        name = re.sub(r"\s", "", b.name or "")
        if challenge_notice_re.search(name):
            return "挑战模式"
        if limited_mode_re.match(name) and b.y < LIMITED_MODE_MAX_Y * height:
            return name
    return None


def event_title_on_map(boxes, width, height):
    """
    活动地图顶部正中：小字活动名在「活动剧情」上面一行。同一行可能被 OCR 拆成几个框
    （实录 2026-10-22「密米尔的返演·上篇」只读出「密米尔的返演」，上篇 / 下篇分不清），按 x 拼起来。
    活动名上面可能还有一行装饰英文（实录「前进吧，王牌配送员！」上面是「SAKURA」），从上往下取第一行有中文的。
    """
    cands = sorted(
        (
            b
            for b in boxes
            if b.y < 0.06 * height
            and 0.3 * width < _center(b)[0] < 0.7 * width
            and (b.name or "").strip()
            and not event_story_re.search(b.name or "")
        ),
        key=lambda b: b.y,
    )
    while cands:
        top = cands[0]
        line = [b for b in cands if abs(_center(b)[1] - _center(top)[1]) < 0.015 * height]
        title = "".join(b.name.strip() for b in sorted(line, key=lambda b: b.x))
        if re.search(r"[\u4e00-\u9fff]{2,}", title):
            return title
        cands = [b for b in cands if b not in line]
    return None


def button_brightness(frame, box, height):
    """按钮文字周围一块的平均亮度（HSV 的 V，取 BGR 三通道最大值），区域和 difficulty_fill 一样。"""
    cx, cy = box.x + box.width / 2, box.y + box.height / 2
    dx, dy = DIFFICULTY_FILL[0] * height, DIFFICULTY_FILL[1] * height
    region = frame[max(0, int(cy - dy)) : int(cy + dy), max(0, int(cx - dx)) : int(cx + dx)]
    return float(region.max(axis=2).mean()) if region.size else 0.0


def selected_event_tab(frame, boxes, height):
    """
    「剧情」「物资」哪个是选中的；认不出返回 None。
    选中按钮的颜色每个活动不一样：狂想四重奏橙色、拂晓的回响青色、纪念日礼赞灰绿色、沉没夜潮蓝灰色（饱和度只有 26），
    但都比没选中的灰底亮。所以两个页签都在时比亮度：实测 2560x1440 选中 129～177，没选中 74～100。
    只看到一个页签时退回看是不是实心彩色。
    """
    tabs = {re.sub(r"\s", "", b.name or ""): b for b in boxes}
    tabs = {name: b for name, b in tabs.items() if name in EVENT_TABS}
    if len(tabs) == 2:
        (best, v1), (_, v2) = sorted(
            ((name, button_brightness(frame, b, height)) for name, b in tabs.items()), key=lambda t: -t[1]
        )
        return best if v1 - v2 >= EVENT_TAB_MIN_DV else None
    for name, b in tabs.items():
        if difficulty_fill(frame, b, height, EVENT_TAB_MIN_S) > DIFFICULTY_MIN_FILL:
            return name
    return None


class EventMapTask(ClearMapTask):
    # 当期活动挑战模式页的关卡卡片整屏 OCR 读不出名字（亮白卡 / 暗卡），打完回到这页时认左下角的提示
    BACK_TO_MAP: ClassVar[list] = [*BACK_TO_MAP, challenge_notice_re]
    MAP_MARKS: ClassVar[list] = [map_re, challenge_notice_re]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "往期活动推图"
        self.description = (
            "从主页、作战页或活动列表启动：进第一个完成度不到 100% 的往期活动推图，推完回列表找下一个；"
            "停在活动地图上启动就先推当前这个；停在当期活动（限时开启）的挑战 / 剧情 / 物资模式上启动，只推这一页"
        )
        for key in ("推完继续下一章", "难度", "英雄难度"):
            self.default_config.pop(key, None)
            self.config_description.pop(key, None)
        self.config_type.pop("难度", None)
        self.default_config["推完继续下一个活动"] = True
        self.config_description["推完继续下一个活动"] = (
            "当前活动推完（或剩下的关都推不动）后，回往期活动列表进下一个完成度不到 100% 的活动继续推"
        )
        self.default_config["看心智回溯"] = True
        self.config_description["看心智回溯"] = (
            "活动「剧情」页签左边有「心智回溯」（第 8 期起）时，把能看的剧情一条条播放（跳过）领抽卡资源\n"
            "开着「推完继续下一个活动」时，推完还会把列表上右上角带「!」（奖励没领完）的活动逐个进去领章节奖励和心智回溯"
        )
        self.default_config["推哪些活动"] = EVENT_SCOPES[0]
        self.config_type["推哪些活动"] = {"type": "drop_down", "options": list(EVENT_SCOPES)}
        self.config_description["推哪些活动"] = (
            "只推往期：按往期活动列表从左往右推\n"
            "只推当期：从主页「限时开启」进正在开启的活动，把剧情、物资进度不到 100% 的每一张卡（上篇 / 下篇）推完\n"
            "先当期后往期：当期推完再推往期"
        )
        self.event_name = None
        self.current_event = None  # 正在推的当期活动卡名；不为空时恢复现场走当期活动主页，不去往期列表
        self.skipped_events = []  # 这次推过 / 推不动的活动，不再回头选
        self.host_task = None  # 一键日常带着跑时是 DailyTask，见 push_current_for_daily
        self.current_cards = []  # 这次见到的当期活动剧情卡名
        self.current_unfinished = []  # 进度不足，或还有待核实的章节奖励

    # ------------------------------------------------------------------ 一键日常
    def push_current_for_daily(self, host):
        """
        一键日常里推当期活动：只推当期，不管「推哪些活动」怎么选。返回 (见到的剧情卡, 进度或奖励待核查的卡)。
        执行器里在跑的是一键日常，它的看门狗只看它自己的进展，所以这里的进展都转给它；本任务自己的看门狗不起
        （停的是本任务，拦不住一键日常）。
        """
        self.host_task = host
        self.current_cards, self.current_unfinished = [], []
        try:
            host.run_task_by_class(type(self))
        finally:
            self.host_task = None
        return list(self.current_cards), list(self.current_unfinished)

    def _touch_progress(self):
        super()._touch_progress()
        if host := getattr(self, "host_task", None):
            host._touch_progress()

    def start_watchdog(self, *args, **kwargs):
        if self.host_task is None:
            super().start_watchdog(*args, **kwargs)

    # ------------------------------------------------------------------ 主流程
    def _run_sweep(self):
        self.event_name = None
        self.current_event = None
        scope = EVENT_SCOPES[1] if self.host_task else self.config.get("推哪些活动") or EVENT_SCOPES[0]
        if scope != EVENT_SCOPES[0]:
            self.push_current_events()
            if scope == EVENT_SCOPES[1]:
                return
            self.ensure_main()
        if not getattr(self, "crash_resume", False):
            # 游戏崩溃重跑时保留：已经推完/推不动的活动不用再进去核对一遍（95% 的活动每个要几分钟）
            self.skipped_events = []
        if self.scan_maps():
            self.event_name = event_title_on_map(self.ocr(box="top") or [], self.width, self.height)
            if mode := limited_event_mode(self.ocr() or [], self.height):
                self.push_limited_event(mode)
                return
            self.log_info(f"停在活动「{self.event_name or '?'}」的地图上，先推这个", notify=True)
        elif not self.enter_next_event():
            self.log_info("往期活动都推到 100% 了", notify=True)
            self.collect_event_rewards()
            return
        total = 0
        for _ in range(EVENT_MAX):
            self.ensure_map()
            self.prepare_chapter()
            count, locked = self.finish_chapter()
            total += count
            self.log_info(f"活动「{self.event_name or '?'}」本次推进 {count} 关，未解锁 {locked or '无'}", notify=True)
            if self.event_name:
                self.skipped_events.append(self.event_name)
            if not self.config.get("推完继续下一个活动", True):
                break
            if not self.enter_next_event():
                self.log_info("没有完成度不到 100% 的往期活动了", notify=True)
                self.collect_event_rewards()
                break
        self.log_info(f"往期活动推图完成, 本次推进 {total} 关", notify=True)

    # ------------------------------------------------------------------ 当期活动
    def open_current_event_home(self, index=0):
        """
        主页「限时开启」→ 第 index 个「开启中」，等到主页上出现「剧情x%物资y%」的卡，返回这些卡；进不去或没有这种卡返回 []。
        """
        self.ensure_main()
        if not self.wait_click_ocr(
            match=["限时开启"], box="top_right", after_sleep=2, raise_if_not_found=False, time_out=4
        ):
            return []
        opened = self.wait_ocr(match=["开启中"], box="bottom_left", time_out=4, raise_if_not_found=False) or []
        if index >= len(opened):
            return []
        self.click(sorted(opened, key=lambda b: (b.y, b.x))[index], after_sleep=2)
        cards = self.wait_until(self.read_current_cards, time_out=20, raise_if_not_found=False) or []
        if cards:
            self.sleep(1)  # 卡片有入场动画，停稳再读一次
            cards = self.read_current_cards() or cards
        return cards

    def read_current_cards(self):
        self.next_frame()
        return current_event_cards(self.ocr() or [], self.width, self.height)

    def push_current_events(self):
        """
        推当期活动：每张剧情卡推「剧情」「物资」两个页签，推完回活动主页核对百分比，不到 100% 且上一轮推动过就再推一轮。
        实录 2026-12-25：新一期活动没打过时，一键日常的「活动自律」点物资最后一关只有「需要完成前置关卡」，要先把关卡打通。
        """
        total, index = 0, 0
        self.current_cards, self.current_unfinished = [], []
        while cards := self.open_current_event_home(index):
            self.debug_shot("current_event_home", [c[1] for c in cards])
            self.log_info(
                "当期活动: " + "，".join(f"{name} 剧情{s}% 物资{w}%" for name, _, s, w in cards), notify=True
            )
            challenges = self.read_open_challenges()
            for name, _, story, supply in cards:
                self.current_cards.append(name)
                if min(story, supply) < 100:
                    total += self.push_current_card(index, name)
                elif not self.check_current_rewards(index, name):
                    self.current_unfinished.append(name)
            for name in challenges:
                total += self.push_current_challenge(index, name)
            if not self.collect_current_milestones(index):
                self.current_unfinished.append("奠基纪行")
            index += 1
        if not index:
            self.debug_shot("current_event_missing")
            self.log_info("没找到正在开启、带剧情 / 物资进度的当期活动", notify=True)
            return
        self.log_info(f"当期活动推图完成, 本次推进 {total} 关", notify=True)

    def read_open_challenges(self):
        self.next_frame()
        lower = self.ocr(box=self.box_of_screen(0, 0.5, 1, 1), log=True) or []
        return open_challenges(lower, self.width, self.height)

    def push_current_challenge(self, index, name):
        """每个已开放入口最多一次。再次确认模式，沿用关卡推图与失败上限，不点英雄难度。"""
        self.current_unfinished.append(name)
        if not self.open_current_event_home(index):
            return 0
        button = self.read_open_challenges().get(name)
        if not button:
            return 0
        self.click(button, after_sleep=3)
        self.next_frame()
        if limited_event_mode(self.ocr() or [], self.height) != "挑战模式" or not self.scan_maps():
            self.log_info(f"当期活动「{name}」未确认挑战地图，跳过", notify=True)
            return 0
        if challenge_page_cleared(self.frame, self.width, self.height):
            self.current_unfinished.remove(name)
            self.log_info(f"当期活动「{name}」五关均有通关标记", notify=True)
            return 0
        self.event_name = name
        self.current_event = (index, name)
        try:
            self.prepare_chapter()
            count, locked = self.clear_chapter()
            cards = self.scan_maps()
            if not locked and cards and challenge_page_cleared(self.frame, self.width, self.height):
                self.current_unfinished.remove(name)
                self.log_info(f"当期活动「{name}」本次推进 {count} 关，当前可见关卡均有通关标记", notify=True)
            else:
                self.log_info(f"当期活动「{name}」挑战待核查，本次推进 {count} 关，未解锁 {locked}", notify=True)
            return count
        except BattleLost:
            self.log_info(f"当期活动「{name}」打输，停止本次挑战，继续领奖", notify=True)
            return 0
        finally:
            self.current_event = None

    def collect_current_milestones(self, index):
        """天命终轨的章节收集数和「奠基纪行」是两套奖励。一次领取覆盖所有任务页签。"""
        if not self.config.get("领取章节奖励", True):
            return True
        if not self.open_current_event_home(index):
            self.log_info("当期活动任务奖励待核查：没有回到活动主页", notify=True)
            return False
        entry = self.wait_ocr(
            box=self.box_of_screen(0, 0.12, 0.25, 0.26), match=re.compile(r"^奠\s*基\s*纪\s*行$"),
            time_out=2, raise_if_not_found=False,
        )
        if not entry:
            self.log_info("当期活动未识别到奠基纪行入口", notify=False)
            return True  # 其他活动未必有这个入口
        self.click(entry[0], after_sleep=2)
        confirmed = False
        for attempt in range(2):
            self.next_frame()
            boxes = self.ocr(log=True) or []
            valid, button = milestone_claim(boxes, self.width, self.height)
            if not button:
                corner = self.box_of_screen(0.79, 0.87, 0.99, 0.99)
                extra = self.ocr(box=corner, log=True, match=re.compile(r"^[一—-]?\s*键\s*领\s*取$")) or []
                if extra:
                    valid, button = milestone_claim([*boxes, *extra], self.width, self.height)
            if not valid:
                break
            if not button:
                if confirmed:
                    self.log_info("当期活动奠基纪行已领取，奖励弹窗已确认", notify=True)
                    return True
                self.sleep(1)
                if attempt:
                    self.log_info("当期活动奠基纪行未见一键领取", notify=False)
                    return True
                continue
            if confirmed or attempt:
                break
            self.click(button, after_sleep=1)
            if not self.wait_ocr(match=["获得道具"], time_out=5, raise_if_not_found=False):
                break
            confirmed = self.close_got_items()
            if not confirmed:
                break
        self.debug_shot("current_milestones_unverified")
        self.log_info("当期活动奠基纪行奖励待核查", notify=True)
        return False

    def check_current_rewards(self, index, name):
        """百分比不含领奖。重新定位满进度卡片，只核对剧情和物资的收集数，不进入战斗。"""
        if not self.config.get("领取章节奖励", True):
            return True
        card = self.find_current_card(self.open_current_event_home(index), name)
        if not card or min(card[2:]) < 100:
            self.log_info(f"当期活动「{name}」领奖待核查：未重新确认满进度卡片", notify=True)
            return False
        self.current_event = (index, name)
        self.event_name = name
        try:
            if not self.enter_current_card(card[1]):
                self.log_info(f"当期活动「{name}」领奖待核查：未进入地图", notify=True)
                return False
            self.prepare_chapter()
            verified = True
            for tab in EVENT_TABS:
                if not self.switch_event_tab(tab) or not self.verify_current_reward_tab():
                    self.log_info(f"当期活动「{name}」{tab}章节奖励待核查", notify=True)
                    verified = False
                else:
                    self.log_info(f"当期活动「{name}」{tab}章节奖励已领完", notify=True)
            return verified
        finally:
            self.current_event = None

    def verify_current_reward_tab(self):
        """只认左下明确的领完文案；OCR 空白、点完仍有「可领取」都不算领完。"""
        self.claim_chapter_reward()
        for _ in range(3):
            self.next_frame()
            labels = self.ocr(box=self.box_of_screen(*REWARD_LABEL_BOX)) or []
            text = re.sub(r"\s", "", "".join(b.name or "" for b in labels))
            if not claim_label_re.search(text) and re.search(r"(?:章节奖励)?已全部领取|全部已领取", text):
                return True
            self.sleep(0.5)
        self.debug_shot("current_reward_unverified", labels)
        return False

    def push_current_card(self, index, name):
        """推一张剧情卡，返回推进的关数；没到 100% 的记进 current_unfinished。"""
        total, count = 0, None
        self.current_unfinished.append(name)
        for round_no in range(CURRENT_ROUNDS + 1):
            card = self.find_current_card(self.open_current_event_home(index), name)
            if not card:
                self.log_info(f"活动主页上没找到「{name}」", notify=True)
                break
            _, box, story, supply = card
            if min(story, supply) >= 100:
                self.log_info(f"当期活动「{name}」剧情、物资都是 100%（本次推进 {total} 关）", notify=True)
                if self.check_current_rewards(index, name):
                    self.current_unfinished.remove(name)
                break
            if count == 0 or round_no == CURRENT_ROUNDS:
                self.log_info(
                    f"当期活动「{name}」剧情 {story}% 物资 {supply}%，剩下的推不动（没解锁或挑战目标没拿满），先放下",
                    notify=True,
                )
                break
            self.current_event = (index, name)
            try:
                self.event_name = name
                self.info_set("current_task", f"当期活动 {name}")
                if not self.enter_current_card(box):
                    self.log_info(f"「{name}」点了没进关卡地图（多半还没开放），先放下", notify=True)
                    break
                self.prepare_chapter()
                count, locked = self.clear_chapter()
            finally:
                self.current_event = None
            total += count
            self.log_info(f"当期活动「{name}」这一轮推进 {count} 关，未解锁 {locked or '无'}", notify=True)
        return total

    @staticmethod
    def find_current_card(cards, name):
        return next((c for c in cards or [] if same_event(c[0], name)), None)

    def enter_current_card(self, box):
        """点剧情卡进关卡地图，跳过开场剧情；返回有没有看到关卡卡片。"""
        self.click(box, after_sleep=3)
        self.skip_dialogs(end_match=map_re, time_out=120, has_dialog=True, raise_if_not_found=False)
        return bool(self.scan_maps())

    def reenter_current_event(self):
        """推当期活动时丢了地图：从主页重新进这张卡，返回有没有进去。"""
        index, name = self.current_event
        card = self.find_current_card(self.open_current_event_home(index), name)
        return bool(card) and self.enter_current_card(card[1])

    def push_limited_event(self, mode):
        """
        当期活动只推停着的这一页：它不在往期活动列表里，没法回列表读完成度核对，也没有「下一个活动」，推完就停在这页。
        实录 2026-11-12 热寂悖论：剧情 / 物资模式都 100%，挑战模式 DT-1-1～1-5 是 0%；旧逻辑推完去找往期活动列表，
        在活动主页认不出画面，当成剧情点右上角跳过。
        """
        self.log_info(
            f"停在当期活动「{self.event_name or '?'}」的「{mode}」上：只推这一页，推完不回往期活动列表", notify=True
        )
        self.prepare_chapter()
        count, locked = self.clear_chapter()
        self.log_info(
            f"当期活动「{self.event_name or '?'}」「{mode}」本次推进 {count} 关，未解锁 {locked or '无'}", notify=True
        )

    def collect_event_rewards(self):
        """
        推完以后，把列表上卡片右上角带「!」（奖励没领完）的活动逐个进去：每个页签领章节奖励、看心智回溯。
        实录 2026-10-22：第 11 期素银匿信起的活动都已 100%，章节奖励和心智回溯都没领，推图不会再进这些活动。
        每个活动这次只进一次，领不掉的「!」（比如英雄难度的奖励）不会来回进。
        """
        if not (self.config.get("领取章节奖励", True) or self.config.get("看心智回溯", True)):
            return
        visited = []
        for _ in range(EVENT_MAX):
            self.info_set("current_task", "找奖励没领的往期活动")
            if not self.open_event_list():
                break
            hit = self.find_event(badge_skip=visited)
            if not hit:
                break
            title = hit[0]
            visited.append(title.name.strip())
            self.log_info(f"往期活动「{title.name}」卡片上有「!」（奖励没领完），进去领", notify=True)
            self.click_event(title)
            self.ensure_map()
            for tab in EVENT_TABS:
                if self.switch_event_tab(tab):
                    self.claim_chapter_reward()
                    self.watch_mind_replay()
        self.log_info(f"往期活动奖励领完，进了 {len(visited)} 个活动: {visited}", notify=True)

    def prepare_chapter(self):
        """活动地图没有普通 / 困难、英雄难度。"""
        self.close_map_panel()
        self.hero_mode = False

    def clear_chapter(self):
        """
        活动地图右下有「剧情 / 物资」两个页签，各是一张关卡地图，两边的关卡都算进完成度：先推「剧情」再推「物资」。
        实录 2026-10-22 狂想四重奏：剧情全推完完成度才 75%，剩下的是物资页签的 MF-1-1～（推荐等级 30）；
        拂晓的回响刚进去时「物资」点了没反应（剧情没推到解锁），这种就跳过，下一轮再试。
        """
        total, locked = 0, []
        for tab in EVENT_TABS:
            if not self.switch_event_tab(tab):
                continue
            count, tab_locked = super().clear_chapter()
            self.watch_mind_replay()
            total += count
            locked += tab_locked
        return total, locked

    def read_event_tab(self):
        """右下「剧情 / 物资」-> (选中的页签, {页签名: 按钮框})；没有页签返回 (None, {})。"""
        self.next_frame()
        boxes = self.ocr(box="bottom_right", match=map_tab_re) or []
        buttons = {re.sub(r"\s", "", b.name): b for b in boxes}
        return selected_event_tab(self.frame, boxes, self.height), buttons

    def switch_event_tab(self, tab):
        """
        切到右下的「剧情 / 物资」页签，返回切没切过去。按按钮是不是实心彩色认选中（同难度按钮）。
        实录 2026-10-22 密米尔的返演·上篇：旧逻辑看「点完地图上的关卡名变没变」，物资还锁着点了没反应，
        但地图视野挪了、关卡名变了，被当成切过去了，把剧情图又扫了一遍。
        """
        self.close_map_panel()
        self.ensure_map()
        current, buttons = self.read_event_tab()
        if not buttons:
            self.log_info("活动地图右下没找到页签", notify=False)
            return tab == EVENT_TABS[0]  # 没有页签的活动只有一张图，当作「剧情」
        for _ in range(2):
            if current == tab:
                self.log_info(f"推活动「{self.event_name or '?'}」的「{tab}」页签", notify=False)
                return True
            if tab not in buttons:
                break
            # 关卡面板刚关、还在收起动画时点页签可能不生效，没切过去再点一次
            self.click(buttons[tab], after_sleep=2)
            self.ensure_map()
            current, buttons = self.read_event_tab()
        if current == tab:
            self.log_info(f"推活动「{self.event_name or '?'}」的「{tab}」页签", notify=False)
            return True
        self.debug_shot(f"event_tab_{tab}")
        self.log_info(f"「{tab}」页签点了没切过去（还没解锁），先不推", notify=True)
        return False

    def chapter_medals(self):
        # 活动地图左下角的「0/45」是活动代币收集进度，不是勋章
        return None

    # ------------------------------------------------------------------ 活动列表
    def on_event_list(self):
        if not self.ocr(box="top", match=nav_tabs_re):
            return False
        return bool(event_cards(self.ocr(log=True) or [], self.width, self.height))

    def open_event_list(self):
        """从活动地图 / 作战的其他页签 / 主页回到往期活动列表。"""
        for _ in range(4):
            if self.on_event_list():
                return True
            self.close_map_panel()
            if self.ocr(box="top", match=nav_tabs_re):
                tab = self.ocr(box="top", match=event_tab_re)
                if tab:
                    self.click(tab, after_sleep=2)
                story = self.ocr(box="left", match=event_story_re)
                if story:
                    self.click(story, after_sleep=2)
                continue
            if entry := self.ocr(box="top_right", match=campaign_re):
                self.log_info("停在游戏主页，点「战役推进」", notify=False)
                self.click(entry, after_sleep=3)
                continue
            if self.scan_maps():
                self.back(after_sleep=2)  # 活动地图按 ESC 回列表
                continue
            if not self.resume_battle(time_out=300):
                self.back(after_sleep=2)
        return self.on_event_list()

    def read_event_cards(self):
        self.next_frame()
        boxes = self.ocr(log=True) or []
        cards = event_cards(boxes, self.width, self.height)
        self.debug_shot("event_list", [t for t, _ in cards])
        return cards

    def drag_event_list(self, direction):
        """
        往右（1）/ 往左（-1）挪活动列表，返回挪完的卡片；没挪动（到头了）返回 None。
        实录 2026-10-22：拖完马上松手会甩出惯性，有一次挪了五六张卡片，把「镜茧与囚蝶」等几个活动整段跳过，
        推完回列表找不到它、读不到完成度。现在拖到位停一下再松手；挪完和挪之前一张都对不上（跳过了卡片），就往回拖半程补看。
        """
        before = self.read_event_cards()
        after = self.swipe_event_list(direction)
        for _ in range(2):
            if after or self.on_event_list():
                break
            # 实录 2026-10-22 13:29：拖动被游戏当成了点击，进了「共诉隐匿时」，读不到卡片被当成到头，
            # 后面带「!」的虚境新始 / 瑞骋迎春至 / 月下安魂曲都没去领
            self.log_info("拖列表时被当成点击、误进了活动，退回列表再拖", notify=False)
            self.open_event_list()
            after = self.swipe_event_list(direction)
        for _ in range(3):
            if not before or not after or any(same_event(t.name, b.name) for t, _ in after for b, _ in before):
                break
            self.log_info("活动列表一次挪过头了（前后卡片对不上），往回拖半程补看")
            after = self.swipe_event_list(-direction, 0.5)
        return after if list_moved(before, after, self.width) else None

    def swipe_event_list(self, direction, scale=1.0):
        """按 EVENT_LIST_DRAG 拖一次（scale 缩放拖动距离），返回拖完的卡片。"""
        a, b = EVENT_LIST_DRAG
        mid, half = (a + b) / 2, (a - b) / 2 * scale * (1 if direction > 0 else -1)
        self.swipe_relative(mid + half, EVENT_LIST_Y, mid - half, EVENT_LIST_Y, duration=0.6, settle_time=EVENT_LIST_HOLD)
        self.sleep(1.5)
        return self.read_event_cards()

    def find_event(self, want=None, badge_skip=None):
        """
        从列表最左边往右找：want 为空找第一个完成度不到 100% 且没放弃过的活动，否则找名字是 want 的那个；
        给了 badge_skip（已进过的活动名）就找第一个卡片右上角带「!」、还没进过的活动。
        返回 (活动名框, 完成度) 或 None。
        """
        if want and (hit := next((c for c in self.read_event_cards() if same_event(c[0].name, want)), None)):
            return hit  # 从活动里退出来列表一般还停在原处，先看当前屏
        for _ in range(EVENT_LIST_MAX_DRAGS):
            if self.drag_event_list(-1) is None:
                break
        cards = self.read_event_cards()
        for _ in range(EVENT_LIST_MAX_DRAGS):
            if want:
                hit = next((c for c in cards if same_event(c[0].name, want)), None)
            elif badge_skip is not None:
                badges = event_badges(self.frame, self.width, self.height)
                hit = next(
                    (
                        c
                        for c in cards
                        if card_has_badge(c[0], badges, self.width)
                        and not any(same_event(c[0].name, v) for v in badge_skip)
                    ),
                    None,
                )
            else:
                hit = pick_event(cards, self.skipped_events)
            if hit:
                return hit
            cards = self.drag_event_list(1)
            if cards is None:
                return None
        return None

    def click_event(self, title):
        """点活动卡片进地图，跳过开场剧情直到看到关卡卡片。"""
        self.event_name = title.name.strip()
        self.info_set("current_task", f"活动 {self.event_name}")
        self.click(title, after_sleep=3)
        self.skip_dialogs(end_match=map_re, time_out=180, has_dialog=True, raise_if_not_found=False)

    def enter_next_event(self):
        """回列表进下一个完成度不到 100% 的活动，返回是否进去了。"""
        self.info_set("current_task", "找下一个往期活动")
        if not self.open_event_list():
            raise Exception("回不到往期活动列表, 请检查游戏画面")
        hit = self.find_event()
        if not hit:
            return False
        title, percent = hit
        self.log_info(f"进往期活动「{title.name}」（完成度 {percent}%）推图", notify=True)
        self.click_event(title)
        return True

    # ------------------------------------------------------------------ 覆盖主线的章节导航
    def chapter_percent(self):
        """回列表读当前活动卡片上的完成度（停在列表上）。"""
        if not self.open_event_list():
            return None
        if not self.event_name:
            return None
        hit = self.find_event(self.event_name)
        if not hit:
            self.log_info(f"列表上没找到活动「{self.event_name}」", notify=True)
            return None
        self.event_name = hit[0].name.strip()  # 列表上的名字比地图顶上的小字可靠，之后都用它
        self.log_info(f"活动「{self.event_name}」完成度 {hit[1]}%", notify=False)
        return hit[1]

    def reenter_from_chapter_select(self):
        """停在活动列表上：点回当前活动；没记住是哪个活动就进第一个没推完的。"""
        if self.current_event:
            cards = self.read_current_cards()  # 打完一关退回了活动主页：直接点回这张卡
            card = self.find_current_card(cards, self.current_event[1])
            return bool(card) and self.enter_current_card(card[1])
        if not self.on_event_list():
            return False
        hit = self.find_event(self.event_name) if self.event_name else self.find_event()
        if not hit:
            return False
        self.click_event(hit[0])
        return True

    def open_campaign_from_main(self):
        """停在主页 / 作战其他页签：回到往期活动列表再进当前活动（推当期活动时回当期活动主页）。"""
        if self.current_event:
            if not self.ocr(box="top_right", match=campaign_re):
                return False
            return self.reenter_current_event()
        if not (self.ocr(box="top_right", match=campaign_re) or self.ocr(box="top", match=nav_tabs_re)):
            return False
        return self.open_event_list() and self.reenter_from_chapter_select()
