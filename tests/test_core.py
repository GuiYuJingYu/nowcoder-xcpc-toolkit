from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from balloon.state_store import (
    BalloonStateStore,
    build_balloon_tasks,
    export_pending_print_sheet,
    export_tasks_csv,
    load_seat_csv,
    resolve_team_seat,
    save_seat_csv,
)
from common.filters import extract_search_keywords, filter_teams, matches_team, parse_rule_tokens
from common.models import (
    ContestMeta,
    ContestSnapshot,
    FilterConfig,
    ProblemInfo,
    ProblemScore,
    SubmissionRecord,
    TeamRow,
    tk_safe_text,
)
from common.nowcoder_api import NowcoderAPIError, NowcoderClient, normalize_cookie, parse_contest_id
from common.sample_data import build_demo_contest_snapshot
from resolver.engine import (
    MedalConfig,
    ResolverEngine,
    export_icpc_ndjson,
    export_xcpcio_bundle,
    load_icpc_ndjson,
    load_resolver_package,
    save_resolver_package,
)


class TestNowcoderCore(unittest.TestCase):
    def test_parse_contest_id(self) -> None:
        self.assertEqual(parse_contest_id("145170"), 145170)
        self.assertEqual(parse_contest_id("https://ac.nowcoder.com/acm/contest/145170#rank"), 145170)
        self.assertEqual(parse_contest_id("https://ac.nowcoder.com/acm/contest/82460/A"), 82460)
        self.assertEqual(parse_contest_id("https://ac.nowcoder.com/acm-heavy/acm/contest/real-time-rank-data?id=95323&limit=0"), 95323)
        with self.assertRaises(NowcoderAPIError):
            parse_contest_id("not-a-contest")

    def test_normalize_cookie_handles_devtools_full_copy(self) -> None:
        # 1. Cookie with Chinese / non-latin-1 chars + Cookie:\t prefix + extra headers
        messy = (
            "Cache-Control: max-age=0\n"
            "Cookie\n"
            "__snaker__id=abc123; NOWCODERUID=100001; t=SECRET_TOKEN_XYZ; nick=测试中文; acw_tc=0a2d51\n"
            "Host: ac.nowcoder.com\n"
        )
        cleaned = normalize_cookie(messy)
        self.assertIn("NOWCODERUID=100001", cleaned)
        self.assertIn("t=SECRET_TOKEN_XYZ", cleaned)
        self.assertIn("acw_tc=0a2d51", cleaned)
        self.assertNotIn("Host", cleaned)
        self.assertNotIn("Cache-Control", cleaned)
        # Must be pure ASCII / latin-1 encodable for Python http.client!
        cleaned.encode("latin-1")

        # 2. Copy as cURL format
        curl_str = "curl 'https://ac.nowcoder.com/acm/contest/145170' -H 'cookie: t=ABC; NOWCODERUID=123'"
        self.assertEqual(normalize_cookie(curl_str), "t=ABC; NOWCODERUID=123")

        # 3. Verify requests.Request accepts it without InvalidHeader / UnicodeEncodeError
        import requests
        prep = requests.Request("GET", "https://ac.nowcoder.com/", headers={"Cookie": cleaned}).prepare()
        self.assertIn("t=SECRET_TOKEN_XYZ", prep.headers["Cookie"])

    def test_tk_safe_text_strips_astral_emoji(self) -> None:
        raw = "示例选手😥"
        safe = tk_safe_text(raw)
        self.assertEqual(safe, "示例选手")
        self.assertTrue(all(ord(c) <= 0xFFFF for c in safe))
        self.assertEqual(tk_safe_text("🎈"), "(特殊字符)")

    def test_multi_rule_filter_or_and_modes(self) -> None:
        t1 = TeamRow(uid=1, user_name="2026_Alpha", school="星辰科技大学", participation_type="OFFICIAL")
        t2 = TeamRow(uid=2, user_name="Beta", school="星辰科技大学(东校区)", participation_type="OFFICIAL")
        t3 = TeamRow(uid=3, user_name="XCKJ_Gamma", school="", participation_type="OFFICIAL")
        t4 = TeamRow(uid=4, user_name="Coach", school="星辰科技大学", participation_type="STAR")
        t5 = TeamRow(uid=5, user_name="Other", school="沧澜大学", participation_type="OFFICIAL")
        t6 = TeamRow(uid=6, user_name="Cheater", school="星辰科技大学", violation=True)

        # OR mode: school_prefix OR username_prefix
        cfg_or = FilterConfig(
            school_prefix=parse_rule_tokens("星辰科技"),
            username_prefix=parse_rule_tokens("xckj_"),
            match_mode="OR",
            case_insensitive=True,
            include_star=True,
            exclude_violation=True,
        )
        matched = filter_teams([t1, t2, t3, t4, t5, t6], cfg_or)
        self.assertEqual([t.uid for t in matched], [1, 2, 3, 4])

        # Exclude STAR
        cfg_no_star = FilterConfig(
            school_exact=["星辰科技大学"],
            include_star=False,
            exclude_violation=True,
        )
        self.assertEqual([t.uid for t in filter_teams([t1, t2, t3, t4, t5, t6], cfg_no_star)], [1])

        # AND mode: school_prefix AND username_prefix
        cfg_and = FilterConfig(
            school_prefix=["星辰科技"],
            username_prefix=["2026_"],
            match_mode="AND",
        )
        self.assertEqual([t.uid for t in filter_teams([t1, t2, t3, t4, t5], cfg_and)], [1])

        # Server search keyword extraction
        self.assertEqual(extract_search_keywords(cfg_or), ["星辰科技", "xckj_"])
        self.assertEqual(extract_search_keywords(FilterConfig()), [])

    def test_nowcoder_real_schema_parsing(self) -> None:
        # Synthetic payload matching Nowcoder real-time-rank-data schema
        problems_raw = [
            {"problemId": 328870, "name": "A", "acceptedCount": 400, "submitCount": 700},
            {"problemId": 328872, "name": "B", "acceptedCount": 310, "submitCount": 520},
        ]
        problems = NowcoderClient._parse_problems(problems_raw, {328870: ("A", "签到题")})
        self.assertEqual(problems[0].title, "签到题")
        self.assertEqual(problems[1].index, "B")

        row_raw = {
            "acceptedCount": 2,
            "participationType": "STAR",
            "penaltyTime": 8205000,
            "ranking": 1,
            "school": "星辰科技大学",
            "team": False,
            "uid": 10086001,
            "userName": "示例选手😥",
            "violation": False,
            "scoreList": [
                {
                    "accepted": True,
                    "acceptedTime": 1797591730000,
                    "failedCount": 0,
                    "finishJudge": True,
                    "firstBlood": True,
                    "problemId": 328870,
                    "submissionId": 90000001,
                    "submit": True,
                    "waitingJudgeCount": 0,
                },
                {
                    "accepted": False,
                    "acceptedTime": 0,
                    "failedCount": 2,
                    "finishJudge": True,
                    "firstBlood": False,
                    "problemId": 328872,
                    "submissionId": 0,
                    "submit": True,
                    "waitingJudgeCount": 1,
                },
            ],
        }
        team = NowcoderClient._parse_team_row(row_raw, problems)
        self.assertTrue(team.is_star)
        self.assertEqual(team.school, "星辰科技大学")
        self.assertTrue(team.scores[328870].accepted)
        self.assertTrue(team.scores[328870].first_blood)
        self.assertEqual(team.scores[328872].waiting_judge_count, 1)

    def test_participants_enrichment_uses_subject_id_and_never_duplicates(self) -> None:
        # Regression test: participants/list row has signup `id` != user `subjectId`!
        client = NowcoderClient(cookie="t=dummy")
        fake_resp = {
            "code": 0,
            "data": {
                "pageCount": 1,
                "rows": [
                    {
                        "id": 9001,            # signup record ID (NOT uid!)
                        "subjectId": 100001,   # real user uid!
                        "name": "示例一队",
                        "hasSubmit": True,
                        "info": {"school": "星辰科技大学", "comment": "无"},
                    },
                    {
                        "id": 9002,
                        "subjectId": 100002,
                        "name": "未提交测试生",
                        "hasSubmit": False,
                        "info": {"school": "星辰科技大学", "comment": "无"},
                    },
                ],
            },
        }
        client._get_json = lambda *args, **kwargs: fake_resp  # type: ignore[method-assign]

        teams = [
            TeamRow(uid=100001, user_name="示例一队", school=""),
        ]
        # 1) include_unsubmitted=False: enriches school via subjectId, does NOT add duplicates!
        client.enrich_teams_with_admin_participants(145170, teams, include_unsubmitted=False)
        self.assertEqual(len(teams), 1)
        self.assertEqual(teams[0].school, "星辰科技大学")

        # 2) include_unsubmitted=True: adds ONLY genuinely unsubmitted user, uses real name (not "无")!
        client.enrich_teams_with_admin_participants(145170, teams, include_unsubmitted=True)
        self.assertEqual(len(teams), 2)
        self.assertEqual(teams[1].uid, 100002)
        self.assertEqual(teams[1].user_name, "未提交测试生")


