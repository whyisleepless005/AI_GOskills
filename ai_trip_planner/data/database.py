# -*- coding: utf-8 -*-
"""
database.py —— 数据层：SQLite 持久化

系统的"记忆"。用 Python 标准库 sqlite3，免安装。
负责存：用户偏好、地点、行程、调整日志。
所有 SQL 都封装在这里，上层只调用方法，不直接碰 SQL —— 这就是"数据访问层"。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from ..config import DB_PATH
from ..models import Preferences


class Database:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_schema()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS preferences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    liked_categories TEXT NOT NULL DEFAULT '[]',
                    disliked_categories TEXT NOT NULL DEFAULT '[]',
                    budget REAL NOT NULL DEFAULT 0,
                    travel_mode TEXT NOT NULL DEFAULT '公交'
                );

                CREATE TABLE IF NOT EXISTS pois (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    address TEXT,
                    lng REAL,
                    lat REAL,
                    category TEXT,
                    base_score REAL,
                    indoor INTEGER,
                    visit_minutes INTEGER,
                    price REAL
                );

                CREATE TABLE IF NOT EXISTS trips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    total_score REAL,
                    created_at TEXT DEFAULT (datetime('now','localtime'))
                );

                CREATE TABLE IF NOT EXISTS adjustment_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id INTEGER,
                    timestamp TEXT,
                    reason TEXT,
                    strategy TEXT,
                    detail TEXT,
                    success INTEGER
                );
                """
            )
            # 默认偏好行
            c.execute(
                "INSERT OR IGNORE INTO preferences (id) VALUES (1)"
            )

    # ---------------------- 偏好 ----------------------
    def save_preferences(self, prefs: Preferences) -> None:
        with self._conn() as c:
            c.execute(
                """UPDATE preferences SET
                   liked_categories=?, disliked_categories=?, budget=?, travel_mode=?
                   WHERE id=1""",
                (json.dumps(prefs.liked_categories, ensure_ascii=False),
                 json.dumps(prefs.disliked_categories, ensure_ascii=False),
                 prefs.budget, prefs.travel_mode),
            )

    def load_preferences(self) -> Preferences:
        with self._conn() as c:
            row = c.execute("SELECT * FROM preferences WHERE id=1").fetchone()
        if not row:
            return Preferences()
        return Preferences(
            liked_categories=json.loads(row["liked_categories"]),
            disliked_categories=json.loads(row["disliked_categories"]),
            budget=row["budget"],
            travel_mode=row["travel_mode"],
        )

    # ---------------------- 地点 ----------------------
    def save_poi(self, poi: Any) -> None:
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO pois
                   (id,name,address,lng,lat,category,base_score,indoor,visit_minutes,price)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (poi.id, poi.name, poi.address, poi.lng, poi.lat, poi.category,
                 poi.base_score, int(poi.indoor), poi.visit_minutes, poi.price),
            )

    def load_pois(self) -> List[Dict[str, Any]]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM pois").fetchall()]

    # ---------------------- 行程 ----------------------
    def save_trip(self, plan: Any) -> int:
        plan_json = pack_plan(plan)
        with self._conn() as c:
            cur = c.execute(
                """INSERT INTO trips (date,start_time,end_time,plan_json,total_score)
                   VALUES (?,?,?,?,?)""",
                (plan.date, plan.start_time.isoformat(), plan.end_time.isoformat(),
                 plan_json, plan.total_score),
            )
            return int(cur.lastrowid)

    def load_trips(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT id,date,start_time,end_time,total_score,created_at "
                "FROM trips ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()]

    def load_trip(self, trip_id: int) -> Optional[Any]:
        with self._conn() as c:
            row = c.execute(
                "SELECT plan_json FROM trips WHERE id=?", (trip_id,)
            ).fetchone()
        return unpack_plan(row["plan_json"]) if row else None

    # ---------------------- 调整日志 ----------------------
    def save_adjustment_log(self, trip_id: Optional[int], log: Any) -> None:
        with self._conn() as c:
            c.execute(
                """INSERT INTO adjustment_logs
                   (trip_id,timestamp,reason,strategy,detail,success)
                   VALUES (?,?,?,?,?,?)""",
                (trip_id, log.timestamp.isoformat(), log.reason, log.strategy,
                 str(log), int(log.success)),
            )

    def load_adjustment_logs(self, trip_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._conn() as c:
            if trip_id is None:
                rows = c.execute(
                    "SELECT * FROM adjustment_logs ORDER BY id DESC"
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM adjustment_logs WHERE trip_id=? ORDER BY id DESC",
                    (trip_id,),
                ).fetchall()
            return [dict(r) for r in rows]


# --- 行程对象的序列化助手（TripPlan 不能整体 JSON 化，手工处理 datetime/POI） ---
def pack_plan(plan: Any) -> str:
    data = {
        "date": plan.date,
        "start_time": plan.start_time.isoformat(),
        "end_time": plan.end_time.isoformat(),
        "total_score": plan.total_score,
        "total_travel": plan.total_travel,
        "buffer": getattr(plan, "buffer", 10),
        "stay_scale": getattr(plan, "stay_scale", 1.0),
        "budget": plan.budget.to_dict(),
        "prefs": {
            "liked_categories": plan.prefs.liked_categories,
            "disliked_categories": plan.prefs.disliked_categories,
            "budget": plan.prefs.budget,
            "travel_mode": plan.prefs.travel_mode,
            "weather": plan.prefs.weather,
        },
        "items": [
            {
                "poi": it.poi.__dict__,
                "arrive": it.arrive.isoformat(),
                "leave": it.leave.isoformat(),
                "travel_minutes": it.travel_minutes,
                "score": it.score,
                "note": it.note,
            }
            for it in plan.items
        ],
    }
    return json.dumps(data, ensure_ascii=False)


def unpack_plan(plan_json: str) -> Any:
    from datetime import datetime
    from ..models import POI, Budget, Preferences, ScheduleItem, TripPlan

    d = json.loads(plan_json)
    prefs = Preferences(**d["prefs"])
    bd = d.get("budget", {})
    budget = Budget(
        tickets=[tuple(x) for x in bd.get("tickets", [])],
        transport=[tuple(x) for x in bd.get("transport", [])],
        meals=[tuple(x) for x in bd.get("meals", [])],
        limit=bd.get("limit", 0.0),
    )
    items = []
    for it in d["items"]:
        items.append(ScheduleItem(
            poi=POI(**it["poi"]),
            arrive=datetime.fromisoformat(it["arrive"]),
            leave=datetime.fromisoformat(it["leave"]),
            travel_minutes=it["travel_minutes"],
            score=it["score"],
            note=it["note"],
        ))
    plan = TripPlan(
        date=d["date"],
        start_time=datetime.fromisoformat(d["start_time"]),
        end_time=datetime.fromisoformat(d["end_time"]),
        items=items,
        prefs=prefs,
        total_score=d["total_score"],
        total_travel=d["total_travel"],
        buffer=d.get("buffer", 10),
        stay_scale=d.get("stay_scale", 1.0),
        budget=budget,
    )
    return plan
