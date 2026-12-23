from __future__ import annotations

import json
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from common.filters import filter_teams, parse_rule_tokens
from common.models import ContestSnapshot, FilterConfig, tk_safe_text
from common.nowcoder_api import NowcoderAPIError, NowcoderClient, parse_contest_id
from common.sample_data import build_demo_contest_snapshot

from .board_canvas import XCPCBoardCanvas
from .ceremony_art import get_writable_data_dir
from .engine import (
    MedalConfig,
    ResolverEngine,
    StepEvent,
    export_icpc_ndjson,
    export_xcpcio_bundle,
    load_resolver_package,
    save_resolver_package,
)

try:
    import winsound
except ImportError:
    winsound = None


FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"
SETTINGS_PATH = get_writable_data_dir() / "resolver_settings.json"


def _play_resolver_sound(event: StepEvent) -> None:
    if winsound is None:
        return

    def _run() -> None:
        try:
            if event.kind == "FOCUS_CELL":
                winsound.Beep(660, 65)
            elif event.kind == "REVEAL_AC":
                if event.is_first_blood or event.medal == "GOLD" or event.rank_gain >= 3:
                    winsound.Beep(880, 90)
                    winsound.Beep(1175, 110)
                    winsound.Beep(1568, 170)
                else:
                    winsound.Beep(784, 80)
                    winsound.Beep(1046, 130)
            elif event.kind == "REVEAL_WA":
                winsound.Beep(310, 120)
            elif event.kind == "TEAM_FINALIZED" and event.medal == "GOLD":
                winsound.Beep(1046, 100)
                winsound.Beep(1318, 110)
                winsound.Beep(1568, 180)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _play_award_sound(medal: str, is_champion: bool = False) -> None:
    if winsound is None:
        return

    def _run() -> None:
        try:
            if is_champion:
                for freq, dur in [(523, 90), (659, 90), (784, 110), (1046, 260)]:
                    winsound.Beep(freq, dur)
            elif medal == "GOLD":
                for freq, dur in [(659, 90), (880, 110), (1318, 220)]:
                    winsound.Beep(freq, dur)
            elif medal == "SILVER":
                for freq, dur in [(587, 90), (880, 170)]:
                    winsound.Beep(freq, dur)
            else:
                for freq, dur in [(523, 90), (784, 150)]:
                    winsound.Beep(freq, dur)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