class TestBalloonWorkflow(unittest.TestCase):
    def test_balloon_dedup_first_blood_and_exports(self) -> None:
        snap = build_demo_contest_snapshot()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            store = BalloonStateStore(data_dir=tmp_dir)

            # Seat CSV import
            csv_path = tmp_dir / "seats.csv"
            csv_path.write_text("队伍,座位\n星辰_破晓之刃,A301-01\n1002,A301-02\n", encoding="utf-8-sig")
            seats = load_seat_csv(csv_path)
            self.assertEqual(seats["星辰_破晓之刃"], "A301-01")
            self.assertEqual(seats["1002"], "A301-02")

            tasks, cmap = build_balloon_tasks(snap, delivered_map={"1001:90001": 123456}, color_overrides={"A": ["烈焰红", "#DC2626"]}, seat_map=seats)
            # Check deduplication
            keys = [t.key for t in tasks]
            self.assertEqual(len(keys), len(set(keys)))
            # Check custom color override
            self.assertEqual(cmap["A"], ("烈焰红", "#DC2626"))
            # Check persisted delivered flag & seat match
            t_1001_a = next(t for t in tasks if t.key == "1001:90001")
            self.assertTrue(t_1001_a.delivered)
            self.assertEqual(t_1001_a.seat, "A301-01")
            t_1002_a = next(t for t in tasks if t.key == "1002:90001")
            self.assertEqual(t_1002_a.seat, "A301-02")

            # Filtered first blood exists once per solved problem
            fb_probs = [t.problem_index for t in tasks if t.filtered_first_blood]
            self.assertEqual(len(fb_probs), len(set(fb_probs)))
            self.assertGreaterEqual(len(fb_probs), 8)

            # Exports
            out_csv = tmp_dir / "out.csv"
            out_html = tmp_dir / "print.html"
            export_tasks_csv(tasks, out_csv)
            export_pending_print_sheet(tasks, snap.meta, snap.filter_summary, out_html)
            self.assertTrue(out_csv.exists() and out_csv.stat().st_size > 200)
            self.assertTrue(out_html.exists() and "待发气球派送单" in out_html.read_text(encoding="utf-8"))

            # Persistence round-trip
            store.save_contest_state(999999, {"delivered": {"1001:90001": 123456}, "colors": {"A": ["烈焰红", "#DC2626"]}, "seats": seats})
            reloaded = store.load_contest_state(999999)
            self.assertEqual(reloaded["delivered"]["1001:90001"], 123456)

            # Fuzzy seat matching (handles 【校名】 prefix & （XCKJ2队） suffix) + save_seat_csv roundtrip
            custom_seats = {"破晓之刃": "A301 · 06号机", "星光图灵机": "A301 · 10号机"}
            self.assertEqual(resolve_team_seat(custom_seats, 999, "【星辰】破晓之刃"), "A301 · 06号机")
            self.assertEqual(resolve_team_seat(custom_seats, 888, "星光图灵机（XCKJ2队）"), "A301 · 10号机")
            saved_csv = tmp_dir / "seats_saved.csv"
            save_seat_csv(custom_seats, saved_csv)
            reloaded_seats = load_seat_csv(saved_csv)
            self.assertEqual(reloaded_seats["破晓之刃"], "A301 · 06号机")


