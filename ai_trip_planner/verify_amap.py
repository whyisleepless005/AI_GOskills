# -*- coding: utf-8 -*-
"""真实高德 API 连通性验证（有网络时运行）。"""
import sys
sys.path.insert(0, ".")

from ai_trip_planner.config import AMAP_KEY
from ai_trip_planner.data.offline_data import get_sample_pois
from ai_trip_planner.models import Preferences
from ai_trip_planner.services.map_service import MapService

print("Key:", AMAP_KEY[:6] + "..." + AMAP_KEY[-4:], "online =", bool(AMAP_KEY))
svc = MapService(online=True)
pois = {p.name: p for p in get_sample_pois()}

a = pois["星海广场"]
b = pois["老虎滩海洋公园"]
print("坐标 星海广场:", (a.lng, a.lat))

for mode in ("驾车", "公交", "步行"):
    print(f"{mode} 星海广场->老虎滩: {svc.travel_minutes(a, b, mode)} 分钟")

w = svc.get_weather()
print("实时天气:", w, "类别:", MapService.weather_category(w["weather"]) if w else "-")

geo = svc.geocode("大连发现王国")
print("地理编码 发现王国:", geo)

sr = svc.search_poi("博物馆", "大连")
print("POI搜索 博物馆:", [p.name for p in sr][:5])

# 完整规划链路（真实耗时排时间轴）
from ai_trip_planner.app_controller import AppController
ctrl = AppController(online=True)
sel = ["d01", "d02", "d04"]   # 星海广场/圣亚/棒棰岛
plan, algo = None, ""
ctrl.current_plan, algo = None, ""
p = ctrl.new_plan("2026-11-22", "09:00", "18:00", poi_ids=sel,
                  prefs=Preferences(travel_mode="驾车"))
print("规划完成, 算法:", ctrl.last_algo)
for it in p.items:
    print(f"  {it.arrive.strftime('%H:%M')}-{it.leave.strftime('%H:%M')} "
          f"{it.poi.name} 路上{it.travel_minutes}分")
