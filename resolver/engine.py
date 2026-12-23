from __future__ import annotations

import copy
import json
import math
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common.models import (
    ContestMeta,
    ContestSnapshot,
    ProblemInfo,
    ProblemScore,
    SubmissionRecord,
    TeamRow,
    format_minutes,
)


@dataclass
class MedalConfig:
    mode: str = "ratio"  # "ratio" or "count"
    gold_ratio: float = 0.10
    silver_ratio: float = 0.20
    bronze_ratio: float = 0.30
    gold_count: int = 3
    silver_count: int = 6
    bronze_count: int = 9
    by_school: bool = False  # False = per team, True = one medal per school
    require_solved: bool = True  # 0-solved teams do not receive medals

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MedalConfig":
        return cls(
            mode=str(d.get("mode", "ratio")),
            gold_ratio=float(d.get("gold_ratio", 0.10)),
            silver_ratio=float(d.get("silver_ratio", 0.20)),
            bronze_ratio=float(d.get("bronze_ratio", 0.30)),
            gold_count=int(d.get("gold_count", 3)),
            silver_count=int(d.get("silver_count", 6)),
            bronze_count=int(d.get("bronze_count", 9)),
            by_school=bool(d.get("by_school", False)),
            require_solved=bool(d.get("require_solved", True)),
        )


@dataclass
class CellState:
    problem_id: int
    problem_index: str
    pre_accepted: bool = False
    pre_ac_time_ms: int = 0
    pre_failed: int = 0
    has_pending: bool = False
    pending_count: int = 0
    last_submit_time_ms: int = 0
    final_accepted: bool = False
    final_ac_time_ms: int = 0
    final_failed: int = 0
    revealed: bool = True
    is_first_blood: bool = False

    @property
    def is_pending_now(self) -> bool:
        return self.has_pending and not self.revealed

    @property
    def current_accepted(self) -> bool:
        return self.final_accepted if self.revealed else self.pre_accepted

    @property
    def current_ac_time_ms(self) -> int:
        return self.final_ac_time_ms if self.revealed else self.pre_ac_time_ms

    @property
    def current_failed(self) -> int:
        return self.final_failed if self.revealed else self.pre_failed

    @property
    def display_status(self) -> str:
        if self.is_pending_now:
            return "PENDING"
        if self.current_accepted:
            return "FIRST_BLOOD" if self.is_first_blood else "AC"
        if self.current_failed > 0:
            return "WA"
        return "UNTRIED"

    def icpc_pill_text(self, begin_time_ms: int) -> str:
        """Return exact official ICPC Tools Resolver 2.6 pill text.

        Verified from Nowcoder discuss/1643010 screenshots:
          - AC / First Blood : '<attempts> - <minutes>'  e.g. '1 - 0', '2 - 11', '6 - 75'
          - Pending / Frozen : '<attempts> - <minutes>'  e.g. '5 - 145' (or '<attempts>' if time unknown)
          - WA / Rejected    : '<attempts> - <minutes>' or '<attempts>'
          - Untried          : '<problem_index>'         e.g. 'A', 'H'
        """
        st = self.display_status
        if st in ("AC", "FIRST_BLOOD"):
            attempts = self.current_failed + 1
            elapsed = max(0, self.current_ac_time_ms - begin_time_ms) if (begin_time_ms > 0 and self.current_ac_time_ms > 0) else max(0, self.current_ac_time_ms)
            return f"{attempts} - {format_minutes(elapsed)}"
        if st == "PENDING":
            attempts = max(1, self.pre_failed + self.pending_count)
            ts = self.last_submit_time_ms or self.final_ac_time_ms
            if ts > 0 and begin_time_ms > 0:
                return f"{attempts} - {format_minutes(max(0, ts - begin_time_ms))}"
            return f"{attempts} - ?"
        if st == "WA":
            attempts = self.current_failed
            if self.last_submit_time_ms > 0 and begin_time_ms > 0:
                return f"{attempts} - {format_minutes(max(0, self.last_submit_time_ms - begin_time_ms))}"
            return str(attempts)
        return self.problem_index


@dataclass
class ResolverTeam:
    uid: int
    user_name: str
    school: str
    is_star: bool
    cells: list[CellState] = field(default_factory=list)
    finalized: bool = False
    solved: int = 0
    penalty_ms: int = 0
    penalty_min: int = 0
    official_rank: int | None = None
    display_rank: str = "-"
    medal: str = ""  # "GOLD" | "SILVER" | "BRONZE" | ""

    def first_pending_index(self) -> int | None:
        for i, c in enumerate(self.cells):
            if c.is_pending_now:
                return i
        return None


@dataclass
class StepEvent:
    kind: str  # "FOCUS_CELL" | "REVEAL_AC" | "REVEAL_WA" | "TEAM_FINALIZED" | "FINISHED" | "UNDO" | "RESET" | "RESOLVE_ALL"
    team_uid: int | None = None
    team_name: str = ""
    problem_index: str = ""
    problem_pos: int | None = None
    old_row_index: int | None = None
    new_row_index: int | None = None
    rank_gain: int = 0
    medal: str = ""
    is_first_blood: bool = False
    message: str = ""


