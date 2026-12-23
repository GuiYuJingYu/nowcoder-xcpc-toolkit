from __future__ import annotations

import random
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Any

import customtkinter as ctk

from common.filters import filter_teams, parse_rule_tokens
from common.models import (
    BalloonTask,
    ContestSnapshot,
    DEFAULT_BALLOON_PALETTE,
    FilterConfig,
    ProblemScore,
    default_balloon_for_index,
    format_elapsed,
    tk_safe_text,
)
from common.nowcoder_api import NowcoderAPIError, NowcoderClient, normalize_cookie, parse_contest_id
from common.sample_data import build_demo_contest_snapshot

from .state_store import (
    DATA_DIR,
    BalloonStateStore,
    build_balloon_tasks,
    export_pending_print_sheet,
    export_tasks_csv,
    load_seat_csv,
    resolve_team_seat,
    save_seat_csv,
)

try:
    import winsound
except ImportError:
    winsound = None


FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"


def _play_alert_sound(is_first_blood: bool = False) -> None:
    if winsound is None:
        return

    def _beep() -> None:
        try:
            if is_first_blood:
                winsound.Beep(880, 120)
                winsound.Beep(1175, 160)
                winsound.Beep(1568, 220)
            else:
                winsound.Beep(784, 110)
                winsound.Beep(1046, 160)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def _contrast_fg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return "#FFFFFF"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return "#0F172A" if lum > 165 else "#F8FAFC"


class BalloonColorDialog(ctk.CTkToplevel):
    """Popup dialog to edit a single problem's balloon name and hex color."""

    def __init__(self, master: tk.Misc, problem_index: str, current_name: str, current_hex: str, on_save) -> None:
        super().__init__(master)
        self.title(f"设置题目 {problem_index} 的气球颜色")
        self.geometry("440x380")
        self.minsize(420, 360)
        self.resizable(True, True)
        self.transient(master)
        self.grab_set()
        self.on_save = on_save
        self.selected_hex = current_hex

        # Pack bottom buttons FIRST so they are never clipped at 125%/150% DPI
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(side="bottom", fill="x", padx=20, pady=(10, 12))
        ctk.CTkButton(btns, text="取消", width=90, fg_color="#334155", hover_color="#475569", command=self.destroy).pack(
            side="right", padx=6
        )
        ctk.CTkButton(btns, text="保存配色", width=110, fg_color="#16A34A", hover_color="#15803D", command=self._save).pack(
            side="right", padx=6
        )

        ctk.CTkLabel(
            self,
            text=f"题目 {problem_index} 气球配色",
            font=(FONT_UI, 16, "bold"),
        ).pack(pady=(14, 8))

        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=20, pady=4)

        ctk.CTkLabel(form, text="颜色名称：", font=(FONT_UI, 13)).grid(row=0, column=0, sticky="w", pady=6)
        self.name_var = tk.StringVar(value=current_name)
        self.name_entry = ctk.CTkEntry(form, textvariable=self.name_var, width=180, font=(FONT_UI, 13))
        self.name_entry.grid(row=0, column=1, sticky="w", padx=8, pady=6)

        self.preview_btn = ctk.CTkButton(
            form,
            text=current_hex,
            width=96,
            fg_color=current_hex,
            hover_color=current_hex,
            text_color=_contrast_fg(current_hex),
            font=(FONT_MONO, 12, "bold"),
            command=self._pick_custom_color,
        )
        self.preview_btn.grid(row=0, column=2, padx=4, pady=6)

        ctk.CTkLabel(self, text="快捷预设颜色（点击选择）：", font=(FONT_UI, 12), text_color="#94A3B8").pack(
            anchor="w", padx=20, pady=(8, 4)
        )

        grid = ctk.CTkFrame(self, fg_color="#111827", corner_radius=8)
        grid.pack(fill="x", padx=20, pady=4)
        for i, (cname, chex) in enumerate(DEFAULT_BALLOON_PALETTE[:16]):
            r, c = divmod(i, 4)
            btn = ctk.CTkButton(
                grid,
                text=cname,
                width=82,
                height=28,
                fg_color=chex,
                hover_color=chex,
                text_color=_contrast_fg(chex),
                font=(FONT_UI, 11, "bold"),
                command=lambda n=cname, h=chex: self._choose_preset(n, h),
            )
            btn.grid(row=r, column=c, padx=5, pady=5)

    def _choose_preset(self, cname: str, chex: str) -> None:
        self.name_var.set(cname)
        self.selected_hex = chex
        self.preview_btn.configure(text=chex, fg_color=chex, hover_color=chex, text_color=_contrast_fg(chex))

    def _pick_custom_color(self) -> None:
        _, hex_val = colorchooser.askcolor(color=self.selected_hex, parent=self, title="选择自定义气球颜色")
        if hex_val:
            self.selected_hex = hex_val.upper()
            self.preview_btn.configure(
                text=self.selected_hex,
                fg_color=self.selected_hex,
                hover_color=self.selected_hex,
                text_color=_contrast_fg(self.selected_hex),
            )

    def _save(self) -> None:
        name = self.name_var.get().strip() or self.selected_hex
        self.on_save(name, self.selected_hex)
        self.destroy()


class AllBalloonColorsDialog(ctk.CTkToplevel):
    """Batch editor to customize every problem's balloon color name & hex value at once."""

    def __init__(self, master: "BalloonApp") -> None:
        super().__init__(master)
        self.app = master
        self.title("气球颜色统一配置 — 批量修改各题配色")
        self.geometry("680x540")
        self.minsize(600, 440)
        self.transient(master)
        self.grab_set()
        self.configure(fg_color="#0B1120")

        # Determine ordered problem list (from loaded contest, existing overrides, or default A..M)
        prob_indices: list[str] = []
        if master.filtered_snapshot and master.filtered_snapshot.problems:
            prob_indices = [p.index for p in master.filtered_snapshot.problems]
        else:
            prob_indices = [chr(ord("A") + i) for i in range(13)]
        for k in master.contest_state.get("colors", {}).keys():
            if k not in prob_indices:
                prob_indices.append(k)

        self._rows: list[dict[str, Any]] = []

        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(hdr, text="各题气球颜色配置", font=(FONT_UI, 16, "bold"), text_color="#38BDF8").pack(side="left")
        ctk.CTkLabel(
            hdr,
            text="可改名称、点色块选任意色，或点右侧快捷预设",
            font=(FONT_UI, 11),
            text_color="#94A3B8",
        ).pack(side="right")

        # Pack bottom footer FIRST so Save button is never clipped
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=16, pady=(8, 14))

        ctk.CTkButton(
            foot,
            text="+ 添加题号",
            width=96,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 12),
            command=self._append_next_problem,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            foot,
            text="恢复默认配色",
            width=110,
            fg_color="#475569",
            hover_color="#64748B",
            font=(FONT_UI, 12),
            command=self._reset_defaults,
        ).pack(side="left")

        ctk.CTkButton(
            foot,
            text="取消",
            width=86,
            fg_color="#334155",
            hover_color="#475569",
            font=(FONT_UI, 12),
            command=self.destroy,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            foot,
            text="✓ 保存全部配色",
            width=132,
            fg_color="#16A34A",
            hover_color="#15803D",
            font=(FONT_UI, 12, "bold"),
            command=self._save_all,
        ).pack(side="right")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="#111827", corner_radius=8)
        self.scroll.pack(fill="both", expand=True, padx=16, pady=6)

        for pos, pidx in enumerate(prob_indices):
            override = master.contest_state.get("colors", {}).get(pidx)
            if override and len(override) == 2:
                cname, chex = str(override[0]), str(override[1])
            elif pidx in master.color_map:
                cname, chex = master.color_map[pidx]
            else:
                cname, chex = default_balloon_for_index(pos)
            self._add_problem_row(pidx, cname, chex)

    def _add_problem_row(self, pidx: str, cname: str, chex: str) -> None:
        row_f = ctk.CTkFrame(self.scroll, fg_color="#162033", corner_radius=6)
        row_f.pack(fill="x", padx=6, pady=4)

        badge = ctk.CTkLabel(
            row_f,
            text=pidx,
            width=36,
            height=28,
            fg_color=chex,
            text_color=_contrast_fg(chex),
            corner_radius=6,
            font=(FONT_MONO, 13, "bold"),
        )
        badge.pack(side="left", padx=(8, 10), pady=6)

        name_var = tk.StringVar(value=cname)
        ctk.CTkEntry(row_f, textvariable=name_var, width=116, font=(FONT_UI, 12)).pack(side="left", padx=(0, 8), pady=6)

        item: dict[str, Any] = {"index": pidx, "name_var": name_var, "hex": chex, "badge": badge}

        hex_btn = ctk.CTkButton(
            row_f,
            text=chex,
            width=88,
            height=28,
            fg_color=chex,
            hover_color=chex,
            text_color=_contrast_fg(chex),
            font=(FONT_MONO, 11, "bold"),
            command=lambda it=item: self._pick_color(it),
        )
        hex_btn.pack(side="left", padx=(0, 8), pady=6)
        item["hex_btn"] = hex_btn

        preset_labels = [f"{n}" for n, _ in DEFAULT_BALLOON_PALETTE]
        preset_map = {n: h for n, h in DEFAULT_BALLOON_PALETTE}

        def _on_preset(choice: str, it: dict[str, Any] = item) -> None:
            nh = preset_map.get(choice, it["hex"])
            self._apply_row_color(it, choice, nh)

        pmenu = ctk.CTkOptionMenu(
            row_f,
            values=preset_labels,
            width=102,
            height=28,
            font=(FONT_UI, 11),
            command=_on_preset,
        )
        pmenu.set(cname if cname in preset_map else "选预设色")
        pmenu.pack(side="left", padx=4, pady=6)
        item["preset_menu"] = pmenu

        ctk.CTkButton(
            row_f,
            text="调色板",
            width=66,
            height=28,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=(FONT_UI, 11),
            command=lambda it=item: self._pick_color(it),
        ).pack(side="right", padx=8, pady=6)

        self._rows.append(item)

    def _apply_row_color(self, item: dict[str, Any], cname: str | None, chex: str) -> None:
        item["hex"] = chex.upper()
        if cname is not None:
            item["name_var"].set(cname)
        fg = _contrast_fg(item["hex"])
        item["badge"].configure(fg_color=item["hex"], text_color=fg)
        item["hex_btn"].configure(text=item["hex"], fg_color=item["hex"], hover_color=item["hex"], text_color=fg)

    def _pick_color(self, item: dict[str, Any]) -> None:
        _, hex_val = colorchooser.askcolor(color=item["hex"], parent=self, title=f"选择题目 {item['index']} 气球颜色")
        if hex_val:
            self._apply_row_color(item, None, hex_val)

    def _append_next_problem(self) -> None:
        used = {r["index"] for r in self._rows}
        next_idx = ""
        for code in range(ord("A"), ord("Z") + 1):
            ch = chr(code)
            if ch not in used:
                next_idx = ch
                break
        if not next_idx:
            next_idx = f"P{len(self._rows) + 1}"
        cname, chex = default_balloon_for_index(len(self._rows))
        self._add_problem_row(next_idx, cname, chex)

    def _reset_defaults(self) -> None:
        preset_names = {n for n, _ in DEFAULT_BALLOON_PALETTE}
        for pos, item in enumerate(self._rows):
            cname, chex = default_balloon_for_index(pos)
            self._apply_row_color(item, cname, chex)
            pm = item.get("preset_menu")
            if pm is not None:
                pm.set(cname if cname in preset_names else "选预设色")

    def _save_all(self) -> None:
        new_colors: dict[str, list[str]] = {}
        for item in self._rows:
            pidx = item["index"]
            cname = item["name_var"].get().strip() or item["hex"]
            new_colors[pidx] = [cname, item["hex"]]
        self.app.contest_state["colors"] = new_colors
        if not self.app.demo_mode:
            self.app.default_colors = dict(new_colors)
            self.app.save_user_settings()
        self.app._persist_state()
        if self.app.raw_snapshot is not None:
            self.app._recompute_from_snapshot(notify_new=False)
        else:
            self.app._rebuild_color_strip()
        self.app.append_log(f"已批量更新 {len(new_colors)} 道题的气球颜色配置。")
        self.destroy()


