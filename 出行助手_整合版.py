# -*- coding: utf-8 -*-
"""
=============================================================================
 AI 出行规划与行程调整助手 —— 单文件整合版
=============================================================================
 把所有功能整合到这一个文件里，方便队友复制走直接运行（零基础也能看懂）。
 只依赖 Python 标准库，不需要 pip 安装任何东西。
 已接入高德地图开放平台 API：有 Key 且联网时自动用真实路径耗时与实时天气，
 没网/请求失败自动降级为离线估算（宁可降级，不可中断）。

 运行方式：
     python 出行助手_整合版.py            # 交互式菜单
     python 出行助手_整合版.py --demo     # 一键演示完整流程

 结构（从上到下按顺序读即可）：
    第 0 部分  配置：所有可调参数集中在这里
    第 1 部分  数据模型：POI / 偏好 / 行程 / 调整日志
    第 2 部分  离线地点数据 + 距离计算
    第 3 部分  评分：给地点打分
    第 4 部分  排序：状态压缩DP / 遗传算法 / 最近邻
    第 5 部分  规划：生成时间表
    第 6 部分  调整：天气/超时/加减地点时的分级放宽
    第 7 部分  对话：听懂普通话指令
    第 8 部分  存储：SQLite 本地数据库
    第 9 部分  导出：行程单
    第 10 部分 主程序：交互菜单 & 演示
=============================================================================
"""

from __future__ import annotations

import math
import random
import re
import sqlite3
import sys
import time as _time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import permutations
from typing import Dict, List, Optional, Tuple

# =============================================================================
# 第 0 部分：配置（想改规则，只改这里）
# =============================================================================

SCORE_WEIGHTS = {          # 地点评分权重，四项加起来 = 1
    "base": 0.40,          # 基础评分：地点本身口碑
    "pref": 0.30,          # 偏好匹配：和你兴趣契不契合
    "loc": 0.20,           # 位置便利：离市中心近不近
    "weather": 0.10,       # 天气适宜：室内外和当天天气搭不搭
}
# 恶劣天气动态权重（雨/雪/高温）：放大天气项、压缩位置项，总和仍为 1
HARSH_WEATHER = ("雨", "雪", "高温")
HARSH_SCORE_WEIGHTS = {"base": 0.34, "pref": 0.26, "loc": 0.12, "weather": 0.28}
TIME_PREF_BONUS = 1.2      # 时间段偏好命中加分
ENERGY_PREF_BONUS = 1.0    # 体力强度命中加分
CATEGORY_TIME = {"公园": ("上午", "下午"), "海滨": ("上午", "下午"), "博物馆": ("上午", "下午"),
                 "海洋馆": ("上午", "下午"), "购物": ("下午",), "街区": ("下午",),
                 "乐园": ("上午", "下午"), "通用": ("上午", "下午")}
CATEGORY_ENERGY = {"乐园": "充实", "公园": "充实", "海滨": "适中", "博物馆": "轻松",
                   "海洋馆": "适中", "购物": "适中", "街区": "轻松", "通用": "适中"}
BUFFER_MINUTES = 10        # 每段路程后留的缓冲（分钟）
LUNCH_WINDOW = (11 * 60 + 30, 13 * 60 + 30)   # 午餐 11:30-13:30
DINNER_WINDOW = (17 * 60 + 30, 19 * 60)       # 晚餐 17:30-19:00
MEAL_MINUTES = 60          # 一顿饭占 60 分钟
EXACT_SOLVER_LIMIT = 12    # 地点 <= 12 用精确算法，更多用遗传算法
GA_POP_SIZE, GA_GENERATIONS, GA_MUTATION_RATE = 60, 200, 0.15
ADJUSTMENT_STRATEGIES = [  # 调整策略：从温柔到激进
    "compress_buffer", "shorten_stay", "drop_low_score", "full_replan",
]
TRAVEL_SPEED = {"驾车": 0.5, "公交": 0.28, "步行": 0.08}  # 公里/分钟
CITY_CENTER = (121.6147, 38.9140)             # 大连市中心（青泥洼桥）
DB_FILE = "出行助手.db"                         # 本地数据库文件名

# 预算模型参数
TRANSPORT_COST_PER_KM = {"驾车": 1.2, "公交": 0.35, "步行": 0.0}  # 元/公里
MEAL_COST_PER_MEAL = 50.0        # 每顿饭人均（元）
MEAL_LEVEL_COST = {"经济": 30.0, "标准": 50.0, "舒适": 80.0}  # 餐饮标准分级
DEFAULT_DAILY_BUDGET = 200.0     # 默认预算上限（Preferences.budget=0 时用）
BUDGET_STRATEGIES = ["cheaper_transport", "downgrade_meal", "drop_expensive", "full_replan"]
_MODE_LADDER = ["驾车", "公交", "步行"]   # 从贵到便宜
_MEAL_LADDER = ["舒适", "标准", "经济"]   # 餐饮从贵到便宜

# 高德地图开放平台（Web服务 Key）。环境变量 AMAP_KEY 可覆盖；留空则纯离线。
AMAP_KEY = __import__("os").environ.get("AMAP_KEY", "8ce75065f680b395c38f650ac600d8d6")
AMAP_URLS = {
    "geocode":  "https://restapi.amap.com/v3/geocode/geo",
    "driving":  "https://restapi.amap.com/v3/direction/driving",
    "walking":  "https://restapi.amap.com/v3/direction/walking",
    "transit":  "https://restapi.amap.com/v3/direction/transit/integrated",
    "weather":  "https://restapi.amap.com/v3/weather/weatherInfo",
    "poi":      "https://restapi.amap.com/v3/place/text",
}
AMAP_CITY, AMAP_ADCODE = "大连", "210200"
AMAP_TIMEOUT, AMAP_RETRY = 4, 1   # 单次请求超时秒数 / 失败重试次数


# =============================================================================
# 第 1 部分：数据模型
# =============================================================================

@dataclass
class POI:
    """一个地点。"""
    id: str
    name: str
    address: str = ""
    lng: float = 0.0
    lat: float = 0.0
    category: str = "通用"
    base_score: float = 5.0
    indoor: bool = False
    visit_minutes: int = 60
    price: float = 0.0
    best_period: str = ""      # 最佳时段（空则按类别推断）
    energy: str = ""           # 体力强度（空则按类别推断）

    def coords(self):
        return (self.lng, self.lat)


@dataclass
class Preferences:
    """用户偏好与本次约束。"""
    liked_categories: List[str] = field(default_factory=list)
    disliked_categories: List[str] = field(default_factory=list)
    must_ids: List[str] = field(default_factory=list)   # 必去景点 id（加分+防删保护）
    budget: float = 0.0
    travel_mode: str = "公交"
    weather: str = "晴"
    people: int = 1                    # 出行人数
    meal_level: str = "标准"           # 餐饮标准：经济/标准/舒适
    time_pref: str = "均衡"            # 时间段偏好：均衡/上午/下午
    energy: str = "适中"               # 体力强度偏好
    cap_ticket: float = 0.0            # 分项上限
    cap_transport: float = 0.0
    cap_meal: float = 0.0


