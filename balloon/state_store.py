from __future__ import annotations

import csv
import html
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from common.models import (
    BalloonTask,
    ContestMeta,
    ContestSnapshot,
    default_balloon_for_index,
    format_elapsed,
)


DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class BalloonStateStore:
    """Persists delivered balloon records, custom problem colors, and seat mappings."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "balloon_settings.json"

    def contest_path(self, contest_id: int) -> Path:
        return self.data_dir / f"balloon_state_{contest_id}.json"

    def load_settings(self) -> dict[str, Any]:
        if not self.settings_path.exists():
            return {}
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_settings(self, data: dict[str, Any]) -> None:
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.settings_path)

    def load_contest_state(self, contest_id: int) -> dict[str, Any]:
        p = self.contest_path(contest_id)
        if not p.exists():
            return {"delivered": {}, "colors": {}, "seats": {}}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return {
                "delivered": dict(raw.get("delivered") or {}),
                "colors": dict(raw.get("colors") or {}),
                "seats": dict(raw.get("seats") or {}),
            }
        except Exception:
            return {"delivered": {}, "colors": {}, "seats": {}}

    def save_contest_state(self, contest_id: int, state: dict[str, Any]) -> None:
        p = self.contest_path(contest_id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)


def load_seat_csv(path: str | Path) -> dict[str, str]:
    """Import seat/room mapping from CSV.

    Accepts columns like (uid/userName/队伍/选手) and (seat/座位/机房/位置),
    or falls back to column 0 -> column 1.
    """
    seats: dict[str, str] = {}
    p = Path(path)
    raw_text = None
    for enc in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            raw_text = p.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if raw_text is None:
        raise ValueError("无法识别座位表 CSV 编码，请保存为 UTF-8 或 GBK 格式。")

    rows = list(csv.reader(raw_text.splitlines()))
    if not rows:
        return seats

    header = [c.strip().lower() for c in rows[0]]
    key_idx = 0
    val_idx = 1 if len(header) > 1 else 0
    start_row = 0

    key_names = {"uid", "userid", "username", "name", "team", "队伍", "队名", "选手", "用户名", "姓名"}
    val_names = {"seat", "room", "location", "pos", "座位", "座位号", "机房", "位置", "机位"}

    found_key = next((i for i, h in enumerate(header) if h in key_names), None)
    found_val = next((i for i, h in enumerate(header) if h in val_names), None)
    if found_key is not None and found_val is not None:
        key_idx, val_idx = found_key, found_val
        start_row = 1
    elif len(header) >= 2 and any(k in header[0] for k in ("名", "队", "uid", "user", "team")):
        start_row = 1

    for r in rows[start_row:]:
        if len(r) <= max(key_idx, val_idx):
            continue
        k = r[key_idx].strip()
        v = r[val_idx].strip()
        if k and v:
            seats[k] = v
    return seats


def save_seat_csv(seat_map: dict[str, str], path: str | Path) -> None:
    """Save current seat mapping dictionary to a UTF-8-BOM CSV file."""
    p = Path(path)
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["队伍", "座位"])
        for k, v in seat_map.items():
            kk = str(k).strip()
            vv = str(v).strip()
            if kk and vv:
                writer.writerow([kk, vv])


def _norm_seat_key(name: str) -> str:
    s = (name or "").strip()
    s = re.sub(r"^[【\[][^】\]]{1,8}[】\]]\s*", "", s)
    s = re.sub(r"[（\(][^）\)]{1,12}队[）\)]", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[\s·•\.\-_—，,。]+", "", s)
    return s.lower()


def resolve_team_seat(seat_map: dict[str, str], uid: int, user_name: str) -> str:
    """Match seat by UID, exact team name, normalized exact match, or safe >=4-char substring."""
    if not seat_map:
        return ""
    direct = seat_map.get(str(uid)) or seat_map.get(user_name)
    if direct:
        return direct
    nk = _norm_seat_key(user_name)
    if not nk:
        return ""
    # Pass 1: exact normalized match across all non-numeric keys first!
    for k, v in seat_map.items():
        if not v or str(k).strip().isdigit():
            continue
        kn = _norm_seat_key(k)
        if kn and kn == nk:
            return v
    # Pass 2: safe substring match ONLY for non-numeric keys >= 4 chars (avoids "1", "无", "队长" collisions!)
    for k, v in seat_map.items():
        if not v or str(k).strip().isdigit():
            continue
        kn = _norm_seat_key(k)
        if len(kn) >= 4 and len(nk) >= 4 and (kn in nk):
            return v
    return ""


def build_balloon_tasks(
    snapshot: ContestSnapshot,
    delivered_map: dict[str, int],
    color_overrides: dict[str, list[str]],
    seat_map: dict[str, str],
) -> tuple[list[BalloonTask], dict[str, tuple[str, str]]]:
    """Extract deduplicated AC balloon tasks from a ContestSnapshot.

    Returns (tasks, resolved_color_map) where resolved_color_map maps problem_index -> (name, hex).
    """
    prob_by_id = {p.problem_id: (idx, p) for idx, p in enumerate(snapshot.problems)}
    color_map: dict[str, tuple[str, str]] = {}
    for pos, p in enumerate(snapshot.problems):
        override = color_overrides.get(p.index)
        if override and len(override) == 2:
            color_map[p.index] = (str(override[0]), str(override[1]))
        else:
            color_map[p.index] = default_balloon_for_index(pos)

    # First pass: compute earliest AC time per problem within the filtered team set
    filtered_earliest: dict[int, tuple[int, int]] = {}  # pid -> (accepted_time_ms, uid)
    for team in snapshot.teams:
        for pid, sc in team.scores.items():
            if not sc.accepted:
                continue
            ac_ts = sc.accepted_time_ms if sc.accepted_time_ms > 0 else 10**18
            prev = filtered_earliest.get(pid)
            if prev is None or ac_ts < prev[0]:
                filtered_earliest[pid] = (ac_ts, team.uid)

    begin_ms = snapshot.meta.begin_time_ms
    tasks: list[BalloonTask] = []
    seen_keys: set[str] = set()

    for team in snapshot.teams:
        seat = resolve_team_seat(seat_map, team.uid, team.user_name)
        for pid, sc in team.scores.items():
            if not sc.accepted:
                continue
            key = f"{team.uid}:{pid}"
            if key in seen_keys:
                continue
            seen_keys.add(key)

            pos, prob = prob_by_id.get(pid, (0, None))
            p_index = prob.index if prob else sc.problem_index
            p_title = prob.title if prob else ""
            cname, chex = color_map.get(p_index, default_balloon_for_index(pos))
            ac_ts = sc.accepted_time_ms
            elapsed = max(0, ac_ts - begin_ms) if (ac_ts > 0 and begin_ms > 0) else 0
            fb_uid = filtered_earliest.get(pid, (0, -1))[1]
            delivered_at = delivered_map.get(key)

            tasks.append(
                BalloonTask(
                    key=key,
                    uid=team.uid,
                    user_name=team.user_name,
                    school=team.school,
                    seat=seat,
                    problem_id=pid,
                    problem_index=p_index,
                    problem_title=p_title,
                    balloon_color_name=cname,
                    balloon_color_hex=chex,
                    accepted_time_ms=ac_ts,
                    elapsed_ms=elapsed,
                    submission_id=sc.submission_id,
                    global_first_blood=bool(sc.first_blood),
                    filtered_first_blood=(fb_uid == team.uid),
                    participation_type=team.participation_type,
                    delivered=(delivered_at is not None),
                    delivered_at_ms=delivered_at,
                )
            )

    tasks.sort(key=lambda t: (t.accepted_time_ms or 10**18, t.problem_index, t.uid))
    return tasks, color_map


def export_tasks_csv(tasks: list[BalloonTask], out_path: str | Path) -> None:
    p = Path(out_path)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "状态",
            "题号",
            "气球颜色",
            "色值",
            "全站首杀",
            "筛选内首杀",
            "队伍/选手名",
            "UID",
            "学校",
            "座位/机房",
            "赛时用时",
            "过题时间",
            "提交ID",
            "参赛类型",
            "发球时间",
        ])
        for t in tasks:
            ac_str = datetime.fromtimestamp(t.accepted_time_ms / 1000).strftime("%Y-%m-%d %H:%M:%S") if t.accepted_time_ms > 0 else ""
            deliv_str = datetime.fromtimestamp(t.delivered_at_ms / 1000).strftime("%Y-%m-%d %H:%M:%S") if t.delivered_at_ms else ""
            writer.writerow([
                "已发" if t.delivered else "待发",
                t.problem_index,
                t.balloon_color_name,
                t.balloon_color_hex,
                "是" if t.global_first_blood else "",
                "是" if t.filtered_first_blood else "",
                t.user_name,
                t.uid,
                t.school,
                t.seat,
                format_elapsed(t.elapsed_ms),
                ac_str,
                t.submission_id or "",
                t.participation_type,
                deliv_str,
            ])


def export_pending_print_sheet(
    tasks: list[BalloonTask],
    meta: ContestMeta,
    filter_summary: str,
    out_path: str | Path,
) -> None:
    """Export an instant printable HTML slip for balloon delivery volunteers."""
    pending = [t for t in tasks if not t.delivered]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows_html: list[str] = []
    for i, t in enumerate(pending, start=1):
        fb_badge = ""
        if t.global_first_blood:
            fb_badge += '<span class="fb global">全站首杀</span>'
        if t.filtered_first_blood:
            fb_badge += '<span class="fb school">校内首杀</span>'
        rows_html.append(
            f"""
            <tr>
              <td class="chk">☐</td>
              <td>{i}</td>
              <td><span class="dot" style="background:{html.escape(t.balloon_color_hex)}"></span>
                  <strong>{html.escape(t.problem_index)}</strong> ({html.escape(t.balloon_color_name)})</td>
              <td>{fb_badge or '-'}</td>
              <td><strong>{html.escape(t.user_name)}</strong></td>
              <td>{html.escape(t.school or '-')}</td>
              <td><strong>{html.escape(t.seat or '-')}</strong></td>
              <td>{format_elapsed(t.elapsed_ms)}</td>
            </tr>
            """
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>待发气球单 - {html.escape(meta.title)}</title>
<style>
  body {{ font-family: "Microsoft YaHei", sans-serif; color: #111827; margin: 20px; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  .meta {{ color: #4B5563; font-size: 13px; margin-bottom: 14px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 7px 9px; text-align: left; }}
  th {{ background: #F1F5F9; }}
  .chk {{ text-align: center; font-size: 16px; width: 32px; }}
  .dot {{ display: inline-block; width: 13px; height: 13px; border-radius: 50%;
          border: 1px solid #334155; vertical-align: middle; margin-right: 6px; }}
  .fb {{ display: inline-block; padding: 2px 6px; border-radius: 4px; font-size: 11px;
         font-weight: bold; margin-right: 4px; }}
  .fb.global {{ background: #FEF3C7; color: #B45309; border: 1px solid #F59E0B; }}
  .fb.school {{ background: #DBEAFE; color: #1D4ED8; border: 1px solid #3B82F6; }}
  @media print {{ .no-print {{ display: none; }} }}
</style>
</head>
<body>
  <div class="no-print" style="margin-bottom:12px;">
    <button onclick="window.print()" style="padding:6px 14px;font-size:14px;cursor:pointer;">打印待发气球单</button>
  </div>
  <h1>待发气球派送单 — {html.escape(meta.title)}</h1>
  <div class="meta">筛选条件：{html.escape(filter_summary)} ｜ 待发数量：{len(pending)} 个 ｜ 导出时间：{now_str}</div>
  <table>
    <thead>
      <tr>
        <th>发</th><th>#</th><th>题号 / 气球颜色</th><th>首杀标记</th>
        <th>队伍 / 选手</th><th>学校</th><th>座位 / 机房</th><th>过题用时</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html) if rows_html else '<tr><td colspan="8" style="text-align:center;color:#64748B;">当前暂无待发气球</td></tr>'}
    </tbody>
  </table>
</body>
</html>
"""
    Path(out_path).write_text(doc, encoding="utf-8")
