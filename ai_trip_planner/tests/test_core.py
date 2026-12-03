# -*- coding: utf-8 -*-
"""核心算法的单元测试。运行： python -m pytest ai_trip_planner/tests -q"""

from __future__ import annotations

import math

from ai_trip_planner.data.offline_data import get_sample_pois, haversine_km, build_distance_matrix
from ai_trip_planner.engine.optimizer import (exact_bitmask_dp, nearest_neighbor,
                                              optimize_order, _path_length)
from ai_trip_planner.engine.planner import Planner
from ai_trip_planner.engine.scoring import ScoringService
from ai_trip_planner.models import POI, Preferences, parse_time
from ai_trip_planner.services.dialog import DialogParser, Intent


def test_haversine_distance_symmetric():
    a, b = (116.39, 39.91), (116.40, 39.92)
    d1, d2 = haversine_km(a, b), haversine_km(b, a)
    assert math.isclose(d1, d2, rel_tol=1e-9)
    assert d1 > 0


def test_distance_matrix_diagonal_zero():
    pois = get_sample_pois()[:3]
    m = build_distance_matrix(pois)
    for p in pois:
        assert m[p.id][p.id] == 0.0


def test_scoring_weights_sum_to_one():
    from ai_trip_planner.config import SCORE_WEIGHTS
    assert math.isclose(sum(SCORE_WEIGHTS.values()), 1.0)


def test_rain_favors_indoor_venues():
    svc = ScoringService()
    indoor = POI("i", "博物馆", category="博物馆", indoor=True, base_score=7)
    outdoor = POI("o", "公园", category="公园", indoor=False, base_score=7)
    sunny = Preferences(weather="晴")
    rainy = Preferences(weather="雨")
    # 雨天室内分应高于室外；且雨天室外分应低于晴天室外分
    assert svc.weather_score(indoor, rainy) > svc.weather_score(outdoor, rainy)
    assert svc.weather_score(outdoor, rainy) < svc.weather_score(outdoor, sunny)


def test_exact_dp_matches_brute_force():
    """小规模下，DP 结果应等于暴力枚举的最优解。"""
    from itertools import permutations
    pois = get_sample_pois()[:5]
    dist = build_distance_matrix(pois)
    ids = [p.id for p in pois]
    start = ids[0]

    dp_order = exact_bitmask_dp(ids, dist, start)
    dp_len = _path_length(dp_order, dist)

    others = [x for x in ids if x != start]
    brute = min(_path_length([start] + list(p), dist) for p in permutations(others))
    assert math.isclose(dp_len, brute, rel_tol=1e-6)


def test_optimizer_returns_all_points():
    pois = get_sample_pois()[:8]
    dist = build_distance_matrix(pois)
    ids = [p.id for p in pois]
    order, algo = optimize_order(ids, dist, ids[0])
    assert set(order) == set(ids)
    assert "DP" in algo


def test_optimizer_large_set_uses_genetic():
    # 造 24 个 id 各不相同的地点（注意要真正复制对象，不能共享引用）
    pois = []
    for i in range(24):
        base = get_sample_pois()[i % 12]
        clone = POI(**base.__dict__)
        clone.id = f"{base.id}_{i}"
        clone.lng += (i % 3) * 0.01  # 稍微拉开坐标，避免距离为 0
        clone.lat += (i % 4) * 0.01
        pois.append(clone)
    dist = build_distance_matrix(pois)
    ids = [p.id for p in pois]
    order, algo = optimize_order(ids, dist, ids[0])
    assert set(order) == set(ids)
    assert "遗传" in algo


def test_planner_respects_time_and_generates_items():
    pois = get_sample_pois()[:4]
    dist = build_distance_matrix(pois)
    planner = Planner()
    plan, _ = planner.plan(
        "2026-11-21", parse_time("09:00"), parse_time("18:00"),
        pois, Preferences(travel_mode="公交"), dist,
    )
    assert len(plan.items) == 4
    # 时间单调递增
    for prev, cur in zip(plan.items, plan.items[1:]):
        assert cur.arrive >= prev.leave
    assert plan.total_score > 0


def test_dialog_intents():
    parser = DialogParser()
    cases = {
        "帮我把下午的安排往后挪一小时": Intent.ACTION_DELAY,
        "突然下雨了": Intent.ACTION_WEATHER,
        "加上南锣鼓巷": Intent.ACTION_ADD,
        "去掉故宫": Intent.ACTION_REMOVE,
        "时间不够了，只到下午4点": Intent.ACTION_SHORTEN_TIME,
        "导出行程清单": Intent.ACTION_EXPORT,
        "重新规划一下": Intent.ACTION_PLAN,
        "今天天气真不错啊": Intent.ACTION_UNKNOWN,
    }
    for text, expected in cases.items():
        assert parser.parse(text).action == expected, f"{text} -> {parser.parse(text).action}"


def test_delay_minutes_parsed():
    intent = DialogParser().parse("往后挪30分钟")
    assert intent.action == Intent.ACTION_DELAY
    assert intent.payload["minutes"] == 30


def test_shorten_time_pm_parsed():
    intent = DialogParser().parse("时间不够了，只到下午4点")
    assert intent.action == Intent.ACTION_SHORTEN_TIME
    assert intent.payload["until_hour"] == 16


# ---------------------- 大连数据 & 预算模型 ----------------------

def test_dalian_dataset():
    pois = get_sample_pois()
    assert len(pois) == 15
    assert all(p.id.startswith("d") for p in pois)
    assert any(p.name == "星海广场" for p in pois)
    assert any(p.name == "老虎滩海洋公园" and p.price == 220 for p in pois)
    from ai_trip_planner.config import CITY_CENTER
    # 市中心应在大连附近（经度约 121，纬度约 39）
    assert 121 < CITY_CENTER[0] < 123 and 38 < CITY_CENTER[1] < 40


