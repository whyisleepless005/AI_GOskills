# -*- coding: utf-8 -*-
"""
dialog.py —— AI 对话指令解析（规则版初版）

对应概述里的"AI 对话"：用普通话下指令，系统听懂并执行。
初版用关键词规则解析（不接大模型也能跑）；接口留好，之后可替换成 LLM。
如果配了大模型 API，可在 parse() 里加一条"调用 LLM"的分支。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class Intent:
    """一条被识别出来的用户意图。"""
    action: str                 # 动作类型，见下方 ACTION_*
    payload: dict               # 附带的参数
    raw: str                    # 原始输入
    confidence: float = 1.0

    ACTION_PLAN = "plan"              # 重新规划
    ACTION_DELAY = "delay"            # 往后挪
    ACTION_ADD = "add"                # 加地点
    ACTION_REMOVE = "remove"          # 删地点
    ACTION_SHORTEN_TIME = "shorten_time"  # 可用时间变少
    ACTION_WEATHER = "weather"        # 天气变化
    ACTION_EXPORT = "export"          # 导出
    ACTION_BUDGET = "budget"          # 调整预算
    ACTION_BUDGET_QUERY = "budget_query"  # 查询预算明细
    ACTION_UNKNOWN = "unknown"        # 没听懂


class DialogParser:
    """把中文句子解析成 Intent。"""

    # 匹配"往后挪/推迟 N 小时/分钟"
    _DELAY_RE = re.compile(r"(?:往后挪|推迟|延后|晚一点|延迟)\s*(\d+)?\s*(小时|分钟)?")
    # 匹配"去掉/删除 XX"
    _REMOVE_RE = re.compile(r"(?:删除|去掉|移除|不去|取消)\s*(.+)")
    # 匹配"加上/添加/想去 XX"
    _ADD_RE = re.compile(r"(?:加上|添加|增加|再加|想去|顺便去)\s*(.+)")
    # 匹配"时间少了/只有到 X 点"
    _TIME_RE = re.compile(r"时间.{0,4}(?:少|紧|不够)|只(?:有|到)")
    _UNTIL_HOUR_RE = re.compile(
        r"((?:上午|下午|晚上|中午)?)\s*(\d{1,2})\s*[点:：]"
    )
    _WEATHER_RE = re.compile(r"(下雨|下雨了|要下雨|暴雨|下雪|高温|太热|阴天|变天)")
    # 预算：设成 N 元 / 预算 N / 控制在 N 元以内
    _BUDGET_RE = re.compile(r"(?:预算|花费|控制).{0,6}?(\d+(?:\.\d+)?)\s*(?:元|块|rmb)?", re.I)
    _BUDGET_QUERY_RE = re.compile(r"(预算|花费|费用|多少钱|明细)")

    def parse(self, text: str) -> Intent:
        text = (text or "").strip()
        if not text:
            return Intent(Intent.ACTION_UNKNOWN, {}, text)

        # 1. 天气变化
        m = self._WEATHER_RE.search(text)
        if m:
            word = m.group(1)
            wmap = {"下雨": "雨", "下雨了": "雨", "要下雨": "雨", "暴雨": "雨",
                    "下雪": "雪", "高温": "高温", "太热": "高温", "阴天": "阴", "变天": "阴"}
            return Intent(Intent.ACTION_WEATHER, {"weather": wmap.get(word, "阴")}, text)

        # 1.5 预算：带数字=设置上限；只提预算/费用=查询明细
        m = self._BUDGET_RE.search(text)
        if m:
            return Intent(Intent.ACTION_BUDGET, {"limit": float(m.group(1))}, text)
        if self._BUDGET_QUERY_RE.search(text) and not re.search(r"(加|删|改|调).{0,3}(预算|费用)", text):
            return Intent(Intent.ACTION_BUDGET_QUERY, {}, text)

        # 2. 往后挪
        m = self._DELAY_RE.search(text)
        if m:
            num = int(m.group(1) or 1)
            unit = m.group(2) or "小时"
            minutes = num * (60 if unit == "小时" else 1)
            return Intent(Intent.ACTION_DELAY, {"minutes": minutes}, text)

        # 3. 删除地点
        m = self._REMOVE_RE.search(text)
        if m:
            return Intent(Intent.ACTION_REMOVE,
                          {"keyword": self._clean(m.group(1))}, text)

        # 4. 添加地点
        m = self._ADD_RE.search(text)
        if m:
            return Intent(Intent.ACTION_ADD,
                          {"keyword": self._clean(m.group(1))}, text)

        # 5. 时间变少
        m = self._TIME_RE.search(text)
        if m:
            hour = None
            hm = self._UNTIL_HOUR_RE.search(text)
            if hm:
                period, num = hm.group(1), hm.group(2)
                hour = int(num)
                # "下午/晚上 4 点" -> 16 点；"中午12点"保持 12
                if period in ("下午", "晚上") and hour < 12:
                    hour += 12
                elif period == "中午" and hour < 11:
                    hour += 12
            return Intent(Intent.ACTION_SHORTEN_TIME, {"until_hour": hour}, text)

        # 6. 导出
        if re.search(r"(导出|保存|分享|发给我|清单)", text):
            return Intent(Intent.ACTION_EXPORT, {}, text)

        # 7. 重新规划
        if re.search(r"(重新|重排|再排|规划|安排)", text):
            return Intent(Intent.ACTION_PLAN, {}, text)

        return Intent(Intent.ACTION_UNKNOWN, {}, text)

    @staticmethod
    def _clean(s: str) -> str:
        """去掉用户输入里的语气词、标点。"""
        s = re.sub(r"[，。！？、,.\s]|吧|呢|啊|一下|一个", "", s)
        return s.strip("的了")


if __name__ == "__main__":
    parser = DialogParser()
    for sentence in [
        "帮我把下午的安排往后挪一小时",
        "突然下雨了",
        "加上南锣鼓巷",
        "去掉故宫",
        "时间不够了，只到下午4点",
        "导出行程清单",
    ]:
        it = parser.parse(sentence)
        print(f"{sentence!r} -> {it.action} {it.payload}")
