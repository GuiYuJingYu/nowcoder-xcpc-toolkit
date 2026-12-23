from __future__ import annotations

import math
import random
import time
import tkinter as tk
from tkinter import font as tkfont
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from common.models import tk_safe_text

from .ceremony_art import (
    DEFAULT_CONTEST_SUBTITLE,
    DEFAULT_CONTEST_TITLE,
    THEME_PALETTES,
    CeremonyArtEngine,
    TeamRosterMatcher,
    clean_ceremony_team_name,
    get_app_root,
)
from .engine import ResolverEngine, ResolverTeam, StepEvent

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None


FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"
DEFAULT_LOGO_DIR = get_app_root() / "logos"

# Official ICPC Tools Resolver 2.6 Palette (verified from discuss/1643010 screenshots)
ICPC_COLORS = {
    "bg_black": "#000000",
    "row_odd": "#282828",      # Odd rank rows (1, 3, 5, ...)
    "row_even": "#000000",     # Even rank rows (2, 4, 6, ...)
    "row_active": "#16304F",   # Currently resolving team row highlight
    "row_rising": "#1B3F6B",   # Rising team highlight during FLIP climb
    "header_text": "#CCCCCC",
    "divider": "#B8B8B8",
    "text_white": "#FFFFFF",
    "text_sub": "#9CA3AF",
    # Problem pills (lower tier inside each row)
    "pill_ac_bg": "#10A810",        # Bright solid ICPC green
    "pill_ac_bd": "#10A810",
    "pill_fb_bg": "#083808",        # Dark forest-green fill for First to Solve
    "pill_fb_bd": "#18C018",        # Crisp bright green border for First to Solve
    "pill_pend_bg": "#3355AA",      # Royal/slate blue for Frozen/Pending
    "pill_pend_bd": "#446BCE",
    "pill_wa_bg": "#B82020",        # Crimson red for Rejected/WA
    "pill_wa_bd": "#D03030",
    "pill_untried_odd": "#1F1F1F",  # Subtle dark pill on charcoal row
    "pill_untried_even": "#1A1A1A", # Subtle dark pill on black row
    "pill_untried_fg": "#6E6E6E",
    "pill_focus_a": "#D97706",      # Blinking amber/gold while resolving
    "pill_focus_b": "#FDE047",
    # Medal accents
    "gold": "#EAB308",
    "silver": "#D1D5DB",
    "bronze": "#CD7F32",
    "star": "#A855F7",
}


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02X}{g:02X}{b:02X}"


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float = 5.0,
    **kwargs: Any,
) -> int:
    r = min(r, max(0.0, (x2 - x1) / 2.0), max(0.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=10, **kwargs)


@dataclass
class ConfettiParticle:
    x: float
    y: float
    vx: float
    vy: float
    size: float
    color: str
    life: float
    max_life: float


@dataclass
class AwardSlide:
    kind: str  # "TIER_INTRO" | "WINNER" | "TIER_SUMMARY" | "ALL_SUMMARY"
    medal: str  # "GOLD" | "SILVER" | "BRONZE" | "ALL"
    is_champion: bool = False
    tier_count: int = 0
    team: ResolverTeam | None = None
    tier_teams: list[ResolverTeam] | None = None
    all_tiers: dict[str, list[ResolverTeam]] | None = None
    winner_index: int = 0   # 1-based among winners
    winner_total: int = 0


def build_award_slides(
    teams: list[ResolverTeam],
    reverse_order: bool = True,
    include_tier_intros: bool = True,
    include_tier_summaries: bool = True,
) -> list[AwardSlide]:
    """Build ordered big-screen ceremony slides for all medal-winning teams.

    For each medal tier (default Bronze -> Silver -> Gold climax):
      1. TIER_INTRO (award tier opener)
      2. WINNER spotlight slides one by one
      3. TIER_SUMMARY (full-screen group showcase of all Bronze / Silver / Gold winners for stage photo!)
    And finally:
      4. ALL_SUMMARY (3-column Gold / Silver / Bronze full honor roll!)
    """
    winners = [t for t in teams if (not t.is_star) and t.medal in ("GOLD", "SILVER", "BRONZE")]
    if not winners:
        return []

    by_tier: dict[str, list[ResolverTeam]] = {"GOLD": [], "SILVER": [], "BRONZE": []}
    for t in winners:
        by_tier[t.medal].append(t)

    tier_seq = ["BRONZE", "SILVER", "GOLD"] if reverse_order else ["GOLD", "SILVER", "BRONZE"]
    total_w = len(winners)
    slides: list[AwardSlide] = []
    w_idx = 0

    for tier in tier_seq:
        tier_official = list(by_tier[tier])  # Ranked ascending (best rank first)
        if not tier_official:
            continue
        if include_tier_intros:
            slides.append(
                AwardSlide(
                    kind="TIER_INTRO",
                    medal=tier,
                    tier_count=len(tier_official),
                    winner_total=total_w,
                )
            )

        walk_list = list(reversed(tier_official)) if reverse_order else list(tier_official)
        for t in walk_list:
            w_idx += 1
            slides.append(
                AwardSlide(
                    kind="WINNER",
                    medal=tier,
                    is_champion=(tier == "GOLD" and t.official_rank == 1),
                    tier_count=len(tier_official),
                    team=t,
                    winner_index=w_idx,
                    winner_total=total_w,
                )
            )

        if include_tier_summaries:
            slides.append(
                AwardSlide(
                    kind="TIER_SUMMARY",
                    medal=tier,
                    tier_count=len(tier_official),
                    tier_teams=tier_official,  # Displayed in official rank order (best at top!)
                    winner_total=total_w,
                )
            )

    if include_tier_summaries:
        slides.append(
            AwardSlide(
                kind="ALL_SUMMARY",
                medal="ALL",
                tier_count=total_w,
                all_tiers=by_tier,
                winner_total=total_w,
            )
        )

    return slides


class XCPCBoardCanvas(tk.Canvas):
    """60FPS Official ICPC Tools Resolver 2.6 Style Scoreboard Canvas.

    Features:
      - Automatic circular school emblem matching from logos/organizations/<school>/logo.png
      - Responsive pagination mode (default 6 teams/page for crisp full-height stage layout)
      - Pure black (#000000) & charcoal (#282828) seamless alternating rows
      - Exact ICPC Tools two-tier layout (Name + horizontal rounded problem pills)
      - Smooth 60FPS FLIP rank-climbing animation & page transitions
    """

    TOP_INFO_H = 30
    COL_HEADER_H = 26
    DEFAULT_ROW_H = 68

    def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
        super().__init__(
            master,
            bg=ICPC_COLORS["bg_black"],
            highlightthickness=0,
            bd=0,
            **kwargs,
        )
        self.engine: ResolverEngine | None = None
        self.speed_multiplier: float = 1.0
        self.show_help_overlay: bool = False
        self.show_splash: bool = False
        self.show_school_inline: bool = False  # Clean ICPC look when school emblem already shown
        self.show_medals: bool = True
        self.custom_title: str = ""  # Optional user-defined contest alias for stage & ceremony!

        # Pagination: >0 = exact teams per page; 0 = continuous scroll mode
        self.page_size: int = 6
        self.current_page: int = 0

        # Auto-load custom logos/ (organizations/<school>/logo.png & brand/*.png)
        self.logo_dir: Path | None = DEFAULT_LOGO_DIR if DEFAULT_LOGO_DIR.exists() else None
        self._logo_pil_cache: dict[str, Any] = {}
        self._logo_tk_cache: dict[tuple[str, int], Any] = {}
        self._art = CeremonyArtEngine()
        self._roster = TeamRosterMatcher()

        # Smooth FLIP animation state in ROW-INDEX units (so resizing/DPI never desyncs!)
        self._row_pos: dict[int, float] = {}
        self._row_start_pos: dict[int, float] = {}
        self._row_target_pos: dict[int, float] = {}
        self._anim_start_ts: float = 0.0
        self._anim_duration: float = 0.55
        self._rising_uid: int | None = None

        # Reveal flash state: (uid, prob_pos, kind, start_ts)
        self._flash_cell: tuple[int, int, str, float] | None = None

        # Camera vertical scroll in ROW-INDEX units (smoothly lerped!)
        self._cam_row: float = 0.0
        self._cam_target_row: float = 0.0
        self._manual_scroll: bool = False

        # Floating banner toast: (text, accent_color, expire_ts)
        self._toast: tuple[str, str, float] | None = None

        # Celebration confetti particles
        self._particles: list[ConfettiParticle] = []
        self._font_cache: dict[tuple[str, int, str], tkfont.Font] = {}

        # Full-screen Award Ceremony Spotlight state
        self.award_mode: bool = False
        self._award_slides: list[AwardSlide] = []
        self._award_idx: int = 0
        self._award_slide_ts: float = 0.0
        self._live_award_popup: AwardSlide | None = None

        self._last_frame_ts = time.perf_counter()
        self._loop_after_id: str | None = None

        self.on_left_click = None
        self.on_right_click = None
        self.bind("<MouseWheel>", self._on_mouse_wheel)
        self.bind("<Button-1>", self._handle_left_click)
        self.bind("<Button-3>", self._handle_right_click)
        self.bind("<Configure>", lambda _: self.render_frame())
        self._schedule_loop()

    @property
    def header_h(self) -> int:
        return self.TOP_INFO_H + self.COL_HEADER_H

    @property
    def total_pages(self) -> int:
        if self.engine is None or not self.engine.teams or self.page_size <= 0:
            return 1
        return max(1, math.ceil(len(self.engine.teams) / self.page_size))

    def effective_row_h(self, canvas_h: int | None = None) -> float:
        h = max(360, canvas_h if canvas_h is not None else self.winfo_height())
        avail = max(240, h - self.header_h - 4)
        if self.page_size > 0:
            # Fill viewport height cleanly for `page_size` rows (even on 1080p/1440p fullscreen!)
            return max(70.0, min(210.0, avail / float(self.page_size)))
        return float(self.DEFAULT_ROW_H)

    @property
    def row_stride(self) -> float:
        return self.effective_row_h()

    def _measure_px(self, text: str, font_tuple: tuple[Any, ...]) -> int:
        safe = tk_safe_text(text)
        fam = str(font_tuple[0])
        sz = int(font_tuple[1])
        wt = str(font_tuple[2]) if len(font_tuple) > 2 else "normal"
        key = (fam, sz, wt)
        f = self._font_cache.get(key)
        if f is None:
            f = tkfont.Font(family=fam, size=sz, weight=wt)
            self._font_cache[key] = f
        return int(f.measure(safe))

    def _fit_text_px(self, text: str, font_tuple: tuple[Any, ...], max_px: float) -> str:
        s = tk_safe_text(text)
        limit = max(24, int(max_px))
        if self._measure_px(s, font_tuple) <= limit:
            return s
        ell = "…"
        lo, hi = 1, len(s)
        best = ell
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = s[:mid] + ell
            if self._measure_px(cand, font_tuple) <= limit:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def display_contest_title(self) -> str:
        alias = (self.custom_title or "").strip()
        if alias:
            return tk_safe_text(alias)
        if self.engine is None:
            return ""
        return tk_safe_text(self.engine.meta.title or f"牛客比赛 #{self.engine.meta.contest_id}")

    def set_custom_title(self, alias: str) -> None:
        self.custom_title = (alias or "").strip()
        self.render_frame()

    def set_page_size(self, page_size: int) -> None:
        self.page_size = max(0, int(page_size))
        self.current_page = 0
        self._manual_scroll = False
        if self.engine is not None:
            focus_idx = 0 if self.engine.phase == "FINISHED" else max(0, self.engine.cursor)
            self._sync_camera_to_index(focus_idx, immediate=True)
        self.render_frame()

    def set_logo_dir(self, folder: str | Path | None) -> None:
        if folder and Path(folder).exists():
            self.logo_dir = Path(folder)
        elif DEFAULT_LOGO_DIR.exists():
            self.logo_dir = DEFAULT_LOGO_DIR
        else:
            self.logo_dir = None
        self._logo_pil_cache.clear()
        self._logo_tk_cache.clear()
        self.render_frame()

    def _resolve_logo_path(self, school: str, user_name: str = "") -> Path | None:
        search_dirs: list[Path] = []
        if self.logo_dir is not None and self.logo_dir.exists():
            search_dirs.append(self.logo_dir)
        if DEFAULT_LOGO_DIR.exists() and DEFAULT_LOGO_DIR not in search_dirs:
            search_dirs.append(DEFAULT_LOGO_DIR)
        if not search_dirs:
            return None

        key = (school or "").strip()
        keys_to_try: list[str] = []
        if key:
            keys_to_try.append(key)
        else:
            return None

        for d in search_dirs:
            for k in keys_to_try:
                for p in (
                    d / "organizations" / k / "logo.png",
                    d / "organizations" / k / "logo.jpg",
                    d / k / "logo.png",
                    d / f"{k}.png",
                    d / f"{k}.jpg",
                    d / f"{k}.webp",
                ):
                    if p.exists() and p.is_file():
                        return p
            # Prefix fallback inside organizations/ (e.g. "星辰科技大学(东校区)" -> organizations/星辰科技大学/logo.png)
            org_dir = d / "organizations"
            if org_dir.exists() and org_dir.is_dir():
                kl = key.lower()
                for sub in org_dir.iterdir():
                    if sub.is_dir() and len(sub.name) >= 2 and sub.name.lower() in kl:
                        for fn in ("logo.png", "logo.jpg", "logo.webp"):
                            cand = sub / fn
                            if cand.exists() and cand.is_file():
                                return cand
        return None

    def _get_school_logo(self, school: str, user_name: str = "", target_px: int = 48) -> Any:
        if Image is None or ImageTk is None:
            return None
        # Bucket size to multiples of 4px to avoid unnecessary re-resizing during window drag
        sz = max(32, min(96, int(round(target_px / 4.0) * 4)))
        path = self._resolve_logo_path(school, user_name)
        if path is None:
            return None
        pkey = str(path)
        ckey = (pkey, sz)
        if ckey in self._logo_tk_cache:
            return self._logo_tk_cache[ckey]
        try:
            pil_img = self._logo_pil_cache.get(pkey)
            if pil_img is None:
                pil_img = Image.open(path).convert("RGBA")
                self._logo_pil_cache[pkey] = pil_img
            resized = pil_img.resize((sz, sz), Image.Resampling.LANCZOS)
            tk_img = ImageTk.PhotoImage(resized)
            if len(self._logo_tk_cache) >= 128:
                self._logo_tk_cache.pop(next(iter(self._logo_tk_cache)))
            self._logo_tk_cache[ckey] = tk_img
            return tk_img
        except Exception:
            return None

    def set_engine(self, engine: ResolverEngine, with_splash: bool = True) -> None:
        self.engine = engine
        self.show_splash = bool(with_splash and engine.teams)
        self._row_pos.clear()
        self._row_start_pos.clear()
        self._row_target_pos.clear()
        self._rising_uid = None
        self._flash_cell = None
        self._particles.clear()
        self._toast = None
        self._manual_scroll = False
        self.award_mode = False
        self._award_slides = []
        self._award_idx = 0
        self._live_award_popup = None

        for i, team in enumerate(engine.teams):
            self._row_pos[team.uid] = float(i)
            self._row_start_pos[team.uid] = float(i)
            self._row_target_pos[team.uid] = float(i)

        # If there are NO pending frozen cells (e.g. pre-freeze preview), start at Page 1 (Rank 1)!
        # Otherwise start at the bottom-most page so bottom-up resolution starts cleanly on Page 2.
        start_idx = 0 if engine.total_pending_initial == 0 else max(0, engine.cursor)
        self._sync_camera_to_index(start_idx, immediate=True)
        self.render_frame()

    def dismiss_splash(self) -> bool:
        if self.show_splash:
            self.show_splash = False
            self.render_frame()
            return True
        return False

    def go_to_page(self, page_idx: int) -> None:
        if self.engine is None or not self.engine.teams or self.page_size <= 0:
            return
        self._manual_scroll = True
        self.current_page = max(0, min(self.total_pages - 1, page_idx))
        self._cam_target_row = float(self.current_page * self.page_size)
        self.render_frame()

    def next_page(self) -> None:
        if self.page_size > 0:
            self.go_to_page(self.current_page + 1)
        else:
            self.scroll_by_rows(4.0)

    def prev_page(self) -> None:
        if self.page_size > 0:
            self.go_to_page(self.current_page - 1)
        else:
            self.scroll_by_rows(-4.0)

    def on_step_event(self, event: StepEvent) -> None:
        if self.engine is None:
            return
        self.show_splash = False
        self._manual_scroll = False
        now = time.perf_counter()

        for i, team in enumerate(self.engine.teams):
            cur = self._row_pos.get(team.uid, float(i))
            self._row_start_pos[team.uid] = cur
            self._row_target_pos[team.uid] = float(i)

        self._anim_start_ts = now
        base_dur = 0.65 if event.kind == "REVEAL_AC" and event.rank_gain > 0 else 0.28
        self._anim_duration = max(0.14, base_dur / max(0.35, self.speed_multiplier))
        self._rising_uid = event.team_uid if event.kind == "REVEAL_AC" and event.rank_gain > 0 else None

        if event.kind in ("REVEAL_AC", "REVEAL_WA") and event.team_uid is not None and event.problem_pos is not None:
            self._flash_cell = (event.team_uid, event.problem_pos, event.kind, now)

        if event.kind == "REVEAL_AC":
            accent = "#FACC15" if (event.is_first_blood or event.medal == "GOLD" or event.rank_gain >= 3) else "#22C55E"
            self._toast = (event.message, accent, now + 2.5)
            if event.medal == "GOLD" or event.rank_gain >= 3 or (event.new_row_index is not None and event.new_row_index < 3):
                self._spawn_confetti(count=34 if event.new_row_index == 0 else 20)
        elif event.kind == "REVEAL_WA":
            self._toast = (event.message, "#EF4444", now + 1.8)
        elif event.kind == "TEAM_FINALIZED":
            if event.medal in ("GOLD", "SILVER", "BRONZE"):
                accent = {"GOLD": "#EAB308", "SILVER": "#E5E7EB", "BRONZE": "#CD7F32"}[event.medal]
                self._toast = (event.message, accent, now + 2.3)
                if event.medal == "GOLD":
                    self._spawn_confetti(count=40 if event.new_row_index == 0 else 22)
        elif event.kind == "FINISHED":
            self._toast = ("★ 滚榜圆满结束 — 终榜已定格！", "#EAB308", now + 4.5)
            self._spawn_confetti(count=55)
        elif event.kind in ("RESET", "RESOLVE_ALL"):
            self._rising_uid = None
            self._flash_cell = None
            self._toast = (event.message, "#60A5FA", now + 2.2)
            if event.kind == "RESOLVE_ALL":
                self._spawn_confetti(count=45)

        focus_idx = self.engine.cursor
        if event.kind == "REVEAL_AC" and event.new_row_index is not None and event.rank_gain > 0:
            if self.page_size > 0 and (event.new_row_index // self.page_size) < (self.engine.cursor // self.page_size):
                # Team jumped up onto an earlier page -> stay on active cursor page unless cursor is already there or Top 3
                focus_idx = event.new_row_index if event.new_row_index < 3 else self.engine.cursor
            else:
                focus_idx = max(0, min(len(self.engine.teams) - 1, event.new_row_index if event.new_row_index < 5 else self.engine.cursor))
        elif event.kind in ("FINISHED", "RESOLVE_ALL"):
            focus_idx = 0
        elif event.kind == "RESET" and self.engine.total_pending_initial == 0:
            focus_idx = 0

        self._sync_camera_to_index(max(0, focus_idx), immediate=(event.kind == "RESET"))
        self.render_frame()

    def _sync_camera_to_index(self, row_idx: int, immediate: bool = False) -> None:
        if self.engine is None or not self.engine.teams:
            return
        n = len(self.engine.teams)
        row_idx = max(0, min(n - 1, row_idx))

        if self.page_size > 0:
            page = row_idx // self.page_size
            self.current_page = max(0, min(self.total_pages - 1, page))
            target_row = float(self.current_page * self.page_size)
        else:
            h = max(360, self.winfo_height())
            vis_rows = max(2.0, (h - self.header_h) / self.effective_row_h(h))
            max_row = max(0.0, float(n) - vis_rows + 0.3)
            target_row = max(0.0, min(max_row, float(row_idx) - vis_rows * 0.65))

        self._cam_target_row = target_row
        if immediate:
            self._cam_row = target_row

    def scroll_by_rows(self, delta_rows: float) -> None:
        if self.engine is None or self.show_splash:
            return
        if self.page_size > 0:
            if delta_rows > 0:
                self.next_page()
            elif delta_rows < 0:
                self.prev_page()
            return
        h = max(360, self.winfo_height())
        vis_rows = max(2.0, (h - self.header_h) / self.effective_row_h(h))
        max_row = max(0.0, float(len(self.engine.teams)) - vis_rows + 0.3)
        self._manual_scroll = True
        self._cam_target_row = max(0.0, min(max_row, self._cam_target_row + delta_rows))

    def scroll_by(self, delta_px: float) -> None:
        rh = max(1.0, self.effective_row_h())
        self.scroll_by_rows(delta_px / rh)

    def _handle_left_click(self, _event: tk.Event) -> None:
        self.focus_set()
        if self.show_help_overlay:
            self.show_help_overlay = False
            self.render_frame()
            return
        if callable(self.on_left_click):
            self.on_left_click()

    def _handle_right_click(self, _event: tk.Event) -> None:
        self.focus_set()
        if self.show_help_overlay:
            self.show_help_overlay = False
            self.render_frame()
            return
        if callable(self.on_right_click):
            self.on_right_click()

    def _on_mouse_wheel(self, event: tk.Event) -> None:
        if self.award_mode:
            if event.delta < 0 and callable(self.on_left_click):
                self.on_left_click()
            elif event.delta > 0 and callable(self.on_right_click):
                self.on_right_click()
            return
        if self.page_size > 0:
            if event.delta < 0:
                self.next_page()
            elif event.delta > 0:
                self.prev_page()
        else:
            self.scroll_by_rows(-1.0 * (event.delta / 120.0) * 2.2)

    # ------------------------------------------------------------------
    # Full-Screen Award Winner Big-Screen Showcase
    # ------------------------------------------------------------------

    def start_award_showcase(self, reverse_order: bool = True, include_tier_intros: bool = True) -> int:
        if self.engine is None:
            return 0
        slides = build_award_slides(self.engine.teams, reverse_order=reverse_order, include_tier_intros=include_tier_intros)
        if not slides:
            return 0
        self.show_splash = False
        self._live_award_popup = None
        self.award_mode = True
        self._award_slides = slides
        self._award_idx = 0
        self._award_slide_ts = time.perf_counter()
        self._trigger_award_fx(slides[0])
        self.render_frame()
        return len(slides)

    def stop_award_showcase(self) -> None:
        self.award_mode = False
        self._live_award_popup = None
        self.render_frame()

    def show_live_award_popup(self, team: ResolverTeam) -> None:
        if team.medal not in ("GOLD", "SILVER", "BRONZE"):
            return
        slide = AwardSlide(
            kind="WINNER",
            medal=team.medal,
            is_champion=(team.medal == "GOLD" and team.official_rank == 1),
            team=team,
            winner_index=0,
            winner_total=0,
        )
        self._live_award_popup = slide
        self._award_slide_ts = time.perf_counter()
        self._trigger_award_fx(slide)
        self.render_frame()

    def dismiss_live_award_popup(self) -> bool:
        if self._live_award_popup is not None:
            self._live_award_popup = None
            self.render_frame()
            return True
        return False

    def award_next(self) -> bool:
        """Advance to next award slide. Returns False when already on the last slide."""
        if not self.award_mode or not self._award_slides:
            return False
        if self._award_idx + 1 >= len(self._award_slides):
            return False
        self._award_idx += 1
        self._award_slide_ts = time.perf_counter()
        self._trigger_award_fx(self._award_slides[self._award_idx])
        self.render_frame()
        return True

    def award_prev(self) -> bool:
        if not self.award_mode or not self._award_slides or self._award_idx <= 0:
            return False
        self._award_idx -= 1
        self._award_slide_ts = time.perf_counter()
        self.render_frame()
        return True

    def current_award_slide(self) -> AwardSlide | None:
        if self._live_award_popup is not None:
            return self._live_award_popup
        if self.award_mode and 0 <= self._award_idx < len(self._award_slides):
            return self._award_slides[self._award_idx]
        return None

    def _trigger_award_fx(self, slide: AwardSlide) -> None:
        if slide.kind == "WINNER":
            cnt = 70 if slide.is_champion else (52 if slide.medal == "GOLD" else (34 if slide.medal == "SILVER" else 24))
            self._spawn_confetti(count=cnt, ceremonial=True)
        elif slide.kind in ("TIER_INTRO", "TIER_SUMMARY", "ALL_SUMMARY"):
            cnt = 56 if slide.kind == "ALL_SUMMARY" or slide.medal == "GOLD" else 32
            self._spawn_confetti(count=cnt, ceremonial=True)

    def _spawn_confetti(self, count: int = 24, ceremonial: bool = False) -> None:
        w = max(720, self.winfo_width())
        h = max(420, self.winfo_height())
        palette = ["#FACC15", "#FDE047", "#38BDF8", "#10A810", "#F97316", "#EC4899", "#FFFFFF"]
        for _ in range(count):
            if ceremonial:
                from_left = random.random() < 0.5
                sx = random.uniform(20, w * 0.22) if from_left else random.uniform(w * 0.78, w - 20)
                vx = random.uniform(70.0, 260.0) if from_left else random.uniform(-260.0, -70.0)
                sy = random.uniform(h * 0.15, h * 0.55)
                vy = random.uniform(-280.0, -80.0)
            else:
                sx = random.uniform(w * 0.15, w * 0.85)
                sy = random.uniform(self.header_h, self.header_h + 50)
                vx = random.uniform(-150.0, 150.0)
                vy = random.uniform(-210.0, -35.0)
            self._particles.append(
                ConfettiParticle(
                    x=sx,
                    y=sy,
                    vx=vx,
                    vy=vy,
                    size=random.uniform(5.5, 10.5),
                    color=random.choice(palette),
                    life=0.0,
                    max_life=random.uniform(1.3, 2.5),
                )
            )

    def _schedule_loop(self) -> None:
        self._tick()
        self._loop_after_id = self.after(16, self._schedule_loop)

    def stop_loop(self) -> None:
        if self._loop_after_id is not None:
            try:
                self.after_cancel(self._loop_after_id)
            except Exception:
                pass
            self._loop_after_id = None

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_frame_ts))
        self._last_frame_ts = now

        needs_redraw = False
        if self.engine is not None:
            if self.show_splash or self.award_mode or self._live_award_popup is not None:
                if (self.award_mode or self._live_award_popup is not None) and (now - self._award_slide_ts) < 0.7:
                    needs_redraw = True
            else:
                elapsed = now - self._anim_start_ts
                if elapsed < self._anim_duration + 0.05:
                    prog = _ease_out_cubic(elapsed / max(0.01, self._anim_duration))
                    for uid, target in self._row_target_pos.items():
                        start = self._row_start_pos.get(uid, target)
                        self._row_pos[uid] = start + (target - start) * prog
                    needs_redraw = True
                else:
                    for uid, target in self._row_target_pos.items():
                        if abs(self._row_pos.get(uid, target) - target) > 0.005:
                            self._row_pos[uid] = target
                            needs_redraw = True

                cam_diff = self._cam_target_row - self._cam_row
                if abs(cam_diff) > 0.008:
                    self._cam_row += cam_diff * min(1.0, dt * 10.5)
                    needs_redraw = True
                elif cam_diff != 0.0:
                    self._cam_row = self._cam_target_row
                    needs_redraw = True

                if self.engine.focused_cell is not None:
                    needs_redraw = True
                if self._flash_cell is not None:
                    if now - self._flash_cell[3] < 0.80:
                        needs_redraw = True
                    else:
                        self._flash_cell = None
                        needs_redraw = True

                if self._toast is not None and now >= self._toast[2]:
                    self._toast = None
                    needs_redraw = True

                if self._particles:
                    alive: list[ConfettiParticle] = []
                    for p in self._particles:
                        p.life += dt
                        if p.life < p.max_life:
                            p.vy += 420.0 * dt
                            p.x += p.vx * dt
                            p.y += p.vy * dt
                            alive.append(p)
                    self._particles = alive
                    needs_redraw = True

        if self._particles and (self.award_mode or self._live_award_popup is not None):
            alive2: list[ConfettiParticle] = []
            for p in self._particles:
                p.life += dt
                if p.life < p.max_life:
                    p.vy += 380.0 * dt
                    p.x += p.vx * dt
                    p.y += p.vy * dt
                    alive2.append(p)
            self._particles = alive2
            needs_redraw = True

        if needs_redraw:
            self.render_frame()

    def render_frame(self) -> None:
        self.delete("all")
        w = max(620, self.winfo_width())
        h = max(340, self.winfo_height())

        if self.engine is None or not self.engine.teams:
            self._render_empty_stage(w, h)
            return

        if self.show_splash:
            self._render_icpc_splash(w, h)
            return

        active_slide = self.current_award_slide()
        if active_slide is not None:
            self._render_award_spotlight(w, h, active_slide)
            return

        eng = self.engine
        now = time.perf_counter()
        row_h = self.effective_row_h(h)
        scale_r = row_h / 68.0  # Proportional visual scaling for 6-per-page big projector rows!

        f_rank = int(max(17, min(28, round(17 * min(1.55, scale_r)))))
        f_stat = int(max(17, min(27, round(17 * min(1.55, scale_r)))))
        max_rk_str = str(max(10, len(eng.teams)))
        max_pen_str = str(max([999] + [t.penalty_min for t in eng.teams]))
        max_sol_str = str(max([10] + [t.solved for t in eng.teams]))

        pad_x = 20
        rank_w = max(72, self._measure_px(max_rk_str, (FONT_UI, f_rank, "bold")) + 26)
        solved_w = max(66, self._measure_px(max_sol_str, (FONT_UI, f_stat, "bold")) + 20, self._measure_px("Solved", (FONT_UI, 10)) + 16)
        time_w = max(84, self._measure_px(max_pen_str, (FONT_UI, f_stat, "bold")) + 20, self._measure_px("Time", (FONT_UI, 10)) + 16)

        logo_px = int(max(40, min(78, row_h * 0.62)))
        has_any_logo = any(self._resolve_logo_path(t.school, t.user_name) is not None for t in eng.teams)
        logo_slot = (logo_px + 16) if has_any_logo else 0

        x_rank = pad_x
        x_logo = x_rank + rank_w
        x_name = x_logo + logo_slot
        x_time_right = w - pad_x
        x_solved_right = x_time_right - time_w - 14
        pills_right = x_solved_right - solved_w - 18
        name_area_w = max(220, pills_right - x_name)

        # ------------------------------------------------------------------
        # 1. Seamless Alternating Charcoal / Pure Black Team Rows
        # ------------------------------------------------------------------
        viewport_top = self.header_h
        viewport_bottom = h
        active_uid = eng.active_team().uid if eng.active_team() else None
        top_layer_uid = self._rising_uid or active_uid

        normal_rows: list[tuple[int, ResolverTeam]] = []
        elevated_rows: list[tuple[int, ResolverTeam]] = []
        for idx, team in enumerate(eng.teams):
            if team.uid == top_layer_uid:
                elevated_rows.append((idx, team))
            else:
                normal_rows.append((idx, team))

        for idx, team in normal_rows + elevated_rows:
            rpos = self._row_pos.get(team.uid, float(idx))
            ry = viewport_top + (rpos - self._cam_row) * row_h
            if ry + row_h < self.header_h - 4 or ry > viewport_bottom + 12:
                continue
            self._draw_icpc_row(
                idx=idx,
                team=team,
                y=ry,
                row_h=row_h,
                scale_r=scale_r,
                w=w,
                pad_x=pad_x,
                x_rank=x_rank,
                x_logo=x_logo,
                logo_slot=logo_slot,
                logo_px=logo_px,
                x_name=x_name,
                name_area_w=name_area_w,
                x_solved_right=x_solved_right,
                x_time_right=x_time_right,
                is_active=(team.uid == active_uid),
                is_rising=(team.uid == self._rising_uid),
                now=now,
            )

        # ------------------------------------------------------------------
        # 2. Sticky Minimal ICPC Tools Resolver Header (pure black + divider, ZERO clutter!)
        # ------------------------------------------------------------------
        self.create_rectangle(0, 0, w, self.header_h, fill=ICPC_COLORS["bg_black"], outline="")

        title_font = (FONT_UI, 11, "bold")
        title_str = self._fit_text_px(self.display_contest_title(), title_font, max(160, w - pad_x * 2))
        self.create_text(
            pad_x,
            15,
            anchor="w",
            text=title_str,
            fill="#E5E7EB",
            font=title_font,
        )

        ch_y = self.TOP_INFO_H + 12
        self.create_text(x_rank + 8, ch_y, anchor="w", text="Rank", fill=ICPC_COLORS["header_text"], font=(FONT_UI, 10))
        self.create_text(x_name, ch_y, anchor="w", text="Name", fill=ICPC_COLORS["header_text"], font=(FONT_UI, 10))
        self.create_text(x_solved_right, ch_y, anchor="e", text="Solved", fill=ICPC_COLORS["header_text"], font=(FONT_UI, 10))
        self.create_text(x_time_right, ch_y, anchor="e", text="Time", fill=ICPC_COLORS["header_text"], font=(FONT_UI, 10))
        self.create_line(pad_x, self.header_h - 1, w - pad_x, self.header_h - 1, fill=ICPC_COLORS["divider"], width=1)

        # ------------------------------------------------------------------
        # 3. Confetti only (zero floating text toast clutter on rolling stage!)
        # ------------------------------------------------------------------
        for p in self._particles:
            self.create_rectangle(p.x, p.y, p.x + p.size, p.y + p.size * 0.65, fill=p.color, outline="")

        if self.show_help_overlay:
            self._render_help_overlay(w, h)

    def _draw_icpc_row(
        self,
        *,
        idx: int,
        team: ResolverTeam,
        y: float,
        row_h: float,
        scale_r: float,
        w: int,
        pad_x: int,
        x_rank: int,
        x_logo: int,
        logo_slot: int,
        logo_px: int,
        x_name: int,
        name_area_w: int,
        x_solved_right: int,
        x_time_right: int,
        is_active: bool,
        is_rising: bool,
        now: float,
    ) -> None:
        eng = self.engine
        assert eng is not None

        y1 = y
        y2 = y + row_h
        is_odd_row = (idx % 2 == 0)

        if is_rising:
            bg = ICPC_COLORS["row_rising"]
        elif is_active:
            bg = ICPC_COLORS["row_active"]
        else:
            bg = ICPC_COLORS["row_odd"] if is_odd_row else ICPC_COLORS["row_even"]

        self.create_rectangle(pad_x - 4, y1, w - pad_x + 4, y2, fill=bg, outline="")

        if is_rising:
            self.create_rectangle(pad_x - 4, y1, w - pad_x + 4, y2, fill="", outline="#FACC15", width=2)
        elif is_active:
            self.create_line(pad_x - 4, y1 + 1, w - pad_x + 4, y1 + 1, fill="#38BDF8", width=2)
            self.create_line(pad_x - 4, y2 - 1, w - pad_x + 4, y2 - 1, fill="#38BDF8", width=2)
            self.create_rectangle(pad_x - 4, y1, pad_x + 2, y2, fill="#FACC15", outline="")

        # Scaled crisp typography proportional to row height (bigger & bolder for 6-per-page!)
        f_rank = int(max(17, min(28, round(17 * min(1.55, scale_r)))))
        f_name = int(max(15, min(24, round(15 * min(1.50, scale_r)))))
        f_stat = int(max(17, min(27, round(17 * min(1.55, scale_r)))))
        f_medal = int(max(8, min(11, round(8 * min(1.35, scale_r)))))

        upper_y = y1 + row_h * 0.34
        rank_fg = ICPC_COLORS["text_white"]
        if self.show_medals and team.medal == "GOLD":
            rank_fg = ICPC_COLORS["gold"]
        elif self.show_medals and team.medal == "SILVER":
            rank_fg = ICPC_COLORS["silver"]
        elif self.show_medals and team.medal == "BRONZE":
            rank_fg = ICPC_COLORS["bronze"]
        elif team.is_star:
            rank_fg = ICPC_COLORS["star"]

        self.create_text(
            x_rank + 10,
            upper_y,
            anchor="w",
            text=team.display_rank,
            fill=rank_fg,
            font=(FONT_UI, f_rank, "bold"),
        )

        if team.is_star:
            self.create_text(x_rank + 10, y1 + row_h * 0.72, anchor="w", text="STAR", fill=ICPC_COLORS["star"], font=(FONT_MONO, f_medal, "bold"))
        elif self.show_medals and team.medal:
            medal_map = {"GOLD": ("GOLD", ICPC_COLORS["gold"]), "SILVER": ("SILVER", ICPC_COLORS["silver"]), "BRONZE": ("BRONZE", ICPC_COLORS["bronze"])}
            m_txt, m_col = medal_map[team.medal]
            self.create_text(x_rank + 10, y1 + row_h * 0.72, anchor="w", text=m_txt, fill=m_col, font=(FONT_MONO, f_medal, "bold"))

        # Crisp Circular School Emblem (auto-loaded from logos/organizations/<school>/logo.png)
        if logo_slot > 0:
            logo_img = self._get_school_logo(team.school, team.user_name, target_px=logo_px)
            if logo_img is not None:
                self.create_image(x_logo + logo_slot / 2 - 4, y1 + row_h * 0.50, image=logo_img)

        # Upper Tier: Team Name (+ optional muted school inline), exact DPI-measured fit!
        prefix = "▶ " if is_active else ""
        name_font = (FONT_UI, f_name, "bold")
        sch_font = (FONT_UI, max(10, int(f_name * 0.60)))
        school_raw = f"[{tk_safe_text(team.school)}]" if (self.show_school_inline and team.school) else ""

        if school_raw:
            sch_w = self._measure_px(school_raw, sch_font)
            name_budget = max(100, name_area_w - min(sch_w + 14, int(name_area_w * 0.38)))
        else:
            name_budget = name_area_w

        name_fit = self._fit_text_px(prefix + tk_safe_text(team.user_name), name_font, name_budget)
        name_item = self.create_text(
            x_name,
            upper_y,
            anchor="w",
            text=name_fit,
            fill="#FEF08A" if (is_active or is_rising) else ICPC_COLORS["text_white"],
            font=name_font,
        )
        if school_raw:
            bbox = self.bbox(name_item)
            sx = (bbox[2] + 10) if bbox else (x_name + self._measure_px(name_fit, name_font) + 10)
            rem_px = (x_name + name_area_w) - sx
            if rem_px >= 48:
                sch_fit = self._fit_text_px(school_raw, sch_font, rem_px)
                self.create_text(
                    sx,
                    upper_y + 2,
                    anchor="w",
                    text=sch_fit,
                    fill=ICPC_COLORS["text_sub"],
                    font=sch_font,
                )

        # Far Right Upper Tier: Solved & Time
        self.create_text(
            x_solved_right,
            upper_y,
            anchor="e",
            text=str(team.solved),
            fill="#FEF08A" if (is_active or is_rising) else ICPC_COLORS["text_white"],
            font=(FONT_UI, f_stat, "bold"),
        )
        self.create_text(
            x_time_right,
            upper_y,
            anchor="e",
            text=str(team.penalty_min),
            fill="#FEF08A" if (is_active or is_rising) else ICPC_COLORS["text_white"],
            font=(FONT_UI, f_stat, "bold"),
        )

        # ------------------------------------------------------------------
        # Lower Tier: Horizontal Rounded-Rectangle Problem Pills!
        # ------------------------------------------------------------------
        prob_cnt = max(1, len(eng.problems))
        pill_gap = 4 if prob_cnt > 10 else (6 if row_h >= 90 else 4)
        pill_w = max(24.0, (name_area_w - pill_gap * (prob_cnt - 1)) / prob_cnt)
        pill_h = max(21.0, min(36.0, row_h * 0.31))
        pill_y2 = y2 - max(7.0, row_h * 0.11)
        pill_y1 = pill_y2 - pill_h
        pill_ymid = (pill_y1 + pill_y2) / 2.0

        base_pill_font = int(max(10, min(14, round(pill_h * 0.44))))
        if pill_w < 54:
            base_pill_font = min(base_pill_font, 9)

        for p_i, cell in enumerate(team.cells):
            px1 = x_name + p_i * (pill_w + pill_gap)
            px2 = px1 + pill_w
            px_mid = (px1 + px2) / 2.0

            is_focused_cell = eng.focused_cell == (team.uid, p_i)
            st = cell.display_status
            pill_txt = cell.icpc_pill_text(eng.begin_time_ms)

            if is_focused_cell:
                pulse = 0.5 + 0.5 * math.sin(now * 12.0)
                pbg = _lerp_hex(ICPC_COLORS["pill_focus_a"], ICPC_COLORS["pill_focus_b"], pulse)
                pbd = "#FFFFFF"
                pbd_w = 2.2
                pfg = "#000000"
            elif st == "FIRST_BLOOD":
                pbg = ICPC_COLORS["pill_fb_bg"]
                pbd = ICPC_COLORS["pill_fb_bd"]
                pbd_w = 2.0
                pfg = ICPC_COLORS["text_white"]
            elif st == "AC":
                pbg = ICPC_COLORS["pill_ac_bg"]
                pbd = ICPC_COLORS["pill_ac_bd"]
                pbd_w = 1.0
                pfg = ICPC_COLORS["text_white"]
            elif st == "PENDING":
                pbg = ICPC_COLORS["pill_pend_bg"]
                pbd = ICPC_COLORS["pill_pend_bd"]
                pbd_w = 1.0
                pfg = ICPC_COLORS["text_white"]
            elif st == "WA":
                pbg = ICPC_COLORS["pill_wa_bg"]
                pbd = ICPC_COLORS["pill_wa_bd"]
                pbd_w = 1.0
                pfg = ICPC_COLORS["text_white"]
            else:
                pbg = ICPC_COLORS["pill_untried_odd"] if is_odd_row else ICPC_COLORS["pill_untried_even"]
                pbd = pbg
                pbd_w = 1.0
                pfg = ICPC_COLORS["pill_untried_fg"]

            if self._flash_cell is not None:
                f_uid, f_pos, f_kind, f_ts = self._flash_cell
                if f_uid == team.uid and f_pos == p_i:
                    age = (now - f_ts) / 0.80
                    if 0.0 <= age < 1.0:
                        flash_col = "#4ADE80" if f_kind == "REVEAL_AC" else "#F87171"
                        pbg = _lerp_hex(flash_col, pbg, age)
                        pbd = "#FFFFFF" if age < 0.35 else pbd
                        pbd_w = 2.2

            _draw_rounded_rect(self, px1, pill_y1, px2, pill_y2, r=5.0, fill=pbg, outline=pbd, width=pbd_w)
            p_safe = tk_safe_text(pill_txt)
            wt = "bold" if st != "UNTRIED" else "normal"
            pf_sz = base_pill_font
            while pf_sz > 8 and self._measure_px(p_safe, (FONT_UI, pf_sz, wt)) > (pill_w - 8):
                pf_sz -= 1
            self.create_text(
                px_mid,
                pill_ymid,
                text=p_safe,
                fill=pfg,
                font=(FONT_UI, pf_sz, wt),
            )

    def _draw_tapered_rule(
        self,
        cx: float,
        y: float,
        half_w: float,
        color: str,
        sub_color: str = "#334155",
        diamond: bool = True,
    ) -> None:
        self.create_line(cx - half_w, y, cx - half_w * 0.42, y, fill=sub_color, width=1)
        self.create_line(cx - half_w * 0.42, y, cx + half_w * 0.42, y, fill=color, width=1.6)
        self.create_line(cx + half_w * 0.42, y, cx + half_w, y, fill=sub_color, width=1)
        if diamond:
            r = 4.5
            self.create_polygon(
                cx, y - r, cx + r, y, cx, y + r, cx - r, y,
                fill=color,
                outline="",
            )

    def _draw_ceremony_brand_bar(self, w: int, h: int, m_y: int, dot_col: str = "#64748B") -> None:
        """Render custom contest brand logos from logos/brand/*.png centered in the bottom sanctuary."""
        bar_h = max(52, int(h * 0.078))
        bar_cy = h - m_y - bar_h / 2.0 + 1
        logo_px = int(max(26, min(40, bar_h * 0.62)))
        keys = self._art.brand_keys
        imgs = [self._art.get_brand_logo(k, logo_px) for k in keys]
        imgs = [im for im in imgs if im is not None]
        if not imgs:
            return
        gap = max(36, int(logo_px * 1.25))
        total_w = len(imgs) * logo_px + (len(imgs) - 1) * gap
        sx = (w - total_w) / 2.0 + logo_px / 2.0
        for i, im in enumerate(imgs):
            lx = sx + i * (logo_px + gap)
            self.create_image(lx, bar_cy, image=im)
            if i + 1 < len(imgs):
                mx = lx + (logo_px + gap) / 2.0
                self.create_oval(mx - 1.5, bar_cy - 1.5, mx + 1.5, bar_cy + 1.5, fill=dot_col, outline="")

    def _ceremony_team_info(self, team: ResolverTeam) -> tuple[str, str]:
        """Return (clean_team_name, members_display_line) enriched from optional data/roster.json."""
        rec = self._roster.lookup(team.user_name)
        clean_nm = clean_ceremony_team_name(tk_safe_text(team.user_name))
        if rec and rec.get("members"):
            members_str = "  ·  ".join(tk_safe_text(m) for m in rec["members"])
            return clean_nm, members_str
        return clean_nm, ""

    def _draw_shadow_text(
        self,
        x: float,
        y: float,
        text: str,
        fill: str,
        font: tuple[Any, ...],
        shadow: str = "#020612",
        offset: int = 2,
        **kwargs: Any,
    ) -> int:
        self.create_text(x + offset, y + offset, text=text, fill=shadow, font=font, **kwargs)
        return self.create_text(x, y, text=text, fill=fill, font=font, **kwargs)

    def _render_icpc_splash(self, w: int, h: int) -> None:
        assert self.engine is not None
        eng = self.engine
        cx, cy = w / 2.0, h / 2.0
        m_x = max(24, int(w * 0.032))
        m_y = max(20, int(h * 0.036))

        bg = self._art.get_backdrop(w, h, "SPLASH")
        if bg is not None:
            self.create_image(0, 0, anchor="nw", image=bg)
        else:
            self.create_rectangle(0, 0, w, h, fill="#040B17", outline="")

        pal = THEME_PALETTES["SPLASH"]

        # Upper-center custom brand emblems (auto-discovered from logos/brand/*.png)
        lg_sz = int(max(52, min(82, h * 0.11)))
        lgs = [self._art.get_brand_logo(k, lg_sz) for k in self._art.brand_keys]
        lgs = [im for im in lgs if im is not None]
        y_logo = max(m_y + lg_sz * 0.85, cy - h * 0.22)
        if lgs:
            gap = max(28, int(lg_sz * 0.56))
            tot_w = len(lgs) * lg_sz + (len(lgs) - 1) * gap
            sx = cx - tot_w / 2.0 + lg_sz / 2.0
            for i, im in enumerate(lgs):
                self.create_image(sx + i * (lg_sz + gap), y_logo, image=im)

        # Main Official Contest Title
        title = self.display_contest_title()
        avail_w = w - m_x * 2 - 90
        t_pt = int(max(19, min(32, h * 0.042)))
        while t_pt > 15 and self._measure_px(title, (FONT_UI, t_pt, "bold")) > avail_w:
            t_pt -= 1
        y_title = cy - h * 0.02
        t_item = self._draw_shadow_text(
            cx,
            y_title,
            text=title,
            fill="#FFFFFF",
            font=(FONT_UI, t_pt, "bold"),
            width=avail_w,
            justify="center",
        )
        tb = self.bbox(t_item)
        y_next = (tb[3] + 18) if tb else (y_title + t_pt * 1.7)

        # Optional ceremonial subtitle from data/roster.json
        sub_txt = (self._roster.contest_subtitle or DEFAULT_CONTEST_SUBTITLE).strip()
        if sub_txt and sub_txt != title:
            self.create_text(cx, y_next, anchor="n", text=tk_safe_text(sub_txt), fill="#CBD5E1", font=(FONT_UI, int(max(12, min(17, h * 0.022)))))
            y_next += int(max(30, h * 0.052))

        self._draw_tapered_rule(cx, y_next, min(260, avail_w * 0.36), pal["primary"], sub_color="#233952", diamond=True)
        y_next += 26

        # Pure classic ICPC submission count or venue date (ZERO operator hints!)
        if eng.total_pending_submissions > 0:
            sub_line = f"{eng.total_pending_submissions}  Pending Submissions"
            self.create_text(cx, y_next, anchor="n", text=sub_line, fill="#93C5FD", font=(FONT_MONO, int(max(12, min(16, h * 0.021))), "bold"))

        # Clean bottom sanctuary date & venue (optional via data/roster.json)
        if self._roster.date_venue:
            bar_h = max(52, int(h * 0.078))
            self.create_text(
                cx,
                h - m_y - bar_h / 2.0,
                text=tk_safe_text(self._roster.date_venue),
                fill="#94A3B8",
                font=(FONT_UI, int(max(10, min(13, h * 0.017)))),
            )

    def _render_empty_stage(self, w: int, h: int) -> None:
        cx, cy = w / 2.0, h / 2.0
        _draw_rounded_rect(self, cx - 285, cy - 125, cx + 285, cy + 125, r=12, fill="#141414", outline="#333333", width=1.5)
        self.create_text(cx, cy - 68, text="牛客竞赛 · XCPC 风格滚榜舞台", fill="#FFFFFF", font=(FONT_UI, 17, "bold"))
        self.create_text(
            cx,
            cy - 14,
            text="在左侧输入牛客比赛 ID（如 145170）点击「拉取牛客并生成封榜」\n"
            "也可点击「加载 XCPC 演示赛」体验，或在 logos/ 目录放入学校校徽自动展示",
            fill="#9CA3AF",
            font=(FONT_UI, 11),
            justify="center",
        )
        self.create_text(
            cx,
            cy + 58,
            text="左键 / Space 下一步  |  右键 / b 撤销  |  W 颁奖大屏  |  D 隐藏底栏  |  F11 纯净全屏",
            fill="#60A5FA",
            font=(FONT_MONO, 10),
        )

    def _render_award_spotlight(self, w: int, h: int, slide: AwardSlide) -> None:
        """Render a luxury broadcast-grade LED ceremony stage for winners, tier summaries & honor roll."""
        assert self.engine is not None
        eng = self.engine
        now = time.perf_counter()
        cx, cy = w / 2.0, h / 2.0

        # Smooth entrance ease-out
        ent_p = _ease_out_cubic(min(1.0, max(0.0, (now - self._award_slide_ts) / 0.40)))
        dy = (1.0 - ent_p) * 28.0

        # Select ceremonial theme palette
        if slide.medal == "ALL":
            theme = "ALL"
        elif slide.is_champion:
            theme = "CHAMPION"
        elif slide.medal in ("GOLD", "SILVER", "BRONZE"):
            theme = slide.medal
        else:
            theme = "GOLD"

        pal = THEME_PALETTES[theme]
        primary = str(pal["primary"])
        accent = str(pal["accent"])
        accent_deep = str(pal["accent_deep"])
        tier_cn = str(pal["tier_cn"])
        tier_en = str(pal["tier_en"])

        # 1. Pre-rendered high-DPI Pillow luxury stage backdrop (spotlight + coastal waves + golden double frame)
        bg_img = self._art.get_backdrop(w, h, theme)
        if bg_img is not None:
            self.create_image(0, 0, anchor="nw", image=bg_img)
        else:
            self.create_rectangle(0, 0, w, h, fill="#040914", outline="")

        m_x = max(24, int(w * 0.032))
        m_y = max(20, int(h * 0.036))
        bar_h = max(52, int(h * 0.078))
        content_top = m_y + max(46, int(h * 0.068))
        content_bot = h - m_y - bar_h - 10

        # 2. Refined Top Ceremonial Title Header
        title_str = self.display_contest_title()
        hdr_font = (FONT_UI, int(max(11, min(14, h * 0.018))), "bold")
        hdr_fit = self._fit_text_px(title_str, hdr_font, w - m_x * 2 - 64)
        self.create_text(cx, m_y + max(24, int(h * 0.034)), text=hdr_fit, fill="#CBD5E1", font=hdr_font)

        # 3. Main Stage Content by Ceremony Slide Kind
        if slide.kind == "TIER_INTRO":
            mid_y = (content_top + content_bot) / 2.0 + dy
            med_sz = int(max(78, min(124, h * 0.165)))
            med_img = self._art.get_medal_emblem(theme, med_sz)
            if med_img is not None:
                self.create_image(cx, mid_y - med_sz * 0.98, image=med_img)

            self._draw_tapered_rule(cx, mid_y - 32, min(240, w * 0.22), accent, sub_color=accent_deep, diamond=True)

            big_pt = int(max(32, min(52, h * 0.068)))
            big_item = self._draw_shadow_text(
                cx,
                mid_y - 12,
                text=tier_cn,
                fill=primary,
                font=(FONT_UI, big_pt, "bold"),
                anchor="n",
            )
            bb = self.bbox(big_item)
            en_y = (bb[3] + 12) if bb else (mid_y + big_pt * 1.4)
            en_item = self.create_text(
                cx,
                en_y,
                anchor="n",
                text=tier_en,
                fill="#CBD5E1",
                font=(FONT_MONO, int(max(11, min(15, h * 0.020))), "bold"),
            )
            eb = self.bbox(en_item)
            rule2_y = (eb[3] + 18) if eb else (en_y + 32)
            self._draw_tapered_rule(cx, rule2_y, min(240, w * 0.22), accent, sub_color=accent_deep, diamond=False)
            self.create_text(
                cx,
                rule2_y + 28,
                text=f"共  {slide.tier_count}  支 获 奖 队 伍",
                fill="#E2E8F0",
                font=(FONT_UI, int(max(13, min(17, h * 0.022)))),
            )

        elif slide.kind == "TIER_SUMMARY":
            # Full-screen Group Photo Backdrop for First / Second / Third Prize Winners!
            t_list = slide.tier_teams or []
            inner_x1 = m_x + max(34, int(w * 0.042))
            inner_x2 = w - m_x - max(34, int(w * 0.042))
            inner_w = inner_x2 - inner_x1

            head_y = content_top + 10 + dy * 0.45
            med_sm = self._art.get_medal_emblem(theme, int(max(42, min(56, h * 0.072))))
            ban_font = (FONT_UI, int(max(20, min(28, h * 0.036))), "bold")
            ban_txt = f"{tier_cn}  ·  获 奖 名 单"
            ban_w = self._measure_px(ban_txt, ban_font)
            ban_item = self._draw_shadow_text(
                cx + (20 if med_sm is not None else 0),
                head_y,
                text=ban_txt,
                fill=primary,
                font=ban_font,
                anchor="n",
            )
            bb = self.bbox(ban_item)
            ban_mid_y = ((bb[1] + bb[3]) / 2.0) if bb else (head_y + 20)
            if med_sm is not None:
                self.create_image(cx - ban_w / 2.0 - 26, ban_mid_y, image=med_sm)
            sub_y = (bb[3] + 8) if bb else (head_y + 44)
            sub_item = self.create_text(
                cx,
                sub_y,
                anchor="n",
                text=f"{tier_en}   ({len(t_list)} TEAMS)",
                fill="#94A3B8",
                font=(FONT_MONO, int(max(9, min(11, h * 0.015))), "bold"),
            )
            sb = self.bbox(sub_item)
            rule_y = (sb[3] + 12) if sb else (sub_y + 24)
            self._draw_tapered_rule(cx, rule_y, inner_w * 0.44, accent, sub_color=accent_deep, diamond=True)

            grid_top = rule_y + 18 + dy * 0.35
            grid_h = max(160, content_bot - grid_top - 6)

            cols = 1 if len(t_list) <= 4 else 2
            rows_n = max(1, math.ceil(len(t_list) / cols))
            gap_x = 20
            gap_y = 18 if rows_n <= 3 else 10
            card_w = min(inner_w, 1080.0) if cols == 1 else (inner_w - gap_x) / 2.0
            card_x_base = (cx - card_w / 2.0) if cols == 1 else inner_x1
            max_ch = 240.0 if rows_n == 1 else (200.0 if rows_n == 2 else (175.0 if rows_n == 3 else 96.0))
            card_h = min(max_ch, max(54.0, (grid_h - gap_y * (rows_n - 1)) / rows_n))
            total_grid_h = card_h * rows_n + gap_y * (rows_n - 1)
            start_y = grid_top + max(0.0, (grid_h - total_grid_h) * 0.45)

            crest_px = int(max(36, min(72, card_h * 0.54)))
            f_rk = int(max(16, min(30, card_h * 0.23)))
            f_nm = int(max(15, min(28, card_h * 0.22)))
            f_mem = int(max(11, min(17, card_h * 0.14)))
            f_st = int(max(13, min(22, card_h * 0.17)))
            rk_font = (FONT_MONO, f_rk, "bold")
            nm_font = (FONT_UI, f_nm, "bold")
            mem_font = (FONT_UI, f_mem)
            st_font = (FONT_MONO, f_st, "bold")
            st_sub_font = (FONT_MONO, max(9, f_st - 4))
            rk_col_w = max(58, self._measure_px("00", rk_font) + 22)

            card_bg_hex = {"CHAMPION": "#17140C", "GOLD": "#16130C", "SILVER": "#0E1929", "BRONZE": "#18110E"}.get(theme, "#0E1828")

            for i_t, t in enumerate(t_list):
                c_i = 0 if cols == 1 else (0 if i_t < rows_n else 1)
                r_i = i_t if cols == 1 else (i_t if i_t < rows_n else (i_t - rows_n))

                cx1 = card_x_base + c_i * (card_w + gap_x)
                cy1 = start_y + r_i * (card_h + gap_y)
                cx2 = cx1 + card_w
                cy2 = cy1 + card_h
                cmid = (cy1 + cy2) / 2.0

                is_top1 = (slide.medal == "GOLD" and t.official_rank == 1)
                _draw_rounded_rect(
                    self,
                    cx1,
                    cy1,
                    cx2,
                    cy2,
                    r=12,
                    fill="#1D1709" if is_top1 else card_bg_hex,
                    outline=primary if is_top1 else accent,
                    width=2.0 if is_top1 else 1.2,
                )
                # Sleek vertical metallic accent bar
                _draw_rounded_rect(self, cx1 + 2, cy1 + 10, cx1 + 8, cy2 - 10, r=3, fill=primary, outline="")

                # Rank badge ("01", "02"...)
                rk_str = f"{t.official_rank:02d}" if t.official_rank is not None else t.display_rank
                self.create_text(cx1 + 22, cmid, anchor="w", text=rk_str, fill=primary, font=rk_font)

                # Crisp School Crest
                t_logo = self._get_school_logo(t.school, t.user_name, target_px=crest_px)
                name_x = cx1 + 22 + rk_col_w
                if t_logo is not None:
                    logo_cx = name_x + crest_px / 2.0
                    self.create_image(logo_cx, cmid, image=t_logo)
                    name_x = logo_cx + crest_px / 2.0 + 18

                # Right side stats (Solved + Penalty stacked cleanly)
                sol_txt = f"{t.solved} 题"
                pen_txt = f"{t.penalty_min} min"
                stat_w = max(self._measure_px(sol_txt, st_font), self._measure_px(pen_txt, st_sub_font)) + 16
                self.create_text(cx2 - 22, cmid - card_h * 0.14, anchor="e", text=sol_txt, fill=primary, font=st_font)
                self.create_text(cx2 - 22, cmid + card_h * 0.18, anchor="e", text=pen_txt, fill="#94A3B8", font=st_sub_font)

                # Center two-line team name + official members!
                clean_nm, mem_str = self._ceremony_team_info(t)
                sub_line = mem_str or tk_safe_text(t.school or "")
                nm_avail = max(80, (cx2 - 34 - stat_w) - name_x)
                disp_nm = f"{clean_nm}  ·  全场冠军" if is_top1 else clean_nm
                nm_fit = self._fit_text_px(disp_nm, nm_font, nm_avail)
                sub_fit = self._fit_text_px(sub_line, mem_font, nm_avail)

                if card_h >= 66 and sub_fit:
                    self.create_text(name_x, cmid - card_h * 0.16, anchor="w", text=nm_fit, fill="#FFFFFF", font=nm_font)
                    self.create_text(name_x, cmid + card_h * 0.20, anchor="w", text=sub_fit, fill=primary if mem_str else "#94A3B8", font=mem_font)
                else:
                    self.create_text(name_x, cmid, anchor="w", text=nm_fit, fill="#FFFFFF", font=nm_font)

        elif slide.kind == "ALL_SUMMARY":
            # Grand Finale 3-Column First / Second / Third Prize Full Honor Roll!
            all_map = slide.all_tiers or {}
            inner_x1 = m_x + max(28, int(w * 0.032))
            inner_x2 = w - m_x - max(28, int(w * 0.032))
            inner_w = inner_x2 - inner_x1

            head_y = content_top + 8 + dy * 0.45
            ban_item = self._draw_shadow_text(
                cx,
                head_y,
                text="获  奖  荣  誉  总  榜",
                fill="#F5D06A",
                font=(FONT_UI, int(max(20, min(28, h * 0.036))), "bold"),
                anchor="n",
            )
            bb = self.bbox(ban_item)
            sub_y = (bb[3] + 8) if bb else (head_y + 42)
            sub_item = self.create_text(
                cx,
                sub_y,
                anchor="n",
                text="HONOR ROLL  ·  FIRST · SECOND · THIRD PRIZE",
                fill="#94A3B8",
                font=(FONT_MONO, int(max(9, min(11, h * 0.014))), "bold"),
            )
            sb = self.bbox(sub_item)
            rule_y = (sb[3] + 12) if sb else (sub_y + 24)
            self._draw_tapered_rule(cx, rule_y, inner_w * 0.44, "#D4A036", sub_color="#1E3A5F", diamond=True)

            col_specs = [
                ("GOLD", "一等奖 · 金奖", "FIRST PRIZE", "#FACC48", "#8C681F", "#15120A", "#1E190C"),
                ("SILVER", "二等奖 · 银奖", "SECOND PRIZE", "#E2ECF8", "#4B6988", "#0C1625", "#122136"),
                ("BRONZE", "三等奖 · 铜奖", "THIRD PRIZE", "#F0AD74", "#824923", "#160F0C", "#211611"),
            ]
            col_gap = 18
            col_w = (inner_w - col_gap * 2) / 3.0
            col_top = rule_y + 14 + dy * 0.30
            col_bot = content_bot - 4

            for ci, (tkey, ttitle, ten, tcol, tbd, tbg, tpill) in enumerate(col_specs):
                x1 = inner_x1 + ci * (col_w + col_gap)
                x2 = x1 + col_w
                col_cx = (x1 + x2) / 2.0
                _draw_rounded_rect(self, x1, col_top, x2, col_bot, r=12, fill=tbg, outline=tbd, width=1.4)
                # Top accent glow line on each column
                self.create_line(x1 + 18, col_top + 1, x2 - 18, col_top + 1, fill=tcol, width=2.5)
                # Column header pill
                _draw_rounded_rect(self, x1 + 12, col_top + 12, x2 - 12, col_top + 56, r=8, fill=tpill, outline=tbd, width=1)
                tlist = all_map.get(tkey) or []
                self.create_text(col_cx, col_top + 27, text=ttitle, fill=tcol, font=(FONT_UI, 13, "bold"))
                self.create_text(col_cx, col_top + 46, text=f"{ten}  ·  {len(tlist)}", fill="#94A3B8", font=(FONT_MONO, 8, "bold"))

                inner_top = col_top + 68
                inner_bot = col_bot - 14
                list_h = max(80.0, inner_bot - inner_top)
                if not tlist:
                    self.create_text(col_cx, inner_top + list_h * 0.45, text="—", fill="#475569", font=(FONT_UI, 16))
                    continue

                # Prestigious Champion Centerpiece Card when a tier has exactly 1 team (fills inner_top..inner_bot!)
                if len(tlist) == 1 and list_h >= 200:
                    team = tlist[0]
                    clean_nm, mem_str = self._ceremony_team_info(team)
                    sub_school = tk_safe_text(team.school or "")
                    _draw_rounded_rect(self, x1 + 14, inner_top, x2 - 14, inner_bot, r=10, fill=tpill, outline=tbd, width=1.2)
                    cy_m = (inner_top + inner_bot) / 2.0
                    med_i = self._art.get_medal_emblem("CHAMPION" if tkey == "GOLD" else tkey, int(max(58, min(92, list_h * 0.22))))
                    y_c = inner_top + list_h * 0.20
                    if med_i is not None:
                        self.create_image(col_cx, y_c, image=med_i)
                        y_c += max(44, list_h * 0.16)
                    if tkey == "GOLD" and team.official_rank == 1:
                        self.create_text(col_cx, y_c, text="★  全 场 冠 军  ★", fill=tcol, font=(FONT_UI, int(max(11, min(14, list_h * 0.032))), "bold"))
                        y_c += max(26, list_h * 0.07)
                    else:
                        y_c += 10

                    # Exact DPI-safe name sizing + graceful 2-line wrap with generous inner padding so long names NEVER touch borders!
                    card_avail = max(120, int((x2 - x1) - 68))
                    nm_pt = int(max(14, min(20, list_h * 0.044)))
                    while nm_pt > 11 and self._measure_px(clean_nm, (FONT_UI, nm_pt, "bold")) > card_avail:
                        nm_pt -= 1
                    nm_item = self._draw_shadow_text(
                        col_cx,
                        y_c,
                        text=clean_nm,
                        fill="#FFFFFF",
                        font=(FONT_UI, nm_pt, "bold"),
                        anchor="n",
                        width=card_avail,
                        justify="center",
                    )
                    nbb = self.bbox(nm_item)
                    y_after = (nbb[3] + max(14, list_h * 0.04)) if nbb else (y_c + nm_pt * 2.2)

                    sub_line = mem_str or sub_school
                    sub_pt = int(max(11, min(14, list_h * 0.032)))
                    sub_fit = self._fit_text_px(sub_line, (FONT_UI, sub_pt, "bold"), card_avail)
                    s_item = self.create_text(col_cx, y_after, anchor="n", text=sub_fit, fill=tcol if mem_str else "#CBD5E1", font=(FONT_UI, sub_pt, "bold"))
                    sbb = self.bbox(s_item)
                    y_stat = max((sbb[3] + max(18, list_h * 0.06)) if sbb else (y_after + 32), inner_bot - max(42, list_h * 0.14))
                    stat_line = f"第 {team.display_rank} 名   ·   {team.solved} 题   ·   {team.penalty_min} 分钟"
                    self.create_text(col_cx, min(inner_bot - 22, y_stat), text=stat_line, fill="#CBD5E1", font=(FONT_MONO, int(max(10, min(13, list_h * 0.028))), "bold"))
                    continue

                # Multi-team column (Silver 2 teams, Bronze 3 teams, etc.):
                # Fill 100% of inner_top..inner_bot so all 3 columns align top & bottom with ZERO empty void!
                item_gap = 14 if len(tlist) <= 3 else (10 if len(tlist) <= 5 else 5)
                item_h = max(36.0, (list_h - item_gap * (len(tlist) - 1)) / max(1, len(tlist)))
                card_pad_x = 14

                for ri, team in enumerate(tlist):
                    iy = inner_top + ri * (item_h + item_gap)
                    iy2 = iy + item_h
                    if iy2 > inner_bot + 4:
                        break
                    cx1 = x1 + card_pad_x
                    cx2 = x2 - card_pad_x
                    _draw_rounded_rect(self, cx1, iy, cx2, iy2, r=10, fill=tpill, outline=tbd, width=1.15)
                    _draw_rounded_rect(self, cx1 + 1, iy + 10, cx1 + 5, iy2 - 10, r=2, fill=tcol, outline="")

                    rk_str = f"{team.official_rank:02d}" if team.official_rank is not None else team.display_rank
                    clean_nm, mem_str = self._ceremony_team_info(team)
                    sub_txt = (mem_str.replace("  ·  ", " · ") if mem_str else tk_safe_text(team.school or ""))

                    if item_h >= 120.0:
                        # Spacious Luxury 3-Row Editorial Card (perfect for 2 Silver or 3 Bronze teams filling full height!)
                        f_rk = int(max(15, min(22, item_h * 0.115)))
                        f_st = int(max(10, min(13, item_h * 0.072)))
                        f_nm = int(max(14, min(20, item_h * 0.11)))
                        f_sub = int(max(10, min(13, item_h * 0.078)))
                        inner_left = cx1 + 18
                        inner_right = cx2 - 18
                        avail_w_c = max(80, inner_right - inner_left)

                        # Top row: Large Rank on left + sleek score badge on right
                        y_r1 = iy + item_h * 0.21
                        self.create_text(inner_left, y_r1, anchor="w", text=f"#{rk_str}", fill=tcol, font=(FONT_MONO, f_rk, "bold"))
                        st_txt = f"{team.solved} 题 · {team.penalty_min} 分钟"
                        st_font = (FONT_MONO, f_st, "bold")
                        st_w = self._measure_px(st_txt, st_font) + 20
                        st_h = max(22, int(f_st * 2.1))
                        _draw_rounded_rect(
                            self,
                            inner_right - st_w,
                            y_r1 - st_h / 2.0,
                            inner_right,
                            y_r1 + st_h / 2.0,
                            r=st_h / 2.0,
                            fill=tbg,
                            outline=tbd,
                            width=1,
                        )
                        self.create_text(inner_right - st_w / 2.0, y_r1, text=st_txt, fill="#CBD5E1", font=st_font)

                        # Delicate hairline divider
                        y_div = iy + item_h * 0.36
                        self.create_line(inner_left, y_div, inner_right, y_div, fill=tbd, width=1)

                        # Middle hero row: Full-width bold white Team Name (auto-sized so long names never clip!)
                        y_r2 = iy + item_h * 0.57
                        nm_pt_dyn = f_nm
                        while nm_pt_dyn > 11 and self._measure_px(clean_nm, (FONT_UI, nm_pt_dyn, "bold")) > avail_w_c:
                            nm_pt_dyn -= 1
                        nm_fit = self._fit_text_px(clean_nm, (FONT_UI, nm_pt_dyn, "bold"), avail_w_c)
                        self._draw_shadow_text(inner_left, y_r2, anchor="w", text=nm_fit, fill="#FFFFFF", font=(FONT_UI, nm_pt_dyn, "bold"), offset=1)

                        # Bottom row: Crisp mini school crest + Members / School
                        y_r3 = iy + item_h * 0.81
                        sub_x = inner_left
                        crest_sm = int(max(20, min(30, item_h * 0.16)))
                        lg_sm = self._get_school_logo(team.school, team.user_name, target_px=crest_sm)
                        if lg_sm is not None:
                            self.create_image(sub_x + crest_sm / 2.0, y_r3, image=lg_sm)
                            sub_x += crest_sm + 10
                        sub_avail = max(60, inner_right - sub_x)
                        m_pt = f_sub
                        while m_pt > 9 and self._measure_px(sub_txt, (FONT_UI, m_pt)) > sub_avail:
                            m_pt -= 1
                        sub_fit = self._fit_text_px(sub_txt, (FONT_UI, m_pt), sub_avail)
                        self.create_text(sub_x, y_r3, anchor="w", text=sub_fit, fill=tcol if mem_str else "#94A3B8", font=(FONT_UI, m_pt, "bold" if mem_str else "normal"))

                    elif item_h >= 60.0:
                        # Medium 2-line full-width card (3..5 teams on compact screens)
                        ym = (iy + iy2) / 2.0
                        f_nm = int(max(11, min(15, item_h * 0.19)))
                        f_rk = int(max(11, min(15, item_h * 0.19)))
                        f_mem = int(max(9, min(12, item_h * 0.145)))
                        f_st = int(max(9, min(11, item_h * 0.14)))
                        rk_font = (FONT_MONO, f_rk, "bold")
                        st_font = (FONT_MONO, f_st)
                        rk_pad = max(32, self._measure_px("00", rk_font) + 10)
                        st_txt = f"{team.solved}题/{team.penalty_min}"
                        st_w = self._measure_px(st_txt, st_font)

                        y_top = ym - item_h * 0.19
                        y_bot = ym + item_h * 0.21
                        self.create_text(cx1 + 14, y_top, anchor="w", text=rk_str, fill=tcol, font=rk_font)
                        nm_x = cx1 + 14 + rk_pad
                        full_nm_avail = max(60, (cx2 - 14) - nm_x)
                        nm_pt_dyn = f_nm
                        while nm_pt_dyn > 10 and self._measure_px(clean_nm, (FONT_UI, nm_pt_dyn, "bold")) > full_nm_avail:
                            nm_pt_dyn -= 1
                        nm_fit = self._fit_text_px(clean_nm, (FONT_UI, nm_pt_dyn, "bold"), full_nm_avail)
                        self.create_text(nm_x, y_top, anchor="w", text=nm_fit, fill="#FFFFFF", font=(FONT_UI, nm_pt_dyn, "bold"))

                        self.create_text(cx2 - 14, y_bot, anchor="e", text=st_txt, fill="#94A3B8", font=st_font)
                        sub_x = cx1 + 14
                        sub_avail = max(60, (cx2 - 22 - st_w) - sub_x)
                        m_pt = f_mem
                        while m_pt > 8 and self._measure_px(sub_txt, (FONT_UI, m_pt)) > sub_avail:
                            m_pt -= 1
                        sub_fit = self._fit_text_px(sub_txt, (FONT_UI, m_pt), sub_avail)
                        self.create_text(sub_x, y_bot, anchor="w", text=sub_fit, fill="#CBD5E1", font=(FONT_UI, m_pt))
                    else:
                        # Compact 1-line card (6+ teams per tier)
                        ym = (iy + iy2) / 2.0
                        f_sm = int(max(9, min(12, item_h * 0.30)))
                        rk_font = (FONT_MONO, f_sm, "bold")
                        nm_font = (FONT_UI, f_sm, "bold")
                        st_font = (FONT_MONO, max(8, f_sm - 1))
                        st_txt = f"{team.solved}题/{team.penalty_min}"
                        st_w = self._measure_px(st_txt, st_font)
                        rk_pad = max(28, self._measure_px("00", rk_font) + 8)
                        nm_x = cx1 + 12 + rk_pad
                        nm_avail = max(48, (cx2 - 18 - st_w) - nm_x)
                        nm_fit = self._fit_text_px(clean_nm, nm_font, nm_avail)
                        self.create_text(cx1 + 12, ym, anchor="w", text=rk_str, fill=tcol, font=rk_font)
                        self.create_text(nm_x, ym, anchor="w", text=nm_fit, fill="#FFFFFF", font=nm_font)
                        self.create_text(cx2 - 12, ym, anchor="e", text=st_txt, fill="#94A3B8", font=st_font)

        else:
            # Individual Award Winner Broadcast-Grade Hero Spotlight!
            team = slide.team
            assert team is not None

            avail_w = w - m_x * 2 - 96
            clean_nm, members_str = self._ceremony_team_info(team)
            school_str = tk_safe_text(team.school or "")
            fb_probs = [c.problem_index for c in team.cells if c.display_status == "FIRST_BLOOD"]

            # Adaptive vertical budget so hero composition sits balanced between header and brand footer
            stage_h = max(280, content_bot - content_top)
            logo_sz = int(max(66, min(102, stage_h * 0.19)))
            y_cursor = content_top + max(10, int(stage_h * 0.04)) + dy

            # 1. Glowing Metallic Halo Ring + School Emblem (flanked by tapered metallic lines)
            logo_img = self._get_school_logo(team.school, team.user_name, target_px=logo_sz)
            if logo_img is not None:
                lcy = y_cursor + logo_sz / 2.0
                r_halo = logo_sz / 2.0 + 6
                # Subtle flanking ceremonial horizontal accent lines
                wing_w = min(210, avail_w * 0.24)
                self.create_line(cx - r_halo - 18 - wing_w, lcy, cx - r_halo - 18, lcy, fill=accent, width=1.4)
                self.create_line(cx + r_halo + 18, lcy, cx + r_halo + 18 + wing_w, lcy, fill=accent, width=1.4)
                # Outer subtle metallic ring + inner glowing halo
                self.create_oval(cx - r_halo - 4, lcy - r_halo - 4, cx + r_halo + 4, lcy + r_halo + 4, outline=accent_deep, width=1.5)
                self.create_oval(cx - r_halo, lcy - r_halo, cx + r_halo, lcy + r_halo, outline=primary, width=2.2)
                self.create_image(cx, lcy, image=logo_img)
                y_cursor += logo_sz + max(18, int(stage_h * 0.04))
            else:
                y_cursor += 18

            # 2. Sleek Metallic Prestige Award Ribbon Pill
            if slide.is_champion:
                ribbon_txt = "一 等 奖  ·  全 场 冠 军  ·  CHAMPION"
            elif slide.medal == "GOLD":
                ribbon_txt = f"一 等 奖  ·  金 奖   |   第 {team.display_rank} 名"
            elif slide.medal == "SILVER":
                ribbon_txt = f"二 等 奖  ·  银 奖   |   第 {team.display_rank} 名"
            else:
                ribbon_txt = f"三 等 奖  ·  铜 奖   |   第 {team.display_rank} 名"

            ribbon_font = (FONT_UI, int(max(12, min(15, stage_h * 0.028))), "bold")
            ribbon_fit = self._fit_text_px(ribbon_txt, ribbon_font, avail_w - 40)
            rw = min(avail_w, max(320, self._measure_px(ribbon_fit, ribbon_font) + 56))
            rh = max(36, int(stage_h * 0.072))
            _draw_rounded_rect(
                self,
                cx - rw / 2.0,
                y_cursor,
                cx + rw / 2.0,
                y_cursor + rh,
                r=rh / 2.0,
                fill=accent_deep,
                outline=primary,
                width=1.8,
            )
            self.create_text(cx, y_cursor + rh / 2.0, text=ribbon_fit, fill=primary, font=ribbon_font)
            y_cursor += rh + max(18, int(stage_h * 0.042))

            # 3. MASSIVE Luminous Team Name (with crisp drop shadow + DPI-measured auto-scale!)
            name_pt = int(max(24, min(44, stage_h * 0.082)))
            while name_pt > 18 and self._measure_px(clean_nm, (FONT_UI, name_pt, "bold")) > avail_w:
                name_pt -= 2
            name_item = self._draw_shadow_text(
                cx,
                y_cursor,
                text=clean_nm,
                fill="#FFFFFF",
                font=(FONT_UI, name_pt, "bold"),
                anchor="n",
                width=avail_w,
                justify="center",
            )
            nbbox = self.bbox(name_item)
            y_cursor = (nbbox[3] + max(14, int(stage_h * 0.028))) if nbbox else (y_cursor + name_pt * 1.8 + 18)

            # 4. Optional Team Members Line (from data/roster.json) + School Subtitle
            if members_str:
                mem_pt = int(max(14, min(20, stage_h * 0.036)))
                mem_font = (FONT_UI, mem_pt, "bold")
                mem_fit = self._fit_text_px(members_str, mem_font, avail_w)
                m_item = self.create_text(cx, y_cursor, anchor="n", text=mem_fit, fill=primary, font=mem_font)
                mb = self.bbox(m_item)
                y_cursor = (mb[3] + 8) if mb else (y_cursor + 28)

                sub_item = self.create_text(cx, y_cursor, anchor="n", text=school_str, fill="#94A3B8", font=(FONT_UI, max(10, int(mem_pt * 0.72))))
                sb = self.bbox(sub_item)
                y_cursor = (sb[3] + max(16, int(stage_h * 0.034))) if sb else (y_cursor + 24)
            else:
                sch_item = self.create_text(cx, y_cursor, anchor="n", text=school_str, fill=primary, font=(FONT_UI, int(max(13, min(17, stage_h * 0.032))), "bold"))
                sb = self.bbox(sch_item)
                y_cursor = (sb[3] + max(16, int(stage_h * 0.034))) if sb else (y_cursor + 32)

            # 5. Luxury Unified 3-Column Performance Bar (sleek frosted-glass bar with vertical hairlines!)
            bar_w = min(660, avail_w * 0.88)
            bar_h_stat = max(62, min(78, int(stage_h * 0.135)))
            bx1, bx2 = cx - bar_w / 2.0, cx + bar_w / 2.0
            stat_bg = {"CHAMPION": "#15120A", "GOLD": "#14110A", "SILVER": "#0C1626", "BRONZE": "#16100D"}.get(theme, "#0C1524")
            _draw_rounded_rect(self, bx1, y_cursor, bx2, y_cursor + bar_h_stat, r=12, fill=stat_bg, outline=accent, width=1.4)

            stats_items = [
                ("最终排名", f"第 {team.display_rank} 名"),
                ("通过题数", f"{team.solved} 题"),
                ("总罚时", f"{team.penalty_min} 分钟"),
            ]
            col_w3 = bar_w / 3.0
            for i_s, (lbl, val) in enumerate(stats_items):
                scx = bx1 + col_w3 * (i_s + 0.5)
                if i_s > 0:
                    div_x = bx1 + col_w3 * i_s
                    self.create_line(div_x, y_cursor + 14, div_x, y_cursor + bar_h_stat - 14, fill=accent_deep, width=1.2)
                self.create_text(scx, y_cursor + bar_h_stat * 0.30, text=lbl, fill="#94A3B8", font=(FONT_UI, 10))
                self.create_text(
                    scx,
                    y_cursor + bar_h_stat * 0.68,
                    text=val,
                    fill=primary if i_s == 0 else "#FFFFFF",
                    font=(FONT_UI, int(max(15, min(20, bar_h_stat * 0.28))), "bold"),
                )
            y_cursor += bar_h_stat + 14

            # 6. First Blood Honor Tag (compact emerald pill if applicable & fits)
            if fb_probs and (y_cursor + 30 < content_bot):
                fb_txt = f"★  题目首杀（First to Solve）：{' · '.join(fb_probs)}"
                fb_font = (FONT_UI, 11, "bold")
                fb_fit = self._fit_text_px(fb_txt, fb_font, avail_w - 32)
                fw = min(avail_w, max(260, self._measure_px(fb_fit, fb_font) + 40))
                _draw_rounded_rect(
                    self,
                    cx - fw / 2.0,
                    y_cursor,
                    cx + fw / 2.0,
                    y_cursor + 28,
                    r=14,
                    fill=ICPC_COLORS["pill_fb_bg"],
                    outline=ICPC_COLORS["pill_fb_bd"],
                    width=1.5,
                )
                self.create_text(cx, y_cursor + 14, text=fb_fit, fill="#FEF08A", font=fb_font)
                y_cursor += 38

            # 7. Compact Solved Problem Pills Scorecard Strip (ONLY if ample breathing room above brand bar!)
            if y_cursor + 30 < content_bot - 6 and team.cells:
                pcnt = len(team.cells)
                pgap = 4 if pcnt > 10 else 6
                max_strip_w = min(avail_w, max(360, pcnt * 88))
                pw = min(104.0, max(28.0, (max_strip_w - pgap * (pcnt - 1)) / pcnt))
                strip_w = pw * pcnt + pgap * (pcnt - 1)
                px0 = cx - strip_w / 2.0
                for p_i, cell in enumerate(team.cells):
                    px1 = px0 + p_i * (pw + pgap)
                    px2 = px1 + pw
                    st = cell.display_status
                    if st == "UNTRIED":
                        ptxt = cell.problem_index
                    elif pw < 62.0:
                        ptxt = cell.problem_index if st == "WA" else f"{cell.problem_index}✓"
                    else:
                        ptxt = f"{cell.problem_index}: {cell.icpc_pill_text(eng.begin_time_ms)}"
                    if st == "FIRST_BLOOD":
                        cbg, cbd, cfg = ICPC_COLORS["pill_fb_bg"], ICPC_COLORS["pill_fb_bd"], "#FFFFFF"
                    elif st == "AC":
                        cbg, cbd, cfg = ICPC_COLORS["pill_ac_bg"], ICPC_COLORS["pill_ac_bd"], "#FFFFFF"
                    elif st == "WA":
                        cbg, cbd, cfg = ICPC_COLORS["pill_wa_bg"], ICPC_COLORS["pill_wa_bd"], "#FEE2E2"
                    elif st == "PENDING":
                        cbg, cbd, cfg = ICPC_COLORS["pill_pend_bg"], ICPC_COLORS["pill_pend_bd"], "#FFFFFF"
                    else:
                        cbg, cbd, cfg = "#101827", "#1E293B", "#64748B"
                    _draw_rounded_rect(self, px1, y_cursor, px2, y_cursor + 26, r=5, fill=cbg, outline=cbd, width=1.2)
                    pf_sz = 10
                    while pf_sz > 8 and self._measure_px(ptxt, (FONT_UI, pf_sz, "bold")) > (pw - 6):
                        pf_sz -= 1
                    self.create_text((px1 + px2) / 2.0, y_cursor + 13, text=tk_safe_text(ptxt), fill=cfg, font=(FONT_UI, pf_sz, "bold"))

        # 4. Celebration Confetti Particles
        for p in self._particles:
            self.create_rectangle(p.x, p.y, p.x + p.size, p.y + p.size * 0.65, fill=p.color, outline="")

        # 5. Custom Brand Logo Bar (ZERO operator hints / ZERO keyboard text!)
        self._draw_ceremony_brand_bar(w, h, m_y, dot_col=accent)

        if self.show_help_overlay:
            self._render_help_overlay(w, h)

    def _render_help_overlay(self, w: int, h: int) -> None:
        cx, cy = w / 2.0, h / 2.0
        _draw_rounded_rect(self, cx - 285, cy - 195, cx + 285, cy + 195, r=12, fill="#101010", outline="#3B82C4", width=2)
        self.create_text(cx, cy - 158, text="ICPC Tools 风格滚榜 & 颁奖快捷键", fill="#60A5FA", font=(FONT_UI, 15, "bold"))
        lines = [
            "鼠标左键 / Space / →  : 下一步揭晓 / 颁奖大屏切换下一位",
            "鼠标右键 / b / ←      : 撤销上一步 / 颁奖大屏返回上一位",
            "W                     : 开启 / 退出「获奖选手逐个大屏展示」",
            "PgUp / PgDn / 滚轮    : 上一页 / 下一页（颁奖模式下切换页）",
            "D / Tab               : 隐藏 / 显示底部控制栏（纯净画面）",
            "F11                   : 纯净全屏演播（自动隐藏侧栏与底栏）",
            "A                     : 开启 / 暂停自动滚榜 / 颁奖自动轮播",
            "+ / -  或  [ / ]      : 调快 / 调慢动画与自动播放速度",
            "0 / r                 : 重置回封榜初始状态",
            "End                   : 一键揭晓全部封榜进入终榜",
            "H / Esc               : 关闭帮助 / 退出颁奖或全屏",
        ]
        self.create_text(
            cx - 252,
            cy - 118,
            anchor="nw",
            text="\n".join(lines),
            fill="#E5E7EB",
            font=(FONT_MONO, 10),
        )
