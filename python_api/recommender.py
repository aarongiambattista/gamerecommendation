"""
IDF-weighted cosine similarity recommendation engine with genre-diversity (MMR)
and 'Less like this' tag dampening for Nextplay Python API.
"""

import hashlib
import math
import re
from typing import Any

from db import canonical_tag_key

DISLIKE_PROFILE_WEIGHT = 0.45


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def _seeded_jitter(slug: str, seed: int) -> float:
    raw = hashlib.md5(f"{slug}:{seed}".encode("utf-8")).digest()
    val = int.from_bytes(raw[:4], "little")
    return ((val % 10000) / 10000.0 - 0.5) * 0.15


def _build_vec(item: dict[str, Any], idf_map: dict[str, float]) -> dict[str, float]:
    vec: dict[str, float] = {}
    for raw_t in item.get("tags") or []:
        ct = canonical_tag_key(str(raw_t))
        if not ct:
            continue
        k = f"tag:{ct}"
        idf = idf_map.get(ct, 2.2)
        if idf > vec.get(k, 0.0):
            vec[k] = idf

    w = item.get("bggWeight")
    if isinstance(w, (int, float)):
        if w < 2.1:
            vec["weight:light"] = 1.15
        elif w <= 3.2:
            vec["weight:medium"] = 1.15
        else:
            vec["weight:heavy"] = 1.15

    min_p = item.get("minPlayers")
    max_p = item.get("maxPlayers")
    if isinstance(min_p, int) and isinstance(max_p, int):
        if min_p == 1:
            vec["players:solo"] = 0.7
        if min_p <= 2 and max_p == 2:
            vec["players:duel"] = 1.4
        if min_p <= 4 and max_p >= 3:
            vec["players:3to4"] = 0.6
        if max_p >= 6:
            vec["players:group"] = 0.95

    pt = item.get("playTimeAvg")
    if isinstance(pt, (int, float)):
        if pt <= 35:
            vec["time:quick"] = 0.85
        elif pt <= 90:
            vec["time:standard"] = 0.85
        else:
            vec["time:epic"] = 0.85

    return vec


def _vec_norm(v: dict[str, float]) -> float:
    return math.sqrt(sum(val * val for val in v.values()))


def _cosine(a: dict[str, float], b: dict[str, float], na: float, nb: float) -> float:
    if na == 0.0 or nb == 0.0:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(val * b[k] for k, val in a.items() if k in b)
    return dot / (na * nb)


