from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable
from urllib.parse import quote

import requests

from .filters import extract_search_keywords, filter_teams
from .models import (
    ContestMeta,
    ContestSnapshot,
    FilterConfig,
    ProblemInfo,
    ProblemScore,
    SubmissionRecord,
    TeamRow,
)


class NowcoderAPIError(RuntimeError):
    """Raised when Nowcoder API requests fail or return unexpected data."""


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
}

AC_STATUS_SET = {"答案正确", "Accepted", "AC"}
CE_STATUS_SET = {"编译错误", "Compilation Error", "CE", "内部错误", "系统错误", "判题出错", "System Error"}
PENDING_KEYWORDS = ("等待", "评判", "运行", "队列", "封榜", "Pending", "Judging", "Running", "Frozen")


def parse_contest_id(raw: str) -> int:
    """Extract numeric Nowcoder contest ID from either an integer string or full URL."""
    s = (raw or "").strip()
    if not s:
        raise NowcoderAPIError("请输入牛客比赛 ID 或比赛链接。")
    if s.isdigit():
        return int(s)
    m = re.search(r"/acm/contest/(\d+)", s)
    if m:
        return int(m.group(1))
    m2 = re.search(r"[?&]id=(\d+)", s)
    if m2:
        return int(m2.group(1))
    raise NowcoderAPIError(f"无法从「{s}」中识别牛客比赛 ID（示例：145170 或 https://ac.nowcoder.com/acm/contest/145170）。")


def normalize_cookie(cookie: str) -> str:
    """Clean and sanitize a Cookie string pasted from Chrome/Edge DevTools or cURL.

    Handles:
      - Leading 'Cookie:', 'Cookie\\t', 'Cookie\\n' prefixes
      - Full cURL commands containing `-H 'cookie: ...'` or `-b '...'`
      - Multi-line wrapped pastes or multiple pasted header lines (extracts the Cookie line)
      - Non-ASCII / Chinese / Unicode characters (percent-encoded so Python http.client never
        raises `UnicodeEncodeError: 'latin-1' codec can't encode ...`)
      - Control characters / stray whitespace that trigger requests.InvalidHeader
    """
    raw = (cookie or "").strip()
    if not raw:
        return ""

    # 1. If user pasted a `curl` command from DevTools ("Copy as cURL"), extract its cookie header
    if raw.lower().startswith("curl "):
        m_curl = re.search(r"""(?:-H|--header)\s+['"]cookie:\s*([^'"]+)['"]""", raw, re.I)
        if not m_curl:
            m_curl = re.search(r"""(?:-b|--cookie)\s+['"]([^'"]+)['"]""", raw, re.I)
        if m_curl:
            raw = m_curl.group(1).strip()

    # 2. If user pasted multiple Request Headers lines, locate the Cookie header block
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) > 1:
        # Check if lines look like "Header-Name: value" pairs (e.g. Cache-Control / Accept / Cookie)
        cookie_idx = next(
            (i for i, ln in enumerate(lines) if re.match(r"^cookie\s*[:\t]?\s*$", ln, re.I) or re.match(r"^cookie\s*[:\t]\s*\S", ln, re.I)),
            None,
        )
        if cookie_idx is not None:
            first = re.sub(r"^cookie\s*[:\t]?\s*", "", lines[cookie_idx], flags=re.I).strip()
            collected = [first] if first else []
            for nxt in lines[cookie_idx + 1 :]:
                # Stop if another HTTP header name starts (e.g. "Host: ...", "User-Agent: ...", "Referer")
                if re.match(r"^[A-Za-z][A-Za-z0-9-]{1,30}\s*:\s*", nxt) and "=" not in nxt.split(":", 1)[0]:
                    break
                collected.append(nxt)
            raw = " ".join(collected)
        else:
            # Visual line-wrapping inside a single Cookie value from DevTools: join cleanly
            joined = ""
            for ln in lines:
                if not joined:
                    joined = ln
                elif joined.endswith(";") or ln.startswith(";"):
                    joined += " " + ln
                elif "=" in ln and ";" in joined.split()[-1]:
                    joined += " " + ln
                else:
                    # Could be mid-token wrap or next pair; if ln has no '=' or joined ends with '=', glue directly
                    joined += ln
            raw = joined

    # 3. Strip leading "Cookie:" / "Cookie\t" / "Cookie "
    raw = re.sub(r"^cookie\s*[:\t]\s*", "", raw, flags=re.I).strip()
    if raw.lower().startswith("cookie "):
        raw = raw[7:].strip()

    # 4. Split by ';' and keep valid `name=value` pairs, sanitizing non-ASCII & control chars
    cleaned_pairs: list[str] = []
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = re.sub(r"[\x00-\x20\x7f]+", "", k.strip())
        # Remove control chars from value
        v = re.sub(r"[\x00-\x1f\x7f]+", "", v.strip())
        if not k:
            continue
        # Percent-encode any non-ASCII char in key or value so latin-1 header encoding NEVER fails
        if any(ord(ch) > 127 for ch in k):
            k = quote(k, safe="-_.!~*'()")
        if any(ord(ch) > 127 for ch in v):
            v = "".join(ch if ord(ch) <= 127 else quote(ch, safe="") for ch in v)
        cleaned_pairs.append(f"{k}={v}")

    return "; ".join(cleaned_pairs)


