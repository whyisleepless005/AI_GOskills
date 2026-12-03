# -*- coding: utf-8 -*-
"""
map_service.py —— 高德地图服务封装（带离线降级）

原则（对应概述"宁可降级，不可中断"）：
  有 Key 且联网 -> 用高德真实数据；请求失败重试 1 次，还失败就切离线估算。
  无 Key / 没网 / 没装 requests -> 全部用离线球面距离估算。

已接入的高德接口（均用课程 Key 实测通过）：
  - 地理编码   /v3/geocode/geo            地址 -> 经纬度
  - 关键字搜索 /v3/place/text             关键字 -> POI 列表
  - 驾车路径   /v3/direction/driving      真实驾车耗时
  - 步行路径   /v3/direction/walking      真实步行耗时
  - 公交路径   /v3/direction/transit/integrated  真实公交耗时
  - 实时天气   /v3/weather/weatherInfo    城市 -> 天气/温度
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from ..config import (AMAP_CITY_ADCODE, AMAP_CITY_NAME, AMAP_DIRECTION_URL,
                      AMAP_GEOCODE_URL, AMAP_KEY, AMAP_POI_URL,
                      AMAP_TRANSIT_URL, AMAP_WALKING_URL, AMAP_WEATHER_URL,
                      HTTP_RETRY, HTTP_TIMEOUT, TRAVEL_SPEED_KM_PER_MIN)
from ..data.offline_data import build_distance_matrix, haversine_km
from ..models import POI
from ..engine.optimizer import DistanceMatrix

# 高德天气用词 -> 程序内偏好用的天气类别（晴/阴/雨/雪）
_WEATHER_CATEGORY = [
    (("晴", ), "晴"),
    (("多云", "阴"), "阴"),
    (("雨", "雷", "阵雨"), "雨"),
    (("雪", "冰雹"), "雪"),
]

# 出行方式 -> (路径规划接口URL, 接口类型标识)
_MODE_URL = {
    "驾车": (AMAP_DIRECTION_URL, None),
    "步行": (AMAP_WALKING_URL, None),
    "公交": (AMAP_TRANSIT_URL, None),
}


class MapService:
    def __init__(self, key: str = None, online: bool = True):
        self.key = key if key is not None else AMAP_KEY
        self.online = online and bool(self.key)
        # (起点,终点,方式) -> {"minutes": int, "fare": float|None}
        self._cache: Dict[Tuple[str, str, str], dict] = {}
        self._weather_cache: Optional[dict] = None
        self._weather_time = 0.0

    # ---------------- 基础请求 ----------------
    def _get(self, url: str, params: dict) -> Optional[dict]:
        """带重试的 GET（标准库 urllib 实现，零第三方依赖），失败返回 None。"""
        if not self.online:
            return None
        import json as _json
        import urllib.parse as _up
        import urllib.request as _ur
        full = url + "?" + _up.urlencode(dict(params, key=self.key))
        for attempt in range(HTTP_RETRY + 1):
            try:
                with _ur.urlopen(full, timeout=HTTP_TIMEOUT) as resp:
                    data = _json.loads(resp.read().decode("utf-8"))
                if str(data.get("status")) == "1":
                    return data
            except Exception:
                pass
            if attempt < HTTP_RETRY:
                time.sleep(1)
        return None

    # ---------------- 地理编码 / POI 搜索 ----------------
    def geocode(self, address: str) -> Optional[Tuple[float, float]]:
        """地址 -> 经纬度 (lng, lat)。失败返回 None。"""
        data = self._get(AMAP_GEOCODE_URL, {"address": address})
        if data and data.get("geocodes"):
            loc = data["geocodes"][0]["location"].split(",")
            return (float(loc[0]), float(loc[1]))
        return None

    def search_poi(self, keyword: str, city: str = "大连") -> List[POI]:
        """关键字搜索真实 POI。失败返回空列表。"""
        data = self._get(AMAP_POI_URL, {"keywords": keyword, "city": city,
                                        "offset": 10, "page": 1})
        results = []
        if data and data.get("pois"):
            for p in data["pois"]:
                loc = p.get("location", "0,0").split(",")
                results.append(POI(
                    id=p["id"], name=p["name"], address=p.get("address", ""),
                    lng=float(loc[0]), lat=float(loc[1]),
                    category=p.get("type", "通用").split(";")[0],
                    base_score=7.0,
                ))
        return results

    # ---------------- 路径规划（真实耗时 + 真实票价） ----------------
    def route_info(self, a: POI, b: POI, mode: str = "公交") -> dict:
        """
        两点间的路线信息：{"minutes": int, "fare": float|None}。
        minutes 一定有值（API 失败时降级为球面距离/速度估算）；
        fare 是真实票价（公交=transits.cost，驾车=taxi_cost 参考价，步行=0），
        未知返回 None（调用方降级为费率估算）。
        """
        cache_key = (f"{a.lng:.5f},{a.lat:.5f}",
                     f"{b.lng:.5f},{b.lat:.5f}", mode)
        if cache_key in self._cache:
            return dict(self._cache[cache_key])

        minutes = None
        fare: Optional[float] = None
        url = _MODE_URL.get(mode, _MODE_URL["公交"])[0]
        params = {"origin": f"{a.lng:.6f},{a.lat:.6f}",
                  "destination": f"{b.lng:.6f},{b.lat:.6f}"}
        if mode == "公交":
            params["city"] = AMAP_CITY_NAME   # 公交规划必须指定城市
        data = self._get(url, params)
        if data:
            try:
                route = data["route"]
                if mode == "公交":
                    seconds = int(route["transits"][0]["duration"])
                    fare = float(route["transits"][0].get("cost", 0) or 0)
                else:
                    seconds = int(route["paths"][0]["duration"])
                    if mode == "步行":
                        fare = 0.0                      # 步行免费
                    else:
                        # 打车参考价；为 0 视为未知（交给费率估算兜底）
                        taxi = float(route.get("taxi_cost", 0) or 0)
                        fare = taxi if taxi > 0 else None
                minutes = max(1, round(seconds / 60))
            except (KeyError, IndexError, ValueError, TypeError):
                minutes = None

        if minutes is None:
            # 降级：球面距离 / 速度
            km = haversine_km(a.coords(), b.coords())
            speed = TRAVEL_SPEED_KM_PER_MIN.get(mode, TRAVEL_SPEED_KM_PER_MIN["公交"])
            minutes = max(1, int(km / speed))
            fare = None

        info = {"minutes": minutes, "fare": fare}
        self._cache[cache_key] = info
        return dict(info)

    def travel_minutes(self, a: POI, b: POI, mode: str = "公交") -> int:
        """两点之间的真实路上耗时（分钟）。失败降级为球面距离/速度估算。"""
        return self.route_info(a, b, mode)["minutes"]

    def leg_fare(self, a: POI, b: POI, mode: str = "公交") -> Optional[float]:
        """两点间的真实票价（元）。未知返回 None（预算模型据此降级为费率估算）。"""
        return self.route_info(a, b, mode)["fare"]

    def distance_matrix(self, pois: List[POI], mode: str = "公交") -> DistanceMatrix:
        """
        构造距离矩阵（公里）。
        优化器只需要"相对远近"来排序，统一用球面距离即可（量纲一致、零请求）；
        每一段的真实耗时由 travel_minutes 在排时间轴时精确提供。
        """
        return build_distance_matrix(pois)

    # ---------------- 实时天气 ----------------
    def get_weather(self, city_adcode: str = AMAP_CITY_ADCODE,
                    max_age_seconds: int = 1800) -> Optional[dict]:
        """实时天气。30 分钟内重复调用直接用缓存。返回如 {"weather": "多云", "temperature": "3"}。"""
        if self._weather_cache and (time.time() - self._weather_time) < max_age_seconds:
            return self._weather_cache
        data = self._get(AMAP_WEATHER_URL,
                         {"city": city_adcode, "extensions": "base"})
        if data and data.get("lives"):
            live = data["lives"][0]
            self._weather_cache = {"weather": live.get("weather", ""),
                                   "temperature": live.get("temperature", ""),
                                   "city": live.get("city", "")}
            self._weather_time = time.time()
            return self._weather_cache
        return None

    @staticmethod
    def weather_category(amap_weather: str) -> str:
        """把高德天气用词映射成程序内的 晴/阴/雨/雪。"""
        if not amap_weather:
            return "晴"
        for keywords, category in _WEATHER_CATEGORY:
            if any(k in amap_weather for k in keywords):
                return category
        return "阴"
