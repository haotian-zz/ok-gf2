"""元旦贺卡和没有跳过按钮的大厅对白。只在回主页时处理。"""

import cv2
import numpy as np


def greeting_page(frame):
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3:
        return None
    h, w = frame.shape[:2]
    if h < 540 or abs(w / h - 16 / 9) > 0.02:
        return None

    def region(x, y, dx=0.01, dy=0.015):
        return frame[int(h * (y - dy)) : int(h * (y + dy)), int(w * (x - dx)) : int(w * (x + dx)), :3]

    # 2027 元旦卡片有红色封面、金色礼物和纽扣，两侧是深色背景。
    def near(x, y, bgr):
        return np.max(np.abs(region(x, y).mean(axis=(0, 1)) - bgr)) < 34

    if (
        near(0.35, 0.66, (62, 95, 200))
        and near(0.54, 0.66, (59, 81, 182))
        and near(0.625, 0.346, (80, 147, 185))
        and near(0.604, 0.495, (70, 143, 184))
        and all(region(x, 0.5).mean() < 54 for x in (0.24, 0.77))
    ):
        return "card"

    # 对白只有左上角的白色列表图标，底部一行黄色名字、白色台词。
    menu = region(0.027, 0.048, 0.011, 0.014)
    mask = (menu.min(axis=2) > 208).astype(np.float32)
    if not 0.30 < mask.mean() < 0.65:
        return None
    rows = cv2.resize(mask, (20, 14), interpolation=cv2.INTER_AREA)[:, 8:16].mean(axis=1)
    if np.count_nonzero(rows > 0.60) < 4 or np.count_nonzero(np.diff(rows > 0.5)) < 6:
        return None
    line = region(0.5, 0.95, 0.235, 0.025)
    b, g, r = cv2.split(line)
    name = (r > 189) & (g > 158) & (b < 155)
    text = line.min(axis=2) > 190
    if 0.002 < name.mean() < 0.04 and 0.006 < text.mean() < 0.15:
        return "dialog"
    return None
