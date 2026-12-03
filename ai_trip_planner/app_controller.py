# -*- coding: utf-8 -*-
"""
app_controller.py —— 应用主控制器（业务逻辑层的总编排）

把数据层、算法层、服务层串起来，给界面（或命令行）提供一组简单方法：
  new_plan() / chat() / export() ...
界面只跟控制器打交道，不关心内部怎么实现 —— 这就是"层间低耦合"。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .config import DB_PATH
from .data.database import Database
from .data.offline_data import get_sample_pois
from .engine.adjuster import Adjuster
from .engine.budget import BudgetService
from .engine.planner import Planner
from .engine.scoring import ScoringService
from .export import exporter
from .models import (POI, AdjustmentLog, Preferences, TripPlan, parse_time)
from .services.dialog import DialogParser, Intent
from .services.map_service import MapService


class AppController:
    def __init__(self, db_path: str = DB_PATH, online: bool = True):
        self.db = Database(db_path)
        self.map = MapService(online=online)
        self.scoring = ScoringService()
        self.planner = Planner(self.scoring)
        # 有 Key 且联网时，排时间轴的每一段路都用高德真实路径耗时；
        # travel_fn 内部自带降级，请求失败会退回"距离/速度"估算。
        self.planner.travel_fn = self.map.travel_minutes if self.map.online else None
        self.adjuster = Adjuster(self.planner)
        self.budget_service = BudgetService(self.planner)
        # 有 Key 且联网时，预算里的交通费优先用高德真实票价
        # （公交=transits[0].cost，打车=taxi_cost），失败自动退回里程估算。
        if self.map.online:
            self.budget_service.fare_fn = self.map.leg_fare
        self.dialog = DialogParser()
        self.pois: List[POI] = self._load_pois()
        self.current_plan: Optional[TripPlan] = None
        self.current_logs: List[AdjustmentLog] = []
        self.last_algo: str = ""

    def live_weather(self) -> Optional[dict]:
        """
        高德实时天气（含缓存）。返回如 {"weather": "多云", "temperature": "3", ...}；
        同时把高德天气词映射为程序内的 晴/阴/雨/雪 存在 "category" 里。
        离线或请求失败返回 None。
        """
        info = self.map.get_weather()
        if info:
            info = dict(info)
            info["category"] = self.map.weather_category(info.get("weather", ""))
        return info

    def _load_pois(self) -> List[POI]:
        """优先从数据库读地点；没有或数据集版本过旧就导入最新离线示例。"""
        from .models import POI as P
        sample = get_sample_pois()
        sample_ids = {p.id for p in sample}
        rows = self.db.load_pois()
        # 只有当数据库里的地点与当前数据集一致时才沿用，否则（比如从北京版
        # 升级到大连版）用最新数据覆盖，避免混用旧数据。
        if rows and {r["id"] for r in rows} == sample_ids:
            return [P(
                id=r["id"], name=r["name"], address=r["address"] or "",
                lng=r["lng"], lat=r["lat"], category=r["category"] or "通用",
                base_score=r["base_score"], indoor=bool(r["indoor"]),
                visit_minutes=r["visit_minutes"], price=r["price"],
            ) for r in rows]
        for p in sample:
            self.db.save_poi(p)
        return sample

    # ---------------------- 规划 ----------------------
    def new_plan(self, date: str, start: str, end: str,
                 poi_ids: Optional[List[str]] = None,
                 prefs: Optional[Preferences] = None) -> TripPlan:
        """创建一份新行程。"""
        selected = [p for p in self.pois
                    if poi_ids is None or p.id in poi_ids]
        if not selected:
            raise ValueError("请至少选择一个地点")
        prefs = prefs or self.db.load_preferences()
        start_dt = parse_time(start, date)
        end_dt = parse_time(end, date)
        # 处理跨午夜（如 22:00-02:00）
        if end_dt <= start_dt:
            end_dt += timedelta(days=1)

        dist = self.map.distance_matrix(selected, prefs.travel_mode)
        self.current_plan, self.last_algo = self.planner.plan(
            date, start_dt, end_dt, selected, prefs, dist
        )
        self.current_logs = []
        # 若首版就超时，自动调整一次
        if self.planner.is_over_time(self.current_plan):
            self.current_plan, tlogs = self.adjuster.adjust_over_time(
                self.current_plan, selected, dist, reason="初始规划超时"
            )
            self.current_logs.extend(tlogs)
        # 挂预算明细，若超预算则分级削减
        self.current_plan, blog = self.budget_service.enforce(
            self.current_plan, selected, dist, reason="初始规划超预算"
        )
        self.current_logs.extend(blog)
        return self.current_plan

    def _current_pois(self) -> List[POI]:
        """当前行程里实际存在的地点（调整删点后以此为准，不用全量地点）。"""
        if self.current_plan and self.current_plan.items:
            return [it.poi for it in self.current_plan.items]
        return list(self.pois)

    def _replan(self, pois: List[POI], prefs: Preferences,
                reason: str = "重新规划"):
        """重排并保证不超时：先排，超时就交给调整引擎逐级放宽。"""
        dist = self.map.distance_matrix(self.pois, prefs.travel_mode)
        cur = self.current_plan
        plan, _algo = self.planner.plan(
            cur.date, cur.start_time, cur.end_time, pois, prefs, dist,
            buffer=getattr(cur, "buffer", 10),
            stay_scale=getattr(cur, "stay_scale", 1.0),
        )
        if self.planner.is_over_time(plan):
            plan, logs = self.adjuster.adjust_over_time(plan, pois, dist, reason)
            self.current_logs.extend(logs)
        # 预算约束
        plan, blog = self.budget_service.enforce(plan, pois, dist, reason + "/预算")
        self.current_logs.extend(blog)
        return plan

    # ---------------------- 对话 ----------------------
    def chat(self, text: str) -> str:
        """处理一句自然语言指令，返回给用户的回复。"""
        if self.current_plan is None:
            return "请先规划一份行程，再跟我对话哦。"
        intent = self.dialog.parse(text)
        prefs = self.current_plan.prefs
        active_pois = self._current_pois()
        dist = self.map.distance_matrix(self.pois, prefs.travel_mode)

        a = intent.action
        if a == Intent.ACTION_DELAY:
            minutes = intent.payload["minutes"]
            self.current_plan.start_time += timedelta(minutes=minutes)
            self.current_plan.end_time += timedelta(minutes=minutes)
            self.current_plan = self._replan(active_pois, prefs, "整体后移")
            self.current_logs.append(AdjustmentLog(
                datetime.now(), f"整体后移 {minutes} 分钟", "delay",
                "", self.adjuster._brief(self.current_plan), True,
            ))
            return f"好的，已把整体行程往后挪了 {minutes} 分钟，并重新排好：\n{self.current_plan.summary()}"

        if a == Intent.ACTION_ADD:
            kw = intent.payload["keyword"]
            found = self._find_poi(kw)
            if not found:
                return f"没找到叫“{kw}”的地点，换个名字试试（可输入地点 id）。"
            if any(it.poi.id == found.id for it in self.current_plan.items):
                return f"“{found.name}”已经在行程里啦。"
            self.current_plan, logs = self.adjuster.adjust_add_poi(
                self.current_plan, found, active_pois, dist, reason=f"新增 {found.name}"
            )
            self.current_logs.extend(logs)
            active_after = [it.poi for it in self.current_plan.items]
            self.current_plan, blog = self.budget_service.enforce(
                self.current_plan, active_after, dist, reason="新增后超预算"
            )
            self.current_logs.extend(blog)
            kept = any(it.poi.id == found.id for it in self.current_plan.items)
            head = (f"已加入“{found.name}”并重排：" if kept else
                    f"“{found.name}”分数/时间不划算，为保证当天走得完，最终没有排进去。当前行程：")
            return head + "\n" + self.current_plan.summary()

        if a == Intent.ACTION_REMOVE:
            kw = intent.payload["keyword"]
            found = self._find_poi(kw)
            if not found:
                return f"没找到“{kw}”，换个说法试试。"
            self.current_plan, logs = self.adjuster.adjust_remove_poi(
                self.current_plan, found.id, active_pois, dist, reason=f"删除 {found.name}"
            )
            self.current_logs.extend(logs)
            active_after = [it.poi for it in self.current_plan.items]
            self.current_plan, blog = self.budget_service.enforce(
                self.current_plan, active_after, dist, reason="删除后核对预算"
            )
            self.current_logs.extend(blog)
            return f"已移除“{found.name}”：\n{self.current_plan.summary()}"

        if a == Intent.ACTION_WEATHER:
            new_weather = intent.payload["weather"]
            prefs.weather = new_weather
            self.current_plan = self._replan(active_pois, prefs, f"天气变为{new_weather}")
            self.current_logs.append(AdjustmentLog(
                datetime.now(), f"天气变为{new_weather}", "weather_replan",
                "", self.adjuster._brief(self.current_plan), True,
            ))
            return f"已按{new_weather}天重新评估地点并排好：\n{self.current_plan.summary()}"

        if a == Intent.ACTION_SHORTEN_TIME:
            hour = intent.payload.get("until_hour")
            if hour:
                new_end = self.current_plan.start_time.replace(
                    hour=hour, minute=0, second=0, microsecond=0
                )
                if new_end <= self.current_plan.start_time:
                    new_end += timedelta(days=1)
                self.current_plan.end_time = new_end
            else:
                self.current_plan.end_time -= timedelta(hours=2)
            self.current_plan = self._replan(active_pois, prefs, "可用时间变少")
            return f"时间变少后已重新压缩行程：\n{self.current_plan.summary()}"

        if a == Intent.ACTION_BUDGET:
            limit = float(intent.payload["limit"])
            prefs.budget = limit
            self.update_prefs(budget=limit)
            self.current_plan = self._replan(active_pois, prefs, "调整预算上限")
            b = self.current_plan.budget
            return (f"预算上限已设为 ¥{limit:.0f}，按新预算重新安排：\n"
                    f"{self.current_plan.summary()}")

        if a == Intent.ACTION_BUDGET_QUERY:
            self.budget_service.attach(self.current_plan, dist)
            return self.current_plan.budget.summary()

        if a == Intent.ACTION_EXPORT:
            return "好的，已导出（可在界面点“导出”按钮保存文件）。"

        if a == Intent.ACTION_PLAN:
            self.current_plan = self._replan(active_pois, prefs, "手动重排")
            return f"已重新规划：\n{self.current_plan.summary()}"

        return ("我没太听懂，可以试着说：'把行程往后挪一小时'、'加/删某个地点'、"
                "'下雨了'、'时间不够了'。")

    def _find_poi(self, keyword: str) -> Optional[POI]:
        kw = keyword.strip()
        for p in self.pois:
            if kw and (kw == p.id or kw in p.name or p.name in kw):
                return p
        return None

    # ---------------------- 持久化 & 导出 ----------------------
    def save_current(self) -> int:
        trip_id = self.db.save_trip(self.current_plan)
        for log in self.current_logs:
            self.db.save_adjustment_log(trip_id, log)
        return trip_id

    def export(self, path: str, fmt_type: str = "md") -> str:
        return exporter.export_file(self.current_plan, path, self.current_logs, fmt_type)

    def update_prefs(self, **kwargs) -> None:
        prefs = self.db.load_preferences()
        for k, v in kwargs.items():
            if hasattr(prefs, k):
                setattr(prefs, k, v)
        self.db.save_preferences(prefs)
        if self.current_plan:
            self.current_plan.prefs = prefs
