from __future__ import annotations

import random
import time

from .models import (
    ContestMeta,
    ContestSnapshot,
    ProblemInfo,
    ProblemScore,
    SubmissionRecord,
    TeamRow,
)


def build_demo_contest_snapshot(seed: int = 2026) -> ContestSnapshot:
    """Build a realistic 5-hour XCPC demo contest with dramatic frozen-hour comebacks.

    Includes:
      - 10 problems (A-J)
      - 24 teams across '星辰科技大学', '星辰科技大学(东校区)', '星辰科技大学软件学院',
        plus username-prefixed teams ('XCKJ_...') and a few external schools
        so school exact/prefix and username prefix filters can be demonstrated immediately.
      - Authentic pre-freeze (0..240m) and frozen-hour (240..300m) submissions,
        including dramatic upsets into Gold/Silver/Bronze, First Bloods, and STAR teams.
    """
    rng = random.Random(seed)
    now_ms = int(time.time() * 1000)
    begin_ms = now_ms - 5 * 3600 * 1000
    end_ms = now_ms
    freeze_min = 240  # Last 60 minutes frozen

    problem_specs = [
        (90001, "A", "签到与星光"),
        (90002, "B", "量子网格路径"),
        (90003, "C", "双指针重构"),
        (90004, "D", "树上区间合并"),
        (90005, "E", "图论最小割"),
        (90006, "F", "动态规划加速"),
        (90007, "G", "计算几何凸包"),
        (90008, "H", "字符串自动机"),
        (90009, "I", "多项式卷积"),
        (90010, "J", "终极博弈论"),
    ]
    problems = [ProblemInfo(problem_id=pid, index=idx, title=title) for pid, idx, title in problem_specs]

    # (uid, user_name, school, participation_type, solved_plan)
    # solved_plan: dict[prob_idx_str, (ac_minute or None, pre_wa, frozen_wa_before_ac_or_total)]
    team_blueprints: list[tuple[int, str, str, str, dict[str, tuple[int | None, int, int]]]] = [
        (
            1001, "星辰_破晓之刃", "星辰科技大学", "OFFICIAL",
            {"A": (8, 0, 0), "B": (26, 0, 0), "C": (48, 1, 0), "D": (89, 0, 0), "E": (132, 1, 0),
             "F": (184, 2, 0), "G": (218, 0, 0), "H": (264, 1, 1), "I": (293, 0, 2), "J": (None, 0, 2)},
        ),
        (
            1002, "XCKJ_逆风翻盘队", "星辰科技大学(东校区)", "OFFICIAL",
            {"A": (11, 0, 0), "B": (34, 1, 0), "C": (66, 0, 0), "D": (118, 2, 0), "E": (162, 0, 0),
             "F": (251, 1, 1), "G": (268, 0, 0), "H": (281, 0, 1), "I": (296, 1, 1), "J": (None, 0, 1)},
        ),
        (
            1003, "星辰_图灵机的猫", "星辰科技大学", "OFFICIAL",
            {"A": (6, 0, 0), "B": (22, 0, 0), "C": (51, 0, 0), "D": (96, 1, 0), "E": (145, 0, 0),
             "F": (198, 1, 0), "G": (229, 2, 0), "H": (272, 0, 1), "I": (None, 1, 3), "J": (298, 0, 1)},
        ),
        (
            1004, "星辰_打星教练组", "星辰科技大学", "STAR",
            {"A": (5, 0, 0), "B": (19, 0, 0), "C": (42, 0, 0), "D": (74, 0, 0), "E": (112, 1, 0),
             "F": (156, 0, 0), "G": (205, 1, 0), "H": (255, 0, 0), "I": (288, 0, 1)},
        ),
        (
            1005, "星辰_算法炼金术士", "星辰科技大学软件学院", "OFFICIAL",
            {"A": (14, 0, 0), "B": (41, 0, 0), "C": (72, 1, 0), "D": (128, 0, 0), "E": (179, 2, 0),
             "F": (222, 0, 0), "G": (258, 1, 1), "H": (286, 0, 2), "I": (None, 0, 2)},
        ),
        (
            1006, "XCKJ_线段树爱好者", "星辰科技大学", "OFFICIAL",
            {"A": (12, 0, 0), "B": (39, 1, 0), "C": (77, 0, 0), "D": (136, 1, 0), "E": (194, 0, 0),
             "F": (246, 0, 1), "G": (275, 1, 0), "H": (291, 0, 1)},
        ),
        (
            1007, "星辰_红黑树不红", "星辰科技大学(东校区)", "OFFICIAL",
            {"A": (9, 0, 0), "B": (31, 0, 0), "C": (62, 1, 0), "D": (114, 0, 0), "E": (169, 1, 0),
             "F": (212, 0, 0), "G": (279, 2, 1), "H": (None, 1, 2)},
        ),
        (
            1008, "星辰_今天一定不WA", "星辰科技大学", "OFFICIAL",
            {"A": (16, 1, 0), "B": (48, 0, 0), "C": (88, 0, 0), "D": (149, 2, 0), "E": (205, 0, 0),
             "F": (254, 1, 0), "G": (284, 0, 2), "H": (None, 0, 1)},
        ),
        (
            1009, "XCKJ_动态规划逃逸", "星辰科技大学软件学院", "OFFICIAL",
            {"A": (13, 0, 0), "B": (44, 0, 0), "C": (82, 1, 0), "D": (144, 0, 0), "E": (244, 2, 1),
             "F": (269, 0, 1), "G": (294, 1, 0)},
        ),
        (
            1010, "星辰_零点AC魔法", "星辰科技大学", "OFFICIAL",
            {"A": (18, 0, 0), "B": (55, 1, 0), "C": (95, 0, 0), "D": (158, 1, 0), "E": (219, 0, 0),
             "F": (263, 0, 2), "G": (None, 1, 2)},
        ),
        (
            1011, "星辰_满血暴力美学", "星辰科技大学(东校区)", "OFFICIAL",
            {"A": (15, 0, 0), "B": (52, 0, 0), "C": (98, 2, 0), "D": (168, 0, 0), "E": (249, 1, 0),
             "F": (282, 0, 1), "G": (None, 0, 1)},
        ),
        (
            1012, "XCKJ_二分答案信仰", "星辰科技大学", "OFFICIAL",
            {"A": (10, 0, 0), "B": (37, 0, 0), "C": (84, 0, 0), "D": (175, 2, 0), "E": (228, 1, 0),
             "F": (277, 1, 1)},
        ),
        (
            1013, "星辰_内存超限警告", "星辰科技大学软件学院", "OFFICIAL",
            {"A": (21, 0, 0), "B": (63, 1, 0), "C": (112, 0, 0), "D": (188, 1, 0), "E": (257, 0, 2),
             "F": (290, 0, 1)},
        ),
        (
            1014, "星辰_萌新大一联队", "星辰科技大学", "OFFICIAL",
            {"A": (24, 1, 0), "B": (69, 0, 0), "C": (124, 1, 0), "D": (201, 0, 0), "E": (261, 1, 1),
             "F": (None, 0, 2)},
        ),
        (
            1015, "XCKJ_深搜剪枝王", "星辰科技大学(东校区)", "OFFICIAL",
            {"A": (19, 0, 0), "B": (59, 0, 0), "C": (116, 1, 0), "D": (248, 2, 1), "E": (283, 0, 1)},
        ),
        (
            1016, "星辰_并查集守护者", "星辰科技大学", "OFFICIAL",
            {"A": (27, 0, 0), "B": (74, 2, 0), "C": (138, 0, 0), "D": (215, 1, 0), "E": (271, 0, 1)},
        ),
        (
            1017, "星辰_优先队列队", "星辰科技大学软件学院", "OFFICIAL",
            {"A": (22, 0, 0), "B": (71, 0, 0), "C": (146, 1, 0), "D": (259, 0, 2), "E": (None, 1, 1)},
        ),
        (
            1018, "XCKJ_贪心不翻车", "星辰科技大学", "OFFICIAL",
            {"A": (29, 1, 0), "B": (82, 0, 0), "C": (155, 0, 0), "D": (266, 1, 0), "E": (None, 0, 2)},
        ),
        (
            1019, "星辰_特邀高中打星队", "星辰科技大学附属中学", "STAR",
            {"A": (17, 0, 0), "B": (49, 0, 0), "C": (108, 1, 0), "D": (192, 0, 0), "E": (262, 0, 1)},
        ),
        (
            1020, "星辰_模拟退火玄学", "星辰科技大学", "OFFICIAL",
            {"A": (31, 0, 0), "B": (91, 1, 0), "C": (169, 1, 0), "D": (287, 0, 1)},
        ),
        (
            1021, "星辰_指针不迷路", "星辰科技大学(东校区)", "OFFICIAL",
            {"A": (35, 0, 0), "B": (99, 0, 0), "C": (195, 2, 0), "D": (None, 1, 2)},
        ),
        (
            1022, "XCKJ_稳稳拿铁牌", "星辰科技大学软件学院", "OFFICIAL",
            {"A": (42, 1, 0), "B": (118, 0, 0), "C": (253, 1, 1)},
        ),
        (
            1023, "星辰_早睡早起AC", "星辰科技大学", "OFFICIAL",
            {"A": (48, 0, 0), "B": (141, 1, 0), "C": (278, 0, 2)},
        ),
        (
            1024, "星辰_先过A再吃饭", "星辰科技大学", "OFFICIAL",
            {"A": (61, 2, 0), "B": (247, 1, 1), "C": (None, 0, 1)},
        ),
    ]

    idx_to_pid = {p.index: p.problem_id for p in problems}
    submissions: list[SubmissionRecord] = []
    sub_id_seq = 9100001

    # Track earliest AC per problem for global First Blood
    earliest_ac: dict[int, tuple[int, int]] = {}  # pid -> (time_ms, uid)
    teams: list[TeamRow] = []

    for uid, uname, school, ptype, plan in team_blueprints:
        scores: dict[int, ProblemScore] = {}
        ac_cnt = 0
        penalty_ms = 0

        for prob in problems:
            pid = prob.problem_id
            pidx = prob.index
            if pidx not in plan:
                scores[pid] = ProblemScore(problem_id=pid, problem_index=pidx)
                continue

            ac_min, pre_wa, frozen_wa = plan[pidx]

            # Generate pre-freeze WA submissions
            for w in range(pre_wa):
                base_min = max(3, (ac_min - 25 if ac_min and ac_min < freeze_min else freeze_min - 35))
                t_min = max(2, min(freeze_min - 2, base_min - (pre_wa - w) * 7 + rng.randint(0, 3)))
                t_ms = begin_ms + t_min * 60_000 + rng.randint(5_000, 52_000)
                submissions.append(
                    SubmissionRecord(
                        submission_id=sub_id_seq,
                        uid=uid,
                        user_name=uname,
                        problem_id=pid,
                        problem_index=pidx,
                        status_message=rng.choice(["答案错误", "运行超时", "段错误"]),
                        is_accepted=False,
                        is_pending=False,
                        is_compile_error=False,
                        submit_time_ms=t_ms,
                        language="C++",
                    )
                )
                sub_id_seq += 1

            # Generate frozen WA submissions
            for fw in range(frozen_wa):
                upper_min = (ac_min - 3) if (ac_min is not None and ac_min >= freeze_min) else 297
                t_min = max(freeze_min + 1, min(upper_min, freeze_min + 4 + fw * 9 + rng.randint(0, 4)))
                t_ms = begin_ms + t_min * 60_000 + rng.randint(3_000, 50_000)
                submissions.append(
                    SubmissionRecord(
                        submission_id=sub_id_seq,
                        uid=uid,
                        user_name=uname,
                        problem_id=pid,
                        problem_index=pidx,
                        status_message=rng.choice(["答案错误", "运行超时"]),
                        is_accepted=False,
                        is_pending=False,
                        is_compile_error=False,
                        submit_time_ms=t_ms,
                        language="C++",
                    )
                )
                sub_id_seq += 1

            total_fail = pre_wa + frozen_wa
            if ac_min is not None:
                ac_time_ms = begin_ms + ac_min * 60_000 + rng.randint(4_000, 55_000)
                ac_sub_id = sub_id_seq
                sub_id_seq += 1
                submissions.append(
                    SubmissionRecord(
                        submission_id=ac_sub_id,
                        uid=uid,
                        user_name=uname,
                        problem_id=pid,
                        problem_index=pidx,
                        status_message="答案正确",
                        is_accepted=True,
                        is_pending=False,
                        is_compile_error=False,
                        submit_time_ms=ac_time_ms,
                        language="C++",
                    )
                )
                ac_cnt += 1
                penalty_ms += (ac_time_ms - begin_ms) + total_fail * 20 * 60_000
                if pid not in earliest_ac or ac_time_ms < earliest_ac[pid][0]:
                    earliest_ac[pid] = (ac_time_ms, uid)
                scores[pid] = ProblemScore(
                    problem_id=pid,
                    problem_index=pidx,
                    submitted=True,
                    accepted=True,
                    accepted_time_ms=ac_time_ms,
                    failed_count=total_fail,
                    first_blood=False,
                    waiting_judge_count=0,
                    finish_judge=True,
                    submission_id=ac_sub_id,
                )
            else:
                scores[pid] = ProblemScore(
                    problem_id=pid,
                    problem_index=pidx,
                    submitted=(total_fail > 0),
                    accepted=False,
                    accepted_time_ms=0,
                    failed_count=total_fail,
                    first_blood=False,
                    waiting_judge_count=0,
                    finish_judge=True,
                    submission_id=0,
                )

        teams.append(
            TeamRow(
                uid=uid,
                user_name=uname,
                school=school,
                is_team=True,
                ranking=0,
                accepted_count=ac_cnt,
                penalty_time_ms=penalty_ms,
                participation_type=ptype,
                violation=False,
                scores=scores,
            )
        )

    # Mark global first bloods and compute rankings + problem stats
    for t in teams:
        for pid, sc in t.scores.items():
            if sc.accepted and earliest_ac.get(pid, (0, -1))[1] == t.uid:
                sc.first_blood = True

    teams.sort(key=lambda t: (-t.accepted_count, t.penalty_time_ms, t.uid))
    for i, t in enumerate(teams, start=1):
        t.ranking = i

    for prob in problems:
        prob.accepted_count = sum(1 for t in teams if t.scores[prob.problem_id].accepted)
        prob.submit_count = sum(
            (1 if t.scores[prob.problem_id].accepted else 0) + t.scores[prob.problem_id].failed_count
            for t in teams
        )

    submissions.sort(key=lambda s: (s.submit_time_ms, s.submission_id))
    meta = ContestMeta(
        contest_id=999999,
        title="2026 星辰科技大学第十八届程序设计竞赛（牛客演示赛）",
        begin_time_ms=begin_ms,
        end_time_ms=end_ms,
        rank_type="ICPC",
        is_team=True,
        total_rank_count=len(teams),
        is_finished=True,
        freeze_duration_min=60,
    )
    return ContestSnapshot(
        meta=meta,
        problems=problems,
        teams=teams,
        submissions=submissions,
        fetched_at_ms=now_ms,
        filter_summary="学校前缀=星辰科技 或 队名前缀=XCKJ_",
    )