def _extract_balanced_json(text: str, marker: str) -> dict[str, Any] | None:
    idx = text.find(marker)
    if idx < 0:
        return None
    brace_start = text.find("{", idx + len(marker))
    if brace_start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(brace_start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                blob = text[brace_start : i + 1]
                try:
                    return json.loads(blob)
                except json.JSONDecodeError:
                    return None
    return None


class NowcoderClient:
    """HTTP client for Nowcoder ACM contest internal JSON APIs.

    Verified endpoints:
      1. GET https://ac.nowcoder.com/acm/contest/{id}
         -> window.pageInfo (contest title, startTime, endTime, isTeamSignUp, etc.)
      2. GET https://ac.nowcoder.com/acm/contest/problem-list?id={id}
         -> problem index + title metadata
      3. GET https://ac.nowcoder.com/acm-heavy/acm/contest/real-time-rank-data
         -> limit=0 returns full pagination (page 1..pageCount, pageSize=50),
            optional searchUserName filters school & userName server-side
      4. GET https://ac.nowcoder.com/acm-heavy/acm/contest/status-list
         -> submission history (statusMessage, submitTime, submissionId, problemId, userId)
    """

    BASE = "https://ac.nowcoder.com"
    WWW_BASE = "https://www.nowcoder.com"
    RANK_API = f"{BASE}/acm-heavy/acm/contest/real-time-rank-data"
    STATUS_API = f"{BASE}/acm-heavy/acm/contest/status-list"
    PROBLEM_API = f"{BASE}/acm/contest/problem-list"
    ADMIN_PARTICIPANTS_API = f"{BASE}/acm/contest/admin/participants/list"
    OFFICIAL_BALLOON_API = f"{WWW_BASE}/problem/tracker/acm/submission/list"

    # Process-wide 3-minute cache for admin participants/list (prevents 60-page/10s WAF storm!)
    _PARTICIPANTS_CACHE: dict[tuple[int, str], tuple[float, dict[int, dict[str, Any]]]] = {}
    _PARTICIPANTS_CACHE_LOCK = threading.Lock()

    def __init__(self, cookie: str = "", timeout: float = 12.0) -> None:
        self.timeout = timeout
        self._cookie_clean: str = ""
        self._tls = threading.local()
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.set_cookie(cookie)

    def _thread_session(self) -> requests.Session:
        """Return a thread-local requests.Session so ThreadPoolExecutor never races on RequestsCookieJar!"""
        s = getattr(self._tls, "session", None)
        if s is None:
            s = requests.Session()
            s.headers.update(DEFAULT_HEADERS)
            if self._cookie_clean:
                s.headers["Cookie"] = self._cookie_clean
            self._tls.session = s
        return s

    def set_cookie(self, cookie: str) -> None:
        cleaned = normalize_cookie(cookie)
        self._cookie_clean = cleaned
        if cleaned:
            self.session.headers["Cookie"] = cleaned
        else:
            self.session.headers.pop("Cookie", None)
        # Reset current thread's session header too
        s = getattr(self._tls, "session", None)
        if s is not None:
            if cleaned:
                s.headers["Cookie"] = cleaned
            else:
                s.headers.pop("Cookie", None)

    def _headers_for(self, contest_id: int) -> dict[str, str]:
        return {"Referer": f"{self.BASE}/acm/contest/{contest_id}"}

    def _get_json(
        self,
        url: str,
        params: dict[str, Any],
        contest_id: int,
        referer: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Referer": referer} if referer else self._headers_for(contest_id)
        try:
            resp = self._thread_session().get(
                url,
                params=params,
                headers=headers,
                timeout=self.timeout,
            )
        except (requests.RequestException, UnicodeEncodeError, ValueError) as exc:
            raise NowcoderAPIError(f"请求牛客接口失败：{exc}") from exc

        if resp.status_code == 403:
            raise NowcoderAPIError("牛客返回 403 拒绝访问：可能需要填写登录 Cookie，或请求过于频繁触发风控。")
        if resp.status_code != 200:
            raise NowcoderAPIError(f"牛客接口 HTTP 异常：状态码 {resp.status_code}")

        ct = (resp.headers.get("Content-Type") or "").lower()
        text_head = resp.text[:200].lstrip()
        if "json" not in ct and text_head.startswith("<"):
            raise NowcoderAPIError(
                "牛客返回了网页而非 JSON（可能需要登录 Cookie、比赛设置了密码，或触发了安全验证）。"
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise NowcoderAPIError(f"解析牛客 JSON 响应失败：{exc}") from exc

        code = payload.get("code")
        if code not in (0, None):
            msg = payload.get("msg") or payload.get("message") or f"code={code}"
            endpoint = url.rsplit("/", 1)[-1]
            hint = "（请检查比赛 ID 是否存在；若为私有/加密比赛请填入有效 Cookie）"
            if contest_id == 999999:
                hint = "（999999 是内置演示赛编号，请先改为真实牛客比赛 ID，例如 145170！）"
            raise NowcoderAPIError(f"牛客接口 [{endpoint}]（比赛 #{contest_id}）返回错误：{msg}{hint}")
        return payload

    def fetch_contest_meta(self, contest_id: int) -> ContestMeta:
        """Fetch contest title and timing info from contest HTML window.pageInfo."""
        meta = ContestMeta(contest_id=contest_id, title=f"牛客比赛 #{contest_id}")
        try:
            resp = self.session.get(
                f"{self.BASE}/acm/contest/{contest_id}",
                headers={"Referer": f"{self.BASE}/acm/contest/vip-index"},
                timeout=self.timeout,
            )
            if resp.status_code == 200:
                pi = _extract_balanced_json(resp.text, "window.pageInfo")
                if isinstance(pi, dict):
                    meta.title = str(
                        pi.get("name")
                        or pi.get("competitionName_var")
                        or meta.title
                    ).strip()
                    if pi.get("startTime"):
                        meta.begin_time_ms = int(pi["startTime"])
                    if pi.get("endTime"):
                        meta.end_time_ms = int(pi["endTime"])
                    meta.is_team = bool(pi.get("isTeamSignUp", False))
                    meta.is_finished = bool(pi.get("isFinished", False))
                    setting = pi.get("settingInfo")
                    if isinstance(setting, dict):
                        for k in ("rankFrozenMinute", "freezeMinutes", "freezeTime", "sealMinutes"):
                            val = setting.get(k)
                            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 <= val <= 300:
                                meta.freeze_duration_min = int(val)
                                break
        except (requests.RequestException, UnicodeEncodeError, ValueError, TypeError):
            # Non-fatal: real-time-rank-data also provides begin/end timestamps.
            pass
        return meta

    def fetch_problem_titles(self, contest_id: int) -> dict[int, tuple[str, str]]:
        """Return mapping {problem_id: (index_str, title_str)} from problem-list API."""
        result: dict[int, tuple[str, str]] = {}
        try:
            payload = self._get_json(self.PROBLEM_API, {"id": contest_id}, contest_id)
            raw_d = payload.get("data")
            rows = raw_d.get("data") if isinstance(raw_d, dict) else (raw_d if isinstance(raw_d, list) else [])
            for item in rows or []:
                if not isinstance(item, dict):
                    continue
                pid = int(item.get("problemId") or 0)
                if pid:
                    idx = str(item.get("index", "")).strip()
                    title = str(item.get("title", "")).strip()
                    result[pid] = (idx, title)
        except (NowcoderAPIError, ValueError, TypeError):
            pass
        return result

    def _fetch_rank_page(
        self,
        contest_id: int,
        page: int,
        only_contest_rank: bool = True,
        search_user_name: str = "",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "id": contest_id,
            "page": page,
            "limit": 0,  # CRITICAL: limit=0 tells Nowcoder not to truncate total rankCount!
            "rankScope": "ALL",
            "onlyContestRank": "true" if only_contest_rank else "false",
        }
        if search_user_name:
            params["searchUserName"] = search_user_name
        payload = self._get_json(self.RANK_API, params, contest_id)
        return payload.get("data") or {}

    @staticmethod
    def _parse_problems(
        problem_data: list[dict[str, Any]],
        title_map: dict[int, tuple[str, str]],
    ) -> list[ProblemInfo]:
        problems: list[ProblemInfo] = []
        for idx_i, p in enumerate(problem_data):
            pid = int(p.get("problemId") or 0)
            fallback_idx = chr(ord("A") + idx_i) if idx_i < 26 else str(idx_i + 1)
            raw_name = str(p.get("name") or fallback_idx).strip()
            t_idx, t_title = title_map.get(pid, (raw_name, ""))
            problems.append(
                ProblemInfo(
                    problem_id=pid,
                    index=raw_name or t_idx or fallback_idx,
                    title=t_title,
                    accepted_count=int(p.get("acceptedCount", 0) or 0),
                    submit_count=int(p.get("submitCount", 0) or 0),
                )
            )
        return problems

    @staticmethod
    def _parse_team_row(
        raw: dict[str, Any],
        problems: list[ProblemInfo],
    ) -> TeamRow:
        pid_to_index = {p.problem_id: p.index for p in problems}
        scores: dict[int, ProblemScore] = {}
        raw_score_list = raw.get("scoreList") or []
        for idx_i, item in enumerate(raw_score_list):
            pid = int(item.get("problemId", 0) or 0)
            if not pid and idx_i < len(problems):
                pid = problems[idx_i].problem_id
            p_index = pid_to_index.get(pid, problems[idx_i].index if idx_i < len(problems) else str(idx_i + 1))
            scores[pid] = ProblemScore(
                problem_id=pid,
                problem_index=p_index,
                submitted=bool(item.get("submit", False)),
                accepted=bool(item.get("accepted", False)),
                accepted_time_ms=int(item.get("acceptedTime", 0) or 0),
                failed_count=int(item.get("failedCount", 0) or 0),
                first_blood=bool(item.get("firstBlood", False)),
                waiting_judge_count=int(item.get("waitingJudgeCount", 0) or 0),
                finish_judge=bool(item.get("finishJudge", True)),
                submission_id=int(item.get("submissionId", 0) or 0),
                score=float(item.get("score", 0.0) or 0.0),
            )
        return TeamRow(
            uid=int(raw.get("uid", 0) or 0),
            user_name=str(raw.get("userName") or "").strip(),
            school=str(raw.get("school") or "").strip(),
            is_team=bool(raw.get("team", False)),
            ranking=int(raw.get("ranking", 0) or 0),
            accepted_count=int(raw.get("acceptedCount", 0) or 0),
            penalty_time_ms=int(raw.get("penaltyTime", 0) or 0),
            participation_type=str(raw.get("participationType") or "OFFICIAL"),
            violation=bool(raw.get("violation", False)),
            scores=scores,
        )

    def fetch_rank_snapshot(
        self,
        contest_id: int,
        filter_cfg: FilterConfig | None = None,
        fast_search: bool = False,
        only_contest_rank: bool = True,
        include_titles: bool = True,
        max_workers: int = 4,
        progress_cb: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ContestSnapshot:
        """Fetch contest metadata, problem list, and leaderboard rows (full or fast-searched)."""
        if progress_cb:
            progress_cb(f"正在连接牛客比赛 #{contest_id} ...")

        meta = self.fetch_contest_meta(contest_id)
        title_map = self.fetch_problem_titles(contest_id) if include_titles else {}

        keywords: list[str] = []
        if fast_search and filter_cfg is not None:
            keywords = extract_search_keywords(filter_cfg)

        problems: list[ProblemInfo] = []
        teams_by_uid: dict[int, TeamRow] = {}
        basic_info_seen: dict[str, Any] = {}

        def _check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise NowcoderAPIError("已取消拉取。")

        def _consume_page(page_data: dict[str, Any]) -> None:
            nonlocal problems, basic_info_seen
            if not basic_info_seen and page_data.get("basicInfo"):
                basic_info_seen = dict(page_data["basicInfo"])
            if not problems and page_data.get("problemData"):
                problems = self._parse_problems(page_data["problemData"], title_map)
            for row in page_data.get("rankData") or []:
                team = self._parse_team_row(row, problems)
                if team.uid not in teams_by_uid:
                    teams_by_uid[team.uid] = team

        contest_not_started = False
        try:
            if keywords:
                # Fast server-assisted mode: query searchUserName per keyword
                for kw_idx, kw in enumerate(keywords, start=1):
                    _check_cancel()
                    if progress_cb:
                        progress_cb(f"快速检索 ({kw_idx}/{len(keywords)}): {kw} ...")
                    p1 = self._fetch_rank_page(contest_id, 1, only_contest_rank, search_user_name=kw)
                    _consume_page(p1)
                    page_count = int((p1.get("basicInfo") or {}).get("pageCount", 1) or 1)
                    for p in range(2, page_count + 1):
                        _check_cancel()
                        if progress_cb:
                            progress_cb(f"快速检索 [{kw}] 第 {p}/{page_count} 页 ...")
                        px = self._fetch_rank_page(contest_id, p, only_contest_rank, search_user_name=kw)
                        _consume_page(px)
                        time.sleep(0.08)
            else:
                # Full-board pagination
                _check_cancel()
                if progress_cb:
                    progress_cb("正在获取榜单第 1 页 ...")
                p1 = self._fetch_rank_page(contest_id, 1, only_contest_rank)
                _consume_page(p1)
                bi = p1.get("basicInfo") or {}
                page_count = int(bi.get("pageCount", 1) or 1)
                meta.total_rank_count = int(bi.get("rankCount", len(teams_by_uid)) or 0)
                if p1.get("isContestFinished") is not None:
                    meta.is_finished = bool(p1.get("isContestFinished"))

                if page_count > 1:
                    workers = max(1, min(max_workers, page_count - 1))
                    done_pages = 1
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = {}
                        for p in range(2, page_count + 1):
                            _check_cancel()
                            futures[pool.submit(self._fetch_rank_page, contest_id, p, only_contest_rank)] = p
                        for fut in as_completed(futures):
                            _check_cancel()
                            px = fut.result()
                            _consume_page(px)
                            done_pages += 1
                            if progress_cb:
                                progress_cb(f"正在拉取全站榜单：{done_pages}/{page_count} 页（已收集 {len(teams_by_uid)} 人）")
        except NowcoderAPIError as exc:
            err_s = str(exc)
            if any(k in err_s for k in ("尚未开始", "未开始", "not started", "Not Started")):
                contest_not_started = True
                if progress_cb:
                    progress_cb("比赛尚未开始，正在预拉取报名名单与比赛元数据...")
                # Pre-contest crawl: pull problems (if visible) and registered teams via admin participants/list!
                if not problems and title_map:
                    problems = [
                        ProblemInfo(problem_id=pid, index=idx_s, title=ttl)
                        for pid, (idx_s, ttl) in sorted(title_map.items(), key=lambda kv: kv[1][0])
                    ]
                p_map = self.fetch_admin_participants(contest_id)
                for uid, pinfo in p_map.items():
                    if uid in teams_by_uid:
                        continue
                    raw_name = str(pinfo.get("name") or "").strip()
                    display_name = raw_name or f"UID_{uid}"
                    teams_by_uid[uid] = TeamRow(
                        uid=uid,
                        user_name=display_name,
                        school=str(pinfo.get("school") or ""),
                        is_team=bool(pinfo.get("is_team", False)),
                        ranking=len(teams_by_uid) + 1,
                        accepted_count=0,
                        penalty_time_ms=0,
                        participation_type=str(pinfo.get("participation_type") or "OFFICIAL"),
                        violation=bool(pinfo.get("violation", False)),
                        scores={p.problem_id: ProblemScore(problem_id=p.problem_id, problem_index=p.index) for p in problems},
                    )
                meta.total_rank_count = len(teams_by_uid)
                meta.is_finished = False
            else:
                raise

        # Fill timing metadata from basicInfo if needed
        if basic_info_seen:
            if basic_info_seen.get("contestBeginTime"):
                meta.begin_time_ms = int(basic_info_seen["contestBeginTime"])
            if basic_info_seen.get("contestEndTime"):
                meta.end_time_ms = int(basic_info_seen["contestEndTime"])
            if basic_info_seen.get("rankType"):
                meta.rank_type = str(basic_info_seen["rankType"])
            if not meta.total_rank_count:
                meta.total_rank_count = int(basic_info_seen.get("rankCount", len(teams_by_uid)) or len(teams_by_uid))

        if not problems and title_map:
            problems = [
                ProblemInfo(problem_id=pid, index=idx_s, title=ttl)
                for pid, (idx_s, ttl) in sorted(title_map.items(), key=lambda kv: kv[1][0])
            ]

        all_teams = sorted(
            teams_by_uid.values(),
            key=lambda t: (
                t.ranking if t.ranking > 0 else 10**9,
                -t.accepted_count,
                t.penalty_time_ms,
                t.uid,
            ),
        )

        if filter_cfg is not None:
            matched_teams = filter_teams(all_teams, filter_cfg)
            filter_summary = filter_cfg.summary_text()
        else:
            matched_teams = all_teams
            filter_summary = "全部参赛选手"

        if contest_not_started:
            filter_summary = f"{filter_summary}（未开赛·已预连接）"

        return ContestSnapshot(
            meta=meta,
            problems=problems,
            teams=matched_teams,
            submissions=[],
            fetched_at_ms=int(time.time() * 1000),
            filter_summary=filter_summary,
        )

    def fetch_status_page(
        self,
        contest_id: int,
        page: int = 1,
        page_size: int = 50,
        status_type_filter: int | None = None,
        search_user_name: str = "",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "id": contest_id,
            "page": page,
            "pageSize": page_size,
        }
        if status_type_filter is not None:
            params["statusTypeFilter"] = status_type_filter
        if search_user_name:
            params["searchUserName"] = search_user_name
        payload = self._get_json(self.STATUS_API, params, contest_id)
        return payload.get("data") or {}

    @staticmethod
    def _parse_submission(row: dict[str, Any]) -> SubmissionRecord:
        msg = str(row.get("statusMessage") or "").strip()
        is_ac = msg in AC_STATUS_SET
        is_ce = msg in CE_STATUS_SET
        is_pending = (not is_ac) and any(kw in msg for kw in PENDING_KEYWORDS)
        return SubmissionRecord(
            submission_id=int(row.get("submissionId", 0) or 0),
            uid=int(row.get("userId", 0) or 0),
            user_name=str(row.get("userName") or "").strip(),
            problem_id=int(row.get("problemId", 0) or 0),
            problem_index=str(row.get("index") or "").strip(),
            status_message=msg,
            is_accepted=is_ac,
            is_pending=is_pending,
            is_compile_error=is_ce,
            submit_time_ms=int(row.get("submitTime", 0) or 0),
            language=str(row.get("displayLanguage") or row.get("language") or ""),
            time_ms=int(row.get("time", 0) or 0),
            memory_kb=int(row.get("memory", 0) or 0),
        )

    def fetch_submissions_for_teams(
        self,
        contest_id: int,
        teams: list[TeamRow],
        begin_time_ms: int = 0,
        end_time_ms: int = 0,
        max_pages_per_team: int = 3,
        progress_cb: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> list[SubmissionRecord]:
        """Fetch submission histories for matched teams to reconstruct frozen WA/AC attempts accurately."""
        uid_set = {t.uid for t in teams}
        subs_by_id: dict[int, SubmissionRecord] = {}

        def _in_window(sub: SubmissionRecord) -> bool:
            if sub.uid not in uid_set:
                return False
            if begin_time_ms > 0 and sub.submit_time_ms < begin_time_ms:
                return False
            if end_time_ms > 0 and sub.submit_time_ms > end_time_ms:
                return False
            return True

        # Strategy:
        # 1. Probe page 1 globally first. Logged-in contest admins are
        #    NOT capped at 200 rows — global status-list returns ALL contest submissions!
        # 2. If global status-list is uncapped & <= 120 pages (6,000 submissions), fetch globally
        #    with polite 4-worker concurrency (fast & immune to short usernames like "1" or ","!).
        # 3. Otherwise (guest 200-row cap or ultra-huge contest), query per matched team.
        use_global = True
        try:
            p1 = self.fetch_status_page(contest_id, page=1, page_size=50)
        except NowcoderAPIError as exc:
            if any(k in str(exc) for k in ("尚未开始", "未开始", "not started", "Not Started")):
                return []
            raise
        bi = p1.get("basicInfo") or {}
        total_pages = int(bi.get("pageCount", 1) or 1)
        status_count = int(bi.get("statusCount", 0) or 0)

        looks_capped = (status_count == 200 and total_pages == 4 and len(teams) <= 80)
        if looks_capped or (total_pages > 120 and 0 < len(teams) <= 80):
            use_global = False

        if use_global:
            pages = min(120, total_pages)
            for raw in p1.get("data") or []:
                sub = self._parse_submission(raw)
                if _in_window(sub):
                    subs_by_id[sub.submission_id] = sub
            if pages > 1:
                workers = min(4, pages - 1)
                done_p = 1
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {}
                    for p in range(2, pages + 1):
                        if cancel_event is not None and cancel_event.is_set():
                            raise NowcoderAPIError("已取消拉取提交记录。")
                        futs[pool.submit(self.fetch_status_page, contest_id, p, 50)] = p
                    for fut in as_completed(futs):
                        if cancel_event is not None and cancel_event.is_set():
                            raise NowcoderAPIError("已取消拉取提交记录。")
                        px = fut.result()
                        for raw in px.get("data") or []:
                            sub = self._parse_submission(raw)
                            if _in_window(sub):
                                subs_by_id[sub.submission_id] = sub
                        done_p += 1
                        if progress_cb:
                            progress_cb(f"正在拉取全量提交记录 {done_p}/{pages} 页（总 {status_count} 条）...")
        else:
            per_team_cap = max(max_pages_per_team, 8)
            for idx, team in enumerate(teams, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    raise NowcoderAPIError("已取消拉取提交记录。")
                if progress_cb:
                    progress_cb(f"正在还原提交记录 ({idx}/{len(teams)}): {team.user_name}")
                try:
                    tp1 = self.fetch_status_page(contest_id, page=1, page_size=50, search_user_name=team.user_name)
                except NowcoderAPIError:
                    continue
                pages = min(per_team_cap, int((tp1.get("basicInfo") or {}).get("pageCount", 1) or 1))
                for raw in tp1.get("data") or []:
                    sub = self._parse_submission(raw)
                    if _in_window(sub):
                        subs_by_id[sub.submission_id] = sub
                for p in range(2, pages + 1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise NowcoderAPIError("已取消拉取提交记录。")
                    try:
                        px = self.fetch_status_page(contest_id, page=p, page_size=50, search_user_name=team.user_name)
                    except NowcoderAPIError:
                        break
                    for raw in px.get("data") or []:
                        sub = self._parse_submission(raw)
                        if _in_window(sub):
                            subs_by_id[sub.submission_id] = sub
                    time.sleep(0.06)
                time.sleep(0.05)

        return sorted(subs_by_id.values(), key=lambda s: (s.submit_time_ms, s.submission_id))

    def fetch_admin_participants(
        self,
        contest_id: int,
        max_pages: int = 60,
        use_cache: bool = True,
    ) -> dict[int, dict[str, Any]]:
        """Fetch admin participants list (/acm/contest/admin/participants/list) to enrich school & signup info.

        CRITICAL: In Nowcoder's participants/list payload, `subjectId` is the user/team UID
        matching `real-time-rank-data[].uid`, whereas `id` is only the signup record row ID!
        Silently returns empty dict if current Cookie does not have admin permission.
        Cached for 180s per (contest_id, cookie) to avoid 60-page/10s WAF storms during live polling.
        """
        if "Cookie" not in self.session.headers:
            return {}
        cache_key = (contest_id, self._cookie_clean)
        if use_cache:
            with self._PARTICIPANTS_CACHE_LOCK:
                cached = self._PARTICIPANTS_CACHE.get(cache_key)
                if cached is not None and (time.monotonic() - cached[0]) < 180.0:
                    return dict(cached[1])
        info_by_uid: dict[int, dict[str, Any]] = {}
        try:
            p1 = self._get_json(
                self.ADMIN_PARTICIPANTS_API,
                {"contestId": contest_id, "scope": "ALL", "search": "", "page": 1, "pageSize": 50, "refresh": "false"},
                contest_id,
            )
        except NowcoderAPIError:
            return {}

        data1 = p1.get("data") or {}
        page_count = min(max_pages, int(data1.get("pageCount", 1) or 1))

        def _consume(rows: list[dict[str, Any]]) -> None:
            for r in rows:
                # MUST prefer subjectId (the real user/team uid), NOT signup record id!
                uid = int(r.get("subjectId") or r.get("userId") or r.get("uid") or 0)
                if not uid:
                    continue
                extra = r.get("info") or {}
                info_by_uid[uid] = {
                    "school": str(extra.get("school") or "").strip(),
                    "comment": str(extra.get("comment") or "").strip(),
                    "name": str(r.get("name") or "").strip(),
                    "has_submit": bool(r.get("hasSubmit", False)),
                    "is_team": bool(r.get("team", False)),
                    "participation_type": str(r.get("participationType") or "OFFICIAL"),
                    "violation": bool(r.get("violation", False)),
                }

        _consume(data1.get("rows") or [])
        if page_count > 1:
            workers = min(4, page_count - 1)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {
                    pool.submit(
                        self._get_json,
                        self.ADMIN_PARTICIPANTS_API,
                        {"contestId": contest_id, "scope": "ALL", "search": "", "page": page, "pageSize": 50, "refresh": "false"},
                        contest_id,
                    ): page
                    for page in range(2, page_count + 1)
                }
                for fut in as_completed(futs):
                    try:
                        px = fut.result()
                        _consume((px.get("data") or {}).get("rows") or [])
                    except NowcoderAPIError:
                        pass
        if use_cache and info_by_uid:
            with self._PARTICIPANTS_CACHE_LOCK:
                if len(self._PARTICIPANTS_CACHE) > 32:
                    self._PARTICIPANTS_CACHE.clear()
                self._PARTICIPANTS_CACHE[cache_key] = (time.monotonic(), dict(info_by_uid))
        return info_by_uid

    def fetch_official_balloon_records(
        self,
        contest_id: int,
        max_pages: int = 80,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch all accepted records from Nowcoder's official admin balloon tracker API.

        Crucially, this admin endpoint returns REAL accepted submissions even while the
        public `real-time-rank-data` scoreboard is FROZEN!
        """
        if "Cookie" not in self.session.headers:
            return []
        records: list[dict[str, Any]] = []
        tracker_referer = f"{self.WWW_BASE}/problem/tracker/acm/submission?contestId={contest_id}"
        for page in range(1, max_pages + 1):
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                payload = self._get_json(
                    self.OFFICIAL_BALLOON_API,
                    {
                        "contestId": contest_id,
                        "problemId": 0,
                        "userId": 0,
                        "acceptedOnly": "true",
                        "unsentOnly": "false",
                        "page": page,
                        "limit": 100,
                    },
                    contest_id,
                    referer=tracker_referer,
                )
            except NowcoderAPIError:
                break
            data = payload.get("data") or {}
            subs = data.get("submissions") or []
            records.extend(subs)
            total = int(data.get("total") or 0)
            if not subs or page * 100 >= total:
                break
            time.sleep(0.05)
        return records

    def fetch_official_balloon_sent_keys(
        self,
        contest_id: int,
        max_pages: int = 80,
        cancel_event: threading.Event | None = None,
    ) -> set[str]:
        """Fetch already-delivered (uid:problemId) keys from Nowcoder's official admin balloon tracker API."""
        sent_keys: set[str] = set()
        for s in self.fetch_official_balloon_records(contest_id, max_pages=max_pages, cancel_event=cancel_event):
            if s.get("balloonSent"):
                uid = int(s.get("userId") or 0)
                pid = int(s.get("problemId") or 0)
                if uid and pid:
                    sent_keys.add(f"{uid}:{pid}")
        return sent_keys

    def merge_frozen_acs_from_admin_apis(
        self,
        contest_id: int,
        snapshot: ContestSnapshot,
        only_contest_rank: bool = True,
        filter_cfg: FilterConfig | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[int, set[str]]:
        """Bypass frozen `real-time-rank-data` by merging real AC verdicts from admin APIs.

        During Nowcoder's freeze period, `real-time-rank-data` may hide frozen ACs as
        `accepted=False, waitingJudgeCount>0`. For logged-in admins, both:
          1) `/problem/tracker/acm/submission/list?acceptedOnly=true` (official balloon tracker)
          2) `/acm-heavy/acm/contest/status-list?statusTypeFilter=5` (admin AC status list)
        still reveal real AC submissions!

        Returns (merged_ac_count, official_balloon_sent_keys).
        """
        if "Cookie" not in self.session.headers:
            return 0, set()
        if cancel_event is not None and cancel_event.is_set():
            return 0, set()

        begin_ms = snapshot.meta.begin_time_ms
        end_ms = snapshot.meta.end_time_ms if only_contest_rank else 0
        prob_by_id = {p.problem_id: p for p in snapshot.problems}
        teams_by_uid = {t.uid: t for t in snapshot.teams}
        p_map = self.fetch_admin_participants(contest_id)

        # Enrich existing teams' schools BEFORE filter check so school filter works accurately!
        for t in snapshot.teams:
            pinfo = p_map.get(t.uid)
            if pinfo and not t.school and pinfo.get("school"):
                t.school = str(pinfo["school"])

        # Collect earliest real AC per (uid, problem_id)
        ac_best: dict[tuple[int, int], tuple[int, int, str]] = {}  # (uid, pid) -> (submit_ms, sub_id, user_name)
        sent_keys: set[str] = set()

        # Source 1: Official admin balloon tracker API
        tracker_rows = (
            self.fetch_official_balloon_records(contest_id, cancel_event=cancel_event)
            if cancel_event is not None
            else self.fetch_official_balloon_records(contest_id)
        )
        for s in tracker_rows:
            uid = int(s.get("userId") or 0)
            pid = int(s.get("problemId") or 0)
            ts = int(s.get("submitTime") or 0)
            if 0 < ts < 10_000_000_000:
                ts *= 1000
            sid = int(s.get("submissionId") or 0)
            uname = str(s.get("userName") or "").strip()
            if not uid or not pid:
                continue
            if s.get("balloonSent"):
                sent_keys.add(f"{uid}:{pid}")
            if not s.get("accepted"):
                continue
            if begin_ms > 0 and ts > 0 and ts < begin_ms:
                continue
            if end_ms > 0 and ts > end_ms:
                continue
            prev = ac_best.get((uid, pid))
            if prev is None or (ts > 0 and (prev[0] == 0 or ts < prev[0])):
                ac_best[(uid, pid)] = (ts, sid, uname)

        # Source 2: Supplement via admin `status-list?statusTypeFilter=5` (AC only)
        # Check unmatched waiting cells ONLY on teams matching filter_cfg (avoids 60-page WAF storm
        # triggered by unrelated schools' frozen WA attempts!).
        if filter_cfg is not None and not filter_cfg.is_empty():
            from .filters import filter_teams
            check_teams = filter_teams(snapshot.teams, filter_cfg)
        else:
            check_teams = snapshot.teams
        has_unmatched_waiting = any(
            (not sc.accepted) and sc.waiting_judge_count > 0 and ((t.uid, pid) not in ac_best)
            for t in check_teams
            for pid, sc in t.scores.items()
        )
        if ((not tracker_rows) or has_unmatched_waiting) and not (cancel_event is not None and cancel_event.is_set()):
            try:
                p1 = self.fetch_status_page(contest_id, page=1, page_size=50, status_type_filter=5)
                pages = min(60, int((p1.get("basicInfo") or {}).get("pageCount", 1) or 1))
                all_ac_raw = list(p1.get("data") or [])
                if pages > 1 and not (cancel_event is not None and cancel_event.is_set()):
                    workers = min(4, pages - 1)
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futs = {
                            pool.submit(self.fetch_status_page, contest_id, pg, 50, 5): pg
                            for pg in range(2, pages + 1)
                        }
                        for fut in as_completed(futs):
                            if cancel_event is not None and cancel_event.is_set():
                                break
                            try:
                                px = fut.result()
                                all_ac_raw.extend(px.get("data") or [])
                            except NowcoderAPIError:
                                pass
                for row in all_ac_raw:
                    sub = self._parse_submission(row)
                    if not sub.is_accepted:
                        continue
                    ts_sub = sub.submit_time_ms
                    if 0 < ts_sub < 10_000_000_000:
                        ts_sub *= 1000
                    if begin_ms > 0 and ts_sub < begin_ms:
                        continue
                    if end_ms > 0 and ts_sub > end_ms:
                        continue
                    prev = ac_best.get((sub.uid, sub.problem_id))
                    if prev is None or (ts_sub > 0 and (prev[0] == 0 or ts_sub < prev[0])):
                        ac_best[(sub.uid, sub.problem_id)] = (ts_sub, sub.submission_id, sub.user_name)
            except NowcoderAPIError:
                pass

        merged_cnt = 0
        for (uid, pid), (ts, sid, uname) in ac_best.items():
            team = teams_by_uid.get(uid)
            if team is None:
                # Team had their very first AC during freeze and wasn't in frozen rankData yet!
                pinfo = p_map.get(uid) or {}
                school = str(pinfo.get("school") or "")
                display_name = uname or str(pinfo.get("name") or f"UID_{uid}")
                team = TeamRow(
                    uid=uid,
                    user_name=display_name,
                    school=school,
                    is_team=bool(pinfo.get("is_team", False)),
                    ranking=len(snapshot.teams) + 1,
                    accepted_count=0,
                    penalty_time_ms=0,
                    participation_type=str(pinfo.get("participation_type") or "OFFICIAL"),
                    violation=bool(pinfo.get("violation", False)),
                    scores={p.problem_id: ProblemScore(problem_id=p.problem_id, problem_index=p.index) for p in snapshot.problems},
                )
                snapshot.teams.append(team)
                teams_by_uid[uid] = team

            sc = team.scores.get(pid)
            if sc is None:
                p_idx = prob_by_id[pid].index if pid in prob_by_id else str(pid)
                sc = ProblemScore(problem_id=pid, problem_index=p_idx)
                team.scores[pid] = sc

            if not sc.accepted:
                sc.submitted = True
                sc.accepted = True
                sc.accepted_time_ms = ts
                sc.submission_id = sid
                sc.waiting_judge_count = 0
                sc.finish_judge = True
                team.accepted_count += 1
                merged_cnt += 1

        return merged_cnt, sent_keys

    def enrich_teams_with_admin_participants(
        self,
        contest_id: int,
        teams: list[TeamRow],
        problems: list[ProblemInfo] | None = None,
        include_unsubmitted: bool = False,
    ) -> int:
        """Fill missing school names on TeamRow items using admin participants/list (matched by subjectId == uid).

        When `include_unsubmitted=True`, also appends registered participants who truly have
        `hasSubmit == False` and are not already in `teams`.
        """
        p_map = self.fetch_admin_participants(contest_id)
        if not p_map:
            return 0
        enriched = 0
        existing_uids = {t.uid for t in teams}
        for t in teams:
            pinfo = p_map.get(t.uid)
            if pinfo and not t.school and pinfo.get("school"):
                t.school = str(pinfo["school"])
                enriched += 1
        if include_unsubmitted:
            prob_list = problems or []
            for uid, pinfo in p_map.items():
                if uid in existing_uids or pinfo.get("has_submit"):
                    continue
                comment = str(pinfo.get("comment") or "").strip()
                raw_name = str(pinfo.get("name") or "").strip()
                # Prefer official signup team/user name (`raw_name`); only fall back to non-placeholder comment
                if raw_name:
                    display_name = raw_name
                elif comment and comment not in ("无", "暂无", "-", "—", "None", "null"):
                    display_name = comment
                else:
                    display_name = f"UID_{uid}"
                teams.append(
                    TeamRow(
                        uid=uid,
                        user_name=display_name,
                        school=str(pinfo.get("school") or ""),
                        is_team=bool(pinfo.get("is_team", False)),
                        ranking=len(teams) + 1,
                        accepted_count=0,
                        penalty_time_ms=0,
                        participation_type=str(pinfo.get("participation_type") or "OFFICIAL"),
                        violation=bool(pinfo.get("violation", False)),
                        scores={p.problem_id: ProblemScore(problem_id=p.problem_id, problem_index=p.index) for p in prob_list},
                    )
                )
                existing_uids.add(uid)
                enriched += 1
        return enriched
