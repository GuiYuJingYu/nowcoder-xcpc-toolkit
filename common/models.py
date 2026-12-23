from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


# Standard 16 vivid XCPC balloon colors (Problem A..P)
DEFAULT_BALLOON_PALETTE: list[tuple[str, str]] = [
    ("大红", "#EF4444"),
    ("宝石蓝", "#3B82F6"),
    ("翠绿", "#22C55E"),
    ("柠檬黄", "#EAB308"),
    ("亮橙", "#F97316"),
    ("紫罗兰", "#A855F7"),
    ("玫瑰粉", "#EC4899"),
    ("天青", "#06B6D4"),
    ("纯白", "#F8FAFC"),
    ("香槟金", "#D97706"),
    ("薄荷绿", "#10B981"),
    ("靛蓝", "#6366F1"),
    ("珊瑚红", "#FB7185"),
    ("湖蓝", "#0EA5E9"),
    ("酸橙绿", "#84CC16"),
    ("银灰", "#94A3B8"),
]


def tk_safe_text(text: Any) -> str:
    """Sanitize text for Tcl/Tk 8.6 (which raises TclError on characters > U+FFFF)."""
    if text is None:
        return ""
    s = str(text)
    if all(ord(ch) <= 0xFFFF for ch in s):
        return s
    return "".join(ch if ord(ch) <= 0xFFFF else "" for ch in s).strip() or "(特殊字符)"


