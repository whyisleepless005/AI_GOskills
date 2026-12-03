# -*- coding: utf-8 -*-
"""
ui/app.py —— Tkinter 桌面界面（简洁干净版）

表现层：只跟 AppController 打交道，不碰算法和数据库。
布局：顶部标题栏 + 左侧设置栏 + 右侧可视化时间轴 + 底部对话栏。
纯标准库实现，不依赖 ttkbootstrap 等第三方主题。
"""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import List

from ..app_controller import AppController
from ..config import DB_PATH
from ..models import Preferences, fmt

# ---------------------------------------------------------------------------
# 视觉规范：统一配色与字体，改这里即可换肤
# ---------------------------------------------------------------------------
# 复古网页风格（retro web）：旧纸底 + 硬边框 + 衬线字体，无圆角/无渐变
BG        = "#E8E3D3"   # 页面背景（旧纸米灰）
CARD      = "#FBF7E8"   # 卡片（纸黄）
PRIMARY   = "#24478F"   # 主色（旧式链接蓝）
PRIMARY_D = "#16305E"   # 主色（悬停）
INK       = "#231F1A"   # 主文字
MUTED     = "#6B6455"   # 次要文字
LINE      = "#9C937C"   # 边框 / 分割线
LINE_D    = "#6E6757"   # 边框（加深）
SOFT      = "#DED7BE"   # 主色浅底（旧纸加深）
STAR_BG   = "#F2E3B8"   # 评分徽章底
STAR_FG   = "#8B1A1A"   # 评分徽章字
MEAL_BG   = "#DDE6CE"   # 含餐标记底
MEAL_FG   = "#2F5B2F"   # 含餐标记字
DANGER    = "#8B1A1A"   # 强调 / 警示（砖红）
HEADER_BG = "#33302A"   # 顶部 Banner 底
HEADER_FG = "#F7E7A1"   # 顶部 Banner 主文字（旧黄）
HEADER_MUTED = "#BFB79E" # 顶部 Banner 次要文字

FONT = "SimSun"   # 中文衬线字体（复古感，Windows 自带）
F_TITLE = (FONT, 18, "bold")
F_SUB   = (FONT, 9)
F_H2    = (FONT, 12, "bold")
F_BODY  = (FONT, 11)
F_SMALL = (FONT, 9)
F_TIME  = (FONT, 10, "bold")
F_STAR  = (FONT, 9, "bold")


class TripPlannerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("行程助手 · AI 出行规划与行程调整")
        self.root.geometry("1180x760")
        self.root.minsize(1000, 640)
        self.root.configure(bg=BG)

        # 接入高德地图 API：有 Key 且联网时用真实路径耗时与实时天气；
        # MapService 内部自动降级——没网/没装 requests 时等同离线模式。
        self.controller = AppController(db_path=DB_PATH, online=True)
        self.check_vars = {}
        self._setup_style()
        self._build_ui()
        self._fetch_live_weather()

    # ------------------------------------------------------------------
    # 高德实时天气（后台线程拉取，避免阻塞界面）
    # ------------------------------------------------------------------
    def _fetch_live_weather(self) -> None:
        import threading
        def worker():
            try:
                info = self.controller.live_weather()
            except Exception:
                info = None
            self.root.after(0, lambda: self._apply_live_weather(info))
        threading.Thread(target=worker, daemon=True).start()

    def _apply_live_weather(self, info) -> None:
        if info:
            self.weather_var.set(info.get("category", "晴"))
            self.status_var.set(
                f"高德API已连接 · {info.get('city', '大连')}"
                f" {info.get('weather', '')} {info.get('temperature', '')}°C"
            )
        else:
            self.status_var.set("高德API未连接（已降级离线模式） · 请先设置并生成行程")

    # ------------------------------------------------------------------
    # 样式
    # ------------------------------------------------------------------
    def _setup_style(self) -> None:
        st = ttk.Style()
        try:
            st.theme_use("clam")   # clam 主题允许自定义背景色
        except tk.TclError:
            pass

        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=CARD)
        st.configure("TLabel", background=BG, foreground=INK, font=F_BODY)
        st.configure("Muted.TLabel", background=BG, foreground=MUTED, font=F_SMALL)
        st.configure("H2.TLabel", background=BG, foreground=INK, font=F_H2)

        # 主按钮
        st.configure("Accent.TButton", font=F_BODY, foreground="#FFF8D6",
                     background=PRIMARY, borderwidth=0, padding=(10, 8))
        st.map("Accent.TButton",
               background=[("active", PRIMARY_D), ("disabled", "#C9C2AC")])
        # 次要按钮
        st.configure("Ghost.TButton", font=F_BODY, foreground=INK,
                     background=CARD, borderwidth=1, padding=(8, 6))
        st.map("Ghost.TButton", background=[("active", SOFT)])
        # 输入框 / 下拉
        st.configure("TEntry", fieldbackground=CARD, bordercolor=LINE,
                     padding=5, font=F_BODY)
        st.configure("TCombobox", fieldbackground=CARD, bordercolor=LINE,
                     padding=4, font=F_BODY)
        st.configure("TCheckbutton", background=BG, font=F_BODY)
        st.map("TCheckbutton", background=[("active", BG)])

    # ------------------------------------------------------------------
    # 布局
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self._build_header()
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=(8, 8))
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_sidebar(body)
        self._build_timeline(body)
        self._build_chatbar()

    def _build_header(self) -> None:
        bar = tk.Frame(self.root, bg=HEADER_BG, height=66)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        tk.Frame(bar, bg=DANGER, height=3).pack(fill="x", side="bottom")

        # 左侧色块 logo（硬边方块，模拟老式站点图标）
        logo = tk.Canvas(bar, width=36, height=36, bg=DANGER, highlightthickness=1,
                         highlightbackground="#C05A5A")
        logo.create_text(18, 18, text="行", fill="#FBF3D0", font=(FONT, 16, "bold"))
        logo.pack(side="left", padx=(20, 12), pady=14)

        txt = tk.Frame(bar, bg=HEADER_BG)
        txt.pack(side="left", pady=12)
        tk.Label(txt, text="AI 出行规划与行程调整助手", bg=HEADER_BG, fg=HEADER_FG,
                 font=F_TITLE).pack(anchor="w")
        tk.Label(txt, text="输入地点与约束，自动排程；旅途中一句话即可动态调整",
                 bg=HEADER_BG, fg=HEADER_MUTED, font=F_SUB).pack(anchor="w", pady=(2, 0))

        self.status_var = tk.StringVar(value="就绪 · 请先设置并生成行程")
        tk.Label(bar, textvariable=self.status_var, bg=HEADER_BG, fg=STAR_BG,
                 font=F_SMALL).pack(side="right", padx=20)

    def _build_sidebar(self, parent: tk.Frame) -> None:
        side = tk.Frame(parent, bg=CARD, highlightthickness=1,
                        highlightbackground=LINE_D)
        side.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        side.columnconfigure(0, weight=1)

        pad = tk.Frame(side, bg=CARD)
        pad.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(pad, text="■ 行程设置", bg=CARD, fg=INK, font=F_H2).pack(anchor="w")
        tk.Label(pad, text="规划你的一日行程", bg=CARD, fg=MUTED,
                 font=F_SMALL).pack(anchor="w", pady=(2, 14))

        # ---- 时间与方式 ----
        form = tk.Frame(pad, bg=CARD)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        self.date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        self.start_var = tk.StringVar(value="09:00")
        self.end_var = tk.StringVar(value="18:00")
        self.mode_var = tk.StringVar(value="公交")
        self.weather_var = tk.StringVar(value="晴")

        r = 0
        tk.Label(form, text="出行日期", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=self.date_var, width=16).grid(row=r, column=1, sticky="e", pady=4); r += 1
        tk.Label(form, text="出发 / 结束", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        tt = tk.Frame(form, bg=CARD); tt.grid(row=r, column=1, sticky="e", pady=4)
        ttk.Entry(tt, textvariable=self.start_var, width=6).pack(side="left")
        tk.Label(tt, text=" — ", bg=CARD, fg=MUTED, font=F_SMALL).pack(side="left")
        ttk.Entry(tt, textvariable=self.end_var, width=6).pack(side="left"); r += 1
        tk.Label(form, text="出行方式", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        ttk.Combobox(form, textvariable=self.mode_var, values=["步行", "公交", "驾车"],
                     width=13, state="readonly").grid(row=r, column=1, sticky="e", pady=4); r += 1
        tk.Label(form, text="今日天气", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        ttk.Combobox(form, textvariable=self.weather_var,
                     values=["晴", "阴", "雨", "雪", "高温"],
                     width=13, state="readonly").grid(row=r, column=1, sticky="e", pady=4); r += 1
        # ---- 预算与偏好（升级） ----
        self.people_var = tk.StringVar(value="1")
        self.meal_var = tk.StringVar(value="标准")
        self.time_pref_var = tk.StringVar(value="均衡")
        self.energy_var = tk.StringVar(value="适中")
        tk.Label(form, text="人数 / 餐饮", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        pm = tk.Frame(form, bg=CARD); pm.grid(row=r, column=1, sticky="e", pady=4)
        ttk.Entry(pm, textvariable=self.people_var, width=4).pack(side="left")
        ttk.Combobox(pm, textvariable=self.meal_var, values=["经济", "标准", "舒适"],
                     width=7, state="readonly").pack(side="left", padx=(4, 0)); r += 1
        tk.Label(form, text="时段 / 体力", bg=CARD, fg=MUTED, font=F_SMALL).grid(row=r, column=0, sticky="w", pady=4)
        te = tk.Frame(form, bg=CARD); te.grid(row=r, column=1, sticky="e", pady=4)
        ttk.Combobox(te, textvariable=self.time_pref_var, values=["均衡", "上午", "下午"],
                     width=6, state="readonly").pack(side="left")
        ttk.Combobox(te, textvariable=self.energy_var, values=["轻松", "适中", "充实"],
                     width=6, state="readonly").pack(side="left", padx=(4, 0))

        # ---- 地点勾选（可滚动） ----
        tk.Frame(pad, bg=LINE, height=1).pack(fill="x", pady=16)
        head = tk.Frame(pad, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="想去的地方", bg=CARD, fg=INK, font=F_H2).pack(side="left")
        tk.Button(head, text="全选", bg=CARD, fg=PRIMARY, relief="flat", cursor="hand2",
                  font=F_SMALL, command=lambda: self._toggle_all(True)).pack(side="right")
        tk.Button(head, text="清空", bg=CARD, fg=MUTED, relief="flat", cursor="hand2",
                  font=F_SMALL, command=lambda: self._toggle_all(False)).pack(side="right", padx=6)

        list_wrap = tk.Frame(pad, bg=CARD)
        list_wrap.pack(fill="both", expand=True, pady=(8, 12))
        self.poi_canvas = tk.Canvas(list_wrap, bg=CARD, highlightthickness=0)
        sb = ttk.Scrollbar(list_wrap, orient="vertical", command=self.poi_canvas.yview)
        self.poi_list = tk.Frame(self.poi_canvas, bg=CARD)
        self.poi_list.bind("<Configure>",
                           lambda e: self.poi_canvas.configure(scrollregion=self.poi_canvas.bbox("all")))
        self.poi_canvas.create_window((0, 0), window=self.poi_list, anchor="nw")
        self.poi_canvas.configure(yscrollcommand=sb.set)
        self.poi_canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        for i, p in enumerate(self.controller.pois):
            v = tk.BooleanVar(value=True)
            self.check_vars[p.id] = v
            row = tk.Frame(self.poi_list, bg=CARD)
            row.pack(fill="x", pady=1)
            ttk.Checkbutton(row, text=f"{p.name}", variable=v).pack(side="left")
            tk.Label(row, text=p.category, bg=CARD, fg=MUTED, font=F_SMALL).pack(side="right")

        # ---- 操作按钮 ----
        ttk.Button(pad, text="生成行程", style="Accent.TButton",
                   command=self.on_plan).pack(fill="x", pady=(2, 8))
        ops = tk.Frame(pad, bg=CARD)
        ops.pack(fill="x")
        ttk.Button(ops, text="保存", style="Ghost.TButton",
                   command=self.on_save).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(ops, text="导出 Markdown", style="Ghost.TButton",
                   command=self.on_export).pack(side="left", expand=True, fill="x", padx=(4, 0))

    def _build_timeline(self, parent: tk.Frame) -> None:
        wrap = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        wrap.grid(row=0, column=1, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(1, weight=1)

        title = tk.Frame(wrap, bg=CARD)
        title.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 10))
        tk.Label(title, text="行程时间轴", bg=CARD, fg=INK, font=F_H2).pack(side="left")
        self.plan_meta = tk.Label(title, text="", bg=CARD, fg=MUTED, font=F_SMALL)
        self.plan_meta.pack(side="right")

        tk.Frame(wrap, bg=LINE, height=1).grid(row=0, column=0, sticky="sew")

        # 可滚动区域
        self.tl_canvas = tk.Canvas(wrap, bg=CARD, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tl_canvas.yview)
        self.tl_frame = tk.Frame(self.tl_canvas, bg=CARD)
        self.tl_frame.bind("<Configure>",
                           lambda e: self.tl_canvas.configure(scrollregion=self.tl_canvas.bbox("all")))
        self.tl_canvas.create_window((0, 0), window=self.tl_frame, anchor="nw", tags="inner")
        self.tl_canvas.configure(yscrollcommand=sb.set)
        self.tl_canvas.grid(row=1, column=0, sticky="nsew", padx=20, pady=14)
        sb.grid(row=1, column=1, sticky="ns", pady=14)
        # 宽度跟随容器
        self.tl_canvas.bind("<Configure>", self._on_canvas_resize)
        self._show_placeholder()

    def _build_chatbar(self) -> None:
        bar = tk.Frame(self.root, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        bar.pack(fill="x", padx=16, pady=(8, 14))

        inner = tk.Frame(bar, bg=CARD)
        inner.pack(fill="x", padx=16, pady=12)
        inner.columnconfigure(1, weight=1)

        tk.Label(inner, text="对话调整", bg=CARD, fg=INK, font=F_H2).grid(row=0, column=0, sticky="w")
        tk.Label(inner, text="用一句话调整行程，例如「把下午的安排往后挪一小时」",
                 bg=CARD, fg=MUTED, font=F_SMALL).grid(row=0, column=1, sticky="w", padx=12)

        self.chat_var = tk.StringVar()
        entry = ttk.Entry(inner, textvariable=self.chat_var, font=F_BODY)
        entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 8))
        entry.bind("<Return>", lambda e: self.on_chat())

        # 快捷指令
        chips = tk.Frame(inner, bg=CARD)
        chips.grid(row=2, column=0, columnspan=2, sticky="w")
        for label, cmd in [
            ("把行程往后挪一小时", "帮我把行程往后挪一小时"),
            ("下雨了", "突然下雨了"),
            ("时间不够了", "时间不够了只到下午4点"),
            ("查看调整记录", "__logs__"),
        ]:
            b = tk.Button(chips, text=label, bg=SOFT, fg=PRIMARY, relief="flat",
                          cursor="hand2", font=F_SMALL, padx=10, pady=3,
                          command=lambda c=cmd: self._quick(c))
            b.pack(side="left", padx=(0, 8))

        ttk.Button(inner, text="发送", style="Accent.TButton",
                   command=self.on_chat).grid(row=1, column=2, sticky="ew", padx=(10, 0), pady=(10, 8))

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _toggle_all(self, value: bool) -> None:
        for v in self.check_vars.values():
            v.set(value)

    def _quick(self, cmd: str) -> None:
        if cmd == "__logs__":
            self.on_logs()
            return
        self.chat_var.set(cmd)
        self.on_chat()

    def _apply_prefs(self) -> None:
        self.controller.update_prefs(travel_mode=self.mode_var.get())
        if self.controller.current_plan:
            p = self.controller.current_plan.prefs
            p.weather = self.weather_var.get()
            try:
                p.people = max(1, int(self.people_var.get() or 1))
            except ValueError:
                pass
            p.meal_level = self.meal_var.get()
            p.time_pref = self.time_pref_var.get()
            p.energy = self.energy_var.get()

    def on_plan(self) -> None:
        try:
            self._apply_prefs()
            ids = [pid for pid, v in self.check_vars.items() if v.get()]
            prefs = Preferences(travel_mode=self.mode_var.get(),
                                weather=self.weather_var.get(),
                                people=max(1, int(self.people_var.get() or 1)),
                                meal_level=self.meal_var.get(),
                                time_pref=self.time_pref_var.get(),
                                energy=self.energy_var.get())
            prefs.liked_categories = self.controller.db.load_preferences().liked_categories
            plan = self.controller.new_plan(
                self.date_var.get(), self.start_var.get(), self.end_var.get(),
                poi_ids=ids, prefs=prefs,
            )
            self._render_timeline(plan)
            self.status_var.set(f"已生成 {len(plan.items)} 站行程 · 评分 {plan.total_score:.1f}")
        except Exception as e:
            messagebox.showerror("出错啦", str(e))

    def on_chat(self) -> None:
        text = self.chat_var.get().strip()
        if not text:
            return
        if self.controller.current_plan:
            self.controller.current_plan.prefs.weather = self.weather_var.get()
        reply = self.controller.chat(text)
        self.chat_var.set("")
        if self.controller.current_plan:
            self._render_timeline(self.controller.current_plan)
        # 取回复第一行作为状态，完整内容写进时间轴顶部提示
        first = reply.strip().splitlines()[0]
        self.status_var.set(first[:40])
        self._set_timeline_note(reply)

    def on_save(self) -> None:
        if not self.controller.current_plan:
            messagebox.showinfo("提示", "请先生成行程")
            return
        tid = self.controller.save_current()
        self.status_var.set(f"已保存到本地数据库 #{tid}")

    def on_export(self) -> None:
        if not self.controller.current_plan:
            messagebox.showinfo("提示", "请先生成行程")
            return
        path = os.path.join(os.path.dirname(DB_PATH), "行程单.md")
        self.controller.export(path, "md")
        self.status_var.set("已导出行程单")
        messagebox.showinfo("已导出", f"行程单已导出到：\n{path}")

    def on_logs(self) -> None:
        logs = self.controller.current_logs
        if not logs:
            self._set_timeline_note("暂无调整记录。试着说「下雨了」或「把行程往后挪一小时」。")
            return
        self._set_timeline_note("\n\n".join(str(x) for x in logs))

    # ------------------------------------------------------------------
    # 时间轴渲染
    # ------------------------------------------------------------------
    def _on_canvas_resize(self, event) -> None:
        self.tl_canvas.itemconfig("inner", width=event.width)

    def _clear_timeline(self) -> None:
        for w in self.tl_frame.winfo_children():
            w.destroy()

    def _show_placeholder(self) -> None:
        self._clear_timeline()
        self.plan_meta.configure(text="")
        box = tk.Frame(self.tl_frame, bg=CARD)
        box.pack(pady=80)
        tk.Label(box, text="✦", bg=CARD, fg=PRIMARY, font=(FONT, 40)).pack()
        tk.Label(box, text="还没有行程", bg=CARD, fg=INK, font=F_H2).pack(pady=(12, 2))
        tk.Label(box, text="在左侧选好地点与时间，点击「生成行程」",
                 bg=CARD, fg=MUTED, font=F_BODY).pack()

    def _set_timeline_note(self, text: str) -> None:
        """在时间轴顶部插入一条提示（对话回复 / 调整记录）。"""
        for w in self.tl_frame.winfo_children():
            if getattr(w, "_is_note", False):
                w.destroy()
        note = tk.Frame(self.tl_frame, bg=SOFT, highlightthickness=0)
        note._is_note = True
        note.pack(fill="x", pady=(0, 12), padx=2)
        tk.Label(note, text=text, bg=SOFT, fg=PRIMARY, font=F_SMALL,
                 justify="left", wraplength=640, anchor="w").pack(fill="x", padx=12, pady=8)

    def _render_timeline(self, plan) -> None:
        self._clear_timeline()
        self.plan_meta.configure(
            text=f"{plan.date}   {fmt(plan.start_time)}–{fmt(plan.end_time)}   ·   "
                 f"{plan.prefs.travel_mode}   ·   共 {plan.total_travel} 分钟路程"
        )
        if not plan.items:
            self._show_placeholder()
            return

        for i, it in enumerate(plan.items):
            card = tk.Frame(self.tl_frame, bg=CARD, highlightthickness=1,
                            highlightbackground=LINE)
            card.pack(fill="x", pady=6, padx=2)

            # 左列：时间轴（圆点 + 连线）
            axis = tk.Frame(card, bg=CARD, width=34)
            axis.grid(row=0, column=0, sticky="ns", padx=(12, 6), pady=12)
            dot = tk.Canvas(axis, width=14, height=14, bg=CARD, highlightthickness=0)
            dot.create_oval(2, 2, 12, 12, fill=PRIMARY, outline="")
            dot.pack(anchor="n")
            if i < len(plan.items) - 1:
                tk.Frame(axis, bg=LINE, width=2).pack(fill="y", expand=True, pady=(2, 0))

            # 右列：内容
            info = tk.Frame(card, bg=CARD)
            info.grid(row=0, column=1, sticky="ew", pady=10)
            card.columnconfigure(1, weight=1)

            line1 = tk.Frame(info, bg=CARD)
            line1.pack(fill="x")
            tk.Label(line1, text=f"{fmt(it.arrive)} – {fmt(it.leave)}",
                     bg=CARD, fg=PRIMARY, font=F_TIME).pack(side="left")
            tk.Label(line1, text=f"★ {it.score:.1f}", bg=STAR_BG, fg=STAR_FG,
                     font=F_STAR, padx=6, pady=1).pack(side="right")

            tk.Label(info, text=it.poi.name, bg=CARD, fg=INK,
                     font=F_H2).pack(anchor="w", pady=(4, 2))

            meta = f"停留 {it.stay_minutes} 分钟"
            if it.travel_minutes:
                meta += f"  ·  路上 {it.travel_minutes} 分钟"
            line3 = tk.Frame(info, bg=CARD)
            line3.pack(fill="x")
            tk.Label(line3, text=meta, bg=CARD, fg=MUTED, font=F_SMALL).pack(side="left")
            if it.note:
                tk.Label(line3, text=it.note, bg=MEAL_BG, fg=MEAL_FG,
                         font=F_SMALL, padx=6, pady=1).pack(side="right")

        # 让内部 Frame 宽度跟随画布
        self.tl_frame.configure(width=self.tl_canvas.winfo_width())
        self.tl_canvas.itemconfig("inner", width=self.tl_canvas.winfo_width())


def main() -> None:
    root = tk.Tk()
    TripPlannerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