class ResolverEngine:
    """Faithful ICPC Tools / XCPC bottom-up scoreboard resolver state machine."""

    def __init__(
        self,
        snapshot: ContestSnapshot,
        freeze_minutes: int = 60,
        medal_config: MedalConfig | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.meta = snapshot.meta
        self.problems = list(snapshot.problems)
        self.freeze_minutes = max(0, int(freeze_minutes))
        self.medal_config = medal_config or MedalConfig()

        self.begin_time_ms = self.meta.begin_time_ms
        self.end_time_ms = self.meta.end_time_ms
        if self.end_time_ms > self.begin_time_ms:
            self.freeze_time_ms = max(
                self.begin_time_ms,
                self.end_time_ms - self.freeze_minutes * 60_000,
            )
        else:
            self.freeze_time_ms = 0

        self.teams: list[ResolverTeam] = []
        self.cursor: int = -1
        self.focused_cell: tuple[int, int] | None = None  # (team_uid, problem_pos)
        self.phase: str = "IDLE"  # "IDLE" | "FOCUSED" | "FINISHED"
        self.total_pending_initial: int = 0
        self.total_pending_submissions: int = 0
        self.unresolved_frozen_count: int = 0
        self.revealed_pending_count: int = 0
        self._undo_stack: list[dict[str, Any]] = []
        self._initial_teams: list[ResolverTeam] = []

        self._build_initial_state()

    def _build_initial_state(self) -> None:
        subs_map: dict[tuple[int, int], list[SubmissionRecord]] = {}
        for sub in self.snapshot.submissions:
            if sub.is_compile_error:
                continue
            subs_map.setdefault((sub.uid, sub.problem_id), []).append(sub)
        for lst in subs_map.values():
            lst.sort(key=lambda s: (s.submit_time_ms, s.submission_id))

        teams: list[ResolverTeam] = []
        pending_cells = 0
        pending_subs = 0
        unresolved_frozen = 0

        for trow in self.snapshot.teams:
            cells: list[CellState] = []
            for prob in self.problems:
                pid = prob.problem_id
                sc = trow.scores.get(pid)
                subs = subs_map.get((trow.uid, pid), [])
                cell, is_unresolved = self._reconstruct_cell(prob, sc, subs)
                if cell.has_pending:
                    pending_cells += 1
                    pending_subs += max(1, cell.pending_count)
                if is_unresolved:
                    unresolved_frozen += 1
                cells.append(cell)

            teams.append(
                ResolverTeam(
                    uid=trow.uid,
                    user_name=trow.user_name,
                    school=trow.school,
                    is_star=trow.is_star,
                    cells=cells,
                )
            )

        self.total_pending_initial = pending_cells
        self.total_pending_submissions = pending_subs
        self.unresolved_frozen_count = unresolved_frozen
        self.revealed_pending_count = 0
        self.teams = teams
        self._recompute_standings()
        self._initial_teams = copy.deepcopy(self.teams)
        self.cursor = len(self.teams) - 1
        self.focused_cell = None
        self.phase = "FINISHED" if not self.teams else "IDLE"
        self._undo_stack.clear()

    def _reconstruct_cell(
        self,
        prob: ProblemInfo,
        sc: ProblemScore | None,
        subs: list[SubmissionRecord],
    ) -> tuple[CellState, bool]:
        """Reconstruct a cell's pre-freeze & final state.

        Returns (cell_state, verdict_unknown_due_to_freeze) where the second bool is True
        only when the contest appears actively frozen AND neither admin `status-list` nor
        admin tracker returned a real AC/WA verdict for the frozen submission(s).
        """
        pid = prob.problem_id
        pidx = prob.index
        ft = self.freeze_time_ms

        # Path A: Submission-aware reconstruction (full accuracy including frozen WAs)
        if subs and ft > 0:
            pre_ac = False
            pre_ac_ts = 0
            pre_fail = 0
            frozen_tries = 0
            frozen_unknown = False
            final_ac = False
            final_ac_ts = 0
            final_fail = 0
            last_ts = 0

            for s in subs:
                if s.submit_time_ms < ft:
                    if not pre_ac:
                        if s.is_pending:
                            continue  # Do not count still-judging submissions as WA!
                        last_ts = s.submit_time_ms
                        if s.is_accepted:
                            pre_ac = True
                            pre_ac_ts = s.submit_time_ms
                            final_ac = True
                            final_ac_ts = s.submit_time_ms
                            final_fail = pre_fail
                            break
                        else:
                            pre_fail += 1
                            final_fail = pre_fail
                else:
                    if pre_ac:
                        break
                    frozen_tries += 1
                    last_ts = s.submit_time_ms
                    if s.is_accepted:
                        final_ac = True
                        final_ac_ts = s.submit_time_ms
                        frozen_unknown = False
                        break
                    elif s.is_pending:
                        frozen_unknown = True
                    else:
                        final_fail += 1

            # Cross-check with authoritative scoreList (which also includes merged admin tracker ACs!)
            if sc is not None and sc.accepted and not final_ac:
                if sc.accepted_time_ms > 0 and sc.accepted_time_ms < ft:
                    pre_ac = True
                    pre_ac_ts = sc.accepted_time_ms
                    pre_fail = sc.failed_count
                    final_ac = True
                    final_ac_ts = sc.accepted_time_ms
                    final_fail = sc.failed_count
                    last_ts = sc.accepted_time_ms
                    frozen_tries = 0
                    frozen_unknown = False
                else:
                    final_ac = True
                    final_ac_ts = sc.accepted_time_ms
                    # If status-list masked frozen attempts as pending, count frozen submissions strictly before the AC
                    frozen_prior = sum(
                        1
                        for s in subs
                        if s.submit_time_ms >= ft
                        and (
                            (sc.submission_id > 0 and s.submission_id > 0 and s.submission_id < sc.submission_id)
                            or (
                                (sc.submission_id <= 0 or s.submission_id <= 0)
                                and sc.accepted_time_ms > 0
                                and s.submit_time_ms < sc.accepted_time_ms
                            )
                        )
                    )
                    final_fail = max(final_fail, sc.failed_count, pre_fail + frozen_prior)
                    last_ts = max(last_ts, sc.accepted_time_ms)
                    frozen_tries = max(1, frozen_prior + 1) if sc.submission_id > 0 else max(1, frozen_tries)
                    frozen_unknown = False
            elif sc is not None and sc.failed_count > final_fail:
                missing = sc.failed_count - final_fail
                pre_fail += missing
                final_fail = sc.failed_count

            # If real-time-rank-data reports frozen waiting submissions that status-list did NOT return at all,
            # preserve them as PENDING and flag unresolved so the UI warns instead of silently hiding them!
            if (
                sc is not None
                and not pre_ac
                and not final_ac
                and sc.waiting_judge_count > 0
                and frozen_tries == 0
            ):
                frozen_tries = sc.waiting_judge_count
                final_fail = max(final_fail, pre_fail + sc.waiting_judge_count)
                last_ts = max(last_ts, self.end_time_ms or ft)
                frozen_unknown = True

            has_pending = (not pre_ac) and (frozen_tries > 0)
            return (
                CellState(
                    problem_id=pid,
                    problem_index=pidx,
                    pre_accepted=pre_ac,
                    pre_ac_time_ms=pre_ac_ts,
                    pre_failed=pre_fail,
                    has_pending=has_pending,
                    pending_count=frozen_tries if has_pending else 0,
                    last_submit_time_ms=last_ts,
                    final_accepted=final_ac,
                    final_ac_time_ms=final_ac_ts,
                    final_failed=final_fail,
                    revealed=not has_pending,
                ),
                bool(has_pending and not final_ac and frozen_unknown),
            )

        # Path B: Rank-only reconstruction from real-time-rank-data scoreList (plus admin merged ACs)
        if sc is None:
            return CellState(problem_id=pid, problem_index=pidx, revealed=True), False

        if sc.accepted:
            ac_ts = sc.accepted_time_ms
            if ft > 0 and ac_ts >= ft:
                return (
                    CellState(
                        problem_id=pid,
                        problem_index=pidx,
                        pre_accepted=False,
                        pre_ac_time_ms=0,
                        pre_failed=0,
                        has_pending=True,
                        pending_count=max(1, 1 + sc.failed_count),
                        last_submit_time_ms=ac_ts,
                        final_accepted=True,
                        final_ac_time_ms=ac_ts,
                        final_failed=sc.failed_count,
                        revealed=False,
                    ),
                    False,
                )
            return (
                CellState(
                    problem_id=pid,
                    problem_index=pidx,
                    pre_accepted=True,
                    pre_ac_time_ms=ac_ts,
                    pre_failed=sc.failed_count,
                    has_pending=False,
                    pending_count=0,
                    last_submit_time_ms=ac_ts,
                    final_accepted=True,
                    final_ac_time_ms=ac_ts,
                    final_failed=sc.failed_count,
                    revealed=True,
                ),
                False,
            )

        if sc.waiting_judge_count > 0:
            # Scoreboard says frozen/waiting AND we had NO submission verdict in status-list!
            return (
                CellState(
                    problem_id=pid,
                    problem_index=pidx,
                    pre_accepted=False,
                    pre_ac_time_ms=0,
                    pre_failed=sc.failed_count,
                    has_pending=True,
                    pending_count=sc.waiting_judge_count,
                    last_submit_time_ms=self.end_time_ms or ft,
                    final_accepted=False,
                    final_ac_time_ms=0,
                    final_failed=sc.failed_count + sc.waiting_judge_count,
                    revealed=False,
                ),
                True,
            )

        return (
            CellState(
                problem_id=pid,
                problem_index=pidx,
                pre_accepted=False,
                pre_ac_time_ms=0,
                pre_failed=sc.failed_count,
                has_pending=False,
                pending_count=0,
                last_submit_time_ms=0,
                final_accepted=False,
                final_ac_time_ms=0,
                final_failed=sc.failed_count,
                revealed=True,
            ),
            False,
        )

    def _recompute_standings(self) -> None:
        earliest_by_prob: dict[int, tuple[int, int]] = {}
        for team in self.teams:
            solved = 0
            pen_ms = 0
            pen_min = 0
            for pos, c in enumerate(team.cells):
                c.is_first_blood = False
                if c.current_accepted:
                    solved += 1
                    dt_ms = max(0, c.current_ac_time_ms - self.begin_time_ms) if (self.begin_time_ms > 0 and c.current_ac_time_ms > 0) else max(0, c.current_ac_time_ms)
                    pen_ms += dt_ms + c.current_failed * 20 * 60_000
                    pen_min += format_minutes(dt_ms) + c.current_failed * 20
                    ac_ts = c.current_ac_time_ms if c.current_ac_time_ms > 0 else 10**18
                    prev = earliest_by_prob.get(pos)
                    if prev is None or ac_ts < prev[0]:
                        earliest_by_prob[pos] = (ac_ts, team.uid)
            team.solved = solved
            team.penalty_ms = pen_ms
            team.penalty_min = pen_min

        for team in self.teams:
            for pos, c in enumerate(team.cells):
                if c.current_accepted and earliest_by_prob.get(pos, (0, -1))[1] == team.uid:
                    c.is_first_blood = True

        self.teams.sort(key=lambda t: (-t.solved, t.penalty_min, t.penalty_ms, 1 if t.is_star else 0, t.uid))

        mc = self.medal_config
        official_teams = [t for t in self.teams if not t.is_star]
        for idx, t in enumerate(official_teams, start=1):
            t.official_rank = idx
            t.display_rank = str(idx)
            t.medal = ""
        for t in self.teams:
            if t.is_star:
                t.official_rank = None
                t.display_rank = "*"
                t.medal = ""

        eligible: list[ResolverTeam] = []
        seen_schools: set[str] = set()
        for t in official_teams:
            if mc.require_solved and t.solved <= 0:
                continue
            if mc.by_school:
                key = (t.school or f"__uid_{t.uid}").strip().lower()
                if key in seen_schools:
                    continue
                seen_schools.add(key)
            eligible.append(t)

        base_n = len(eligible) if mc.by_school else len(
            [t for t in official_teams if (not mc.require_solved or t.solved > 0)]
        )
        if mc.mode == "count":
            g_lim = max(0, mc.gold_count)
            s_lim = max(0, mc.silver_count)
            b_lim = max(0, mc.bronze_count)
        else:
            g_lim = int(math.ceil(base_n * mc.gold_ratio)) if base_n > 0 and mc.gold_ratio > 0 else 0
            s_lim = int(math.ceil(base_n * mc.silver_ratio)) if base_n > 0 and mc.silver_ratio > 0 else 0
            b_lim = int(math.ceil(base_n * mc.bronze_ratio)) if base_n > 0 and mc.bronze_ratio > 0 else 0

        for idx, t in enumerate(eligible):
            if idx < g_lim:
                t.medal = "GOLD"
            elif idx < g_lim + s_lim:
                t.medal = "SILVER"
            elif idx < g_lim + s_lim + b_lim:
                t.medal = "BRONZE"
            else:
                t.medal = ""

    def update_medal_config(self, medal_config: MedalConfig) -> None:
        self.medal_config = medal_config
        self._recompute_standings()

    def _push_undo(self) -> None:
        self._undo_stack.append(
            {
                "teams": copy.deepcopy(self.teams),
                "cursor": self.cursor,
                "focused_cell": self.focused_cell,
                "phase": self.phase,
                "revealed_pending_count": self.revealed_pending_count,
            }
        )
        if len(self._undo_stack) > 800:
            self._undo_stack.pop(0)

    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    def row_index_of(self, uid: int) -> int | None:
        for i, t in enumerate(self.teams):
            if t.uid == uid:
                return i
        return None

    def active_team(self) -> ResolverTeam | None:
        if 0 <= self.cursor < len(self.teams):
            return self.teams[self.cursor]
        return None

    def step_forward(self, two_step: bool = True) -> StepEvent:
        """Execute one ICPC Tools Resolver step (Focus pending pill -> Reveal AC/WA or Finalize team)."""
        if self.phase == "FINISHED" or self.cursor < 0 or not self.teams:
            self.phase = "FINISHED"
            self.focused_cell = None
            return StepEvent(kind="FINISHED", message="滚榜已全部结束，终榜已定格！")

        self._push_undo()
        team = self.teams[self.cursor]
        pending_pos = team.first_pending_index()

        if pending_pos is None:
            team.finalized = True
            old_idx = self.cursor
            self.focused_cell = None
            self.cursor -= 1
            if self.cursor < 0:
                self.phase = "FINISHED"
            else:
                self.phase = "IDLE"
            medal_cn = {"GOLD": "金牌", "SILVER": "银牌", "BRONZE": "铜牌"}.get(team.medal, "")
            extra = f" · 荣获{medal_cn}!" if medal_cn else ""
            return StepEvent(
                kind="TEAM_FINALIZED",
                team_uid=team.uid,
                team_name=team.user_name,
                old_row_index=old_idx,
                new_row_index=old_idx,
                medal=team.medal,
                message=f"第 {team.display_rank} 名 {team.user_name} 定榜（{team.solved} 题 / {team.penalty_min} 罚时）{extra}",
            )

        target_key = (team.uid, pending_pos)
        cell = team.cells[pending_pos]
        if two_step and self.focused_cell != target_key:
            self.focused_cell = target_key
            self.phase = "FOCUSED"
            return StepEvent(
                kind="FOCUS_CELL",
                team_uid=team.uid,
                team_name=team.user_name,
                problem_index=cell.problem_index,
                problem_pos=pending_pos,
                old_row_index=self.cursor,
                new_row_index=self.cursor,
                message=f"正在揭晓 {team.user_name} 的题目 {cell.problem_index}（封榜提交 {cell.pending_count} 次）...",
            )

        old_idx = self.cursor
        uid = team.uid
        p_index = cell.problem_index
        cell.revealed = True
        self.revealed_pending_count += 1
        self.focused_cell = None
        self.phase = "IDLE"

        self._recompute_standings()
        new_idx = self.row_index_of(uid)
        updated_team = self.teams[new_idx] if new_idx is not None else team
        updated_cell = updated_team.cells[pending_pos]

        if cell.final_accepted:
            gain = max(0, old_idx - (new_idx if new_idx is not None else old_idx))
            fb_txt = " [首杀!]" if updated_cell.is_first_blood else ""
            jump_txt = f"，排名上升 {gain} 名 → 第 {updated_team.display_rank} 名！" if gain > 0 else f"，稳居第 {updated_team.display_rank} 名！"
            return StepEvent(
                kind="REVEAL_AC",
                team_uid=uid,
                team_name=updated_team.user_name,
                problem_index=p_index,
                problem_pos=pending_pos,
                old_row_index=old_idx,
                new_row_index=new_idx,
                rank_gain=gain,
                medal=updated_team.medal,
                is_first_blood=updated_cell.is_first_blood,
                message=f"{updated_team.user_name} 题目 {p_index} 通过 (AC){fb_txt}{jump_txt}",
            )
        else:
            return StepEvent(
                kind="REVEAL_WA",
                team_uid=uid,
                team_name=updated_team.user_name,
                problem_index=p_index,
                problem_pos=pending_pos,
                old_row_index=old_idx,
                new_row_index=new_idx,
                rank_gain=0,
                medal=updated_team.medal,
                message=f"{updated_team.user_name} 题目 {p_index} 未通过（共 {updated_cell.final_failed} 次尝试）",
            )

    def step_fast_team(self) -> StepEvent:
        """Fast-forward step ('2' key in ICPC Tools Resolver): reveal next cell immediately without pause."""
        return self.step_forward(two_step=False)

    def step_back(self) -> StepEvent | None:
        if not self._undo_stack:
            return None
        state = self._undo_stack.pop()
        self.teams = state["teams"]
        self.cursor = state["cursor"]
        self.focused_cell = state["focused_cell"]
        self.phase = state["phase"]
        self.revealed_pending_count = state["revealed_pending_count"]
        return StepEvent(kind="UNDO", message="已撤销上一步滚榜操作。")

    def resolve_all(self) -> StepEvent:
        self._push_undo()
        for t in self.teams:
            for c in t.cells:
                if c.is_pending_now:
                    c.revealed = True
                    self.revealed_pending_count += 1
            t.finalized = True
        self._recompute_standings()
        self.cursor = -1
        self.focused_cell = None
        self.phase = "FINISHED"
        return StepEvent(kind="RESOLVE_ALL", message="已一键揭晓全部封榜提交并生成最终榜单！")

    def reset(self) -> StepEvent:
        self.teams = copy.deepcopy(self._initial_teams)
        self.cursor = len(self.teams) - 1
        self.focused_cell = None
        self.phase = "FINISHED" if not self.teams else "IDLE"
        self.revealed_pending_count = 0
        self._undo_stack.clear()
        return StepEvent(kind="RESET", message="已重置滚榜至封榜初始状态。")


# ---------------------------------------------------------------------------
# Offline JSON, Nowcoder Official ICPC Tools NDJSON, & XCPCIO Import / Export
# ---------------------------------------------------------------------------


def _parse_iso_ms(raw: str | None) -> int:
    if not raw:
        return 0
    s = str(raw).strip()
    if s.isdigit():
        v = int(s)
        return v if v > 10**11 else v * 1000
    try:
        s_norm = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s_norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _parse_reltime_ms(raw: str | int | float | None) -> int:
    """Parse CLICS RELTIME like '02:25:13.000' or '3:00:00' into milliseconds."""
    if raw is None:
        return 0
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw).strip()
    if not s:
        return 0
    sign = -1 if s.startswith("-") else 1
    s = s.lstrip("+-")
    m = re.match(r"^(\d+):(\d{1,2}):(\d{1,2})(?:\.(\d+))?$", s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3))
        frac = m.group(4) or "0"
        ms = int((frac + "000")[:3])
        return sign * (((h * 3600 + mi * 60 + sec) * 1000) + ms)
    return 0


