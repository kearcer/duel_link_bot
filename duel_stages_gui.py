from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageTk

import duel_stages as engine
import import_deck as deck_importer


# ============================================================
# 颜色主题与排版常量（与 Duel Stages Assistant v2.0 视觉方案一致）
# ============================================================

COLORS = {
    "bg_root": "#121a24",
    "bg_topbar": "#182230",
    "bg_panel": "#17212e",
    "bg_card": "#1c2736",
    "bg_card_alt": "#162434",
    "bg_card_hover": "#233245",
    "bg_card_selected": "#1d354c",
    "bg_log": "#0d141e",
    "bg_input": "#111924",
    "bg_chip": "#1f2e40",
    "bg_chip_activity": "#2c2840",
    "bg_btn": "#243244",
    "bg_btn_hover": "#2f4158",
    "bg_btn_primary": "#2672a8",
    "bg_btn_primary_hover": "#2f89c9",
    "bg_start": "#249b57",
    "bg_start_hover": "#2bb566",
    "bg_start_disabled": "#1c4a32",
    "bg_pause": "#34465c",
    "bg_pause_hover": "#425873",
    "bg_resume": "#0284c7",
    "bg_resume_hover": "#0ea5e9",
    "bg_stop": "#c93838",
    "bg_stop_hover": "#e04848",
    "bg_stop_disabled": "#4e2528",
    "border": "#28384c",
    "border_subtle": "#223041",
    "border_accent": "#38bdf8",
    "border_activity": "#a78bfa",
    "text_primary": "#e8eff8",
    "text_secondary": "#95aac2",
    "text_muted": "#6e839b",
    "accent": "#38bdf8",
    "accent_soft": "#7dd3fc",
    "green": "#22c55e",
    "amber": "#f59e0b",
    "red": "#ef4444",
    "purple": "#c084fc",
    "teal": "#2dd4bf",
}

FONT_FAMILY = "Microsoft YaHei UI"
MONO_FAMILY = "Consolas"
CONFIG_FILE = engine.APP_DIR / "ui_config.json"


# ============================================================
# Windows 平台增强（HiDPI 清晰显示 + 深色标题栏 + 零依赖 CPU 监测）
# ============================================================


def enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_windows_dark_titlebar(window: tk.Misc) -> None:
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:
        pass


class ProcessCpuMonitor:
    """使用 Windows GetProcessTimes 计算当前进程 CPU 占用率，无需 psutil。"""

    def __init__(self) -> None:
        self._last_wall = time.monotonic()
        self._last_proc = self._read_process_time()
        self._cpu_count = max(1, os.cpu_count() or 1)

    @staticmethod
    def _read_process_time() -> float:
        if os.name != "nt":
            return time.process_time()
        try:
            class FILETIME(ctypes.Structure):
                _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

            creation = FILETIME()
            exit_t = FILETIME()
            kernel = FILETIME()
            user = FILETIME()
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_t),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                k = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
                u = (user.dwHighDateTime << 32) | user.dwLowDateTime
                return (k + u) / 1e7
        except Exception:
            pass
        return time.process_time()

    def sample_percent(self) -> float:
        now_wall = time.monotonic()
        now_proc = self._read_process_time()
        dt_wall = max(0.05, now_wall - self._last_wall)
        dt_proc = max(0.0, now_proc - self._last_proc)
        self._last_wall = now_wall
        self._last_proc = now_proc
        pct = (dt_proc / (dt_wall * self._cpu_count)) * 100.0
        return max(0.0, min(100.0, pct))


# ============================================================
# 线程安全日志处理器（推送到 GUI 队列）
# ============================================================


class QueueLogHandler(logging.Handler):
    def __init__(self, target_queue: queue.Queue[dict[str, Any]]) -> None:
        super().__init__()
        self._queue = target_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            ts = datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S")
            self._queue.put_nowait(
                {
                    "timestamp": ts,
                    "level": record.levelname,
                    "levelno": record.levelno,
                    "message": msg,
                }
            )
        except Exception:
            pass


# ============================================================
# 轻量自定义扁平按钮组件（支持悬浮态与禁用态）
# ============================================================


class FlatButton(tk.Label):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Any = None,
        *,
        bg: str = COLORS["bg_btn"],
        hover_bg: str = COLORS["bg_btn_hover"],
        disabled_bg: str = "#1c2633",
        fg: str = COLORS["text_primary"],
        disabled_fg: str = COLORS["text_muted"],
        border_color: str | None = None,
        font: tuple[Any, ...] = (FONT_FAMILY, 9),
        padx: int = 12,
        pady: int = 5,
        width: int | None = None,
    ) -> None:
        super().__init__(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor="hand2",
            relief="flat",
            bd=0,
            highlightthickness=1 if border_color else 0,
            highlightbackground=border_color or bg,
            highlightcolor=border_color or bg,
            anchor="center",
        )
        if width is not None:
            self.configure(width=width)
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._disabled_bg = disabled_bg
        self._fg = fg
        self._disabled_fg = disabled_fg
        self._enabled = True
        self._hovered = False

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)

    def _refresh(self) -> None:
        if not self._enabled:
            self.configure(bg=self._disabled_bg, fg=self._disabled_fg, cursor="arrow")
        elif self._hovered:
            self.configure(bg=self._hover_bg, fg=self._fg, cursor="hand2")
        else:
            self.configure(bg=self._bg, fg=self._fg, cursor="hand2")

    def _on_enter(self, _event: tk.Event) -> None:
        self._hovered = True
        self._refresh()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._refresh()

    def _on_click(self, event: tk.Event) -> None:
        if not self._enabled or self._command is None:
            return
        if 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._refresh()

    def set_colors(
        self,
        *,
        bg: str | None = None,
        hover_bg: str | None = None,
        fg: str | None = None,
        border_color: str | None = None,
    ) -> None:
        if bg is not None:
            self._bg = bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if fg is not None:
            self._fg = fg
        if border_color is not None:
            self.configure(highlightbackground=border_color, highlightcolor=border_color)
        self._refresh()


# ============================================================
# 设置弹窗
# ============================================================


