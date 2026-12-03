# -*- coding: utf-8 -*-
"""
adjuster.py —— 行程调整引擎

当计划赶不上变化时（下雨、超时、临时加/删地点、时间变少），
自动检测冲突并按"从温柔到激进"的策略逐级放宽，每一步都记日志。

策略顺序（对应概述）：
  1. compress_buffer  压缩缓冲时间
  2. shorten_stay     缩短停留
  3. drop_low_score   删低分地点
  4. full_replan      全量重排
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Tuple

from ..config import ADJUSTMENT_STRATEGIES
from ..models import (POI, AdjustmentLog, Preferences, TripPlan, add_minutes)
from .optimizer import DistanceMatrix
from .planner import Planner


class Adjuster:
    def __init__(self, planner: Planner):
        self.planner = planner

    @staticmethod
    def _drop_candidate(active: List[POI], plan: TripPlan) -> POI:
        """选"最该删"的地点：必去景点受保护，只剩必去可删时才动它。"""
        must = set(getattr(plan.prefs, "must_ids", []) or [])

        def score_of(p: POI) -> float:
            return next((it.score for it in plan.items if it.poi.id == p.id), 0)

        pool = [p for p in active if p.id not in must] or list(active)
        return min(pool, key=score_of)

    def adjust_over_time(self, plan: TripPlan, pois: List[POI],
                         dist: DistanceMatrix,
                         reason: str = "行程超时") -> Tuple[TripPlan, List[AdjustmentLog]]:
        """
        处理"时间不够"类冲突：逐级放宽直到行程不再超时。
        返回 (调整后的行程, 日志列表)。
        """
        logs: List[AdjustmentLog] = []
        current = plan
        # 沿用行程已有的调整状态，避免重排时把之前的放宽结果重置掉
        buffer = getattr(plan, "buffer", 10)
        stay_scale = getattr(plan, "stay_scale", 1.0)
        # 以当前行程里的地点为起始工作集（不要用外部传进来的全部地点，
        # 否则会把之前已经删掉的地点又加回来）
        active_pois = [it.poi for it in current.items] or list(pois)

        def replan(active, buf, scale):
            return self.planner.plan(
                date=current.date, start_time=current.start_time,
                end_time=current.end_time, pois=active, prefs=current.prefs,
                dist=dist, buffer=buf, stay_scale=scale,
            )[0]

        # ---- 第一轮：按策略顺序逐级尝试 ----
        for strategy in ADJUSTMENT_STRATEGIES:
            if not self.planner.is_over_time(current):
                break
            before = self._brief(current)

            if strategy == "compress_buffer":
                buffer = max(0, buffer - 5)
            elif strategy == "shorten_stay":
                stay_scale = max(0.4, stay_scale - 0.15)
            elif strategy == "drop_low_score":
                if len(active_pois) <= 1:
                    continue
                victim = self._drop_candidate(active_pois, current)
                active_pois = [p for p in active_pois if p.id != victim.id]
            elif strategy == "full_replan":
                keep = max(2, int(len(active_pois) * 0.6))
                must = set(getattr(current.prefs, "must_ids", []) or [])
                ranked = sorted(
                    active_pois,
                    key=lambda p: -next((it.score for it in current.items
                                         if it.poi.id == p.id), 0),
                )
                # 必去优先保留，再用高分补足 keep 个
                kept = [p for p in ranked if p.id in must]
                kept += [p for p in ranked
                         if p not in kept][:max(0, keep - len(kept))]
                active_pois = kept

            if not active_pois:
                break
            current = replan(active_pois, buffer, stay_scale)
            success = not self.planner.is_over_time(current)
            logs.append(AdjustmentLog(
                datetime.now(), reason, strategy, before,
                self._brief(current), success,
            ))

        # ---- 兜底：若仍超时，持续删掉评分最低的点直到塞得下 ----
        while self.planner.is_over_time(current) and len(active_pois) > 1:
            before = self._brief(current)
            victim = self._drop_candidate(active_pois, current)
            active_pois = [p for p in active_pois if p.id != victim.id]
            current = replan(active_pois, buffer, stay_scale)
            logs.append(AdjustmentLog(
                datetime.now(), reason, "force_drop_low_score", before,
                self._brief(current), not self.planner.is_over_time(current),
            ))

        return current, logs

    def adjust_add_poi(self, plan: TripPlan, new_poi: POI, pois: List[POI],
                       dist: DistanceMatrix,
                       reason: str = "临时新增地点") -> Tuple[TripPlan, List[AdjustmentLog]]:
        """临时增加一个地点：加入后若超时则触发调整。"""
        before = self._brief(plan)
        all_pois = [p for p in pois if p.id != new_poi.id] + [new_poi]
        # 用同样的起点重排
        start_id = plan.items[0].poi.id if plan.items else None
        new_plan, _ = self.planner.plan(
            plan.date, plan.start_time, plan.end_time,
            all_pois, plan.prefs, dist, start_poi_id=start_id,
            buffer=getattr(plan, "buffer", 10),
            stay_scale=getattr(plan, "stay_scale", 1.0),
        )
        logs = [AdjustmentLog(
            datetime.now(), reason, "add_poi", before, self._brief(new_plan), True
        )]
        if self.planner.is_over_time(new_plan):
            adjusted, more = self.adjust_over_time(new_plan, all_pois, dist, reason)
            return adjusted, logs + more
        return new_plan, logs

    def adjust_remove_poi(self, plan: TripPlan, poi_id: str,
                          pois: List[POI], dist: DistanceMatrix,
                          reason: str = "临时删除地点") -> Tuple[TripPlan, List[AdjustmentLog]]:
        """临时删除一个地点并重排。"""
        before = self._brief(plan)
        remain = [p for p in pois if p.id != poi_id]
        start_id = plan.items[0].poi.id if plan.items and plan.items[0].poi.id != poi_id else None
        new_plan, _ = self.planner.plan(
            plan.date, plan.start_time, plan.end_time,
            remain, plan.prefs, dist, start_poi_id=start_id,
            buffer=getattr(plan, "buffer", 10),
            stay_scale=getattr(plan, "stay_scale", 1.0),
        )
        logs = [AdjustmentLog(
            datetime.now(), reason, "remove_poi", before, self._brief(new_plan), True
        )]
        # 删除后若仍超时（例如之前放宽被重置），再走一次调整
        if self.planner.is_over_time(new_plan):
            new_plan, more = self.adjust_over_time(new_plan, remain, dist, reason)
            logs = logs + more
        return new_plan, logs

    @staticmethod
    def _brief(plan: TripPlan) -> str:
        if not plan.items:
            return "空行程"
        names = " -> ".join(it.poi.name for it in plan.items)
        last = plan.items[-1].leave.strftime("%H:%M")
        over = ""  # 超时信息由调用方关心
        return f"{names}（结束 {last}）{over}"
