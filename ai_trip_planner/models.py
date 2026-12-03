# -*- coding: utf-8 -*-
"""
models.py —— 数据模型

用 Python 的 dataclass 定义系统里流转的核心"数据结构"。
把它们想成一张张表格的"行"，各层之间传的就是这些对象。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple


@dataclass
class POI:
    """一个地点（兴趣点）。"""
    id: str                          # 唯一标识
    name: str                        # 名称，如"故宫博物院"
    address: str = ""                # 地址
    lng: float = 0.0                 # 经度
    lat: float = 0.0                 # 纬度
    category: str = "通用"           # 类别：博物馆/美食/公园/购物/通用...
    base_score: float = 5.0          # 基础评分 0~10
    indoor: bool = False             # 是否室内（天气适宜度会用到）
    visit_minutes: int = 60          # 建议游玩时长（分钟）
    price: float = 0.0               # 门票/消费（用于预算）
    best_period: str = ""            # 最佳时段："上午"/"下午"（空则按类别推断）
    energy: str = ""                 # 体力强度："轻松"/"适中"/"充实"（空则按类别推断）

    def coords(self) -> Tuple[float, float]:
        return (self.lng, self.lat)


@dataclass
class Preferences:
    """用户偏好与本次出行的约束。"""
    liked_categories: List[str] = field(default_factory=list)   # 喜欢的类别
    disliked_categories: List[str] = field(default_factory=list)
    must_ids: List[str] = field(default_factory=list)  # 「必去」地点 id：加分且删点策略会保护
    budget: float = 0.0              # 预算（0 表示不限）
    travel_mode: str = "公交"        # 步行 / 公交 / 驾车
    weather: str = "晴"              # 当天天气：晴/雨/阴/雪/高温
    people: int = 1                  # 出行人数（门票/餐饮/公交按人计）
    meal_level: str = "标准"         # 餐饮标准：经济/标准/舒适
    time_pref: str = "均衡"          # 时间段偏好：均衡/上午/下午
    energy: str = "适中"             # 体力强度偏好：轻松/适中/充实
    cap_ticket: float = 0.0          # 门票分项上限（0=不限）
    cap_transport: float = 0.0       # 交通分项上限（0=不限）
    cap_meal: float = 0.0            # 餐饮分项上限（0=不限）


@dataclass
class ScheduleItem:
    """时间轴上的一段安排（一个地点 + 到达它路上的耗时）。"""
    poi: POI
    arrive: datetime                 # 到达时间
    leave: datetime                  # 离开时间
    travel_minutes: int = 0          # 从上一个点到这里的路上耗时
    score: float = 0.0               # 该点综合评分
    note: str = ""                   # 备注（比如"含午餐"）

    @property
    def stay_minutes(self) -> int:
        return int((self.leave - self.arrive).total_seconds() // 60)


@dataclass
class TripPlan:
    """一份完整的一日行程。"""
    date: str                        # 出行日期 YYYY-MM-DD
    start_time: datetime             # 出发时间
    end_time: datetime               # 最晚结束时间
    items: List[ScheduleItem] = field(default_factory=list)
    prefs: Preferences = field(default_factory=Preferences)
    total_score: float = 0.0         # 行程总评分（各点评分之和）
    total_travel: int = 0            # 总路上耗时（分钟）
    # 调整状态：随行程传递，保证后续重排沿用已压缩的缓冲/停留，不被重置
    buffer: int = 10                 # 当前缓冲分钟数
    stay_scale: float = 1.0          # 当前停留缩放比例
    budget: "Budget" = field(default_factory=lambda: Budget())   # 费用预算明细

    def overlaps_time_window(self, window: Tuple[int, int]) -> List[ScheduleItem]:
        """找出与某个时间窗（分钟数表示）有交集的安排。"""
        result = []
        w_start, w_end = window
        for it in self.items:
            a = it.arrive.hour * 60 + it.arrive.minute
            l = it.leave.hour * 60 + it.leave.minute
            if a < w_end and l > w_start:
                result.append(it)
        return result

    def summary(self) -> str:
        """生成人类可读的行程摘要。"""
        lines = [f"=== {self.date} 行程（{self.prefs.travel_mode}）==="]
        lines.append(
            f"时间：{fmt(self.start_time)} —— {fmt(self.end_time)}  "
            f"总路程约 {self.total_travel} 分钟  总评分 {self.total_score:.1f}"
        )
        for i, it in enumerate(self.items, 1):
            extra = f"（路上 {it.travel_minutes} 分钟）" if it.travel_minutes else "（起点）"
            note = f"  [{it.note}]" if it.note else ""
            lines.append(
                f"{i}. {fmt(it.arrive)}–{fmt(it.leave)}  {it.poi.name}"
                f"  停留 {it.stay_minutes} 分钟{extra}  评分 {it.score:.1f}{note}"
            )
        lines.append(self.budget.summary())
        return "\n".join(lines)


@dataclass
class Budget:
    """预算明细：一次行程的费用拆解。"""
    tickets: List[Tuple[str, float]] = field(default_factory=list)   # (地点, 门票)
    transport: List[Tuple[str, float]] = field(default_factory=list) # (路段, 交通费)
    meals: List[Tuple[str, float]] = field(default_factory=list)     # (餐次, 餐费)
    limit: float = 0.0          # 预算上限（0=不限）
    people: int = 1             # 出行人数
    cap_ticket: float = 0.0     # 门票分项上限（0=不限）
    cap_transport: float = 0.0  # 交通分项上限（0=不限）
    cap_meal: float = 0.0       # 餐饮分项上限（0=不限）

    @property
    def ticket_total(self) -> float:
        return round(sum(v for _, v in self.tickets), 2)

    @property
    def transport_total(self) -> float:
        return round(sum(v for _, v in self.transport), 2)

    @property
    def meals_total(self) -> float:
        return round(sum(v for _, v in self.meals), 2)

    @property
    def total(self) -> float:
        return round(self.ticket_total + self.transport_total + self.meals_total, 2)

    @property
    def over(self) -> bool:
        return self.limit > 0 and self.total > self.limit

    @property
    def cap_over(self) -> bool:
        """任一分项是否超出其上限。"""
        return ((self.cap_ticket > 0 and self.ticket_total > self.cap_ticket)
                or (self.cap_transport > 0 and self.transport_total > self.cap_transport)
                or (self.cap_meal > 0 and self.meals_total > self.cap_meal))

    @property
    def exceeded(self) -> bool:
        """总预算或任一分项超限。"""
        return self.over or self.cap_over

    @property
    def remaining(self) -> float:
        return round(self.limit - self.total, 2) if self.limit > 0 else 0.0

    def summary(self) -> str:
        """人类可读的预算明细。"""
        lines = ["--- 费用预算 ---"]
        for name, cost in self.tickets:
            lines.append(f"  门票  {name}: ¥{cost:.0f}")
        for seg, cost in self.transport:
            lines.append(f"  交通  {seg}: ¥{cost:.1f}")
        for meal, cost in self.meals:
            lines.append(f"  餐饮  {meal}: ¥{cost:.0f}")
        lines.append(f"  合计 ¥{self.total:.1f}（门票 ¥{self.ticket_total:.0f} + "
                     f"交通 ¥{self.transport_total:.1f} + 餐饮 ¥{self.meals_total:.0f}）")
        if self.limit > 0:
            flag = f"超出 ¥{abs(self.remaining):.1f}" if self.over else f"剩余 ¥{self.remaining:.1f}"
            lines.append(f"  预算上限 ¥{self.limit:.0f} · {flag}")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "tickets": self.tickets, "transport": self.transport, "meals": self.meals,
            "limit": self.limit, "total": self.total,
        }


@dataclass
class AdjustmentLog:
    """一次行程调整的日志（记下"为什么改了"）。"""
    timestamp: datetime
    reason: str                      # 触发原因，如"下雨了"
    strategy: str                    # 采用的策略
    before: str                      # 调整前简述
    after: str                       # 调整后简述
    success: bool = True

    def __str__(self) -> str:
        flag = "成功" if self.success else "失败"
        return (f"[{fmt(self.timestamp)}] {self.reason} -> 策略:{self.strategy} "
                f"({flag})\n  前: {self.before}\n  后: {self.after}")


def fmt(dt: Optional[datetime]) -> str:
    """把时间格式化成 HH:MM。"""
    return dt.strftime("%H:%M") if dt else "--:--"


def parse_time(s: str, base_date: str = "2000-01-01") -> datetime:
    """把 '09:00' 这样的字符串解析成 datetime。"""
    return datetime.strptime(f"{base_date} {s}", "%Y-%m-%d %H:%M")


def add_minutes(dt: datetime, minutes: int) -> datetime:
    """给时间加上若干分钟。"""
    return dt + timedelta(minutes=minutes)
