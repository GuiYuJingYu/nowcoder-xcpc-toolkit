from __future__ import annotations

import re
from typing import Iterable

from .models import FilterConfig, TeamRow


_SPLIT_PATTERN = re.compile(r"[,，;；\r\n]+")


def parse_rule_tokens(raw: str) -> list[str]:
    """Split user input rules by comma/semicolon/newline and drop blanks."""
    if not raw:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for part in _SPLIT_PATTERN.split(raw):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)
    return tokens


def _norm(value: str, ci: bool) -> str:
    s = (value or "").strip()
    return s.lower() if ci else s


def matches_team(team: TeamRow, cfg: FilterConfig) -> bool:
    """Evaluate whether a TeamRow matches the configured school & username rules."""
    if cfg.exclude_violation and team.violation:
        return False
    if not cfg.include_star and team.is_star:
        return False

    ci = cfg.case_insensitive
    school = _norm(team.school, ci)
    uname = _norm(team.user_name, ci)

    has_school_rules = bool(cfg.school_exact or cfg.school_prefix or cfg.school_contains)
    has_user_rules = bool(cfg.username_prefix or cfg.username_contains)

    if not has_school_rules and not has_user_rules:
        return True

    school_matched = False
    if has_school_rules:
        if any(school == _norm(tok, ci) for tok in cfg.school_exact):
            school_matched = True
        elif any(school.startswith(_norm(tok, ci)) for tok in cfg.school_prefix):
            school_matched = True
        elif any(_norm(tok, ci) in school for tok in cfg.school_contains):
            school_matched = True

    user_matched = False
    if has_user_rules:
        if any(uname.startswith(_norm(tok, ci)) for tok in cfg.username_prefix):
            user_matched = True
        elif any(_norm(tok, ci) in uname for tok in cfg.username_contains):
            user_matched = True

    mode = (cfg.match_mode or "OR").upper()
    if mode == "AND":
        if has_school_rules and has_user_rules:
            return school_matched and user_matched
        return school_matched if has_school_rules else user_matched
    # Default OR mode
    return school_matched or user_matched


def filter_teams(teams: Iterable[TeamRow], cfg: FilterConfig) -> list[TeamRow]:
    return [t for t in teams if matches_team(t, cfg)]


def extract_search_keywords(cfg: FilterConfig) -> list[str]:
    """Extract server-side searchUserName keywords for Nowcoder fast-search mode.

    Nowcoder's `searchUserName` parameter matches substrings in both `school` and `userName`.
    Returns a deduplicated list of query keywords if fast search is safe to apply,
    or an empty list if a full-board scan should be performed.
    """
    if cfg.is_empty():
        return []

    school_kws = list(cfg.school_exact) + list(cfg.school_prefix) + list(cfg.school_contains)
    user_kws = list(cfg.username_prefix) + list(cfg.username_contains)

    mode = (cfg.match_mode or "OR").upper()
    if mode == "AND" and school_kws and user_kws:
        # In AND mode, querying the smaller side suffices; client filter enforces both sides.
        raw_kws = school_kws if len(school_kws) <= len(user_kws) else user_kws
    else:
        raw_kws = school_kws + user_kws

    deduped: list[str] = []
    seen: set[str] = set()
    for kw in raw_kws:
        k = kw.strip()
        kl = k.lower()
        if k and kl not in seen:
            seen.add(kl)
            deduped.append(k)
    return deduped
