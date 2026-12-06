# -*- coding: utf-8 -*-
"""
AI 行情分析工具 — 图形界面入口。

两个功能页：
  1. 单次分析：读 K 线 + 算指标 + 交给 DeepSeek 联网判断方向
  2. 预测回测：用历史 K 线检验 AI 判断的准确率
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
from datetime import datetime

import tkinter as tk
from tkinter import messagebox, ttk

import analyzer
import backtest
import deepseek_api
import market
import tracking

APP_TITLE = "AI 行情分析工具 — DeepSeek 联网版"
APP_VERSION = "1.2"

SYMBOL_PRESETS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
INTERVAL_PRESETS = ["15m", "30m", "1h", "2h", "4h", "1d"]


def get_base_dir() -> str:
    """打包成 exe 后，配置文件放在 exe 同目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_base_dir()
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")
TRACKING_PATH = os.path.join(BASE_DIR, "tracking.json")

DEFAULT_CONFIG = {
    "deepseek_api_key": "",
    "deepseek_base_url": "https://api.deepseek.com",
    "deepseek_model": "deepseek-flash",
    "proxy": "http://127.0.0.1:7897",
    "symbol": "ETHUSDT",
    "interval": "1h",
    "kline_limit": 200,
    "prompt_klines": 60,
    "max_tokens": 6000,
    "timeout_seconds": 180,
    "enable_web_search": True,
    "bt_samples": 20,
    "bt_horizon": 4,
    "bt_leverage": 3,
    "tracking_enabled": True,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            # utf-8-sig 兼容带 BOM 的文件（有些编辑器/脚本会写入 BOM）
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                cfg.update(json.load(f))
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.cfg = load_config()
        self.msg_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.running = False

        self._build_ui()
        self._pump_queue()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- 界面 ----------

    def _build_ui(self) -> None:
        self.root.title(f"{APP_TITLE}  v{APP_VERSION}")
        self._apply_dpi_geometry()
        self.root.minsize(820, 620)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 14, "bold"))
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Go.TButton", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Stop.TButton", font=("Microsoft YaHei UI", 11))
        style.configure("Treeview", font=("Microsoft YaHei UI", 9), rowheight=24)

        # 顶部标题
        header = ttk.Frame(self.root, padding=(14, 12, 14, 4))
        header.pack(fill="x")
        ttk.Label(header, text="AI 行情分析工具", style="Title.TLabel").pack(side="left")
        ttk.Label(
            header,
            text="K线 + 技术指标 + 联网新闻  →  DeepSeek 判断方向",
            style="Hint.TLabel",
        ).pack(side="left", padx=(12, 0), pady=(6, 0))

        # 标签页
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=14, pady=(6, 4))

        self.tab_analyze = ttk.Frame(self.notebook)
        self.tab_backtest = ttk.Frame(self.notebook)
        self.tab_tracking = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_analyze, text="  单次分析  ")
        self.notebook.add(self.tab_backtest, text="  预测回测  ")
        self.notebook.add(self.tab_tracking, text="  前瞻追踪  ")

        self._build_analyze_tab(self.tab_analyze)
        self._build_backtest_tab(self.tab_backtest)
        self._build_tracking_tab(self.tab_tracking)

        # 状态栏
        status_frame = ttk.Frame(self.root, padding=(14, 2, 14, 8))
        status_frame.pack(fill="x")
        self.var_status = tk.StringVar(value="就绪")
        ttk.Label(status_frame, textvariable=self.var_status, style="Hint.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(status_frame, mode="indeterminate", length=180)
        self.progress.pack(side="right")

    # ---------- 单次分析页 ----------

    def _build_analyze_tab(self, parent: ttk.Frame) -> None:
        cfg_frame = ttk.LabelFrame(parent, text=" 配置 ", padding=10)
        cfg_frame.pack(fill="x", padx=8, pady=(8, 4))

        # 第一行：API Key
        row1 = ttk.Frame(cfg_frame)
        row1.pack(fill="x", pady=3)
        ttk.Label(row1, text="DeepSeek API Key：", width=18, anchor="e").pack(side="left")
        self.var_api_key = tk.StringVar(value=self.cfg.get("deepseek_api_key", ""))
        self.entry_api_key = ttk.Entry(row1, textvariable=self.var_api_key, show="*")
        self.entry_api_key.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.var_show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            row1, text="显示", variable=self.var_show_key,
            command=self._toggle_key_visibility,
        ).pack(side="left", padx=(0, 6))
        ttk.Button(row1, text="保存", width=8, command=self._save_cfg_clicked).pack(side="left")
        ttk.Label(
            row1, text="（到 platform.deepseek.com 创建）", style="Hint.TLabel",
        ).pack(side="left", padx=(6, 0))

        # 第二行：代理 / 交易对 / 周期 / K线数
        row2 = ttk.Frame(cfg_frame)
        row2.pack(fill="x", pady=3)

        ttk.Label(row2, text="代理地址：", anchor="e").pack(side="left")
        self.var_proxy = tk.StringVar(value=self.cfg.get("proxy", ""))
        ttk.Entry(row2, textvariable=self.var_proxy, width=26).pack(side="left", padx=(0, 12))

        ttk.Label(row2, text="交易对：").pack(side="left")
        self.var_symbol = tk.StringVar(value=self.cfg.get("symbol", "ETHUSDT"))
        self.cmb_symbol = ttk.Combobox(
            row2, textvariable=self.var_symbol, values=SYMBOL_PRESETS, width=14,
        )
        self.cmb_symbol.pack(side="left", padx=(0, 12))

        ttk.Label(row2, text="周期：").pack(side="left")
        self.var_interval = tk.StringVar(value=self.cfg.get("interval", "1h"))
        ttk.Combobox(
            row2, textvariable=self.var_interval, values=INTERVAL_PRESETS,
            width=8, state="readonly",
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row2, text="K线根数：").pack(side="left")
        self.var_limit = tk.StringVar(value=str(self.cfg.get("kline_limit", 200)))
        ttk.Spinbox(
            row2, from_=50, to=1000, increment=50,
            textvariable=self.var_limit, width=8,
        ).pack(side="left")

        # 第三行：开关 + 按钮
        row3 = ttk.Frame(cfg_frame)
        row3.pack(fill="x", pady=(6, 0))

        self.var_web = tk.BooleanVar(value=bool(self.cfg.get("enable_web_search", True)))
        ttk.Checkbutton(
            row3, text="启用联网搜索（关掉会快很多，但看不到新闻）",
            variable=self.var_web,
        ).pack(side="left")

        self.btn_stop = ttk.Button(
            row3, text="停止", width=10, style="Stop.TButton",
            command=self._stop_clicked, state="disabled",
        )
        self.btn_stop.pack(side="right", padx=(8, 0))

        self.btn_go = ttk.Button(
            row3, text="开始分析", width=14, style="Go.TButton",
            command=self._go_clicked,
        )
        self.btn_go.pack(side="right")

        # 结果区
        result_frame = ttk.LabelFrame(parent, text=" 分析结果 ", padding=6)
        result_frame.pack(fill="both", expand=True, padx=8, pady=4)

        text_wrap = ttk.Frame(result_frame)
        text_wrap.pack(fill="both", expand=True)

        self.text = tk.Text(
            text_wrap, wrap="word", font=("Microsoft YaHei UI", 10),
            relief="flat", padx=10, pady=8, background="#fafafa",
        )
        scroll = ttk.Scrollbar(text_wrap, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        self.text.tag_configure("h1", font=("Microsoft YaHei UI", 13, "bold"))
        self.text.tag_configure("h2", font=("Microsoft YaHei UI", 11, "bold"))
        self.text.tag_configure("long", foreground="#0a7d32", font=("Microsoft YaHei UI", 12, "bold"))
        self.text.tag_configure("short", foreground="#c62828", font=("Microsoft YaHei UI", 12, "bold"))
        self.text.tag_configure("neutral", foreground="#8a6d00", font=("Microsoft YaHei UI", 12, "bold"))
        self.text.tag_configure("muted", foreground="#777777")
        self.text.tag_configure("link", foreground="#1565c0", underline=True)
        self.text.tag_configure("warn", foreground="#b26a00")
        self.text.tag_configure("error", foreground="#c62828")

    # ---------- 回测页 ----------

    def _build_backtest_tab(self, parent: ttk.Frame) -> None:
        cfg_frame = ttk.LabelFrame(parent, text=" 回测设置 ", padding=10)
        cfg_frame.pack(fill="x", padx=8, pady=(8, 4))

        row1 = ttk.Frame(cfg_frame)
        row1.pack(fill="x", pady=3)

        ttk.Label(row1, text="交易对：").pack(side="left")
        self.var_bt_symbol = tk.StringVar(value=self.cfg.get("symbol", "BTCUSDT"))
        ttk.Combobox(
            row1, textvariable=self.var_bt_symbol, values=SYMBOL_PRESETS, width=13,
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row1, text="周期：").pack(side="left")
        self.var_bt_interval = tk.StringVar(value=self.cfg.get("interval", "1h"))
        ttk.Combobox(
            row1, textvariable=self.var_bt_interval, values=INTERVAL_PRESETS,
            width=8, state="readonly",
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row1, text="样本数：").pack(side="left")
        self.var_bt_samples = tk.StringVar(value=str(self.cfg.get("bt_samples", 20)))
        ttk.Spinbox(
            row1, from_=5, to=60, increment=5,
            textvariable=self.var_bt_samples, width=6,
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row1, text="预测跨度(根)：").pack(side="left")
        self.var_bt_horizon = tk.StringVar(value=str(self.cfg.get("bt_horizon", 4)))
        ttk.Spinbox(
            row1, from_=1, to=48, increment=1,
            textvariable=self.var_bt_horizon, width=6,
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row1, text="杠杆(x)：").pack(side="left")
        self.var_bt_leverage = tk.StringVar(value=str(self.cfg.get("bt_leverage", 3)))
        ttk.Spinbox(
            row1, from_=1, to=125, increment=1,
            textvariable=self.var_bt_leverage, width=6,
        ).pack(side="left", padx=(0, 12))

        self.btn_bt = ttk.Button(
            row1, text="开始回测", width=12, style="Go.TButton",
            command=self._bt_clicked,
        )
        self.btn_bt.pack(side="right")

        hint = ttk.Label(
            cfg_frame,
            text=(
                "回测会强制关闭联网搜索（否则会搜到「今天」的新闻，造成前视偏差）。"
                "样本越多越可信；一次 20 个样本约 2~5 分钟、消耗几分钱。"
            ),
            style="Hint.TLabel",
        )
        hint.pack(anchor="w", pady=(6, 0))

        # 汇总
        summary_frame = ttk.LabelFrame(parent, text=" 回测汇总 ", padding=6)
        summary_frame.pack(fill="x", padx=8, pady=4)

        self.bt_summary = tk.Text(
            summary_frame, wrap="word", font=("Microsoft YaHei UI", 10),
            relief="flat", padx=10, pady=6, height=7,
            background="#fafafa",
        )
        self.bt_summary.pack(fill="x")
        self.bt_summary.tag_configure("ok", foreground="#0a7d32", font=("Microsoft YaHei UI", 11, "bold"))
        self.bt_summary.tag_configure("bad", foreground="#c62828", font=("Microsoft YaHei UI", 11, "bold"))
        self.bt_summary.tag_configure("muted", foreground="#777777")
        self.bt_summary.configure(state="disabled")

        # 明细表
        table_frame = ttk.LabelFrame(parent, text=" 逐条明细 ", padding=6)
        table_frame.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        columns = ("time", "signal", "conf", "price", "future", "change", "mark")
        self.bt_tree = ttk.Treeview(
            table_frame, columns=columns, show="headings", height=12,
        )
        headers = {
            "time": ("时间", 150),
            "signal": ("预测", 70),
            "conf": ("置信度", 70),
            "price": ("当时价", 100),
            "future": ("N根后价", 100),
            "change": ("实际涨跌", 90),
            "mark": ("对错", 60),
        }
        for col, (text, width) in headers.items():
            self.bt_tree.heading(col, text=text)
            self.bt_tree.column(col, width=width, anchor="center")

        self.bt_tree.tag_configure("right", foreground="#0a7d32")
        self.bt_tree.tag_configure("wrong", foreground="#c62828")

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.bt_tree.yview)
        self.bt_tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.bt_tree.pack(side="left", fill="both", expand=True)

    # ---------- 前瞻追踪页 ----------

    def _build_tracking_tab(self, parent: ttk.Frame) -> None:
        top = ttk.LabelFrame(parent, text=" 追踪设置 ", padding=10)
        top.pack(fill="x", padx=8, pady=(8, 4))

        row = ttk.Frame(top)
        row.pack(fill="x")

        self.var_track_on = tk.BooleanVar(
            value=bool(self.cfg.get("tracking_enabled", True))
        )
        ttk.Checkbutton(
            row, text="每次「单次分析」后自动记录一条预测",
            variable=self.var_track_on,
            command=self._save_tracking_switch,
        ).pack(side="left")

        self.btn_resolve = ttk.Button(
            row, text="结算已到期", width=12, command=self._resolve_clicked,
        )
        self.btn_resolve.pack(side="right")

        self.btn_refresh = ttk.Button(
            row, text="刷新统计", width=10, command=self._refresh_tracking_stats,
        )
        self.btn_refresh.pack(side="right", padx=(0, 8))

        hint = ttk.Label(
            top,
            text=(
                "规则：每次分析记下预测方向与当时价格；等到预测跨度到期后，"
                "自动拉取真实价格对账。没有数据泄漏，跑得越久越可信。"
            ),
            style="Hint.TLabel",
        )
        hint.pack(anchor="w", pady=(6, 0))

        # 统计
        stat_frame = ttk.LabelFrame(parent, text=" 追踪统计 ", padding=6)
        stat_frame.pack(fill="x", padx=8, pady=4)

        self.track_summary = tk.Text(
            stat_frame, wrap="word", font=("Microsoft YaHei UI", 10),
            relief="flat", padx=10, pady=6, height=8,
            background="#fafafa",
        )
        self.track_summary.pack(fill="x")
        self.track_summary.tag_configure("ok", foreground="#0a7d32", font=("Microsoft YaHei UI", 11, "bold"))
        self.track_summary.tag_configure("bad", foreground="#c62828", font=("Microsoft YaHei UI", 11, "bold"))
        self.track_summary.tag_configure("muted", foreground="#777777")
        self.track_summary.configure(state="disabled")

        # 明细
        table_frame = ttk.LabelFrame(parent, text=" 预测明细 ", padding=6)
        table_frame.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        columns = ("created", "symbol", "signal", "conf", "price", "resolve", "change", "mark")
        self.track_tree = ttk.Treeview(
            table_frame, columns=columns, show="headings", height=12,
        )
        headers = {
            "created": ("预测时间", 140),
            "symbol": ("交易对", 90),
            "signal": ("预测", 60),
            "conf": ("置信", 60),
            "price": ("预测时价", 100),
            "resolve": ("结算时间", 130),
            "change": ("实际涨跌", 90),
            "mark": ("对错", 50),
        }
        for col, (text, width) in headers.items():
            self.track_tree.heading(col, text=text)
            self.track_tree.column(col, width=width, anchor="center")

        self.track_tree.tag_configure("right", foreground="#0a7d32")
        self.track_tree.tag_configure("wrong", foreground="#c62828")
        self.track_tree.tag_configure("pending", foreground="#8a6d00")

        vsb2 = ttk.Scrollbar(table_frame, orient="vertical", command=self.track_tree.yview)
        self.track_tree.configure(yscrollcommand=vsb2.set)
        vsb2.pack(side="right", fill="y")
        self.track_tree.pack(side="left", fill="both", expand=True)

        self._refresh_tracking_stats()

    # ---------- 通用 ----------

    def _apply_dpi_geometry(self) -> None:
        """按系统 DPI 计算窗口尺寸，避免高缩放下控件被挤压。"""
        try:
            dpi = self.root.winfo_fpixels("1i")
            scale = dpi / 96.0 if dpi else 1.0
        except Exception:  # noqa: BLE001
            scale = 1.0
        scale = max(1.0, min(scale, 2.5))

        w = int(1000 * scale)
        h = int(800 * scale)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = max(760, min(w, sw - 80))
        h = max(560, min(h, sh - 120))

        self.root.geometry(f"{w}x{h}")
        self.root.minsize(int(780 * scale), int(600 * scale))

    def _toggle_key_visibility(self) -> None:
        self.entry_api_key.configure(show="" if self.var_show_key.get() else "*")

    def _collect_cfg(self) -> dict:
        cfg = dict(self.cfg)
        cfg["deepseek_api_key"] = self.var_api_key.get().strip()
        cfg["proxy"] = self.var_proxy.get().strip()
        cfg["symbol"] = self.var_symbol.get().strip().upper()
        cfg["interval"] = self.var_interval.get().strip()
        cfg["enable_web_search"] = bool(self.var_web.get())
        try:
            cfg["kline_limit"] = max(50, min(1000, int(self.var_limit.get())))
        except ValueError:
            cfg["kline_limit"] = 200
        try:
            cfg["bt_samples"] = max(5, min(60, int(self.var_bt_samples.get())))
        except (ValueError, AttributeError):
            cfg["bt_samples"] = 20
        try:
            cfg["bt_horizon"] = max(1, min(48, int(self.var_bt_horizon.get())))
        except (ValueError, AttributeError):
            cfg["bt_horizon"] = 4
        try:
            cfg["bt_leverage"] = max(1.0, min(125.0, float(self.var_bt_leverage.get())))
        except (ValueError, AttributeError):
            cfg["bt_leverage"] = 3.0
        try:
            cfg["tracking_enabled"] = bool(self.var_track_on.get())
        except (AttributeError, tk.TclError):
            cfg["tracking_enabled"] = True
        return cfg

    def _save_cfg_clicked(self) -> None:
        self.cfg = self._collect_cfg()
        save_config(self.cfg)
        self._set_status("配置已保存")

    def _set_status(self, text: str) -> None:
        self.var_status.set(text)

    def _set_running(self, running: bool, which: str = "analyze") -> None:
        self.running = running
        if which == "analyze":
            self.btn_go.configure(state="disabled" if running else "normal")
            self.btn_stop.configure(state="normal" if running else "disabled")
        else:
            self.btn_bt.configure(state="disabled" if running else "normal")
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    # ---------- 单次分析 ----------

    def _go_clicked(self) -> None:
        if self.running:
            return
        cfg = self._collect_cfg()
        if not cfg["deepseek_api_key"]:
            messagebox.showwarning(
                "缺少 API Key",
                "请先填写 DeepSeek API Key。\n\n"
                "获取方式：\n"
                "1. 打开 https://platform.deepseek.com\n"
                "2. 注册/登录 → API keys → 创建新 Key\n"
                "3. 复制到本工具，点右侧「保存」\n\n"
                "注意：调用 API 需要账户有余额。",
            )
            return

        self.cfg = cfg
        save_config(cfg)
        self.notebook.select(self.tab_analyze)

        self.text.delete("1.0", "end")
        self._set_running(True, "analyze")
        self._set_status("开始分析…")

        self.worker = threading.Thread(target=self._worker, args=(cfg,), daemon=True)
        self.worker.start()

    def _stop_clicked(self) -> None:
        if self.worker and self.worker.is_alive():
            self._set_status("已请求停止（当前请求会继续到超时，稍候）")
            self.running = False
            self.btn_go.configure(state="normal")
            self.btn_stop.configure(state="disabled")

    def _worker(self, cfg: dict) -> None:
        try:
            self._emit("progress", f"正在从 Binance 读取 {cfg['symbol']} {cfg['interval']} K线…")
            snap = market.fetch_snapshot(
                cfg["symbol"], interval=cfg["interval"],
                limit=cfg["kline_limit"], proxy=cfg["proxy"] or None,
            )
            self._emit(
                "progress",
                f"已获取 {len(snap.klines)} 根 K 线，最新价 {snap.last_price:.4f}",
            )
            result = analyzer.run_analysis(
                snap, cfg, on_progress=lambda s: self._emit("progress", s)
            )
            self._emit("result", (snap, result))
        except (market.MarketDataError, deepseek_api.DeepSeekError) as exc:
            self._emit("error", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._emit("error", f"未预期的错误：{exc}\n\n{traceback.format_exc()}")

    # ---------- 回测 ----------

    def _bt_clicked(self) -> None:
        if self.running:
            return
        cfg = self._collect_cfg()
        if not cfg["deepseek_api_key"]:
            messagebox.showwarning("缺少 API Key", "请先在「单次分析」页填写 API Key。")
            return

        symbol = self.var_bt_symbol.get().strip().upper()
        interval = self.var_bt_interval.get().strip()
        samples = cfg["bt_samples"]
        horizon = cfg["bt_horizon"]
        leverage = cfg["bt_leverage"]

        self.cfg = cfg
        save_config(cfg)

        self.bt_summary.configure(state="normal")
        self.bt_summary.delete("1.0", "end")
        for item in self.bt_tree.get_children():
            self.bt_tree.delete(item)
        self.bt_summary.configure(state="disabled")

        self.notebook.select(self.tab_backtest)
        self._set_running(True, "backtest")
        self._set_status(
            f"回测开始：{symbol} {interval}，{samples} 个样本，{leverage:g}x 杠杆…"
        )

        self.worker = threading.Thread(
            target=self._worker_backtest,
            args=(cfg, symbol, interval, samples, horizon, leverage),
            daemon=True,
        )
        self.worker.start()

    def _worker_backtest(
        self, cfg: dict, symbol: str, interval: str,
        samples: int, horizon: int, leverage: float,
    ) -> None:
        try:
            summary = backtest.run_backtest(
                symbol=symbol, interval=interval,
                samples=samples, horizon_bars=horizon,
                proxy=cfg.get("proxy") or None,
                config=cfg,
                leverage=leverage,
                on_progress=lambda s: self._emit("bt_progress", s),
            )
            self._emit("bt_result", summary)
        except (market.MarketDataError, deepseek_api.DeepSeekError, ValueError) as exc:
            self._emit("error", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._emit("error", f"回测失败：{exc}\n\n{traceback.format_exc()}")

    # ---------- 前瞻追踪 ----------

    def _save_tracking_switch(self) -> None:
        self.cfg["tracking_enabled"] = bool(self.var_track_on.get())
        save_config(self.cfg)

    def _record_prediction(self, snap: market.MarketSnapshot, result: analyzer.AnalysisResult) -> None:
        """分析成功后，自动把这次预测记进追踪库。"""
        if not self.cfg.get("tracking_enabled", True):
            return
        try:
            horizon = int(self.cfg.get("bt_horizon", 4))
            record = tracking.create_record(
                symbol=snap.symbol,
                interval=snap.interval,
                horizon_bars=horizon,
                base_open_time_ms=snap.klines[-1].open_time,
                price=snap.last_price,
                signal=result.signal,
                confidence=result.confidence,
                stop_price=result.stop_price,
                web_search=bool(self.cfg.get("enable_web_search", True)),
            )
            tracking.add_record(TRACKING_PATH, record)
            self._refresh_tracking_stats()
        except Exception:  # noqa: BLE001
            pass

    def _resolve_clicked(self) -> None:
        if self.running:
            return
        self.btn_resolve.configure(state="disabled")
        self._set_status("正在结算已到期的预测…")
        self.worker = threading.Thread(target=self._worker_resolve, daemon=True)
        self.worker.start()

    def _worker_resolve(self) -> None:
        try:
            result = tracking.resolve_pending(
                TRACKING_PATH, self.cfg.get("proxy") or None
            )
            self._emit("track_resolved", result)
        except Exception as exc:  # noqa: BLE001
            self._emit("error", f"结算失败：{exc}")

    def _refresh_tracking_stats(self) -> None:
        try:
            records = tracking.load_records(TRACKING_PATH)
            leverage = float(self.cfg.get("bt_leverage", 3))
            stats = tracking.compute_stats(records, leverage)

            w = self.track_summary
            w.configure(state="normal")
            w.delete("1.0", "end")
            for line in tracking.stats_to_lines(stats):
                tag = ""
                if "方向准确率" in line:
                    acc = stats.get("accuracy")
                    tag = "ok" if (acc is not None and acc >= 55) else "bad"
                elif "模拟收益" in line:
                    tag = "ok" if stats["simulated_return_pct"] > 0 else "bad"
                elif line.startswith("  "):
                    tag = "muted"
                w.insert("end", line + "\n", tag)
            w.configure(state="disabled")

            for item in self.track_tree.get_children():
                self.track_tree.delete(item)
            for r in reversed(records[-200:]):
                signal_cn = {"LONG": "看涨", "SHORT": "看跌", "NEUTRAL": "中性"}.get(
                    r.get("signal", ""), r.get("signal", "")
                )
                if r.get("resolved"):
                    if r.get("correct") is True:
                        mark, tag = "✓", "right"
                    elif r.get("correct") is False:
                        mark, tag = "✗", "wrong"
                    else:
                        mark, tag = "—", "pending"
                    change = (
                        f"{r['change_pct']:+.2f}%"
                        if r.get("change_pct") is not None else "—"
                    )
                    res_time = r.get("resolved_at_str") or "—"
                else:
                    mark, tag, change = "…", "pending", "待结算"
                    res_time = r.get("resolve_at_str") or "—"

                self.track_tree.insert("", "end", values=(
                    r.get("created_at_str", "—"),
                    r.get("symbol", ""),
                    signal_cn,
                    f"{r.get('confidence', 0)}%",
                    f"{float(r.get('price_at_prediction') or 0):.2f}",
                    res_time,
                    change,
                    mark,
                ), tags=(tag,))
        except Exception:  # noqa: BLE001
            pass

    # ---------- 队列 ----------

    def _emit(self, kind: str, payload: object) -> None:
        self.msg_queue.put((kind, payload))

    def _pump_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "progress":
                    self._set_status(str(payload))
                elif kind == "bt_progress":
                    self._set_status(str(payload))
                elif kind == "result":
                    snap, result = payload  # type: ignore[misc]
                    self._render_result(snap, result)
                    self._set_running(False, "analyze")
                    self._set_status("分析完成")
                elif kind == "bt_result":
                    self._render_backtest(payload)  # type: ignore[arg-type]
                    self._set_running(False, "backtest")
                    self._set_status("回测完成")
                elif kind == "track_resolved":
                    res = payload  # type: ignore[assignment]
                    self.btn_resolve.configure(state="normal")
                    self._refresh_tracking_stats()
                    self._set_status(
                        f"结算完成：新结算 {res.get('resolved', 0)} 条，"
                        f"未到期 {res.get('skipped', 0)} 条，"
                        f"失败 {res.get('failed', 0)} 条"
                    )
                elif kind == "error":
                    self._render_error(str(payload))
                    self.btn_resolve.configure(state="normal")
                    self._set_running(False, "analyze")
                    self._set_running(False, "backtest")
                    self._set_status("失败")
        except queue.Empty:
            pass
        self.root.after(120, self._pump_queue)

    # ---------- 渲染 ----------

    def _render_error(self, msg: str) -> None:
        try:
            self.notebook.select(self.tab_analyze)
            self.text.insert("end", "执行失败\n", "h1")
            self.text.insert("end", msg + "\n", "error")
            self.text.see("end")
        except tk.TclError:
            pass

    def _render_result(self, snap: market.MarketSnapshot, result: analyzer.AnalysisResult) -> None:
        tag = {"LONG": "long", "SHORT": "short", "NEUTRAL": "neutral"}.get(
            result.signal, "neutral"
        )
        arrow = {"LONG": "▲ 看涨", "SHORT": "▼ 看跌", "NEUTRAL": "◆ 中性"}.get(
            result.signal, "◆ 中性"
        )

        t = self.text
        t.insert("end", f"{snap.symbol}  {snap.interval}   ", "muted")
        t.insert("end", time.strftime("%Y-%m-%d %H:%M:%S"), "muted")
        t.insert("end", "\n\n")

        t.insert("end", f"{arrow}", tag)
        t.insert("end", f"    置信度 {result.confidence}%\n", "h2")
        t.insert("end", f"最新价 {snap.last_price:.4f}", "muted")
        t.insert("end", f"    24h {snap.price_change_pct_24h:+.2f}%", "muted")
        if result.stop_price != "N/A":
            t.insert("end", f"    建议止损 {result.stop_price}", "muted")
        t.insert("end", "\n")
        t.insert("end", f"耗时 {result.elapsed_seconds:.1f}s", "muted")
        t.insert("end", f"    tokens 输入 {result.prompt_tokens} / 输出 {result.completion_tokens}\n", "muted")
        t.insert("end", "─" * 78 + "\n\n")

        t.insert("end", result.raw_text + "\n", "")

        if result.citations:
            t.insert("end", "\n【联网检索到的来源】\n", "h2")
            for i, c in enumerate(result.citations[:12], 1):
                title = c.get("title") or c.get("url") or "(无标题)"
                url = c.get("url") or ""
                site = c.get("site") or ""
                age = c.get("age") or ""
                meta = "  ".join(x for x in (site, age) if x)
                t.insert("end", f"{i}. {title}\n", "")
                if url:
                    t.insert("end", f"   {url}\n", "link")
                if meta:
                    t.insert("end", f"   {meta}\n", "muted")

        t.see("end")
        self._save_log(snap, result)
        self._record_prediction(snap, result)

    def _render_backtest(self, summary: backtest.BacktestSummary) -> None:
        w = self.bt_summary
        w.configure(state="normal")
        w.delete("1.0", "end")

        w.insert("end", f"{summary.symbol}  {summary.interval}  ", "muted")
        w.insert(
            "end",
            f"预测跨度 {summary.horizon_bars} 根  {summary.leverage:g}x 杠杆\n",
            "muted",
        )

        if summary.accuracy is not None:
            tag = "ok" if summary.accuracy >= 55 else "bad"
            w.insert("end", f"方向准确率 {summary.accuracy:.1f}%", tag)
            w.insert("end", f"（{summary.correct}/{summary.directional}）\n", "muted")
        else:
            w.insert("end", "方向准确率 N/A（没有方向判断）\n", "bad")

        ret_tag = "ok" if summary.simulated_return_pct > 0 else "bad"
        w.insert("end", "模拟收益 ", "muted")
        w.insert("end", f"{summary.simulated_return_pct:+.2f}%", ret_tag)
        w.insert("end", f"（{summary.leverage:g}x，扣双边手续费）    样本 {summary.total_points} 个", "muted")
        w.insert("end", f"，中性 {summary.neutral} 个", "muted")
        if summary.liquidations:
            w.insert("end", f"，爆仓 {summary.liquidations} 次", "bad")
        w.insert("end", "\n")

        for bucket, stat in summary.by_confidence.items():
            acc = stat.get("accuracy")
            acc_s = f"{acc:.1f}%" if acc is not None else "N/A"
            w.insert("end", f"  {bucket}: {stat['correct']}/{stat['directional']} = {acc_s}\n", "muted")

        w.insert("end", f"  耗时 {summary.elapsed_seconds:.0f}s  tokens {summary.total_tokens}\n", "muted")

        if summary.directional and summary.directional < 10:
            w.insert("end", "  注意：方向样本少于 10 个，结论不具统计意义。\n", "muted")

        w.configure(state="disabled")

        for p in summary.points:
            mark = "✓" if p.correct else ("✗" if p.correct is False else "—")
            tags = ()
            if p.correct is True:
                tags = ("right",)
            elif p.correct is False:
                tags = ("wrong",)
            self.bt_tree.insert("", "end", values=(
                p.time_str,
                p.signal_cn,
                f"{p.confidence}%",
                f"{p.price:.2f}",
                f"{p.future_price:.2f}",
                f"{p.change_pct:+.2f}%",
                mark,
            ), tags=tags)

    # ---------- 日志 ----------

    def _save_log(self, snap: market.MarketSnapshot, result: analyzer.AnalysisResult) -> None:
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            base = os.path.join(LOG_DIR, f"{snap.symbol}_{snap.interval}_{stamp}")
            with open(base + ".json", "w", encoding="utf-8") as f:
                json.dump({
                    "time": stamp,
                    "symbol": snap.symbol,
                    "interval": snap.interval,
                    "last_price": snap.last_price,
                    "change_24h_pct": snap.price_change_pct_24h,
                    "funding_rate": snap.funding_rate,
                    "signal": result.signal,
                    "confidence": result.confidence,
                    "stop_price": result.stop_price,
                    "indicators": result.snapshot_summary,
                    "citations": result.citations,
                    "raw_text": result.raw_text,
                }, f, ensure_ascii=False, indent=2)
            with open(base + ".txt", "w", encoding="utf-8") as f:
                f.write(f"{snap.symbol} {snap.interval} {stamp}\n")
                f.write(f"结论: {result.signal_cn}  置信度 {result.confidence}%\n")
                f.write(f"止损: {result.stop_price}\n\n")
                f.write(result.raw_text + "\n")
        except OSError:
            pass

    def _on_close(self) -> None:
        try:
            self.cfg = self._collect_cfg()
            save_config(self.cfg)
        except Exception:  # noqa: BLE001
            pass
        self.root.destroy()


def main() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass

    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