class TestResolverEngine(unittest.TestCase):
    def test_full_resolution_undo_reset_and_medals(self) -> None:
        snap = build_demo_contest_snapshot()
        mc = MedalConfig(mode="count", gold_count=3, silver_count=5, bronze_count=7, by_school=False)
        eng = ResolverEngine(snap, freeze_minutes=60, medal_config=mc)

        self.assertGreater(eng.total_pending_initial, 20)
        self.assertEqual(eng.cursor, len(snap.teams) - 1)
        initial_order = [t.uid for t in eng.teams]

        # Step forward repeatedly until finished
        events = []
        guard = 0
        while eng.phase != "FINISHED" and guard < 1000:
            ev = eng.step_forward(two_step=True)
            events.append(ev)
            guard += 1

        self.assertEqual(eng.phase, "FINISHED")
        self.assertEqual(eng.revealed_pending_count, eng.total_pending_initial)
        self.assertTrue(any(e.kind == "FOCUS_CELL" for e in events))
        self.assertTrue(any(e.kind == "REVEAL_AC" and e.rank_gain > 0 for e in events))
        self.assertTrue(any(e.kind == "REVEAL_WA" for e in events))

        # Verify exact medal counts (excluding STAR teams)
        golds = [t for t in eng.teams if t.medal == "GOLD"]
        silvers = [t for t in eng.teams if t.medal == "SILVER"]
        bronzes = [t for t in eng.teams if t.medal == "BRONZE"]
        self.assertEqual(len(golds), 3)
        self.assertEqual(len(silvers), 5)
        self.assertEqual(len(bronzes), 7)
        self.assertTrue(all(not t.is_star for t in golds + silvers + bronzes))

        # Verify STAR teams show '*' rank
        stars = [t for t in eng.teams if t.is_star]
        self.assertEqual(len(stars), 2)
        self.assertTrue(all(t.display_rank == "*" for t in stars))

        # Verify Undo works cleanly
        self.assertTrue(eng.can_undo())
        undo_ev = eng.step_back()
        self.assertIsNotNone(undo_ev)
        self.assertNotEqual(eng.phase, "FINISHED")

        # Verify Reset restores exact initial frozen order
        eng.reset()
        self.assertEqual([t.uid for t in eng.teams], initial_order)
        self.assertEqual(eng.revealed_pending_count, 0)

    def test_rank_only_freeze_reconstruction_without_submissions(self) -> None:
        snap = build_demo_contest_snapshot()
        snap.submissions = []  # Force rank-only reconstruction path
        eng = ResolverEngine(snap, freeze_minutes=60)
        self.assertGreater(eng.total_pending_initial, 10)
        eng.resolve_all()
        self.assertEqual(eng.phase, "FINISHED")
        # All final ACs must match snapshot acceptedCount
        for t in eng.teams:
            orig = next(x for x in snap.teams if x.uid == t.uid)
            self.assertEqual(t.solved, orig.accepted_count)

    def test_native_and_xcpcio_export_import_roundtrip(self) -> None:
        snap = build_demo_contest_snapshot()
        mc = MedalConfig(mode="ratio", gold_ratio=0.1, silver_ratio=0.2, bronze_ratio=0.3, by_school=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pkg = tmp_dir / "demo_pkg.json"
            save_resolver_package(pkg, snap, freeze_minutes=60, medal_config=mc)
            snap2, fm2, mc2 = load_resolver_package(pkg)
            self.assertEqual(fm2, 60)
            self.assertTrue(mc2.by_school)
            self.assertEqual(len(snap2.teams), len(snap.teams))
            self.assertEqual(len(snap2.submissions), len(snap.submissions))

            xdir = tmp_dir / "xcpcio_out"
            export_xcpcio_bundle(xdir, snap, freeze_minutes=60)
            self.assertTrue((xdir / "config.json").exists())
            self.assertTrue((xdir / "team.json").exists())
            self.assertTrue((xdir / "run.json").exists())

            snap3, fm3, _ = load_resolver_package(xdir / "config.json")
            self.assertEqual(fm3, 60)
            self.assertEqual(len(snap3.teams), len(snap.teams))
            self.assertGreater(len(snap3.submissions), 50)

            # Official ICPC Tools Resolver .ndjson export & import roundtrip
            nd_path = tmp_dir / "filtered_resolver.ndjson"
            export_icpc_ndjson(nd_path, snap, freeze_minutes=60)
            self.assertTrue(nd_path.exists() and nd_path.stat().st_size > 1000)
            snap4, fm4, _ = load_resolver_package(nd_path)
            self.assertEqual(fm4, 60)
            self.assertEqual(len(snap4.teams), len(snap.teams))
            self.assertEqual(len(snap4.problems), len(snap.problems))
            self.assertGreater(len(snap4.submissions), 50)
            # Verify organization_id -> school preserved
            self.assertTrue(any("星辰科技大学" in t.school for t in snap4.teams))

            # Verify exact ICPC Tools pill text formatting ('<attempts> - <minutes>')
            eng4 = ResolverEngine(snap4, freeze_minutes=60)
            sample_ac = next(c for t in eng4.teams for c in t.cells if c.display_status in ("AC", "FIRST_BLOOD"))
            self.assertRegex(sample_ac.icpc_pill_text(eng4.begin_time_ms), r"^\d+ - \d+$")
            sample_pend = next(c for t in eng4.teams for c in t.cells if c.display_status == "PENDING")
            self.assertRegex(sample_pend.icpc_pill_text(eng4.begin_time_ms), r"^\d+ - \d+$")

    def test_award_ceremony_slides_include_winners_and_tier_summaries(self) -> None:
        from resolver.board_canvas import build_award_slides

        snap = build_demo_contest_snapshot()
        mc = MedalConfig(mode="count", gold_count=1, silver_count=2, bronze_count=3)
        eng = ResolverEngine(snap, freeze_minutes=60, medal_config=mc)
        eng.resolve_all()

        slides = build_award_slides(eng.teams, reverse_order=True, include_tier_intros=True, include_tier_summaries=True)
        kinds = [(s.kind, s.medal) for s in slides]
        # Expect: Bronze intro -> 3 bronze winners -> Bronze summary -> Silver intro -> 2 silver -> Silver summary
        # -> Gold intro -> 1 gold champion -> Gold summary -> All summary
        self.assertEqual(
            kinds,
            [
                ("TIER_INTRO", "BRONZE"),
                ("WINNER", "BRONZE"),
                ("WINNER", "BRONZE"),
                ("WINNER", "BRONZE"),
                ("TIER_SUMMARY", "BRONZE"),
                ("TIER_INTRO", "SILVER"),
                ("WINNER", "SILVER"),
                ("WINNER", "SILVER"),
                ("TIER_SUMMARY", "SILVER"),
                ("TIER_INTRO", "GOLD"),
                ("WINNER", "GOLD"),
                ("TIER_SUMMARY", "GOLD"),
                ("ALL_SUMMARY", "ALL"),
            ],
        )
        champ = next(s for s in slides if s.kind == "WINNER" and s.medal == "GOLD")
        self.assertTrue(champ.is_champion)
        bronze_sum = next(s for s in slides if s.kind == "TIER_SUMMARY" and s.medal == "BRONZE")
        self.assertEqual(len(bronze_sum.tier_teams or []), 3)

    def test_freeze_penetration_merges_admin_tracker_and_status_ac(self) -> None:
        # Simulate an actively frozen contest where real-time-rank-data hides frozen ACs
        # as accepted=False, waitingJudgeCount>0, while admin APIs expose real verdicts.
        begin_ms = 1_700_000_000_000
        end_ms = begin_ms + 180 * 60_000  # 3-hour contest, freeze last 30 min (at +150m)
        problems = [
            ProblemInfo(problem_id=1001, index="A", title="签到"),
            ProblemInfo(problem_id=1002, index="B", title="中等"),
            ProblemInfo(problem_id=1003, index="C", title="难题"),
        ]
        team1 = TeamRow(
            uid=201,
            user_name="XCKJ_1队",
            school="星辰科技大学",
            ranking=1,
            accepted_count=1,
            scores={
                1001: ProblemScore(1001, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 20 * 60_000),
                1002: ProblemScore(1002, "B", submitted=True, accepted=False, failed_count=1, waiting_judge_count=2),
                1003: ProblemScore(1003, "C", submitted=True, accepted=False, failed_count=0, waiting_judge_count=1),
            },
        )
        snap = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[team1],
        )

        client = NowcoderClient(cookie="t=admin_token")
        # Mock admin participants/list (includes team 202 who had first AC during freeze!)
        client.fetch_admin_participants = lambda cid, max_pages=60: {  # type: ignore[method-assign]
            201: {"school": "星辰科技大学", "name": "XCKJ_1队", "has_submit": True},
            202: {"school": "星辰科技大学", "name": "XCKJ_2队", "has_submit": True},
        }
        # Mock Source 1: official admin balloon tracker returns team1-B & team2-A (but omits team1-C)
        client.fetch_official_balloon_records = lambda cid, max_pages=30: [  # type: ignore[method-assign]
            {
                "userId": 201,
                "userName": "XCKJ_1队",
                "problemId": 1002,
                "accepted": True,
                "balloonSent": False,
                "submitTime": begin_ms + 165 * 60_000,
                "submissionId": 88001,
            },
            {
                "userId": 202,
                "userName": "XCKJ_2队",
                "problemId": 1001,
                "accepted": True,
                "balloonSent": True,
                "submitTime": begin_ms + 170 * 60_000,
                "submissionId": 88002,
            },
        ]
        # Mock Source 2: admin status-list?statusTypeFilter=5 catches team1-C!
        client.fetch_status_page = lambda cid, page=1, page_size=50, status_type_filter=None, search_user_name="": {  # type: ignore[method-assign]
            "basicInfo": {"pageCount": 1},
            "data": [
                {
                    "submissionId": 88003,
                    "userId": 201,
                    "userName": "XCKJ_1队",
                    "problemId": 1003,
                    "index": "C",
                    "statusMessage": "答案正确",
                    "submitTime": begin_ms + 172 * 60_000,
                }
            ],
        }

        merged_cnt, sent_keys = client.merge_frozen_acs_from_admin_apis(145170, snap, only_contest_rank=True)
        self.assertEqual(merged_cnt, 3)
        self.assertEqual(sent_keys, {"202:1001"})
        self.assertEqual(len(snap.teams), 2)

        t1 = next(t for t in snap.teams if t.uid == 201)
        t2 = next(t for t in snap.teams if t.uid == 202)
        self.assertTrue(t1.scores[1002].accepted)
        self.assertTrue(t1.scores[1003].accepted)
        self.assertEqual(t1.accepted_count, 3)
        self.assertEqual(t2.school, "星辰科技大学")
        self.assertTrue(t2.scores[1001].accepted)

        # Balloon task generator sees all 4 ACs (including all 3 frozen-period ACs)
        tasks, _ = build_balloon_tasks(snap, delivered_map={k: 1 for k in sent_keys}, color_overrides={}, seat_map={})
        self.assertEqual(len(tasks), 4)
        t2_a = next(t for t in tasks if t.key == "202:1001")
        self.assertTrue(t2_a.delivered)
        t1_b = next(t for t in tasks if t.key == "201:1002")
        self.assertFalse(t1_b.delivered)

    def test_resolver_frozen_board_admin_verdicts_vs_unresolved_warning(self) -> None:
        begin_ms = 1_700_000_000_000
        end_ms = begin_ms + 180 * 60_000  # Freeze at +150m
        problems = [
            ProblemInfo(problem_id=1001, index="A", title="A"),
            ProblemInfo(problem_id=1002, index="B", title="B"),
            ProblemInfo(problem_id=1003, index="C", title="C"),
        ]

        # --- Case A: Admin Cookie penetrates freeze (real AC + WA verdicts in status-list) ---
        t1 = TeamRow(
            uid=1,
            user_name="翻盘队",
            school="星辰科技大学",
            scores={
                1001: ProblemScore(1001, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 30 * 60_000),
                1002: ProblemScore(1002, "B", submitted=True, accepted=False, failed_count=0, waiting_judge_count=2),
                1003: ProblemScore(1003, "C", submitted=True, accepted=False, failed_count=0, waiting_judge_count=1),
            },
        )
        t2 = TeamRow(
            uid=2,
            user_name="领跑队",
            school="星辰科技大学",
            scores={
                1001: ProblemScore(1001, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 10 * 60_000),
            },
        )
        subs_admin = [
            SubmissionRecord(1, 1, "翻盘队", 1001, "A", "答案正确", True, False, False, begin_ms + 30 * 60_000),
            SubmissionRecord(2, 1, "翻盘队", 1002, "B", "答案错误", False, False, False, begin_ms + 160 * 60_000),
            SubmissionRecord(3, 1, "翻盘队", 1002, "B", "答案正确", True, False, False, begin_ms + 165 * 60_000),
            SubmissionRecord(4, 1, "翻盘队", 1003, "C", "答案错误", False, False, False, begin_ms + 170 * 60_000),
            SubmissionRecord(5, 2, "领跑队", 1001, "A", "答案正确", True, False, False, begin_ms + 10 * 60_000),
        ]
        snap_a = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[t1, t2],
            submissions=subs_admin,
        )
        eng_a = ResolverEngine(snap_a, freeze_minutes=30)
        self.assertEqual(eng_a.unresolved_frozen_count, 0)
        self.assertEqual(eng_a.total_pending_initial, 2)
        self.assertEqual([t.uid for t in eng_a.teams], [2, 1])  # t2 leads pre-freeze

        ev_b = eng_a.step_forward(two_step=False)
        self.assertEqual(ev_b.kind, "REVEAL_AC")
        self.assertEqual(ev_b.rank_gain, 1)
        self.assertEqual([t.uid for t in eng_a.teams], [1, 2])  # t1 jumps to #1!
        self.assertEqual(eng_a.teams[0].cells[1].final_failed, 1)
        self.assertEqual(eng_a.teams[0].cells[1].icpc_pill_text(begin_ms), "2 - 165")

        # --- Case B: status-list masked frozen verdicts as pending, while admin tracker merged real AC ---
        t1_b = TeamRow(
            uid=1,
            user_name="翻盘队",
            school="星辰科技大学",
            scores={
                1001: ProblemScore(1001, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 30 * 60_000),
                1002: ProblemScore(
                    1002,
                    "B",
                    submitted=True,
                    accepted=True,  # merged from official balloon tracker
                    accepted_time_ms=begin_ms + 165 * 60_000,
                    failed_count=0,
                    submission_id=3,
                ),
            },
        )
        subs_masked = [
            SubmissionRecord(1, 1, "翻盘队", 1001, "A", "答案正确", True, False, False, begin_ms + 30 * 60_000),
            SubmissionRecord(2, 1, "翻盘队", 1002, "B", "封榜", False, True, False, begin_ms + 160 * 60_000),
            SubmissionRecord(3, 1, "翻盘队", 1002, "B", "封榜", False, True, False, begin_ms + 165 * 60_000),
        ]
        snap_b = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[t1_b],
            submissions=subs_masked,
        )
        eng_b = ResolverEngine(snap_b, freeze_minutes=30)
        self.assertEqual(eng_b.unresolved_frozen_count, 0)
        self.assertTrue(eng_b.teams[0].cells[1].has_pending)
        self.assertTrue(eng_b.teams[0].cells[1].final_accepted)
        self.assertEqual(eng_b.teams[0].cells[1].final_failed, 1)

        # --- Case C: Guest / missing Cookie -> MUST detect unresolved_frozen_count > 0 in all 3 subcases ---
        # C1: Rank-only (submissions=[]) with waiting_judge_count=2
        t_guest = TeamRow(
            uid=9,
            user_name="游客视角队",
            school="星辰科技大学",
            scores={
                1002: ProblemScore(1002, "B", submitted=True, accepted=False, failed_count=1, waiting_judge_count=2),
            },
        )
        snap_c1 = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[t_guest],
            submissions=[],
        )
        eng_c1 = ResolverEngine(snap_c1, freeze_minutes=30)
        self.assertEqual(eng_c1.unresolved_frozen_count, 1)

        # C2: status-list only returned pre-freeze WA (frozen rows omitted/truncated!)
        snap_c2 = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[t_guest],
            submissions=[
                SubmissionRecord(10, 9, "游客视角队", 1002, "B", "答案错误", False, False, False, begin_ms + 50 * 60_000),
            ],
        )
        eng_c2 = ResolverEngine(snap_c2, freeze_minutes=30)
        self.assertTrue(eng_c2.teams[0].cells[1].has_pending)
        self.assertEqual(eng_c2.unresolved_frozen_count, 1)

        # C3: status-list returned frozen rows masked as "封榜" (is_pending=True)
        snap_c3 = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="正式赛", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=problems,
            teams=[t_guest],
            submissions=[
                SubmissionRecord(11, 9, "游客视角队", 1002, "B", "封榜", False, True, False, begin_ms + 160 * 60_000),
            ],
        )
        eng_c3 = ResolverEngine(snap_c3, freeze_minutes=30)
        self.assertTrue(eng_c3.teams[0].cells[1].has_pending)
        self.assertEqual(eng_c3.unresolved_frozen_count, 1)

    def test_team_roster_matcher_and_clean_names(self) -> None:
        from resolver.ceremony_art import TeamRosterMatcher, clean_ceremony_team_name

        with tempfile.TemporaryDirectory() as tmp:
            rp = Path(tmp) / "roster.json"
            rp.write_text(
                json.dumps(
                    {
                        "contest_title": "示例大学程序设计竞赛",
                        "teams": [
                            {"code": "t01", "name": "星辰破晓之刃", "members": ["张三", "李四", "王五"], "seat": "A301-01"},
                            {"code": "t02", "name": "算法炼金术士", "members": ["赵六", "钱七"], "seat": "A301-02"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            matcher = TeamRosterMatcher(roster_path=rp)
            r1 = matcher.lookup("【星辰】星辰破晓之刃")
            self.assertIsNotNone(r1)
            assert r1 is not None
            self.assertEqual(r1["members"], ["张三", "李四", "王五"])

            r2 = matcher.lookup("算法炼金术士（XCKJ2队）")
            self.assertIsNotNone(r2)
            assert r2 is not None
            self.assertEqual(r2["members"], ["赵六", "钱七"])

            self.assertEqual(clean_ceremony_team_name("【星辰】星辰破晓之刃"), "星辰破晓之刃")
            # Short 3-char garbage team name must NEVER reverse-hijack a real team's roster!
            self.assertIsNone(matcher.lookup("炼金术"))

    def test_audit_regressions_seat_penalty_wa_and_cache(self) -> None:
        from balloon.state_store import resolve_team_seat

        # 1. Seat resolution must never match 1-char names or numeric UID keys as fuzzy substrings
        seat_map = {"1": "Seat-Bad", "100001": "Seat-Other", "破晓之刃": "A301 · 06号机"}
        self.assertEqual(resolve_team_seat(seat_map, 99999, "1111"), "")
        self.assertEqual(resolve_team_seat(seat_map, 99999, "10000"), "")
        self.assertEqual(resolve_team_seat(seat_map, 99999, "破晓之刃"), "A301 · 06号机")
        self.assertEqual(resolve_team_seat(seat_map, 99999, "【星辰】破晓之刃"), "A301 · 06号机")

        # 2. Truncated status-list pre-freeze WAs must still reconcile with scoreList failed_count on AC
        begin_ms = 1_700_000_000_000
        end_ms = begin_ms + 300 * 60_000
        probs = [ProblemInfo(problem_id=101, index="A", title="A")]
        t_trunc = TeamRow(
            uid=501,
            user_name="TruncTeam",
            school="星辰科技大学",
            scores={
                101: ProblemScore(101, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 100 * 60_000, failed_count=3)
            },
        )
        # Only the final AC survived in status-list (3 early WAs were truncated)
        subs_trunc = [
            SubmissionRecord(99, 501, "TruncTeam", 101, "A", "答案正确", True, False, False, begin_ms + 100 * 60_000)
        ]
        snap_t = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="Formal", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=probs,
            teams=[t_trunc],
            submissions=subs_trunc,
        )
        eng_t = ResolverEngine(snap_t, freeze_minutes=60)
        self.assertEqual(eng_t.teams[0].cells[0].final_failed, 3)
        self.assertEqual(eng_t.teams[0].penalty_min, 160)

        # 3. Displayed penalty_min must never invert rank against sub-minute milliseconds
        p2 = [ProblemInfo(problem_id=101, index="A", title="A"), ProblemInfo(problem_id=102, index="B", title="B")]
        tx = TeamRow(
            uid=601,
            user_name="TeamX",
            school="星辰科技大学",
            scores={
                101: ProblemScore(101, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 10 * 60_000 + 50_000),
                102: ProblemScore(102, "B", submitted=True, accepted=True, accepted_time_ms=begin_ms + 20 * 60_000 + 50_000),
            },
        )
        ty = TeamRow(
            uid=602,
            user_name="TeamY",
            school="星辰科技大学",
            scores={
                101: ProblemScore(101, "A", submitted=True, accepted=True, accepted_time_ms=begin_ms + 31 * 60_000 + 5_000),
                102: ProblemScore(102, "B", submitted=True, accepted=True, accepted_time_ms=begin_ms + 5_000),
            },
        )
        snap_tie = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="Formal", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=p2,
            teams=[ty, tx],
        )
        eng_tie = ResolverEngine(snap_tie, freeze_minutes=0)
        self.assertEqual([t.uid for t in eng_tie.teams], [601, 602])
        self.assertEqual([t.penalty_min for t in eng_tie.teams], [30, 31])

        # 4. fetch_contest_meta() must never raise UnboundLocalError / AttributeError on HTTP 403 or missing pageInfo
        class _FakeResp:
            def __init__(self, code: int, text: str) -> None:
                self.status_code = code
                self.text = text

        client = NowcoderClient()
        client.session.get = lambda *a, **kw: _FakeResp(403, "Forbidden")  # type: ignore[method-assign]
        m403 = client.fetch_contest_meta(145170)
        self.assertEqual(m403.contest_id, 145170)
        client.session.get = lambda *a, **kw: _FakeResp(200, "<html>no pageInfo</html>")  # type: ignore[method-assign]
        m200 = client.fetch_contest_meta(145170)
        self.assertEqual(m200.contest_id, 145170)

        # 5. XCPCIO roundtrip must preserve early solves (<=100s) in milliseconds without 1000x inflation!
        early_snap = ContestSnapshot(
            meta=ContestMeta(contest_id=145170, title="EarlyAC", begin_time_ms=begin_ms, end_time_ms=end_ms),
            problems=probs,
            teams=[TeamRow(uid=701, user_name="FastTeam", school="星辰科技大学")],
            submissions=[
                SubmissionRecord(1, 701, "FastTeam", 101, "A", "答案正确", True, False, False, begin_ms + 45_000),
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            xdir = Path(tmp) / "xcpcio_early"
            export_xcpcio_bundle(xdir, early_snap, freeze_minutes=60)
            reloaded_snap, _, _ = load_resolver_package(xdir / "config.json")
            self.assertEqual(reloaded_snap.submissions[0].submit_time_ms, begin_ms + 45_000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