class SeatEditorDialog(ctk.CTkToplevel):
    """Interactive manual seat table editor (add/edit/delete teams & seats, load local CSV, import/export)."""

    def __init__(self, master: "BalloonApp") -> None:
        super().__init__(master)
        self.app = master
        self.title("手动编辑座位表 — 队伍 / 机位映射管理")
        self.geometry("760x560")
        self.minsize(720, 480)
        self.transient(master)
        self.grab_set()
        self.configure(fg_color="#0B1120")

        self._row_widgets: list[dict[str, Any]] = []

        # Bottom action buttons packed FIRST so Save is never clipped at 125%/150% DPI
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=16, pady=(8, 14))

        ctk.CTkButton(
            foot,
            text="载入默认座位表",
            width=126,
            fg_color="#1E3A8A",
            hover_color="#1D4ED8",
            font=(FONT_UI, 11, "bold"),
            command=self._load_default_seats_csv,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            foot,
            text="导入 CSV",
            width=82,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self._import_csv,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            foot,
            text="导出 CSV",
            width=82,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self._export_csv,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            foot,
            text="清空",
            width=64,
            fg_color="#7F1D1D",
            hover_color="#991B1B",
            font=(FONT_UI, 11),
            command=self._clear_all,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            foot,
            text="取消",
            width=76,
            fg_color="#334155",
            hover_color="#475569",
            font=(FONT_UI, 12),
            command=self.destroy,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            foot,
            text="✓ 保存座位表",
            width=126,
            fg_color="#16A34A",
            hover_color="#15803D",
            font=(FONT_UI, 12, "bold"),
            command=self._save_all,
        ).pack(side="right")

        # Top header
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(hdr, text="手动修改座位表", font=(FONT_UI, 16, "bold"), text_color="#38BDF8").pack(side="left")
        ctk.CTkLabel(
            hdr,
            text="支持按队名（自动忽略常见【校名】前缀）或 UID 设置机位",
            font=(FONT_UI, 11),
            text_color="#94A3B8",
        ).pack(side="right")

        # Quick-add bar
        add_bar = ctk.CTkFrame(self, fg_color="#111827", corner_radius=8, border_width=1, border_color="#1E293B")
        add_bar.pack(fill="x", padx=16, pady=(2, 8))

        ctk.CTkLabel(add_bar, text="新增/修改:", font=(FONT_UI, 12, "bold"), text_color="#CBD5E1").pack(side="left", padx=(10, 6), pady=8)
        self.new_key_entry = ctk.CTkEntry(
            add_bar,
            placeholder_text="输入队伍名或 UID（如 星辰_破晓之刃）",
            width=230,
            font=(FONT_UI, 12),
        )
        self.new_key_entry.pack(side="left", padx=4, pady=8)

        self.new_seat_entry = ctk.CTkEntry(
            add_bar,
            placeholder_text="座位/机房（如 A301 · 06号机）",
            width=200,
            font=(FONT_UI, 12),
        )
        self.new_seat_entry.pack(side="left", padx=4, pady=8)

        ctk.CTkButton(
            add_bar,
            text="+ 添加 / 更新",
            width=106,
            fg_color="#0EA5E9",
            hover_color="#0284C7",
            font=(FONT_UI, 12, "bold"),
            command=self._quick_add,
        ).pack(side="left", padx=(6, 10), pady=8)

        # Column headers
        ch = ctk.CTkFrame(self, fg_color="transparent")
        ch.pack(fill="x", padx=22, pady=(2, 2))
        ctk.CTkLabel(ch, text="队伍名 / UID", font=(FONT_UI, 11, "bold"), text_color="#94A3B8", width=290, anchor="w").pack(side="left")
        ctk.CTkLabel(ch, text="座位 / 机房（直接输入修改）", font=(FONT_UI, 11, "bold"), text_color="#94A3B8", anchor="w").pack(side="left", padx=10)

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="#111827", corner_radius=8)
        self.scroll.pack(fill="both", expand=True, padx=16, pady=4)

        self._populate_initial_rows()

    def _populate_initial_rows(self) -> None:
        seats = dict(self.app.contest_state.get("seats") or {})
        added_uids: set[int] = set()
        added_keys: set[str] = set()

        # 1. List currently matched teams first (deduplicated by uid so duplicate team names still show!)
        if self.app.filtered_snapshot and self.app.filtered_snapshot.teams:
            for t in self.app.filtered_snapshot.teams:
                if t.uid in added_uids:
                    continue
                added_uids.add(t.uid)
                key = t.user_name or str(t.uid)
                cur_seat = resolve_team_seat(seats, t.uid, t.user_name)
                self._append_row(key, cur_seat, hint_uid=str(t.uid))
                added_keys.add(key)
                added_keys.add(str(t.uid))

        # 2. Also list any additional saved seat entries not in active teams
        for k, v in seats.items():
            if k not in added_keys:
                self._append_row(k, v)
                added_keys.add(k)

    def _append_row(self, key_str: str, seat_str: str, hint_uid: str = "") -> None:
        row_f = ctk.CTkFrame(self.scroll, fg_color="#162033", corner_radius=6)
        row_f.pack(fill="x", padx=6, pady=3)

        safe_key = tk_safe_text(key_str)
        safe_seat = tk_safe_text(seat_str)
        k_var = tk.StringVar(value=safe_key)
        s_var = tk.StringVar(value=safe_seat)

        ctk.CTkEntry(row_f, textvariable=k_var, width=285, font=(FONT_UI, 12)).pack(side="left", padx=(8, 8), pady=5)
        ctk.CTkEntry(row_f, textvariable=s_var, width=240, placeholder_text="输入座位号...", font=(FONT_UI, 12)).pack(side="left", padx=4, pady=5)

        rec: dict[str, Any] = {
            "frame": row_f,
            "key_var": k_var,
            "seat_var": s_var,
            "uid": hint_uid,
            "raw_key": key_str,
            "safe_key": safe_key,
        }
        ctk.CTkButton(
            row_f,
            text="删除",
            width=54,
            height=26,
            fg_color="#475569",
            hover_color="#DC2626",
            font=(FONT_UI, 11),
            command=lambda r=rec: self._delete_row(r),
        ).pack(side="right", padx=8, pady=5)
        self._row_widgets.append(rec)

    def _delete_row(self, rec: dict[str, Any]) -> None:
        if rec in self._row_widgets:
            self._row_widgets.remove(rec)
        rec["frame"].destroy()

    def _quick_add(self) -> None:
        k = self.new_key_entry.get().strip()
        s = self.new_seat_entry.get().strip()
        if not k:
            messagebox.showwarning("提示", "请先输入队伍名或 UID。", parent=self)
            return
        # Update existing row if key matches
        for rec in self._row_widgets:
            if rec["key_var"].get().strip() == k:
                rec["seat_var"].set(s)
                self.new_key_entry.delete(0, "end")
                self.new_seat_entry.delete(0, "end")
                return
        self._append_row(k, s)
        self.new_key_entry.delete(0, "end")
        self.new_seat_entry.delete(0, "end")

    def _load_default_seats_csv(self) -> None:
        p = DATA_DIR / "seats.csv"
        if not p.exists():
            p = DATA_DIR / "seats.example.csv"
        if not p.exists():
            messagebox.showwarning("提示", f"未找到默认座位表文件，请先放置 data/seats.csv 或使用「导入 CSV」。", parent=self)
            return
        try:
            loaded = load_seat_csv(p)
        except Exception as exc:
            messagebox.showerror("加载失败", str(exc), parent=self)
            return
        existing = {r["key_var"].get().strip(): r for r in self._row_widgets}
        for k, v in loaded.items():
            if k in existing:
                existing[k]["seat_var"].set(v)
            else:
                self._append_row(k, v)
        for rec in self._row_widgets:
            if not rec["seat_var"].get().strip():
                k = rec["key_var"].get().strip()
                uid_i = int(rec["uid"]) if rec.get("uid", "").isdigit() else 0
                matched = resolve_team_seat(loaded, uid_i, k)
                if matched:
                    rec["seat_var"].set(matched)
        messagebox.showinfo("已载入", f"已载入 {p.name} 中的 {len(loaded)} 条座位映射，点击「保存座位表」生效！", parent=self)

    def _import_csv(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="导入座位表 CSV",
            filetypes=[("CSV 表格", "*.csv"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            loaded = load_seat_csv(path)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        existing = {r["key_var"].get().strip(): r for r in self._row_widgets}
        for k, v in loaded.items():
            if k in existing:
                existing[k]["seat_var"].set(v)
            else:
                self._append_row(k, v)

    def _collect_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        name_counts: dict[str, int] = {}
        for rec in self._row_widgets:
            k_ui = rec["key_var"].get().strip()
            k = rec.get("raw_key", k_ui) if (k_ui == rec.get("safe_key")) else k_ui
            if k:
                name_counts[k] = name_counts.get(k, 0) + 1
        for rec in self._row_widgets:
            k_ui = rec["key_var"].get().strip()
            k = rec.get("raw_key", k_ui) if (k_ui == rec.get("safe_key")) else k_ui
            s = rec["seat_var"].get().strip()
            if not s:
                continue
            uid = str(rec.get("uid") or "").strip()
            if uid:
                out[uid] = s
            # Only bind by name if unambiguous (not duplicated & len>=2, or no uid fallback)
            if k and ((name_counts.get(k, 0) == 1 and len(k) >= 2) or not uid):
                out[k] = s
        return out

    def _export_csv(self) -> None:
        data = self._collect_map()
        if not data:
            messagebox.showinfo("提示", "当前没有已填写的座位记录可导出。", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="导出座位表 CSV",
            defaultextension=".csv",
            initialfile="seats_custom.csv",
            filetypes=[("CSV 表格", "*.csv")],
        )
        if not path:
            return
        save_seat_csv(data, path)
        messagebox.showinfo("导出成功", f"已保存 {len(data)} 条座位记录到：\n{path}", parent=self)

    def _clear_all(self) -> None:
        if not self._row_widgets:
            return
        if not messagebox.askyesno("确认清空", "确定清空当前座位表所有记录吗？", parent=self):
            return
        for rec in self._row_widgets:
            rec["frame"].destroy()
        self._row_widgets.clear()

    def _save_all(self) -> None:
        new_seats = self._collect_map()
        self.app.contest_state["seats"] = new_seats
        if not self.app.demo_mode:
            self.app.default_seats = dict(new_seats)
            self.app.save_user_settings()
        self.app._persist_state()
        if self.app.raw_snapshot is not None:
            self.app._recompute_from_snapshot(notify_new=False)
        self.app.append_log(f"已手动保存座位表（共 {len(new_seats)} 条映射）。")
        self.destroy()


class AdvancedSettingsDialog(ctk.CTkToplevel):
    """Dialog for Cookie, extra substring filters, and contest rank options."""

    def __init__(self, master: "BalloonApp") -> None:
        super().__init__(master)
        self.app = master
        self.title("高级设置（Cookie / 包含关键词 / 榜单选项）")
        self.geometry("640x520")
        self.minsize(560, 460)
        self.transient(master)
        self.grab_set()

        # Pack bottom button bar FIRST so 「保存设置」 is NEVER clipped off at 125%/150% DPI!
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(side="bottom", fill="x", padx=18, pady=(8, 14))
        ctk.CTkButton(btns, text="取消", width=90, fg_color="#334155", command=self.destroy).pack(side="right", padx=6)
        ctk.CTkButton(
            btns,
            text="✓ 保存设置",
            width=120,
            fg_color="#16A34A",
            hover_color="#15803D",
            font=(FONT_UI, 12, "bold"),
            command=self._save,
        ).pack(side="right", padx=6)
        ctk.CTkButton(
            btns,
            text="从滚榜工具同步 Cookie",
            width=168,
            fg_color="#1E3A8A",
            hover_color="#1D4ED8",
            font=(FONT_UI, 11),
            command=self._sync_cookie_from_resolver,
        ).pack(side="left")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)

        pad = {"padx": 18, "pady": 5}
        ctk.CTkLabel(
            body,
            text="牛客登录 Cookie（私有赛、加密赛或管理员查看封榜期时填写，支持直接粘贴整段请求头）：",
            font=(FONT_UI, 12, "bold"),
        ).pack(anchor="w", padx=18, pady=(14, 4))

        self.cookie_box = ctk.CTkTextbox(body, height=110, font=(FONT_MONO, 11))
        self.cookie_box.pack(fill="x", **pad)
        self.cookie_box.insert("1.0", master.cookie_value)

        ctk.CTkLabel(
            body,
            text="学校包含关键词（逗号分隔，例如：星辰科技, 软件学院）：",
            font=(FONT_UI, 12),
        ).pack(anchor="w", padx=18, pady=(8, 2))
        self.school_contains_var = tk.StringVar(value=master.school_contains_raw)
        ctk.CTkEntry(body, textvariable=self.school_contains_var, font=(FONT_UI, 12)).pack(fill="x", **pad)

        ctk.CTkLabel(
            body,
            text="选手/队名包含关键词（逗号分隔，例如：XCKJ, 2026_）：",
            font=(FONT_UI, 12),
        ).pack(anchor="w", padx=18, pady=(6, 2))
        self.user_contains_var = tk.StringVar(value=master.user_contains_raw)
        ctk.CTkEntry(body, textvariable=self.user_contains_var, font=(FONT_UI, 12)).pack(fill="x", **pad)

        opts = ctk.CTkFrame(body, fg_color="transparent")
        opts.pack(fill="x", padx=18, pady=8)
        self.only_contest_var = tk.BooleanVar(value=master.only_contest_rank)
        ctk.CTkCheckBox(
            opts,
            text="仅统计赛时榜单 (onlyContestRank=true，排除赛后补题)",
            variable=self.only_contest_var,
            font=(FONT_UI, 12),
        ).pack(anchor="w", pady=3)
        self.case_ins_var = tk.BooleanVar(value=master.case_insensitive)
        ctk.CTkCheckBox(
            opts,
            text="学校与队名匹配忽略大小写",
            variable=self.case_ins_var,
            font=(FONT_UI, 12),
        ).pack(anchor="w", pady=3)
        self.excl_viol_var = tk.BooleanVar(value=master.exclude_violation)
        ctk.CTkCheckBox(
            opts,
            text="自动排除违纪/作弊选手 (violation=true)",
            variable=self.excl_viol_var,
            font=(FONT_UI, 12),
        ).pack(anchor="w", pady=3)

    def _sync_cookie_from_resolver(self) -> None:
        import json as _json
        rp = DATA_DIR / "resolver_settings.json"
        if not rp.exists():
            messagebox.showinfo("提示", "未找到滚榜工具配置文件。", parent=self)
            return
        try:
            ck = str(_json.loads(rp.read_text(encoding="utf-8")).get("cookie") or "").strip()
        except Exception:
            ck = ""
        if not ck:
            messagebox.showinfo("提示", "滚榜工具当前尚未保存 Cookie。", parent=self)
            return
        self.cookie_box.delete("1.0", "end")
        self.cookie_box.insert("1.0", ck)
        messagebox.showinfo("已填充", "已从滚榜工具读取 Cookie，点击右下角「✓ 保存设置」即可生效！", parent=self)

    def _save(self) -> None:
        raw_ck = self.cookie_box.get("1.0", "end").strip()
        self.app.cookie_value = normalize_cookie(raw_ck) if raw_ck else ""
        self.app.school_contains_raw = self.school_contains_var.get().strip()
        self.app.user_contains_raw = self.user_contains_var.get().strip()
        self.app.only_contest_rank = bool(self.only_contest_var.get())
        self.app.case_insensitive = bool(self.case_ins_var.get())
        self.app.exclude_violation = bool(self.excl_viol_var.get())
        self.app.save_user_settings(force=True)
        self.app._refresh_cookie_btn_style()
        ck_msg = f"Cookie 已保存（{len(self.app.cookie_value)} 字符）" if self.app.cookie_value else "Cookie 已清空"
        self.app.append_log(f"已更新并持久化高级设置：{ck_msg}。")
        if self.app.raw_snapshot is not None:
            self.app._recompute_from_snapshot(notify_new=False)
        self.destroy()


class BalloonApp(ctk.CTk):
    """Native Desktop GUI for Nowcoder Contest Balloon Dispatch."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("牛客竞赛发气球助手 — Nowcoder Balloon Dispatcher")
        # NOTE: On Windows CTk, winfo_screenwidth/height ALREADY return scaled logical DIPs!
        # Never divide by _get_window_scaling() a second time or bottom bars/logs clip off.
        sw_log = float(self.winfo_screenwidth())
        sh_log = float(self.winfo_screenheight())
        win_w = int(min(1360, max(1060, sw_log * 0.94)))
        win_h = int(min(820, max(640, sh_log * 0.90)))
        pos_x = max(0, int((sw_log - win_w) / 2))
        pos_y = max(0, int((sh_log - win_h) / 2 - 16))
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(960, 600)
        self.configure(fg_color="#0B1120")

        self.store = BalloonStateStore()
        saved = self.store.load_settings()

        # App state
        self.cookie_value: str = str(saved.get("cookie", ""))
        if not self.cookie_value:
            # Auto-inherit saved Cookie from resolver_settings.json if balloon has none yet
            try:
                import json as _json
                rp = DATA_DIR / "resolver_settings.json"
                if rp.exists():
                    self.cookie_value = str(_json.loads(rp.read_text(encoding="utf-8")).get("cookie") or "").strip()
            except Exception:
                pass
        self.school_contains_raw: str = str(saved.get("school_contains", ""))
        self.user_contains_raw: str = str(saved.get("user_contains", ""))
        self.only_contest_rank: bool = bool(saved.get("only_contest_rank", True))
        self.case_insensitive: bool = bool(saved.get("case_insensitive", True))
        self.exclude_violation: bool = bool(saved.get("exclude_violation", True))

        self.contest_id_var = tk.StringVar(value=str(saved.get("contest_id", "")))
        self.school_exact_var = tk.StringVar(value=str(saved.get("school_exact", "")))
        self.school_prefix_var = tk.StringVar(value=str(saved.get("school_prefix", "")))
        self.user_prefix_var = tk.StringVar(value=str(saved.get("user_prefix", "")))
        self.match_mode_var = tk.StringVar(value=str(saved.get("match_mode", "OR")))
        self.poll_interval_var = tk.StringVar(value=str(saved.get("poll_interval", "10秒")))
        self.include_star_var = tk.BooleanVar(value=bool(saved.get("include_star", True)))
        self.fast_search_var = tk.BooleanVar(value=bool(saved.get("fast_search", False)))
        self.freeze_bypass_var = tk.BooleanVar(value=bool(saved.get("freeze_bypass", False)))
        self.sound_enabled_var = tk.BooleanVar(value=bool(saved.get("sound_enabled", True)))

        self.view_tab_var = tk.StringVar(value="仅待发")
        self.problem_filter_var = tk.StringVar(value="全部题目")
        self.search_var = tk.StringVar(value="")
        self.sort_mode_var = tk.StringVar(value="最早待发优先")

        self.raw_snapshot: ContestSnapshot | None = None
        self.filtered_snapshot: ContestSnapshot | None = None
        self.current_contest_id: int | None = None
        self.default_colors: dict[str, list[str]] = dict(saved.get("default_colors") or {})
        self.default_seats: dict[str, str] = dict(saved.get("default_seats") or {})
        self.contest_state: dict[str, Any] = {
            "delivered": {},
            "colors": dict(self.default_colors),
            "seats": dict(self.default_seats),
        }
        self.tasks: list[BalloonTask] = []
        self.task_by_key: dict[str, BalloonTask] = {}
        self.color_map: dict[str, tuple[str, str]] = {}
        self.known_keys: set[str] = set()
        self._baseline_loaded: bool = False
        self.demo_mode: bool = False

        self.monitoring: bool = False
        self.fetching: bool = False
        self._poll_after_id: str | None = None
        self._cancel_event = threading.Event()

        self._build_ui()
        self._rebuild_color_strip()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        # 1. Top Connection Bar
        top = ctk.CTkFrame(self, fg_color="#111827", corner_radius=10, border_width=1, border_color="#1E293B")
        top.pack(fill="x", padx=12, pady=(10, 6))

        row1 = ctk.CTkFrame(top, fg_color="transparent")
        row1.pack(fill="x", padx=12, pady=(10, 6))

        ctk.CTkLabel(row1, text="牛客发气球", font=(FONT_UI, 17, "bold"), text_color="#38BDF8").pack(side="left", padx=(0, 14))
        ctk.CTkLabel(row1, text="比赛 ID/链接:", font=(FONT_UI, 12), text_color="#CBD5E1").pack(side="left")
        self.cid_entry = ctk.CTkEntry(
            row1,
            textvariable=self.contest_id_var,
            placeholder_text="如 145170 或牛客比赛链接",
            width=200,
            font=(FONT_MONO, 12),
        )
        self.cid_entry.pack(side="left", padx=(6, 10))

        ctk.CTkLabel(row1, text="轮询:", font=(FONT_UI, 12), text_color="#CBD5E1").pack(side="left")
        ctk.CTkOptionMenu(
            row1,
            variable=self.poll_interval_var,
            values=["5秒", "10秒", "15秒", "30秒", "60秒"],
            width=82,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=(4, 10))

        self.monitor_btn = ctk.CTkButton(
            row1,
            text="▶ 开始监控",
            width=108,
            fg_color="#16A34A",
            hover_color="#15803D",
            font=(FONT_UI, 12, "bold"),
            command=self.toggle_monitoring,
        )
        self.monitor_btn.pack(side="left", padx=4)

        self.fetch_once_btn = ctk.CTkButton(
            row1,
            text="↻ 立即拉取",
            width=96,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=(FONT_UI, 12, "bold"),
            command=self.fetch_once,
        )
        self.fetch_once_btn.pack(side="left", padx=4)

        self.demo_btn = ctk.CTkButton(
            row1,
            text="★ 演示模式",
            width=96,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            font=(FONT_UI, 12, "bold"),
            command=self.load_demo_contest,
        )
        self.demo_btn.pack(side="left", padx=4)

        self.sim_ac_btn = ctk.CTkButton(
            row1,
            text="+ 模拟新AC",
            width=94,
            fg_color="#D97706",
            hover_color="#B45309",
            font=(FONT_UI, 12, "bold"),
            command=self.simulate_incoming_ac,
            state="disabled",
        )
        self.sim_ac_btn.pack(side="left", padx=4)

        self.cookie_btn = ctk.CTkButton(
            row1,
            text="Cookie ✓" if self.cookie_value else "高级/Cookie",
            width=96,
            fg_color="#166534" if self.cookie_value else "#334155",
            hover_color="#15803D" if self.cookie_value else "#475569",
            font=(FONT_UI, 12, "bold" if self.cookie_value else "normal"),
            command=lambda: AdvancedSettingsDialog(self),
        )
        self.cookie_btn.pack(side="right", padx=4)

        self.status_badge = ctk.CTkLabel(
            row1,
            text="● 待机中",
            font=(FONT_UI, 12, "bold"),
            text_color="#94A3B8",
            fg_color="#1E293B",
            corner_radius=6,
            padx=10,
            pady=4,
        )
        self.status_badge.pack(side="right", padx=8)

        # Row 2: School / Prefix Multi-Rule Filter Bar
        row2 = ctk.CTkFrame(top, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(2, 10))

        ctk.CTkLabel(row2, text="学校精确:", font=(FONT_UI, 12), text_color="#CBD5E1").pack(side="left")
        ctk.CTkEntry(
            row2,
            textvariable=self.school_exact_var,
            placeholder_text="如 星辰科技大学",
            width=132,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=(4, 6))

        ctk.CTkLabel(row2, text="学校前缀:", font=(FONT_UI, 12), text_color="#CBD5E1").pack(side="left")
        ctk.CTkEntry(
            row2,
            textvariable=self.school_prefix_var,
            placeholder_text="如 星辰科技",
            width=124,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=(4, 6))

        ctk.CTkLabel(row2, text="队名前缀:", font=(FONT_UI, 12), text_color="#CBD5E1").pack(side="left")
        ctk.CTkEntry(
            row2,
            textvariable=self.user_prefix_var,
            placeholder_text="如 XCKJ_, 2026_",
            width=112,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=(4, 6))

        ctk.CTkSegmentedButton(
            row2,
            values=["OR", "AND"],
            variable=self.match_mode_var,
            width=82,
            font=(FONT_MONO, 11, "bold"),
            command=lambda _: self._on_local_filter_changed(),
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            row2,
            text="应用筛选",
            width=72,
            height=28,
            fg_color="#0EA5E9",
            hover_color="#0284C7",
            font=(FONT_UI, 11, "bold"),
            command=self._on_local_filter_changed,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkCheckBox(
            row2,
            text="含打星",
            variable=self.include_star_var,
            width=66,
            font=(FONT_UI, 12),
            command=self._on_local_filter_changed,
        ).pack(side="left", padx=3)

        ctk.CTkCheckBox(
            row2,
            text="快速检索",
            variable=self.fast_search_var,
            width=78,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=3)

        ctk.CTkCheckBox(
            row2,
            text="封榜透传AC",
            variable=self.freeze_bypass_var,
            width=88,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=3)

        ctk.CTkCheckBox(
            row2,
            text="新球提示音",
            variable=self.sound_enabled_var,
            width=86,
            font=(FONT_UI, 12),
        ).pack(side="left", padx=3)

        # 2. KPI Cards + Contest Title Bar
        kpi_wrap = ctk.CTkFrame(self, fg_color="transparent")
        kpi_wrap.pack(fill="x", padx=12, pady=(2, 6))

        self.kpi_pending = self._make_kpi_card(kpi_wrap, "待发气球 (PENDING)", "0", "#F97316", "#291811")
        self.kpi_delivered = self._make_kpi_card(kpi_wrap, "已发气球 (DELIVERED)", "0", "#22C55E", "#0F261A")
        self.kpi_teams = self._make_kpi_card(kpi_wrap, "匹配队伍 / 总 AC", "0 / 0", "#38BDF8", "#0E2235")
        self.kpi_fb = self._make_kpi_card(kpi_wrap, "首杀气球 (全站 / 校内)", "0 / 0", "#FACC15", "#29220D")

        # Contest info + Balloon Color Palette Strip
        palette_frame = ctk.CTkFrame(self, fg_color="#111827", corner_radius=8, border_width=1, border_color="#1E293B")
        palette_frame.pack(fill="x", padx=12, pady=(0, 6))

        pal_top = ctk.CTkFrame(palette_frame, fg_color="transparent")
        pal_top.pack(fill="x", padx=12, pady=(6, 4))
        ctk.CTkButton(
            pal_top,
            text="气球配色管理",
            width=102,
            height=24,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            font=(FONT_UI, 11, "bold"),
            command=self.open_all_colors_dialog,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkLabel(
            pal_top,
            text="提示：点下方色块改单题，或点右侧按钮批量配色",
            font=(FONT_UI, 11),
            text_color="#94A3B8",
        ).pack(side="right")
        self.contest_info_label = ctk.CTkLabel(
            pal_top,
            text="尚未加载比赛 — 请输入牛客比赛 ID 后点击「立即拉取」或「开始监控」，也可点击「演示模式」立即体验",
            font=(FONT_UI, 12, "bold"),
            text_color="#E2E8F0",
            anchor="w",
        )
        self.contest_info_label.pack(side="left", fill="x", expand=True)

        self.color_strip = ctk.CTkFrame(palette_frame, fg_color="transparent")
        self.color_strip.pack(fill="x", padx=10, pady=(0, 8))

        # 3. Main Workspace (Left Queue Table + Right Stats & Log)
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        body.grid_columnconfigure(0, weight=4)
        body.grid_columnconfigure(1, weight=1, minsize=250)
        body.grid_rowconfigure(0, weight=1)

        # Left Panel: Queue Table
        left = ctk.CTkFrame(body, fg_color="#111827", corner_radius=10, border_width=1, border_color="#1E293B")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        tbl_bar = ctk.CTkFrame(left, fg_color="transparent")
        tbl_bar.pack(fill="x", padx=10, pady=(10, 6))

        ctk.CTkSegmentedButton(
            tbl_bar,
            values=["仅待发", "全部", "仅已发", "仅首杀"],
            variable=self.view_tab_var,
            font=(FONT_UI, 12, "bold"),
            command=lambda _: self._refresh_table(),
        ).pack(side="left")

        self.prob_filter_menu = ctk.CTkOptionMenu(
            tbl_bar,
            variable=self.problem_filter_var,
            values=["全部题目"],
            width=105,
            font=(FONT_UI, 12),
            command=lambda _: self._refresh_table(),
        )
        self.prob_filter_menu.pack(side="left", padx=8)

        ctk.CTkOptionMenu(
            tbl_bar,
            variable=self.sort_mode_var,
            values=["最早待发优先", "最新过题优先", "按题号排序"],
            width=130,
            font=(FONT_UI, 12),
            command=lambda _: self._refresh_table(),
        ).pack(side="left", padx=(0, 8))

        search_entry = ctk.CTkEntry(
            tbl_bar,
            textvariable=self.search_var,
            placeholder_text="搜索队伍/学校/座位...",
            width=190,
            font=(FONT_UI, 12),
        )
        search_entry.pack(side="right")
        self.search_var.trace_add("write", lambda *_: self._refresh_table())

        # Bottom Action Bar packed FIRST (side="bottom") so 8 action buttons NEVER clip off!
        actions = ctk.CTkFrame(left, fg_color="transparent")
        actions.pack(side="bottom", fill="x", padx=10, pady=(6, 10))
        self._actions_bar = actions

        ctk.CTkButton(
            actions,
            text="✓ 标记已发 (Space)",
            width=142,
            height=34,
            fg_color="#16A34A",
            hover_color="#15803D",
            font=(FONT_UI, 12, "bold"),
            command=self.mark_selected_delivered,
        ).pack(side="left", padx=(0, 5))

        ctk.CTkButton(
            actions,
            text="↺ 撤销",
            width=66,
            height=34,
            fg_color="#475569",
            hover_color="#64748B",
            font=(FONT_UI, 11),
            command=self.mark_selected_pending,
        ).pack(side="left", padx=(0, 5))

        ctk.CTkButton(
            actions,
            text="全部已发",
            width=76,
            height=34,
            fg_color="#0F766E",
            hover_color="#115E59",
            font=(FONT_UI, 11),
            command=self.mark_all_delivered,
        ).pack(side="left", padx=(0, 5))

        ctk.CTkButton(
            actions,
            text="导出CSV",
            width=68,
            height=34,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self.export_csv_dialog,
        ).pack(side="right", padx=2)

        ctk.CTkButton(
            actions,
            text="打印待发单",
            width=82,
            height=34,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=(FONT_UI, 11),
            command=self.export_print_dialog,
        ).pack(side="right", padx=2)

        ctk.CTkButton(
            actions,
            text="导入CSV",
            width=66,
            height=34,
            fg_color="#1E293B",
            hover_color="#334155",
            font=(FONT_UI, 11),
            command=self.import_seat_csv_dialog,
        ).pack(side="right", padx=2)

        ctk.CTkButton(
            actions,
            text="编辑座位表",
            width=82,
            height=34,
            fg_color="#0284C7",
            hover_color="#0369A1",
            font=(FONT_UI, 11, "bold"),
            command=self.open_seat_editor_dialog,
        ).pack(side="right", padx=2)

        ctk.CTkButton(
            actions,
            text="修改配色",
            width=74,
            height=34,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            font=(FONT_UI, 11, "bold"),
            command=self.open_all_colors_dialog,
        ).pack(side="right", padx=2)

        # Styled dark ttk.Treeview
        tree_wrap = ctk.CTkFrame(left, fg_color="#0F172A", corner_radius=6)
        tree_wrap.pack(fill="both", expand=True, padx=10, pady=4)

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Balloon.Treeview",
            background="#0F172A",
            foreground="#F1F5F9",
            fieldbackground="#0F172A",
            rowheight=32,
            font=(FONT_UI, 10),
            borderwidth=0,
        )
        style.configure(
            "Balloon.Treeview.Heading",
            background="#1E293B",
            foreground="#E2E8F0",
            font=(FONT_UI, 10, "bold"),
            relief="flat",
            padding=(6, 6),
        )
        style.map(
            "Balloon.Treeview",
            background=[("selected", "#1D4ED8")],
            foreground=[("selected", "#FFFFFF")],
        )

        columns = ("status", "prob", "color", "fb", "team", "school", "seat", "elapsed", "ac_time", "sub_id")
        self.tree = ttk.Treeview(tree_wrap, columns=columns, show="headings", style="Balloon.Treeview", selectmode="extended")
        headings = [
            ("status", "状态", 70, "center"),
            ("prob", "题号", 50, "center"),
            ("color", "气球颜色", 86, "center"),
            ("fb", "首杀标记", 162, "center"),
            ("team", "队伍 / 选手名", 172, "w"),
            ("school", "学校", 148, "w"),
            ("seat", "座位 / 机房", 86, "center"),
            ("elapsed", "赛时用时", 76, "center"),
            ("ac_time", "过题时间", 78, "center"),
            ("sub_id", "提交ID", 82, "center"),
        ]
        for col, text, w, anchor in headings:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, minwidth=46, anchor=anchor)

        self.tree.tag_configure("pending", background="#131F35", foreground="#F8FAFC")
        self.tree.tag_configure("fb_pending", background="#2B210B", foreground="#FEF08A")
        self.tree.tag_configure("delivered", background="#0D1524", foreground="#64748B")

        yscroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _: self.mark_selected_delivered())
        self.tree.bind("<Button-1>", lambda _: self.tree.focus_set())
        self.tree.bind("<Button-3>", self._on_tree_right_click)

        # Right Panel: Per-problem balloon summary + live log (grid-managed so log_box NEVER collapses!)
        right = ctk.CTkFrame(body, fg_color="#111827", corner_radius=10, border_width=1, border_color="#1E293B")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=3, minsize=120)
        right.grid_rowconfigure(3, weight=2, minsize=110)

        ctk.CTkLabel(right, text="各题气球充气统计", font=(FONT_UI, 13, "bold"), text_color="#E2E8F0").grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4)
        )
        self.prob_stats_frame = ctk.CTkScrollableFrame(right, height=160, fg_color="#0F172A", corner_radius=8)
        self.prob_stats_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 6))

        ctk.CTkLabel(right, text="实时监控日志", font=(FONT_UI, 13, "bold"), text_color="#E2E8F0").grid(
            row=2, column=0, sticky="w", padx=12, pady=(2, 4)
        )
        self.log_box = ctk.CTkTextbox(right, height=120, fg_color="#0F172A", font=(FONT_MONO, 10), text_color="#CBD5E1")
        self.log_box.grid(row=3, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.log_box.configure(state="disabled")

        self.append_log("牛客发气球工具已就绪。支持按学校精确/前缀、队名前缀实时追踪 AC 并按 (选手, 题目) 严格去重。")

    def _make_kpi_card(self, parent: tk.Misc, title: str, initial: str, accent: str, bg: str) -> ctk.CTkLabel:
        card = ctk.CTkFrame(parent, fg_color=bg, corner_radius=8, border_width=1, border_color=accent)
        card.pack(side="left", fill="x", expand=True, padx=4)
        ctk.CTkLabel(card, text=title, font=(FONT_UI, 10), text_color="#CBD5E1").pack(anchor="w", padx=10, pady=(5, 0))
        val_lbl = ctk.CTkLabel(card, text=initial, font=(FONT_MONO, 19, "bold"), text_color=accent)
        val_lbl.pack(anchor="w", padx=10, pady=(0, 5))
        return val_lbl

    def _bind_shortcuts(self) -> None:
        self.bind("<space>", self._on_space_key)
        self.bind("<Return>", self._on_enter_key)
        self.bind("<F5>", lambda _: self.fetch_once())

    def _is_interactive_focus(self, w: Any) -> bool:
        if w is self.tree:
            return False
        if isinstance(w, (tk.Entry, tk.Text, tk.Button)):
            return bool(w.winfo_ismapped())
        cur = w
        for _ in range(3):
            if isinstance(cur, (ctk.CTkEntry, ctk.CTkTextbox, ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkOptionMenu, ctk.CTkSegmentedButton)):
                return True
            cur = getattr(cur, "master", None)
            if cur is None:
                break
        return False

    def _on_space_key(self, event: tk.Event) -> None:
        if self._is_interactive_focus(event.widget):
            return
        self.mark_selected_delivered()

    def _on_enter_key(self, event: tk.Event) -> None:
        if self._is_interactive_focus(event.widget):
            return
        self.mark_selected_delivered()

    def build_filter_config(self) -> FilterConfig:
        return FilterConfig(
            school_exact=parse_rule_tokens(self.school_exact_var.get()),
            school_prefix=parse_rule_tokens(self.school_prefix_var.get()),
            school_contains=parse_rule_tokens(self.school_contains_raw),
            username_prefix=parse_rule_tokens(self.user_prefix_var.get()),
            username_contains=parse_rule_tokens(self.user_contains_raw),
            match_mode=self.match_mode_var.get().upper(),
            case_insensitive=self.case_insensitive,
            include_star=bool(self.include_star_var.get()),
            exclude_violation=self.exclude_violation,
        )

    def _refresh_cookie_btn_style(self) -> None:
        if hasattr(self, "cookie_btn"):
            if self.cookie_value:
                self.cookie_btn.configure(text="Cookie ✓", fg_color="#166534", hover_color="#15803D", font=(FONT_UI, 12, "bold"))
            else:
                self.cookie_btn.configure(text="高级/Cookie", fg_color="#334155", hover_color="#475569", font=(FONT_UI, 12))

    def save_user_settings(self, force: bool = False) -> None:
        # Even in demo_mode, NEVER drop the user's Cookie / colors / seats!
        # Only protect contest_id from being overwritten with demo 999999.
        prev = self.store.load_settings()
        cid_val = self.contest_id_var.get().strip()
        if (self.demo_mode and not force) or cid_val == "999999":
            cid_val = str(prev.get("contest_id") or "")
        self.store.save_settings(
            {
                "contest_id": cid_val,
                "school_exact": self.school_exact_var.get().strip(),
                "school_prefix": self.school_prefix_var.get().strip(),
                "user_prefix": self.user_prefix_var.get().strip(),
                "school_contains": self.school_contains_raw,
                "user_contains": self.user_contains_raw,
                "match_mode": self.match_mode_var.get(),
                "poll_interval": self.poll_interval_var.get(),
                "include_star": bool(self.include_star_var.get()),
                "fast_search": bool(self.fast_search_var.get()),
                "freeze_bypass": bool(self.freeze_bypass_var.get()),
                "sound_enabled": bool(self.sound_enabled_var.get()),
                "only_contest_rank": self.only_contest_rank,
                "case_insensitive": self.case_insensitive,
                "exclude_violation": self.exclude_violation,
                "cookie": self.cookie_value,
                "default_colors": self.default_colors,
                "default_seats": self.default_seats,
            }
        )

    def _poll_seconds(self) -> int:
        raw = self.poll_interval_var.get().replace("秒", "").strip()
        try:
            return max(5, int(raw))
        except ValueError:
            return 10

    def append_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {tk_safe_text(msg)}\n"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _set_status(self, text: str, color: str) -> None:
        self.status_badge.configure(text=tk_safe_text(text), text_color=color)

    def load_demo_contest(self) -> None:
        self.stop_monitoring()
        self.demo_mode = True
        snap = build_demo_contest_snapshot()
        self.raw_snapshot = snap
        self.current_contest_id = snap.meta.contest_id
        self.contest_state = self.store.load_contest_state(snap.meta.contest_id)
        # Pre-populate realistic demo seat numbers if none loaded
        if not self.contest_state["seats"]:
            for i, t in enumerate(snap.teams, start=1):
                room = "A301" if i <= 12 else "A302"
                self.contest_state["seats"][str(t.uid)] = f"{room}-{(i - 1) % 12 + 1:02d}"
        # Mark older pre-freeze ACs as delivered on very first demo launch so pending queue looks realistic
        if not self.contest_state["delivered"]:
            cutoff = snap.meta.begin_time_ms + 200 * 60_000
            for t in snap.teams:
                for pid, sc in t.scores.items():
                    if sc.accepted and sc.accepted_time_ms < cutoff:
                        self.contest_state["delivered"][f"{t.uid}:{pid}"] = sc.accepted_time_ms + 90_000
        self.known_keys = set()
        self._baseline_loaded = False
        self.sim_ac_btn.configure(state="normal")
        self._recompute_from_snapshot(notify_new=False)
        self._set_status("★ 演示模式", "#C084FC")
        self.append_log("已加载演示赛数据（不会覆盖你的真实比赛 ID；可点击「+ 模拟新AC」体验实时到球响铃）。")

    def simulate_incoming_ac(self) -> None:
        if not self.demo_mode or self.raw_snapshot is None:
            return
        candidates: list[tuple[Any, Any]] = []
        for team in self.raw_snapshot.teams:
            for prob in self.raw_snapshot.problems:
                sc = team.scores.get(prob.problem_id)
                if sc is None or not sc.accepted:
                    candidates.append((team, prob))
        if not candidates:
            messagebox.showinfo("提示", "演示赛中所有题目都已全部 AC！")
            return
        team, prob = random.choice(candidates)
        now_ms = int(time.time() * 1000)
        sc = team.scores.get(prob.problem_id) or ProblemScore(problem_id=prob.problem_id, problem_index=prob.index)
        already_solved_by_any = any(
            t.scores.get(prob.problem_id) and t.scores[prob.problem_id].accepted for t in self.raw_snapshot.teams
        )
        sc.submitted = True
        sc.accepted = True
        sc.accepted_time_ms = now_ms
        sc.first_blood = not already_solved_by_any
        sc.submission_id = random.randint(9200000, 9999999)
        team.scores[prob.problem_id] = sc
        team.accepted_count += 1
        self._recompute_from_snapshot(notify_new=True)

    def toggle_monitoring(self) -> None:
        if self.monitoring:
            self.stop_monitoring()
        else:
            self.start_monitoring()

    def start_monitoring(self) -> None:
        try:
            cid = parse_contest_id(self.contest_id_var.get())
        except NowcoderAPIError as exc:
            messagebox.showwarning("参数检查", str(exc))
            return
        if cid == 999999:
            messagebox.showwarning("提示", "999999 是内置演示赛编号，请先输入真实的牛客比赛 ID（例如 145170）！")
            return
        self.demo_mode = False
        self.sim_ac_btn.configure(state="disabled")
        self.monitoring = True
        self.monitor_btn.configure(text="■ 停止监控", fg_color="#DC2626", hover_color="#B91C1C")
        self._set_status("● 监控中", "#22C55E")
        self.save_user_settings()
        self.append_log(f"开启自动监控，每 {self._poll_seconds()} 秒轮询一次牛客接口。")
        self.fetch_once()

    def stop_monitoring(self) -> None:
        self.monitoring = False
        self._cancel_event.set()
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        self.monitor_btn.configure(text="▶ 开始监控", fg_color="#16A34A", hover_color="#15803D")
        if not self.demo_mode:
            self._set_status("● 已停止", "#94A3B8")

    def _schedule_next_poll(self) -> None:
        if not self.monitoring:
            return
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
        self._poll_after_id = self.after(self._poll_seconds() * 1000, self.fetch_once)

    def fetch_once(self) -> None:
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
        self.sim_ac_btn.configure(state="disabled")
        self.save_user_settings()
        self.fetching = True
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self.fetch_once_btn.configure(state="disabled")
        self._set_status("● 正在拉取...", "#38BDF8")

        cfg = self.build_filter_config()
        fast_search = bool(self.fast_search_var.get())
        freeze_bypass = bool(self.freeze_bypass_var.get())
        cookie = self.cookie_value
        only_contest = self.only_contest_rank

        def _worker() -> None:
            client = NowcoderClient(cookie=cookie)
            try:
                snap = client.fetch_rank_snapshot(
                    contest_id=cid,
                    filter_cfg=cfg if fast_search else None,
                    fast_search=fast_search,
                    only_contest_rank=only_contest,
                    progress_cb=lambda msg: self.after(0, lambda m=msg: self._set_status(f"● {m}", "#38BDF8")),
                    cancel_event=cancel_ev,
                )
                # Admin enhancements verified on live Nowcoder contests:
                # 1) When freeze_bypass=True & Cookie is set, merge real AC verdicts from admin
                #    balloon tracker & status-list even while real-time-rank-data is FROZEN!
                # 2) Enrich missing school fields from participants/list (via subjectId, 180s cached)
                # 3) Sync balloons already marked sent on official tracker
                official_sent: set[str] = set()
                merged_frozen = 0
                if cookie and not cancel_ev.is_set():
                    if freeze_bypass:
                        merged_frozen, official_sent = client.merge_frozen_acs_from_admin_apis(
                            cid,
                            snap,
                            only_contest_rank=only_contest,
                            filter_cfg=cfg,
                            cancel_event=cancel_ev,
                        )
                    else:
                        client.enrich_teams_with_admin_participants(cid, snap.teams)
                        official_sent = client.fetch_official_balloon_sent_keys(cid, cancel_event=cancel_ev)
                self.after(
                    0,
                    lambda s=snap, c=cid, osent=official_sent, mf=merged_frozen, cev=cancel_ev: self._on_fetch_success(
                        s, c, osent, mf, cev
                    ),
                )
            except Exception as exc:
                err_msg = str(exc)
                self.after(0, lambda m=err_msg, cev=cancel_ev: self._on_fetch_error(m, cev))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_fetch_success(
        self,
        snapshot: ContestSnapshot,
        contest_id: int,
        official_sent: set[str] | None = None,
        merged_frozen: int = 0,
        cancel_ev: threading.Event | None = None,
    ) -> None:
        self.fetching = False
        self.fetch_once_btn.configure(state="normal")
        if (cancel_ev is not None and cancel_ev.is_set()) or self.demo_mode:
            return
        switched = self.current_contest_id != contest_id
        if switched:
            self.current_contest_id = contest_id
            loaded_st = self.store.load_contest_state(contest_id)
            # Carry over user's pre-configured default colors/seats if this contest has none yet
            if self.default_colors:
                merged_c = dict(self.default_colors)
                merged_c.update(loaded_st.get("colors") or {})
                loaded_st["colors"] = merged_c
            if self.default_seats:
                merged_s = dict(self.default_seats)
                merged_s.update(loaded_st.get("seats") or {})
                loaded_st["seats"] = merged_s
            self.contest_state = loaded_st
            self.known_keys = set()
            self._baseline_loaded = False
        if merged_frozen > 0:
            self.append_log(f"封榜透传生效：从管理员后台接口补充了 {merged_frozen} 条封榜期真实 AC！")
        if official_sent:
            now_ms = int(time.time() * 1000)
            synced = 0
            for k in official_sent:
                if k not in self.contest_state["delivered"]:
                    self.contest_state["delivered"][k] = now_ms
                    synced += 1
            if synced:
                self._persist_state()
                self.append_log(f"已从牛客后台发气球记录同步 {synced} 个已发状态。")
        self.raw_snapshot = snapshot
        self._recompute_from_snapshot(notify_new=not switched)
        self.tree.focus_set()
        ts = datetime.now().strftime("%H:%M:%S")
        if self.monitoring:
            self._set_status(f"● 监控中 ({ts})", "#22C55E")
            self._schedule_next_poll()
        else:
            self._set_status(f"● 同步完成 ({ts})", "#38BDF8")

    def _on_fetch_error(self, message: str, cancel_ev: threading.Event | None = None) -> None:
        self.fetching = False
        self.fetch_once_btn.configure(state="normal")
        if (cancel_ev is not None and cancel_ev.is_set()) or ("已取消" in message):
            return
        safe_msg = tk_safe_text(message)
        self._set_status("● 拉取异常", "#EF4444")
        self.append_log(f"拉取失败：{safe_msg}")
        if self.monitoring:
            self._schedule_next_poll()
        else:
            messagebox.showerror("拉取牛客数据失败", safe_msg)

    def _on_local_filter_changed(self) -> None:
        self.save_user_settings()
        if self.raw_snapshot is not None:
            self._recompute_from_snapshot(notify_new=False)
            self.append_log(f"已应用筛选条件：{self.build_filter_config().summary_text()}")

    def _recompute_from_snapshot(self, notify_new: bool) -> None:
        if self.raw_snapshot is None:
            return
        cfg = self.build_filter_config()
        matched_teams = filter_teams(self.raw_snapshot.teams, cfg)
        filtered = ContestSnapshot(
            meta=self.raw_snapshot.meta,
            problems=self.raw_snapshot.problems,
            teams=matched_teams,
            submissions=self.raw_snapshot.submissions,
            fetched_at_ms=self.raw_snapshot.fetched_at_ms,
            filter_summary=cfg.summary_text(),
        )
        self.filtered_snapshot = filtered

        tasks, color_map = build_balloon_tasks(
            filtered,
            delivered_map=self.contest_state["delivered"],
            color_overrides=self.contest_state["colors"],
            seat_map=self.contest_state["seats"],
        )

        new_pending: list[BalloonTask] = []
        if notify_new and self._baseline_loaded:
            for t in tasks:
                if t.key not in self.known_keys and not t.delivered:
                    new_pending.append(t)

        self.tasks = tasks
        self.task_by_key = {t.key: t for t in tasks}
        self.color_map = color_map
        self.known_keys.update(t.key for t in tasks)
        self._baseline_loaded = True

        # Update problem filter menu
        prob_values = ["全部题目"] + [p.index for p in filtered.problems]
        self.prob_filter_menu.configure(values=prob_values)
        if self.problem_filter_var.get() not in prob_values:
            self.problem_filter_var.set("全部题目")

        title = tk_safe_text(filtered.meta.title or f"牛客比赛 #{filtered.meta.contest_id}")
        self.contest_info_label.configure(
            text=f"{title} (#{filtered.meta.contest_id})  |  筛选：{tk_safe_text(filtered.filter_summary)}"
        )

        self._rebuild_color_strip()
        self._refresh_kpis_and_stats()
        self._refresh_table()

        if new_pending:
            has_fb = any(t.global_first_blood or t.filtered_first_blood for t in new_pending)
            if self.sound_enabled_var.get():
                _play_alert_sound(is_first_blood=has_fb)
            for t in new_pending:
                fb_txt = " [首杀!]" if (t.global_first_blood or t.filtered_first_blood) else ""
                seat_txt = f" 座位:{t.seat}" if t.seat else ""
                self.append_log(
                    f"新气球任务! [{t.problem_index}·{t.balloon_color_name}]{fb_txt} "
                    f"{t.user_name} ({t.school or '未填学校'}){seat_txt}"
                )

    def _rebuild_color_strip(self) -> None:
        for w in self.color_strip.winfo_children():
            w.destroy()
        items: list[tuple[str, str, str, int, int]] = []
        if self.filtered_snapshot is not None and self.filtered_snapshot.problems:
            for p in self.filtered_snapshot.problems:
                cname, chex = self.color_map.get(p.index, ("气球", "#38BDF8"))
                pend = sum(1 for t in self.tasks if t.problem_index == p.index and not t.delivered)
                tot = sum(1 for t in self.tasks if t.problem_index == p.index)
                items.append((p.index, cname, chex, pend, tot))
        else:
            # Show 13 default/saved A-M balloon color chips even before loading contest!
            indices = [chr(ord("A") + i) for i in range(13)]
            for k in self.contest_state.get("colors", {}).keys():
                if k not in indices:
                    indices.append(k)
            for pos, pidx in enumerate(indices):
                ov = self.contest_state.get("colors", {}).get(pidx)
                if ov and len(ov) == 2:
                    cname, chex = str(ov[0]), str(ov[1])
                else:
                    cname, chex = default_balloon_for_index(pos)
                items.append((pidx, cname, chex, 0, 0))

        # Wrap neatly into 2 balanced rows when > 9 problems (e.g. 13 problems -> 7 + 6) so L/M never clip!
        max_per_row = 7 if len(items) > 9 else max(1, len(items))
        for i, (pidx, cname, chex, pend, tot) in enumerate(items):
            r_i, c_i = divmod(i, max_per_row)
            label = f"{pidx}·{cname} ({pend}/{tot})" if self.filtered_snapshot is not None else f"{pidx}·{cname}"
            btn = ctk.CTkButton(
                self.color_strip,
                text=label,
                height=26,
                width=102 if len(items) > 9 else 94,
                corner_radius=6,
                fg_color=chex,
                hover_color=chex,
                text_color=_contrast_fg(chex),
                font=(FONT_UI, 11, "bold"),
                command=lambda x=pidx: self._open_color_editor(x),
            )
            btn.grid(row=r_i, column=c_i, padx=3, pady=2, sticky="w")

    def _open_color_editor(self, problem_index: str) -> None:
        ov = self.contest_state.get("colors", {}).get(problem_index)
        if ov and len(ov) == 2:
            cname, chex = str(ov[0]), str(ov[1])
        elif problem_index in self.color_map:
            cname, chex = self.color_map[problem_index]
        else:
            pos = ord(problem_index[0].upper()) - ord("A") if problem_index and problem_index[0].isalpha() else 0
            cname, chex = default_balloon_for_index(max(0, pos))

        def _on_save(new_name: str, new_hex: str) -> None:
            self.contest_state["colors"][problem_index] = [new_name, new_hex]
            if not self.demo_mode:
                self.default_colors[problem_index] = [new_name, new_hex]
                self.save_user_settings()
            if self.current_contest_id is not None:
                self.store.save_contest_state(self.current_contest_id, self.contest_state)
            if self.raw_snapshot is not None:
                self._recompute_from_snapshot(notify_new=False)
            else:
                self._rebuild_color_strip()
            self.append_log(f"已修改题目 {problem_index} 气球颜色为：{new_name} ({new_hex})")

        BalloonColorDialog(self, problem_index, cname, chex, _on_save)

    def open_all_colors_dialog(self) -> None:
        AllBalloonColorsDialog(self)

    def open_seat_editor_dialog(self) -> None:
        SeatEditorDialog(self)

    def _on_tree_right_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        task = self.task_by_key.get(iid)
        if task is None:
            return
        menu = tk.Menu(self, tearoff=0, bg="#1E293B", fg="#F8FAFC", activebackground="#2563EB", activeforeground="#FFFFFF")
        if task.delivered:
            menu.add_command(label="↺ 撤销已发（放回待发）", command=self.mark_selected_pending)
        else:
            menu.add_command(label="✓ 标记为已发", command=self.mark_selected_delivered)
        menu.add_separator()
        menu.add_command(label=f"✎ 手动修改「{tk_safe_text(task.user_name)}」座位...", command=lambda t=task: self._quick_edit_team_seat(t))
        menu.add_command(label=f"◆ 修改题目 {task.problem_index} 气球颜色...", command=lambda p=task.problem_index: self._open_color_editor(p))
        menu.add_separator()
        menu.add_command(label="打开完整座位表管理器...", command=self.open_seat_editor_dialog)
        menu.add_command(label="打开批量气球配色管理器...", command=self.open_all_colors_dialog)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _quick_edit_team_seat(self, task: BalloonTask) -> None:
        cur = task.seat or ""
        val = simpledialog.askstring(
            "手动修改座位号",
            f"队伍：{tk_safe_text(task.user_name)} (UID: {task.uid})\n请输入新的座位 / 机房号（留空则清除）：",
            initialvalue=cur,
            parent=self,
        )
        if val is None:
            return
        seat = val.strip()
        if seat:
            self.contest_state["seats"][task.user_name] = seat
            self.contest_state["seats"][str(task.uid)] = seat
            if not self.demo_mode:
                self.default_seats[task.user_name] = seat
            self.append_log(f"已手动设置「{task.user_name}」座位为：{seat}")
        else:
            self.contest_state["seats"].pop(task.user_name, None)
            self.contest_state["seats"].pop(str(task.uid), None)
            if not self.demo_mode:
                self.default_seats.pop(task.user_name, None)
            self.append_log(f"已清除「{task.user_name}」座位标记。")
        self._persist_state()
        if not self.demo_mode:
            self.save_user_settings()
        self._recompute_from_snapshot(notify_new=False)

    def _refresh_kpis_and_stats(self) -> None:
        pending_cnt = sum(1 for t in self.tasks if not t.delivered)
        delivered_cnt = sum(1 for t in self.tasks if t.delivered)
        team_cnt = len(self.filtered_snapshot.teams) if self.filtered_snapshot else 0
        global_fb = sum(1 for t in self.tasks if t.global_first_blood)
        school_fb = sum(1 for t in self.tasks if t.filtered_first_blood)

        self.kpi_pending.configure(text=str(pending_cnt))
        self.kpi_delivered.configure(text=str(delivered_cnt))
        self.kpi_teams.configure(text=f"{team_cnt} / {len(self.tasks)}")
        self.kpi_fb.configure(text=f"{global_fb} / {school_fb}")

        # Rebuild right-side per-problem summary
        for w in self.prob_stats_frame.winfo_children():
            w.destroy()
        if not self.filtered_snapshot:
            return
        for p in self.filtered_snapshot.problems:
            cname, chex = self.color_map.get(p.index, ("气球", "#38BDF8"))
            pend = sum(1 for t in self.tasks if t.problem_index == p.index and not t.delivered)
            done = sum(1 for t in self.tasks if t.problem_index == p.index and t.delivered)
            row = ctk.CTkFrame(self.prob_stats_frame, fg_color="#162033", corner_radius=6)
            row.pack(fill="x", padx=4, pady=3)
            swatch = ctk.CTkLabel(
                row,
                text=p.index,
                width=28,
                height=24,
                fg_color=chex,
                text_color=_contrast_fg(chex),
                corner_radius=5,
                font=(FONT_MONO, 11, "bold"),
            )
            swatch.pack(side="left", padx=6, pady=5)
            lbl_c = ctk.CTkLabel(row, text=cname, font=(FONT_UI, 11, "bold"), text_color="#E2E8F0")
            lbl_c.pack(side="left", padx=4)
            lbl_n = ctk.CTkLabel(
                row,
                text=f"待发 {pend}  |  已发 {done}",
                font=(FONT_MONO, 11),
                text_color="#F97316" if pend > 0 else "#64748B",
            )
            lbl_n.pack(side="right", padx=8)
            for clickable in (row, swatch, lbl_c):
                clickable.bind("<Button-1>", lambda _e, pidx=p.index: self._open_color_editor(pidx))
                clickable.configure(cursor="hand2")

    def _visible_tasks(self) -> list[BalloonTask]:
        view = self.view_tab_var.get()
        pfilt = self.problem_filter_var.get()
        kw = self.search_var.get().strip().lower()

        res: list[BalloonTask] = []
        for t in self.tasks:
            if view == "仅待发" and t.delivered:
                continue
            if view == "仅已发" and not t.delivered:
                continue
            if view == "仅首杀" and not (t.global_first_blood or t.filtered_first_blood):
                continue
            if pfilt != "全部题目" and t.problem_index != pfilt:
                continue
            if kw:
                hay = f"{t.user_name} {t.school} {t.seat} {t.problem_index} {t.balloon_color_name}".lower()
                if kw not in hay:
                    continue
            res.append(t)

        sort_mode = self.sort_mode_var.get()
        if sort_mode == "最新过题优先":
            res.sort(key=lambda t: (t.delivered, -(t.accepted_time_ms or 0), t.problem_index))
        elif sort_mode == "按题号排序":
            res.sort(key=lambda t: (t.delivered, t.problem_index, t.accepted_time_ms or 0))
        else:
            res.sort(key=lambda t: (t.delivered, t.accepted_time_ms or 10**18, t.problem_index))
        return res

    def _refresh_table(self) -> None:
        selected = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())

        for t in self._visible_tasks():
            status_str = "✓ 已发" if t.delivered else "● 待发"
            fb_parts = []
            if t.global_first_blood:
                fb_parts.append("★全站")
            if t.filtered_first_blood:
                fb_parts.append("♦校内")
            fb_str = " ".join(fb_parts) if fb_parts else "-"
            ac_clock = datetime.fromtimestamp(t.accepted_time_ms / 1000).strftime("%H:%M:%S") if t.accepted_time_ms > 0 else "-"
            star_tag = " [打星]" if t.participation_type.upper() in ("STAR", "UNOFFICIAL") else ""

            if t.delivered:
                tag = "delivered"
            elif t.global_first_blood or t.filtered_first_blood:
                tag = "fb_pending"
            else:
                tag = "pending"

            self.tree.insert(
                "",
                "end",
                iid=t.key,
                values=(
                    status_str,
                    tk_safe_text(t.problem_index),
                    tk_safe_text(f"{t.balloon_color_name}"),
                    fb_str,
                    tk_safe_text(t.user_name + star_tag),
                    tk_safe_text(t.school or "-"),
                    tk_safe_text(t.seat or "-"),
                    format_elapsed(t.elapsed_ms),
                    ac_clock,
                    str(t.submission_id or "-"),
                ),
                tags=(tag,),
            )

        restorable = [iid for iid in selected if self.tree.exists(iid)]
        if restorable:
            self.tree.selection_set(restorable)

    def _persist_state(self) -> None:
        if self.current_contest_id is not None:
            self.store.save_contest_state(self.current_contest_id, self.contest_state)

    def mark_selected_delivered(self) -> None:
        keys = list(self.tree.selection())
        if not keys:
            # Convenience: if nothing selected and in pending view, select first pending row
            children = self.tree.get_children()
            if children:
                keys = [children[0]]
            else:
                return
        now_ms = int(time.time() * 1000)
        changed = 0
        for key in keys:
            t = self.task_by_key.get(key)
            if t and not t.delivered:
                self.contest_state["delivered"][key] = now_ms
                t.delivered = True
                t.delivered_at_ms = now_ms
                changed += 1
        if changed:
            self._persist_state()
            self._rebuild_color_strip()
            self._refresh_kpis_and_stats()
            self._refresh_table()
            self.append_log(f"已标记 {changed} 个气球为【已发】。")

    def mark_selected_pending(self) -> None:
        keys = list(self.tree.selection())
        if not keys:
            return
        changed = 0
        for key in keys:
            t = self.task_by_key.get(key)
            if t and t.delivered:
                self.contest_state["delivered"].pop(key, None)
                t.delivered = False
                t.delivered_at_ms = None
                changed += 1
        if changed:
            self._persist_state()
            self._rebuild_color_strip()
            self._refresh_kpis_and_stats()
            self._refresh_table()
            self.append_log(f"已撤销 {changed} 个气球回【待发】队列。")

    def mark_all_delivered(self) -> None:
        pending = [t for t in self.tasks if not t.delivered]
        if not pending:
            return
        if not messagebox.askyesno("批量确认", f"确定将当前全部 {len(pending)} 个待发气球一次性标记为已发吗？"):
            return
        now_ms = int(time.time() * 1000)
        for t in pending:
            self.contest_state["delivered"][t.key] = now_ms
            t.delivered = True
            t.delivered_at_ms = now_ms
        self._persist_state()
        self._rebuild_color_strip()
        self._refresh_kpis_and_stats()
        self._refresh_table()
        self.append_log(f"已批量标记全部 {len(pending)} 个待发气球为【已发】。")

    def import_seat_csv_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="选择座位表 CSV 文件（列：队伍名或UID, 座位/机房）",
            filetypes=[("CSV 表格", "*.csv"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            seats = load_seat_csv(path)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc))
            return
        self.contest_state["seats"].update(seats)
        if not self.demo_mode:
            self.default_seats.update(seats)
            self.save_user_settings()
        self._persist_state()
        self._recompute_from_snapshot(notify_new=False)
        self.append_log(f"已导入座位映射 {len(seats)} 条。")

    def export_csv_dialog(self) -> None:
        if not self.tasks:
            messagebox.showinfo("提示", "当前没有可导出的气球记录。")
            return
        cid = self.current_contest_id or 0
        path = filedialog.asksaveasfilename(
            title="导出发气球记录 CSV",
            defaultextension=".csv",
            initialfile=f"nowcoder_balloons_{cid}.csv",
            filetypes=[("CSV 表格", "*.csv")],
        )
        if not path:
            return
        export_tasks_csv(self.tasks, path)
        self.append_log(f"已导出 CSV 记录至：{path}")
        messagebox.showinfo("导出成功", f"已导出 {len(self.tasks)} 条记录到：\n{path}")

    def export_print_dialog(self) -> None:
        if self.filtered_snapshot is None:
            messagebox.showinfo("提示", "请先加载比赛数据。")
            return
        cid = self.current_contest_id or 0
        path = filedialog.asksaveasfilename(
            title="导出待发气球打印单 (HTML)",
            defaultextension=".html",
            initialfile=f"pending_balloons_{cid}.html",
            filetypes=[("HTML 打印单", "*.html")],
        )
        if not path:
            return
        export_pending_print_sheet(self.tasks, self.filtered_snapshot.meta, self.filtered_snapshot.filter_summary, path)
        self.append_log(f"已导出待发气球打印单至：{path}")
        messagebox.showinfo("导出成功", f"待发气球打印单已生成，可用浏览器打开直接打印：\n{path}")

    def _on_close(self) -> None:
        self.stop_monitoring()
        self.save_user_settings()
        self.destroy()
