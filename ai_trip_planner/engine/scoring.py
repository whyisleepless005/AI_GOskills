# -*- coding: utf-8 -*-
"""
scoring.py —— 地点综合评分

对应概述里的核心算法之一：
  总分 = 基础评分*0.40 + 偏好匹配*0.30 + 位置便利*0.20 + 天气适宜*0.10
四个分量都先归一化到 0~10，再按 config.SCORE_WEIGHTS 加权求和。
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from ..config import (CITY_CENTER, SCORE_WEIGHTS, HARSH_WEATHER,
                      HARSH_SCORE_WEIGHTS, TIME_PREF_BONUS, ENERGY_PREF_BONUS)
from ..data.offline_data import haversine_km
from ..models import POI, Preferences

# 类别默认最佳时段与体力强度（POI 自带 best_period/energy 时优先用自带值）
_CATEGORY_TIME = {
    "公园": ("上午", "下午"), "海滨": ("上午", "下午"), "博物馆": ("上午", "下午"),
    "海洋馆": ("上午", "下午"), "购物": ("下午",), "街区": ("下午",),
    "乐园": ("上午", "下午"), "通用": ("上午", "下午"),
}
_CATEGORY_ENERGY = {
    "乐园": "充实", "公园": "充实", "海滨": "适中", "博物馆": "轻松",
    "海洋馆": "适中", "购物": "适中", "街区": "轻松", "通用": "适中",
}


# 天气 -> 各类型场地的适宜度（0~10）
_WEATHER_SUITABILITY = {
    "晴": {"indoor": 6.0, "outdoor": 9.0},
    "阴": {"indoor": 8.0, "outdoor": 7.0},
    "雨": {"indoor": 9.5, "outdoor": 2.0},
    "雪": {"indoor": 9.0, "outdoor": 3.0},
    "高温": {"indoor": 9.5, "outdoor": 3.5},
}

# 位置便利：离市中心越近分越高（线性衰减，20 公里处降到 0）
_MAX_USEFUL_DISTANCE_KM = 20.0


class ScoringService:
    """给地点打分、排序。"""

    def __init__(self, weights: Dict[str, float] = None,
                 center: Tuple[float, float] = None):
        self.weights = dict(weights or SCORE_WEIGHTS)
        self.center = center or CITY_CENTER

    @staticmethod
    def best_period(poi: POI) -> Tuple[str, ...]:
        return ((poi.best_period,) if poi.best_period else
                _CATEGORY_TIME.get(poi.category, _CATEGORY_TIME["通用"]))

    @staticmethod
    def energy(poi: POI) -> str:
        return poi.energy or _CATEGORY_ENERGY.get(poi.category, "适中")

    def preference_score(self, poi: POI, prefs: Preferences) -> float:
        """偏好匹配度 0~10。基准 5；喜欢 +4；雷区 -5；必去 +3；票价超预算 -3；
        时间段偏好命中 +1.2；体力强度命中 +1.0。"""
        s = 5.0  # 中性起点
        if poi.category in prefs.liked_categories:
            s += 4.0
        if poi.category in prefs.disliked_categories:
            s -= 5.0
        if poi.id in getattr(prefs, "must_ids", []):
            s += 3.0  # 必去加成（删点策略另有保护，这里是让它排序更靠前）
        # 预算约束：超过预算很多则扣分（price 视为单人消费）
        if prefs.budget > 0 and poi.price > prefs.budget:
            s -= 3.0
        # 时间段偏好
        tp = getattr(prefs, "time_pref", "均衡")
        if tp and tp != "均衡" and tp in self.best_period(poi):
            s += TIME_PREF_BONUS
        # 体力强度偏好
        en = getattr(prefs, "energy", "适中")
        if en and en != "均衡" and en == self.energy(poi):
            s += ENERGY_PREF_BONUS
        return max(0.0, min(10.0, s))

    def location_score(self, poi: POI) -> float:
        """位置便利度 0~10：离市中心越近越高。"""
        d = haversine_km(poi.coords(), self.center)
        score = 10.0 * (1.0 - min(d, _MAX_USEFUL_DISTANCE_KM) / _MAX_USEFUL_DISTANCE_KM)
        return max(0.0, min(10.0, score))

    def weather_score(self, poi: POI, prefs: Preferences) -> float:
        """天气适宜度 0~10。"""
        table = _WEATHER_SUITABILITY.get(prefs.weather, {"indoor": 7.0, "outdoor": 7.0})
        return table["indoor"] if poi.indoor else table["outdoor"]

    def score(self, poi: POI, prefs: Preferences) -> float:
        """计算综合评分（0~10，保留两位小数）。
        恶劣天气时切换到动态权重：放大天气项、压缩位置项。"""
        weights = HARSH_SCORE_WEIGHTS if prefs.weather in HARSH_WEATHER else self.weights
        parts = {
            "base": poi.base_score,
            "pref": self.preference_score(poi, prefs),
            "loc": self.location_score(poi),
            "weather": self.weather_score(poi, prefs),
        }
        total = sum(parts[k] * weights.get(k, 0.0) for k in parts)
        return round(total, 2)

    def score_and_rank(self, pois: List[POI], prefs: Preferences) -> List[Tuple[POI, float]]:
        """给一批地点打分并从高到低排序，返回 (POI, 分数) 列表。"""
        scored = [(p, self.score(p, prefs)) for p in pois]
        return sorted(scored, key=lambda x: -x[1])