class ResolverApp(ctk.CTk):
    """Native Desktop GUI for Nowcoder XCPC-Style Scoreboard Resolver."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("牛客竞赛 XCPC 风格滚榜工具 — Nowcoder XCPC Resolver")
        # NOTE: On Windows CTk, winfo_screenwidth/height ALREADY return scaled logical DIPs!
        sw_log = float(self.winfo_screenwidth())
        sh_log = float(self.winfo_screenheight())
        win_w = int(min(1380, max(1080, sw_log * 0.94)))
        win_h = int(min(820, max(640, sh_log * 0.90)))
        pos_x = max(0, int((sw_log - win_w) / 2))
        pos_y = max(0, int((sh_log - win_h) / 2 - 16))
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(980, 580)
        self.configure(fg_color="#080D1A")

        saved = self._load_settings()

        # Config variables
        self.contest_id_var = tk.StringVar(value=str(saved.get("contest_id", "")))
        self.contest_alias_var = tk.StringVar(value=str(saved.get("contest_alias", "")))
        self.school_exact_var = tk.StringVar(value=str(saved.get("school_exact", "")))
        self.school_prefix_var = tk.StringVar(value=str(saved.get("school_prefix", "")))
        self.user_prefix_var = tk.StringVar(value=str(saved.get("user_prefix", "")))
        self.school_contains_var = tk.StringVar(value=str(saved.get("school_contains", "")))
        self.match_mode_var = tk.StringVar(value=str(saved.get("match_mode", "OR")))
        self.include_star_var = tk.BooleanVar(value=bool(saved.get("include_star", True)))
        self.fast_search_var = tk.BooleanVar(value=bool(saved.get("fast_search", False)))
        self.include_unsubmitted_var = tk.BooleanVar(value=bool(saved.get("include_unsubmitted", False)))
        self.fetch_subs_var = tk.BooleanVar(value=bool(saved.get("fetch_subs", True)))
        self.only_contest_var = tk.BooleanVar(value=bool(saved.get("only_contest_rank", True)))

        self.freeze_min_var = tk.StringVar(value=str(saved.get("freeze_minutes", "60")))
        self.page_size_var = tk.StringVar(value=str(saved.get("page_size_label", "6 队/页")))
        self.medal_mode_var = tk.StringVar(value=str(saved.get("medal_mode", "固定名额")))
        self.gold_var = tk.StringVar(value=str(saved.get("gold_val", "1")))
        self.silver_var = tk.StringVar(value=str(saved.get("silver_val", "2")))
        self.bronze_var = tk.StringVar(value=str(saved.get("bronze_val", "3")))
        self.medal_by_school_var = tk.BooleanVar(value=bool(saved.get("medal_by_school", False)))

        self.two_step_var = tk.BooleanVar(value=bool(saved.get("two_step", False)))
        self.sound_enabled_var = tk.BooleanVar(value=bool(saved.get("sound_enabled", True)))
        self.show_school_var = tk.BooleanVar(value=bool(saved.get("show_school_inline", False)))
        self.show_medals_var = tk.BooleanVar(value=bool(saved.get("show_medals", True)))
        self.award_order_var = tk.StringVar(value=str(saved.get("award_order", "倒序压轴 (铜→银→金)")))
        self.live_award_popup_var = tk.BooleanVar(value=bool(saved.get("live_award_popup", False)))
        self.speed_var = tk.DoubleVar(value=float(saved.get("speed", 1.0)))

        self.saved_cookie = str(saved.get("cookie", ""))
        self.logo_dir_str = str(saved.get("logo_dir", ""))

        # Runtime state
        self.raw_snapshot: ContestSnapshot | None = None
        self.active_snapshot: ContestSnapshot | None = None
        self.engine: ResolverEngine | None = None
        self.demo_mode: bool = False
        self.auto_playing: bool = False
        self._auto_after_id: str | None = None
        self._pending_reveal_after_id: str | None = None
        self.fetching: bool = False
        self._cancel_event = threading.Event()
        self.sidebar_visible: bool = True
        self.dock_visible: bool = True
        self.is_fullscreen: bool = False

        self._build_ui()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _load_settings(self) -> dict[str, Any]:
        if not SETTINGS_PATH.exists():
            return {}
        try:
            return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self) -> None:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        prev = self._load_settings()
        cid_val = self.contest_id_var.get().strip()
        if getattr(self, "demo_mode", False) or cid_val == "999999":
            # Never overwrite real contest_id with demo ID, while still saving cookie/medals/logo_dir!
            cid_val = str(prev.get("contest_id") or "")
        cookie_txt = self.cookie_box.get("1.0", "end").strip() if hasattr(self, "cookie_box") else self.saved_cookie
        data = {
            "contest_id": cid_val,
            "contest_alias": self.contest_alias_var.get().strip(),
            "school_exact": self.school_exact_var.get().strip(),
            "school_prefix": self.school_prefix_var.get().strip(),
            "user_prefix": self.user_prefix_var.get().strip(),
            "school_contains": self.school_contains_var.get().strip(),
            "match_mode": self.match_mode_var.get(),
            "include_star": bool(self.include_star_var.get()),
            "fast_search": bool(self.fast_search_var.get()),
            "include_unsubmitted": bool(self.include_unsubmitted_var.get()),
            "fetch_subs": bool(self.fetch_subs_var.get()),
            "only_contest_rank": bool(self.only_contest_var.get()),
            "freeze_minutes": self.freeze_min_var.get().strip(),
            "page_size_label": self.page_size_var.get(),
            "medal_mode": self.medal_mode_var.get(),
            "gold_val": self.gold_var.get().strip(),
            "silver_val": self.silver_var.get().strip(),
            "bronze_val": self.bronze_var.get().strip(),
            "medal_by_school": bool(self.medal_by_school_var.get()),
            "two_step": bool(self.two_step_var.get()),
            "sound_enabled": bool(self.sound_enabled_var.get()),
            "show_school_inline": bool(self.show_school_var.get()),
            "show_medals": bool(self.show_medals_var.get()),
            "award_order": self.award_order_var.get(),
            "live_award_popup": bool(self.live_award_popup_var.get()),
            "speed": float(self.speed_var.get()),
            "cookie": cookie_txt,
            "logo_dir": self.logo_dir_str,
        }
        tmp = SETTINGS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)

    def _build_ui(self) -> None:
        self.main_wrap = ctk.CTkFrame(self, fg_color="transparent")
        self.main_wrap.pack(fill="both", expand=True)

        # Left Collapsible Configuration Sidebar
        self.sidebar = ctk.CTkScrollableFrame(
            self.main_wrap,
            width=312,
            fg_color="#0F172A",
            corner_radius=0,
            border_width=1,
            border_color="#1E293B",
        )
        self.sidebar.pack(side="left", fill="y")

        self._build_sidebar_contents()

        # Right Stage Container (XCPC Canvas + Bottom Control Dock)
        self.stage_wrap = ctk.CTkFrame(self.main_wrap, fg_color="#080D1A", corner_radius=0)
        self.stage_wrap.pack(side="right", fill="both", expand=True)

        # Bottom Stage Control Dock packed FIRST (side="bottom") so it is never squeezed off!
        self.dock = ctk.CTkFrame(self.stage_wrap, height=48, fg_color="#111111", corner_radius=0, border_width=1, border_color="#262626")
        self.dock.pack(fill="x", side="bottom")

        self.board = XCPCBoardCanvas(self.stage_wrap)
        self.board.on_left_click = self.step_forward
        self.board.on_right_click = self.step_back
        self.board.show_school_inline = bool(self.show_school_var.get())
        self.board.show_medals = bool(self.show_medals_var.get())
        self.board.custom_title = self.contest_alias_var.get().strip()
        self.board.page_size = self._parse_page_size()
        if self.logo_dir_str and Path(self.logo_dir_str).exists():
            self.board.set_logo_dir(self.logo_dir_str)
        self.board.pack(fill="both", expand=True)

        dock_in = ctk.CTkFrame(self.dock, fg_color="transparent")
        dock_in.pack(fill="x", padx=6, pady=5)

        self.toggle_sb_btn = ctk.CTkButton(
            dock_in,
            text="◧ 侧栏",
            width=48,
            height=30,
            fg_color="#222222",
            hover_color="#333333",
            font=(FONT_UI, 11),
            command=self.toggle_sidebar,
        )
        self.toggle_sb_btn.pack(side="left", padx=(0, 2))

        self.undo_btn = ctk.CTkButton(
            dock_in,
            text="◀ 撤销",
            width=52,
            height=30,
            fg_color="#2D2D2D",
            hover_color="#404040",
            font=(FONT_UI, 11, "bold"),
            command=self.step_back,
        )
        self.undo_btn.pack(side="left", padx=2)

        self.step_btn = ctk.CTkButton(
            dock_in,
            text="▶ 下一步(Space)",
            width=102,
            height=30,
            fg_color="#10A810",
            hover_color="#0D8A0D",
            font=(FONT_UI, 11, "bold"),
            command=self.step_forward,
        )
        self.step_btn.pack(side="left", padx=2)

        self.auto_btn = ctk.CTkButton(
            dock_in,
            text="⚡ 自动",
            width=56,
            height=30,
            fg_color="#3355AA",
            hover_color="#29458C",
            font=(FONT_UI, 11, "bold"),
            command=self.toggle_auto_play,
        )
        self.auto_btn.pack(side="left", padx=2)

        ctk.CTkButton(
            dock_in,
            text="◀页",
            width=36,
            height=30,
            fg_color="#242424",
            hover_color="#383838",
            font=(FONT_UI, 11),
            command=self.board.prev_page,
        ).pack(side="left", padx=(4, 1))

        ctk.CTkButton(
            dock_in,
            text="页▶",
            width=36,
            height=30,
            fg_color="#242424",
            hover_color="#383838",
            font=(FONT_UI, 11),
            command=self.board.next_page,
        ).pack(side="left", padx=(0, 3))

        ctk.CTkLabel(dock_in, text="速:", font=(FONT_UI, 10), text_color="#9CA3AF").pack(side="left", padx=(2, 1))
        self.speed_slider = ctk.CTkSlider(
            dock_in,
            from_=0.5,
            to=4.0,
            number_of_steps=14,
            width=48,
            variable=self.speed_var,
            command=self._on_speed_change,
        )
        self.speed_slider.pack(side="left")
        self.speed_lbl = ctk.CTkLabel(dock_in, text=f"{self.speed_var.get():.1f}x", width=28, font=(FONT_MONO, 10), text_color="#60A5FA")
        self.speed_lbl.pack(side="left", padx=(2, 3))

        ctk.CTkCheckBox(
            dock_in,
            text="音效",
            variable=self.sound_enabled_var,
            width=44,
            font=(FONT_UI, 11),
        ).pack(side="left", padx=1)

        ctk.CTkButton(
            dock_in,
            text="⛶ 全屏",
            width=48,
            height=30,
            fg_color="#3B82C4",
            hover_color="#2D69A0",
            font=(FONT_UI, 11, "bold"),
            command=self.toggle_fullscreen,
        ).pack(side="right", padx=1)

        ctk.CTkButton(
            dock_in,
            text="▼ 隐底",
            width=48,
            height=30,
            fg_color="#242424",
            hover_color="#383838",
            font=(FONT_UI, 11),
            command=self.toggle_dock,
        ).pack(side="right", padx=1)

        self.award_btn = ctk.CTkButton(
            dock_in,
            text="★ 颁奖",
            width=54,
            height=30,
            fg_color="#CA8A04",
            hover_color="#A16207",
            text_color="#09090B",
            font=(FONT_UI, 11, "bold"),
            command=self.toggle_award_showcase,
        )
        self.award_btn.pack(side="right", padx=1)

        ctk.CTkButton(
            dock_in,
            text="终榜",
            width=40,
            height=30,
            fg_color="#9A5B13",
            hover_color="#7C470D",
            font=(FONT_UI, 11, "bold"),
            command=self.resolve_all,
        ).pack(side="right", padx=1)

        ctk.CTkButton(
            dock_in,
            text="重置",
            width=40,
            height=30,
            fg_color="#2D2D2D",
            hover_color="#404040",
            font=(FONT_UI, 11),
            command=self.reset_resolver,
        ).pack(side="right", padx=1)

        ctk.CTkButton(
            dock_in,
            text="?",
            width=26,
            height=30,
            fg_color="#222222",
            hover_color="#333333",
            font=(FONT_MONO, 11, "bold"),
            command=self.toggle_help_overlay,
        ).pack(side="right", padx=1)

    def _build_sidebar_contents(self) -> None:
        sb = self.sidebar

        ctk.CTkLabel(sb, text="牛客 XCPC 滚榜控制台", font=(FONT_UI, 16, "bold"), text_color="#38BDF8").pack(
            anchor="w", padx=12, pady=(12, 2)
        )
        self.status_label = ctk.CTkLabel(
            sb,
            text="就绪：可在线拉取牛客比赛、导入离线包或加载演示赛",
            font=(FONT_UI, 11),
            text_color="#94A3B8",
            wraplength=272,
            justify="left",
        )
        self.status_label.pack(anchor="w", padx=12, pady=(0, 8))

        # Section 1: Nowcoder Data Source
        sec1 = self._section_card(sb, "1. 牛客比赛数据源")
        ctk.CTkLabel(sec1, text="比赛 ID 或链接：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(4, 2))
        ctk.CTkEntry(
            sec1,
            textvariable=self.contest_id_var,
            placeholder_text="如 145170 或牛客链接",
            font=(FONT_MONO, 12),
        ).pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(sec1, text="比赛名称别名（留空用原名）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(
            anchor="w", padx=10, pady=(2, 2)
        )
        ctk.CTkEntry(
            sec1,
            textvariable=self.contest_alias_var,
            placeholder_text="如 2026年星辰科技大学程序设计竞赛",
            font=(FONT_UI, 11),
        ).pack(fill="x", padx=10, pady=(0, 6))
        self.contest_alias_var.trace_add("write", lambda *_: self.board.set_custom_title(self.contest_alias_var.get()))

        ctk.CTkLabel(sec1, text="管理员 Cookie（私有/封榜必填）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(
            anchor="w", padx=10, pady=(2, 2)
        )
        self.cookie_box = ctk.CTkTextbox(sec1, height=58, font=(FONT_MONO, 10), fg_color="#0B1120")
        self.cookie_box.pack(fill="x", padx=10, pady=(0, 6))
        if self.saved_cookie:
            self.cookie_box.insert("1.0", self.saved_cookie)

        ctk.CTkCheckBox(sec1, text="快速检索模式（仅超大比赛勾选）", variable=self.fast_search_var, font=(FONT_UI, 11)).pack(
            anchor="w", padx=10, pady=2
        )
        ctk.CTkCheckBox(sec1, text="包含 0 提交已报名选手", variable=self.include_unsubmitted_var, font=(FONT_UI, 11)).pack(
            anchor="w", padx=10, pady=2
        )
        ctk.CTkCheckBox(sec1, text="同步提交记录（还原封榜WA）", variable=self.fetch_subs_var, font=(FONT_UI, 11)).pack(
            anchor="w", padx=10, pady=2
        )
        ctk.CTkCheckBox(sec1, text="仅赛时榜单（排除赛后补题）", variable=self.only_contest_var, font=(FONT_UI, 11)).pack(
            anchor="w", padx=10, pady=(2, 8)
        )

        # Section 2: School & Prefix Multi-Rule Filter
        sec2 = self._section_card(sb, "2. 学校 / 前缀多规则筛选")
        ctk.CTkLabel(sec2, text="学校精确匹配（逗号分隔）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(4, 1))
        ctk.CTkEntry(sec2, textvariable=self.school_exact_var, placeholder_text="如 星辰科技大学", font=(FONT_UI, 11)).pack(
            fill="x", padx=10, pady=(0, 5)
        )

        ctk.CTkLabel(sec2, text="学校前缀匹配（逗号分隔）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(2, 1))
        ctk.CTkEntry(sec2, textvariable=self.school_prefix_var, placeholder_text="如 星辰科技", font=(FONT_UI, 11)).pack(
            fill="x", padx=10, pady=(0, 5)
        )

        ctk.CTkLabel(sec2, text="队伍/选手名前缀（逗号分隔）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(2, 1))
        ctk.CTkEntry(sec2, textvariable=self.user_prefix_var, placeholder_text="留空不限，如 XCKJ_", font=(FONT_UI, 11)).pack(
            fill="x", padx=10, pady=(0, 5)
        )

        ctk.CTkLabel(sec2, text="学校包含关键词（可选）：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(2, 1))
        ctk.CTkEntry(sec2, textvariable=self.school_contains_var, placeholder_text="留空不限制", font=(FONT_UI, 11)).pack(
            fill="x", padx=10, pady=(0, 6)
        )

        frow = ctk.CTkFrame(sec2, fg_color="transparent")
        frow.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkSegmentedButton(frow, values=["OR", "AND"], variable=self.match_mode_var, width=96, font=(FONT_MONO, 11, "bold")).pack(
            side="left"
        )
        ctk.CTkCheckBox(frow, text="包含打星(STAR)", variable=self.include_star_var, font=(FONT_UI, 11)).pack(side="right")

        # Section 3: Freeze & Medal Config
        sec3 = self._section_card(sb, "3. 封榜时长与奖牌规则")
        f_min_row = ctk.CTkFrame(sec3, fg_color="transparent")
        f_min_row.pack(fill="x", padx=10, pady=(6, 6))
        ctk.CTkLabel(f_min_row, text="封榜最后(分钟)：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(side="left")
        ctk.CTkEntry(f_min_row, textvariable=self.freeze_min_var, width=72, font=(FONT_MONO, 12)).pack(side="left", padx=6)
        ctk.CTkButton(
            f_min_row,
            text="重新应用",
            width=72,
            height=26,
            fg_color="#0EA5E9",
            hover_color="#0284C7",
            font=(FONT_UI, 11, "bold"),
            command=self.rebuild_engine_from_loaded,
        ).pack(side="right")

        # Pagination selector (default 6 teams/page for crisp full-screen stage display)
        page_row = ctk.CTkFrame(sec3, fg_color="transparent")
        page_row.pack(fill="x", padx=10, pady=(0, 6))
        ctk.CTkLabel(page_row, text="分页显示：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(side="left")
        ctk.CTkOptionMenu(
            page_row,
            variable=self.page_size_var,
            values=["6 队/页", "5 队/页", "8 队/页", "10 队/页", "不分页(滚动)"],
            width=168,
            font=(FONT_UI, 11),
            command=lambda _: self._on_page_size_change(),
        ).pack(side="right")

        m_mode_row = ctk.CTkFrame(sec3, fg_color="transparent")
        m_mode_row.pack(fill="x", padx=10, pady=(2, 6))
        ctk.CTkLabel(m_mode_row, text="奖项模式：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(side="left")
        ctk.CTkSegmentedButton(
            m_mode_row,
            values=["按比例", "固定名额"],
            variable=self.medal_mode_var,
            font=(FONT_UI, 11),
            command=lambda _: self._on_medal_mode_switch(),
        ).pack(side="right")

        m_vals = ctk.CTkFrame(sec3, fg_color="transparent")
        m_vals.pack(fill="x", padx=10, pady=(2, 4))
        self.gold_lbl = ctk.CTkLabel(m_vals, text="金%", font=(FONT_UI, 11), text_color="#FACC15")
        self.gold_lbl.pack(side="left")
        ctk.CTkEntry(m_vals, textvariable=self.gold_var, width=48, font=(FONT_MONO, 11)).pack(side="left", padx=(3, 8))
        self.silver_lbl = ctk.CTkLabel(m_vals, text="银%", font=(FONT_UI, 11), text_color="#CBD5E1")
        self.silver_lbl.pack(side="left")
        ctk.CTkEntry(m_vals, textvariable=self.silver_var, width=48, font=(FONT_MONO, 11)).pack(side="left", padx=(3, 8))
        self.bronze_lbl = ctk.CTkLabel(m_vals, text="铜%", font=(FONT_UI, 11), text_color="#F59E0B")
        self.bronze_lbl.pack(side="left")
        ctk.CTkEntry(m_vals, textvariable=self.bronze_var, width=48, font=(FONT_MONO, 11)).pack(side="left", padx=(3, 0))
        self._on_medal_mode_switch()

        ctk.CTkCheckBox(
            sec3,
            text="按学校发奖（每校仅最高名次获奖）",
            variable=self.medal_by_school_var,
            font=(FONT_UI, 11),
            command=self._apply_medal_only,
        ).pack(anchor="w", padx=10, pady=(4, 4))

        vis_row = ctk.CTkFrame(sec3, fg_color="transparent")
        vis_row.pack(fill="x", padx=10, pady=(2, 4))
        ctk.CTkCheckBox(
            vis_row,
            text="显示学校后缀",
            variable=self.show_school_var,
            font=(FONT_UI, 11),
            command=self._on_visual_toggle,
        ).pack(side="left")
        ctk.CTkCheckBox(
            vis_row,
            text="显示奖牌",
            variable=self.show_medals_var,
            font=(FONT_UI, 11),
            command=self._on_visual_toggle,
        ).pack(side="right")

        ctk.CTkCheckBox(
            sec3,
            text="手动双步悬念（需按两次空格揭晓）",
            variable=self.two_step_var,
            font=(FONT_UI, 11),
        ).pack(anchor="w", padx=10, pady=(2, 4))

        aw_row = ctk.CTkFrame(sec3, fg_color="transparent")
        aw_row.pack(fill="x", padx=10, pady=(2, 4))
        ctk.CTkLabel(aw_row, text="颁奖顺序：", font=(FONT_UI, 11), text_color="#CBD5E1").pack(side="left")
        ctk.CTkOptionMenu(
            aw_row,
            variable=self.award_order_var,
            values=["倒序压轴 (铜→银→金)", "正序 (金→银→铜)"],
            width=168,
            font=(FONT_UI, 11),
        ).pack(side="right")

        ctk.CTkCheckBox(
            sec3,
            text="滚榜定榜获奖时自动大屏祝贺",
            variable=self.live_award_popup_var,
            font=(FONT_UI, 11),
        ).pack(anchor="w", padx=10, pady=(2, 8))

        # Section 4: Actions (Fetch / Demo / Award Ceremony / Offline Import & Export)
        self.fetch_btn = ctk.CTkButton(
            sb,
            text="拉取牛客并生成封榜",
            height=36,
            fg_color="#10A810",
            hover_color="#0D8A0D",
            font=(FONT_UI, 13, "bold"),
            command=self.fetch_from_nowcoder,
        )
        self.fetch_btn.pack(fill="x", padx=12, pady=(4, 6))

        ctk.CTkButton(
            sb,
            text="★ 获奖选手逐个大屏展示 (W)",
            height=34,
            fg_color="#EAB308",
            hover_color="#CA8A04",
            text_color="#09090B",
            font=(FONT_UI, 12, "bold"),
            command=self.toggle_award_showcase,
        ).pack(fill="x", padx=12, pady=(0, 6))

        ctk.CTkButton(
            sb,
            text="★ 加载 XCPC 演示赛（立即体验）",
            height=32,
            fg_color="#3B82C4",
            hover_color="#2D69A0",
            font=(FONT_UI, 12, "bold"),
            command=self.load_demo,
        ).pack(fill="x", padx=12, pady=(0, 6))

        io_row1 = ctk.CTkFrame(sb, fg_color="transparent")
        io_row1.pack(fill="x", padx=12, pady=2)
        ctk.CTkButton(
            io_row1,
            text="导入 NDJSON/JSON",
            height=30,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self.import_offline_dialog,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ctk.CTkButton(
            io_row1,
            text="保存离线包",
            height=30,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self.export_offline_dialog,
        ).pack(side="right", fill="x", expand=True, padx=(4, 0))

        io_row2 = ctk.CTkFrame(sb, fg_color="transparent")
        io_row2.pack(fill="x", padx=12, pady=(4, 4))
        ctk.CTkButton(
            io_row2,
            text="导出筛选 NDJSON",
            height=30,
            fg_color="#0F766E",
            hover_color="#115E59",
            font=(FONT_UI, 11),
            command=self.export_ndjson_dialog,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ctk.CTkButton(
            io_row2,
            text="导出 XCPCIO",
            height=30,
            fg_color="#0F766E",
            hover_color="#115E59",
            font=(FONT_UI, 11),
            command=self.export_xcpcio_dialog,
        ).pack(side="right", fill="x", expand=True, padx=(4, 0))

        ctk.CTkButton(
            sb,
            text="自定义校徽目录 (logos/organizations/)",
            height=28,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self.choose_logo_dir_dialog,
        ).pack(fill="x", padx=12, pady=(2, 14))

    def _section_card(self, parent: tk.Misc, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, fg_color="#141F35", corner_radius=8, border_width=1, border_color="#1E2D4A")
        card.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(card, text=title, font=(FONT_UI, 12, "bold"), text_color="#E2E8F0").pack(anchor="w", padx=10, pady=(7, 2))
        return card

    def _on_medal_mode_switch(self) -> None:
        if self.medal_mode_var.get() == "固定名额":
            self.gold_lbl.configure(text="金数")
            self.silver_lbl.configure(text="银数")
            self.bronze_lbl.configure(text="铜数")
        else:
            self.gold_lbl.configure(text="金%")
            self.silver_lbl.configure(text="银%")
            self.bronze_lbl.configure(text="铜%")

    def _build_filter_config(self) -> FilterConfig:
        return FilterConfig(
            school_exact=parse_rule_tokens(self.school_exact_var.get()),
            school_prefix=parse_rule_tokens(self.school_prefix_var.get()),
            school_contains=parse_rule_tokens(self.school_contains_var.get()),
            username_prefix=parse_rule_tokens(self.user_prefix_var.get()),
            match_mode=self.match_mode_var.get().upper(),
            case_insensitive=True,
            include_star=bool(self.include_star_var.get()),
            exclude_violation=True,
        )

    def _build_medal_config(self) -> MedalConfig:
        def _num(var: tk.StringVar, default: float) -> float:
            try:
                return max(0.0, float(var.get().strip()))
            except ValueError:
                return default

        if self.medal_mode_var.get() == "固定名额":
            return MedalConfig(
                mode="count",
                gold_count=int(_num(self.gold_var, 3)),
                silver_count=int(_num(self.silver_var, 6)),
                bronze_count=int(_num(self.bronze_var, 9)),
                by_school=bool(self.medal_by_school_var.get()),
            )
        return MedalConfig(
            mode="ratio",
            gold_ratio=_num(self.gold_var, 10) / 100.0,
            silver_ratio=_num(self.silver_var, 20) / 100.0,
            bronze_ratio=_num(self.bronze_var, 30) / 100.0,
            by_school=bool(self.medal_by_school_var.get()),
        )

    def _freeze_minutes(self) -> int:
        try:
            return max(0, int(float(self.freeze_min_var.get().strip())))
        except ValueError:
            return 60

    def _parse_page_size(self) -> int:
        raw = (self.page_size_var.get() or "").strip()
        if "不分页" in raw:
            return 0
        for tok in raw.split():
            if tok.isdigit():
                return int(tok)
        return 6

    def _on_page_size_change(self) -> None:
        self.board.set_page_size(self._parse_page_size())
        self._save_settings()

    def _bind_shortcuts(self) -> None:
        # Matches Official ICPC Tools Resolver shortcuts + D/Tab dock toggle + PgUp/PgDn paging
        self.bind("<space>", self._guard_key(self.step_forward))
        self.bind("<Right>", self._guard_key(self.step_forward))
        self.bind("<Return>", self._guard_key(self.step_forward))
        self.bind("<Key-f>", self._guard_key(self.step_forward))
        self.bind("<Key-F>", self._guard_key(self.step_forward))
        self.bind("<Left>", self._guard_key(self.step_back))
        self.bind("<BackSpace>", self._guard_key(self.step_back))
        self.bind("<Key-b>", self._guard_key(self.step_back))
        self.bind("<Key-B>", self._guard_key(self.step_back))
        self.bind("<Key-2>", self._guard_key(self.step_fast))
        self.bind("<Key-0>", self._guard_key(self.reset_resolver))
        self.bind("<Key-a>", self._guard_key(self.toggle_auto_play))
        self.bind("<Key-A>", self._guard_key(self.toggle_auto_play))
        self.bind("<Key-r>", self._guard_key(self.reset_resolver))
        self.bind("<Key-R>", self._guard_key(self.reset_resolver))
        self.bind("<Key-d>", self._guard_key(self.toggle_dock))
        self.bind("<Key-D>", self._guard_key(self.toggle_dock))
        self.bind("<Tab>", self._guard_key(self.toggle_dock))
        self.bind("<Key-w>", self._guard_key(self.toggle_award_showcase))
        self.bind("<Key-W>", self._guard_key(self.toggle_award_showcase))
        self.bind("<Key-h>", self._guard_key(self.toggle_help_overlay))
        self.bind("<Key-H>", self._guard_key(self.toggle_help_overlay))
        self.bind("<End>", self._guard_key(self.resolve_all))
        self.bind("<F11>", lambda _: self.toggle_fullscreen())
        self.bind("<Escape>", self._on_escape)
        self.bind("<Prior>", self._guard_key(self._page_prev_or_back))
        self.bind("<Next>", self._guard_key(self._page_next_or_forward))
        self.bind("<Up>", self._guard_key(self._page_prev_or_back))
        self.bind("<Down>", self._guard_key(self._page_next_or_forward))
        self.bind("<bracketleft>", self._guard_key(lambda: self._nudge_speed(-0.25)))
        self.bind("<bracketright>", self._guard_key(lambda: self._nudge_speed(0.25)))
        self.bind("<minus>", self._guard_key(lambda: self._nudge_speed(-0.25)))
        self.bind("<equal>", self._guard_key(lambda: self._nudge_speed(0.25)))
        self.bind("<plus>", self._guard_key(lambda: self._nudge_speed(0.25)))

    def _page_prev_or_back(self) -> None:
        """Presentation clicker PageUp/Up: rewind slide in Award Ceremony, otherwise previous scoreboard page."""
        if self.board.award_mode or self.board._live_award_popup is not None:
            self.step_back()
        else:
            self.board.prev_page()

    def _page_next_or_forward(self) -> None:
        """Presentation clicker PageDown/Down: advance slide in Award Ceremony, otherwise next scoreboard page."""
        if self.board.award_mode or self.board._live_award_popup is not None:
            self.step_forward()
        else:
            self.board.next_page()

    def _guard_key(self, fn):
        def _handler(event: tk.Event) -> None:
            w = event.widget
            # Only block stage shortcuts when focus is inside a VISIBLE text input!
            if isinstance(w, (tk.Entry, tk.Text)) and w.winfo_ismapped():
                return
            if isinstance(w, (tk.Entry, tk.Text)):
                self.board.focus_set()
            fn()
            return "break"
        return _handler

    def _on_escape(self, _: tk.Event) -> None:
        if self.board.show_help_overlay:
            self.board.show_help_overlay = False
            self.board.render_frame()
        elif self.board.dismiss_live_award_popup():
            return
        elif self.board.award_mode:
            self.exit_award_showcase()
        elif self.is_fullscreen:
            self.toggle_fullscreen()

    def _set_status(self, text: str, color: str = "#94A3B8") -> None:
        self.status_label.configure(text=tk_safe_text(text), text_color=color)

    def _on_speed_change(self, val: float) -> None:
        sp = round(float(val), 2)
        self.speed_lbl.configure(text=f"{sp:.1f}x")
        self.board.speed_multiplier = sp

    def _nudge_speed(self, delta: float) -> None:
        nv = max(0.5, min(4.0, round(self.speed_var.get() + delta, 2)))
        self.speed_var.set(nv)
        self._on_speed_change(nv)

    def _apply_medal_only(self) -> None:
        if self.engine is not None:
            self.engine.update_medal_config(self._build_medal_config())
            self.board.render_frame()

    def _on_visual_toggle(self) -> None:
        self.board.show_school_inline = bool(self.show_school_var.get())
        self.board.show_medals = bool(self.show_medals_var.get())
        self.board.render_frame()

    def load_demo(self) -> None:
        self.stop_auto_play()
        self.demo_mode = True
        snap = build_demo_contest_snapshot()
        self.raw_snapshot = snap
        self._init_engine(snap, apply_filter=False)
        self._set_status("已加载 XCPC 演示赛（未覆盖你的真实比赛 ID）！按空格键 (Space) 开始滚榜。", "#C084FC")

    def fetch_from_nowcoder(self) -> None:
        if self.fetching:
            return
        try:
            cid = parse_contest_id(self.contest_id_var.get())
        except NowcoderAPIError as exc:
            messagebox.showwarning("参数检查", str(exc))
            return
        if cid == 999999:
            messagebox.showwarning("提示", "999999 是内置演示赛编号，请先输入真实的牛客比赛 ID（例如 145170）！")
            return

        self.demo_mode = False

        self.stop_auto_play()
        self._save_settings()
        self.fetching = True
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self.fetch_btn.configure(state="disabled", text="正在拉取牛客接口...")
        self._set_status(f"正在连接牛客比赛 #{cid} ...", "#38BDF8")

        cfg = self._build_filter_config()
        fast_search = bool(self.fast_search_var.get())
        include_unsub = bool(self.include_unsubmitted_var.get())
        fetch_subs = bool(self.fetch_subs_var.get())
        only_contest = bool(self.only_contest_var.get())
        cookie = self.cookie_box.get("1.0", "end").strip()

        def _worker() -> None:
            client = NowcoderClient(cookie=cookie)
            try:
                snap = client.fetch_rank_snapshot(
                    contest_id=cid,
                    filter_cfg=cfg if fast_search else None,
                    fast_search=fast_search,
                    only_contest_rank=only_contest,
                    progress_cb=lambda m: self.after(0, lambda msg=m: self._set_status(msg, "#38BDF8")),
                    cancel_event=cancel_ev,
                )
                if cookie and not cancel_ev.is_set():
                    # Merge real ACs from admin balloon tracker & status-list FIRST (penetrates frozen scoreboard!)
                    client.merge_frozen_acs_from_admin_apis(
                        cid,
                        snap,
                        only_contest_rank=only_contest,
                        filter_cfg=cfg,
                        cancel_event=cancel_ev,
                    )
                    if include_unsub and not cancel_ev.is_set():
                        client.enrich_teams_with_admin_participants(
                            cid,
                            snap.teams,
                            problems=snap.problems,
                            include_unsubmitted=True,
                        )
                matched = filter_teams(snap.teams, cfg)
                if fetch_subs and matched and not cancel_ev.is_set():
                    subs = client.fetch_submissions_for_teams(
                        contest_id=cid,
                        teams=matched,
                        begin_time_ms=snap.meta.begin_time_ms,
                        end_time_ms=snap.meta.end_time_ms if only_contest else 0,
                        progress_cb=lambda m: self.after(0, lambda msg=m: self._set_status(msg, "#38BDF8")),
                        cancel_event=cancel_ev,
                    )
                    snap.submissions = subs
                self.after(0, lambda s=snap, cev=cancel_ev: self._on_fetch_done(s, cev))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda m=err, cev=cancel_ev: self._on_fetch_failed(m, cev))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_fetch_done(self, snapshot: ContestSnapshot, cancel_ev: threading.Event | None = None) -> None:
        self.fetching = False
        self.fetch_btn.configure(state="normal", text="拉取牛客并生成封榜")
        if (cancel_ev is not None and cancel_ev.is_set()) or self.demo_mode:
            return
        if snapshot.meta.freeze_duration_min >= 0:
            self.freeze_min_var.set(str(snapshot.meta.freeze_duration_min))
        self.raw_snapshot = snapshot
        self._init_engine(snapshot, apply_filter=True)
        if self.engine is not None:
            if self.engine.unresolved_frozen_count > 0:
                self._set_status(
                    f"警告：有 {self.engine.unresolved_frozen_count} 个封榜格未拿到真实结果（请检查管理员 Cookie 或导入后台 .ndjson）！",
                    "#F97316",
                )
                messagebox.showwarning(
                    "检测到封榜期未返回真实判题结果",
                    f"当前榜单中有 {self.engine.unresolved_frozen_count} 个封榜提交仅显示“封榜/等待评判”，"
                    "尚未拿到真实的 AC/WA 结果（继续滚榜会全部显示为未通过）。\n\n"
                    "解决方法（二选一）：\n"
                    "1. 确认已填入「管理员账号」的完整 Cookie，并勾选「同步提交记录」后重新拉取；\n"
                    "2. 比赛结束后在牛客后台「管理比赛 → 导出滚榜数据」下载 .ndjson，直接点本工具「导入 NDJSON/JSON」离线滚榜（最稳妥）！",
                )
            else:
                self._set_status(
                    f"加载成功！匹配 {len(self.engine.teams)} 支队伍，待揭晓封榜提交 {self.engine.total_pending_initial} 格。",
                    "#22C55E",
                )

    def _on_fetch_failed(self, msg: str, cancel_ev: threading.Event | None = None) -> None:
        self.fetching = False
        self.fetch_btn.configure(state="normal", text="拉取牛客并生成封榜")
        if (cancel_ev is not None and cancel_ev.is_set()) or ("已取消" in msg):
            return
        safe_msg = tk_safe_text(msg)
        self._set_status(f"拉取失败：{safe_msg}", "#EF4444")
        messagebox.showerror("牛客接口拉取失败", safe_msg)

    def rebuild_engine_from_loaded(self) -> None:
        if self.raw_snapshot is None:
            messagebox.showinfo("提示", "请先拉取牛客比赛、导入离线包或加载演示赛。")
            return
        self.stop_auto_play()
        self._save_settings()
        self._init_engine(self.raw_snapshot, apply_filter=True)
        if self.engine is not None:
            if self.engine.unresolved_frozen_count > 0:
                self._set_status(
                    f"警告：有 {self.engine.unresolved_frozen_count} 个封榜格缺少真实结果（请填管理员 Cookie 或导入 .ndjson）！",
                    "#F97316",
                )
            else:
                self._set_status(
                    f"已重新生成封榜：{len(self.engine.teams)} 队，封榜 {self.engine.freeze_minutes} 分钟，待揭晓 {self.engine.total_pending_initial} 格。",
                    "#38BDF8",
                )

    def _init_engine(self, snapshot: ContestSnapshot, apply_filter: bool = True) -> None:
        if apply_filter:
            cfg = self._build_filter_config()
            teams = filter_teams(snapshot.teams, cfg)
            summary = cfg.summary_text()
        else:
            teams = list(snapshot.teams)
            summary = snapshot.filter_summary or "离线导入队伍"

        filtered = ContestSnapshot(
            meta=snapshot.meta,
            problems=snapshot.problems,
            teams=teams,
            submissions=snapshot.submissions,
            fetched_at_ms=snapshot.fetched_at_ms,
            filter_summary=summary,
        )
        self.active_snapshot = filtered
        self.engine = ResolverEngine(
            snapshot=filtered,
            freeze_minutes=self._freeze_minutes(),
            medal_config=self._build_medal_config(),
        )
        self.board.speed_multiplier = float(self.speed_var.get())
        self.board.set_engine(self.engine)
        self.board.focus_set()
        if hasattr(self, "award_btn"):
            self.award_btn.configure(text="★ 颁奖", fg_color="#CA8A04", hover_color="#A16207", text_color="#09090B")

    # ------------------------------------------------------------------
    # Resolver Playback Controls
    # ------------------------------------------------------------------

    def _cancel_pending_reveal(self) -> None:
        if self._pending_reveal_after_id is not None:
            try:
                self.after_cancel(self._pending_reveal_after_id)
            except Exception:
                pass
            self._pending_reveal_after_id = None

    def toggle_award_showcase(self) -> None:
        if self.engine is None:
            messagebox.showinfo("提示", "请先拉取牛客比赛、导入离线包或加载演示赛。")
            return
        if self.board.award_mode:
            self.exit_award_showcase()
            return

        self.stop_auto_play()
        self._cancel_pending_reveal()
        # If frozen submissions remain unrevealed, confirm resolving first so final medals are accurate
        unrevealed = self.engine.total_pending_initial - self.engine.revealed_pending_count
        if unrevealed > 0 and self.engine.phase != "FINISHED":
            if not messagebox.askyesno(
                "确认进入颁奖大屏",
                f"当前还有 {unrevealed} 个封榜提交未揭晓。\n是否立即揭晓终榜并开始「获奖选手逐个大屏展示」？",
            ):
                return
            ev = self.engine.resolve_all()
            self.board.on_step_event(ev)

        reverse_order = self.award_order_var.get().startswith("倒序")
        count = self.board.start_award_showcase(reverse_order=reverse_order, include_tier_intros=True)
        if count <= 0:
            messagebox.showinfo("暂无获奖队伍", "当前奖牌配置下没有获奖队伍，请在左侧调整金/银/铜比例或名额后再试。")
            return

        # Auto-hide sidebar & bottom dock so the award ceremony fills the entire screen cleanly!
        if self.sidebar_visible:
            self.toggle_sidebar()
        if self.dock_visible:
            self.toggle_dock()
        self.board.focus_set()
        if hasattr(self, "award_btn"):
            self.award_btn.configure(text="↩ 榜单", fg_color="#3B82C4", hover_color="#2D69A0", text_color="#FFFFFF")
        slide = self.board.current_award_slide()
        if slide is not None and self.sound_enabled_var.get():
            _play_award_sound(slide.medal, slide.is_champion)

    def exit_award_showcase(self) -> None:
        self.stop_auto_play()
        self.board.stop_award_showcase()
        if (not self.is_fullscreen) and (not self.dock_visible):
            self.toggle_dock()
        if hasattr(self, "award_btn"):
            self.award_btn.configure(text="★ 颁奖", fg_color="#CA8A04", hover_color="#A16207", text_color="#09090B")

    def _maybe_show_live_award(self, ev: StepEvent) -> None:
        if not self.live_award_popup_var.get() or self.engine is None:
            return
        if ev.kind == "TEAM_FINALIZED" and ev.medal in ("GOLD", "SILVER", "BRONZE") and ev.team_uid is not None:
            idx = self.engine.row_index_of(ev.team_uid)
            if idx is not None:
                team = self.engine.teams[idx]
                self.board.show_live_award_popup(team)
                if self.sound_enabled_var.get():
                    _play_award_sound(team.medal, is_champion=(team.medal == "GOLD" and team.official_rank == 1))

    def step_forward(self) -> None:
        if self.engine is None:
            return
        if self.board.dismiss_live_award_popup():
            return
        if self.board.award_mode:
            moved = self.board.award_next()
            if moved:
                slide = self.board.current_award_slide()
                if slide is not None and slide.kind == "WINNER" and self.sound_enabled_var.get():
                    _play_award_sound(slide.medal, slide.is_champion)
            else:
                self.stop_auto_play()
            return
        if self.board.dismiss_splash():
            return

        # If a single-press auto-reveal flash is in flight, finish revealing immediately on rapid tap!
        if self._pending_reveal_after_id is not None:
            self._cancel_pending_reveal()
            ev2 = self.engine.step_forward(two_step=True)
            self.board.on_step_event(ev2)
            if self.sound_enabled_var.get():
                _play_resolver_sound(ev2)
            self._maybe_show_live_award(ev2)
            if ev2.kind == "FINISHED":
                self.stop_auto_play()
            return

        manual_two_step = bool(self.two_step_var.get())
        ev = self.engine.step_forward(two_step=True)
        self.board.on_step_event(ev)
        if self.sound_enabled_var.get():
            _play_resolver_sound(ev)
        self._maybe_show_live_award(ev)

        if ev.kind == "FINISHED":
            self.stop_auto_play()
            return

        # Default single-press smooth mode: briefly flash the yellow cell (~320ms), then auto-reveal!
        if not manual_two_step and ev.kind == "FOCUS_CELL":
            delay_ms = max(140, int(340 / max(0.5, float(self.speed_var.get()))))

            def _complete_reveal() -> None:
                self._pending_reveal_after_id = None
                if self.engine is None or self.engine.focused_cell is None:
                    return
                ev_res = self.engine.step_forward(two_step=True)
                self.board.on_step_event(ev_res)
                if self.sound_enabled_var.get():
                    _play_resolver_sound(ev_res)
                self._maybe_show_live_award(ev_res)
                if ev_res.kind == "FINISHED":
                    self.stop_auto_play()

            self._pending_reveal_after_id = self.after(delay_ms, _complete_reveal)

    def step_fast(self) -> None:
        if self.engine is None:
            return
        if self.board.award_mode:
            self.step_forward()
            return
        self._cancel_pending_reveal()
        if self.board.dismiss_splash():
            return
        ev = self.engine.step_fast_team()
        self.board.on_step_event(ev)
        if self.sound_enabled_var.get():
            _play_resolver_sound(ev)
        if ev.kind == "FINISHED":
            self.stop_auto_play()

    def step_back(self) -> None:
        if self.engine is None:
            return
        if self.board.dismiss_live_award_popup():
            return
        if self.board.award_mode:
            self.stop_auto_play()
            self.board.award_prev()
            return
        self._cancel_pending_reveal()
        self.stop_auto_play()
        ev = self.engine.step_back()
        if ev is not None:
            self.board.on_step_event(ev)

    def reset_resolver(self) -> None:
        if self.engine is None:
            return
        self._cancel_pending_reveal()
        self.stop_auto_play()
        if self.board.award_mode:
            self.exit_award_showcase()
        ev = self.engine.reset()
        self.board.on_step_event(ev)

    def resolve_all(self) -> None:
        if self.engine is None:
            return
        self._cancel_pending_reveal()
        self.stop_auto_play()
        if self.board.award_mode:
            self.exit_award_showcase()
        ev = self.engine.resolve_all()
        self.board.on_step_event(ev)

    def toggle_auto_play(self) -> None:
        if self.engine is None:
            return
        if self.auto_playing:
            self.stop_auto_play()
        else:
            if self.board.award_mode:
                # Inside Award Showcase: auto-advance slides (NEVER reset final standings!)
                if self.board._award_slides and self.board._award_idx >= len(self.board._award_slides) - 1:
                    self.board._award_idx = 0
                    self.board._award_slide_ts = time.perf_counter()
                    self.board.render_frame()
                self.auto_playing = True
                self.auto_btn.configure(text="⏸ 暂停", fg_color="#D97706", hover_color="#B45309")
                self._auto_tick()
                return
            self.board.dismiss_splash()
            if self.engine.phase == "FINISHED":
                self.reset_resolver()
            self.auto_playing = True
            self.auto_btn.configure(text="⏸ 暂停", fg_color="#D97706", hover_color="#B45309")
            self._auto_tick()

    def stop_auto_play(self) -> None:
        self.auto_playing = False
        if self._auto_after_id is not None:
            try:
                self.after_cancel(self._auto_after_id)
            except Exception:
                pass
            self._auto_after_id = None
        if hasattr(self, "auto_btn"):
            self.auto_btn.configure(text="⚡ 自动", fg_color="#3355AA", hover_color="#29458C")

    def _auto_tick(self) -> None:
        if not self.auto_playing or self.engine is None:
            return
        speed = max(0.4, float(self.speed_var.get()))

        # Auto-advance Award Winner Big-Screen Slideshow when in Award Mode!
        if self.board.award_mode:
            moved = self.board.award_next()
            if not moved:
                self.stop_auto_play()
                return
            slide = self.board.current_award_slide()
            if slide is not None and slide.kind in ("WINNER", "TIER_SUMMARY", "ALL_SUMMARY") and self.sound_enabled_var.get():
                _play_award_sound("GOLD" if slide.medal == "ALL" else slide.medal, slide.is_champion or slide.kind == "ALL_SUMMARY")
            base_ms = 2400 if (slide and slide.kind == "TIER_INTRO") else (5200 if (slide and slide.kind in ("TIER_SUMMARY", "ALL_SUMMARY")) else (4600 if (slide and (slide.is_champion or slide.medal == "GOLD")) else 3400))
            self._auto_after_id = self.after(max(800, int(base_ms / speed)), self._auto_tick)
            return

        if self.board.dismiss_live_award_popup():
            self._auto_after_id = self.after(max(220, int(450 / speed)), self._auto_tick)
            return

        ev = self.engine.step_forward(two_step=True)
        self.board.on_step_event(ev)
        if self.sound_enabled_var.get():
            _play_resolver_sound(ev)
        self._maybe_show_live_award(ev)
        if ev.kind == "FINISHED":
            self.stop_auto_play()
            return

        # Dynamic pacing: dramatic pause on Top 5, awards & big rank climbs!
        if self.board._live_award_popup is not None:
            base_ms = 3200 if ev.medal == "GOLD" else 2400
        elif ev.kind == "TEAM_FINALIZED":
            base_ms = 900 if (ev.new_row_index is not None and ev.new_row_index < 3) else 340
        elif ev.kind == "FOCUS_CELL":
            base_ms = 950 if (ev.old_row_index is not None and ev.old_row_index < 5) else 520
        elif ev.kind == "REVEAL_AC":
            base_ms = 1150 if (ev.rank_gain > 0 or ev.medal == "GOLD") else 680
        else:
            base_ms = 560

        delay = max(120, int(base_ms / speed))
        self._auto_after_id = self.after(delay, self._auto_tick)

    def toggle_sidebar(self) -> None:
        if self.sidebar_visible:
            self.sidebar.pack_forget()
            self.sidebar_visible = False
            self.board.focus_set()
        else:
            self.sidebar.pack(side="left", fill="y", before=self.stage_wrap)
            self.sidebar_visible = True

    def toggle_dock(self) -> None:
        if self.dock_visible:
            self.dock.pack_forget()
            self.dock_visible = False
            self.board.focus_set()
        else:
            self.dock.pack(fill="x", side="bottom", before=self.board)
            self.dock_visible = True

    def toggle_fullscreen(self) -> None:
        self.is_fullscreen = not self.is_fullscreen
        self.attributes("-fullscreen", self.is_fullscreen)
        if self.is_fullscreen:
            # Pure ICPC Tools stage: hide BOTH sidebar and bottom control dock, and move focus to board!
            if self.sidebar_visible:
                self.toggle_sidebar()
            if self.dock_visible:
                self.toggle_dock()
            self.board.focus_set()
        else:
            if not self.dock_visible:
                self.toggle_dock()
            if not self.sidebar_visible:
                self.toggle_sidebar()
            self.board.focus_set()

    def toggle_help_overlay(self) -> None:
        self.board.show_help_overlay = not self.board.show_help_overlay
        self.board.render_frame()

    # ------------------------------------------------------------------
    # Offline Import / Export
    # ------------------------------------------------------------------

    def import_offline_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="选择离线滚榜文件 (牛客导出 .ndjson / 本工具 .json / XCPCIO config.json)",
            filetypes=[("滚榜数据 (*.ndjson;*.json)", "*.ndjson;*.json"), ("NDJSON 事件流", "*.ndjson"), ("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            snap, freeze_min, mc = load_resolver_package(path)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc))
            return

        self.stop_auto_play()
        self.demo_mode = False
        self.raw_snapshot = snap
        self.freeze_min_var.set(str(freeze_min))
        # Preserve user's configured medal counts (e.g. 1/2/3) when importing NDJSON/XCPCIO which carry no medal config!
        if Path(path).suffix.lower() not in (".ndjson", ".jsonl") and snap.filter_summary not in ("NDJSON 离线导入", "XCPCIO 离线导入"):
            if mc.mode == "count":
                self.medal_mode_var.set("固定名额")
                self.gold_var.set(str(mc.gold_count))
                self.silver_var.set(str(mc.silver_count))
                self.bronze_var.set(str(mc.bronze_count))
            else:
                self.medal_mode_var.set("按比例")
                self.gold_var.set(str(int(round(mc.gold_ratio * 100))))
                self.silver_var.set(str(int(round(mc.silver_ratio * 100))))
                self.bronze_var.set(str(int(round(mc.bronze_ratio * 100))))
            self._on_medal_mode_switch()
            self.medal_by_school_var.set(mc.by_school)

        # If user has configured school/prefix rules, apply them to imported NDJSON/JSON too!
        has_rules = not self._build_filter_config().is_empty()
        self._init_engine(snap, apply_filter=has_rules)
        shown_n = len(self.engine.teams) if self.engine else len(snap.teams)
        self._set_status(f"已导入：{Path(path).name}（总 {len(snap.teams)} 队，当前筛选显示 {shown_n} 队）", "#22C55E")

    def export_ndjson_dialog(self) -> None:
        if self.active_snapshot is None:
            messagebox.showinfo("提示", "请先加载比赛数据后再导出 NDJSON。")
            return
        cid = self.active_snapshot.meta.contest_id
        path = filedialog.asksaveasfilename(
            title="导出筛选后的 ICPC Tools Resolver .ndjson 文件",
            defaultextension=".ndjson",
            initialfile=f"nowcoder_{cid}_filtered_resolver.ndjson",
            filetypes=[("ICPC Tools NDJSON", "*.ndjson")],
        )
        if not path:
            return
        export_icpc_ndjson(path, self.active_snapshot, self._freeze_minutes())
        self._set_status(f"已导出筛选后 NDJSON：{Path(path).name}", "#22C55E")
        messagebox.showinfo(
            "导出成功",
            f"已导出仅包含当前筛选学校/前缀选手的 ICPC Tools .ndjson 文件：\n{path}\n\n"
            "既可在本程序直接导入，也可直接用官方 ICPC Tools Resolver 打开！",
        )

    def choose_logo_dir_dialog(self) -> None:
        folder = filedialog.askdirectory(title="选择校徽目录（支持 organizations/<校名>/logo.png 或 <校名>.png）")
        if not folder:
            return
        self.logo_dir_str = folder
        self.board.set_logo_dir(folder)
        self._save_settings()
        self._set_status(f"已设置校徽目录：{Path(folder).name}", "#60A5FA")

    def export_offline_dialog(self) -> None:
        if self.active_snapshot is None:
            messagebox.showinfo("提示", "请先加载比赛数据后再保存离线包。")
            return
        cid = self.active_snapshot.meta.contest_id
        path = filedialog.asksaveasfilename(
            title="保存离线滚榜数据包 (JSON)",
            defaultextension=".json",
            initialfile=f"nowcoder_resolver_{cid}.json",
            filetypes=[("JSON 文件", "*.json")],
        )
        if not path:
            return
        save_resolver_package(path, self.active_snapshot, self._freeze_minutes(), self._build_medal_config())
        self._set_status(f"已保存离线包至：{Path(path).name}", "#22C55E")
        messagebox.showinfo("保存成功", f"离线滚榜数据包已保存到：\n{path}\n现场可断网直接导入滚榜！")

    def export_xcpcio_dialog(self) -> None:
        if self.active_snapshot is None:
            messagebox.showinfo("提示", "请先加载比赛数据后再导出 XCPCIO 格式。")
            return
        out_dir = filedialog.askdirectory(title="选择 XCPCIO 数据导出目录（将生成 config.json / team.json / run.json）")
        if not out_dir:
            return
        target = export_xcpcio_bundle(out_dir, self.active_snapshot, self._freeze_minutes())
        self._set_status(f"已导出 XCPCIO 文件到：{target}", "#22C55E")
        messagebox.showinfo(
            "导出成功",
            f"已在以下目录生成标准 XCPCIO 榜单文件：\n{target}\n\n包含：config.json、team.json、run.json",
        )

    def _on_close(self) -> None:
        self._cancel_pending_reveal()
        self.stop_auto_play()
        self._cancel_event.set()
        self.board.stop_loop()
        self._save_settings()
        self.destroy()
