"""限时活动相关：活动自律（物资关卡）、活动层（喝水/吃饭/领奖）、活动列表识别。"""

import re
import time

import cv2
import win32api
import win32gui

from src.core.BaseGfTask import map_re, parse_time_option, pop_ups
from src.core.foreground import attach_foreground
from src.tasks.daily.daily_common_mixin import (
    chapter_suffix_re,
    down_chapter_re,
    middle_chapter_re,
    up_chapter_re,
)
from src.tasks.EventMapTask import EventMapTask

activity_time_re = re.compile(r"^(\d+)\s*(?:天|days?)\s*(\d+)\s*(?:小时|hours?)", re.I)
# 今天已经吃过/喝过时，点「下一步/制作」会弹「提示：当前已有 章鱼小丸子 生效中，是否确认更换?」
# （实录截图 tests/fixtures/food_already_active_1280x768.png；菜名是橙色，OCR 可能把这句拆成几段）
food_active_re = re.compile(r"生效中|是否确认更换|已有.{0,12}生效")

# 活动层走路：各键连续按、中间不停。实录 2026-10-21：角色往旁边跑之后镜头会转到它身后，按键之间停 0.5 秒时
# 镜头转多少每次不一样，后面的 w/d 方向就跟着变，同一组时长有时走到水吧、有时走到沙发边。连续按之后
# 从出生点走的位置稳定，按此重新量过：喝水 d 0.4 偏左、0.8 偏右（停在 NPC 旁），0.6 正好；吃饭 s 0.55～0.78 都能出「美味烹调」。
DRINK_ROUTE = "1.087-1.0-0.6"
EAT_ROUTE = "0.65"
# 旧默认值是按「中间停顿」量的，换成连续按键后已经不对；存着旧默认值的配置按新默认走
LEGACY_ROUTES = {"喝水": ("1.087-1.0-0.8", DRINK_ROUTE), "吃饭": ("1.0", EAT_ROUTE)}
# 栽培选种子页的四种种子（实录 2026-11-11），「栽培种子」选「不种」时花盆空着等用户自己选
NO_SEED = "不种"
SEED_OPTIONS = ["三色堇", "幽蓝美人", "紫阳花", "番茄", NO_SEED]
# 进活动层时画面还是黑屏/加载页，在入口原有的 8+12 秒之外最多再等这么久
LAYER_LOADING_GRACE = 40
activity_stage_locked_re = re.compile("需要完成前置关卡")


def calendar_card(frame, width, height):
    """荣光议程：今日列顶端亮金色，未来列是灰色，仅「明日可领」的底栏也会是金色。"""
    if frame is None or frame.shape[:2] != (height, width):
        return None
    band = frame[round(0.455 * height):round(0.50 * height)]
    mask = cv2.inRange(cv2.cvtColor(band, cv2.COLOR_BGR2HSV), (6, 80, 155), (34, 255, 255))
    choices = []
    for day in range(7):
        x = 0.385 + day * 0.0745
        if (mask[:, round((x - 0.029)*width):round((x + 0.029)*width)] > 0).mean() > 0.14:
            choices.append(x)
    return choices[0] if len(choices) == 1 else None


def frontline_claim(boxes, width, height):
    """仅在前线召集令详情页上点任务行右侧的领取。用任务名和积分变化验证进度。"""
    texts = [(re.sub(r"\s+", "", b.name or ""), b) for b in boxes]
    # 领取后标题左侧的方块有时与文字合并，仍要严格核对完整标题和位置。
    if not any(t in ("前线召集令", "■前线召集令") and b.x < 0.25*width and b.y < 0.15*height for t, b in texts):
        return None
    if any(re.search("购买|消耗钻石|自选|付费|兑换|确认消耗", t) for t, _ in texts):
        return None
    rows = [b for t, b in texts if t == "领取" and 0.55*width < b.x < 0.66*width and 0.16*height < b.y < 0.77*height]
    signature = tuple(t for t, b in texts if b.x < 0.35*width and 0.15*height < b.y < 0.92*height)
    if not signature:
        return None
    return signature, min(rows, key=lambda b: b.y) if rows else None