def compute_recommendations(
    liked: list[dict[str, Any]],
    disliked: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    excluded_items: list[dict[str, Any]] | None = None,
    limit: int = 12,
    dampened_tags: dict[str, float] | None = None,
    shuffle_seed: int = 0,
    allowed_tag_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    if not liked or not catalog:
        return []

    df: dict[str, int] = {}
    n = max(1, len(catalog))
    for g in catalog:
        seen = set()
        for t in g.get("tags") or []:
            ct = canonical_tag_key(str(t))
            if ct and ct not in seen:
                seen.add(ct)
                df[ct] = df.get(ct, 0) + 1

    idf_map = {
        tag: min(3.4, max(0.8, math.log(1.0 + n / (2.0 + count))))
        for tag, count in df.items()
    }

    by_title = {_norm_title(c["title"]): c for c in catalog}
    by_appid = {int(c["appId"]): c for c in catalog if c.get("appId")}
    by_id = {c["id"]: c for c in catalog}

    def hydrate(s: dict[str, Any]) -> dict[str, Any]:
        match = (
            by_id.get(s.get("id", ""))
            or (by_appid.get(int(s["appId"])) if s.get("appId") else None)
            or by_title.get(_norm_title(s.get("title", "")))
        )
        if not match:
            return s
        merged = dict(s)
        if len(merged.get("tags") or []) < len(match.get("tags") or []):
            merged["tags"] = match["tags"]
        for attr in ("bggWeight", "minPlayers", "maxPlayers", "playTimeAvg"):
            if merged.get(attr) is None and match.get(attr) is not None:
                merged[attr] = match[attr]
        return merged

    h_liked = [hydrate(x) for x in liked]
    h_disliked = [hydrate(x) for x in disliked]

    all_excl = excluded_items if excluded_items is not None else (liked + disliked)
    excl_ids = {str(x.get("id")) for x in all_excl if x.get("id")}
    excl_appids = {int(x["appId"]) for x in all_excl if x.get("appId")}
    excl_titles = {_norm_title(str(x.get("title", ""))) for x in all_excl if x.get("title")}

    liked_entries = []
    base_profile: dict[str, float] = {}

    for item in h_liked:
        vec = _build_vec(item, idf_map)
        norm = _vec_norm(vec)
        hrs = item.get("playtimeHours")
        weight = (
            0.75 + 0.55 * math.log10(1.0 + float(hrs))
            if item.get("source") == "steam" and isinstance(hrs, (int, float)) and hrs > 0
            else 1.0
        )
        liked_entries.append((item, vec, norm, weight))
        for k, v in vec.items():
            base_profile[k] = base_profile.get(k, 0.0) + v * weight

    for d in h_disliked:
        dvec = _build_vec(d, idf_map)
        for k, v in dvec.items():
            base_profile[k] = base_profile.get(k, 0.0) - v * DISLIKE_PROFILE_WEIGHT

    profile = dict(base_profile)
    has_dampened = bool(dampened_tags)

    if dampened_tags:
        for raw_tag, cnt_val in dampened_tags.items():
            try:
                cnt = float(cnt_val)
            except (TypeError, ValueError):
                continue
            if cnt <= 0:
                continue
            ct = canonical_tag_key(str(raw_tag))
            if not ct:
                continue
            key = f"tag:{ct}"
            idf = idf_map.get(ct, 2.0)
            cur = profile.get(key, 0.0)
            if cur > 0:
                profile[key] = cur * (0.28 ** cnt) - 0.35 * cnt * idf
            else:
                profile[key] = cur - 0.35 * cnt * idf

        if not any(v > 0.05 for v in profile.values()):
            for k, v in base_profile.items():
                if v > 0:
                    profile[k] = v * 0.3

    p_norm = _vec_norm(profile)
    if p_norm == 0.0:
        return []

    liked_tag_keys = {
        canonical_tag_key(str(t)) for l_item in h_liked for t in (l_item.get("tags") or [])
    }

    scored = []
    for idx, cand in enumerate(catalog):
        if (
            cand["id"] in excl_ids
            or (cand.get("appId") and int(cand["appId"]) in excl_appids)
            or _norm_title(cand["title"]) in excl_titles
        ):
            continue

        if allowed_tag_keys:
            cand_tag_keys = {canonical_tag_key(str(t)) for t in (cand.get("tags") or [])}
            if not (cand_tag_keys & allowed_tag_keys):
                continue

        cvec = _build_vec(cand, idf_map)
        cnorm = _vec_norm(cvec)
        sim = _cosine(profile, cvec, p_norm, cnorm)
        if sim <= 0.04:
            continue

        # Rating & review-volume multiplier so higher-rated BGG / Steam / IGDB / Podcast titles win ties cleanly
        r_score = float(cand.get("ratingScore") or 78.0)
        t_revs = int(cand.get("totalReviews") or 50)
        norm_rating = max(0.0, min(1.0, (r_score - 60.0) / 38.0))
        rev_conf = max(0.15, min(1.0, math.log10(1.0 + max(0, t_revs)) / 4.5))
        rank_bonus = 1.0 - 0.12 * (idx / n)
        rating_multiplier = (0.72 + 0.42 * norm_rating + 0.14 * norm_rating * rev_conf) * rank_bonus

        jitter = 1.0 + _seeded_jitter(cand["id"], shuffle_seed) if shuffle_seed > 0 else 1.0
        final_score = sim * rating_multiplier * jitter

        contribs = []
        for l_item, l_vec, l_norm, l_w in liked_entries:
            csim = _cosine(l_vec, cvec, l_norm, cnorm) * (0.85 + 0.15 * min(l_w, 2.0))
            if csim > 0:
                contribs.append((csim, l_item.get("title", "your shelf")))
        contribs.sort(key=lambda x: x[0], reverse=True)

        if len(contribs) >= 2 and contribs[1][0] >= contribs[0][0] * 0.58:
            drivers = f"{contribs[0][1]} and {contribs[1][1]}"
        elif contribs:
            drivers = contribs[0][1]
        else:
            drivers = h_liked[0].get("title", "your favorites")

        shared = [t for t in (cand.get("tags") or []) if canonical_tag_key(t) in liked_tag_keys][:3]
        canon_tags = [canonical_tag_key(str(t)) for t in (cand.get("tags") or [])[:3] if canonical_tag_key(str(t))]
        scored.append(
            (
                final_score,
                cand,
                f"Because you liked {drivers}.",
                shared if shared else (cand.get("tags") or [])[:3],
                canon_tags,
            )
        )

    scored.sort(key=lambda x: x[0], reverse=True)
    target_limit = max(1, min(limit, 48))
    pool = scored[: max(target_limit * 6, 72)]
    top = []
    tag_sat: dict[str, int] = {}
    div_strength = 0.34 if has_dampened else 0.2

    while len(top) < target_limit and pool:
        best_i = 0
        best_adj = -1e9
        for i, entry in enumerate(pool):
            overlap = sum(tag_sat.get(ct, 0) for ct in entry[4])
            adj = entry[0] / (1.0 + div_strength * overlap)
            if adj > best_adj:
                best_adj = adj
                best_i = i
        chosen = pool.pop(best_i)
        top.append(chosen)
        for ct in chosen[4]:
            tag_sat[ct] = tag_sat.get(ct, 0) + 1

    # Order chosen items by score descending so Strong matches lead with highest-rated titles first
    top.sort(key=lambda x: x[0], reverse=True)
    cnt = len(top)

    results = []
    for i, (sc, game, reason, stags, _) in enumerate(top):
        if cnt <= 2:
            fit = "Strong match" if i == 0 else "Good match"
        elif i < math.ceil(cnt / 3):
            fit = "Strong match"
        elif i < math.ceil((2 * cnt) / 3):
            fit = "Good match"
        else:
            fit = "Worth a look"

        results.append(
            {
                "game": game,
                "score": round(sc, 4),
                "fitLabel": fit,
                "reason": reason,
                "sharedTags": stags,
            }
        )
    return results
