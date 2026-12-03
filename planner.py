# -*- coding: utf-8 -*-
"""
planner.py —— 行程规划引擎

把"一组地点 + 约束"变成一份带时间轴的行程表：
  1. 用评分服务给地点打分
  2. 用优化器排出访问顺序
  3. 按"路程耗时 + 游玩耗时"逐个排时间，自动留缓冲和吃饭时间窗
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..config import (BUFFER_MINUTES, DEFAULT_VISIT_MINUTES, DINNER_WINDOW,
                      LUNCH_WINDOW, MEAL_MINUTES, TRAVEL_SPEED_KM_PER_MIN)
from ..models import (POI, Preferences, ScheduleItem, TripPlan, add_minutes)
from .optimizer import DistanceMatrix, optimize_order
from .scoring import ScoringService


class Planner:
    def __init__(self, scoring: Optional[ScoringService] = None):
        self.scoring = scoring or ScoringService()
        self.travel_fn = None   # 默认离线估算；有高德Key联网时由控制器注入真实耗时函数

    def km_to_minutes(self, km: float, mode: str) -> int:
        """把距离（公里）换算成路上耗时（分钟）。"""
        speed = TRAVEL_SPEED_KM_PER_MIN.get(mode, TRAVEL_SPEED_KM_PER_MIN["公交"])
        return max(0, int(math_ceil(km / speed)))

    def plan(self, date: str, start_time, end_time, pois: List[POI],
             prefs: Preferences, dist: DistanceMatrix,
             start_poi_id: Optional[str] = None,
             buffer: int = BUFFER_MINUTES,
             stay_scale: float = 1.0,
             travel_fn=None) -> Tuple[TripPlan, str]:
        """
        生成行程。

        参数：
          buffer     : 每段缓冲分钟数（调整策略会压缩它）
          stay_scale : 停留时间缩放比例（调整策略会缩小它）
          travel_fn  : 可选，(起点POI, 终点POI, 出行方式) -> 路上分钟数。
                       传入时用高德真实路径耗时，返回 None/抛异常则降级为距离/速度估算。
        返回 (行程, 使用的排序算法名)
        """
        # 1. 打分
        scored = dict((p.id, s) for p, s in self.scoring.score_and_rank(pois, prefs))
        travel_fn = travel_fn or self.travel_fn

        # 2. 排序：从评分最高的点（或指定起点）出发
        ids = [p.id for p in pois]
        start = start_poi_id or max(ids, key=lambda pid: scored[pid])
        order, algo = optimize_order(ids, dist, start)

        poi_map = {p.id: p for p in pois}

        # 3. 排时间轴
        items: List[ScheduleItem] = []
        clock = start_time
        total_travel = 0
        total_score = 0.0
        eaten_lunch = eaten_dinner = False

        for i, pid in enumerate(order):
            poi = poi_map[pid]
            travel = 0
            if i > 0:
                prev = poi_map[order[i - 1]]
                travel = self._leg_minutes(prev, poi, prefs.travel_mode,
                                           dist, travel_fn)
                travel += buffer

            arrive = add_minutes(clock, travel)
            clock = arrive

            # 午餐/晚餐：如果到达时落在饭点窗口且还没吃过，插入一顿饭
            note = ""
            mins = arrive.hour * 60 + arrive.minute
            if not eaten_lunch and LUNCH_WINDOW[0] <= mins < LUNCH_WINDOW[1]:
                clock = add_minutes(clock, MEAL_MINUTES)
                eaten_lunch = True
                note = "含午餐"
            elif not eaten_dinner and DINNER_WINDOW[0] <= mins < DINNER_WINDOW[1]:
                clock = add_minutes(clock, MEAL_MINUTES)
                eaten_dinner = True
                note = "含晚餐"

            stay = int(DEFAULT_VISIT_MINUTES if poi.visit_minutes <= 0
                       else poi.visit_minutes * stay_scale)
            stay = max(15, stay)  # 至少待 15 分钟
            leave = add_minutes(clock, stay)
            clock = leave

            items.append(ScheduleItem(
                poi=poi, arrive=arrive, leave=leave,
                travel_minutes=travel, score=scored[pid], note=note,
            ))
            total_travel += travel
            total_score += scored[pid]

        plan = TripPlan(
            date=date, start_time=start_time, end_time=end_time,
            items=items, prefs=prefs,
            total_score=round(total_score, 2), total_travel=total_travel,
            buffer=buffer, stay_scale=stay_scale,
        )
        return plan, algo

    def _leg_minutes(self, a: POI, b: POI, mode: str,
                     dist: DistanceMatrix, travel_fn) -> int:
        """一段路程的耗时：优先用高德真实路径耗时，失败降级为距离/速度估算。"""
        if travel_fn is not None:
            try:
                minutes = travel_fn(a, b, mode)
                if minutes and minutes > 0:
                    return int(minutes)
            except Exception:
                pass
        return self.km_to_minutes(dist[a.id][b.id], mode)

    def is_over_time(self, plan: TripPlan) -> bool:
        """行程是否超时（最后一个点的离开时间晚于最晚结束时间）。"""
        if not plan.items:
            return False
        return plan.items[-1].leave > plan.end_time

    def over_minutes(self, plan: TripPlan) -> int:
        """超时多少分钟。"""
        if not plan.items:
            return 0
        return max(0, int((plan.items[-1].leave - plan.end_time).total_seconds() // 60))


def math_ceil(x: float) -> int:
    """简单向上取整（避免额外依赖 math）。"""
    import math
    return int(math.ceil(x))