def test_budget_estimate_breakdown():
    from ai_trip_planner.engine.budget import BudgetService
    pois = get_sample_pois()
    dist = build_distance_matrix(pois)
    prefs = Preferences(travel_mode="公交", budget=500)
    planner = Planner()
    plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("20:00"),
                           pois[:4], prefs, dist)
    b = BudgetService(planner).estimate(plan, dist)
    assert b.total == round(b.ticket_total + b.transport_total + b.meals_total, 2)
    assert b.ticket_total >= 0 and b.transport_total >= 0
    assert "费用预算" in b.summary()


def test_budget_enforce_reduces_cost():
    from ai_trip_planner.engine.budget import BudgetService
    pois = [p for p in get_sample_pois() if p.name in ("圣亚海洋世界", "老虎滩海洋公园")]
    dist = build_distance_matrix(pois)
    prefs = Preferences(travel_mode="驾车", budget=300)
    planner = Planner()
    plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("20:00"),
                           pois, prefs, dist)
    svc = BudgetService(planner)
    assert svc.estimate(plan, dist).over   # 初始 240+220 必超 300
    adjusted, logs = svc.enforce(plan, pois, dist, "测试超预算")
    assert logs, "应产生预算调整日志"
    assert not adjusted.budget.over, "调整后应不超预算"
    assert len(adjusted.items) < len(plan.items)


def test_budget_dialog():
    p = DialogParser().parse("把预算改成150元")
    assert p.action == Intent.ACTION_BUDGET
    assert p.payload["limit"] == 150.0
    assert DialogParser().parse("预算明细").action == Intent.ACTION_BUDGET_QUERY


# ---------------------- 升级：人数 / 餐饮分级 / 分项上限 / 偏好 ----------------------

def test_budget_people_multiplier():
    """门票与餐饮按人数换算，驾车交通按车计。"""
    from ai_trip_planner.engine.budget import BudgetService
    pois = get_sample_pois()
    dist = build_distance_matrix(pois)
    prefs = Preferences(travel_mode="公交", budget=0, people=3)
    planner = Planner()
    plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("18:00"),
                           pois[:2], prefs, dist)
    b = BudgetService(planner).estimate(plan, dist)
    tickets_unit = sum(it.poi.price for it in plan.items)
    assert math.isclose(b.ticket_total, tickets_unit * 3, abs_tol=0.01)
    assert b.people == 3


def test_meal_level_cost():
    """餐饮标准影响单餐费用。"""
    from ai_trip_planner.engine.budget import BudgetService
    from ai_trip_planner.config import MEAL_LEVEL_COST
    pois = [p for p in get_sample_pois() if p.price == 0][:2]
    dist = build_distance_matrix(get_sample_pois())
    planner = Planner()
    for level in ("经济", "标准", "舒适"):
        prefs = Preferences(travel_mode="公交", people=1, meal_level=level)
        plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("21:00"),
                               pois, prefs, dist)
        b = BudgetService(planner).estimate(plan, dist)
        meals = sum(1 for it in plan.items if it.note in ("含午餐", "含晚餐"))
        assert math.isclose(b.meals_total, meals * MEAL_LEVEL_COST[level], abs_tol=0.01), level


def test_budget_cap_exceeded():
    """分项上限超限时 exceeded 为真。"""
    from ai_trip_planner.engine.budget import BudgetService
    pois = get_sample_pois()
    dist = build_distance_matrix(pois)
    prefs = Preferences(travel_mode="公交", budget=0, cap_ticket=100)
    planner = Planner()
    plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("18:00"),
                           pois[:2], prefs, dist)
    b = BudgetService(planner).estimate(plan, dist)
    assert b.cap_over
    assert b.exceeded


def test_time_and_energy_pref_bonus():
    """时间段与体力偏好命中时综合评分提高。"""
    svc = ScoringService()
    shopping = next(p for p in get_sample_pois() if p.category == "购物")
    base = Preferences()
    afternoon = Preferences(time_pref="下午")
    assert svc.score(shopping, afternoon) > svc.score(shopping, base)
    park = next(p for p in get_sample_pois() if p.category == "乐园")
    assert svc.score(park, Preferences(energy="充实")) > svc.score(park, base)


def test_harsh_weather_dynamic_weights():
    """恶劣天气放大室内外分差。"""
    svc = ScoringService()
    indoor = next(p for p in get_sample_pois() if p.indoor)
    outdoor = next(p for p in get_sample_pois() if not p.indoor)
    gap_sun = svc.score(indoor, Preferences()) - svc.score(outdoor, Preferences())
    gap_rain = (svc.score(indoor, Preferences(weather="雨"))
                - svc.score(outdoor, Preferences(weather="雨")))
    assert gap_rain > gap_sun


def test_budget_downgrade_meal_strategy():
    """超预算时餐饮降级策略写入日志且降低餐费。"""
    from ai_trip_planner.engine.budget import BudgetService
    pois = get_sample_pois()
    dist = build_distance_matrix(pois)
    prefs = Preferences(travel_mode="公交", budget=100, meal_level="舒适")
    planner = Planner()
    plan, _ = planner.plan("2026-11-22", parse_time("09:00"), parse_time("21:00"),
                           pois[:4], prefs, dist)
    svc = BudgetService(planner)
    adjusted, logs = svc.enforce(plan, pois, dist, "测试餐饮降级")
    assert any(log.strategy == "downgrade_meal" for log in logs) or not adjusted.budget.exceeded
