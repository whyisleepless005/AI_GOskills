# -*- coding: utf-8 -*-
"""
exporter.py —— 导出分享

一键导出行程清单（Markdown / 纯文本），手机上看、发给同行的人都方便。
"""

from __future__ import annotations

import os
from typing import List

from ..models import AdjustmentLog, TripPlan, fmt


def to_text(plan: TripPlan, logs: List[AdjustmentLog] = None) -> str:
    """导出纯文本行程单。"""
    return plan.summary()


def to_markdown(plan: TripPlan, logs: List[AdjustmentLog] = None) -> str:
    """导出 Markdown 行程单（含调整记录）。"""
    lines = [
        f"# {plan.date} 一日行程",
        "",
        f"- 出行方式：{plan.prefs.travel_mode}",
        f"- 时间：{fmt(plan.start_time)} — {fmt(plan.end_time)}",
        f"- 总路程：约 {plan.total_travel} 分钟",
        f"- 总评分：{plan.total_score:.1f}",
        "",
        "## 费用预算",
        "",
        f"- 门票：¥{plan.budget.ticket_total:.0f}",
        f"- 交通：¥{plan.budget.transport_total:.1f}",
        f"- 餐饮：¥{plan.budget.meals_total:.0f}",
        f"- **合计：¥{plan.budget.total:.1f}**" +
        (f"（预算 ¥{plan.budget.limit:.0f}，" +
         (f"超 ¥{abs(plan.budget.remaining):.1f}）" if plan.budget.over else f"剩余 ¥{plan.budget.remaining:.1f}）")
         if plan.budget.limit > 0 else ""),
        "",
        "## 行程安排",
        "",
        "| 时间 | 地点 | 停留 | 路程 | 评分 | 备注 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for it in plan.items:
        lines.append(
            f"| {fmt(it.arrive)}–{fmt(it.leave)} | {it.poi.name} | "
            f"{it.stay_minutes} 分钟 | {it.travel_minutes} 分钟 | "
            f"{it.score:.1f} | {it.note} |"
        )
    if logs:
        lines += ["", "## 调整记录", ""]
        for log in logs:
            lines += [f"- **{log.strategy}**（{log.reason}）：{log.after}", ""]
    return "\n".join(lines)


def export_file(plan: TripPlan, path: str,
                logs: List[AdjustmentLog] = None, fmt_type: str = "md") -> str:
    """把行程写到文件，返回文件路径。"""
    content = to_markdown(plan, logs) if fmt_type == "md" else to_text(plan, logs)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path