class SettingsDialog(tk.Toplevel):
    def __init__(self, app: DuelStagesApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.title("系统设置 - Duel Stages Assistant v2.0")
        self.configure(bg=COLORS["bg_root"])
        self.resizable(False, False)
        self.transient(app.root)
        self.grab_set()

        self.adb_var = tk.StringVar(value=app.config["adb_path"])
        self.db_var = tk.StringVar(value=app.config["roi_db_path"])
        self.endpoints_var = tk.StringVar(value=app.config["mumu_endpoints"])
        self.max_net_var = tk.IntVar(value=int(app.config["max_network_recoveries"]))

        self._build_ui()
        apply_windows_dark_titlebar(self)

        self.update_idletasks()
        w, h = 560, 355
        px = app.root.winfo_rootx() + (app.root.winfo_width() - w) // 2
        py = app.root.winfo_rooty() + (app.root.winfo_height() - h) // 2
        self.geometry(f"{w}x{h}+{max(40, px)}+{max(40, py)}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=COLORS["bg_root"], padx=20, pady=18)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text="环境与引擎参数配置",
            bg=COLORS["bg_root"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 12, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 14))

        # ADB 路径
        self._build_path_row(
            outer,
            "ADB 可执行文件路径：",
            self.adb_var,
            self._browse_adb,
        )

        # ROI_DB 路径
        self._build_path_row(
            outer,
            "ROI 模板数据库目录：",
            self.db_var,
            self._browse_db,
        )

        # MuMu ADB 端口
        ep_row = tk.Frame(outer, bg=COLORS["bg_root"])
        ep_row.pack(fill="x", pady=(0, 12))
        tk.Label(
            ep_row,
            text="MuMu 自动连接端口（逗号分隔）：",
            bg=COLORS["bg_root"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        tk.Entry(
            ep_row,
            textvariable=self.endpoints_var,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            font=(MONO_FAMILY, 10),
        ).pack(fill="x", ipady=5)

        # 网络恢复上限
        net_row = tk.Frame(outer, bg=COLORS["bg_root"])
        net_row.pack(fill="x", pady=(0, 16))
        tk.Label(
            net_row,
            text="网络异常自动恢复上限：",
            bg=COLORS["bg_root"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        ).pack(side="left")
        tk.Spinbox(
            net_row,
            from_=1,
            to=99,
            textvariable=self.max_net_var,
            width=6,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            buttonbackground=COLORS["bg_btn"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(MONO_FAMILY, 10),
        ).pack(side="left", padx=(8, 6), ipady=2)
        tk.Label(
            net_row,
            text="次（达到上限后停止当前任务）",
            bg=COLORS["bg_root"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        # 底部操作按钮
        btn_bar = tk.Frame(outer, bg=COLORS["bg_root"])
        btn_bar.pack(fill="x", side="bottom", pady=(8, 0))

        FlatButton(
            btn_bar,
            "打开 ROI 标注工具",
            command=self._open_roi_tool,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
        ).pack(side="left")

        FlatButton(
            btn_bar,
            "保存并应用",
            command=self._save,
            bg=COLORS["bg_btn_primary"],
            hover_bg=COLORS["bg_btn_primary_hover"],
            font=(FONT_FAMILY, 9, "bold"),
            padx=16,
        ).pack(side="right")

        FlatButton(
            btn_bar,
            "取消",
            command=self.destroy,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            padx=14,
        ).pack(side="right", padx=(0, 8))

    def _build_path_row(
        self,
        parent: tk.Misc,
        label: str,
        var: tk.StringVar,
        browse_cmd: Any,
    ) -> None:
        frame = tk.Frame(parent, bg=COLORS["bg_root"])
        frame.pack(fill="x", pady=(0, 12))
        tk.Label(
            frame,
            text=label,
            bg=COLORS["bg_root"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        inner = tk.Frame(frame, bg=COLORS["bg_root"])
        inner.pack(fill="x")
        tk.Entry(
            inner,
            textvariable=var,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            font=(MONO_FAMILY, 10),
        ).pack(side="left", fill="x", expand=True, ipady=5)

        FlatButton(
            inner,
            "浏览...",
            command=browse_cmd,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            padx=10,
            pady=4,
        ).pack(side="left", padx=(8, 0))

    def _browse_adb(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 adb.exe",
            filetypes=[("ADB Executable", "adb.exe;*.exe"), ("All Files", "*.*")],
        )
        if path:
            self.adb_var.set(path)

    def _browse_db(self) -> None:
        path = filedialog.askdirectory(parent=self, title="选择 ROI_DB 目录")
        if path:
            self.db_var.set(path)

    def _open_roi_tool(self) -> None:
        roi_tool_path = engine.APP_DIR / "tools" / "roi_tool.py"
        if not roi_tool_path.is_file():
            messagebox.showwarning("提示", f"未找到 ROI 标注工具：{roi_tool_path}", parent=self)
            return
        env = os.environ.copy()
        env["ADB_PATH"] = self.adb_var.get().strip() or engine.ADB
        if self.app.selected_device_serial:
            env["DEVICE"] = self.app.selected_device_serial
        try:
            subprocess.Popen([sys.executable, str(roi_tool_path)], env=env)
        except Exception as error:
            messagebox.showerror("启动失败", str(error), parent=self)

    def _save(self) -> None:
        adb_val = self.adb_var.get().strip() or "adb"
        db_val = self.db_var.get().strip() or str(engine.APP_DIR / "ROI_DB")
        endpoints_val = self.endpoints_var.get().strip()
        try:
            max_net = max(1, int(self.max_net_var.get()))
        except Exception:
            max_net = 10

        self.app.apply_settings(
            adb_path=adb_val,
            roi_db_path=db_val,
            mumu_endpoints=endpoints_val,
            max_network_recoveries=max_net,
        )
        self.destroy()


# ============================================================
# 卡组槽位占用提醒弹窗（线程安全调用）
# ============================================================


OVERWRITE_POLICY_LABELS: tuple[tuple[str, str], ...] = (
    (deck_importer.OVERWRITE_ASK, "每次询问（提醒占用并选择）"),
    (deck_importer.OVERWRITE_ALWAYS, "始终覆盖（清空并替换）"),
    (deck_importer.OVERWRITE_NEVER, "始终不覆盖（检测到占用直接跳过）"),
)
OVERWRITE_CODE_TO_LABEL: dict[str, str] = dict(OVERWRITE_POLICY_LABELS)
OVERWRITE_LABEL_TO_CODE: dict[str, str] = {label: code for code, label in OVERWRITE_POLICY_LABELS}


class OccupiedDeckDialog(tk.Toplevel):
    """提醒用户目标卡组槽位已被占用，并支持本次选择或记住始终覆盖/始终不覆盖。"""

    def __init__(self, parent: tk.Misc, info: dict[str, Any]) -> None:
        super().__init__(parent)
        self.title("检测到卡组槽位已占用")
        self.configure(bg=COLORS["bg_root"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.decision: str = "skip"

        self._build_ui(info)
        apply_windows_dark_titlebar(self)

        self.protocol("WM_DELETE_WINDOW", lambda: self._choose("skip"))
        self.update_idletasks()
        w = max(500, self.winfo_reqwidth() + 24)
        h = max(275, self.winfo_reqheight() + 16)
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
        self.geometry(f"{w}x{h}+{max(40, px)}+{max(40, py)}")
        self.lift()
        self.focus_force()

    def _build_ui(self, info: dict[str, Any]) -> None:
        outer = tk.Frame(self, bg=COLORS["bg_root"], padx=20, pady=18)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text="⚠  目标卡组槽位已被占用",
            bg=COLORS["bg_root"],
            fg=COLORS["amber"],
            font=(FONT_FAMILY, 12, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        target_loc = (
            "当前已打开的卡组编辑页"
            if info.get("use_current_editor")
            else f"{info.get('character', '当前人物')} · 第 {info.get('slot_index', 1)} 个卡组"
        )
        card = tk.Frame(
            outer,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=10,
        )
        card.pack(fill="x", pady=(0, 12))

        rows = (
            ("目标位置：", target_loc, COLORS["text_primary"]),
            ("现有卡组名：", str(info.get("existing_name") or "卡组"), COLORS["accent_soft"]),
            (
                "现有卡数：",
                f"主卡组 {info.get('main_count', 0)} 张  /  额外卡组 {info.get('extra_count', 0)} 张",
                COLORS["text_primary"],
            ),
            ("即将导入：", str(info.get("new_name") or "新卡组"), COLORS["green"]),
        )
        for label, value, fg in rows:
            r = tk.Frame(card, bg=COLORS["bg_card"])
            r.pack(fill="x", pady=2)
            tk.Label(
                r,
                text=label,
                bg=COLORS["bg_card"],
                fg=COLORS["text_secondary"],
                font=(FONT_FAMILY, 9),
                width=11,
                anchor="w",
            ).pack(side="left")
            tk.Label(
                r,
                text=value,
                bg=COLORS["bg_card"],
                fg=fg,
                font=(FONT_FAMILY, 9, "bold"),
                anchor="w",
            ).pack(side="left", fill="x", expand=True)

        tk.Label(
            outer,
            text="请选择是否清空并覆盖该卡组（带「记住」的选项将同步更新默认覆盖策略）：",
            bg=COLORS["bg_root"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 12))

        row1 = tk.Frame(outer, bg=COLORS["bg_root"])
        row1.pack(fill="x", pady=(0, 8))
        row1.grid_columnconfigure(0, weight=1)
        row1.grid_columnconfigure(1, weight=1)

        FlatButton(
            row1,
            "覆盖本次",
            command=lambda: self._choose("overwrite"),
            bg="#b45309",
            hover_bg="#d97706",
            fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"),
            pady=7,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6))

        FlatButton(
            row1,
            "跳过取消（保留原卡组）",
            command=lambda: self._choose("skip"),
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
            pady=7,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 0))

        row2 = tk.Frame(outer, bg=COLORS["bg_root"])
        row2.pack(fill="x")
        row2.grid_columnconfigure(0, weight=1)
        row2.grid_columnconfigure(1, weight=1)

        FlatButton(
            row2,
            "始终覆盖（记住）",
            command=lambda: self._choose(deck_importer.OVERWRITE_ALWAYS),
            bg=COLORS["bg_stop"],
            hover_bg=COLORS["bg_stop_hover"],
            fg="#ffffff",
            font=(FONT_FAMILY, 8, "bold"),
            pady=6,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6))

        FlatButton(
            row2,
            "始终不覆盖（记住）",
            command=lambda: self._choose(deck_importer.OVERWRITE_NEVER),
            bg=COLORS["bg_card"],
            hover_bg=COLORS["bg_card_hover"],
            border_color=COLORS["border"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            pady=6,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 0))

    def _choose(self, decision: str) -> None:
        self.decision = decision
        self.destroy()


# ============================================================
# 主应用程序：Duel Stages Assistant v2.0
# ============================================================


class DuelStagesApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Duel Stages Assistant v2.0 | 决斗链接多阶段自动挂机助手")
        self.root.configure(bg=COLORS["bg_root"])
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        win_w = min(1560, max(1240, int(sw * 0.90)))
        win_h = min(900, max(740, int(sh * 0.86)))
        pos_x = max(20, (sw - win_w) // 2)
        pos_y = max(20, (sh - win_h) // 2 - 16)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(1200, 720)

        self.config = self._load_config()
        self.cpu_monitor = ProcessCpuMonitor()

        # 运行状态
        self.worker_thread: threading.Thread | None = None
        self.is_running = False
        self.is_paused = False
        self.current_task_kind = "stage"  # "stage" | "deck_import"
        self.run_started_at: float | None = None
        self.paused_accumulated = 0.0
        self.pause_started_at: float | None = None

        # 设备列表与连接状态
        self.device_display_to_serial: dict[str, str] = {}
        self.selected_device_serial: str | None = self.config.get("device") or None
        self.device_online = False
        self._adb_busy = False

        # 日志系统
        self.log_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self.log_records: list[dict[str, Any]] = []
        self.max_log_records = 5000
        self.log_filter = "all"  # all | actions | warn_err | compact

        # 画面预览与 ROI 叠加状态
        self._preview_lock = threading.Lock()
        self._latest_screen: Image.Image | None = None
        self._latest_match: dict[str, Any] | None = None
        self._latest_hit_match: dict[str, Any] | None = None
        self._latest_click: dict[str, Any] | None = None
        self._screen_dirty = False
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._idle_capture_busy = False
        self._last_idle_capture = 0.0

        # 状态监控快照
        self._status_lock = threading.Lock()
        self._pending_status: dict[str, Any] | None = None
        self._current_status: dict[str, Any] = engine.get_runtime_state()

        # UI 状态变量
        self.device_var = tk.StringVar(value="")
        self.auto_scroll_var = tk.BooleanVar(value=bool(self.config["auto_scroll"]))
        self.show_roi_box_var = tk.BooleanVar(value=bool(self.config["show_roi_box"]))
        self.live_capture_var = tk.BooleanVar(value=bool(self.config["live_capture"]))
        self.activity_expanded = bool(self.config["activity_expanded"])
        self.use_custom_loop_var = tk.BooleanVar(value=bool(self.config["use_custom_loop"]))
        self.selected_single_stage: int = int(self.config["selected_single_stage"])
        self.custom_sequence: list[int] = [
            int(s) for s in self.config["custom_sequence"] if int(s) in engine.STAGE_METADATA
        ] or [1, 2, 4]
        self.loop_rounds_var = tk.IntVar(value=int(self.config["loop_rounds"]))
        self.loop_rest_var = tk.IntVar(value=int(self.config["loop_rest_minutes"]))
        self.auto_shutdown_var = tk.BooleanVar(value=bool(self.config["auto_shutdown"]))
        self.auto_network_var = tk.BooleanVar(value=bool(self.config["auto_network_recovery"]))
        self.negative_check_var = tk.BooleanVar(value=bool(self.config["enable_auto_duel_negative_check"]))

        # 卡组导入 UI 状态变量
        self.deck_import_expanded = bool(self.config["deck_import_expanded"])
        self.deck_source_var = tk.StringVar(value=str(self.config["deck_import_source"]))
        self.deck_world_var = tk.StringVar(value=str(self.config["deck_import_world"]))
        self.deck_character_var = tk.StringVar(value=str(self.config["deck_import_character"]))
        self.deck_slot_var = tk.IntVar(value=int(self.config["deck_import_slot"]))
        self.deck_use_current_var = tk.BooleanVar(value=bool(self.config["deck_import_use_current"]))
        self.deck_name_var = tk.StringVar(value=str(self.config["deck_import_name"]))
        self.deck_skill_var = tk.StringVar(value=str(self.config["deck_import_skill"]))
        self.deck_auto_skill_var = tk.BooleanVar(value=bool(self.config["deck_import_auto_skill"]))
        self.deck_auto_save_var = tk.BooleanVar(value=bool(self.config["deck_import_auto_save"]))
        saved_policy = str(self.config.get("deck_import_overwrite_policy", deck_importer.OVERWRITE_ASK))
        if saved_policy not in OVERWRITE_CODE_TO_LABEL:
            saved_policy = deck_importer.OVERWRITE_ASK
        self.deck_overwrite_label_var = tk.StringVar(value=OVERWRITE_CODE_TO_LABEL[saved_policy])

        # 组件引用字典
        self.stage_row_widgets: dict[int, dict[str, Any]] = {}
        self.filter_buttons: dict[str, FlatButton] = {}
        self._cfg_vscroll_visible = False
        self._last_flow_width = 0

        self._setup_ttk_styles()
        self._setup_logging()
        self._apply_config_to_engine()
        self._build_layout()
        apply_windows_dark_titlebar(self.root)

        # 注册引擎实时回调
        engine.set_runtime_observers(
            on_status=self._on_engine_status,
            on_screen=self._on_engine_screen,
            on_match=self._on_engine_match,
            on_click=self._on_engine_click,
        )

        self._refresh_mode_ui()
        self._refresh_status_bar()
        self._emit_welcome_logs()

        # 异步检测 ADB 设备并启动定时刷新循环
        self.refresh_devices_async()
        self.root.after(80, self._ui_tick)
        self.root.after(1000, self._slow_tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------
    # 配置持久化
    # ------------------------------------------------------------

    @staticmethod
    def _default_config() -> dict[str, Any]:
        return {
            "adb_path": engine.ADB,
            "device": engine.DEVICE or "",
            "roi_db_path": str(engine.DB),
            "mumu_endpoints": ",".join(engine.adb_connect_targets()),
            "max_network_recoveries": engine.MAX_NETWORK_RECOVERIES,
            "auto_network_recovery": True,
            "enable_auto_duel_negative_check": True,
            "use_custom_loop": True,
            "selected_single_stage": 1,
            "custom_sequence": [1, 2, 4],
            "loop_rounds": 2,
            "loop_rest_minutes": 5,
            "auto_shutdown": False,
            "activity_expanded": True,
            "auto_scroll": True,
            "show_roi_box": True,
            "live_capture": True,
            "deck_import_expanded": True,
            "deck_import_source": "",
            "deck_import_world": "自动",
            "deck_import_character": "",
            "deck_import_slot": 2,
            "deck_import_use_current": False,
            "deck_import_name": "",
            "deck_import_skill": "",
            "deck_import_auto_skill": True,
            "deck_import_auto_save": True,
            "deck_import_overwrite_policy": deck_importer.OVERWRITE_ASK,
        }

    def _load_config(self) -> dict[str, Any]:
        cfg = self._default_config()
        if CONFIG_FILE.is_file():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception:
                pass
        return cfg

    def _save_config(self) -> None:
        try:
            rounds = max(0, int(self.loop_rounds_var.get()))
        except Exception:
            rounds = 2
        try:
            rest = max(0, int(self.loop_rest_var.get()))
        except Exception:
            rest = 5
        try:
            deck_slot = max(1, min(15, int(self.deck_slot_var.get())))
        except Exception:
            deck_slot = 2

        overwrite_code = OVERWRITE_LABEL_TO_CODE.get(
            self.deck_overwrite_label_var.get(),
            deck_importer.OVERWRITE_ASK,
        )

        self.config.update(
            {
                "device": self.selected_device_serial or "",
                "auto_network_recovery": bool(self.auto_network_var.get()),
                "enable_auto_duel_negative_check": bool(self.negative_check_var.get()),
                "use_custom_loop": bool(self.use_custom_loop_var.get()),
                "selected_single_stage": int(self.selected_single_stage),
                "custom_sequence": list(self.custom_sequence),
                "loop_rounds": rounds,
                "loop_rest_minutes": rest,
                "auto_shutdown": bool(self.auto_shutdown_var.get()),
                "activity_expanded": bool(self.activity_expanded),
                "auto_scroll": bool(self.auto_scroll_var.get()),
                "show_roi_box": bool(self.show_roi_box_var.get()),
                "live_capture": bool(self.live_capture_var.get()),
                "deck_import_expanded": bool(self.deck_import_expanded),
                "deck_import_source": self.deck_source_var.get().strip(),
                "deck_import_world": self.deck_world_var.get().strip() or "自动",
                "deck_import_character": self.deck_character_var.get().strip(),
                "deck_import_slot": deck_slot,
                "deck_import_use_current": bool(self.deck_use_current_var.get()),
                "deck_import_name": self.deck_name_var.get().strip(),
                "deck_import_skill": self.deck_skill_var.get().strip(),
                "deck_import_auto_skill": bool(self.deck_auto_skill_var.get()),
                "deck_import_auto_save": bool(self.deck_auto_save_var.get()),
                "deck_import_overwrite_policy": overwrite_code,
            }
        )
        try:
            CONFIG_FILE.write_text(
                json.dumps(self.config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass

    def _apply_config_to_engine(self) -> None:
        endpoints = [
            ep.strip()
            for ep in str(self.config.get("mumu_endpoints", "")).split(",")
            if ep.strip()
        ]
        engine.configure_runtime(
            adb=self.config["adb_path"],
            device=self.selected_device_serial,
            device_explicit=bool(self.selected_device_serial),
            db=self.config["roi_db_path"],
            adb_connect_endpoints=endpoints or list(engine.DEFAULT_MUMU_ADB_ENDPOINTS),
            auto_network_recovery=bool(self.auto_network_var.get()),
            max_network_recoveries=int(self.config["max_network_recoveries"]),
            enable_auto_duel_negative_check=bool(self.negative_check_var.get()),
        )

    def apply_settings(
        self,
        *,
        adb_path: str,
        roi_db_path: str,
        mumu_endpoints: str,
        max_network_recoveries: int,
    ) -> None:
        self.config["adb_path"] = adb_path
        self.config["roi_db_path"] = roi_db_path
        self.config["mumu_endpoints"] = mumu_endpoints
        self.config["max_network_recoveries"] = max_network_recoveries
        self._apply_config_to_engine()
        self._save_config()

        self.roi_path_label.configure(text=self._short_path(roi_db_path))
        self.net_chk.configure(text=f"自动处理网络异常 (上限{max_network_recoveries}次)")
        self._refresh_status_bar()
        self._refresh_monitor_card()
        engine.logger.info(
            "[Settings] 已更新配置：ADB=%s | ROI_DB=%s | 网络恢复上限=%s",
            adb_path,
            roi_db_path,
            max_network_recoveries,
        )
        self.refresh_devices_async()

    # ------------------------------------------------------------
    # TTK 深色样式与日志配置
    # ------------------------------------------------------------

    def _setup_ttk_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Dark.TCombobox",
            fieldbackground=COLORS["bg_input"],
            background=COLORS["bg_btn"],
            foreground=COLORS["text_primary"],
            arrowcolor=COLORS["text_secondary"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            padding=(6, 4),
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", COLORS["bg_input"])],
            foreground=[("readonly", COLORS["text_primary"])],
            selectbackground=[("readonly", COLORS["bg_input"])],
            selectforeground=[("readonly", COLORS["text_primary"])],
        )
        self.root.option_add("*TCombobox*Listbox.background", COLORS["bg_card"])
        self.root.option_add("*TCombobox*Listbox.foreground", COLORS["text_primary"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", COLORS["bg_btn_primary"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        style.configure(
            "Dark.Vertical.TScrollbar",
            background=COLORS["bg_btn"],
            troughcolor=COLORS["bg_log"],
            bordercolor=COLORS["bg_log"],
            arrowcolor=COLORS["text_muted"],
            relief="flat",
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", COLORS["bg_btn_hover"])],
        )

    def _setup_logging(self) -> None:
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        # 清理重复 handler，保留文件日志与 GUI 队列日志
        for h in list(root_logger.handlers):
            root_logger.removeHandler(h)

        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        try:
            file_handler = logging.FileHandler(engine.LOG_FILE, mode="a", encoding="utf-8")
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
        except OSError:
            pass

        gui_handler = QueueLogHandler(self.log_queue)
        root_logger.addHandler(gui_handler)

    def _emit_welcome_logs(self) -> None:
        tpl_count = self._get_template_count()
        engine.logger.info(
            "[System] Duel Stages Assistant v%s 已启动（已加载 %s 个 ROI 模板）",
            engine.APP_VERSION,
            tpl_count,
        )
        engine.logger.info(
            "[System] 当前模式：%s",
            self._current_mode_summary(),
        )

    # ------------------------------------------------------------
    # 整体布局构建（顶栏 + 三栏主区域 + 底部状态栏）
    # ------------------------------------------------------------

    def _build_layout(self) -> None:
        self._build_topbar()

        main_area = tk.Frame(self.root, bg=COLORS["bg_root"], padx=10, pady=8)
        main_area.pack(fill="both", expand=True)
        main_area.grid_rowconfigure(0, weight=1)
        main_area.grid_columnconfigure(0, weight=32, uniform="cols")
        main_area.grid_columnconfigure(1, weight=28, uniform="cols")
        main_area.grid_columnconfigure(2, weight=40, uniform="cols")

        self._build_log_column(main_area)
        self._build_monitor_column(main_area)
        self._build_config_column(main_area)
        self._build_statusbar()

    # ------------------------------------------------------------
    # 顶部导航栏
    # ------------------------------------------------------------

    def _build_topbar(self) -> None:
        topbar = tk.Frame(
            self.root,
            bg=COLORS["bg_topbar"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            pady=6,
        )
        topbar.pack(fill="x", side="top")

        # 左侧 Logo 与标题
        brand = tk.Frame(topbar, bg=COLORS["bg_topbar"], padx=12)
        brand.pack(side="left", fill="y")

        logo = tk.Canvas(
            brand, width=34, height=34, bg=COLORS["bg_topbar"], highlightthickness=0
        )
        logo.pack(side="left", pady=2, padx=(0, 10))
        # 绘制交叉决斗双剑徽章
        logo.create_oval(2, 2, 32, 32, fill="#1f3147", outline=COLORS["accent"], width=1.5)
        logo.create_line(9, 25, 25, 9, fill="#e2e8f0", width=2.4, capstyle="round")
        logo.create_line(25, 25, 9, 9, fill=COLORS["accent"], width=2.4, capstyle="round")
        logo.create_line(11, 19, 15, 23, fill="#f59e0b", width=2)
        logo.create_line(23, 19, 19, 23, fill="#f59e0b", width=2)

        title_box = tk.Frame(brand, bg=COLORS["bg_topbar"])
        title_box.pack(side="left")
        tk.Label(
            title_box,
            text="Duel Stages Assistant v2.0",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 11, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="决斗链接多阶段自动挂机助手",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(anchor="w")

        # 右侧控制栏
        controls = tk.Frame(topbar, bg=COLORS["bg_topbar"], padx=12)
        controls.pack(side="right", fill="y")

        # 设置按钮（最右）
        FlatButton(
            controls,
            "设置",
            command=self._open_settings,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            padx=10,
            pady=4,
        ).pack(side="right", pady=4)

        # ROI 数据库显示
        self.roi_path_label = tk.Label(
            controls,
            text=self._short_path(self.config["roi_db_path"]),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            font=(MONO_FAMILY, 9),
            padx=8,
            pady=4,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            cursor="hand2",
        )
        self.roi_path_label.pack(side="right", padx=(4, 6), pady=4)
        self.roi_path_label.bind("<Button-1>", lambda _e: self._open_settings())

        tk.Label(
            controls,
            text="ROI数据库:",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        ).pack(side="right", padx=(8, 2))

        # 连接 MuMu 按钮
        self.btn_connect_mumu = FlatButton(
            controls,
            "连接 MuMu",
            command=self.connect_mumu_async,
            bg=COLORS["bg_btn_primary"],
            hover_bg=COLORS["bg_btn_primary_hover"],
            font=(FONT_FAMILY, 9, "bold"),
            padx=10,
            pady=4,
        )
        self.btn_connect_mumu.pack(side="right", padx=(0, 6), pady=4)

        # 刷新设备按钮
        self.btn_refresh_dev = FlatButton(
            controls,
            "刷新设备",
            command=self.refresh_devices_async,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            padx=9,
            pady=4,
        )
        self.btn_refresh_dev.pack(side="right", padx=(0, 6), pady=4)

        # 连接状态徽章
        self.conn_status_label = tk.Label(
            controls,
            text="● 检测中...",
            bg=COLORS["bg_topbar"],
            fg=COLORS["amber"],
            font=(FONT_FAMILY, 9, "bold"),
            padx=6,
        )
        self.conn_status_label.pack(side="right", padx=(2, 2))

        # ADB 设备下拉框
        self.device_combo = ttk.Combobox(
            controls,
            textvariable=self.device_var,
            state="readonly",
            width=22,
            style="Dark.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.device_combo.pack(side="right", padx=(4, 4), pady=4)
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)

        tk.Label(
            controls,
            text="ADB设备:",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        ).pack(side="right", padx=(0, 3))

    # ------------------------------------------------------------
    # 左栏：实时运行日志
    # ------------------------------------------------------------

    def _build_log_column(self, parent: tk.Misc) -> None:
        panel = tk.Frame(
            parent,
            bg=COLORS["bg_panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=10,
        )
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        tk.Label(
            panel,
            text="实时运行日志 (duel_stages.log)",
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # 过滤标签页
        tabs_row = tk.Frame(panel, bg=COLORS["bg_panel"])
        tabs_row.pack(fill="x", pady=(0, 8))

        tab_defs = (
            ("all", "全部日志"),
            ("actions", "动作与点击"),
            ("warn_err", "警告与错误"),
            ("compact", "精简模式"),
        )
        for key, label in tab_defs:
            btn = FlatButton(
                tabs_row,
                label,
                command=lambda k=key: self._set_log_filter(k),
                bg=COLORS["bg_btn_primary"] if key == "all" else COLORS["bg_card"],
                hover_bg=COLORS["bg_btn_primary_hover"] if key == "all" else COLORS["bg_card_hover"],
                border_color=COLORS["border"],
                font=(FONT_FAMILY, 8, "bold" if key == "all" else "normal"),
                padx=9,
                pady=4,
            )
            btn.pack(side="left", padx=(0, 5))
            self.filter_buttons[key] = btn

        # 日志操作按钮行
        tools_row = tk.Frame(panel, bg=COLORS["bg_panel"])
        tools_row.pack(fill="x", pady=(0, 8))

        FlatButton(
            tools_row,
            "清空",
            command=self._clear_logs,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            font=(FONT_FAMILY, 8),
            padx=10,
            pady=3,
        ).pack(side="left", padx=(0, 6))

        FlatButton(
            tools_row,
            "导出",
            command=self._export_logs,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            font=(FONT_FAMILY, 8),
            padx=10,
            pady=3,
        ).pack(side="left", padx=(0, 6))

        FlatButton(
            tools_row,
            "打开日志文件",
            command=self._open_log_file,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            font=(FONT_FAMILY, 8),
            padx=10,
            pady=3,
        ).pack(side="left")

        # 日志正文区
        log_frame = tk.Frame(
            panel,
            bg=COLORS["bg_log"],
            highlightthickness=1,
            highlightbackground=COLORS["border_subtle"],
        )
        log_frame.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_frame,
            bg=COLORS["bg_log"],
            fg=COLORS["text_primary"],
            font=(MONO_FAMILY, 9),
            wrap="word",
            relief="flat",
            bd=0,
            padx=8,
            pady=8,
            state="disabled",
            insertbackground=COLORS["accent"],
            selectbackground="#23486b",
            spacing1=1,
            spacing3=2,
        )
        scrollbar = ttk.Scrollbar(
            log_frame,
            orient="vertical",
            command=self.log_text.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.log_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

        # 日志着色标签
        self.log_text.tag_configure("ts", foreground="#64748b")
        self.log_text.tag_configure("INFO", foreground="#38bdf8")
        self.log_text.tag_configure("WARNING", foreground="#f59e0b")
        self.log_text.tag_configure("ERROR", foreground="#f87171")
        self.log_text.tag_configure("MATCH_OK", foreground="#4ade80")
        self.log_text.tag_configure("MATCH_FAIL", foreground="#94a3b8")
        self.log_text.tag_configure("CLICK", foreground="#22d3ee")
        self.log_text.tag_configure("ENTRY", foreground="#c084fc")
        self.log_text.tag_configure("DUEL", foreground="#34d399")
        self.log_text.tag_configure("POST", foreground="#2dd4bf")
        self.log_text.tag_configure("STAGE", foreground="#60a5fa")
        self.log_text.tag_configure("NETWORK", foreground="#fb923c")
        self.log_text.tag_configure("BODY", foreground="#d6e2f0")

        # 底部自动滚动勾选项
        footer = tk.Frame(panel, bg=COLORS["bg_panel"])
        footer.pack(fill="x", pady=(8, 0))
        self._make_checkbox(
            footer,
            "自动滚动",
            self.auto_scroll_var,
            command=self._save_config,
            bg=COLORS["bg_panel"],
        ).pack(side="left")

    # ------------------------------------------------------------
    # 中栏：运行监控 + 实时截图/ROI 匹配框画布
    # ------------------------------------------------------------

    def _build_monitor_column(self, parent: tk.Misc) -> None:
        panel = tk.Frame(
            parent,
            bg=COLORS["bg_panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=10,
        )
        panel.grid(row=0, column=1, sticky="nsew", padx=4)

        tk.Label(
            panel,
            text="运行监控",
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # 状态信息卡片
        info_card = tk.Frame(
            panel,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=10,
        )
        info_card.pack(fill="x", pady=(0, 10))

        self.mon_mode_var = tk.StringVar(value="自定义组合循环 (1→2→4)")
        self.mon_stage_var = tk.StringVar(value="待机中")
        self.mon_progress_var = tk.StringVar(value="第0轮 / 共2轮  |  当前步骤: 0/3")
        self.mon_net_time_var = tk.StringVar(value="0 / 10  |  运行耗时: 00:00:00")
        self.mon_fsm_var = tk.StringVar(value="IDLE -> 就绪")

        self._make_monitor_row(info_card, "运行模式:", self.mon_mode_var, COLORS["text_primary"])

        # 当前执行 + 状态灯
        exec_row = tk.Frame(info_card, bg=COLORS["bg_card"])
        exec_row.pack(fill="x", pady=2)
        tk.Label(
            exec_row,
            text="当前执行:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        ).pack(side="left")
        tk.Label(
            exec_row,
            textvariable=self.mon_stage_var,
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left", padx=(6, 6))
        self.mon_state_badge = tk.Label(
            exec_row,
            text="[待机 ●]",
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 9, "bold"),
        )
        self.mon_state_badge.pack(side="left")

        self._make_monitor_row(info_card, "循环进度:", self.mon_progress_var, COLORS["text_primary"])
        self._make_monitor_row(info_card, "网络恢复:", self.mon_net_time_var, COLORS["text_primary"])
        self._make_monitor_row(info_card, "状态机:", self.mon_fsm_var, COLORS["accent_soft"], mono=True)

        # 实时画面画布容器
        canvas_wrap = tk.Frame(
            panel,
            bg=COLORS["bg_log"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=4,
            pady=4,
        )
        canvas_wrap.pack(fill="both", expand=True)

        self.preview_canvas = tk.Canvas(
            canvas_wrap,
            bg=COLORS["bg_log"],
            highlightthickness=0,
        )
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._render_preview())
        self.preview_canvas.bind("<Double-Button-1>", lambda _e: self._trigger_manual_capture())

        # 画布底部勾选项
        opts = tk.Frame(panel, bg=COLORS["bg_panel"])
        opts.pack(fill="x", pady=(8, 0))
        inner_opts = tk.Frame(opts, bg=COLORS["bg_panel"])
        inner_opts.pack(anchor="center")

        self._make_checkbox(
            inner_opts,
            "显示ROI匹配框",
            self.show_roi_box_var,
            command=self._on_preview_option_changed,
            bg=COLORS["bg_panel"],
        ).pack(side="left", padx=(0, 16))

        self._make_checkbox(
            inner_opts,
            "实时捕获画面",
            self.live_capture_var,
            command=self._on_preview_option_changed,
            bg=COLORS["bg_panel"],
        ).pack(side="left")

    def _make_monitor_row(
        self,
        parent: tk.Misc,
        label: str,
        var: tk.StringVar,
        fg: str,
        *,
        mono: bool = False,
    ) -> None:
        row = tk.Frame(parent, bg=COLORS["bg_card"])
        row.pack(fill="x", pady=2)
        tk.Label(
            row,
            text=label,
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        ).pack(side="left")
        tk.Label(
            row,
            textvariable=var,
            bg=COLORS["bg_card"],
            fg=fg,
            font=(MONO_FAMILY if mono else FONT_FAMILY, 9),
            anchor="w",
        ).pack(side="left", padx=(6, 0), fill="x", expand=True)

    # ------------------------------------------------------------
    # 右栏：任务配置与模式选择（标准模式 / 可展开活动模式 / 自定义组合循环 / 全局控制）
    # ------------------------------------------------------------

    def _build_config_column(self, parent: tk.Misc) -> None:
        panel = tk.Frame(
            parent,
            bg=COLORS["bg_panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=10,
        )
        panel.grid(row=0, column=2, sticky="nsew", padx=(6, 0))

        tk.Label(
            panel,
            text="任务配置与模式选择",
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # 底部固定区：全局选项 & 开始/暂停/停止按钮（先 pack bottom 确保永远可见不裁切）
        controls_area = tk.Frame(panel, bg=COLORS["bg_panel"])
        controls_area.pack(fill="x", side="bottom", pady=(8, 0))
        self._build_global_controls(controls_area)

        # 中部可滚动配置区（支持窗口缩小时平滑滚动，正常尺寸下无需滚动条）
        scroll_host = tk.Frame(panel, bg=COLORS["bg_panel"])
        scroll_host.pack(fill="both", expand=True)

        self.cfg_canvas = tk.Canvas(
            scroll_host, bg=COLORS["bg_panel"], highlightthickness=0, bd=0
        )
        self.cfg_vscroll = ttk.Scrollbar(
            scroll_host,
            orient="vertical",
            command=self.cfg_canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.cfg_inner = tk.Frame(self.cfg_canvas, bg=COLORS["bg_panel"])
        self.cfg_window_id = self.cfg_canvas.create_window(
            (0, 0), window=self.cfg_inner, anchor="nw"
        )
        self.cfg_canvas.configure(yscrollcommand=self.cfg_vscroll.set)
        self.cfg_canvas.pack(side="left", fill="both", expand=True)

        self.cfg_inner.bind("<Configure>", self._on_cfg_content_configure)
        self.cfg_canvas.bind("<Configure>", self._on_cfg_canvas_configure)
        self._bind_mousewheel(self.cfg_canvas, self.cfg_inner)

        # 1) 标准模式卡片（基础模式一一列举：Stage 1, 2, 3, 4, 6）
        self._build_standard_card(self.cfg_inner)

        # 2) 活动模式卡片（可折叠/展开：Stage 5, 7）
        self._build_activity_card(self.cfg_inner)

        # 3) 自定义组合循环卡片（任意模式自由编排）
        self._build_custom_loop_card(self.cfg_inner)

        # 4) 通用卡组导入卡片（DLM 链接 / YDKE / YDK，支持指定人物第 N 个卡组与占用策略）
        self._build_deck_import_card(self.cfg_inner)

    def _on_cfg_content_configure(self, _event: tk.Event | None = None) -> None:
        self.cfg_canvas.configure(scrollregion=self.cfg_canvas.bbox("all"))
        req_h = self.cfg_inner.winfo_reqheight()
        vis_h = self.cfg_canvas.winfo_height()
        if vis_h <= 20:
            return
        if not self._cfg_vscroll_visible and req_h > vis_h + 12:
            self._cfg_vscroll_visible = True
            self.cfg_vscroll.pack(side="right", fill="y")
        elif self._cfg_vscroll_visible and req_h < vis_h - 12:
            self._cfg_vscroll_visible = False
            self.cfg_vscroll.pack_forget()

    def _on_cfg_canvas_configure(self, event: tk.Event) -> None:
        self.cfg_canvas.itemconfigure(self.cfg_window_id, width=event.width)
        self._on_cfg_content_configure()
        if event.width > 100 and abs(event.width - self._last_flow_width) >= 24:
            self._last_flow_width = event.width
            self._rebuild_sequence_chips()

    def _bind_mousewheel(self, canvas: tk.Canvas, container: tk.Misc) -> None:
        def _on_wheel(event: tk.Event) -> None:
            if self.cfg_inner.winfo_reqheight() > canvas.winfo_height() + 2:
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        def _enter(_e: tk.Event) -> None:
            canvas.bind_all("<MouseWheel>", _on_wheel)

        def _leave(_e: tk.Event) -> None:
            canvas.unbind_all("<MouseWheel>")

        container.bind("<Enter>", _enter)
        container.bind("<Leave>", _leave)

    def _build_standard_card(self, parent: tk.Misc) -> None:
        card = tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=10,
            pady=6,
        )
        card.pack(fill="x", pady=(0, 6))

        tk.Label(
            card,
            text="标准模式 (基础模式一一列举)",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        for stage_id in engine.STANDARD_STAGE_IDS:
            self._build_stage_row(card, stage_id)

    def _build_activity_card(self, parent: tk.Misc) -> None:
        card = tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=10,
            pady=6,
        )
        card.pack(fill="x", pady=(0, 6))

        header = tk.Frame(card, bg=COLORS["bg_card"], cursor="hand2")
        header.pack(fill="x")

        self.activity_header_label = tk.Label(
            header,
            text="▼ 活动模式 (可折叠/展开)",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
            cursor="hand2",
        )
        self.activity_header_label.pack(side="left", fill="x", expand=True)

        self.activity_count_badge = tk.Label(
            header,
            text=f"{len(engine.ACTIVITY_STAGE_IDS)} 项活动",
            bg=COLORS["bg_card"],
            fg=COLORS["purple"],
            font=(FONT_FAMILY, 8),
            cursor="hand2",
        )
        self.activity_count_badge.pack(side="right")

        header.bind("<Button-1>", lambda _e: self._toggle_activity_section())
        self.activity_header_label.bind("<Button-1>", lambda _e: self._toggle_activity_section())
        self.activity_count_badge.bind("<Button-1>", lambda _e: self._toggle_activity_section())

        self.activity_body = tk.Frame(card, bg=COLORS["bg_card"])
        for stage_id in engine.ACTIVITY_STAGE_IDS:
            self._build_stage_row(self.activity_body, stage_id)

        if self.activity_expanded:
            self.activity_body.pack(fill="x", pady=(6, 0))
        else:
            self.activity_header_label.configure(text="▶ 活动模式 (可折叠/展开)")

    def _build_stage_row(self, parent: tk.Misc, stage_id: int) -> None:
        meta = engine.STAGE_METADATA[stage_id]
        row = tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            padx=6,
            pady=2,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=COLORS["bg_card"],
        )
        row.pack(fill="x", pady=1)

        box = tk.Label(
            row,
            text="☐",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 10),
            width=2,
            cursor="hand2",
        )
        box.pack(side="left")

        title = tk.Label(
            row,
            text=f"Stage {stage_id} | {meta['name']}",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9),
            anchor="w",
            cursor="hand2",
        )
        title.pack(side="left")

        desc = tk.Label(
            row,
            text=meta["description"],
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
            anchor="e",
            cursor="hand2",
        )
        desc.pack(side="right", padx=(6, 0))

        self.stage_row_widgets[stage_id] = {
            "row": row,
            "box": box,
            "title": title,
            "desc": desc,
        }

        def _select(_event: tk.Event) -> None:
            self._select_single_stage(stage_id)

        def _context_menu(event: tk.Event) -> None:
            menu = tk.Menu(
                self.root,
                tearoff=0,
                bg=COLORS["bg_card"],
                fg=COLORS["text_primary"],
                activebackground=COLORS["bg_btn_primary"],
                activeforeground="#ffffff",
                bd=0,
            )
            menu.add_command(
                label=f"单独运行 Stage {stage_id} ({meta['short_name']})",
                command=lambda: self._select_single_stage(stage_id),
            )
            menu.add_command(
                label=f"追加到自定义循环 (+ Stage {stage_id})",
                command=lambda: self._append_stage_and_enable_loop(stage_id),
            )
            menu.tk_popup(event.x_root, event.y_root)

        def _hover_in(_event: tk.Event) -> None:
            is_selected = (
                not self.use_custom_loop_var.get()
                and self.selected_single_stage == stage_id
            )
            if not is_selected:
                for w in (row, box, title, desc):
                    w.configure(bg=COLORS["bg_card_hover"])

        def _hover_out(_event: tk.Event) -> None:
            self._update_single_row_visual(stage_id)

        for widget in (row, box, title, desc):
            widget.bind("<Button-1>", _select)
            widget.bind("<Button-3>", _context_menu)
            widget.bind("<Enter>", _hover_in)
            widget.bind("<Leave>", _hover_out)

    def _build_custom_loop_card(self, parent: tk.Misc) -> None:
        self.custom_card = tk.Frame(
            parent,
            bg=COLORS["bg_card_alt"],
            highlightthickness=2,
            highlightbackground=COLORS["border_accent"],
            padx=10,
            pady=7,
        )
        self.custom_card.pack(fill="x", pady=(0, 4))

        # 标题行
        title_row = tk.Frame(self.custom_card, bg=COLORS["bg_card_alt"])
        title_row.pack(fill="x", pady=(0, 4))

        tk.Label(
            title_row,
            text="★ 自定义组合循环 (任意模式自由编排)",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["accent_soft"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(side="left")

        # 启用开关（单选风格） + 快捷清空/重置按钮
        enable_row = tk.Frame(self.custom_card, bg=COLORS["bg_card_alt"], cursor="hand2")
        enable_row.pack(fill="x", pady=(0, 4))
        self.custom_radio_icon = tk.Label(
            enable_row,
            text="◉",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["accent"],
            font=(FONT_FAMILY, 10),
            cursor="hand2",
        )
        self.custom_radio_icon.pack(side="left", padx=(0, 4))
        self.custom_radio_text = tk.Label(
            enable_row,
            text="启用自定义组合循环",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
            cursor="hand2",
        )
        self.custom_radio_text.pack(side="left")

        reset_lbl = tk.Label(
            enable_row,
            text="默认(1→2→4)",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
            cursor="hand2",
        )
        reset_lbl.pack(side="right", padx=(6, 0))
        reset_lbl.bind("<Button-1>", lambda _e: self._reset_default_sequence())
        reset_lbl.bind("<Enter>", lambda _e: reset_lbl.configure(fg=COLORS["accent"]))
        reset_lbl.bind("<Leave>", lambda _e: reset_lbl.configure(fg=COLORS["text_muted"]))

        clear_lbl = tk.Label(
            enable_row,
            text="清空",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
            cursor="hand2",
        )
        clear_lbl.pack(side="right", padx=(0, 4))
        clear_lbl.bind("<Button-1>", lambda _e: self._clear_sequence())
        clear_lbl.bind("<Enter>", lambda _e: clear_lbl.configure(fg=COLORS["red"]))
        clear_lbl.bind("<Leave>", lambda _e: clear_lbl.configure(fg=COLORS["text_muted"]))

        for w in (enable_row, self.custom_radio_icon, self.custom_radio_text):
            w.bind("<Button-1>", lambda _e: self._enable_custom_loop())

        tk.Label(
            self.custom_card,
            text="执行序列 (可添加/排序):",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 5))

        # 芯片流式容器（自动换行，支持任意数量阶段）
        self.sequence_flow = tk.Frame(self.custom_card, bg=COLORS["bg_card_alt"])
        self.sequence_flow.pack(fill="x", pady=(0, 8))

        # 参数行：循环轮次 & 轮间休眠
        params_row = tk.Frame(self.custom_card, bg=COLORS["bg_card_alt"])
        params_row.pack(fill="x", pady=(0, 6))

        tk.Label(
            params_row,
            text="循环轮次:",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        rounds_spin = tk.Spinbox(
            params_row,
            from_=0,
            to=999,
            textvariable=self.loop_rounds_var,
            width=4,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            buttonbackground=COLORS["bg_btn"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(MONO_FAMILY, 9),
            command=self._on_loop_param_changed,
        )
        rounds_spin.pack(side="left", padx=(5, 4), ipady=1)
        rounds_spin.bind("<KeyRelease>", lambda _e: self._on_loop_param_changed())

        tk.Label(
            params_row,
            text="轮 (0为无限)",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left", padx=(0, 8))

        tk.Label(
            params_row,
            text="|",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["border"],
            font=(FONT_FAMILY, 9),
        ).pack(side="left", padx=(0, 8))

        tk.Label(
            params_row,
            text="轮间休眠:",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        rest_spin = tk.Spinbox(
            params_row,
            from_=0,
            to=1440,
            textvariable=self.loop_rest_var,
            width=4,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            buttonbackground=COLORS["bg_btn"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(MONO_FAMILY, 9),
            command=self._on_loop_param_changed,
        )
        rest_spin.pack(side="left", padx=(5, 4), ipady=1)
        rest_spin.bind("<KeyRelease>", lambda _e: self._on_loop_param_changed())

        tk.Label(
            params_row,
            text="分钟",
            bg=COLORS["bg_card_alt"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        # 自动关机复选框
        self._make_checkbox(
            self.custom_card,
            "组合循环结束后自动关机",
            self.auto_shutdown_var,
            command=self._save_config,
            bg=COLORS["bg_card_alt"],
        ).pack(anchor="w")

    def _build_deck_import_card(self, parent: tk.Misc) -> None:
        card = tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=10,
            pady=7,
        )
        card.pack(fill="x", pady=(4, 4))

        header = tk.Frame(card, bg=COLORS["bg_card"], cursor="hand2")
        header.pack(fill="x")

        self.deck_header_label = tk.Label(
            header,
            text="▼ 通用卡组导入 (DLM 网址 / YDKE / YDK)",
            bg=COLORS["bg_card"],
            fg=COLORS["teal"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
            cursor="hand2",
        )
        self.deck_header_label.pack(side="left", fill="x", expand=True)

        self.deck_header_badge = tk.Label(
            header,
            text="离线库 · 缺卡自动预设",
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
            cursor="hand2",
        )
        self.deck_header_badge.pack(side="right")

        for w in (header, self.deck_header_label, self.deck_header_badge):
            w.bind("<Button-1>", lambda _e: self._toggle_deck_import_section())

        self.deck_import_body = tk.Frame(card, bg=COLORS["bg_card"])

        # 1) 卡组来源输入框 + 浏览按钮
        src_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        src_row.pack(fill="x", pady=(0, 5))
        tk.Label(
            src_row,
            text="卡组来源 (粘贴 DLM 网址 / ydke:// 或选择 .ydk):",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 3))

        src_input_row = tk.Frame(src_row, bg=COLORS["bg_card"])
        src_input_row.pack(fill="x")
        src_entry = tk.Entry(
            src_input_row,
            textvariable=self.deck_source_var,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
            font=(MONO_FAMILY, 9),
        )
        src_entry.pack(side="left", fill="x", expand=True, ipady=4)
        src_entry.bind("<FocusOut>", lambda _e: self._save_config())

        FlatButton(
            src_input_row,
            "浏览 .ydk",
            command=self._browse_deck_file,
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            font=(FONT_FAMILY, 8),
            padx=8,
            pady=4,
        ).pack(side="left", padx=(6, 0))

        # 2) 目标人物与第 N 个卡组
        target_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        target_row.pack(fill="x", pady=(0, 4))

        tk.Label(
            target_row,
            text="世界:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        world_values = ("自动", *deck_importer.WORLD_ORDER, "当前人物")
        self.deck_world_combo = ttk.Combobox(
            target_row,
            textvariable=self.deck_world_var,
            values=world_values,
            state="readonly",
            width=8,
            style="Dark.TCombobox",
            font=(FONT_FAMILY, 8),
        )
        self.deck_world_combo.pack(side="left", padx=(4, 8))
        self.deck_world_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_config())

        tk.Label(
            target_row,
            text="人物:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        self.deck_char_combo = ttk.Combobox(
            target_row,
            textvariable=self.deck_character_var,
            values=deck_importer.COMMON_CHARACTER_SUGGESTIONS,
            state="normal",
            width=11,
            style="Dark.TCombobox",
            font=(FONT_FAMILY, 8),
        )
        self.deck_char_combo.pack(side="left", padx=(4, 8), fill="x", expand=True)
        self.deck_char_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_config())
        self.deck_char_combo.bind("<FocusOut>", lambda _e: self._save_config())

        tk.Label(
            target_row,
            text="第",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        self.deck_slot_spin = tk.Spinbox(
            target_row,
            from_=1,
            to=12,
            textvariable=self.deck_slot_var,
            width=3,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            buttonbackground=COLORS["bg_btn"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(MONO_FAMILY, 9),
            command=self._save_config,
        )
        self.deck_slot_spin.pack(side="left", padx=(3, 3), ipady=1)
        self.deck_slot_spin.bind("<FocusOut>", lambda _e: self._save_config())

        tk.Label(
            target_row,
            text="个卡组",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        # 快速跳过跳转勾选项 + 提示
        cur_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        cur_row.pack(fill="x", pady=(0, 5))
        self._make_checkbox(
            cur_row,
            "直接导入当前已打开的单卡组编辑页（不自动切换人物与槽位）",
            self.deck_use_current_var,
            command=self._on_deck_target_mode_changed,
            bg=COLORS["bg_card"],
        ).pack(side="left")

        # 3) 卡组名称 & 技能覆盖（留空自动取链接解析值）
        meta_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        meta_row.pack(fill="x", pady=(0, 5))

        tk.Label(
            meta_row,
            text="卡组名:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")
        name_entry = tk.Entry(
            meta_row,
            textvariable=self.deck_name_var,
            width=14,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(FONT_FAMILY, 8),
        )
        name_entry.pack(side="left", padx=(4, 8), fill="x", expand=True, ipady=3)
        name_entry.bind("<FocusOut>", lambda _e: self._save_config())

        tk.Label(
            meta_row,
            text="技能:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")
        skill_entry = tk.Entry(
            meta_row,
            textvariable=self.deck_skill_var,
            width=14,
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            font=(FONT_FAMILY, 8),
        )
        skill_entry.pack(side="left", padx=(4, 0), fill="x", expand=True, ipady=3)
        skill_entry.bind("<FocusOut>", lambda _e: self._save_config())

        # 4) 占用覆盖策略（三选一）
        policy_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        policy_row.pack(fill="x", pady=(0, 5))
        tk.Label(
            policy_row,
            text="槽位已有卡组时:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        self.deck_overwrite_combo = ttk.Combobox(
            policy_row,
            textvariable=self.deck_overwrite_label_var,
            values=tuple(label for _, label in OVERWRITE_POLICY_LABELS),
            state="readonly",
            style="Dark.TCombobox",
            font=(FONT_FAMILY, 8),
        )
        self.deck_overwrite_combo.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.deck_overwrite_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_config())

        # 5) 底部勾选 + 开始导入按钮
        action_row = tk.Frame(self.deck_import_body, bg=COLORS["bg_card"])
        action_row.pack(fill="x", pady=(2, 0))

        self._make_checkbox(
            action_row,
            "自动导入技能",
            self.deck_auto_skill_var,
            command=self._save_config,
            bg=COLORS["bg_card"],
        ).pack(side="left", padx=(0, 10))

        self._make_checkbox(
            action_row,
            "导入后保存",
            self.deck_auto_save_var,
            command=self._save_config,
            bg=COLORS["bg_card"],
        ).pack(side="left")

        self.btn_import_deck = FlatButton(
            action_row,
            "⬇  开始导入卡组",
            command=self.start_deck_import,
            bg=COLORS["bg_btn_primary"],
            hover_bg=COLORS["bg_btn_primary_hover"],
            disabled_bg="#1d354c",
            fg="#ffffff",
            font=(FONT_FAMILY, 9, "bold"),
            padx=14,
            pady=5,
        )
        self.btn_import_deck.pack(side="right")

        self._on_deck_target_mode_changed(save=False)
        if self.deck_import_expanded:
            self.deck_import_body.pack(fill="x", pady=(6, 0))
        else:
            self.deck_header_label.configure(text="▶ 通用卡组导入 (DLM 网址 / YDKE / YDK)")

    def _toggle_deck_import_section(self) -> None:
        self.deck_import_expanded = not self.deck_import_expanded
        if self.deck_import_expanded:
            self.deck_header_label.configure(text="▼ 通用卡组导入 (DLM 网址 / YDKE / YDK)")
            self.deck_import_body.pack(fill="x", pady=(6, 0))
        else:
            self.deck_header_label.configure(text="▶ 通用卡组导入 (DLM 网址 / YDKE / YDK)")
            self.deck_import_body.pack_forget()
        self._save_config()

    def _on_deck_target_mode_changed(self, save: bool = True) -> None:
        use_cur = bool(self.deck_use_current_var.get())
        self.deck_world_combo.configure(state="disabled" if use_cur else "readonly")
        self.deck_char_combo.configure(state="disabled" if use_cur else "normal")
        self.deck_slot_spin.configure(state="disabled" if use_cur else "normal")
        if save:
            self._save_config()

    def _browse_deck_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择卡组文件 (.ydk / .json)",
            filetypes=[("Deck Files", "*.ydk;*.json"), ("All Files", "*.*")],
        )
        if path:
            self.deck_source_var.set(path)
            self._save_config()

    def _build_global_controls(self, parent: tk.Misc) -> None:
        tk.Label(
            parent,
            text="全局选项 & 控制",
            bg=COLORS["bg_panel"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        opts_row = tk.Frame(parent, bg=COLORS["bg_panel"])
        opts_row.pack(fill="x", pady=(0, 10))

        self.net_chk = self._make_checkbox(
            opts_row,
            f"自动处理网络异常 (上限{self.config['max_network_recoveries']}次)",
            self.auto_network_var,
            command=self._on_global_option_changed,
            bg=COLORS["bg_panel"],
        )
        self.net_chk.pack(side="left", padx=(0, 14))

        self._make_checkbox(
            opts_row,
            "启用自动决斗负样本检测",
            self.negative_check_var,
            command=self._on_global_option_changed,
            bg=COLORS["bg_panel"],
        ).pack(side="left")

        # 三个核心动作按钮
        btn_row = tk.Frame(parent, bg=COLORS["bg_panel"])
        btn_row.pack(fill="x")
        btn_row.grid_columnconfigure(0, weight=42)
        btn_row.grid_columnconfigure(1, weight=28)
        btn_row.grid_columnconfigure(2, weight=30)

        self.btn_start = FlatButton(
            btn_row,
            "▶  开始运行",
            command=self.start_execution,
            bg=COLORS["bg_start"],
            hover_bg=COLORS["bg_start_hover"],
            disabled_bg=COLORS["bg_start_disabled"],
            fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"),
            pady=9,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.btn_pause = FlatButton(
            btn_row,
            "❚❚  暂停",
            command=self.toggle_pause,
            bg=COLORS["bg_pause"],
            hover_bg=COLORS["bg_pause_hover"],
            disabled_bg="#222e3d",
            fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"),
            pady=9,
        )
        self.btn_pause.grid(row=0, column=1, sticky="ew", padx=3)
        self.btn_pause.set_enabled(False)

        self.btn_stop = FlatButton(
            btn_row,
            "■  停止运行",
            command=self.stop_execution,
            bg=COLORS["bg_stop"],
            hover_bg=COLORS["bg_stop_hover"],
            disabled_bg=COLORS["bg_stop_disabled"],
            fg="#ffffff",
            font=(FONT_FAMILY, 10, "bold"),
            pady=9,
        )
        self.btn_stop.grid(row=0, column=2, sticky="ew", padx=(6, 0))
        self.btn_stop.set_enabled(False)

    # ------------------------------------------------------------
    # 底部状态栏
    # ------------------------------------------------------------

    def _build_statusbar(self) -> None:
        bar = tk.Frame(
            self.root,
            bg=COLORS["bg_topbar"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=12,
            pady=4,
        )
        bar.pack(fill="x", side="bottom")

        self.sb_left = tk.Label(
            bar,
            text="",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.sb_left.pack(side="left")

        self.sb_right = tk.Label(
            bar,
            text="",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 8),
            anchor="e",
        )
        self.sb_right.pack(side="right")

        self.sb_center = tk.Label(
            bar,
            text="",
            bg=COLORS["bg_topbar"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
            anchor="center",
        )
        self.sb_center.pack(side="left", expand=True)

    # ------------------------------------------------------------
    # 通用辅助控件
    # ------------------------------------------------------------

    @staticmethod
    def _make_checkbox(
        parent: tk.Misc,
        text: str,
        variable: tk.BooleanVar,
        *,
        command: Any = None,
        bg: str = COLORS["bg_panel"],
    ) -> tk.Checkbutton:
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            command=command,
            bg=bg,
            fg=COLORS["text_primary"],
            activebackground=bg,
            activeforeground=COLORS["text_primary"],
            selectcolor=COLORS["bg_input"],
            font=(FONT_FAMILY, 8),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )

    @staticmethod
    def _short_path(path_str: str) -> str:
        try:
            rel = Path(path_str).resolve().relative_to(engine.APP_DIR.resolve())
            return f"./{rel.as_posix()}"
        except Exception:
            if len(path_str) > 36:
                return "..." + path_str[-33:]
            return path_str

    def _get_template_count(self) -> int:
        try:
            return len(engine.manager.names())
        except Exception:
            return 0

    def _current_mode_summary(self) -> str:
        if self.use_custom_loop_var.get():
            seq = engine.format_loop_summary(self.custom_sequence) if self.custom_sequence else "空"
            return f"自定义组合循环 ({seq})"
        meta = engine.STAGE_METADATA.get(self.selected_single_stage, {})
        return f"单阶段模式 (Stage {self.selected_single_stage} {meta.get('short_name', '')})"

    # ------------------------------------------------------------
    # 模式选择 / 活动模式折叠 / 自定义循环编排交互
    # ------------------------------------------------------------

    def _toggle_activity_section(self) -> None:
        self.activity_expanded = not self.activity_expanded
        if self.activity_expanded:
            self.activity_header_label.configure(text="▼ 活动模式 (可折叠/展开)")
            self.activity_body.pack(fill="x", pady=(6, 0))
        else:
            self.activity_header_label.configure(text="▶ 活动模式 (可折叠/展开)")
            self.activity_body.pack_forget()
        self._save_config()

    def _select_single_stage(self, stage_id: int) -> None:
        self.selected_single_stage = stage_id
        self.use_custom_loop_var.set(False)
        self._refresh_mode_ui()
        self._save_config()

    def _enable_custom_loop(self) -> None:
        self.use_custom_loop_var.set(True)
        self._refresh_mode_ui()
        self._save_config()

    def _append_stage_and_enable_loop(self, stage_id: int) -> None:
        self.custom_sequence.append(stage_id)
        self.use_custom_loop_var.set(True)
        self._refresh_mode_ui()
        self._save_config()

    def _remove_sequence_index(self, index: int) -> None:
        if 0 <= index < len(self.custom_sequence):
            self.custom_sequence.pop(index)
            self._refresh_mode_ui()
            self._save_config()

    def _move_sequence_index(self, index: int, delta: int) -> None:
        target = index + delta
        if 0 <= index < len(self.custom_sequence) and 0 <= target < len(self.custom_sequence):
            self.custom_sequence[index], self.custom_sequence[target] = (
                self.custom_sequence[target],
                self.custom_sequence[index],
            )
            self._refresh_mode_ui()
            self._save_config()

    def _reset_default_sequence(self) -> None:
        self.custom_sequence = [1, 2, 4]
        self.use_custom_loop_var.set(True)
        self._refresh_mode_ui()
        self._save_config()

    def _clear_sequence(self) -> None:
        self.custom_sequence = []
        self._refresh_mode_ui()
        self._save_config()

    def _show_add_stage_menu(self, anchor_widget: tk.Misc) -> None:
        menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["bg_btn_primary"],
            activeforeground="#ffffff",
            disabledforeground=COLORS["text_muted"],
            bd=1,
            relief="solid",
            font=(FONT_FAMILY, 9),
        )
        menu.add_command(label="── 标准模式 ──", state="disabled")
        for sid in engine.STANDARD_STAGE_IDS:
            m = engine.STAGE_METADATA[sid]
            menu.add_command(
                label=f"  Stage {sid} | {m['name']}",
                command=lambda s=sid: self._append_stage_and_enable_loop(s),
            )
        menu.add_separator()
        menu.add_command(label="── 活动模式 ──", state="disabled")
        for sid in engine.ACTIVITY_STAGE_IDS:
            m = engine.STAGE_METADATA[sid]
            menu.add_command(
                label=f"  Stage {sid} | {m['name']}",
                command=lambda s=sid: self._append_stage_and_enable_loop(s),
            )

        x = anchor_widget.winfo_rootx()
        y = anchor_widget.winfo_rooty() + anchor_widget.winfo_height() + 2
        menu.tk_popup(x, y)

    def _update_single_row_visual(self, stage_id: int) -> None:
        widgets = self.stage_row_widgets.get(stage_id)
        if not widgets:
            return
        is_selected = (
            not self.use_custom_loop_var.get()
            and self.selected_single_stage == stage_id
        )
        bg = COLORS["bg_card_selected"] if is_selected else COLORS["bg_card"]
        border = COLORS["border_accent"] if is_selected else COLORS["bg_card"]
        box_txt = "☑" if is_selected else "☐"
        box_fg = COLORS["accent"] if is_selected else COLORS["text_secondary"]
        title_fg = "#ffffff" if is_selected else COLORS["text_primary"]

        widgets["row"].configure(bg=bg, highlightbackground=border)
        widgets["box"].configure(text=box_txt, bg=bg, fg=box_fg)
        widgets["title"].configure(bg=bg, fg=title_fg)
        widgets["desc"].configure(bg=bg)

    def _refresh_mode_ui(self) -> None:
        custom_on = bool(self.use_custom_loop_var.get())
        for sid in self.stage_row_widgets:
            self._update_single_row_visual(sid)

        if custom_on:
            self.custom_card.configure(highlightbackground=COLORS["border_accent"])
            self.custom_radio_icon.configure(text="◉", fg=COLORS["accent"])
            self.custom_radio_text.configure(fg=COLORS["text_primary"])
        else:
            self.custom_card.configure(highlightbackground=COLORS["border"])
            self.custom_radio_icon.configure(text="○", fg=COLORS["text_muted"])
            self.custom_radio_text.configure(fg=COLORS["text_secondary"])

        self._rebuild_sequence_chips()
        if not self.is_running:
            self._refresh_monitor_card()
        self._refresh_status_bar()

    def _rebuild_sequence_chips(self) -> None:
        for child in self.sequence_flow.winfo_children():
            child.destroy()

        avail_w = max(360, (self._last_flow_width - 36) if self._last_flow_width > 100 else 480)
        chip_est_w = 108
        per_row = max(4, avail_w // chip_est_w)

        row_frame = tk.Frame(self.sequence_flow, bg=COLORS["bg_card_alt"])
        row_frame.pack(fill="x", pady=2)
        col_count = 0

        for idx, sid in enumerate(self.custom_sequence):
            if col_count >= per_row:
                row_frame = tk.Frame(self.sequence_flow, bg=COLORS["bg_card_alt"])
                row_frame.pack(fill="x", pady=2)
                col_count = 0

            meta = engine.STAGE_METADATA[sid]
            is_act = meta["category"] == "activity"
            chip_bg = COLORS["bg_chip_activity"] if is_act else COLORS["bg_chip"]
            chip_border = COLORS["border_activity"] if is_act else "#37506d"

            chip = tk.Frame(
                row_frame,
                bg=chip_bg,
                highlightthickness=1,
                highlightbackground=chip_border,
                padx=5,
                pady=2,
            )
            chip.pack(side="left")

            top = tk.Frame(chip, bg=chip_bg)
            top.pack(fill="x")
            tk.Label(
                top,
                text=f"Stage {sid}",
                bg=chip_bg,
                fg=COLORS["text_primary"],
                font=(FONT_FAMILY, 8, "bold"),
            ).pack(side="left", padx=(0, 3))

            del_btn = tk.Label(
                top,
                text="×",
                bg=chip_bg,
                fg=COLORS["text_secondary"],
                font=(FONT_FAMILY, 8, "bold"),
                cursor="hand2",
                padx=1,
            )
            del_btn.pack(side="right")
            del_btn.bind("<Button-1>", lambda _e, i=idx: self._remove_sequence_index(i))
            del_btn.bind("<Enter>", lambda _e, w=del_btn: w.configure(fg=COLORS["red"]))
            del_btn.bind("<Leave>", lambda _e, w=del_btn: w.configure(fg=COLORS["text_secondary"]))

            bottom = tk.Frame(chip, bg=chip_bg)
            bottom.pack(fill="x")

            if idx > 0:
                left_btn = tk.Label(
                    bottom,
                    text="‹",
                    bg=chip_bg,
                    fg=COLORS["text_muted"],
                    font=(FONT_FAMILY, 8, "bold"),
                    cursor="hand2",
                )
                left_btn.pack(side="left")
                left_btn.bind("<Button-1>", lambda _e, i=idx: self._move_sequence_index(i, -1))
                left_btn.bind("<Enter>", lambda _e, w=left_btn: w.configure(fg=COLORS["accent"]))
                left_btn.bind("<Leave>", lambda _e, w=left_btn: w.configure(fg=COLORS["text_muted"]))

            tk.Label(
                bottom,
                text=meta["short_name"],
                bg=chip_bg,
                fg=COLORS["purple"] if is_act else COLORS["text_secondary"],
                font=(FONT_FAMILY, 8),
                padx=2,
            ).pack(side="left", expand=True)

            if idx < len(self.custom_sequence) - 1:
                right_btn = tk.Label(
                    bottom,
                    text="›",
                    bg=chip_bg,
                    fg=COLORS["text_muted"],
                    font=(FONT_FAMILY, 8, "bold"),
                    cursor="hand2",
                )
                right_btn.pack(side="right")
                right_btn.bind("<Button-1>", lambda _e, i=idx: self._move_sequence_index(i, 1))
                right_btn.bind("<Enter>", lambda _e, w=right_btn: w.configure(fg=COLORS["accent"]))
                right_btn.bind("<Leave>", lambda _e, w=right_btn: w.configure(fg=COLORS["text_muted"]))

            # 箭头
            tk.Label(
                row_frame,
                text="→",
                bg=COLORS["bg_card_alt"],
                fg=COLORS["text_muted"],
                font=(FONT_FAMILY, 8),
                padx=3,
            ).pack(side="left")

            col_count += 1

        if col_count >= per_row:
            row_frame = tk.Frame(self.sequence_flow, bg=COLORS["bg_card_alt"])
            row_frame.pack(fill="x", pady=2)

        add_btn = FlatButton(
            row_frame,
            "+ 添加阶段 ▾",
            bg=COLORS["bg_btn"],
            hover_bg=COLORS["bg_btn_hover"],
            border_color=COLORS["border"],
            fg=COLORS["accent_soft"],
            font=(FONT_FAMILY, 8, "bold"),
            padx=7,
            pady=6,
        )
        add_btn._command = lambda w=add_btn: self._show_add_stage_menu(w)
        add_btn.pack(side="left")

    def _on_loop_param_changed(self) -> None:
        self._save_config()
        if not self.is_running:
            self._refresh_monitor_card()

    def _on_global_option_changed(self) -> None:
        self._apply_config_to_engine()
        self._save_config()
        engine.logger.info(
            "[Config] 全局选项已更新：网络自动恢复=%s，自动决斗负样本检测=%s",
            "开启" if self.auto_network_var.get() else "关闭",
            "开启" if self.negative_check_var.get() else "关闭",
        )

    def _on_preview_option_changed(self) -> None:
        self._save_config()
        self._render_preview()

    # ------------------------------------------------------------
    # ADB 设备检测与连接（后台线程，绝不阻塞 UI）
    # ------------------------------------------------------------

    @staticmethod
    def _format_device_display(serial: str) -> str:
        if serial.startswith("127.0.0.1:16384") or serial.startswith("127.0.0.1:7555") or serial.startswith("127.0.0.1:164"):
            return f"{serial} (MuMu模拟器)"
        return serial

    def refresh_devices_async(self) -> None:
        if self._adb_busy:
            return
        self._adb_busy = True
        self.conn_status_label.configure(text="● 检测中...", fg=COLORS["amber"])
        self.btn_refresh_dev.set_enabled(False)

        def _worker() -> None:
            rows: list[tuple[str, str]] = []
            err: str | None = None
            try:
                rows = engine.list_adb_device_rows()
            except Exception as error:
                err = str(error)
            self.root.after(0, lambda: self._on_devices_refreshed(rows, err))

        threading.Thread(target=_worker, daemon=True).start()

    def connect_mumu_async(self) -> None:
        if self._adb_busy:
            return
        self._adb_busy = True
        self.conn_status_label.configure(text="● 正在连接 MuMu...", fg=COLORS["amber"])
        self.btn_connect_mumu.set_enabled(False)
        self.btn_refresh_dev.set_enabled(False)
        engine.logger.info("[ADB] 正在尝试连接 MuMu 模拟器...")

        def _worker() -> None:
            rows: list[tuple[str, str]] = []
            err: str | None = None
            try:
                engine.connect_mumu_devices()
                engine.connect_adb_targets()
                rows = engine.list_adb_device_rows()
            except Exception as error:
                err = str(error)
            self.root.after(0, lambda: self._on_devices_refreshed(rows, err, from_connect=True))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_devices_refreshed(
        self,
        rows: list[tuple[str, str]],
        err: str | None,
        from_connect: bool = False,
    ) -> None:
        self._adb_busy = False
        self.btn_refresh_dev.set_enabled(True)
        self.btn_connect_mumu.set_enabled(True)

        online_serials = [serial for serial, state in rows if state == "device"]
        self.device_display_to_serial.clear()
        display_values: list[str] = []
        for serial in online_serials:
            label = self._format_device_display(serial)
            self.device_display_to_serial[label] = serial
            display_values.append(label)

        self.device_combo["values"] = display_values

        if online_serials:
            if self.selected_device_serial not in online_serials:
                self.selected_device_serial = online_serials[0]
            self.device_var.set(self._format_device_display(self.selected_device_serial))
            self.device_online = True
            self.conn_status_label.configure(text="● 已连接 (Connected)", fg=COLORS["green"])
            engine.configure_runtime(device=self.selected_device_serial, device_explicit=True)
            self._save_config()
            if from_connect:
                engine.logger.info("[ADB] MuMu 连接成功，当前设备：%s", self.selected_device_serial)
        else:
            self.device_online = False
            self.device_var.set("未检测到在线设备")
            self.conn_status_label.configure(text="● 未连接 (Disconnected)", fg=COLORS["red"])
            if err:
                engine.logger.warning("[ADB] 设备刷新失败：%s", err)
            elif from_connect:
                engine.logger.warning("[ADB] 未发现在线 MuMu 设备，请确认模拟器已开启 ADB 调试")

        self._refresh_status_bar()

    def _on_device_selected(self, _event: tk.Event) -> None:
        display = self.device_var.get()
        serial = self.device_display_to_serial.get(display)
        if serial:
            self.selected_device_serial = serial
            engine.configure_runtime(device=serial, device_explicit=True)
            self._save_config()
            engine.logger.info("[ADB] 已切换目标设备：%s", serial)
            self._refresh_status_bar()

    # ------------------------------------------------------------
    # 执行控制：开始 / 暂停 / 继续 / 停止
    # ------------------------------------------------------------

    def start_execution(self) -> None:
        if self.is_running:
            return

        use_custom = bool(self.use_custom_loop_var.get())
        if use_custom and not self.custom_sequence:
            messagebox.showwarning("序列为空", "自定义组合循环中尚未添加任何阶段，请先点击「+ 添加阶段」。", parent=self.root)
            return

        try:
            rounds = max(0, int(self.loop_rounds_var.get()))
        except Exception:
            rounds = 2
            self.loop_rounds_var.set(2)

        try:
            rest_minutes = max(0, int(self.loop_rest_var.get()))
        except Exception:
            rest_minutes = 5
            self.loop_rest_var.set(5)

        auto_shutdown = bool(self.auto_shutdown_var.get())
        if use_custom and auto_shutdown and rounds == 0:
            messagebox.showinfo(
                "提示",
                "循环轮次为 0（无限循环）时不会自动关机；如需结束后自动关机，请设置具体轮次。",
                parent=self.root,
            )

        self._apply_config_to_engine()
        self._save_config()
        engine.reset_execution_control()

        self.is_running = True
        self.is_paused = False
        self.current_task_kind = "stage"
        self.run_started_at = time.monotonic()
        self.paused_accumulated = 0.0
        self.pause_started_at = None

        self.btn_start.set_enabled(False)
        self.btn_import_deck.set_enabled(False)
        self.btn_pause.set_enabled(True)
        self.btn_pause.configure(text="❚❚  暂停")
        self.btn_pause.set_colors(bg=COLORS["bg_pause"], hover_bg=COLORS["bg_pause_hover"])
        self.btn_stop.set_enabled(True)

        sequence_copy = list(self.custom_sequence)
        single_stage = int(self.selected_single_stage)

        def _worker() -> None:
            exit_state = "idle"
            try:
                with engine.runtime_execution_lock():
                    engine.wait_until_device_ready()
                    if use_custom:
                        engine.run_custom_loop(
                            sequence_copy,
                            rounds=rounds,
                            rest_minutes=rest_minutes,
                            auto_shutdown=auto_shutdown,
                        )
                        engine.update_runtime_state(
                            run_state="idle", state_machine="COMPLETED -> 自定义循环完成"
                        )
                    else:
                        ok = engine.run_selected_stage(single_stage)
                        if not ok and not engine.is_stop_requested():
                            exit_state = "error"
            except engine.StopRequested:
                engine.logger.info("[Control] 任务已由用户手动停止")
                engine.update_runtime_state(run_state="idle", state_machine="STOPPED -> 用户已停止")
            except SystemExit as error:
                engine.logger.error("[Error] 任务中止：%s", error)
                engine.update_runtime_state(run_state="error", state_machine=f"ERROR -> {error}")
                exit_state = "error"
            except Exception as error:
                engine.logger.exception("[Error] 执行出现异常：%s", error)
                engine.update_runtime_state(run_state="error", state_machine=f"ERROR -> {error}")
                exit_state = "error"
            finally:
                self.root.after(0, lambda: self._on_execution_finished(exit_state))

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()
        self._refresh_monitor_card()
        self._refresh_status_bar()

    def toggle_pause(self) -> None:
        if not self.is_running:
            return
        if not self.is_paused:
            self.is_paused = True
            self.pause_started_at = time.monotonic()
            engine.request_pause()
            self.btn_pause.configure(text="▶  继续")
            self.btn_pause.set_colors(bg=COLORS["bg_resume"], hover_bg=COLORS["bg_resume_hover"])
            engine.logger.info("[Control] 已请求暂停（将在当前原子操作完成后挂起）")
        else:
            self.is_paused = False
            if self.pause_started_at is not None:
                self.paused_accumulated += time.monotonic() - self.pause_started_at
                self.pause_started_at = None
            engine.request_resume()
            self.btn_pause.configure(text="❚❚  暂停")
            self.btn_pause.set_colors(bg=COLORS["bg_pause"], hover_bg=COLORS["bg_pause_hover"])
            engine.logger.info("[Control] 已恢复继续执行")
        self._refresh_monitor_card()
        self._refresh_status_bar()

    def stop_execution(self) -> None:
        if not self.is_running:
            return
        engine.request_stop()
        self.btn_pause.set_enabled(False)
        self.btn_stop.set_enabled(False)
        engine.logger.info("[Control] 正在停止当前任务...")
        self._refresh_monitor_card()
        self._refresh_status_bar()

    def _prompt_occupied_deck_threadsafe(self, info: dict[str, Any]) -> str:
        """在后台卡组导入线程中安全弹出 Tk 占用确认窗口并阻塞等待用户选择。"""
        done_event = threading.Event()
        holder: dict[str, str] = {"decision": "skip"}

        def _show_dialog() -> None:
            try:
                dlg = OccupiedDeckDialog(self.root, info)
                self.root.wait_window(dlg)
                decision = dlg.decision
                holder["decision"] = decision
                # 若用户选择了「始终覆盖（记住）」或「始终不覆盖（记住）」，立即同步 UI 下拉框并持久化
                if decision in OVERWRITE_CODE_TO_LABEL:
                    self.deck_overwrite_label_var.set(OVERWRITE_CODE_TO_LABEL[decision])
                    self._save_config()
                    engine.logger.info(
                        "[DeckImport] 已更新默认占用处理策略为：%s",
                        OVERWRITE_CODE_TO_LABEL[decision],
                    )
            finally:
                done_event.set()

        self.root.after(0, _show_dialog)
        while not done_event.wait(0.15):
            if engine.is_stop_requested():
                return "skip"
        return holder["decision"]

    def start_deck_import(self) -> None:
        if self.is_running:
            messagebox.showwarning("任务运行中", "当前有正在运行的挂机或导入任务，请先停止后再导入卡组。", parent=self.root)
            return

        source = self.deck_source_var.get().strip()
        if not source:
            messagebox.showwarning(
                "缺少卡组来源",
                "请先粘贴 Duel Links Meta 卡组网址、ydke:// 代码，或点击「浏览 .ydk」选择卡组文件。",
                parent=self.root,
            )
            return

        use_current = bool(self.deck_use_current_var.get())
        world = self.deck_world_var.get().strip()
        character = self.deck_character_var.get().strip()
        try:
            slot_index = max(1, min(15, int(self.deck_slot_var.get())))
        except Exception:
            slot_index = 1
            self.deck_slot_var.set(1)

        deck_name = self.deck_name_var.get().strip()
        skill = self.deck_skill_var.get().strip()
        import_skill = bool(self.deck_auto_skill_var.get())
        auto_save = bool(self.deck_auto_save_var.get())
        overwrite_policy = OVERWRITE_LABEL_TO_CODE.get(
            self.deck_overwrite_label_var.get(),
            deck_importer.OVERWRITE_ASK,
        )

        self._apply_config_to_engine()
        self._save_config()
        engine.reset_execution_control()

        self.is_running = True
        self.is_paused = False
        self.current_task_kind = "deck_import"
        self.run_started_at = time.monotonic()
        self.paused_accumulated = 0.0
        self.pause_started_at = None

        self.btn_start.set_enabled(False)
        self.btn_import_deck.set_enabled(False)
        self.btn_pause.set_enabled(True)
        self.btn_pause.configure(text="❚❚  暂停")
        self.btn_pause.set_colors(bg=COLORS["bg_pause"], hover_bg=COLORS["bg_pause_hover"])
        self.btn_stop.set_enabled(True)

        def _worker() -> None:
            exit_state = "idle"
            result: dict[str, Any] | None = None
            err_msg: str | None = None
            try:
                with engine.runtime_execution_lock():
                    engine.wait_until_device_ready()
                    result = deck_importer.run_deck_import(
                        source=source,
                        use_current_editor=use_current,
                        world=world,
                        character=character,
                        slot_index=slot_index,
                        deck_name=deck_name,
                        skill=skill,
                        import_skill=import_skill,
                        save=auto_save,
                        overwrite_policy=overwrite_policy,
                        on_occupied=self._prompt_occupied_deck_threadsafe,
                    )
            except engine.StopRequested:
                engine.logger.info("[DeckImport] 卡组导入已由用户手动停止")
                engine.update_runtime_state(run_state="idle", state_machine="STOPPED -> 用户已停止卡组导入")
            except Exception as error:
                err_msg = str(error)
                engine.logger.exception("[DeckImport] 导入失败：%s", error)
                engine.update_runtime_state(run_state="error", state_machine=f"ERROR -> {error}")
                exit_state = "error"
            finally:
                self.root.after(0, lambda: self._on_deck_import_finished(exit_state, result, err_msg))

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()
        self._refresh_monitor_card()
        self._refresh_status_bar()

    def _on_deck_import_finished(
        self,
        exit_state: str,
        result: dict[str, Any] | None,
        err_msg: str | None,
    ) -> None:
        self._on_execution_finished(exit_state)
        if err_msg:
            messagebox.showerror("卡组导入失败", err_msg, parent=self.root)
            return
        if not result:
            return
        if result["status"] == "skipped_occupied":
            occ = result.get("occupied_info") or {}
            messagebox.showinfo(
                "已跳过覆盖",
                f"目标槽位（{result['character']} · 第 {result['slot_index']} 个卡组）"
                f"已被卡组「{occ.get('existing_name', '卡组')}」占用，已按策略保留原卡组未修改。",
                parent=self.root,
            )
        else:
            skill_txt = (
                "已装备"
                if result["skill_ok"]
                else ("未启用" if not result["skill"] else "未解锁/未命中")
            )
            failed_note = f"\n未命中卡片：{len(result['failed'])} 种（详见运行日志）" if result["failed"] else ""
            messagebox.showinfo(
                "卡组导入完成",
                f"目标位置：{result['character']} · 第 {result['slot_index']} 个卡组\n"
                f"卡组名称：{result['deck_name'] or '(未重命名)'}\n"
                f"添加进度：{result['succeeded']}/{result['total_unique']} 种（主 {result['final_main']} / 额 {result['final_extra']}）\n"
                f"技能状态：{result['skill'] or '无'}（{skill_txt}）\n"
                f"总耗时：{result['elapsed']:.1f} 秒{failed_note}",
                parent=self.root,
            )

    def _on_execution_finished(self, _exit_state: str) -> None:
        self.is_running = False
        self.is_paused = False
        self.current_task_kind = "stage"
        self.btn_start.set_enabled(True)
        self.btn_import_deck.set_enabled(True)
        self.btn_pause.set_enabled(False)
        self.btn_pause.configure(text="❚❚  暂停")
        self.btn_pause.set_colors(bg=COLORS["bg_pause"], hover_bg=COLORS["bg_pause_hover"])
        self.btn_stop.set_enabled(False)
        self._refresh_monitor_card()
        self._refresh_status_bar()

    # ------------------------------------------------------------
    # 引擎回调（可能在工作线程调用，只做线程安全数据写入）
    # ------------------------------------------------------------

    def _on_engine_status(self, snapshot: dict[str, Any]) -> None:
        with self._status_lock:
            self._pending_status = snapshot

    def _on_engine_screen(self, image: Image.Image) -> None:
        with self._preview_lock:
            self._latest_screen = image.copy()
            self._screen_dirty = True

    def _on_engine_match(self, match_info: dict[str, Any]) -> None:
        with self._preview_lock:
            self._latest_match = match_info
            if match_info.get("matched"):
                self._latest_hit_match = match_info
            self._screen_dirty = True

    def _on_engine_click(self, click_info: dict[str, Any]) -> None:
        with self._preview_lock:
            self._latest_click = click_info
            self._screen_dirty = True

    # ------------------------------------------------------------
    # 定时 UI 刷新循环
    # ------------------------------------------------------------

    def _ui_tick(self) -> None:
        # 1. 消费日志队列
        drained = 0
        while drained < 80:
            try:
                rec = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_records.append(rec)
            if len(self.log_records) > self.max_log_records:
                self.log_records.pop(0)
            if self._matches_log_filter(rec):
                self._append_log_line(rec)
            drained += 1

        # 2. 更新监控状态卡片
        pending = None
        with self._status_lock:
            if self._pending_status is not None:
                pending = self._pending_status
                self._pending_status = None
        if pending is not None:
            self._current_status = pending
            self._refresh_monitor_card()
            self._refresh_status_bar()

        # 3. 刷新实时画面
        need_draw = False
        with self._preview_lock:
            if self._screen_dirty:
                self._screen_dirty = False
                need_draw = True
        if need_draw:
            self._render_preview()

        self.root.after(80, self._ui_tick)

    def _slow_tick(self) -> None:
        # 每秒更新运行耗时、CPU 占用，以及空闲时实时捕获画面
        self._refresh_monitor_card()
        self._refresh_status_bar()

        if (
            self.live_capture_var.get()
            and not self.is_running
            and self.device_online
            and not self._idle_capture_busy
            and (time.monotonic() - self._last_idle_capture >= 2.5)
        ):
            self._capture_idle_frame_async()

        self.root.after(1000, self._slow_tick)

    def _trigger_manual_capture(self) -> None:
        if self.device_online and not self._idle_capture_busy:
            self._capture_idle_frame_async()

    def _capture_idle_frame_async(self) -> None:
        self._idle_capture_busy = True
        self._last_idle_capture = time.monotonic()

        def _worker() -> None:
            try:
                img = engine.capture_screen(emit_observer=False)
                with self._preview_lock:
                    self._latest_screen = img
                    self._screen_dirty = True
            except Exception:
                pass
            finally:
                self._idle_capture_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------
    # 日志过滤、着色与导出
    # ------------------------------------------------------------

    def _set_log_filter(self, key: str) -> None:
        self.log_filter = key
        for k, btn in self.filter_buttons.items():
            active = k == key
            btn.set_colors(
                bg=COLORS["bg_btn_primary"] if active else COLORS["bg_card"],
                hover_bg=COLORS["bg_btn_primary_hover"] if active else COLORS["bg_card_hover"],
            )
            btn.configure(font=(FONT_FAMILY, 8, "bold" if active else "normal"))
        self._rerender_all_logs()

    def _matches_log_filter(self, rec: dict[str, Any]) -> bool:
        msg = rec["message"]
        level = rec["level"]
        if self.log_filter == "all":
            return True
        if self.log_filter == "actions":
            return any(
                tag in msg
                for tag in (
                    "[Click]",
                    "[Drag]",
                    "[Entry]",
                    "[EntryExtra]",
                    "[PostDuel]",
                    "[PostDuelTerminal]",
                    "[Duel]",
                    "[CustomLoop]",
                    "[Stage",
                    "[MainPage]",
                    "[Exit]",
                    "[Control]",
                    "[DeckImport]",
                )
            )
        if self.log_filter == "warn_err":
            return level in ("WARNING", "ERROR", "CRITICAL") or "[Network]" in msg or "[Recovery]" in msg or "[Error]" in msg
        if self.log_filter == "compact":
            return not msg.startswith("[Match]")
        return True

    def _rerender_all_logs(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        for rec in self.log_records:
            if self._matches_log_filter(rec):
                self._insert_formatted_record(rec)
        self.log_text.configure(state="disabled")
        if self.auto_scroll_var.get():
            self.log_text.see("end")

    def _append_log_line(self, rec: dict[str, Any]) -> None:
        self.log_text.configure(state="normal")
        self._insert_formatted_record(rec)
        # 限制 Text 行数防止无限膨胀
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 3500:
            self.log_text.delete("1.0", "500.0")
        self.log_text.configure(state="disabled")
        if self.auto_scroll_var.get():
            self.log_text.see("end")

    def _insert_formatted_record(self, rec: dict[str, Any]) -> None:
        ts = rec["timestamp"]
        level = rec["level"]
        msg = rec["message"]

        self.log_text.insert("end", f"{ts} ", "ts")

        level_tag = level if level in ("INFO", "WARNING", "ERROR") else "INFO"
        self.log_text.insert("end", f"[{level}] ", level_tag)

        # 按业务标签高亮
        body_tag = "BODY"
        if msg.startswith("[Match]"):
            body_tag = "MATCH_OK" if "成功" in msg else "MATCH_FAIL"
        elif msg.startswith(("[Click]", "[Drag]")):
            body_tag = "CLICK"
        elif msg.startswith(("[Entry]", "[EntryExtra]")):
            body_tag = "ENTRY"
        elif msg.startswith("[Duel]"):
            body_tag = "DUEL"
        elif msg.startswith(("[PostDuel]", "[PostDuelTerminal]")):
            body_tag = "POST"
        elif msg.startswith(("[CustomLoop]", "[Stage")):
            body_tag = "STAGE"
        elif msg.startswith("[DeckImport]"):
            body_tag = "POST"
        elif msg.startswith(("[Network]", "[Recovery]")):
            body_tag = "NETWORK"
        elif level in ("WARNING", "ERROR", "CRITICAL"):
            body_tag = level_tag

        self.log_text.insert("end", f"{msg}\n", body_tag)

    def _clear_logs(self) -> None:
        self.log_records.clear()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _export_logs(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出运行日志",
            defaultextension=".log",
            initialfile=f"duel_stages_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
            filetypes=[("Log Files", "*.log"), ("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not path:
            return
        lines = [
            f"{r['timestamp']} [{r['level']}] {r['message']}"
            for r in self.log_records
            if self._matches_log_filter(r)
        ]
        try:
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
            engine.logger.info("[System] 已导出 %s 条日志至 %s", len(lines), path)
        except Exception as error:
            messagebox.showerror("导出失败", str(error), parent=self.root)

    def _open_log_file(self) -> None:
        if not engine.LOG_FILE.is_file():
            messagebox.showinfo("提示", f"日志文件尚未生成：{engine.LOG_FILE}", parent=self.root)
            return
        try:
            if os.name == "nt":
                os.startfile(str(engine.LOG_FILE))
            else:
                subprocess.Popen(["xdg-open", str(engine.LOG_FILE)])
        except Exception as error:
            messagebox.showerror("打开失败", str(error), parent=self.root)

    # ------------------------------------------------------------
    # 监控卡片、状态栏与实时画面叠加绘制
    # ------------------------------------------------------------

    def _elapsed_text(self) -> str:
        if self.run_started_at is None:
            return "00:00:00"
        if self.is_running:
            now = self.pause_started_at if (self.is_paused and self.pause_started_at) else time.monotonic()
            elapsed = max(0, int(now - self.run_started_at - self.paused_accumulated))
        else:
            elapsed = 0
        h, rem = divmod(elapsed, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def _refresh_monitor_card(self) -> None:
        st = self._current_status
        if self.is_running:
            self.mon_mode_var.set(st.get("mode_text") or self._current_mode_summary())
            self.mon_stage_var.set(st.get("stage_label") or "准备中")
            r_cur = st.get("round_current", 1)
            r_tot = st.get("round_total", 1)
            s_cur = st.get("step_current", 1)
            s_tot = st.get("step_total", 1)
            round_str = f"第{r_cur}轮 / 无限" if r_tot == 0 else f"第{r_cur}轮 / 共{r_tot}轮"
            self.mon_progress_var.set(f"{round_str}  |  当前步骤: {s_cur}/{s_tot}")
            if self.is_paused:
                self.mon_state_badge.configure(text="[已暂停 ●]", fg=COLORS["amber"])
            elif st.get("run_state") == "stopping":
                self.mon_state_badge.configure(text="[正在停止 ●]", fg=COLORS["amber"])
            else:
                self.mon_state_badge.configure(text="[运行中 ●]", fg=COLORS["green"])
        else:
            self.mon_mode_var.set(self._current_mode_summary())
            if self.use_custom_loop_var.get():
                first = self.custom_sequence[0] if self.custom_sequence else None
                self.mon_stage_var.set(
                    engine.format_stage_label(first) if first else "未配置阶段"
                )
                try:
                    r_tot = max(0, int(self.loop_rounds_var.get()))
                except Exception:
                    r_tot = 2
                round_str = "第0轮 / 无限" if r_tot == 0 else f"第0轮 / 共{r_tot}轮"
                self.mon_progress_var.set(f"{round_str}  |  共 {len(self.custom_sequence)} 个步骤")
            else:
                self.mon_stage_var.set(engine.format_stage_label(self.selected_single_stage))
                self.mon_progress_var.set("单阶段模式  |  步骤: 1/1")

            if st.get("run_state") == "error":
                self.mon_state_badge.configure(text="[异常中止 ●]", fg=COLORS["red"])
            else:
                self.mon_state_badge.configure(text="[待机 ●]", fg=COLORS["text_muted"])

        net_rec = st.get("network_recoveries", 0)
        net_max = self.config["max_network_recoveries"]
        self.mon_net_time_var.set(f"{net_rec} / {net_max}  |  运行耗时: {self._elapsed_text()}")
        self.mon_fsm_var.set(st.get("state_machine") or "IDLE -> 就绪")

    def _refresh_status_bar(self) -> None:
        adb_str = self.config["adb_path"]
        if len(adb_str) > 34:
            adb_str = "..." + adb_str[-31:]
        dev_str = (
            f"{self.selected_device_serial} (online)"
            if self.device_online and self.selected_device_serial
            else "未连接 (offline)"
        )
        self.sb_left.configure(text=f"ADB路径: {adb_str}  |  设备: {dev_str}")

        tpl_count = self._get_template_count()
        db_short = self._short_path(self.config["roi_db_path"])
        mode_short = "自定义组合循环" if self.use_custom_loop_var.get() else f"Stage {self.selected_single_stage}"
        self.sb_center.configure(
            text=f"ROI库: {db_short} (共{tpl_count}个模板)  |  当前模式: {mode_short}"
        )

        cpu = self.cpu_monitor.sample_percent()
        if self.is_running:
            if self.is_paused:
                state_txt = "已暂停"
            elif self.current_task_kind == "deck_import":
                state_txt = "正在导入卡组"
            elif self.use_custom_loop_var.get():
                state_txt = "自定义循环运行中"
            else:
                state_txt = "单阶段运行中"
        else:
            state_txt = "待机就绪"
        self.sb_right.configure(text=f"CPU: {cpu:.1f}%  |  状态: {state_txt}  |  v{engine.APP_VERSION}")

    def _render_preview(self) -> None:
        canvas = self.preview_canvas
        cw = canvas.winfo_width()
        ch = canvas.winfo_height()
        if cw < 20 or ch < 20:
            return

        with self._preview_lock:
            screen = self._latest_screen.copy() if self._latest_screen is not None else None
            hit_match = dict(self._latest_hit_match) if self._latest_hit_match else None
            last_match = dict(self._latest_match) if self._latest_match else None
            last_click = dict(self._latest_click) if self._latest_click else None

        canvas.delete("all")

        if screen is None:
            # 空态占位绘制
            cx, cy = cw // 2, ch // 2
            box_w = min(cw - 40, int(ch * 0.56))
            box_h = min(ch - 30, int(box_w * 1.72))
            x0, y0 = cx - box_w // 2, cy - box_h // 2
            canvas.create_rectangle(
                x0,
                y0,
                x0 + box_w,
                y0 + box_h,
                fill="#111a26",
                outline=COLORS["border"],
                width=1,
                dash=(4, 4),
            )
            canvas.create_text(
                cx,
                cy - 14,
                text="等待模拟器实时画面",
                fill=COLORS["text_secondary"],
                font=(FONT_FAMILY, 10, "bold"),
            )
            hint = (
                "已连接设备，双击画面可立即截图"
                if self.device_online
                else "请先点击顶部「连接 MuMu」或「刷新设备」"
            )
            canvas.create_text(
                cx,
                cy + 14,
                text=hint,
                fill=COLORS["text_muted"],
                font=(FONT_FAMILY, 8),
            )
            return

        # 保持纵横比缩放画面
        sw, sh = screen.size
        scale = min((cw - 12) / sw, (ch - 12) / sh)
        nw = max(1, int(sw * scale))
        nh = max(1, int(sh * scale))
        ox = (cw - nw) // 2
        oy = (ch - nh) // 2

        display_img = screen.resize((nw, nh), Image.Resampling.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(display_img)
        canvas.create_image(ox, oy, anchor="nw", image=self._preview_photo)
        canvas.create_rectangle(
            ox - 1, oy - 1, ox + nw, oy + nh, outline=COLORS["border"], width=1
        )

        # 绘制 ROI 匹配框与点击十字准星
        if self.show_roi_box_var.get():
            now = time.time()
            # 优先显示近期命中的匹配框；若近期无命中则淡色显示最新检测框
            chosen = None
            if hit_match and (now - hit_match.get("timestamp", 0) <= 12.0):
                chosen = hit_match
            elif last_match and (now - last_match.get("timestamp", 0) <= 4.0):
                chosen = last_match

            if chosen and chosen.get("rect"):
                r = chosen["rect"]
                rx0 = ox + int(r["x"] * scale)
                ry0 = oy + int(r["y"] * scale)
                rx1 = ox + int((r["x"] + r["width"]) * scale)
                ry1 = oy + int((r["y"] + r["height"]) * scale)
                matched = bool(chosen.get("matched"))
                box_color = "#22d3ee" if matched else "#f59e0b"

                canvas.create_rectangle(
                    rx0, ry0, rx1, ry1, outline=box_color, width=2
                )
                label_txt = f"Match: {chosen['name']} ({chosen['score']:.2f})"
                ty = max(oy + 12, ry0 - 14)
                tx = min(ox + nw - 90, max(ox + 90, (rx0 + rx1) // 2))
                text_id = canvas.create_text(
                    tx,
                    ty,
                    text=label_txt,
                    fill="#ffffff",
                    font=(FONT_FAMILY, 8, "bold"),
                )
                bbox = canvas.bbox(text_id)
                if bbox:
                    bg_id = canvas.create_rectangle(
                        bbox[0] - 5,
                        bbox[1] - 2,
                        bbox[2] + 5,
                        bbox[3] + 2,
                        fill="#0f2940" if matched else "#3b2310",
                        outline=box_color,
                        width=1,
                    )
                    canvas.tag_lower(bg_id, text_id)

            if last_click and (now - last_click.get("timestamp", 0) <= 8.0):
                cx = ox + int(last_click["x"] * scale)
                cy = oy + int(last_click["y"] * scale)
                canvas.create_oval(
                    cx - 9, cy - 9, cx + 9, cy + 9, outline="#38bdf8", width=2
                )
                canvas.create_line(cx - 13, cy, cx + 13, cy, fill="#38bdf8", width=1.5)
                canvas.create_line(cx, cy - 13, cx, cy + 13, fill="#38bdf8", width=1.5)
                coord_txt = f"({last_click['x']}, {last_click['y']})"
                ct_id = canvas.create_text(
                    cx + 34,
                    cy + 14,
                    text=coord_txt,
                    fill="#e0f2fe",
                    font=(MONO_FAMILY, 8, "bold"),
                )
                cb = canvas.bbox(ct_id)
                if cb:
                    cbg = canvas.create_rectangle(
                        cb[0] - 3, cb[1] - 1, cb[2] + 3, cb[3] + 1, fill="#0f172a", outline="#38bdf8"
                    )
                    canvas.tag_lower(cbg, ct_id)

    def _open_settings(self) -> None:
        SettingsDialog(self)

    def _on_close(self) -> None:
        if self.is_running:
            if not messagebox.askyesno(
                "确认退出",
                "当前挂机任务正在运行，确定要停止任务并关闭助手吗？",
                parent=self.root,
            ):
                return
            engine.request_stop()
        self._save_config()
        engine.set_runtime_observers()
        self.root.destroy()


def launch_gui() -> int:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    DuelStagesApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
