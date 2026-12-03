# -*- coding: utf-8 -*-
"""
demo.py —— 命令行演示

不用图形界面也能跑通完整流程：规划 -> 对话调整 -> 保存 -> 导出。
运行： python -m ai_trip_planner.demo
"""

from __future__ import annotations

import os
import tempfile

from .app_controller import AppController
from .config import DB_PATH
from .models import Preferences


def main() -> None:
    # 用临时数据库，避免污染真实数据
    tmp_db = os.path.join(tempfile.gettempdir(), "trip_planner_demo.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    app = AppController(db_path=tmp_db, online=False)
    prefs = Preferences(travel_mode="公交", weather="晴", liked_categories=["博物馆"])

    print("\n" + "=" * 60)
    print("【第 1 步】生成初始行程")
    print("=" * 60)
    plan = app.new_plan("2026-11-21", "09:00", "18:00",
                        poi_ids=None, prefs=prefs)
    print(plan.summary())
    print(f"\n（排序算法：{app.last_algo}）")

    # 对话测试
    demos = [
        "帮我把下午的安排往后挪一小时",
        "突然下雨了",
        "加上南锣鼓巷",
        "去掉景山公园",
        "时间不够了，只到下午4点",
    ]
    for sentence in demos:
        print("\n" + "=" * 60)
        print(f"【对话】{sentence}")
        print("=" * 60)
        print(app.chat(sentence))

    print("\n" + "=" * 60)
    print("【调整记录】")
    print("=" * 60)
    for log in app.current_logs:
        print(log)

    # 保存 & 导出
    tid = app.save_current()
    out = os.path.join(tempfile.gettempdir(), "行程单_demo.md")
    app.export(out, "md")
    print(f"\n已保存行程 #{tid}，已导出：{out}")


if __name__ == "__main__":
    main()