class DailyActivityMixin:
    def limited_rewards(self):
        """周年活动与原补给分开检查，白名单外的入口、自选、兑换和助力留给玩家。"""
        try:
            self.wait_click_ocr(match=["活动"], box=self.box._activities, after_sleep=1, time_out=3,
                                raise_if_not_found=False)
            if not self._ensure_supply_menu():
                return "待核查"
            uncertain = []
            for name in ("回响计划", "荣光议程", "庆典特别馈赠", "欢聚乐章", "巧思茶歇", "前线召集令"):
                if not self._open_supply_activity(name, pages=3):
                    self.log_info(f"限时奖励：未见{name}入口", notify=False)
                    continue
                title = re.compile(r"^\s*" + r"\s*".join(name) + r"\s*$")
                if not self.wait_ocr(match=title, box=self.box_of_screen(0.24, 0, 1, 1), time_out=3,
                                     raise_if_not_found=False):
                    uncertain.append(name)
                    continue
                if name == "巧思茶歇":
                    if not self._cake_rewards():
                        uncertain.append(name)
                    self.ensure_main()
                    self.wait_click_ocr(match=["活动"], box=self.box._activities, after_sleep=1,
                                        time_out=3, raise_if_not_found=False)
                    if not self._ensure_supply_menu():
                        uncertain.append("返回活动列表")
                        break
                    continue
                if name == "前线召集令":
                    if not self._frontline_rewards():
                        uncertain.append(name)
                    break  # 已离开活动列表
                if name == "荣光议程":
                    if not self._limited_calendar():
                        uncertain.append(name)
                elif self._claim_supply_activity(name) == "待核查":
                    uncertain.append(name)
            if uncertain:
                self.info_set("限时签到与任务奖励", "待核查：" + "、".join(uncertain))
                return "待核查"
            return True
        finally:
            self.ensure_main()

    def _limited_calendar(self):
        self.next_frame()
        boxes = self.ocr(log=True) or []
        text = [re.sub(r"\s+", "", b.name or "") for b in boxes if b.x > self.width * 0.25]
        if "荣光议程" not in text or any(re.search("购买|补签|自选|付费", t) for t in text):
            return False
        if any("明日可领" in t or "已全部领取" in t for t in text):
            self.info_set("荣光议程", "已领或等待明日")
            return True
        if len(set(text) & {f"0{i}" for i in range(1, 8)}) < 4:
            return False
        x = calendar_card(self.frame, self.width, self.height)
        if x is None:
            return False
        self.click_relative(x, 0.60, after_sleep=1)
        if not self.wait_ocr(match=["获得道具"], time_out=5, raise_if_not_found=False):
            return False
        self.wait_pop_up(time_out=6, count=1)
        self.info_set("荣光议程", "签到奖励弹窗已确认")
        return True

    def _cake_rewards(self):
        """只领蛋糕，既不点人物助力也不点未完成任务旁的「前往」。"""
        for label, bounds in (("前往", (0.69, 0.69, 0.89, 0.8)), ("获取汇总", (0.53, 0.78, 0.68, 0.9))):
            if not self.wait_click_ocr(match=re.compile("^" + label + "$"), box=self.box_of_screen(*bounds),
                                       time_out=6, after_sleep=2, raise_if_not_found=False):
                return False
        for attempt in range(2):
            self.next_frame()
            boxes = self.ocr(log=True) or []
            texts = [(re.sub(r"\s+", "", b.name or ""), b) for b in boxes]
            if not any(t == "获取蛋糕" and b.y < self.height * 0.18 for t, b in texts):
                return False
            if not any(t in ("茶歇时光", "资深猎人") for t, _ in texts):
                return False
            if any(re.search("购买|付费|兑换|自选|助力", t) for t, _ in texts):
                return False
            button = next((b for t, b in texts if t == "一键领取" and b.x > self.width * 0.8
                           and b.y > self.height * 0.87), None)
            if not button:
                if any(t == "领取" for t, _ in texts):
                    return False
                self.info_set("巧思茶歇", "蛋糕已领，奖励弹窗已确认" if attempt else "当前未见可领取的蛋糕")
                return True
            if attempt:
                return False
            self.click(button, after_sleep=1)
            if not self.wait_ocr(match=["获得道具"], time_out=5, raise_if_not_found=False):
                return False
            self.wait_pop_up(time_out=6, count=1)
            self.sleep(1)
        return False

    def _frontline_rewards(self):
        if not self.wait_click_ocr(match=[re.compile("^前往$")], box=self.box_of_screen(0.69, 0.69, 0.89, 0.8),
                                   time_out=3, after_sleep=2, raise_if_not_found=False):
            return False
        last = None
        for count in range(25):
            self.next_frame()
            row = frontline_claim(self.ocr(log=True) or [], self.width, self.height)
            if not row or row[0] == last:
                return False
            last, button = row
            if not button:
                self.info_set("前线召集令", f"已处理 {count} 项，当前未见领取按钮")
                return True
            self.click(button, after_sleep=1.6)
        return False

    def activities(self):
        """检查补给活动入口并返回领取结果。"""
        self.info_set("current_task", "activity_stamina")
        return self._collect_supply_activities()

    def _collect_supply_activities(self):
        """逐项领取补给，区分活动缺席与页面未确认并恢复主页。"""
        uncertain = False
        try:
            # 实录（tests/fixtures/activity_page_1280x768.png）：点「活动」后主页 UI 先淡出，约 5~9 秒活动页才出来，
            # 等得太短会误报；真没打开再点一次「活动」，两次都确认不了才待核查
            opened = False
            for attempt in range(2):
                self.wait_click_ocr(
                    match=["活动"], box=self.box._activities, after_sleep=1, time_out=3, raise_if_not_found=False
                )
                opened = self._ensure_supply_menu()
                if opened:
                    break
                if attempt == 0:
                    self.log_info("点了「活动」还没确认活动列表打开，回主页再点一次", notify=False)
                    self.ensure_main()
            if not opened:
                self.info_set("情报补给", "待核查：未确认活动列表打开")
                self.info_set("战前补给", "待核查：未确认活动列表打开")
                return "待核查"
            for reward_activity in ("情报补给", "战前补给"):
                self.info_set(reward_activity, "检查中")
                if not self._open_supply_activity(reward_activity):
                    self.info_set(reward_activity, "未找到入口，跳过")
                    self.log_info(f"{reward_activity}：活动列表中未找到入口，跳过")
                    continue
                if self._claim_supply_activity(reward_activity) == "待核查":
                    uncertain = True
            return "待核查" if uncertain else True
        finally:
            self.ensure_main()

    def _ensure_supply_menu(self, time_out=12):
        """结合侧边列表与主页标识确认活动菜单打开（活动页淡入要 5~9 秒）。"""
        menu_box = self.box_of_screen(0.035, 0.10, 0.23, 0.84)

        def opened():
            """仅在侧栏可识别且不再是主页时确认菜单。"""
            menu = self.ocr(
                box=menu_box,
                match=re.compile(r"^\s*(?:情\s*报\s*补\s*给|战\s*前\s*补\s*给|新\s*手|活\s*动)\s*$"),
            )
            home = self.ocr(box=self.box.right, match=["整备室", "活动层", "招募"])
            names = {re.sub(r"\s+", "", box.name) for box in menu}
            return not home and bool(names & {"情报补给", "战前补给"} or {"新手", "活动"} <= names)

        if self.wait_until(opened, time_out=time_out, settle_time=0):
            self.log_info("已确认活动列表打开")
            return True
        self.log_warning("未确认活动列表打开，跳过补给检查")
        self.screenshot("supply_menu_not_open")
        return False

    def _open_supply_activity(self, reward_activity, pages=8):
        menu_box = self.box_of_screen(0.035, 0.10, 0.23, 0.84)
        match = re.compile(r"^\s*" + r"\s*".join(map(re.escape, reward_activity)) + r"\s*$")
        # 活动列表会记住滚动位置；从顶部开始，覆盖藏在列表下方的补给入口。
        self._scroll_supply_menu(30)
        for page in range(pages):
            if self.wait_click_ocr(
                match=match, box=menu_box, time_out=1, raise_if_not_found=False, after_sleep=0.6, log=True
            ):
                return True
            if page + 1 < pages:
                self._scroll_supply_menu(-3)
        return False

    def _scroll_supply_menu(self, count):
        """ADB 滑动补给侧栏；PC 临时切前台滚动后恢复窗口和鼠标。"""
        self.sleep(0.01)
        if self.is_adb():
            # 三格滚轮对应一页；回顶的 30 格需要多次下拖，不能只滑一页。
            for _ in range((abs(count) + 2) // 3):
                self.swipe_relative(0.12, 0.40 if count > 0 else 0.72, 0.12, 0.72 if count > 0 else 0.40, duration=0.3)
                self.sleep(0.6)
            return
        interaction = getattr(self.executor, "interaction", None)
        if not callable(getattr(interaction, "do_scroll", None)):
            raise RuntimeError("当前输入后端不支持补给列表真实滚轮")
        hwnd = self.hwnd.hwnd
        if not win32gui.IsWindow(hwnd):
            raise RuntimeError("补给列表滚动失败：游戏窗口无效")
        previous_window = win32gui.GetForegroundWindow()
        previous_cursor = win32api.GetCursorPos()
        try:
            if previous_window != hwnd:
                try:
                    win32gui.SetForegroundWindow(hwnd)
                except win32gui.error as error:
                    # 前台锁：无人值守时后台进程不能直接抢前台，挂到前台窗口的输入线程上再切
                    if not attach_foreground(hwnd, previous_window):
                        raise RuntimeError("补给列表滚动失败：游戏未进入前台") from error
                self.sleep(0.05)
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("补给列表滚动失败：游戏未进入前台")
            x, y = int(self.width * 0.12), int(self.height * 0.60)
            win32api.SetCursorPos(win32gui.ClientToScreen(hwnd, (x, y)))
            self.sleep(0.1)
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("补给列表滚动失败：游戏失去前台焦点")
            interaction.do_scroll(x, y, count)
            self.sleep(0.6)
        finally:
            try:
                win32api.SetCursorPos(previous_cursor)
            except Exception:
                self.log_warning("补给滚动后恢复鼠标位置失败")
            if (
                previous_window != hwnd
                and win32gui.IsWindow(previous_window)
                and win32gui.GetForegroundWindow() == hwnd
            ):
                try:
                    win32gui.SetForegroundWindow(previous_window)
                except Exception:
                    self.log_warning("补给滚动后恢复原窗口失败")

    def _claim_supply_activity(self, reward_activity):
        """验证补给页与领取结果，无法确认时保留待核查。"""
        page_match = re.compile(r"^\s*" + r"\s*".join(map(re.escape, reward_activity)) + r"\s*$")
        # 战前补给的正文标题位于画面中下方、左半屏；排除侧栏，不能仅凭入口文字确认页面。
        page_box = self.box_of_screen(0.24, 0, 1, 1)
        claim_match = re.compile(r"^\s*(?:一\s*键\s*)?领\s*取(?:\s*奖\s*励)?\s*$")
        empty_match = re.compile(
            (r"未达成|" if reward_activity == "回响计划" else "") +
            r"已\s*领\s*取|暂无可领取|未到领取时间|未到开放时间|"
            r"(?:\d+\s*天\s*)?\d+\s*:\s*\d{2}\s*:\s*\d{2}\s*后\s*可\s*领取"
        )
        claimed = 0
        for _ in range(10):
            if not self.wait_ocr(match=page_match, box=page_box, time_out=3, raise_if_not_found=False):
                self.info_set(reward_activity, "待核查：未确认补给页面")
                return "待核查"
            # 必须完整匹配，不能把「已领取」当成「领取」反复点击。
            if not self.wait_click_ocr(
                match=claim_match, box=self.box.right, time_out=2, raise_if_not_found=False, after_sleep=0.3
            ):
                if claimed:
                    self.info_set(reward_activity, self.tr("已确认领取 {count} 次").format(count=claimed))
                    self.log_info(f"{reward_activity}：已确认领取 {claimed} 次")
                    return True
                if self.wait_ocr(match=empty_match, box=self.box.right, time_out=1, raise_if_not_found=False):
                    self.info_set(reward_activity, "已领取或未到领取时间")
                    return True
                self.info_set(reward_activity, "待核查：未识别到领取按钮或领取状态")
                return "待核查"
            if not self.wait_ocr(match=pop_ups, box=self.box.bottom, time_out=5, raise_if_not_found=False):
                self.info_set(reward_activity, "待核查：点击后未确认奖励弹窗")
                return "待核查"
            self.wait_pop_up(time_out=6, count=1)
            claimed += 1
        self.info_set(reward_activity, "待核查：领取按钮持续出现")
        return "待核查"

    def _enter_free_time_layer(self):
        # 点击命中不代表切页成功；只有活动层 HUD 才能开始移动和交互。
        """有限重试进入活动层，避免主页漏读导致长时间等待。"""
        for attempt in range(3):
            self.log_info(f"尝试进入活动层：第 {attempt + 1}/3 次")
            self.wait_click_ocr(
                match="活动层",
                box=self.box.right,
                time_out=2,
                raise_if_not_found=False,
                after_sleep=0.5,
            )
            if self.is_free_layer(time_out=8):
                return True
            # 已离开主页时可能正在加载，不在未知页面再次点击。
            home = self.ocr(box=self.box.right, match=["整备室", "公共区", "活动层", "招募"])
            if len(home) < 2:
                if self.is_free_layer(time_out=12):
                    return True
                # 额外等待后重新确认主页，避免单次 OCR 漏读提前结束重试。
                home = self.ocr(box=self.box.right, match=["整备室", "公共区", "活动层", "招募"])
                if len(home) < 2:
                    if self._wait_free_layer_loading():
                        return True
                    break
        self.log_warning("活动层入口未成功打开，恢复主页后继续后续步骤")
        self.screenshot("activity_layer_entry_failed")
        return False

    def _wait_free_layer_loading(self, grace=LAYER_LOADING_GRACE):
        """
        点了入口、等过 HUD 也不在主页：画面还是黑屏或加载页就接着等 HUD，最多再等 grace 秒。

        实录 2026-10-22：当天第一次进活动层，画面全黑 20 多秒（OCR 一个字都读不到）才出 HUD，
        原来 8+12 秒就判失败；回主页按 ESC 才弹出「是否离开活动层」，说明其实已经进去了，喝水那一轮被整个跳过。
        """
        deadline = time.time() + grace
        logged = False
        while time.time() < deadline:
            self.next_frame()
            if not self._is_loading_frame(self.ocr()):
                return self.is_free_layer(time_out=2)
            if not logged:
                self.log_info("进活动层还在黑屏/加载，继续等", notify=False)
                logged = True
            if self.is_free_layer(time_out=4):
                return True
        return False

    def _close_furniture_showcase(self, time_out=1.5):
        """
        关掉进活动层时弹出的家具广告「陈设精选」，返回是否真的关掉了一个；没弹窗返回 False。

        实录 2026-12-27：HUD 图标认齐后才弹出来，走位按键全被它吃掉，喝水记「未找到茶歇一刻入口」。
        窗口右下角是「前往购买」，所以只按 ESC，不在窗口里点任何位置。
        """
        title = re.compile(r"^陈\s*设\s*精\s*选$")
        box = self.box_of_screen(0.3, 0.12, 0.7, 0.25)
        if not self.wait_ocr(match=title, box=box, time_out=time_out, raise_if_not_found=False):
            return False
        self.log_info("活动层弹出「陈设精选」，按 ESC 关掉", notify=False)
        self.back(after_sleep=1)
        if self.wait_ocr(match=title, box=box, time_out=1, raise_if_not_found=False):
            self.log_warning("「陈设精选」没关掉")
            return False
        return True

    def _layer_food_flow(self, **kwargs):
        """走位途中才弹出「陈设精选」时关掉它，回主页重进活动层（出生点不变）再走一次。"""
        self._close_furniture_showcase()
        result = self.do_food_flow(**kwargs)
        if result != "entry" or not self._close_furniture_showcase():
            return result
        self.ensure_main(time_out=60)
        if not self._enter_free_time_layer():
            return result
        return self.do_food_flow(**kwargs)

    def free_time_layer(self):
        """执行活动层日常，区分失败和跳过结果并返回主页。"""
        self.info_set("current_task", "free_time_layer")
        completed = True
        uncertain = False
        for i in range(2):
            if not self._enter_free_time_layer():
                self.ensure_main(time_out=60)
                completed = False
                continue
            if self.is_free_layer(time_out=1):
                if i == 0:
                    drink_result = self._layer_food_flow(
                        enter_func=self.go_drink,
                        entry_match=re.compile("茶歇一刻"),
                        main_btn="制作",
                        second_btn="确认",
                        skip_end_match=["饮品加成"],
                        need_extra_confirm=False,
                        done_match=re.compile("今日已饮用"),
                    )
                    if drink_result == "done":
                        self.log_info("今天已经喝过了，跳过喝水", notify=False)
                    elif drink_result is not True:
                        if drink_result == "entry":
                            self.log_warning(
                                f"未找到茶歇一刻入口，角色可能被挡住，请检查「喝水」按键时长，参考 {DRINK_ROUTE}"
                            )
                        elif drink_result == "button":
                            self.log_warning("喝水流程未完成：未找到制作按钮，请检查移动是否到位或界面是否已加载完成")
                        else:
                            self.log_warning("喝水流程未完成：未找到确认按钮，请检查界面是否已加载完成")
                        completed = False

                else:
                    eat_result = self._layer_food_flow(
                        enter_func=self.go_eat,
                        entry_match=re.compile("美味烹调"),
                        main_btn="下一步",
                        second_btn="确认邀请",
                        skip_end_match=["前往战役"],
                        need_extra_confirm=True,
                        need_again_test=True,
                    )
                    if eat_result == "done":
                        self.log_info("今天已经吃过了，跳过吃饭", notify=False)
                    elif eat_result is not True:
                        self.log_warning("吃饭流程未完成，请检查移动是否到位或界面是否已加载完成")
                        completed = False
            else:
                self.log_error("没检测到活动层页面")
                completed = False
            self.ensure_main(time_out=60)
        # 奖励领取属于活动层本身；即使关闭浇花，也要进入一次 F2 面板处理逸趣导算奖励。
        if not self._enter_free_time_layer():
            self.ensure_main(time_out=60)
            return False
        if self.is_free_layer(time_out=1):
            self._close_furniture_showcase()
            if self.config.get("活动层浇花", True):
                water_result = self.water_flowers()
                if water_result is False:
                    completed = False
                elif water_result == "待核查":
                    uncertain = True
            elif self._ensure_activity_panel():
                uncertain = self._claim_activity_panel_rewards() == "待核查" or uncertain
            else:
                completed = False
        else:
            self.log_error("没检测到活动层页面，跳过领奖和浇花")
            completed = False
        self.ensure_main(time_out=60)
        return "待核查" if uncertain and completed else completed

    def _ensure_activity_panel(self):
        panel_match = re.compile(
            r"逸\s*趣(?:\s*导\s*算|\s*事\s*件)?|宜\s*居\s*值|栽\s*培|生\s*长\s*阶\s*段|浇\s*灌|一\s*键\s*领\s*取"
        )
        panel_box = self.box_of_screen(0.13, 0.16, 0.87, 0.82)

        def is_open(timeout):
            return bool(
                self.wait_ocr(match=panel_match, box=panel_box, time_out=timeout, raise_if_not_found=False, log=True)
            )

        # 已打开时不要再次按 F2，以免把面板关闭。领奖态也属于已打开状态。
        if is_open(1):
            self.log_info("活动层面板已打开")
            return True
        for attempt in range(2):
            self.log_info(f"尝试打开活动层面板：发送 F2（第 {attempt + 1}/2 次）")
            self.send_key("f2", down_time=0.15, after_sleep=1)
            if is_open(4):
                self.log_info("已确认 F2 面板打开")
                return True
        self.log_info("F2 后未检测到面板，尝试点击顶部 F2 入口")
        if self.wait_click_ocr(
            match=re.compile(r"^F\s*2$"),
            box=self.box_of_screen(0.65, 0, 0.74, 0.12),
            time_out=2,
            raise_if_not_found=False,
            after_sleep=1,
            log=True,
        ):
            if is_open(4):
                self.log_info("点击入口后已确认活动层面板打开")
                return True
        self.log_error("活动层 F2 面板未打开：按键重试及入口点击未成功，跳过领奖和浇花")
        return False

    def _claim_activity_panel_rewards(self):
        """领取逸趣导算进度奖励，并关闭每次领取后的通用奖励弹层。"""
        if not self._dismiss_activity_progress_dialog():
            self.info_set("逸趣导算奖励", "待核查：奖励清单未关闭")
            return "待核查"
        progress_match = re.compile(r"逸\s*趣\s*导\s*算\s*进\s*度")
        progress_box = self.box_of_screen(0.15, 0.25, 0.39, 0.39)

        def on_progress_page(timeout):
            return self.wait_ocr(match=progress_match, box=progress_box, time_out=timeout, raise_if_not_found=False)

        if not on_progress_page(1):
            switched = self.wait_click_ocr(
                match=re.compile(r"逸\s*趣\s*事\s*件"),
                box=self.box_of_screen(0.14, 0.15, 0.25, 0.25),
                time_out=4,
                after_sleep=1,
                raise_if_not_found=False,
            )
            if not switched or not on_progress_page(4):
                self.info_set("逸趣导算奖励", "待核查：未确认逸趣事件进度页")
                self.log_warning("未确认逸趣事件进度页，跳过领奖")
                return "待核查"
        claim_match = re.compile(r"^\s*(?:[一-]\s*)?键\s*领\s*取\s*$")
        claim_box = self.box_of_screen(0.151, 0.735, 0.39, 0.83)
        claimed = False
        for _ in range(5):
            if not self.wait_click_ocr(
                match=claim_match,
                box=claim_box,
                time_out=1,
                raise_if_not_found=False,
                after_sleep=0.5,
                log=True,
            ):
                break
            # 弹层等 15 秒：升级动画要约 12 秒才放完（见 _close_reward_popup），上游只等 4 秒
            if not self.wait_ocr(match=pop_ups, box=self.box.bottom, time_out=15, raise_if_not_found=False):
                self.info_set("逸趣导算奖励", "待核查：未确认逸趣领奖弹窗")
                self.log_warning("未确认逸趣领奖弹窗")
                return "待核查"
            self._close_reward_popup()
            if not on_progress_page(4):
                self.info_set("逸趣导算奖励", "待核查：领取后未确认回到逸趣进度页")
                self.log_warning("领取后未确认回到逸趣进度页")
                return "待核查"
            claimed = True
        if claimed:
            self.log_info("活动层逸趣导算进度奖励已领取")
        return True

    def _close_reward_popup(self, time_out=15):
        """关闭领奖后的「获得道具」弹层：点底部「点击空白处关闭」，不按 ESC（会把 F2 面板一起关掉）。

        实录 2026-10-21：领奖让活动层升到 Lv.10，「获得道具」要等约 12 秒升级动画才出来，
        原来 wait_pop_up(time_out=6) 没等到就返回，弹层一直盖着栽培页签，浇灌被跳过。
        """
        hint = re.compile(r"(?:空\s*白\s*)?处\s*关\s*闭$")
        title = re.compile(r"^获\s*得\s*道\s*具$")
        wait = time_out
        for _ in range(4):
            found = self.wait_ocr(match=[hint, title], time_out=wait, raise_if_not_found=False)
            if not found:
                return True
            hints = [b for b in found if hint.search(b.name)]
            if hints:
                self.click(hints[0], after_sleep=1.5)
            else:
                self.click(0.5, 0.9, after_sleep=1.5)
            wait = 3
        self.log_warning("「获得道具」弹层点了多次仍未关闭")
        return False

    def _dismiss_activity_progress_dialog(self):
        """关闭遮住栽培页签的进度窗口，并确认它已消失。"""
        # 总览本身也显示“逸趣导算进度”；只有弹窗独有的“奖励清单”才能授权返回。
        # 关闭后仍应按同一标记核验，不能把露出的总览标题当成关闭失败。
        match = re.compile(r"奖\s*励\s*清\s*单")
        box = self.box_of_screen(0.13, 0.16, 0.87, 0.82)
        if not self.wait_ocr(match=match, box=box, time_out=1, raise_if_not_found=False):
            return True
        self.back(after_sleep=1)
        if self.wait_ocr(match=match, box=box, time_out=2, raise_if_not_found=False):
            self.log_warning("逸趣导算进度窗口未关闭，跳过被遮挡的栽培入口")
            return False
        return True

    def water_flowers(self, harvested=False):
        """验证浇灌次数，无法识别栽培入口时标记待核查。

        花熟了花盆页没有浇灌、只有「收获」：先收获，再从头走一遍，空盆按「栽培种子」播种后接着浇。
        harvested：这一轮是收获之后重走的，不再收获第二次。
        """
        self.info_set("current_task", "water_flowers")
        if not self._ensure_activity_panel():
            self.info_set("浇灌", "已跳过：未识别到栽培入口")
            self.log_info("未识别到栽培入口，跳过浇灌并继续后续任务")
            return "待核查"
        # F2 可能先停在逸趣导算奖励页；先处理奖励，再导航到栽培。
        rewards_uncertain = self._claim_activity_panel_rewards() == "待核查"
        if self._dismiss_activity_progress_dialog() is False:
            self.info_set("浇灌", "待核查：进度窗口未关闭")
            return "待核查"
        # 实录 2026-10-22：领奖升到 Lv.11 多弹了一层升级提示，关进度窗口的 ESC 把整个 F2 面板也关了，
        # 画面只剩活动层背景，找不到栽培页签，浇灌被跳过（游戏里显示「今日未浇水」）。面板没了就重新打开
        if not self._ensure_activity_panel():
            self.info_set("浇灌", "已跳过：未识别到栽培入口")
            self.log_info("关掉进度窗口后 F2 面板没能重新打开，跳过浇灌并继续后续任务")
            return "待核查"
        watering_match = re.compile(r"浇\s*灌")
        on_watering_page = False
        on_overview = False
        # 领奖已确认时就在逸趣页。只有页签未确认时才需检查原地是否已是栽培页。
        if rewards_uncertain:
            on_watering_page = self.wait_ocr(
                match=watering_match, box=self.box.right, time_out=2, raise_if_not_found=False
            )
            if not on_watering_page:
                # 空盆时概览只有一句「当前未种植花朵，可找到海伦娜进行种植」和「前往」
                on_overview = self.wait_ocr(
                    match=re.compile(r"栽\s*培\s*天\s*数|生\s*长\s*阶\s*段|未\s*种\s*植\s*花\s*朵"),
                    box=self.box_of_screen(0.36, 0.43, 0.85, 0.59),
                    time_out=2,
                    raise_if_not_found=False,
                    log=True,
                )
        if on_overview:
            self.log_info("F2 已打开栽培概览，直接前往浇灌")
        if not on_watering_page and not on_overview:
            # 未进入栽培页时才切换页签，允许文字前带图标。
            if not self.wait_click_ocr(
                match=re.compile(r"栽\s*培"),
                box=self.box_of_screen(0.30, 0.15, 0.42, 0.25),
                time_out=10,
                raise_if_not_found=False,
                after_sleep=2,
                log=True,
            ):
                self.info_set("浇灌", "已跳过：未识别到栽培入口")
                self.log_info("未识别到栽培入口，跳过浇灌并继续后续任务")
                return "待核查"
        if not self.wait_ocr(match=watering_match, box=self.box.right, time_out=3, raise_if_not_found=False):
            # 部分界面先显示栽培概览，需点击“前往”才进入花盆页面。
            if not self.wait_click_ocr(
                match=re.compile("前往"),
                box=self.box.bottom_right,
                time_out=5,
                raise_if_not_found=False,
                after_sleep=3,
                log=True,
            ):
                self.info_set("浇灌", "已跳过：未识别到浇灌入口")
                self.log_info("未识别到浇灌入口，跳过浇灌并继续后续任务")
                return "待核查"
        kind, watering_buttons = self._flowerpot_page(time_out=10)
        if kind == "harvest":
            self._harvest_flower(watering_buttons[0])
            if harvested:
                self.log_warning("收获后花盆页又是「收获」，不再重复点")
                return "待核查"
            # 收获后回到活动层、F2 面板也关了，从头再走一遍：空盆 → 选种子播种 → 浇灌
            return self.water_flowers(harvested=True)
        if kind == "seed":
            planted = self._plant_seed()
            if planted is not True:
                return planted
            kind, watering_buttons = self._flowerpot_page(time_out=15)
            if kind != "water":
                self.debug_shot("flowerpot_after_seed")
                self.log_info(f"播种后没看到浇灌按钮，画面：{[b.name for b in self.ocr()][:15]}")
        if kind != "water":
            self.info_set("浇灌", "已跳过：未进入浇灌页面")
            self.log_info("未进入浇灌页面，跳过浇灌并继续后续任务")
            return "待核查"
        # 用按钮文字定位下方次数。旧固定区域只框住“浇灌”，漏掉了次数。
        # 限制在浇灌这一列，避免把右侧施肥的 1/1 当成浇水完成。
        watering_button = watering_buttons[0]
        center_x = (watering_button.x + watering_button.width / 2) / self.width
        bottom_y = (watering_button.y + watering_button.height) / self.height
        count_box = self.box_of_screen(
            max(0, center_x - 0.05), bottom_y, min(1, center_x + 0.05), min(1, bottom_y + 0.12)
        )
        done_match = re.compile(r"^\s*1\s*[/／]\s*1\s*$")
        if self.wait_ocr(match=done_match, box=count_box, time_out=1, raise_if_not_found=False):
            self.log_info("今日已浇灌，跳过重复浇花")
            self.back(after_sleep=2)
            return "待核查" if rewards_uncertain else True
        if not self.wait_click_ocr(
            match=watering_match, box=self.box.right, time_out=5, raise_if_not_found=False, after_sleep=2, log=True
        ):
            self.log_error("未找到浇灌按钮，跳过浇花")
            return False
        self.wait_pop_up(count=1, time_out=5)
        completed = bool(
            self.wait_ocr(match=done_match, box=count_box, time_out=10, raise_if_not_found=False, log=True)
        )
        if not completed:
            self.log_error("点击浇灌后未检测到次数 1/1，浇花未确认完成")
        # 关闭栽培页面后，由活动层共用的 ensure_main 处理退出确认。
        self.back(after_sleep=2)
        return "待核查" if completed and rewards_uncertain else completed

    def _flowerpot_page(self, time_out=10):
        """点「前往」之后的花盆页是哪一种，返回 (种类, 对应的框)。

        water：有「浇灌」；harvest：花熟了，右下角只有「收获 获得【三色堇】」；
        seed：空盆，右上角「请选择一个种子进行播种」；都没有返回 (None, [])。
        """
        watering = re.compile(r"浇\s*灌")
        harvest = re.compile(r"^\s*收\s*获\s*$")
        seed = re.compile(r"选\s*择.{0,4}种\s*子|进\s*行\s*播\s*种")
        found = (
            self.wait_ocr(
                match=[watering, harvest, seed], box=self.box.right, time_out=time_out, raise_if_not_found=False
            )
            or []
        )
        for kind, pattern in (("water", watering), ("harvest", harvest), ("seed", seed)):
            boxes = [b for b in found if pattern.search(b.name)]
            if boxes:
                return kind, boxes
        return None, []

    def _harvest_flower(self, button):
        """花熟了点「收获」，关掉「获得道具」。

        实录 2026-11-11：三色堇种了 24 天，盛放值 90/90，生长阶段「可收获」。花盆页没有浇灌按钮，
        右下角是「收获 获得【三色堇】」，原来等不到浇灌就跳过（活动层记待核查）。点「收获」弹「获得道具」
        （三色堇 ×1，顺带解锁两个成就），关掉后回到活动层、F2 面板也关了，栽培页变成「当前未种植花朵」。
        """
        self.log_info("花熟了（栽培「可收获」），点「收获」", notify=False)
        self.click(button, after_sleep=2)
        self._close_reward_popup()
        self.info_set("栽培", "已收获")

    def _plant_seed(self):
        """空花盆的选种子页：按「栽培种子」点种子卡片，再点「确认」播种；选了「不种」就退出来让用户自己选。

        实录 2026-11-11：收获后栽培页是「当前未种植花朵，可找到海伦娜进行种植」，点「前往」走到海伦娜那里，
        右边列出三色堇、幽蓝美人、紫阳花、番茄四张卡片（默认选中第一张），右下角「确认」。
        """
        seed = (self.config.get("栽培种子") or NO_SEED).strip()
        if seed == NO_SEED:
            self.info_set("栽培", "待核查：花盆空着，「栽培种子」选了不种")
            self.log_info("花盆空着，「栽培种子」选了「不种」，不替你选种子", notify=True)
            self.back(after_sleep=2)
            return "待核查"
        if not self.wait_click_ocr(
            match=re.compile(rf"^\s*{re.escape(seed)}\s*$"),
            box=self.box.right,
            time_out=3,
            raise_if_not_found=False,
            after_sleep=1,
            log=True,
        ):
            self.info_set("栽培", f"待核查：选种子页没找到「{seed}」")
            self.log_warning(f"选种子页没找到「{seed}」，不播种")
            self.back(after_sleep=2)
            return "待核查"
        if not self.wait_click_ocr(
            match=re.compile(r"^\s*确\s*认\s*$"),
            box=self.box.bottom_right,
            time_out=3,
            raise_if_not_found=False,
            after_sleep=3,
            log=True,
        ):
            self.info_set("栽培", "待核查：选种子页没找到「确认」")
            self.log_warning("选种子页没找到「确认」，不播种")
            self.back(after_sleep=2)
            return "待核查"
        self.log_info(f"花盆空着，播种「{seed}」", notify=False)
        self.info_set("栽培", f"已播种「{seed}」")
        return True

    def _skip_active_food_buff(self, next_match=None, stay_match=None):
        """仅处理已生效饮食的覆盖提示，取消重复制作并验证弹窗关闭。

        stay_match：取消后留在原页面时右下角的按钮。实录 2026-10-21：今天已经吃过时点「下一步」弹
        「已有 xx 生效中」，点「取消」后回到选择菜品页（右下角仍是「下一步」），不会出现「确认邀请」。
        """
        # 只点「取消」，千万不能点确认（会把材料再花一遍）；后半段同 food_active_re，覆盖 OCR 把这句拆成几段的情况
        duplicate = re.compile(
            r"同名(?:菜品|饮品)已生效|覆盖已生效(?:菜品|饮品)|当前已有.+?生效中.*确认更换|生效中|是否确认更换|已有.{0,12}生效"
        )

        def page_state():
            """页面状态判定：无重复弹窗且出现预期界面"""
            if self.ocr(match=duplicate, box=self.box.center):
                return False
            if next_match is not None:
                if stay_match is not None and self.ocr(match=stay_match, box=self.box.bottom_right):
                    return True
                return bool(self.ocr(match=next_match, box=self.box.center))
            return (
                not self.ocr(match="饮品加成")
                and len(self.ocr(match=["Esc", "P", "M", "F1", "F2", "F3", "F4"], box=self.box.top)) >= 5
            )

        if not self.wait_until(
            lambda: self.ocr(match=duplicate, box=self.box.center),
            time_out=3,
            raise_if_not_found=False,
        ):
            return None
        if not self.wait_click_ocr(
            match="取消",
            box=self.box.center,
            time_out=2,
            raise_if_not_found=False,
            after_sleep=0.5,
        ):
            self.screenshot("food_duplicate_cancel_failed")
            return False
        if not self.wait_until(page_state, time_out=3, settle_time=0):
            self.screenshot("food_duplicate_dialog_blocked")
            return False
        self.log_info("已确认同名饮食增益生效，取消重复制作，继续日常")
        return True

    def _confirm_drink_result(self):
        """确认饮品结果页已关闭并回到活动层，丢失点击最多重试三次。"""

        def returned_to_layer():
            # time_out=0 在 ok-script 中使用默认超时，不能用于外层轮询。
            # HUD 同样直接读取当前帧，避免 is_free_layer 内部再次等待。
            """单帧确认结果页消失且活动层 HUD 出现，避免嵌套默认超时。"""
            return (
                not self.ocr(match="饮品加成")
                and len(self.ocr(match=["Esc", "P", "M", "F1", "F2", "F3", "F4"], box=self.box.top)) >= 5
            )

        level_up = re.compile(r"等\s*级\s*提\s*升|(?:空\s*白\s*)?处\s*关\s*闭$")
        for attempt in range(3):
            if not self.wait_click_ocr(
                match=re.compile(r"^\s*确\s*认\s*$"),
                box=self.box.bottom,
                time_out=3,
                raise_if_not_found=False,
                after_sleep=1,
            ):
                if returned_to_layer():
                    return True
            elif self.wait_until(returned_to_layer, time_out=4, settle_time=0.3):
                return True
            # 实录 2026-10-25：喝水的经验让活动层升到 Lv.12，结果页关掉后弹「活动层等级提升」盖住 HUD，
            # 底部「点击空白处关闭」点掉就回到活动层；原来只会重找「确认」，三次后误报喝水失败。
            if popup := self.ocr(match=level_up):
                hints = [b for b in popup if "关" in getattr(b, "name", "")]
                self.log_info("饮品结果后弹出「活动层等级提升」，点空白处关闭")
                if hints:
                    self.click(hints[0], after_sleep=1.5)
                else:
                    self.click(0.5, 0.95, after_sleep=1.5)
                if self.wait_until(returned_to_layer, time_out=4, settle_time=0.3):
                    return True
            self.log_warning(f"饮品加成确认后未返回活动层，重试 {attempt + 1}/3")
        self.screenshot("drink_result_blocked")
        return False

    def _select_regular_food_tab(self):
        """进烹饪页后确认停在左侧第三个「常规菜品」页签（每日首次免费），不在就切过去。

        实录 2026-10-25：另一个账号进来默认是第一个「自研烹饪」页签，没有食材（「暂无可选择食材」），
        点「下一步」不会出「确认邀请」，吃饭被判失败；第二个「创意烹调」也是「暂无可选择菜谱」。
        """
        title = re.compile(r"常\s*规\s*菜\s*品")
        title_box = self.box_of_screen(0.18, 0.13, 0.6, 0.22)
        if self.wait_ocr(match=title, box=title_box, time_out=3, raise_if_not_found=False):
            return True
        self.log_info("烹饪页不在「常规菜品」页签，切到左侧第三个页签")
        self.click_relative(0.148, 0.415, after_sleep=1)
        if self.wait_ocr(match=title, box=title_box, time_out=3, raise_if_not_found=False):
            return True
        self.ocr(log=True)
        self.screenshot("food_regular_tab_missing")
        return False

    def _nudge_food_entry(self, entry_match):
        """实录：走完站在了交互点旁边（图标已经显示）但提示文字没出来，往前/往后蹭一小步再看。"""
        for key, hold in (("w", 0.25), ("s", 0.4)):
            self.log_info(f"没看到「{entry_match.pattern}」提示，按 {key} {hold}s 微调位置再找", notify=False)
            self.press_keys_sequence([key], [hold], sleep_between=0)
            self.sleep(0.8)
            if result := self.wait_ocr(match=entry_match, time_out=2):
                return result
        return None

    def do_food_flow(
        self,
        *,
        enter_func,
        entry_match,
        main_btn,
        second_btn,
        skip_end_match,
        need_extra_confirm=False,
        need_again_test=False,
        done_match=None,
    ):
        """
        返回 True 表示流程完成；'done' 表示今天已经做过（已跳过）；失败时返回 'entry'、'button' 或 'confirm' 表示失败阶段。
        done_match：进到界面后右下角出现这个字样（如喝水的「今日已饮用」）就说明今天做过了，直接退出。
        """
        enter_func(after_sleep=1)
        times = 3 if main_btn == "制作" else 2 if need_again_test else 1
        entry_attempt = 0
        cooking_failures = 0
        retry_cooking = False
        return_cooking_match = re.compile(r"^\s*返\s*回\s*烹\s*饪\s*$")
        while entry_attempt < times or retry_cooking:
            if retry_cooking:
                # 返回烹饪已到配方页，不重复移动或 Alt 点击活动层入口。
                retry_cooking = False
            elif result := self.wait_ocr(match=entry_match, time_out=3) or self._nudge_food_entry(entry_match):
                entry_attempt += 1
                drink_done = False
                if main_btn == "制作":
                    for entry in result:
                        name = getattr(entry, "name", "")
                        title = re.search(r"茶\s*歇\s*一\s*刻", name)
                        if not title:
                            continue
                        count = re.search(r"(\d+)\s*[/／]\s*(\d+)\s*$", name[title.end() :])
                        if count:
                            drink_done = count.groups() == ("1", "1")
                        else:
                            # 计数可能被 OCR 分成独立框，只读取入口旁及下方的局部区域。
                            h = entry.height
                            count_box = self.box_of_screen(
                                max(0, (entry.x - h) / self.width),
                                max(0, (entry.y - h / 2) / self.height),
                                min(1, (entry.x + entry.width + 4 * h) / self.width),
                                min(1, (entry.y + 3 * h) / self.height),
                            )
                            drink_done = bool(
                                self.ocr(
                                    match=re.compile(r"^\s*1\s*[/／]\s*1\s*$"),
                                    box=count_box,
                                    log=True,
                                )
                            )
                        if drink_done:
                            break
                if drink_done:
                    self.log_info("茶歇一刻 1/1：今日喝水已完成，跳过重复制作")
                    return True
                self.click_with_key("alt", result)
                if main_btn == "下一步" and not self._select_regular_food_tab():
                    self.back(after_sleep=2)
                    return "button"
            else:
                self.screenshot(f"food_entry_missing_{entry_match.pattern}")
                return "entry"
            if done_match is not None and self.wait_ocr(
                match=done_match, box=self.box.bottom_right, time_out=3, raise_if_not_found=False, log=True
            ):
                # 实录截图 tests/fixtures/drink_already_done_1280x768.jpg：右下角按钮变成「今日已饮用」
                self.log_info(f"右下角显示「{done_match.pattern}」，今天已经做过，退出", notify=True)
                self.screenshot("food_already_done")
                self.back(after_sleep=2)
                return "done"
            if self.wait_click_ocr(match=main_btn, box=self.box.bottom_right, time_out=10):
                if main_btn == "下一步":
                    duplicate_result = self._skip_active_food_buff(next_match=second_btn, stay_match=main_btn)
                else:
                    duplicate_result = self._skip_active_food_buff()
                if duplicate_result is True:
                    return True
                if duplicate_result is False:
                    return "confirm"
                if main_btn == "制作":
                    confirm_match = re.compile(r"^\s*确\s*认\s*$")
                    if not self.wait_until(lambda: bool(self.ocr(match=confirm_match)), time_out=3, settle_time=0):
                        if not self.ocr(match="制作", box=self.box.bottom_right):
                            self.screenshot("food_make_unknown_page")
                            return "confirm"
                        if not self.wait_click_ocr(match="制作", box=self.box.bottom_right, time_out=2):
                            # 页面可能在重试前后推进；点击未命中时再确认一次结果页。
                            if not self.wait_until(
                                lambda: bool(self.ocr(match=confirm_match)), time_out=3, settle_time=0
                            ):
                                self.screenshot("food_make_retry_failed")
                                return "confirm"
                        duplicate_result = self._skip_active_food_buff()
                        if duplicate_result is True:
                            return True
                        if duplicate_result is False:
                            return "confirm"
                        if not self.wait_until(lambda: bool(self.ocr(match=confirm_match)), time_out=3, settle_time=0):
                            self.screenshot("food_make_not_advanced")
                            return "confirm"
                if not self.wait_click_ocr(match=second_btn, time_out=3, after_sleep=2):
                    # 实录：今天已经吃过饭时点「下一步」后不会出现「确认邀请」，留下画面文字和截图，好判断是不是"已完成"
                    self.log_info(f"没找到「{second_btn}」，当前画面文字见下一行 OCR 日志", notify=False)
                    self.ocr(log=True)
                    self.screenshot("food_second_button_missing")
                    return "confirm"
                if need_extra_confirm:
                    self.wait_click_ocr(match="确认", time_out=3, after_sleep=1)
                food_result = self.skip_dialogs(
                    end_match=[*skip_end_match, return_cooking_match] if need_extra_confirm else skip_end_match,
                    time_out=60,
                    has_dialog=not need_extra_confirm,
                    raise_if_not_found=not need_extra_confirm,
                )
                if need_extra_confirm and not food_result:
                    self.screenshot("cooking_result_unknown")
                    return "confirm"
                if need_extra_confirm and (
                    any(return_cooking_match.search(getattr(box, "name", "")) for box in food_result or [])
                    or self.ocr(match=return_cooking_match, box=self.box.bottom)
                ):
                    cooking_failures += 1
                    self.log_warning(f"烹饪失败，第 {cooking_failures}/3 次")
                    if cooking_failures < 3:
                        for _ in range(3):
                            self.wait_click_ocr(
                                match=return_cooking_match,
                                box=self.box.bottom,
                                time_out=3,
                                raise_if_not_found=False,
                                after_sleep=1,
                            )
                            if self.wait_until(
                                lambda: not self.ocr(match=return_cooking_match, box=self.box.bottom),
                                time_out=3,
                                settle_time=0.3,
                            ):
                                if not self.wait_ocr(
                                    match=main_btn, box=self.box.bottom_right, time_out=5, raise_if_not_found=False
                                ):
                                    # 返回文字的短暂漏读不代表切页成功；仍在失败页时继续有限重试。
                                    retry_page = (
                                        self.wait_ocr(
                                            match=[return_cooking_match, re.compile(rf"^\s*{re.escape(main_btn)}\s*$")],
                                            box=self.box.bottom,
                                            time_out=2,
                                            raise_if_not_found=False,
                                        )
                                        or []
                                    )
                                    if any(return_cooking_match.search(getattr(box, "name", "")) for box in retry_page):
                                        continue
                                    if any(getattr(box, "name", "").strip() == main_btn for box in retry_page):
                                        retry_cooking = True
                                        break
                                    self.screenshot("cooking_retry_menu_missing")
                                    return "confirm"
                                retry_cooking = True
                                break
                        if retry_cooking:
                            continue
                        self.screenshot("cooking_return_blocked")
                    else:
                        self.screenshot("cooking_retry_exhausted")
                    # 连续失败或无法返回配方时退出结果页，避免阻塞后续日常。
                    for _ in range(3):
                        if self.is_free_layer(time_out=1):
                            break
                        if not self.wait_ocr(
                            match=return_cooking_match,
                            box=self.box.bottom,
                            time_out=3,
                            raise_if_not_found=False,
                        ):
                            continue
                        self.wait_click_ocr(
                            match=re.compile(r"^\s*确\s*认\s*$"),
                            box=self.box.bottom,
                            time_out=3,
                            raise_if_not_found=False,
                            after_sleep=1,
                        )
                        if self.is_free_layer(time_out=3):
                            break
                    if not self.is_free_layer(time_out=4):
                        self.screenshot("cooking_failed_result_blocked")
                    return "confirm"
                if skip_end_match == ["饮品加成"]:
                    if self._confirm_drink_result() is False:
                        self.log_error("饮品加成确认失败：结果页未关闭")
                        return "confirm"
                    return True
                if not self._confirm_meal_result():
                    self.log_error("用餐效果确认失败：未返回活动层")
                    return "confirm"
                return True
            else:
                # 限时等原入口重新可识别后才重试 Alt 点击；未知页不盲点。
                if entry_attempt < times and self.wait_ocr(match=entry_match, time_out=3):
                    continue
                else:
                    self.ocr(log=True, screenshot=True)
                    self.screenshot("food_main_button_missing")
                    self.back(after_sleep=2)
                    return "button"
        return "button"

    def _route(self, key):
        value = str(self.config.get(key) or "").strip()
        legacy, current = LEGACY_ROUTES[key]
        if not value or value == legacy:
            if value:
                self.log_info(f"「{key}」还是旧默认值 {legacy}（按停顿走量的），改用连续按键的 {current}", notify=False)
            return current
        return value

    def go_drink(self, after_sleep=None):
        down_times = parse_time_option(self._route("喝水"))
        self.press_keys_sequence(["a", "w", "d"], down_times, sleep_between=0)
        if after_sleep and after_sleep > 0:
            self.sleep(after_sleep)

    def go_eat(self, after_sleep=None):
        down_time = float(self._route("吃饭"))
        self.press_keys_sequence(["s"], [down_time], sleep_between=0)
        if after_sleep and after_sleep > 0:
            self.sleep(after_sleep)

    def push_current_event(self):
        """
        当期活动的剧情、物资还没推到 100% 就先推图，后面的「活动自律」才有关可打。
        实录 2026-12-25：天命终轨刚开时「活动自律」只有「需要完成前置关卡」，单独跑了一次推图才打通；用户要求以后每期自动推，物资也推。
        """
        self.info_set("current_task", "push_current_event")
        cards, unfinished = self.get_task_by_class(EventMapTask).push_current_for_daily(self)
        if not cards:
            return "已跳过"
        if unfinished:
            self.info_set("当期活动推图", f"待核查：{'、'.join(unfinished)} 进度或章节奖励未确认")
            return "待核查"
        return True

    def activity(self):
        activity_wuzi_names = [name.strip() for name in str(self.config.get("当前物资关卡名称")).split("-")]
        self.info_set("current_task", "activity")
        self.set_lineup_kind("活动")
        locked = False
        if to_activity_page := self.wait_click_ocr(
            match=["限时开启"], box=self.box.top_right, after_sleep=2, raise_if_not_found=False, time_out=4
        ):
            if activities := self.wait_ocr(match=["开启中"], box=self.box.bottom_left, time_out=4):
                activity_count = 0
                for activity in activities:
                    self.ensure_main()
                    self.click(to_activity_page, after_sleep=2)
                    self.click(activity)
                    if activity_count >= len(activity_wuzi_names):
                        activity_count -= 1
                    name_re = activity_wuzi_names[activity_count]
                    activity_count += 1
                    chapter_re = re.compile(rf"{re.escape(name_re)}[·・：]{chapter_suffix_re}")
                    to_clicks = self.wait_ocr_until_count(
                        match=[chapter_re], box=None, min_count=2, timeout=5, settle_time=2, log=True
                    )
                    if to_clicks:
                        up = None
                        middle = None
                        down = None
                        for click in to_clicks:
                            if up_chapter_re.search(click.name):
                                up = click
                            elif middle_chapter_re.search(click.name):
                                middle = click
                            elif down_chapter_re.search(click.name):
                                down = click

                        chapter_boxes = [box for box in (up, middle, down) if box]
                        wuzi_boxes = self.wait_ocr(
                            match=re.compile("物资"), box=None, time_out=4, settle_time=2, log=True
                        )
                        click_boxes = (
                            self._filter_boxes_near_candidates(chapter_boxes, wuzi_boxes) if wuzi_boxes else []
                        )

                        if not click_boxes:
                            click_boxes = chapter_boxes

                        click_boxes = sorted(click_boxes, key=self._chapter_click_order)

                        for chapter in click_boxes:
                            self.click(chapter, after_sleep=0.2)
                    elif to_clicks := self.wait_ocr(
                        match=["活动战役", re.compile("物资")],
                        box=self.box.bottom,
                        raise_if_not_found=False,
                        time_out=4,
                        settle_time=2,
                        log=True,
                    ):
                        self.click(to_clicks, after_sleep=2)
                    if to_clicks:
                        self.sleep(2)
                        if wu_zi := self.ocr(match=re.compile("物资"), box=self.box.bottom_right):
                            self.click(wu_zi, after_sleep=0.5)
                        battles = self.wait_ocr(match=map_re, time_out=4)
                        if battles:
                            self.click(battles[-1])
                            if self._activity_stage_locked(battles[-1]):
                                locked = True
                                continue
                            self.fast_combat(set_cost=1, battle_max=6, activity=True)
            else:
                self.log_info("找不到开启的活动")
        self.ensure_main()
        return "待核查" if locked else None

    def _activity_stage_locked(self, stage):
        """关卡面板写着「需要完成前置关卡」、没有「自律」：这期活动还没手动打过，自律用不了。

        实录 2026-11-25：新一期活动完成度 0%，物资模式点最后一关，面板右下只有「需要完成前置关卡」，
        原来等「自律」超时抛 WaitFailedException，一键日常记成异常。
        没认出任何一个时返回 False，照旧交给 fast_combat（它等不到「自律」会报错）。
        """
        boxes = self.wait_ocr(
            match=["自律", activity_stage_locked_re], box=self.box.right, time_out=6, raise_if_not_found=False
        )
        names = [box.name for box in boxes or []]
        if "自律" in names or not any(activity_stage_locked_re.search(name) for name in names):
            return False
        self.log_info(
            f"活动关卡 {stage.name} 要先完成前置关卡（这期活动还没手动打过），自律用不了，先跳过", notify=True
        )
        self.info_set("活动自律", "待核查：活动关卡还没通关，要先手动打一遍")
        self.screenshot("activity_stage_locked")
        return True

    def find_activities(self):
        return self.wait_ocr(match=[activity_time_re], box=self.box.bottom_left, raise_if_not_found=False, time_out=4)

    def find_latest_activity(self):
        boxs = self.find_activities()

        def parse_time(name):
            match = activity_time_re.match(name)
            if match:
                days = int(match.group(1))
                hours = int(match.group(2))
                return days * 24 + hours
            return 0

        if not boxs:
            return None
        longest = max(boxs, key=lambda b: parse_time(b.name))
        return longest
