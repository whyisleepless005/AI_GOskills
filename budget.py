# -*- coding: utf-8 -*-
"""
budget.py —— 预算模型（费用明细估算 + 上限约束）

对应新需求："算门票/交通/餐饮明细与总计，超预算时按策略调整"。

费用构成：
  门票 = 每个地点票价之和（POI.price）
  交通 = 每段路程距离 × 出行方式单价（元/公里）
  餐饮 = 行程里含午餐/晚餐的顿数 × 每顿标准
预算上限来自 Preferences.budget（0 表示不限）。

超预算时的分级削减（从温柔到激进，与"行程调整"风格一致）：
  1. cheaper_transport  换更便宜的出行方式（驾车→公交→步行）
  2. drop_expensive     删掉最贵且评分最低的地点
  3. full_replan        只保留买得起的高分地点，全量重排
每一步都写 AdjustmentLog，说明"为什么改了"。
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Tuple

from ..config import (BUDGET_STRATEGIES, DEFAULT_DAILY_BUDGET,
                      MEAL_COST_PER_MEAL, MEAL_LEVEL_COST, TRANSPORT_COST_PER_KM)
from ..models import AdjustmentLog, Budget, POI, Preferences, TripPlan
from .optimizer import DistanceMatrix
from .planner import Planner

# 出行方式从贵到便宜，用于升级到更省钱的方案
_MODE_LADDER = ["驾车", "公交", "步行"]
_MEAL_LADDER = ["舒适", "标准", "经济"]


def _meal_unit(prefs: Preferences) -> float:
    """按餐饮标准返回单人单餐费用。"""
    return MEAL_LEVEL_COST.get(getattr(prefs, "meal_level", "标准"), MEAL_COST_PER_MEAL)


def _people(prefs: Preferences) -> int:
    return max(1, getattr(prefs, "people", 1) or 1)


class BudgetService:
    def __init__(self, planner: Planner):
        self.planner = planner
        # 可选：真实票价函数 (POI, POI, 出行方式) -> float|None，由控制器注入。
        # 返回 None 时该段降级为"距离×费率"估算。
        self.fare_fn = None

    # ------------------------------------------------------------------
    # 估算
    # ------------------------------------------------------------------
    def estimate(self, plan: TripPlan, dist: DistanceMatrix,
                 limit: Optional[float] = None) -> Budget:
        """根据行程估算费用明细。limit=None 时用 plan.prefs.budget。
        人数：门票/餐饮/公交按人计，驾车按车计；餐饮标准分级；支持分项上限。"""
        if limit is None:
            limit = plan.prefs.budget or DEFAULT_DAILY_BUDGET
        prefs = plan.prefs
        people = _people(prefs)
        unit_meal = _meal_unit(prefs)
        budget = Budget(limit=limit, people=people,
                        cap_ticket=getattr(prefs, "cap_ticket", 0.0),
                        cap_transport=getattr(prefs, "cap_transport", 0.0),
                        cap_meal=getattr(prefs, "cap_meal", 0.0))

        # 门票：单人票价 × 人数
        for it in plan.items:
            budget.tickets.append((it.poi.name, float(it.poi.price) * people))

        # 交通：按访问顺序逐段算。有真实票价（高德）用实价，否则距离×费率估算
        rate = TRANSPORT_COST_PER_KM.get(plan.prefs.travel_mode,
                                         TRANSPORT_COST_PER_KM["公交"])
        per_person_factor = 1 if plan.prefs.travel_mode == "驾车" else people
        order = [it.poi for it in plan.items]
        for i in range(1, len(order)):
            prev, cur = order[i - 1], order[i]
            km = dist[prev.id].get(cur.id, 0.0)
            per_person, tag = None, "（估算）"
            if self.fare_fn is not None:
                try:
                    fare = self.fare_fn(prev, cur, plan.prefs.travel_mode)
                except Exception:
                    fare = None
                if fare is not None:
                    per_person, tag = float(fare), "（实价）"
            if per_person is None:
                per_person = km * rate
            cost = round(per_person * per_person_factor, 1)
            if cost > 0:
                suffix = f" ×{people}人" if people > 1 and per_person_factor > 1 else ""
                budget.transport.append(
                    (f"{prev.name}→{cur.name} {km:.1f}km{suffix}{tag}", cost))

        # 餐饮：按含餐标记计数，单价按餐饮标准，再乘人数
        meals = [it.note for it in plan.items if it.note in ("含午餐", "含晚餐")]
        for m in meals:
            budget.meals.append((f"{m} ×{people}人" if people > 1 else m, unit_meal * people))

        return budget

    def attach(self, plan: TripPlan, dist: DistanceMatrix,
               limit: Optional[float] = None) -> Budget:
        """估算并挂到行程对象上，返回该预算。"""
        plan.budget = self.estimate(plan, dist, limit)
        return plan.budget

    # ------------------------------------------------------------------
    # 约束调整
    # ------------------------------------------------------------------
    def enforce(self, plan: TripPlan, pois: List[POI], dist: DistanceMatrix,
                reason: str = "超出预算") -> Tuple[TripPlan, List[AdjustmentLog]]:
        """
        若超预算，分级削减直到达标。返回 (调整后的行程, 日志)。
        每次重排后都会重新估算预算并挂到行程上。
        """
        logs: List[AdjustmentLog] = []
        current = plan
        limit = current.prefs.budget or DEFAULT_DAILY_BUDGET
        self.attach(current, dist, limit)

        if not current.budget.exceeded:
            return current, logs

        active = [it.poi for it in current.items]
        mode = current.prefs.travel_mode
        people = _people(current.prefs)

        for strategy in BUDGET_STRATEGIES:
            if not current.budget.exceeded:
                break
            before = f"{current.budget.total:.1f}元 / {len(active)}处 / {mode} / {current.prefs.meal_level}"

            if strategy == "cheaper_transport":
                # 换更便宜的出行方式（只降级，不升级）
                idx = _MODE_LADDER.index(mode) if mode in _MODE_LADDER else 1
                if idx < len(_MODE_LADDER) - 1:
                    mode = _MODE_LADDER[idx + 1]
                    current.prefs.travel_mode = mode
                else:
                    continue
            elif strategy == "downgrade_meal":
                # 餐饮降级：舒适 -> 标准 -> 经济
                level = getattr(current.prefs, "meal_level", "标准")
                idx = _MEAL_LADDER.index(level) if level in _MEAL_LADDER else 1
                if idx < len(_MEAL_LADDER) - 1:
                    current.prefs.meal_level = _MEAL_LADDER[idx + 1]
                else:
                    continue
            elif strategy == "drop_expensive":
                if len(active) <= 1:
                    continue
                # 删掉"门票贵且评分低"的一个：用 门票×人数 - 评分权重 作为代价；
                # 必去景点受保护，只剩必去可选时才动它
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
                ranked = sorted(
                    active,
                    key=lambda p: -next((it.score for it in current.items
                                         if it.poi.id == p.id), 0),
                )
                ordered = [p for p in ranked if p.id in must] + \
                          [p for p in ranked if p.id not in must]
                kept, spent = [], 0.0
                meal_allowance = _meal_unit(current.prefs) * 2 * people
                for p in ordered:
                    if spent + p.price * people + meal_allowance <= limit:
                        kept.append(p)
                        spent += p.price * people
                active = kept or ordered[:1]

            if not active:
                break

            # 用同样的起点/时间/调整状态重排
            start_id = current.items[0].poi.id if current.items else None
            current, _ = self.planner.plan(
                current.date, current.start_time, current.end_time,
                active, current.prefs, dist, start_poi_id=start_id,
                buffer=current.buffer, stay_scale=current.stay_scale,
            )
            self.attach(current, dist, limit)
            success = not current.budget.exceeded
            logs.append(AdjustmentLog(
                datetime.now(), reason, strategy, before,
                f"{current.budget.total:.1f}元 / {len(active)}处 / {mode} / {current.prefs.meal_level}", success,
            ))

        return current, logs
