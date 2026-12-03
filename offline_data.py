# -*- coding: utf-8 -*-
"""
offline_data.py —— 离线兜底数据（大连本地景点）

内置大连 15 个常见景点的坐标、评分、类别、门票价格，再用坐标实时算球面距离，
构造一个"距离矩阵"供排序与时间估算使用。断网或无高德 Key 时照样能跑。

说明：坐标为公开资料的大致位置，门票为成人票的公开参考价，
仅用于演示预算模型，实际出行请以景区官方公布为准。
"""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

from ..models import POI


# 大连 15 个示例景点。字段：id 名称 地址 经度 纬度 类别 基础分 室内 游玩分钟 门票
SAMPLE_POIS: List[POI] = [
    POI("d01", "星海广场", "沙河口区星海湾", 121.5900, 38.9090,
        "公园", 9.0, False, 60, 0.0),
    POI("d02", "圣亚海洋世界", "沙河口区星海公园", 121.5833, 38.9060,
        "博物馆", 8.8, True, 150, 240.0),
    POI("d03", "老虎滩海洋公园", "中山区滨海中路9号", 121.6570, 38.8690,
        "海洋馆", 9.0, False, 210, 220.0),
    POI("d04", "棒棰岛景区", "中山区迎宾路", 121.6880, 38.8720,
        "海滨", 8.6, False, 120, 20.0),
    POI("d05", "滨海路", "中山区滨海路", 121.6400, 38.8700,
        "海滨", 8.8, False, 90, 0.0),
    POI("d06", "东港商务区·东方水城", "中山区东港", 121.6620, 38.9290,
        "购物", 8.2, False, 90, 0.0),
    POI("d07", "俄罗斯风情街", "西岗区团结街", 121.6270, 38.9250,
        "街区", 7.6, False, 60, 0.0),
    POI("d08", "大连森林动物园", "西岗区迎春路60号", 121.6130, 38.8720,
        "公园", 8.5, False, 180, 120.0),
    POI("d09", "大连自然博物馆", "沙河口区黑石礁", 121.5730, 38.8670,
        "博物馆", 8.4, True, 90, 0.0),
    POI("d10", "大连博物馆", "沙河口区星海广场东", 121.5960, 38.9140,
        "博物馆", 8.3, True, 90, 0.0),
    POI("d11", "中山广场", "中山区中山广场", 121.6330, 38.9180,
        "街区", 7.8, False, 45, 0.0),
    POI("d12", "劳动公园", "中山区解放路", 121.6240, 38.9080,
        "公园", 7.9, False, 60, 0.0),
    POI("d13", "发现王国主题公园", "金州区金石滩", 122.0300, 39.0600,
        "乐园", 8.7, False, 300, 260.0),
    POI("d14", "金石滩国家旅游度假区", "金州区金石滩", 122.0200, 39.0700,
        "海滨", 8.5, False, 180, 90.0),
    POI("d15", "青泥洼桥商圈", "中山区青泥洼桥", 121.6170, 38.9190,
        "购物", 7.5, False, 75, 0.0),
]


def haversine_km(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """用经纬度算两点球面距离（公里）。"""
    lng1, lat1 = map(math.radians, a)
    lng2, lat2 = map(math.radians, b)
    d_lng, d_lat = lng2 - lng1, lat2 - lat1
    h = (math.sin(d_lat / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2)
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def build_distance_matrix(pois: List[POI]) -> Dict[str, Dict[str, float]]:
    """构造 NxN 距离矩阵（公里），key 用 POI.id。"""
    matrix: Dict[str, Dict[str, float]] = {}
    for p in pois:
        matrix[p.id] = {}
        for q in pois:
            matrix[p.id][q.id] = (
                0.0 if p.id == q.id else round(haversine_km(p.coords(), q.coords()), 3)
            )
    return matrix


def get_sample_pois() -> List[POI]:
    """返回示例地点的拷贝，避免调用方改到内置数据。"""
    return [POI(**p.__dict__) for p in SAMPLE_POIS]