def _format_reltime(ms: int) -> str:
    ms = max(0, int(ms))
    total_sec, rem_ms = divmod(ms, 1000)
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}.{rem_ms:03d}"


def _format_iso_utc(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def load_icpc_ndjson(path: str | Path) -> tuple[ContestSnapshot, int, MedalConfig]:
    """Parse Nowcoder's official exported ICPC Tools Resolver `.ndjson` (CLICS Event Feed).

    Verified against standard Nowcoder CLICS Event Feed exports:
      Each line is a JSON event with `type` in:
      contest, problems, organizations, groups, teams, submissions, judgements, awards...
    """
    p = Path(path)
    contest_data: dict[str, Any] = {}
    orgs: dict[str, dict[str, Any]] = {}
    problems_raw: dict[str, dict[str, Any]] = {}
    teams_raw: dict[str, dict[str, Any]] = {}
    subs_raw: dict[str, dict[str, Any]] = {}
    judgements_by_sub: dict[str, dict[str, Any]] = {}

    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        etype = str(ev.get("type") or "").lower()
        data = ev.get("data")
        if data is None:
            # Handle legacy/flat event format
            data = ev
        if not isinstance(data, dict):
            continue
        op = str(ev.get("op") or "create").lower()
        eid = str(ev.get("id") or data.get("id") or "")

        if etype in ("contest", "contests"):
            contest_data.update(data)
        elif etype in ("organization", "organizations"):
            if op == "delete":
                orgs.pop(eid, None)
            elif eid:
                orgs[eid] = data
        elif etype in ("problem", "problems"):
            if op == "delete":
                problems_raw.pop(eid, None)
            elif eid:
                problems_raw[eid] = data
        elif etype in ("team", "teams"):
            if op == "delete":
                teams_raw.pop(eid, None)
            elif eid:
                teams_raw[eid] = data
        elif etype in ("submission", "submissions"):
            if op == "delete":
                subs_raw.pop(eid, None)
            elif eid:
                subs_raw[eid] = data
        elif etype in ("judgement", "judgements"):
            sid = str(data.get("submission_id") or "")
            if sid and op != "delete":
                judgements_by_sub[sid] = data

    title = str(contest_data.get("formal_name") or contest_data.get("name") or p.stem)
    begin_ms = _parse_iso_ms(contest_data.get("start_time")) or int(time.time() * 1000) - 3 * 3600 * 1000
    dur_ms = _parse_reltime_ms(contest_data.get("duration")) or 5 * 3600 * 1000
    end_ms = begin_ms + dur_ms
    raw_freeze_dur = contest_data.get("scoreboard_freeze_duration")
    freeze_ms = _parse_reltime_ms(raw_freeze_dur)
    freeze_min = max(0, freeze_ms // 60_000) if raw_freeze_dur not in (None, "") else 60

    # Build ordered problems
    sorted_probs = sorted(
        problems_raw.items(),
        key=lambda kv: (int(kv[1].get("ordinal", 9999)), str(kv[1].get("label") or kv[0])),
    )
    problems: list[ProblemInfo] = []
    prob_str_to_int: dict[str, int] = {}
    prob_int_to_idx: dict[int, str] = {}
    for pos, (pid_s, pd) in enumerate(sorted_probs, start=1):
        pid_int = int(pid_s) if pid_s.isdigit() else (90000 + pos)
        idx_lbl = str(pd.get("label") or pd.get("short_name") or chr(ord("A") + pos - 1))
        prob_str_to_int[pid_s] = pid_int
        prob_int_to_idx[pid_int] = idx_lbl
        problems.append(
            ProblemInfo(
                problem_id=pid_int,
                index=idx_lbl,
                title=str(pd.get("name") or ""),
            )
        )

    # Build teams (Nowcoder sets organization_id = school name or maps via organizations table!)
    team_str_to_uid: dict[str, int] = {}
    teams_by_uid: dict[int, TeamRow] = {}
    seq_uid = 1
    for tid_s, td in teams_raw.items():
        uid = int(tid_s) if tid_s.isdigit() else seq_uid
        seq_uid += 1
        team_str_to_uid[tid_s] = uid
        org_id = str(td.get("organization_id") or "")
        school = ""
        if org_id and org_id in orgs:
            school = str(orgs[org_id].get("formal_name") or orgs[org_id].get("name") or org_id)
        elif org_id:
            school = org_id
        group_ids = [str(g).lower() for g in (td.get("group_ids") or [])]
        is_star = any(w in g for g in group_ids for w in ("star", "unofficial", "observer", "打星"))
        teams_by_uid[uid] = TeamRow(
            uid=uid,
            user_name=str(td.get("display_name") or td.get("name") or tid_s),
            school=school,
            is_team=True,
            participation_type="STAR" if is_star else "OFFICIAL",
            scores={pr.problem_id: ProblemScore(problem_id=pr.problem_id, problem_index=pr.index) for pr in problems},
        )

    # Build submissions + judgements
    submissions: list[SubmissionRecord] = []
    for sub_idx, (sid_s, sd) in enumerate(subs_raw.items(), start=1):
        tid_s = str(sd.get("team_id") or "")
        pid_s = str(sd.get("problem_id") or "")
        if tid_s not in team_str_to_uid or pid_s not in prob_str_to_int:
            continue
        uid = team_str_to_uid[tid_s]
        pid_int = prob_str_to_int[pid_s]
        j = judgements_by_sub.get(sid_s) or {}
        jtype = str(j.get("judgement_type_id") or "").upper()
        is_ac = jtype in ("AC", "ACCEPTED")
        is_ce = jtype in ("CE", "COMPILATION_ERROR")
        is_pend = not jtype

        has_ct = sd.get("contest_time") is not None and str(sd.get("contest_time")).strip() != ""
        ct_ms = _parse_reltime_ms(sd.get("contest_time"))
        abs_ms = _parse_iso_ms(sd.get("time"))
        submit_ms = (begin_ms + ct_ms) if has_ct else (abs_ms or begin_ms)
        if submit_ms < begin_ms or submit_ms > end_ms + 60_000:
            continue

        sid_int = int(sid_s) if sid_s.isdigit() else sub_idx
        submissions.append(
            SubmissionRecord(
                submission_id=sid_int,
                uid=uid,
                user_name=teams_by_uid[uid].user_name,
                problem_id=pid_int,
                problem_index=prob_int_to_idx[pid_int],
                status_message="答案正确" if is_ac else (jtype or "Pending"),
                is_accepted=is_ac,
                is_pending=is_pend,
                is_compile_error=is_ce,
                submit_time_ms=submit_ms,
                language=str(sd.get("language_id") or ""),
            )
        )

    submissions.sort(key=lambda s: (s.submit_time_ms, s.submission_id))

    # Populate TeamRow summary scores from submissions
    for s in submissions:
        if s.is_compile_error:
            continue
        t = teams_by_uid[s.uid]
        sc = t.scores[s.problem_id]
        if sc.accepted:
            continue
        sc.submitted = True
        if s.is_accepted:
            sc.accepted = True
            sc.accepted_time_ms = s.submit_time_ms
            sc.submission_id = s.submission_id
            t.accepted_count += 1
            t.penalty_time_ms += max(0, s.submit_time_ms - begin_ms) + sc.failed_count * 20 * 60_000
        elif not s.is_pending:
            sc.failed_count += 1

    cid_match = re.search(r"(\d{4,})", str(contest_data.get("id") or p.stem))
    cid_val = int(cid_match.group(1)) if cid_match else 0
    meta = ContestMeta(
        contest_id=cid_val,
        title=title,
        begin_time_ms=begin_ms,
        end_time_ms=end_ms,
        rank_type="ICPC",
        is_team=True,
        total_rank_count=len(teams_by_uid),
        is_finished=True,
        freeze_duration_min=freeze_min,
    )
    snap = ContestSnapshot(
        meta=meta,
        problems=problems,
        teams=list(teams_by_uid.values()),
        submissions=submissions,
        fetched_at_ms=int(time.time() * 1000),
        filter_summary="NDJSON 离线导入",
    )
    return snap, freeze_min, MedalConfig()


def export_icpc_ndjson(
    out_path: str | Path,
    snapshot: ContestSnapshot,
    freeze_minutes: int,
) -> Path:
    """Export filtered contest snapshot into official ICPC Tools Resolver `.ndjson` (CLICS Event Feed)."""
    target = Path(out_path)
    begin_ms = snapshot.meta.begin_time_ms or (int(time.time() * 1000) - 3 * 3600 * 1000)
    dur_ms = snapshot.meta.duration_ms or 5 * 3600 * 1000
    freeze_ms = max(0, int(freeze_minutes)) * 60_000

    lines: list[str] = []
    token_id = 1

    def _emit(etype: str, eid: str | None, data: dict[str, Any]) -> None:
        nonlocal token_id
        ev: dict[str, Any] = {"type": etype, "token": str(token_id), "data": data}
        if eid is not None:
            ev["id"] = eid
        lines.append(json.dumps(ev, ensure_ascii=False))
        token_id += 1

    _emit(
        "contest",
        str(snapshot.meta.contest_id or "nowcoder"),
        {
            "id": str(snapshot.meta.contest_id or "nowcoder"),
            "name": snapshot.meta.title or f"Nowcoder Contest #{snapshot.meta.contest_id}",
            "formal_name": snapshot.meta.title or f"Nowcoder Contest #{snapshot.meta.contest_id}",
            "start_time": _format_iso_utc(begin_ms),
            "duration": _format_reltime(dur_ms),
            "scoreboard_freeze_duration": _format_reltime(freeze_ms),
            "penalty_time": 20,
        },
    )

    for jid, jname, pen, solved in [
        ("AC", "Accepted", False, True),
        ("WA", "Wrong Answer", True, False),
        ("CE", "Compilation Error", False, False),
    ]:
        _emit("judgement-types", jid, {"id": jid, "name": jname, "penalty": pen, "solved": solved})

    for pos, prob in enumerate(snapshot.problems, start=1):
        _emit(
            "problems",
            str(prob.problem_id),
            {
                "id": str(prob.problem_id),
                "label": prob.index,
                "name": prob.title or f"Problem {prob.index}",
                "ordinal": pos,
            },
        )

    # Organizations (using school name as organization_id just like Nowcoder official export!)
    seen_orgs: set[str] = set()
    for t in snapshot.teams:
        org = (t.school or "").strip()
        if org and org not in seen_orgs:
            seen_orgs.add(org)
            _emit("organizations", org, {"id": org, "name": org, "formal_name": org})

    for t in snapshot.teams:
        td: dict[str, Any] = {
            "id": str(t.uid),
            "name": t.user_name,
            "display_name": t.user_name,
            "group_ids": ["unofficial"] if t.is_star else ["official"],
        }
        if t.school:
            td["organization_id"] = t.school.strip()
        _emit("teams", str(t.uid), td)

    # Emit submissions + judgements (use real submissions if present, else synthesize from scoreList)
    team_uids = {t.uid for t in snapshot.teams}
    prob_ids = {p.problem_id for p in snapshot.problems}
    if snapshot.submissions:
        for s in snapshot.submissions:
            if s.uid not in team_uids or s.problem_id not in prob_ids or s.is_compile_error:
                continue
            sid = str(s.submission_id)
            rel = _format_reltime(max(0, s.submit_time_ms - begin_ms))
            _emit(
                "submissions",
                sid,
                {
                    "id": sid,
                    "team_id": str(s.uid),
                    "problem_id": str(s.problem_id),
                    "language_id": s.language or "cpp",
                    "time": _format_iso_utc(s.submit_time_ms),
                    "contest_time": rel,
                },
            )
            _emit(
                "judgements",
                f"j_{sid}",
                {
                    "id": f"j_{sid}",
                    "submission_id": sid,
                    "judgement_type_id": "AC" if s.is_accepted else "WA",
                    "start_time": _format_iso_utc(s.submit_time_ms),
                    "end_time": _format_iso_utc(s.submit_time_ms + 500),
                },
            )
    else:
        seq = 1
        for t in snapshot.teams:
            for pid, sc in t.scores.items():
                if pid not in prob_ids:
                    continue
                ac_ts = sc.accepted_time_ms if (sc.accepted and sc.accepted_time_ms > 0) else (begin_ms + 600_000)
                for f_i in range(sc.failed_count):
                    ts = max(begin_ms + 1000, ac_ts - (sc.failed_count - f_i) * 30_000)
                    sid = str(seq)
                    seq += 1
                    _emit("submissions", sid, {"id": sid, "team_id": str(t.uid), "problem_id": str(pid), "language_id": "cpp", "time": _format_iso_utc(ts), "contest_time": _format_reltime(ts - begin_ms)})
                    _emit("judgements", f"j_{sid}", {"id": f"j_{sid}", "submission_id": sid, "judgement_type_id": "WA"})
                if sc.accepted:
                    sid = str(sc.submission_id or seq)
                    seq += 1
                    _emit("submissions", sid, {"id": sid, "team_id": str(t.uid), "problem_id": str(pid), "language_id": "cpp", "time": _format_iso_utc(ac_ts), "contest_time": _format_reltime(ac_ts - begin_ms)})
                    _emit("judgements", f"j_{sid}", {"id": f"j_{sid}", "submission_id": sid, "judgement_type_id": "AC"})

    _emit("state", None, {"started": _format_iso_utc(begin_ms), "ended": _format_iso_utc(begin_ms + dur_ms), "finalized": _format_iso_utc(begin_ms + dur_ms)})
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def save_resolver_package(
    path: str | Path,
    snapshot: ContestSnapshot,
    freeze_minutes: int,
    medal_config: MedalConfig,
) -> None:
    payload = {
        "format": "nowcoder-tools-resolver-v1",
        "saved_at_ms": int(time.time() * 1000),
        "freeze_minutes": int(freeze_minutes),
        "medal_config": medal_config.to_dict(),
        "snapshot": snapshot.to_dict(),
    }
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_resolver_package(path: str | Path) -> tuple[ContestSnapshot, int, MedalConfig]:
    """Load native resolver JSON, Nowcoder official ICPC Tools `.ndjson`, or XCPCIO JSON."""
    p = Path(path)
    if p.suffix.lower() in (".ndjson", ".jsonl"):
        return load_icpc_ndjson(p)

    raw_text = p.read_text(encoding="utf-8-sig")
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError:
        # Might be an NDJSON file saved with .json/.txt extension
        return load_icpc_ndjson(p)

    if isinstance(raw, dict) and "snapshot" in raw:
        snap = ContestSnapshot.from_dict(raw["snapshot"])
        freeze_min = int(raw.get("freeze_minutes", snap.meta.freeze_duration_min or 60))
        mc = MedalConfig.from_dict(raw.get("medal_config", {}))
        return snap, freeze_min, mc

    if isinstance(raw, dict) and "meta" in raw and "teams" in raw and "problems" in raw:
        snap = ContestSnapshot.from_dict(raw)
        return snap, snap.meta.freeze_duration_min or 60, MedalConfig()

    if isinstance(raw, dict) and "config" in raw and "teams" in raw and "runs" in raw:
        return _parse_xcpcio_combined(raw)

    if isinstance(raw, dict) and "contest_name" in raw and (p.parent / "team.json").exists():
        teams_raw = json.loads((p.parent / "team.json").read_text(encoding="utf-8"))
        runs_raw = json.loads((p.parent / "run.json").read_text(encoding="utf-8")) if (p.parent / "run.json").exists() else []
        return _parse_xcpcio_combined({"config": raw, "teams": teams_raw, "runs": runs_raw})

    raise ValueError("无法识别的离线滚榜文件格式（支持本工具 JSON、牛客导出 .ndjson、XCPCIO config/team/run JSON）。")


def _parse_xcpcio_combined(raw: dict[str, Any]) -> tuple[ContestSnapshot, int, MedalConfig]:
    cfg = raw.get("config") or {}
    teams_raw = raw.get("teams") or {}
    runs_raw = raw.get("runs") or []

    title = str(cfg.get("contest_name") or "XCPCIO 导入比赛")
    start_s = int(cfg.get("start_time") or 0)
    end_s = int(cfg.get("end_time") or 0)
    begin_ms = start_s * 1000 if start_s < 10**11 else start_s
    end_ms = end_s * 1000 if end_s < 10**11 else end_s
    frozen_sec = int(cfg.get("frozen_time") or 3600)
    freeze_min = max(0, frozen_sec // 60)

    prob_ids_raw = cfg.get("problem_id") or []
    problems = [
        ProblemInfo(problem_id=i + 1, index=str(lbl), title="")
        for i, lbl in enumerate(prob_ids_raw)
    ]

    team_iter = teams_raw.items() if isinstance(teams_raw, dict) else [(str(i), t) for i, t in enumerate(teams_raw)]
    team_id_to_uid: dict[str, int] = {}
    teams_by_uid: dict[int, TeamRow] = {}
    seq_uid = 1
    for tid, tdata in team_iter:
        uid = int(tid) if str(tid).isdigit() else seq_uid
        seq_uid += 1
        team_id_to_uid[str(tid)] = uid
        is_unofficial = bool(tdata.get("unofficial") or tdata.get("star"))
        teams_by_uid[uid] = TeamRow(
            uid=uid,
            user_name=str(tdata.get("name") or tid),
            school=str(tdata.get("organization") or ""),
            is_team=True,
            participation_type="STAR" if is_unofficial else "OFFICIAL",
            scores={p.problem_id: ProblemScore(problem_id=p.problem_id, problem_index=p.index) for p in problems},
        )

    # Determine timestamp unit globally across all runs (never per-run, so <=100s solves aren't multiplied by 1000!)
    ts_unit = str(cfg.get("timestamp_unit") or "").lower()
    if ts_unit == "ms":
        timestamps_are_ms = True
    elif ts_unit in ("s", "sec", "seconds"):
        timestamps_are_ms = False
    else:
        max_ts = max((int(r.get("timestamp") or 0) for r in runs_raw), default=0)
        timestamps_are_ms = max_ts > 100_000

    submissions: list[SubmissionRecord] = []
    for idx_r, r in enumerate(runs_raw, start=1):
        tid = str(r.get("team_id", ""))
        uid = team_id_to_uid.get(tid)
        if uid is None or uid not in teams_by_uid:
            continue
        p_pos = int(r.get("problem_id", 0))
        if not (0 <= p_pos < len(problems)):
            continue
        prob = problems[p_pos]
        ts_raw = int(r.get("timestamp", 0))
        ts_ms = begin_ms + (ts_raw if timestamps_are_ms else ts_raw * 1000)
        st = str(r.get("status") or "").upper()
        is_ac = st in ("ACCEPTED", "AC", "CORRECT")
        is_ce = st in ("COMPILATION_ERROR", "CE")
        is_pend = st in ("PENDING", "FROZEN", "RUNNING")
        submissions.append(
            SubmissionRecord(
                submission_id=int(r.get("submission_id") or idx_r),
                uid=uid,
                user_name=teams_by_uid[uid].user_name,
                problem_id=prob.problem_id,
                problem_index=prob.index,
                status_message="答案正确" if is_ac else st,
                is_accepted=is_ac,
                is_pending=is_pend,
                is_compile_error=is_ce,
                submit_time_ms=ts_ms,
            )
        )

    submissions.sort(key=lambda s: (s.submit_time_ms, s.submission_id))
    meta = ContestMeta(
        contest_id=0,
        title=title,
        begin_time_ms=begin_ms,
        end_time_ms=end_ms,
        rank_type="ICPC",
        is_team=True,
        total_rank_count=len(teams_by_uid),
        is_finished=True,
        freeze_duration_min=freeze_min,
    )
    return (
        ContestSnapshot(
            meta=meta,
            problems=problems,
            teams=list(teams_by_uid.values()),
            submissions=submissions,
            fetched_at_ms=int(time.time() * 1000),
            filter_summary="XCPCIO 离线导入",
        ),
        freeze_min,
        MedalConfig(),
    )


def export_xcpcio_bundle(
    out_dir: str | Path,
    snapshot: ContestSnapshot,
    freeze_minutes: int,
) -> Path:
    """Export standard XCPCIO Board data files (config.json, team.json, run.json)."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    begin_s = snapshot.meta.begin_time_ms // 1000
    end_s = snapshot.meta.end_time_ms // 1000
    config_json = {
        "contest_name": snapshot.meta.title or f"Nowcoder Contest #{snapshot.meta.contest_id}",
        "start_time": begin_s,
        "end_time": end_s,
        "frozen_time": max(0, int(freeze_minutes)) * 60,
        "penalty": 1200,
        "problem_quantity": len(snapshot.problems),
        "problem_id": [p.index for p in snapshot.problems],
        "group": {"official": "正式队伍", "unofficial": "打星队伍"},
        "status_time_display": {"correct": True, "incorrect": True, "pending": True},
        "organization": "School",
        "timestamp_unit": "ms",
    }

    team_json: dict[str, Any] = {}
    for t in snapshot.teams:
        team_json[str(t.uid)] = {
            "team_id": str(t.uid),
            "name": t.user_name,
            "organization": t.school,
            "official": not t.is_star,
            "unofficial": t.is_star,
        }

    pid_to_pos = {p.problem_id: i for i, p in enumerate(snapshot.problems)}
    run_json: list[dict[str, Any]] = []
    if snapshot.submissions:
        for s in snapshot.submissions:
            if s.problem_id not in pid_to_pos:
                continue
            status = "ACCEPTED" if s.is_accepted else ("COMPILATION_ERROR" if s.is_compile_error else "REJECTED")
            elapsed_ms = max(0, s.submit_time_ms - snapshot.meta.begin_time_ms)
            run_json.append(
                {
                    "submission_id": str(s.submission_id),
                    "team_id": str(s.uid),
                    "problem_id": pid_to_pos[s.problem_id],
                    "timestamp": elapsed_ms,
                    "status": status,
                }
            )
    else:
        seq = 1
        for t in snapshot.teams:
            for pid, sc in t.scores.items():
                if pid not in pid_to_pos:
                    continue
                pos = pid_to_pos[pid]
                ac_elapsed = max(60_000, sc.accepted_time_ms - snapshot.meta.begin_time_ms) if sc.accepted else 600_000
                for f_i in range(sc.failed_count):
                    run_json.append(
                        {
                            "submission_id": str(seq),
                            "team_id": str(t.uid),
                            "problem_id": pos,
                            "timestamp": max(1000, ac_elapsed - (sc.failed_count - f_i) * 30_000),
                            "status": "REJECTED",
                        }
                    )
                    seq += 1
                if sc.accepted:
                    run_json.append(
                        {
                            "submission_id": str(sc.submission_id or seq),
                            "team_id": str(t.uid),
                            "problem_id": pos,
                            "timestamp": ac_elapsed,
                            "status": "ACCEPTED",
                        }
                    )
                    seq += 1

    (target / "config.json").write_text(json.dumps(config_json, ensure_ascii=False, indent=2), encoding="utf-8")
    (target / "team.json").write_text(json.dumps(team_json, ensure_ascii=False, indent=2), encoding="utf-8")
    (target / "run.json").write_text(json.dumps(run_json, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
