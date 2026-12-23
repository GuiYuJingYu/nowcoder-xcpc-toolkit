from __future__ import annotations

import json
import math
import random
import re
import sys
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
except ImportError:
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]


def get_app_root() -> Path:
    """Return portable root directory (works in both source Python and PyInstaller frozen .exe)."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "logos").exists() or (exe_dir / "data").exists():
            return exe_dir
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return exe_dir
    return Path(__file__).resolve().parent.parent


def get_writable_data_dir() -> Path:
    """Return writable data/ directory next to the .exe (when frozen) or project root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return Path(__file__).resolve().parent.parent / "data"


ROOT_DIR = get_app_root()
BRAND_DIR = ROOT_DIR / "logos" / "brand"
ROSTER_PATH = ROOT_DIR / "data" / "roster.json"

DEFAULT_CONTEST_TITLE = "大学生程序设计竞赛"
DEFAULT_CONTEST_SUBTITLE = "ICPC / CCPC Style Contest"
DEFAULT_DATE_VENUE = ""


# ---------------------------------------------------------------------------
# Optional Local Roster & Fuzzy Team-Member Matcher (data/roster.json)
# ---------------------------------------------------------------------------

def _norm_key(name: str) -> str:
    s = (name or "").strip()
    # Strip common leading school tag like 【XX】 / [XX] and trailing (XX队)
    s = re.sub(r"^[【\[][^】\]]{1,8}[】\]]\s*", "", s)
    s = re.sub(r"[（\(][^）\)]{1,12}队[）\)]", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[\s·•\.\-_—，,。:：!！?？]+", "", s)
    return s.lower()


def clean_ceremony_team_name(raw_name: str) -> str:
    """Clean optional leading 【Tag】 / [Tag] prefix for clean big-screen award display."""
    s = (raw_name or "").strip()
    cleaned = re.sub(r"^[【\[][^】\]]{1,8}[】\]]\s*", "", s).strip()
    return cleaned or s


class TeamRosterMatcher:
    """Loads optional local contest roster (data/roster.json) for automatic ceremony member enrichment."""

    def __init__(self, roster_path: Path = ROSTER_PATH) -> None:
        self.contest_title: str = DEFAULT_CONTEST_TITLE
        self.contest_subtitle: str = DEFAULT_CONTEST_SUBTITLE
        self.date_venue: str = DEFAULT_DATE_VENUE
        self._entries: list[dict[str, Any]] = []
        self._by_norm: dict[str, dict[str, Any]] = {}
        self.load(roster_path)

    def load(self, roster_path: Path = ROSTER_PATH) -> None:
        self._entries.clear()
        self._by_norm.clear()
        if not roster_path.exists():
            return
        try:
            data = json.loads(roster_path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.contest_title = str(data.get("contest_title") or DEFAULT_CONTEST_TITLE)
        self.contest_subtitle = str(data.get("contest_subtitle") or DEFAULT_CONTEST_SUBTITLE)
        self.date_venue = str(data.get("date_venue") or DEFAULT_DATE_VENUE)
        for item in data.get("teams") or []:
            nm = str(item.get("name") or "").strip()
            if not nm:
                continue
            norm = _norm_key(nm)
            rec = {
                "code": str(item.get("code") or ""),
                "name": nm,
                "norm": norm,
                "members": [str(m).strip() for m in (item.get("members") or []) if str(m).strip()],
                "seat": str(item.get("seat") or ""),
            }
            self._entries.append(rec)
            self._by_norm[norm] = rec

    def lookup(self, user_name: str) -> dict[str, Any] | None:
        nk = _norm_key(user_name)
        if not nk:
            return None
        if nk in self._by_norm:
            return self._by_norm[nk]
        # Substring fallback (e.g. team name with extra suffix); avoid short reverse-substring hijacks
        for rec in self._entries:
            rn = rec["norm"]
            if len(rn) >= 2 and (rn in nk or (len(nk) >= 6 and nk in rn)):
                return rec
        return None


# ---------------------------------------------------------------------------
# High-DPI Pillow Ceremonial Stage Backdrops, Brand Bar & Medal Medallions
# ---------------------------------------------------------------------------

THEME_PALETTES: dict[str, dict[str, Any]] = {
    "CHAMPION": {
        "bg_top": (8, 12, 24),
        "bg_bot": (4, 7, 15),
        "glow_rgb": (245, 192, 66),
        "glow_strength": 0.34,
        "beam_rgb": (253, 224, 110),
        "wave_rgb": (232, 184, 74),
        "wave_alpha": 0.24,
        "frame_outer": (160, 118, 40, 150),
        "frame_inner": (245, 206, 102, 95),
        "corner": (250, 212, 100, 235),
        "spark_rgb": (254, 240, 138),
        "primary": "#FDE068",
        "accent": "#D4A036",
        "accent_deep": "#4E3710",
        "card_fill": (20, 17, 11, 205),
        "card_outline": (212, 160, 54, 170),
        "tier_cn": "一 等 奖  ·  全 场 冠 军",
        "tier_short": "一等奖 · 金奖",
        "tier_en": "CHAMPION  ·  FIRST PRIZE  ·  GOLD MEDAL",
    },
    "GOLD": {
        "bg_top": (7, 12, 24),
        "bg_bot": (4, 8, 16),
        "glow_rgb": (234, 179, 54),
        "glow_strength": 0.30,
        "beam_rgb": (250, 210, 96),
        "wave_rgb": (218, 170, 68),
        "wave_alpha": 0.22,
        "frame_outer": (146, 108, 38, 145),
        "frame_inner": (238, 196, 88, 90),
        "corner": (246, 204, 88, 225),
        "spark_rgb": (253, 230, 138),
        "primary": "#FACC48",
        "accent": "#C9942E",
        "accent_deep": "#46310E",
        "card_fill": (18, 16, 12, 200),
        "card_outline": (201, 148, 46, 160),
        "tier_cn": "一 等 奖  ·  金 奖",
        "tier_short": "一等奖 · 金奖",
        "tier_en": "FIRST PRIZE  ·  GOLD MEDAL",
    },
    "SILVER": {
        "bg_top": (6, 16, 32),
        "bg_bot": (4, 9, 20),
        "glow_rgb": (132, 196, 244),
        "glow_strength": 0.28,
        "beam_rgb": (204, 228, 248),
        "wave_rgb": (96, 176, 232),
        "wave_alpha": 0.24,
        "frame_outer": (102, 142, 178, 140),
        "frame_inner": (203, 220, 238, 95),
        "corner": (218, 232, 248, 220),
        "spark_rgb": (224, 242, 254),
        "primary": "#E6EEF8",
        "accent": "#8BAAC8",
        "accent_deep": "#1E324B",
        "card_fill": (12, 20, 34, 200),
        "card_outline": (148, 182, 214, 155),
        "tier_cn": "二 等 奖  ·  银 奖",
        "tier_short": "二等奖 · 银奖",
        "tier_en": "SECOND PRIZE  ·  SILVER MEDAL",
    },
    "BRONZE": {
        "bg_top": (12, 13, 24),
        "bg_bot": (6, 7, 15),
        "glow_rgb": (216, 134, 76),
        "glow_strength": 0.28,
        "beam_rgb": (236, 168, 114),
        "wave_rgb": (206, 132, 78),
        "wave_alpha": 0.22,
        "frame_outer": (142, 84, 46, 140),
        "frame_inner": (224, 154, 98, 90),
        "corner": (236, 166, 108, 220),
        "spark_rgb": (253, 210, 168),
        "primary": "#F0AD74",
        "accent": "#C2753E",
        "accent_deep": "#442412",
        "card_fill": (20, 14, 12, 200),
        "card_outline": (194, 117, 62, 155),
        "tier_cn": "三 等 奖  ·  铜 奖",
        "tier_short": "三等奖 · 铜奖",
        "tier_en": "THIRD PRIZE  ·  BRONZE MEDAL",
    },
    "ALL": {
        "bg_top": (6, 18, 36),
        "bg_bot": (3, 9, 20),
        "glow_rgb": (74, 156, 224),
        "glow_strength": 0.28,
        "beam_rgb": (232, 198, 108),
        "wave_rgb": (86, 168, 226),
        "wave_alpha": 0.24,
        "frame_outer": (140, 116, 62, 145),
        "frame_inner": (108, 166, 214, 90),
        "corner": (236, 198, 98, 225),
        "spark_rgb": (245, 224, 152),
        "primary": "#F5D06A",
        "accent": "#4F9CD4",
        "accent_deep": "#132944",
        "card_fill": (10, 18, 32, 200),
        "card_outline": (120, 168, 208, 150),
        "tier_cn": "获 奖 荣 誉 总 榜",
        "tier_short": "获奖总榜",
        "tier_en": "HONOR ROLL  ·  AWARD WINNERS",
    },
    "SPLASH": {
        "bg_top": (6, 19, 38),
        "bg_bot": (3, 8, 18),
        "glow_rgb": (58, 144, 216),
        "glow_strength": 0.30,
        "beam_rgb": (132, 202, 246),
        "wave_rgb": (84, 168, 226),
        "wave_alpha": 0.28,
        "frame_outer": (166, 136, 74, 130),
        "frame_inner": (96, 158, 210, 82),
        "corner": (222, 186, 102, 210),
        "spark_rgb": (186, 230, 253),
        "primary": "#E2C275",
        "accent": "#4A98D2",
        "accent_deep": "#10243E",
        "card_fill": (10, 20, 36, 195),
        "card_outline": (110, 164, 210, 140),
        "tier_cn": "",
        "tier_short": "",
        "tier_en": "",
    },
}


class CeremonyArtEngine:
    """Cached Pillow art generator for luxury dark-stage backdrops, emblems & medals."""

    def __init__(self, brand_dir: Path = BRAND_DIR) -> None:
        self.brand_dir = brand_dir
        self._wave_mask: Any = None
        self._brand_pil: dict[str, Any] = {}
        self.brand_keys: list[str] = []
        self._brand_tk: dict[tuple[str, int], Any] = {}
        self._backdrop_tk: dict[tuple[int, int, str], Any] = {}
        self._medal_tk: dict[tuple[str, int], Any] = {}
        self._glass_tk: dict[tuple[int, int, int, tuple[int, ...], tuple[int, ...]], Any] = {}

        if Image is not None and self.brand_dir.exists():
            for mask_name in ("wave_mask.png", "bg_wave.png"):
                wave_p = self.brand_dir / mask_name
                if wave_p.exists():
                    try:
                        self._wave_mask = Image.open(wave_p).convert("RGBA")
                        break
                    except Exception:
                        self._wave_mask = None
            # Auto-discover up to 6 custom brand logos placed in logos/brand/*.png (alphabetical order)
            for p in sorted(self.brand_dir.iterdir()):
                if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                    continue
                if p.name.lower() in ("wave_mask.png", "bg_wave.png"):
                    continue
                if len(self.brand_keys) >= 6:
                    break
                try:
                    self._brand_pil[p.stem] = Image.open(p).convert("RGBA")
                    self.brand_keys.append(p.stem)
                except Exception:
                    pass

    def get_brand_logo(self, key: str, size_px: int) -> Any:
        if Image is None or ImageTk is None:
            return None
        pil = self._brand_pil.get(key)
        if pil is None:
            return None
        sz = max(20, min(180, int(round(size_px / 2.0) * 2)))
        ckey = (key, sz)
        if ckey in self._brand_tk:
            return self._brand_tk[ckey]
        # Preserve aspect ratio so rectangular/wide logos are never distorted
        thumb = pil.copy()
        thumb.thumbnail((sz, sz), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        canvas.paste(thumb, ((sz - thumb.width) // 2, (sz - thumb.height) // 2), thumb)
        tk_img = ImageTk.PhotoImage(canvas)
        self._brand_tk[ckey] = tk_img
        return tk_img

    def get_backdrop(self, w: int, h: int, theme: str) -> Any:
        if Image is None or ImageTk is None:
            return None
        # Bucket to 8px increments so window drag doesn't spam cache
        bw = max(480, int(round(w / 8.0) * 8))
        bh = max(320, int(round(h / 8.0) * 8))
        tkey = theme if theme in THEME_PALETTES else "ALL"
        ckey = (bw, bh, tkey)
        if ckey in self._backdrop_tk:
            return self._backdrop_tk[ckey]
        # Cap cache memory to last 14 backdrops
        if len(self._backdrop_tk) > 14:
            self._backdrop_tk.clear()

        pil_bg = self._render_backdrop_pil(bw, bh, tkey)
        tk_bg = ImageTk.PhotoImage(pil_bg)
        self._backdrop_tk[ckey] = tk_bg
        return tk_bg

    def _render_backdrop_pil(self, w: int, h: int, theme: str) -> Any:
        assert Image is not None and ImageDraw is not None and ImageFilter is not None
        pal = THEME_PALETTES[theme]

        # 1. Smooth radial + vertical ambient lighting (computed at 1/4 res -> silky smooth!)
        sw, sh = max(120, w // 4), max(80, h // 4)
        base = Image.new("RGB", (sw, sh))
        px = base.load()
        r0, g0, b0 = pal["bg_top"]
        r1, g1, b1 = pal["bg_bot"]
        gr, gg, gb = pal["glow_rgb"]
        gs = float(pal["glow_strength"])

        cx_n = 0.50
        cy_n = 0.32 if theme != "ALL" else 0.26
        for y in range(sh):
            yn = y / max(1.0, sh - 1)
            br = r0 + (r1 - r0) * yn
            bg = g0 + (g1 - g0) * yn
            bb = b0 + (b1 - b0) * yn
            dy = (yn - cy_n) * 1.35
            dy2 = dy * dy
            for x in range(sw):
                xn = x / max(1.0, sw - 1)
                dx = (xn - cx_n) * 1.15
                d2 = dx * dx + dy2
                # Primary radiant stage halo
                halo = math.exp(-d2 * 3.4) * gs
                # Secondary subtle edge vignette
                vig = max(0.0, 1.0 - (dx * dx * 0.35 + (yn - 0.5) ** 2 * 0.45))
                rr = int(min(255, max(0, (br * (0.78 + 0.22 * vig)) + gr * halo)))
                rg = int(min(255, max(0, (bg * (0.78 + 0.22 * vig)) + gg * halo)))
                rb = int(min(255, max(0, (bb * (0.78 + 0.22 * vig)) + gb * halo)))
                px[x, y] = (rr, rg, rb)

        img = base.resize((w, h), Image.Resampling.BICUBIC).convert("RGBA")

        # 2. Soft volumetric stage spotlight cones from top-center
        beam_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(beam_layer)
        bm_r, bm_g, bm_b = pal["beam_rgb"]
        bd.polygon(
            [
                (w * 0.46, 0),
                (w * 0.54, 0),
                (w * 0.86, h * 0.78),
                (w * 0.14, h * 0.78),
            ],
            fill=(bm_r, bm_g, bm_b, 20),
        )
        bd.polygon(
            [
                (w * 0.485, 0),
                (w * 0.515, 0),
                (w * 0.68, h * 0.64),
                (w * 0.32, h * 0.64),
            ],
            fill=(bm_r, bm_g, bm_b, 24),
        )
        beam_layer = beam_layer.filter(ImageFilter.GaussianBlur(radius=max(18, int(min(w, h) * 0.045))))
        img = Image.alpha_composite(img, beam_layer)

        # 3. Optional decorative wave mask (if logos/brand/wave_mask.png is provided)
        if self._wave_mask is not None:
            wr, wg, wb = pal["wave_rgb"]
            wa = float(pal["wave_alpha"])

            # Bottom flowing wave spanning lower 36% of stage
            bw_w = int(w * 0.82)
            bw_h = int(bw_w * (self._wave_mask.size[1] / max(1, self._wave_mask.size[0])))
            bw_h = min(bw_h, int(h * 0.44))
            wave_bot = self._wave_mask.resize((bw_w, bw_h), Image.Resampling.LANCZOS)
            w_alpha = wave_bot.split()[3].point(lambda p: int(p * wa))
            tinted_bot = Image.new("RGBA", (bw_w, bw_h), (wr, wg, wb, 255))
            tinted_bot.putalpha(w_alpha)
            img.paste(tinted_bot, (w - bw_w, h - bw_h), tinted_bot)

            # Subtle mirrored left-bottom accent wave
            tinted_left = tinted_bot.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            la = tinted_left.split()[3].point(lambda p: int(p * 0.55))
            tinted_left.putalpha(la)
            img.paste(tinted_left, (0, h - bw_h), tinted_left)

            # Delicate upper-right whisper wave accent
            tw_w = int(w * 0.42)
            tw_h = int(tw_w * (self._wave_mask.size[1] / max(1, self._wave_mask.size[0])))
            wave_top = self._wave_mask.resize((tw_w, tw_h), Image.Resampling.LANCZOS).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            ta = wave_top.split()[3].point(lambda p: int(p * (wa * 0.48)))
            tinted_top = Image.new("RGBA", (tw_w, tw_h), (wr, wg, wb, 255))
            tinted_top.putalpha(ta)
            img.paste(tinted_top, (w - tw_w, 0), tinted_top)

        # 4. Subtle deterministic stage starlight bokeh particles
        rng = random.Random(f"xcpc-stage-{theme}")
        spark_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(spark_layer)
        sr, sg, sb = pal["spark_rgb"]
        for _ in range(34):
            sx = rng.uniform(w * 0.06, w * 0.94)
            sy = rng.uniform(h * 0.06, h * 0.88)
            # Keep central text zone cleaner
            if w * 0.24 < sx < w * 0.76 and h * 0.24 < sy < h * 0.72:
                continue
            rad = rng.uniform(1.0, 2.8)
            al = int(rng.uniform(35, 115))
            sd.ellipse((sx - rad, sy - rad, sx + rad, sy + rad), fill=(sr, sg, sb, al))
        spark_layer = spark_layer.filter(ImageFilter.GaussianBlur(radius=0.8))
        img = Image.alpha_composite(img, spark_layer)

        # 5. Architectural Luxury Ceremonial Double Frame & Ornate Corner Accents
        frame = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        fd = ImageDraw.Draw(frame)

        # Top & bottom thin metallic aura ribbons (2px)
        fd.rectangle((0, 0, w, 3), fill=pal["corner"])
        fd.rectangle((0, h - 3, w, h), fill=pal["frame_outer"])

        mx = max(24, int(w * 0.032))
        my = max(20, int(h * 0.036))
        x1, y1, x2, y2 = mx, my, w - mx, h - my

        fd.rounded_rectangle((x1, y1, x2, y2), radius=14, outline=pal["frame_outer"], width=1)
        fd.rounded_rectangle((x1 + 7, y1 + 7, x2 - 7, y2 - 7), radius=10, outline=pal["frame_inner"], width=1)

        # Crisp L-shaped ceremonial corner brackets
        clen = max(24, int(min(w, h) * 0.042))
        ccol = pal["corner"]
        cw = 2
        for (cx0, cy0, dx_s, dy_s) in (
            (x1 - 1, y1 - 1, 1, 1),
            (x2 + 1, y1 - 1, -1, 1),
            (x1 - 1, y2 + 1, 1, -1),
            (x2 + 1, y2 + 1, -1, -1),
        ):
            fd.line((cx0, cy0, cx0 + dx_s * clen, cy0), fill=ccol, width=cw)
            fd.line((cx0, cy0, cx0, cy0 + dy_s * clen), fill=ccol, width=cw)
            # Tiny diamond corner jewel
            jx = cx0 + dx_s * 9
            jy = cy0 + dy_s * 9
            fd.polygon([(jx, jy - 3), (jx + 3, jy), (jx, jy + 3), (jx - 3, jy)], fill=ccol)

        # Subtle bottom brand-bar tapered divider line
        bar_y = h - my - max(52, int(h * 0.078))
        seg_w = int((x2 - x1) * 0.72)
        lx1 = (w - seg_w) // 2
        lx2 = lx1 + seg_w
        fd.line((lx1, bar_y, lx2, bar_y), fill=(pal["frame_inner"][0], pal["frame_inner"][1], pal["frame_inner"][2], 70), width=1)

        img = Image.alpha_composite(img, frame)
        return img.convert("RGB")

    def get_medal_emblem(self, theme: str, size_px: int = 84) -> Any:
        """Render a crisp anti-aliased metallic medallion + laurel wreath for TIER_INTRO & WINNER."""
        if Image is None or ImageTk is None:
            return None
        sz = max(48, min(160, int(round(size_px / 4.0) * 4)))
        tkey = theme if theme in ("CHAMPION", "GOLD", "SILVER", "BRONZE") else "GOLD"
        ckey = (tkey, sz)
        if ckey in self._medal_tk:
            return self._medal_tk[ckey]

        hi = sz * 2
        w_img = int(hi * 1.45)
        h_img = hi
        im = Image.new("RGBA", (w_img, h_img), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        cx, cy = w_img / 2.0, h_img / 2.0
        r = hi * 0.34

        metal_specs = {
            "CHAMPION": ((254, 240, 138), (234, 179, 8), (146, 94, 14), (255, 246, 180)),
            "GOLD": ((253, 230, 120), (217, 158, 22), (128, 82, 16), (253, 224, 71)),
            "SILVER": ((248, 250, 252), (176, 194, 214), (71, 92, 118), (226, 238, 248)),
            "BRONZE": ((253, 206, 160), (206, 122, 62), (112, 54, 22), (242, 174, 118)),
        }
        c_hi, c_mid, c_dk, c_laurel = metal_specs[tkey]

        # Ambient glow behind medallion
        glow = Image.new("RGBA", (w_img, h_img), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse((cx - r * 1.35, cy - r * 1.35, cx + r * 1.35, cy + r * 1.35), fill=(*c_mid, 90))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=hi * 0.10))
        im = Image.alpha_composite(im, glow)
        d = ImageDraw.Draw(im)

        # Symmetrical golden laurel leaf wreaths curving up both sides!
        for side in (-1, 1):
            for k in range(7):
                ang_deg = 128 - k * 17.5
                ang = math.radians(ang_deg)
                dist = r * 1.30
                lx = cx + side * math.sin(ang) * dist
                ly = cy + math.cos(ang) * dist
                leaf_ang = side * (ang - 0.55)
                la, lb = r * 0.24, r * 0.095
                pts = []
                for t_i in range(12):
                    th = (t_i / 12.0) * math.tau
                    px_l = math.cos(th) * la
                    py_l = math.sin(th) * lb
                    rx = px_l * math.cos(leaf_ang) - py_l * math.sin(leaf_ang)
                    ry = px_l * math.sin(leaf_ang) + py_l * math.cos(leaf_ang)
                    pts.append((lx + rx, ly + ry))
                al_v = int(235 - k * 14)
                d.polygon(pts, fill=(*c_laurel, al_v))

        # Concentric metallic medallion body
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*c_dk, 255), outline=(*c_hi, 255), width=max(3, hi // 44))
        r2 = r * 0.86
        d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), fill=(*c_mid, 255), outline=(*c_hi, 220), width=max(2, hi // 60))
        # Upper crescent metallic highlight
        r3 = r * 0.72
        d.ellipse((cx - r3, cy - r3, cx + r3, cy + r3), fill=(*c_dk, 235), outline=(*c_hi, 175), width=max(2, hi // 72))

        # Center 5-point prestige star (for Champion/Gold) or crisp geometric diamond star
        star_r_out = r * 0.48
        star_r_in = r * 0.20
        pts_s = []
        for i in range(10):
            ang = -math.pi / 2 + i * (math.pi / 5)
            rr = star_r_out if i % 2 == 0 else star_r_in
            pts_s.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
        d.polygon(pts_s, fill=(*c_hi, 255))

        out = im.resize((int(sz * 1.45), sz), Image.Resampling.LANCZOS)
        tk_im = ImageTk.PhotoImage(out)
        self._medal_tk[ckey] = tk_im
        return tk_im