@dataclass
class ScheduleItem:
    """时间轴上的一段安排。"""
    poi: POI
    arrive: datetime
    leave: datetime
    travel_minutes: int = 0
    score: float = 0.0
    note: str = ""

    @property
    def stay_minutes(self):
        return int((self.leave - self.arrive).total_seconds() // 60)


@dataclass
class Budget:
    """费用预算明细。"""
    tickets: List[tuple] = field(default_factory=list)     # (地点, 门票)
    transport: List[tuple] = field(default_factory=list)   # (路段, 交通费)
    meals: List[tuple] = field(default_factory=list)       # (餐次, 餐费)
    limit: float = 0.0
    people: int = 1
    cap_ticket: float = 0.0
    cap_transport: float = 0.0
    cap_meal: float = 0.0

    @property
    def ticket_total(self): return round(sum(v for _, v in self.tickets), 2)
    @property
    def transport_total(self): return round(sum(v for _, v in self.transport), 2)
    @property
    def meals_total(self): return round(sum(v for _, v in self.meals), 2)
    @property
    def total(self): return round(self.ticket_total + self.transport_total + self.meals_total, 2)
    @property
    def over(self): return self.limit > 0 and self.total > self.limit
    @property
    def cap_over(self):
        return ((self.cap_ticket > 0 and self.ticket_total > self.cap_ticket)
                or (self.cap_transport > 0 and self.transport_total > self.cap_transport)
                or (self.cap_meal > 0 and self.meals_total > self.cap_meal))
    @property
    def exceeded(self): return self.over or self.cap_over
    @property
    def remaining(self): return round(self.limit - self.total, 2) if self.limit > 0 else 0.0

    def summary(self) -> str:
        lines = ["--- 费用预算 ---"]
        for name, cost in self.tickets:
            lines.append(f"  门票  {name}: ¥{cost:.0f}")
        for seg, cost in self.transport:
            lines.append(f"  交通  {seg}: ¥{cost:.1f}")
        for meal, cost in self.meals:
            lines.append(f"  餐饮  {meal}: ¥{cost:.0f}")
        lines.append(f"  合计 ¥{self.total:.1f}（门票 ¥{self.ticket_total:.0f} + "
                     f"交通 ¥{self.transport_total:.1f} + 餐饮 ¥{self.meals_total:.0f}）")
        if self.limit > 0:
            flag = f"超出 ¥{abs(self.remaining):.1f}" if self.over else f"剩余 ¥{self.remaining:.1f}"
            lines.append(f"  预算上限 ¥{self.limit:.0f} · {flag}")
        return "\n".join(lines)


@dataclass
class TripPlan:
    """一份完整的一日行程。"""
    date: str
    start_time: datetime
    end_time: datetime
    items: List[ScheduleItem] = field(default_factory=list)
    prefs: Preferences = field(default_factory=Preferences)
    total_score: float = 0.0
    total_travel: int = 0
    buffer: int = BUFFER_MINUTES       # 当前缓冲（调整状态，随行程传递）
    stay_scale: float = 1.0            # 当前停留缩放（调整状态）
    budget: Budget = field(default_factory=Budget)   # 费用预算

    def summary(self) -> str:
        lines = [f"=== {self.date} 行程（{self.prefs.travel_mode}）==="]
        lines.append(f"时间：{fmt(self.start_time)} —— {fmt(self.end_time)}  "
                     f"总路程约 {self.total_travel} 分钟  总评分 {self.total_score:.1f}")
        for i, it in enumerate(self.items, 1):
            extra = f"（路上 {it.travel_minutes} 分钟）" if it.travel_minutes else "（起点）"
            note = f"  [{it.note}]" if it.note else ""
            lines.append(f"{i}. {fmt(it.arrive)}–{fmt(it.leave)}  {it.poi.name}"
                         f"  停留 {it.stay_minutes} 分钟{extra}  评分 {it.score:.1f}{note}")
        lines.append(self.budget.summary())
        return "\n".join(lines)

    def brief(self) -> str:
        """一句话简述（用于调整日志）。"""
        if not self.items:
            return "空行程"
        return " -> ".join(it.poi.name for it in self.items) + \
               f"（结束 {self.items[-1].leave.strftime('%H:%M')}）"


@dataclass
class AdjustmentLog:
    """一条调整日志：记下"为什么改了"。"""
    timestamp: datetime
    reason: str
    strategy: str
    before: str
    after: str
    success: bool = True

    def __str__(self):
        return (f"[{fmt(self.timestamp)}] {self.reason} -> {self.strategy}"
                f"（{'成功' if self.success else '失败'}）\n  后: {self.after}")


def fmt(dt: Optional[datetime]) -> str:
    return dt.strftime("%H:%M") if dt else "--:--"


def parse_time(s: str, date: str = "2000-01-01") -> datetime:
    return datetime.strptime(f"{date} {s}", "%Y-%m-%d %H:%M")


def add_minutes(dt: datetime, minutes: int) -> datetime:
    return dt + timedelta(minutes=minutes)


# =============================================================================
# 第 2 部分：离线地点数据 + 距离计算
# =============================================================================

SAMPLE_POIS: List[POI] = [
    POI("d01", "星海广场", "沙河口区星海湾", 121.5900, 38.9090, "公园", 9.0, False, 60, 0),
    POI("d02", "圣亚海洋世界", "沙河口区星海公园", 121.5833, 38.9060, "博物馆", 8.8, True, 150, 240),
    POI("d03", "老虎滩海洋公园", "中山区滨海中路9号", 121.6570, 38.8690, "海洋馆", 9.0, False, 210, 220),
    POI("d04", "棒棰岛景区", "中山区迎宾路", 121.6880, 38.8720, "海滨", 8.6, False, 120, 20),
    POI("d05", "滨海路", "中山区滨海路", 121.6400, 38.8700, "海滨", 8.8, False, 90, 0),
    POI("d06", "东港商务区·东方水城", "中山区东港", 121.6620, 38.9290, "购物", 8.2, False, 90, 0),
    POI("d07", "俄罗斯风情街", "西岗区团结街", 121.6270, 38.9250, "街区", 7.6, False, 60, 0),
    POI("d08", "大连森林动物园", "西岗区迎春路60号", 121.6130, 38.8720, "公园", 8.5, False, 180, 120),
    POI("d09", "大连自然博物馆", "沙河口区黑石礁", 121.5730, 38.8670, "博物馆", 8.4, True, 90, 0),
    POI("d10", "大连博物馆", "沙河口区星海广场东", 121.5960, 38.9140, "博物馆", 8.3, True, 90, 0),
    POI("d11", "中山广场", "中山区中山广场", 121.6330, 38.9180, "街区", 7.8, False, 45, 0),
    POI("d12", "劳动公园", "中山区解放路", 121.6240, 38.9080, "公园", 7.9, False, 60, 0),
    POI("d13", "发现王国主题公园", "金州区金石滩", 122.0300, 39.0600, "乐园", 8.7, False, 300, 260),
    POI("d14", "金石滩国家旅游度假区", "金州区金石滩", 122.0200, 39.0700, "海滨", 8.5, False, 180, 90),
    POI("d15", "青泥洼桥商圈", "中山区青泥洼桥", 121.6170, 38.9190, "购物", 7.5, False, 75, 0),
]


def haversine_km(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """用经纬度算两点球面距离（公里）。"""
    lng1, lat1 = map(math.radians, a)
    lng2, lat2 = map(math.radians, b)
    d_lng, d_lat = lng2 - lng1, lat2 - lat1
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def build_distance_matrix(pois: List[POI]) -> Dict[str, Dict[str, float]]:
    """构造 NxN 距离矩阵（公里）。"""
    return {
        p.id: {q.id: (0.0 if p.id == q.id else
                      round(haversine_km(p.coords(), q.coords()), 3)) for q in pois}
        for p in pois
    }


# =============================================================================
# 第 2.5 部分：高德地图 API（可选，联网自动启用，失败自动降级）
# =============================================================================

_amap_cache: Dict[str, int] = {}      # 路径耗时缓存：\"A,B,方式\" -> 分钟
_amap_weather_cache: Optional[dict] = None
_amap_weather_time = 0.0


def amap_get(url: str, params: Dict[str, str]) -> Optional[dict]:
    """带重试的 GET（标准库 urllib 实现），失败返回 None。"""
    if not AMAP_KEY:
        return None
    params = dict(params, key=AMAP_KEY)
    full = url + "?" + urllib.parse.urlencode(params)
    for attempt in range(AMAP_RETRY + 1):
        try:
            with urllib.request.urlopen(full, timeout=AMAP_TIMEOUT) as resp:
                import json
                data = json.loads(resp.read().decode("utf-8"))
            if str(data.get("status")) == "1":
                return data
        except Exception:
            pass
        if attempt < AMAP_RETRY:
            _time.sleep(1)
    return None


def amap_travel_minutes(a: POI, b: POI, mode: str = "公交") -> Optional[int]:
    """两点间真实路上耗时（分钟）。失败返回 None（调用方降级为距离/速度估算）。"""
    key = f"{a.lng:.5f},{a.lat:.5f}|{b.lng:.5f},{b.lat:.5f}|{mode}"
    if key in _amap_cache:
        return _amap_cache[key]
    url = {"驾车": AMAP_URLS["driving"], "步行": AMAP_URLS["walking"]}.get(
        mode, AMAP_URLS["transit"])
    params = {"origin": f"{a.lng:.6f},{a.lat:.6f}",
              "destination": f"{b.lng:.6f},{b.lat:.6f}"}
    if mode not in ("驾车", "步行"):
        params["city"] = AMAP_CITY          # 公交规划必须指定城市
    data = amap_get(url, params)
    minutes = None
    if data:
        try:
            route = data["route"]
            if mode in ("驾车", "步行"):
                seconds = int(route["paths"][0]["duration"])
            else:
                seconds = int(route["transits"][0]["duration"])
            minutes = max(1, round(seconds / 60))
        except (KeyError, IndexError, ValueError, TypeError):
            minutes = None
    if minutes is not None:
        _amap_cache[key] = minutes
    return minutes


def amap_fare(a: POI, b: POI, mode: str = "公交") -> Optional[float]:
    """两点间真实交通费（元）：公交=票价 cost，驾车=打车参考价 taxi_cost，步行=0。
    失败返回 None（调用方降级为 距离×费率 估算）。"""
    key = f"{a.lng:.5f},{a.lat:.5f}|{b.lng:.5f},{b.lat:.5f}|fare|{mode}"
    if key in _amap_cache:
        return _amap_cache[key]
    if mode == "步行":
        _amap_cache[key] = 0.0
        return 0.0
    url = {"驾车": AMAP_URLS["driving"]}.get(mode, AMAP_URLS["transit"])
    params = {"origin": f"{a.lng:.6f},{a.lat:.6f}",
              "destination": f"{b.lng:.6f},{b.lat:.6f}"}
    if mode != "驾车":
        params["city"] = AMAP_CITY          # 公交规划必须指定城市
    data = amap_get(url, params)
    fare = None
    if data:
        try:
            route = data["route"]
            if mode == "驾车":
                taxi = float(route.get("taxi_cost", 0) or 0)
                fare = taxi if taxi > 0 else None
            else:
                fare = float(route["transits"][0].get("cost", 0) or 0)
        except (KeyError, IndexError, ValueError, TypeError):
            fare = None
    if fare is not None:
        _amap_cache[key] = fare
    return fare


def amap_weather(max_age_seconds: int = 1800) -> Optional[dict]:
    """实时天气（30 分钟缓存）。返回如 {\"weather\": \"多云\", \"temperature\": \"3\"}。"""
    global _amap_weather_cache, _amap_weather_time
    if _amap_weather_cache and (_time.time() - _amap_weather_time) < max_age_seconds:
        return _amap_weather_cache
    data = amap_get(AMAP_URLS["weather"], {"city": AMAP_ADCODE, "extensions": "base"})
    if data and data.get("lives"):
        live = data["lives"][0]
        _amap_weather_cache = {"weather": live.get("weather", ""),
                               "temperature": live.get("temperature", "")}
        _amap_weather_time = _time.time()
        return _amap_weather_cache
    return None


def weather_category(amap_weather_text: str) -> str:
    """高德天气用词 -> 程序内的 晴/阴/雨/雪。"""
    if not amap_weather_text:
        return "晴"
    for words, category in [(("晴",), "晴"), (("多云", "阴"), "阴"),
                            (("雨", "雷", "阵雨"), "雨"), (("雪", "冰雹"), "雪")]:
        if any(w in amap_weather_text for w in words):
            return category
    return "阴"


# =============================================================================
# 第 3 部分：评分
# =============================================================================

WEATHER_FIT = {
    "晴": {"indoor": 6.0, "outdoor": 9.0},
    "阴": {"indoor": 8.0, "outdoor": 7.0},
    "雨": {"indoor": 9.5, "outdoor": 2.0},
    "雪": {"indoor": 9.0, "outdoor": 3.0},
    "高温": {"indoor": 9.5, "outdoor": 3.5},
}


def score_poi(poi: POI, prefs: Preferences) -> float:
    """综合评分：基础/偏好/位置/天气加权；恶劣天气动态换权重；含时段与体力偏好。"""
    pref = 5.0
    if poi.category in prefs.liked_categories:
        pref += 4.0
    if poi.category in prefs.disliked_categories:
        pref -= 5.0
    if prefs.budget > 0 and poi.price > prefs.budget:
        pref -= 3.0
    best_period = (poi.best_period,) if poi.best_period else CATEGORY_TIME.get(poi.category, CATEGORY_TIME["通用"])
    energy = poi.energy or CATEGORY_ENERGY.get(poi.category, "适中")
    tp = getattr(prefs, "time_pref", "均衡")
    if tp and tp != "均衡" and tp in best_period:
        pref += TIME_PREF_BONUS
    en = getattr(prefs, "energy", "适中")
    if en and en != "均衡" and en == energy:
        pref += ENERGY_PREF_BONUS
    pref = max(0.0, min(10.0, pref))

    dist = haversine_km(poi.coords(), CITY_CENTER)
    loc = max(0.0, 10.0 * (1.0 - min(dist, 20.0) / 20.0))

    tbl = WEATHER_FIT.get(prefs.weather, {"indoor": 7.0, "outdoor": 7.0})
    weather = tbl["indoor"] if poi.indoor else tbl["outdoor"]

    W = HARSH_SCORE_WEIGHTS if prefs.weather in HARSH_WEATHER else SCORE_WEIGHTS
    total = (poi.base_score * W["base"] + pref * W["pref"]
             + loc * W["loc"] + weather * W["weather"])
    # 必去景点：用户点名要去，直接加固定分，且调整/预算削点时受保护
    if poi.id in (getattr(prefs, "must_ids", []) or []):
        total += 3.0
    return round(total, 2)


def rank_pois(pois: List[POI], prefs: Preferences) -> List[Tuple[POI, float]]:
    return sorted(((p, score_poi(p, prefs)) for p in pois), key=lambda x: -x[1])


# =============================================================================
# 第 4 部分：排序（决定先去哪、后去哪）
# =============================================================================

def path_length(order: List[str], dist: Dict) -> float:
    return sum(dist[a][b] for a, b in zip(order, order[1:]))


def nearest_neighbor(ids: List[str], dist: Dict, start: str) -> List[str]:
    """最近邻贪心：每次去离当前最近的没去过的地方。"""
    remaining, order, cur = set(ids) - {start}, [start], start
    while remaining:
        nxt = min(remaining, key=lambda x: dist[cur].get(x, math.inf))
        order.append(nxt)
        remaining.remove(nxt)
        cur = nxt
    return order


def exact_dp(ids: List[str], dist: Dict, start: str) -> List[str]:
    """状态压缩 DP（Held-Karp）：≤12 个点时求精确最优顺序。"""
    others = [x for x in ids if x != start]
    n = len(others)
    if n == 0:
        return [start]
    INF = math.inf
    dp = [[INF] * n for _ in range(1 << n)]
    parent = [[-1] * n for _ in range(1 << n)]
    for j, pid in enumerate(others):
        dp[1 << j][j] = dist[start].get(pid, INF)
    for mask in range(1 << n):
        for j in range(n):
            if not (mask >> j) & 1 or dp[mask][j] == INF:
                continue
            for k in range(n):
                if (mask >> k) & 1:
                    continue
                nm = mask | (1 << k)
                cost = dp[mask][j] + dist[others[j]].get(others[k], INF)
                if cost < dp[nm][k]:
                    dp[nm][k] = cost
                    parent[nm][k] = j
    full = (1 << n) - 1
    last = min(range(n), key=lambda j: dp[full][j])
    rev, mask, j = [], full, last
    while j != -1:
        rev.append(others[j])
        prev = parent[mask][j]
        mask ^= (1 << j)
        j = prev
    rev.reverse()
    return [start] + rev


def genetic(ids: List[str], dist: Dict, start: str) -> List[str]:
    """遗传算法：地点较多时求近似最优顺序。"""
    others = [x for x in ids if x != start]
    n = len(others)
    if n <= 1:
        return [start] + others

    def fitness(ind):
        return 1.0 / (path_length([start] + ind, dist) + 1e-9)

    def individual():
        g = others[:]
        random.shuffle(g)
        return g

    pop = [individual() for _ in range(GA_POP_SIZE)]
    for _ in range(GA_GENERATIONS):
        fits = [fitness(ind) for ind in pop]
        total = sum(fits)
        if total <= 0:
            break
        probs = [f / total for f in fits]

        def select():
            r, acc = random.random(), 0.0
            for ind, p in zip(pop, probs):
                acc += p
                if r <= acc:
                    return ind[:]
            return pop[-1][:]

        new_pop = [pop[max(range(GA_POP_SIZE), key=lambda i: fits[i])][:]]  # 精英保留
        while len(new_pop) < GA_POP_SIZE:
            p1, p2 = select(), select()
            if n > 3:
                a, b = sorted(random.sample(range(n), 2))
                seg = p1[a:b]
                child = [None] * n
                child[a:b] = seg
                fill = [g for g in p2 if g not in seg]
                k = 0
                for i in range(n):
                    if child[i] is None:
                        child[i] = fill[k]
                        k += 1
                if random.random() < GA_MUTATION_RATE:
                    i, j = random.sample(range(n), 2)
                    child[i], child[j] = child[j], child[i]
            else:
                child = p1[:]
            new_pop.append(child)
        pop = new_pop
    return [start] + max(pop, key=fitness)


def optimize_order(ids: List[str], dist: Dict, start: str) -> Tuple[List[str], str]:
    """统一入口：按规模自动选算法。"""
    if not ids:
        return [], "无"
    if start not in ids:
        start = ids[0]
    if len(ids) <= EXACT_SOLVER_LIMIT:
        return exact_dp(ids, dist, start), "状态压缩DP(精确解)"
    try:
        return genetic(ids, dist, start), "遗传算法(近似解)"
    except Exception:
        return nearest_neighbor(ids, dist, start), "最近邻贪心(兜底)"


# =============================================================================
# 第 5 部分：规划（生成时间表）
# =============================================================================

def km_to_minutes(km: float, mode: str) -> int:
    return max(0, int(math.ceil(km / TRAVEL_SPEED.get(mode, TRAVEL_SPEED["公交"]))))


# 全局真实耗时函数：有高德 Key 时由 Assistant 启动时设置为 amap_travel_minutes，
# 所有 make_plan / 重排调用都会自动使用；请求失败时按段降级为距离/速度估算。
TRAVEL_FN = None
# 全局真实票价函数：(起点, 终点, 出行方式) -> 元|None，预算交通费优先用实价。
FARE_FN = None


def _leg_minutes(a: POI, b: POI, mode: str, dist: Dict, travel_fn) -> int:
    """一段路耗时：优先真实 API，失败降级为距离/速度估算。"""
    if travel_fn is not None:
        try:
            m = travel_fn(a, b, mode)
            if m and m > 0:
                return int(m)
        except Exception:
            pass
    return km_to_minutes(dist[a.id][b.id], mode)


def make_plan(date: str, start_time: datetime, end_time: datetime,
              pois: List[POI], prefs: Preferences, dist: Dict,
              start_id: Optional[str] = None,
              buffer: int = BUFFER_MINUTES, stay_scale: float = 1.0,
              travel_fn=None) -> Tuple[TripPlan, str]:
    """核心：把一组地点排成带时间轴的行程。"""
    scored = {p.id: s for p, s in rank_pois(pois, prefs)}
    ids = [p.id for p in pois]
    start = start_id or max(ids, key=lambda pid: scored[pid])
    order, algo = optimize_order(ids, dist, start)
    poi_map = {p.id: p for p in pois}
    travel_fn = travel_fn or TRAVEL_FN

    items, clock, total_travel, total_score = [], start_time, 0, 0.0
    lunch_done = dinner_done = False

    for i, pid in enumerate(order):
        poi = poi_map[pid]
        travel = 0
        if i > 0:
            travel = _leg_minutes(poi_map[order[i - 1]], poi,
                                  prefs.travel_mode, dist, travel_fn)
            travel += buffer
        arrive = add_minutes(clock, travel)
        clock = arrive

        note = ""
        mins = arrive.hour * 60 + arrive.minute
        if not lunch_done and LUNCH_WINDOW[0] <= mins < LUNCH_WINDOW[1]:
            clock = add_minutes(clock, MEAL_MINUTES)
            lunch_done, note = True, "含午餐"
        elif not dinner_done and DINNER_WINDOW[0] <= mins < DINNER_WINDOW[1]:
            clock = add_minutes(clock, MEAL_MINUTES)
            dinner_done, note = True, "含晚餐"

        stay = max(15, int((poi.visit_minutes or 60) * stay_scale))
        leave = add_minutes(clock, stay)
        clock = leave

        items.append(ScheduleItem(poi, arrive, leave, travel, scored[pid], note))
        total_travel += travel
        total_score += scored[pid]

    plan = TripPlan(date, start_time, end_time, items, prefs,
                    round(total_score, 2), total_travel, buffer, stay_scale)
    return plan, algo


def is_over_time(plan: TripPlan) -> bool:
    return bool(plan.items) and plan.items[-1].leave > plan.end_time


# =============================================================================
# 第 6 部分：调整（计划赶不上变化时）
# =============================================================================

def adjust_over_time(plan: TripPlan, dist: Dict,
                     reason: str = "行程超时") -> Tuple[TripPlan, List[AdjustmentLog]]:
    """逐级放宽直到塞得下：压缩缓冲→缩短停留→删低分→全量重排→强制删点兜底。"""
    logs: List[AdjustmentLog] = []
    buffer = plan.buffer
    stay_scale = plan.stay_scale
    active = [it.poi for it in plan.items]   # 以当前行程里的地点为准

    def replan(active_pois):
        return make_plan(plan.date, plan.start_time, plan.end_time, active_pois,
                         plan.prefs, dist, buffer=buffer, stay_scale=stay_scale)[0]

    current = plan
    for strategy in ADJUSTMENT_STRATEGIES:
        if not is_over_time(current):
            break
        before = current.brief()
        if strategy == "compress_buffer":
            buffer = max(0, buffer - 5)
        elif strategy == "shorten_stay":
            stay_scale = max(0.4, stay_scale - 0.15)
        elif strategy == "drop_low_score":
            if len(active) <= 1:
                continue
            # 必去景点受保护：先从非必去里挑最低分，全是必去时才动必去
            must = set(getattr(current.prefs, "must_ids", []) or [])
            pool = [p for p in active if p.id not in must] or list(active)
            victim = min(pool, key=lambda p: next(
                (it.score for it in current.items if it.poi.id == p.id), 0))
            active = [p for p in active if p.id != victim.id]
        elif strategy == "full_replan":
            # 必去优先保留，剩下的名额按分数从高到低补足
            must = set(getattr(current.prefs, "must_ids", []) or [])
            ranked = sorted(active, key=lambda p: -next(
                (it.score for it in current.items if it.poi.id == p.id), 0))
            keep = max(2, int(len(active) * 0.6))
            head = [p for p in ranked if p.id in must]
            body = [p for p in ranked if p.id not in must][:max(0, keep - len(head))]
            active = (head + body) or ranked[:1]
        if not active:
            break
        current = replan(active)
        ok = not is_over_time(current)
        logs.append(AdjustmentLog(datetime.now(), reason, strategy, before, current.brief(), ok))

    # 兜底：还超时就一直删最低分的点（必去受保护）
    while is_over_time(current) and len(active) > 1:
        before = current.brief()
        must = set(getattr(current.prefs, "must_ids", []) or [])
        pool = [p for p in active if p.id not in must] or list(active)
        victim = min(pool, key=lambda p: next(
            (it.score for it in current.items if it.poi.id == p.id), 0))
        active = [p for p in active if p.id != victim.id]
        current = replan(active)
        logs.append(AdjustmentLog(datetime.now(), reason, "force_drop_low_score",
                                  before, current.brief(), not is_over_time(current)))
    return current, logs


# ------------------------- 预算模型 -------------------------
def estimate_budget(plan: TripPlan, dist: Dict, limit: float = None) -> Budget:
    """估算费用明细：门票+交通+餐饮。人数按人计（驾车按车）、餐饮分级、分项上限。"""
    if limit is None:
        limit = plan.prefs.budget or DEFAULT_DAILY_BUDGET
    prefs = plan.prefs
    people = max(1, getattr(prefs, "people", 1) or 1)
    unit_meal = MEAL_LEVEL_COST.get(getattr(prefs, "meal_level", "标准"), MEAL_COST_PER_MEAL)
    b = Budget(limit=limit, people=people,
               cap_ticket=getattr(prefs, "cap_ticket", 0.0),
               cap_transport=getattr(prefs, "cap_transport", 0.0),
               cap_meal=getattr(prefs, "cap_meal", 0.0))
    for it in plan.items:
        b.tickets.append((it.poi.name, float(it.poi.price) * people))
    rate = TRANSPORT_COST_PER_KM.get(plan.prefs.travel_mode, TRANSPORT_COST_PER_KM["公交"])
    factor = 1 if plan.prefs.travel_mode == "驾车" else people
    order = [it.poi for it in plan.items]
    for i in range(1, len(order)):
        prev, cur = order[i - 1], order[i]
        km = dist[prev.id].get(cur.id, 0.0)
        per_person, tag = None, "（估算）"
        if FARE_FN is not None:
            try:
                fare = FARE_FN(prev, cur, plan.prefs.travel_mode)
            except Exception:
                fare = None
            if fare is not None:
                per_person, tag = float(fare), "（实价）"
        if per_person is None:
            per_person = km * rate
        cost = round(per_person * factor, 1)
        if cost > 0:
            suffix = f" ×{people}人" if people > 1 and factor > 1 else ""
            b.transport.append((f"{prev.name}→{cur.name} {km:.1f}km{suffix}{tag}", cost))
    for it in plan.items:
        if it.note in ("含午餐", "含晚餐"):
            b.meals.append((f"{it.note} ×{people}人" if people > 1 else it.note, unit_meal * people))
    return b


def enforce_budget(plan: TripPlan, dist: Dict,
                   reason: str = "超出预算") -> Tuple[TripPlan, List[AdjustmentLog]]:
    """超预算时分级削减：换便宜交通 → 餐饮降级 → 删贵的点 → 全量重排。"""
    logs: List[AdjustmentLog] = []
    current = plan
    current.budget = estimate_budget(current, dist)
    if not current.budget.exceeded:
        return current, logs
    active = [it.poi for it in current.items]
    mode = current.prefs.travel_mode
    people = max(1, getattr(current.prefs, "people", 1) or 1)

    def replan(active_pois):
        p, _ = make_plan(current.date, current.start_time, current.end_time,
                         active_pois, current.prefs, dist,
                         current.items[0].poi.id if current.items else None,
                         current.buffer, current.stay_scale)
        return p

    for strategy in BUDGET_STRATEGIES:
        if not current.budget.exceeded:
            break
        before = (f"{current.budget.total:.1f}元 / {len(active)}处 / {mode}"
                  f" / {getattr(current.prefs, 'meal_level', '标准')}")
        if strategy == "cheaper_transport":
            idx = _MODE_LADDER.index(mode) if mode in _MODE_LADDER else 1
            if idx < len(_MODE_LADDER) - 1:
                mode = _MODE_LADDER[idx + 1]
                current.prefs.travel_mode = mode
            else:
                continue
        elif strategy == "downgrade_meal":
            level = getattr(current.prefs, "meal_level", "标准")
            idx = _MEAL_LADDER.index(level) if level in _MEAL_LADDER else 1
            if idx < len(_MEAL_LADDER) - 1:
                current.prefs.meal_level = _MEAL_LADDER[idx + 1]
            else:
                continue
        elif strategy == "drop_expensive":
            if len(active) <= 1:
                continue
            # 删"门票贵且评分低"的一个；必去景点受保护，只剩必去可选时才动它
            must = set(getattr(current.prefs, "must_ids", []) or [])
            pool = [p for p in active if p.id not in must] or list(active)
            def cost(p):
                s = next((it.score for it in current.items if it.poi.id == p.id), 0)
                return float(p.price) * people - s * 5
            victim = max(pool, key=cost)
            active = [p for p in active if p.id != victim.id]
        elif strategy == "full_replan":
            # 只保留买得起的高分地点：必去优先，再按累加门票不超预算筛选
            must = set(getattr(current.prefs, "must_ids", []) or [])
            ranked = sorted(active, key=lambda p: -next(
                (it.score for it in current.items if it.poi.id == p.id), 0))
            ordered = ([p for p in ranked if p.id in must]
                       + [p for p in ranked if p.id not in must])
            unit_meal = MEAL_LEVEL_COST.get(getattr(current.prefs, "meal_level", "标准"), MEAL_COST_PER_MEAL)
            allowance = unit_meal * 2 * people
            kept, spent = [], 0.0
            for p in ordered:
                if spent + p.price * people + allowance <= current.budget.limit:
                    kept.append(p); spent += p.price * people
            active = kept or ordered[:1]
        if not active:
            break
        current = replan(active)
        current.budget = estimate_budget(current, dist)
        success = not current.budget.exceeded
        logs.append(AdjustmentLog(datetime.now(), reason, strategy, before,
                                  f"{current.budget.total:.1f}元 / {len(active)}处 / {mode}"
                                  f" / {getattr(current.prefs, 'meal_level', '标准')}", success))
    return current, logs


def add_poi(plan: TripPlan, new_poi: POI, all_pois: List[POI], dist: Dict) -> Tuple[TripPlan, List[AdjustmentLog], bool]:
    """临时加地点。返回 (新行程, 日志, 是否真的排进去了)。"""
    active = [it.poi for it in plan.items]
    combined = [p for p in active if p.id != new_poi.id] + [new_poi]
    start_id = plan.items[0].poi.id if plan.items else None
    new_plan, _ = make_plan(plan.date, plan.start_time, plan.end_time, combined,
                            plan.prefs, dist, start_id, plan.buffer, plan.stay_scale)
    logs = [AdjustmentLog(datetime.now(), f"新增 {new_poi.name}", "add_poi",
                          plan.brief(), new_plan.brief(), True)]
    if is_over_time(new_plan):
        new_plan, more = adjust_over_time(new_plan, dist, f"新增 {new_poi.name}")
        logs += more
    kept = any(it.poi.id == new_poi.id for it in new_plan.items)
    return new_plan, logs, kept


def remove_poi(plan: TripPlan, poi_id: str, dist: Dict) -> Tuple[TripPlan, List[AdjustmentLog]]:
    """临时删地点。"""
    active = [it.poi for it in plan.items if it.poi.id != poi_id]
    start_id = plan.items[0].poi.id if plan.items and plan.items[0].poi.id != poi_id else None
    new_plan, _ = make_plan(plan.date, plan.start_time, plan.end_time, active,
                            plan.prefs, dist, start_id, plan.buffer, plan.stay_scale)
    logs = [AdjustmentLog(datetime.now(), "删除地点", "remove_poi", plan.brief(), new_plan.brief(), True)]
    if is_over_time(new_plan):
        new_plan, more = adjust_over_time(new_plan, dist, "删除地点后仍超时")
        logs += more
    return new_plan, logs


# =============================================================================
# 第 7 部分：对话（听懂普通话）
# =============================================================================

@dataclass
class Intent:
    action: str
    payload: dict
    raw: str


class DialogParser:
    DELAY_RE = re.compile(r"(?:往后挪|推迟|延后|晚一点|延迟)\s*(\d+)?\s*(小时|分钟)?")
    REMOVE_RE = re.compile(r"(?:删除|去掉|移除|不去|取消)\s*(.+)")
    ADD_RE = re.compile(r"(?:加上|添加|增加|再加|想去|顺便去)\s*(.+)")
    TIME_RE = re.compile(r"时间.{0,4}(?:少|紧|不够)|只(?:有|到)")
    HOUR_RE = re.compile(r"((?:上午|下午|晚上|中午)?)\s*(\d{1,2})\s*[点:：]")
    WEATHER_RE = re.compile(r"(下雨|下雨了|要下雨|暴雨|下雪|高温|太热|阴天|变天)")
    BUDGET_RE = re.compile(r"(?:预算|花费|控制).{0,6}?(\d+(?:\.\d+)?)\s*(?:元|块|rmb)?", re.I)
    BUDGET_QUERY_RE = re.compile(r"(预算|花费|费用|多少钱|明细)")

    def parse(self, text: str) -> Intent:
        text = (text or "").strip()
        m = self.WEATHER_RE.search(text)
        if m:
            wmap = {"下雨": "雨", "下雨了": "雨", "要下雨": "雨", "暴雨": "雨",
                    "下雪": "雪", "高温": "高温", "太热": "高温", "阴天": "阴", "变天": "阴"}
            return Intent("weather", {"weather": wmap.get(m.group(1), "阴")}, text)
        m = self.BUDGET_RE.search(text)
        if m:
            return Intent("budget", {"limit": float(m.group(1))}, text)
        if self.BUDGET_QUERY_RE.search(text) and not re.search(r"(加|删|改|调).{0,3}(预算|费用)", text):
            return Intent("budget_query", {}, text)
        m = self.DELAY_RE.search(text)
        if m:
            num, unit = int(m.group(1) or 1), m.group(2) or "小时"
            return Intent("delay", {"minutes": num * (60 if unit == "小时" else 1)}, text)
        m = self.REMOVE_RE.search(text)
        if m:
            return Intent("remove", {"keyword": self._clean(m.group(1))}, text)
        m = self.ADD_RE.search(text)
        if m:
            return Intent("add", {"keyword": self._clean(m.group(1))}, text)
        if self.TIME_RE.search(text):
            hour = None
            hm = self.HOUR_RE.search(text)
            if hm:
                period, num = hm.group(1), hm.group(2)
                hour = int(num)
                if period in ("下午", "晚上") and hour < 12:
                    hour += 12
                elif period == "中午" and hour < 11:
                    hour += 12
            return Intent("shorten_time", {"until_hour": hour}, text)
        if re.search(r"(导出|保存|分享|发给我|清单)", text):
            return Intent("export", {}, text)
        if re.search(r"(重新|重排|再排|规划|安排)", text):
            return Intent("plan", {}, text)
        return Intent("unknown", {}, text)

    @staticmethod
    def _clean(s: str) -> str:
        s = re.sub(r"[，。！？、,.\s]|吧|呢|啊|一下|一个", "", s)
        return s.strip("的了")


# =============================================================================
# 第 8 部分：存储（SQLite 本地数据库）
# =============================================================================

class Store:
    """极简数据访问层：保存行程和历史。"""
    def __init__(self, path: str = DB_FILE):
        self.path = path
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT, summary TEXT, score REAL,
                created_at TEXT DEFAULT (datetime('now','localtime')))""")
            c.execute("""CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, trip_id INTEGER, detail TEXT)""")

    def _conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    def save(self, plan: TripPlan, logs: List[AdjustmentLog]) -> int:
        with self._conn() as c:
            cur = c.execute("INSERT INTO trips (date,summary,score) VALUES (?,?,?)",
                            (plan.date, plan.summary(), plan.total_score))
            tid = cur.lastrowid
            for log in logs:
                c.execute("INSERT INTO logs (trip_id,detail) VALUES (?,?)", (tid, str(log)))
            return tid

    def history(self, limit: int = 5):
        with self._conn() as c:
            return c.execute("SELECT * FROM trips ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


# =============================================================================
# 第 9 部分：导出
# =============================================================================

def export_markdown(plan: TripPlan, logs: List[AdjustmentLog]) -> str:
    lines = [f"# {plan.date} 一日行程", "",
             f"- 出行方式：{plan.prefs.travel_mode}",
             f"- 时间：{fmt(plan.start_time)} — {fmt(plan.end_time)}",
             f"- 总路程：约 {plan.total_travel} 分钟",
             f"- 总评分：{plan.total_score:.1f}", "",
             "## 费用预算", "",
             f"- 门票 ¥{plan.budget.ticket_total:.0f} + 交通 ¥{plan.budget.transport_total:.1f} "
             f"+ 餐饮 ¥{plan.budget.meals_total:.0f}",
             f"- **合计 ¥{plan.budget.total:.1f}**" +
             (f"（预算 ¥{plan.budget.limit:.0f}，" +
              (f"超 ¥{abs(plan.budget.remaining):.1f}）" if plan.budget.over else f"剩余 ¥{plan.budget.remaining:.1f}）")
              if plan.budget.limit > 0 else ""),
             "", "## 行程安排", "",
             "| 时间 | 地点 | 停留 | 路程 | 评分 | 备注 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for it in plan.items:
        lines.append(f"| {fmt(it.arrive)}–{fmt(it.leave)} | {it.poi.name} | "
                     f"{it.stay_minutes} 分钟 | {it.travel_minutes} 分钟 | "
                     f"{it.score:.1f} | {it.note} |")
    if logs:
        lines += ["", "## 调整记录", ""]
        for log in logs:
            lines.append(f"- {log}")
    return "\n".join(lines)


def save_markdown(plan: TripPlan, logs: List[AdjustmentLog], path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(export_markdown(plan, logs))
    return path


# =============================================================================
# 第 10 部分：主程序（交互菜单 & 演示）
# =============================================================================

class Assistant:
    """把各部分串起来的总控。"""
    def __init__(self):
        self.pois = [POI(**p.__dict__) for p in SAMPLE_POIS]
        self.store = Store()
        self.parser = DialogParser()
        self.plan: Optional[TripPlan] = None
        self.logs: List[AdjustmentLog] = []
        self.algo = ""
        # 有高德 Key 时启用真实路径耗时与真实票价（失败自动降级，无 Key 则保持离线估算）
        global TRAVEL_FN, FARE_FN
        if AMAP_KEY and TRAVEL_FN is None:
            TRAVEL_FN = amap_travel_minutes
        if AMAP_KEY and FARE_FN is None:
            FARE_FN = amap_fare

    def find_poi(self, keyword: str) -> Optional[POI]:
        kw = keyword.strip()
        for p in self.pois:
            if kw and (kw == p.id or kw in p.name or p.name in kw):
                return p
        return None

    def new_plan(self, date, start, end, ids, mode="公交", weather="晴", liked=None):
        selected = [p for p in self.pois if p.id in ids]
        if not selected:
            raise ValueError("请至少选一个地点")
        prefs = Preferences(travel_mode=mode, weather=weather, liked_categories=liked or [])
        s, e = parse_time(start, date), parse_time(end, date)
        if e <= s:
            e += timedelta(days=1)
        dist = build_distance_matrix(selected)
        self.plan, self.algo = make_plan(date, s, e, selected, prefs, dist)
        self.logs = []
        if is_over_time(self.plan):
            self.plan, tlogs = adjust_over_time(self.plan, dist, "初始规划超时")
            self.logs += tlogs
        self._finalize_budget(dist, "初始规划超预算")
        return self.plan

    def _finalize_budget(self, dist, reason="超预算"):
        """挂预算明细并按需削减，日志并入 self.logs。"""
        self.plan, blog = enforce_budget(self.plan, dist, reason)
        self.logs += blog

    def chat(self, text: str) -> str:
        if self.plan is None:
            return "请先生成一份行程，再跟我对话哦。"
        intent = self.parser.parse(text)
        active = [it.poi for it in self.plan.items] or self.pois
        dist = build_distance_matrix(self.pois)

        if intent.action == "delay":
            m = intent.payload["minutes"]
            self.plan.start_time += timedelta(minutes=m)
            self.plan.end_time += timedelta(minutes=m)
            self.plan, _ = make_plan(self.plan.date, self.plan.start_time, self.plan.end_time,
                                     active, self.plan.prefs, dist,
                                     buffer=self.plan.buffer, stay_scale=self.plan.stay_scale)
            if is_over_time(self.plan):
                self.plan, more = adjust_over_time(self.plan, dist, "后移后超时")
                self.logs += more
            self._finalize_budget(dist, "后移后核对预算")
            self.logs.append(AdjustmentLog(datetime.now(), f"后移 {m} 分钟", "delay", "", self.plan.brief()))
            return f"已把行程往后挪 {m} 分钟并重排：\n{self.plan.summary()}"

        if intent.action == "weather":
            w = intent.payload["weather"]
            self.plan.prefs.weather = w
            self.plan, _ = make_plan(self.plan.date, self.plan.start_time, self.plan.end_time,
                                     active, self.plan.prefs, dist,
                                     buffer=self.plan.buffer, stay_scale=self.plan.stay_scale)
            if is_over_time(self.plan):
                self.plan, more = adjust_over_time(self.plan, dist, "天气变化后超时")
                self.logs += more
            self._finalize_budget(dist, "天气变化后核对预算")
            self.logs.append(AdjustmentLog(datetime.now(), f"天气变为{w}", "weather", "", self.plan.brief()))
            return f"已按{w}天重新评估并排好：\n{self.plan.summary()}"

        if intent.action == "add":
            poi = self.find_poi(intent.payload["keyword"])
            if not poi:
                return f"没找到“{intent.payload['keyword']}”，换个名字或输入地点编号试试。"
            if any(it.poi.id == poi.id for it in self.plan.items):
                return f"“{poi.name}”已经在行程里啦。"
            self.plan, logs, kept = add_poi(self.plan, poi, self.pois, dist)
            self.logs += logs
            self._finalize_budget(dist, "新增后超预算")
            head = (f"已加入“{poi.name}”并重排：" if kept else
                    f"“{poi.name}”不太划算，为保证当天走得完，最终没排进去。当前行程：")
            return head + "\n" + self.plan.summary()

        if intent.action == "remove":
            poi = self.find_poi(intent.payload["keyword"])
            if not poi:
                return f"没找到“{intent.payload['keyword']}”。"
            self.plan, logs = remove_poi(self.plan, poi.id, dist)
            self.logs += logs
            self._finalize_budget(dist, "删除后核对预算")
            return f"已移除“{poi.name}”：\n{self.plan.summary()}"

        if intent.action == "shorten_time":
            hour = intent.payload.get("until_hour")
            if hour is not None:
                e = self.plan.start_time.replace(hour=hour, minute=0, second=0, microsecond=0)
                if e <= self.plan.start_time:
                    e += timedelta(days=1)
                self.plan.end_time = e
            else:
                self.plan.end_time -= timedelta(hours=2)
            self.plan, _ = make_plan(self.plan.date, self.plan.start_time, self.plan.end_time,
                                     active, self.plan.prefs, dist,
                                     buffer=self.plan.buffer, stay_scale=self.plan.stay_scale)
            if is_over_time(self.plan):
                self.plan, more = adjust_over_time(self.plan, dist, "可用时间变少")
                self.logs += more
            self._finalize_budget(dist, "时间变化后核对预算")
            return f"时间变少后已压缩行程：\n{self.plan.summary()}"

        if intent.action == "plan":
            self.plan, _ = make_plan(self.plan.date, self.plan.start_time, self.plan.end_time,
                                     active, self.plan.prefs, dist,
                                     buffer=self.plan.buffer, stay_scale=self.plan.stay_scale)
            self._finalize_budget(dist, "重排后核对预算")
            return f"已重新规划：\n{self.plan.summary()}"

        if intent.action == "budget":
            limit = float(intent.payload["limit"])
            self.plan.prefs.budget = limit
            self.plan, _ = make_plan(self.plan.date, self.plan.start_time, self.plan.end_time,
                                     active, self.plan.prefs, dist,
                                     buffer=self.plan.buffer, stay_scale=self.plan.stay_scale)
            self._finalize_budget(dist, "调整预算上限")
            return f"预算上限已设为 ¥{limit:.0f}，按新预算安排：\n{self.plan.summary()}"

        if intent.action == "budget_query":
            self.plan.budget = estimate_budget(self.plan, dist)
            return self.plan.budget.summary()

        if intent.action == "export":
            return "导出请在主菜单选“导出行程单”。"

        return ("没太听懂，可以试着说：把行程往后挪一小时 / 下雨了 / 加上南锣鼓巷 / "
                "去掉故宫 / 时间不够了只到下午4点。")


def run_demo():
    """一键演示：不用手动输入，跑通完整流程。"""
    a = Assistant()
    print("\n" + "=" * 64)
    print(" AI 出行助手 · 一键演示")
    print("=" * 64)

    # 接入高德API：联网时自动取大连实时天气作为当天天气；失败自动用晴天兜底
    live = amap_weather()
    if live:
        w = weather_category(live["weather"])
        print(f"\n高德API已连接 · 大连实时 {live['weather']} "
              f"{live['temperature']}°C，按「{w}」天规划")
    else:
        w = "晴"
        print("\n高德API未连接，使用离线估算模式")

    print("\n【1】生成初始行程（大连：星海广场、东港、大连博物馆、森林动物园）")
    a.new_plan("2026-11-21", "09:00", "18:00",
               ["d01", "d06", "d10", "d08"],
               mode="公交", weather=w, liked=["博物馆"])
    print(a.plan.summary())
    print(f"（排序算法：{a.algo}）")

    for sentence in ["预算明细", "把预算改成100元", "帮我把行程往后挪一小时",
                     "突然下雨了", "加上老虎滩海洋公园", "时间不够了只到下午4点"]:
        print("\n" + "-" * 64)
        print("你说：" + sentence)
        print("-" * 64)
        print(a.chat(sentence))

    print("\n" + "=" * 64)
    print("【调整记录】")
    print("=" * 64)
    for log in a.logs:
        print(log)

    tid = a.store.save(a.plan, a.logs)
    path = save_markdown(a.plan, a.logs, "行程单_演示.md")
    print(f"\n已保存到数据库 #{tid}，已导出 {path}")


def run_menu():
    """交互式菜单。"""
    a = Assistant()
    while True:
        print("\n" + "=" * 64)
        print(" AI 出行规划与行程调整助手 · 单文件整合版")
        print("=" * 64)
        print(" 1. 生成行程      2. 对话调整      3. 查看调整记录")
        print(" 4. 导出行程单    5. 查看历史      6. 退出")
        choice = input("请选择 [1-6]：").strip()

        if choice == "1":
            print("\n可选地点：")
            for i, p in enumerate(a.pois, 1):
                print(f"  {i:>2}. {p.name}（{p.category}，评分{p.base_score}）")
            raw = input("\n选择地点编号（逗号分隔，回车=全选）：").strip()
            if raw:
                try:
                    ids = [a.pois[int(x) - 1].id for x in re.split(r"[,，\s]+", raw) if x]
                except (ValueError, IndexError):
                    print("输入有误，请输编号。")
                    continue
            else:
                ids = [p.id for p in a.pois]
            date = input("日期（如 2026-11-21，回车=今天）：").strip() or datetime.now().strftime("%Y-%m-%d")
            start = input("出发时间（如 09:00，回车=09:00）：").strip() or "09:00"
            end = input("结束时间（如 18:00，回车=18:00）：").strip() or "18:00"
            mode = input("出行方式（步行/公交/驾车，回车=公交）：").strip() or "公交"
            # 接入高德API：联网时自动带出大连实时天气作默认值
            default_weather = "晴"
            live = amap_weather()
            if live:
                default_weather = weather_category(live["weather"])
                print(f"（高德实时：大连 {live['weather']} {live['temperature']}°C）")
            weather = (input(f"天气（晴/阴/雨/雪/高温，回车={default_weather}）：").strip()
                       or default_weather)
            try:
                a.new_plan(date, start, end, ids, mode, weather)
            except ValueError as e:
                print("出错：" + str(e))
                continue
            print("\n" + a.plan.summary())
            print(f"（排序算法：{a.algo}）")

        elif choice == "2":
            if a.plan is None:
                print("请先生成行程。")
                continue
            text = input("说说你的要求：").strip()
            print(a.chat(text))

        elif choice == "3":
            if not a.logs:
                print("暂无调整记录。")
            else:
                for log in a.logs:
                    print(log)

        elif choice == "4":
            if a.plan is None:
                print("请先生成行程。")
                continue
            path = input("保存文件名（回车=行程单.md）：").strip() or "行程单.md"
            save_markdown(a.plan, a.logs, path)
            print("已导出：" + path)

        elif choice == "5":
            rows = a.store.history()
            if not rows:
                print("暂无历史。")
            else:
                for r in rows:
                    print(f"#{r['id']}  {r['date']}  评分{r['score']}  {r['created_at']}")

        elif choice == "6":
            print("再见！")
            break
        else:
            print("无效选择，请输 1-6。")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        run_demo()
    else:
        run_menu()