def format_elapsed(ms: int) -> str:
    """Format elapsed milliseconds from contest start as HH:MM:SS."""
    sec = max(0, int(ms // 1000))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_minutes(ms: int) -> int:
    """Convert elapsed milliseconds into classic XCPC integer minutes."""
    return max(0, int(ms // 60000))


def default_balloon_for_index(pos: int) -> tuple[str, str]:
    return DEFAULT_BALLOON_PALETTE[pos % len(DEFAULT_BALLOON_PALETTE)]


@dataclass
class ContestMeta:
    contest_id: int
    title: str = ""
    begin_time_ms: int = 0
    end_time_ms: int = 0
    rank_type: str = "ICPC"
    is_team: bool = False
    total_rank_count: int = 0
    is_finished: bool = False
    freeze_duration_min: int = 60

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_time_ms - self.begin_time_ms)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ContestMeta":
        return cls(
            contest_id=int(d.get("contest_id", 0)),
            title=str(d.get("title", "")),
            begin_time_ms=int(d.get("begin_time_ms", 0)),
            end_time_ms=int(d.get("end_time_ms", 0)),
            rank_type=str(d.get("rank_type", "ICPC")),
            is_team=bool(d.get("is_team", False)),
            total_rank_count=int(d.get("total_rank_count", 0)),
            is_finished=bool(d.get("is_finished", False)),
            freeze_duration_min=int(d.get("freeze_duration_min", 60)),
        )


@dataclass
class ProblemInfo:
    problem_id: int
    index: str
    title: str = ""
    accepted_count: int = 0
    submit_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ProblemInfo":
        return cls(
            problem_id=int(d.get("problem_id", 0)),
            index=str(d.get("index", "")),
            title=str(d.get("title", "")),
            accepted_count=int(d.get("accepted_count", 0)),
            submit_count=int(d.get("submit_count", 0)),
        )


@dataclass
class ProblemScore:
    problem_id: int
    problem_index: str
    submitted: bool = False
    accepted: bool = False
    accepted_time_ms: int = 0
    failed_count: int = 0
    first_blood: bool = False
    waiting_judge_count: int = 0
    finish_judge: bool = True
    submission_id: int = 0
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ProblemScore":
        return cls(
            problem_id=int(d.get("problem_id", 0)),
            problem_index=str(d.get("problem_index", "")),
            submitted=bool(d.get("submitted", False)),
            accepted=bool(d.get("accepted", False)),
            accepted_time_ms=int(d.get("accepted_time_ms", 0)),
            failed_count=int(d.get("failed_count", 0)),
            first_blood=bool(d.get("first_blood", False)),
            waiting_judge_count=int(d.get("waiting_judge_count", 0)),
            finish_judge=bool(d.get("finish_judge", True)),
            submission_id=int(d.get("submission_id", 0)),
            score=float(d.get("score", 0.0)),
        )


@dataclass
class TeamRow:
    uid: int
    user_name: str
    school: str = ""
    is_team: bool = False
    ranking: int = 0
    accepted_count: int = 0
    penalty_time_ms: int = 0
    participation_type: str = "OFFICIAL"
    violation: bool = False
    scores: dict[int, ProblemScore] = field(default_factory=dict)

    @property
    def is_star(self) -> bool:
        return self.participation_type.upper() in ("STAR", "UNOFFICIAL")

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "user_name": self.user_name,
            "school": self.school,
            "is_team": self.is_team,
            "ranking": self.ranking,
            "accepted_count": self.accepted_count,
            "penalty_time_ms": self.penalty_time_ms,
            "participation_type": self.participation_type,
            "violation": self.violation,
            "scores": [s.to_dict() for s in self.scores.values()],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TeamRow":
        raw_scores = d.get("scores", [])
        scores: dict[int, ProblemScore] = {}
        if isinstance(raw_scores, dict):
            for k, v in raw_scores.items():
                ps = ProblemScore.from_dict(v)
                scores[int(k)] = ps
        elif isinstance(raw_scores, list):
            for v in raw_scores:
                ps = ProblemScore.from_dict(v)
                scores[ps.problem_id] = ps
        return cls(
            uid=int(d.get("uid", 0)),
            user_name=str(d.get("user_name", "")),
            school=str(d.get("school", "") or ""),
            is_team=bool(d.get("is_team", False)),
            ranking=int(d.get("ranking", 0)),
            accepted_count=int(d.get("accepted_count", 0)),
            penalty_time_ms=int(d.get("penalty_time_ms", 0)),
            participation_type=str(d.get("participation_type", "OFFICIAL")),
            violation=bool(d.get("violation", False)),
            scores=scores,
        )


@dataclass
class SubmissionRecord:
    submission_id: int
    uid: int
    user_name: str
    problem_id: int
    problem_index: str
    status_message: str
    is_accepted: bool
    is_pending: bool
    is_compile_error: bool
    submit_time_ms: int
    language: str = ""
    time_ms: int = 0
    memory_kb: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SubmissionRecord":
        return cls(
            submission_id=int(d.get("submission_id", 0)),
            uid=int(d.get("uid", 0)),
            user_name=str(d.get("user_name", "")),
            problem_id=int(d.get("problem_id", 0)),
            problem_index=str(d.get("problem_index", "")),
            status_message=str(d.get("status_message", "")),
            is_accepted=bool(d.get("is_accepted", False)),
            is_pending=bool(d.get("is_pending", False)),
            is_compile_error=bool(d.get("is_compile_error", False)),
            submit_time_ms=int(d.get("submit_time_ms", 0)),
            language=str(d.get("language", "")),
            time_ms=int(d.get("time_ms", 0)),
            memory_kb=int(d.get("memory_kb", 0)),
        )


@dataclass
class FilterConfig:
    school_exact: list[str] = field(default_factory=list)
    school_prefix: list[str] = field(default_factory=list)
    school_contains: list[str] = field(default_factory=list)
    username_prefix: list[str] = field(default_factory=list)
    username_contains: list[str] = field(default_factory=list)
    match_mode: str = "OR"  # "OR" or "AND"
    case_insensitive: bool = True
    include_star: bool = True
    exclude_violation: bool = True

    def is_empty(self) -> bool:
        return not (
            self.school_exact
            or self.school_prefix
            or self.school_contains
            or self.username_prefix
            or self.username_contains
        )

    def summary_text(self) -> str:
        parts: list[str] = []
        if self.school_exact:
            parts.append("学校=" + "/".join(self.school_exact))
        if self.school_prefix:
            parts.append("学校前缀=" + "/".join(self.school_prefix))
        if self.school_contains:
            parts.append("学校含=" + "/".join(self.school_contains))
        if self.username_prefix:
            parts.append("队名前缀=" + "/".join(self.username_prefix))
        if self.username_contains:
            parts.append("队名含=" + "/".join(self.username_contains))
        if not parts:
            return "全部参赛选手"
        sep = " 且 " if self.match_mode.upper() == "AND" else " 或 "
        return sep.join(parts)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "FilterConfig":
        return cls(
            school_exact=list(d.get("school_exact", [])),
            school_prefix=list(d.get("school_prefix", [])),
            school_contains=list(d.get("school_contains", [])),
            username_prefix=list(d.get("username_prefix", [])),
            username_contains=list(d.get("username_contains", [])),
            match_mode=str(d.get("match_mode", "OR")).upper(),
            case_insensitive=bool(d.get("case_insensitive", True)),
            include_star=bool(d.get("include_star", True)),
            exclude_violation=bool(d.get("exclude_violation", True)),
        )


@dataclass
class ContestSnapshot:
    meta: ContestMeta
    problems: list[ProblemInfo]
    teams: list[TeamRow]
    submissions: list[SubmissionRecord] = field(default_factory=list)
    fetched_at_ms: int = 0
    filter_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "nowcoder-tools-snapshot-v1",
            "meta": self.meta.to_dict(),
            "problems": [p.to_dict() for p in self.problems],
            "teams": [t.to_dict() for t in self.teams],
            "submissions": [s.to_dict() for s in self.submissions],
            "fetched_at_ms": self.fetched_at_ms,
            "filter_summary": self.filter_summary,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ContestSnapshot":
        return cls(
            meta=ContestMeta.from_dict(d.get("meta", {})),
            problems=[ProblemInfo.from_dict(p) for p in d.get("problems", [])],
            teams=[TeamRow.from_dict(t) for t in d.get("teams", [])],
            submissions=[SubmissionRecord.from_dict(s) for s in d.get("submissions", [])],
            fetched_at_ms=int(d.get("fetched_at_ms", 0)),
            filter_summary=str(d.get("filter_summary", "")),
        )


@dataclass
class BalloonTask:
    key: str  # f"{uid}:{problem_id}"
    uid: int
    user_name: str
    school: str
    seat: str
    problem_id: int
    problem_index: str
    problem_title: str
    balloon_color_name: str
    balloon_color_hex: str
    accepted_time_ms: int
    elapsed_ms: int
    submission_id: int
    global_first_blood: bool
    filtered_first_blood: bool
    participation_type: str = "OFFICIAL"
    delivered: bool = False
    delivered_at_ms: int | None = None
