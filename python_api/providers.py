"""
External API clients for read-through caching when a game is not yet in Azure SQL:
  - Steam Store + SteamSpy + Steam Web API (ResolveVanityURL, GetOwnedGames)
  - Twitch / IGDB v4 API (cross-platform console & PC games)
  - BoardGameGeek XML API2 (ready for BGG_API_TOKEN)
"""

import html
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any

import requests

from db import pick_color

USER_AGENT = "NextplayGameAPI/1.0 (+https://azurewebsites.net)"
PRIVATE_OR_HIDDEN_MESSAGE = (
    "We couldn't read this library. In Steam, set your profile and game details to public, then try again."
)

NOISE_STEAM_TAGS = {
    "Steam Achievements",
    "Full controller support",
    "Partial Controller Support",
    "Steam Trading Cards",
    "Steam Cloud",
    "Family Sharing",
    "Great Soundtrack",
    "Singleplayer",
    "Multiplayer",
    "Indie",
    "Action",
    "Adventure",
    "Casual",
    "2D",
    "3D",
    "Controller",
    "Hentai",
    "NSFW",
    "Sexual Content",
    "Nudity",
}

_igdb_token: str | None = None
_igdb_token_exp: float = 0.0


def get_provider_status() -> dict[str, bool]:
    return {
        "steam_web_api": bool(os.environ.get("STEAM_API_KEY", "").strip()),
        "steam_store_and_steamspy": True,
        "twitch_igdb": bool(
            os.environ.get("TWITCH_CLIENT_ID", "").strip()
            and os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
        ),
        "boardgamegeek": bool(os.environ.get("BGG_API_TOKEN", "").strip()),
        "apple_podcasts": True,
        "audible_podcasts": True,
    }


# ============================================================================
# 1. STEAM STORE + STEAMSPY READ-THROUGH
# ============================================================================
def fetch_steam_app_enriched(app_id: int) -> dict[str, Any] | None:
    store_data = None
    spy_data = None

    try:
        r_store = requests.get(
            f"https://store.steampowered.com/api/appdetails?appids={app_id}&l=english",
            headers={"User-Agent": USER_AGENT},
            timeout=8,
        )
        if r_store.status_code == 200:
            entry = r_store.json().get(str(app_id))
            if entry and entry.get("success") and entry.get("data"):
                store_data = entry["data"]
    except Exception:
        pass

    try:
        r_spy = requests.get(
            f"https://steamspy.com/api.php?request=appdetails&appid={app_id}",
            headers={"User-Agent": USER_AGENT},
            timeout=8,
        )
        if r_spy.status_code == 200:
            spy_data = r_spy.json()
    except Exception:
        pass

    if not store_data and (not spy_data or not spy_data.get("name")):
        return None

    title = html.unescape((store_data or {}).get("name") or (spy_data or {}).get("name") or "").strip()
    if not title:
        return None

    spy_tags_raw = (spy_data or {}).get("tags")
    tags: list[str] = []
    if isinstance(spy_tags_raw, dict):
        tags = [
            t
            for t, _ in sorted(spy_tags_raw.items(), key=lambda kv: int(kv[1]), reverse=True)
            if t not in NOISE_STEAM_TAGS
        ][:9]

    if not tags and store_data:
        genres = [g.get("description", "") for g in store_data.get("genres") or []]
        cats = [c.get("description", "") for c in store_data.get("categories") or []]
        for g in genres:
            if g and g != "Indie":
                tags.append(g)
        for c in cats:
            if re.search(r"co-op|pvp", c, re.I):
                tags.append(c)

    if not tags:
        tags = ["Action-Adventure"]

    devs = (store_data or {}).get("developers") or []
    studio = devs[0] if devs else ((spy_data or {}).get("developer") or "Steam").split(",")[0].strip()

    year = 0
    date_str = ((store_data or {}).get("release_date") or {}).get("date") or ""
    ym = re.search(r"\b(19\d\d|20\d\d)\b", date_str)
    if ym:
        year = int(ym.group(1))

    pos = int((spy_data or {}).get("positive") or 0)
    neg = int((spy_data or {}).get("negative") or 0)
    total = pos + neg

    platforms = ["PC"]
    plat_dict = (store_data or {}).get("platforms") or {}
    if plat_dict.get("mac"):
        platforms.append("Mac")
    if plat_dict.get("linux"):
        platforms.append("Linux")

    meta_parts = [str(year)] if year else []
    if studio:
        meta_parts.append(studio)

    slug = f"vg-{app_id}"
    return {
        "id": slug,
        "category": "video",
        "appId": app_id,
        "title": title,
        "year": year,
        "studio": studio,
        "meta": " · ".join(meta_parts) or "PC / Steam",
        "tags": tags[:9],
        "platforms": platforms,
        "coverUrl": (store_data or {}).get("header_image")
        or f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg",
        "tileColor": pick_color(slug),
        "positiveReviews": pos or None,
        "negativeReviews": neg or None,
        "totalReviews": total or None,
        "ratingScore": round((pos / total) * 100, 2) if total >= 20 else None,
        "isRecommendable": total >= 250 and (pos / max(1, total)) >= 0.74,
    }


def search_steam_external(query: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        r = requests.get(
            "https://store.steampowered.com/api/storesearch/",
            params={"term": query[:80], "l": "english", "cc": "US"},
            headers={"User-Agent": USER_AGENT},
            timeout=8,
        )
        if r.status_code != 200:
            return []
        items = r.json().get("items") or []
    except Exception:
        return []

    results: list[dict[str, Any]] = []
    for item in items[:limit]:
        aid = item.get("id")
        if not aid:
            continue
        enriched = fetch_steam_app_enriched(int(aid))
        if enriched:
            results.append(enriched)
    return results


# ============================================================================
# 2. TWITCH / IGDB v4 READ-THROUGH
# ============================================================================
def _get_igdb_token() -> tuple[str | None, str | None]:
    global _igdb_token, _igdb_token_exp
    client_id = os.environ.get("TWITCH_CLIENT_ID", "").strip()
    client_secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None, None

    if _igdb_token and time.time() < (_igdb_token_exp - 60):
        return client_id, _igdb_token

    try:
        r = requests.post(
            "https://id.twitch.tv/oauth2/token",
            params={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
            timeout=10,
        )
        if r.status_code != 200:
            return None, None
        data = r.json()
        _igdb_token = data.get("access_token")
        _igdb_token_exp = time.time() + float(data.get("expires_in") or 3600)
        return client_id, _igdb_token
    except Exception:
        return None, None


def search_igdb_external(query: str, limit: int = 6) -> list[dict[str, Any]]:
    client_id, token = _get_igdb_token()
    if not client_id or not token:
        return []

    sanitized = re.sub(r'["\\]', "", query).strip()[:80]
    if not sanitized:
        return []

    body = (
        f'search "{sanitized}"; '
        "fields name,first_release_date,cover.image_id,genres.name,themes.name,"
        "game_modes.name,platforms.abbreviation,involved_companies.company.name,"
        "total_rating,total_rating_count; "
        "where version_parent = null & themes != (42); "
        f"limit {min(limit * 2, 14)};"
    )

    try:
        r = requests.post(
            "https://api.igdb.com/v4/games",
            headers={
                "Client-ID": client_id,
                "Authorization": f"Bearer {token}",
                "Content-Type": "text/plain",
            },
            data=body,
            timeout=10,
        )
        if r.status_code != 200:
            return []
        raw_games = r.json()
    except Exception:
        return []

    # Sort official rated releases ahead of obscure 0-rating entries
    raw_games.sort(key=lambda g: int(g.get("total_rating_count") or 0), reverse=True)

    out: list[dict[str, Any]] = []
    for g in raw_games[:limit]:
        igdb_id = int(g["id"])
        name = (g.get("name") or "").strip()
        if not name:
            continue
        year = 0
        if g.get("first_release_date") and g["first_release_date"] > -631152000:
            try:
                year = time.gmtime(g["first_release_date"]).tm_year
            except Exception:
                year = 0

        studio = ""
        for ic in g.get("involved_companies") or []:
            cname = (ic.get("company") or {}).get("name")
            if cname:
                studio = cname
                break

        plats = [
            p.get("abbreviation")
            for p in (g.get("platforms") or [])
            if p.get("abbreviation")
        ][:5]

        tags: list[str] = []
        for bucket in ("genres", "themes", "game_modes"):
            for obj in g.get(bucket) or []:
                t = (obj.get("name") or "").strip()
                if t and t not in ("Single player", "Multiplayer") and t not in tags:
                    tags.append(t)
        if not tags:
            tags = ["Action-Adventure"]

        plat_str = ", ".join(plats[:3])
        meta_parts = [str(year)] if year else []
        if studio and plat_str:
            meta_parts.append(f"{studio} ({plat_str})")
        elif studio or plat_str:
            meta_parts.append(studio or plat_str)

        cover_id = (g.get("cover") or {}).get("image_id")
        slug = f"igdb-{igdb_id}"
        rcount = int(g.get("total_rating_count") or 0)

        out.append(
            {
                "id": slug,
                "category": "video",
                "igdbId": igdb_id,
                "title": name,
                "year": year,
                "studio": studio or None,
                "meta": " · ".join(meta_parts) or "IGDB",
                "tags": tags[:9],
                "platforms": plats or ["Console"],
                "coverUrl": (
                    f"https://images.igdb.com/igdb/image/upload/t_cover_big/{cover_id}.jpg"
                    if cover_id
                    else None
                ),
                "tileColor": pick_color(slug),
                "totalReviews": rcount or None,
                "ratingScore": round(float(g.get("total_rating") or 0), 2) or None,
                "isRecommendable": rcount >= 25,
            }
        )
    return out


# ============================================================================
# 3. BOARDGAMEGEEK XML API2 READ-THROUGH (activates when BGG_API_TOKEN is set)
# ============================================================================
def search_bgg_external(query: str, limit: int = 6) -> list[dict[str, Any]]:
    token = os.environ.get("BGG_API_TOKEN", "").strip()
    if not token:
        return []

    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {token}"}
    try:
        sr = requests.get(
            "https://boardgamegeek.com/xmlapi2/search",
            params={"query": query[:80], "type": "boardgame"},
            headers=headers,
            timeout=10,
        )
        if sr.status_code != 200:
            return []
        sroot = ET.fromstring(sr.text)
        ids = [item.attrib["id"] for item in sroot.findall("item") if "id" in item.attrib][:limit]
        if not ids:
            return []

        tr = requests.get(
            "https://boardgamegeek.com/xmlapi2/thing",
            params={"id": ",".join(ids), "stats": "1"},
            headers=headers,
            timeout=12,
        )
        if tr.status_code != 200:
            return []
        troot = ET.fromstring(tr.text)
    except Exception:
        return []

    results: list[dict[str, Any]] = []
    for item in troot.findall("item"):
        bid = int(item.attrib.get("id", "0"))
        if not bid:
            continue
        name_el = item.find("name[@type='primary']")
        if name_el is None or not name_el.attrib.get("value"):
            continue
        title = html.unescape(name_el.attrib["value"])
        year_el = item.find("yearpublished")
        year = int(year_el.attrib.get("value", "0")) if year_el is not None else 0
        minp_el = item.find("minplayers")
        maxp_el = item.find("maxplayers")
        time_el = item.find("playingtime")
        thumb_el = item.find("thumbnail")
        weight_el = item.find(".//averageweight")
        users_el = item.find(".//usersrated")
        avg_el = item.find(".//average")

        min_p = max(1, int(minp_el.attrib.get("value", "1")) if minp_el is not None else 1)
        max_p = max(min_p, int(maxp_el.attrib.get("value", str(min_p))) if maxp_el is not None else min_p)
        play_time = max(10, int(time_el.attrib.get("value", "45")) if time_el is not None else 45)
        weight = round(float(weight_el.attrib.get("value", "2.3")) if weight_el is not None else 2.3, 1) or 2.3
        users = int(users_el.attrib.get("value", "0")) if users_el is not None else 0
        avg = float(avg_el.attrib.get("value", "0")) if avg_el is not None else 0.0

        tags: list[str] = []
        designer = None
        for link in item.findall("link"):
            ltype = link.attrib.get("type")
            lval = link.attrib.get("value", "").strip()
            if ltype in ("boardgamemechanic", "boardgamecategory") and lval and lval != "Expansion for Base-game":
                tags.append(lval)
            elif ltype == "boardgamedesigner" and lval and not designer:
                designer = lval

        if not tags:
            tags = ["Hand Management"]

        p_label = f"{min_p}p" if min_p == max_p else f"{min_p}–{max_p}p"
        slug = f"bgg-{bid}"
        results.append(
            {
                "id": slug,
                "category": "board",
                "bggId": bid,
                "title": title,
                "year": year,
                "studio": designer,
                "meta": f"{p_label} · {play_time} min · Weight {weight:.1f}",
                "tags": tags[:9],
                "platforms": ["Tabletop"],
                "coverUrl": thumb_el.text.strip() if (thumb_el is not None and thumb_el.text) else None,
                "tileColor": pick_color(slug),
                "bggWeight": weight,
                "minPlayers": min_p,
                "maxPlayers": max_p,
                "playTimeAvg": play_time,
                "totalReviews": users or None,
                "ratingScore": round(avg * 10, 2) if avg else None,
                "isRecommendable": users >= 200 and avg >= 6.2,
            }
        )
    return results


# ============================================================================
# 3B. APPLE PODCASTS / ITUNES READ-THROUGH
# ============================================================================
_PODCAST_TOPIC_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bcrime|murder|killer|detective|forensic|cold case\b", re.I), "True Crime"),
    (re.compile(r"\bhistory|historical|ancient|empire|war|revolution\b", re.I), "History"),
    (re.compile(r"\bcyber|hack|security|darknet|infosec\b", re.I), "Cybersecurity"),
    (re.compile(r"\bai\b|artificial intelligence|machine learning|llm", re.I), "Artificial Intelligence"),
    (re.compile(r"\bcode|coding|software|developer|programming|python|javascript\b", re.I), "Software Engineering"),
    (re.compile(r"\bstartup|venture|founder|investing|market|econom", re.I), "Economics & Business"),
    (re.compile(r"\bboard game|tabletop|meeple\b", re.I), "Board Games"),
    (re.compile(r"\bd&d|dungeons|actual play|roleplaying\b", re.I), "Actual Play & RPG"),
    (re.compile(r"\bvideo game|playstation|nintendo|xbox|steam|gaming\b", re.I), "Video Games"),
    (re.compile(r"\bmovie|cinema|film|oscars\b", re.I), "Movies & Film"),
    (re.compile(r"\bphysics|astronomy|space|quantum\b", re.I), "Physics & Space"),
    (re.compile(r"\bphilosoph|ethics\b", re.I), "Philosophy"),
    (re.compile(r"\bpsycholog|brain|neuro|therapy\b", re.I), "Psychology"),
]


def _itunes_item_to_podcast(item: dict[str, Any]) -> dict[str, Any] | None:
    cid = item.get("collectionId")
    title = html.unescape((item.get("collectionName") or item.get("trackName") or "").strip())
    if not cid or not title:
        return None
    cid_int = int(cid)
    artist = html.unescape((item.get("artistName") or "Podcast").strip())[:240]
    ep_count = int(item.get("trackCount") or 0)
    rel_date = str(item.get("releaseDate") or "")
    ym = re.match(r"^(19\d\d|20\d\d)", rel_date)
    year = int(ym.group(1)) if ym else 0

    tags = [
        str(g).strip()
        for g in (item.get("genres") or [])
        if str(g).strip() and str(g).strip() != "Podcasts"
    ]
    blob = f"{title} {artist} {' '.join(tags)}"
    for rx, extra_tag in _PODCAST_TOPIC_RULES:
        if rx.search(blob) and extra_tag not in tags:
            tags.append(extra_tag)
    if not tags:
        tags = ["Society & Culture"]

    slug = f"pod-{cid_int}"
    ep_str = f"{ep_count:,} episodes" if ep_count > 0 else "Podcast series"
    return {
        "id": slug,
        "category": "podcast",
        "title": title[:290],
        "year": year,
        "studio": artist,
        "meta": f"{artist} · {ep_str}"[:290],
        "tags": tags[:9],
        "platforms": ["Apple Podcasts", "RSS"],
        "coverUrl": item.get("artworkUrl600") or item.get("artworkUrl100") or None,
        "tileColor": pick_color(slug),
        "playTimeAvg": ep_count or None,
        "totalReviews": ep_count or None,
        "ratingScore": 84.0,
        "isRecommendable": ep_count >= 5 and len(tags) >= 2,
    }


def _audible_item_to_podcast(p: dict[str, Any]) -> dict[str, Any] | None:
    if p.get("content_type") != "Podcast" or p.get("content_delivery_type") != "PodcastParent":
        return None
    asin = (p.get("asin") or "").strip()
    title = html.unescape((p.get("title") or "").strip())
    if not asin or not title:
        return None

    authors = [a.get("name", "").strip() for a in (p.get("authors") or []) if a.get("name")]
    narrators = [n.get("name", "").strip() for n in (p.get("narrators") or []) if n.get("name")]
    pub = (p.get("publisher_name") or "").strip()
    creator = (authors[0] if authors else (narrators[0] if narrators else (pub or "Audible")))[:240]
    is_orig = "audible" in pub.lower()

    tags: list[str] = ["Audible Original"] if is_orig else []
    for cl in p.get("category_ladders") or []:
        for rung in cl.get("ladder") or []:
            rname = (rung.get("name") or "").strip()
            if rname and rname not in ("Podcasts", "Audible Podcasts") and rname not in tags:
                tags.append(rname)

    blob = f"{title} {creator} {' '.join(tags)}"
    for rx, extra_tag in _PODCAST_TOPIC_RULES:
        if rx.search(blob) and extra_tag not in tags:
            tags.append(extra_tag)
    if not tags:
        tags = ["Storytelling"]

    r_dist = ((p.get("rating") or {}).get("overall_distribution")) or {}
    stars = float(r_dist.get("display_average_rating") or 0.0)
    num_ratings = int(r_dist.get("num_ratings") or 0)
    rating_100 = round(stars * 20.0, 1) if stars >= 2.5 else 82.0

    imgs = p.get("product_images") or {}
    cover = imgs.get("500") or imgs.get("1024") or next(iter(imgs.values()), None)
    rel = str(p.get("release_date") or "")
    ym = re.match(r"^(19\d\d|20\d\d)", rel)
    year = int(ym.group(1)) if ym else 0

    slug = f"aud-{asin}"
    star_str = f" · {stars:.1f}/5 on Audible" if stars >= 3.0 and num_ratings >= 3 else " · Audible"
    return {
        "id": slug,
        "category": "podcast",
        "title": title[:290],
        "year": year,
        "studio": creator,
        "meta": f"{creator}{star_str}"[:290],
        "tags": tags[:9],
        "platforms": ["Audible"] if is_orig else ["Audible", "RSS"],
        "coverUrl": cover,
        "tileColor": pick_color(slug),
        "totalReviews": num_ratings or None,
        "ratingScore": rating_100,
        "isRecommendable": len(tags) >= 2,
    }


def search_audible_podcasts_external(query: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        r = requests.get(
            "https://api.audible.com/1.0/catalog/products",
            params={
                "keywords": f"{query[:70]} podcast",
                "num_results": min(limit * 4, 25),
                "response_groups": "contributors,media,rating,category_ladders,product_attrs",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if r.status_code != 200:
            return []
        prods = r.json().get("products") or []
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for p in prods:
        parsed = _audible_item_to_podcast(p)
        if parsed:
            out.append(parsed)
            if len(out) >= limit:
                break
    return out


def fetch_audible_podcast_by_asin(asin: str) -> dict[str, Any] | None:
    try:
        r = requests.get(
            f"https://api.audible.com/1.0/catalog/products/{asin}",
            params={"response_groups": "contributors,media,rating,category_ladders,product_attrs"},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        prod = r.json().get("product") or {}
        return _audible_item_to_podcast(prod)
    except Exception:
        return None


def search_podcast_external(query: str, limit: int = 8) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    try:
        r = requests.get(
            "https://itunes.apple.com/search",
            params={
                "media": "podcast",
                "entity": "podcast",
                "country": "US",
                "limit": min(limit * 2, 16),
                "term": query[:80],
            },
            headers={"User-Agent": USER_AGENT},
            timeout=9,
        )
        if r.status_code == 200:
            for item in r.json().get("results") or []:
                parsed = _itunes_item_to_podcast(item)
                if parsed:
                    nt = re.sub(r"[^a-z0-9]", "", parsed["title"].lower())
                    if nt and nt not in seen_titles:
                        seen_titles.add(nt)
                        out.append(parsed)
                        if len(out) >= max(4, limit - 2):
                            break
    except Exception:
        pass

    for aud_item in search_audible_podcasts_external(query, limit=4):
        nt = re.sub(r"[^a-z0-9]", "", aud_item["title"].lower())
        if nt and nt not in seen_titles:
            seen_titles.add(nt)
            out.append(aud_item)
            if len(out) >= limit:
                break

    return out[:limit]


def fetch_podcast_by_id(collection_id: int) -> dict[str, Any] | None:
    try:
        r = requests.get(
            "https://itunes.apple.com/lookup",
            params={"id": int(collection_id), "entity": "podcast"},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        rows = r.json().get("results") or []
        for item in rows:
            parsed = _itunes_item_to_podcast(item)
            if parsed:
                return parsed
    except Exception:
        return None
    return None


# ============================================================================
# 4. STEAM PUBLIC PROFILE LIBRARY IMPORT
# ============================================================================
def parse_steam_input(raw: str) -> tuple[str, str] | None:
    trimmed = (raw or "").strip()
    if not trimmed:
        return None
    m_prof = re.search(r"steamcommunity\.com/profiles/(\d{17})", trimmed, re.I)
    if m_prof:
        return ("steamid64", m_prof.group(1))
    m_van = re.search(r"steamcommunity\.com/id/([^/?#]+)", trimmed, re.I)
    if m_van:
        return ("vanity", requests.utils.unquote(m_van.group(1)))
    if re.fullmatch(r"\d{17}", trimmed):
        return ("steamid64", trimmed)
    cleaned = trimmed.lstrip("@").rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{2,64}", cleaned):
        return ("invalid", cleaned)
    return ("vanity", cleaned)


def fetch_steam_library(raw_input: str, override_key: str = "") -> tuple[int, dict[str, Any]]:
    server_key = os.environ.get("STEAM_API_KEY", "").strip()
    api_key = server_key or override_key.strip()
    has_server_key = bool(server_key)

    parsed = parse_steam_input(raw_input)
    if not parsed or parsed[0] == "invalid":
        return 400, {
            "code": "INVALID_INPUT",
            "error": "Enter a Steam username (vanity URL), profile URL, or 17-digit SteamID64.",
            "hasServerApiKey": has_server_key,
        }

    kind, val = parsed
    steam_id64 = val if kind == "steamid64" else ""
    persona_name = ""
    privacy_state = ""

    if api_key and kind == "vanity":
        r_res = requests.get(
            "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v0001/",
            params={"key": api_key, "vanityurl": val},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if r_res.status_code in (401, 403):
            return 401, {
                "code": "INVALID_API_KEY",
                "error": "Steam rejected the Steam Web API key (HTTP 403).",
                "hasServerApiKey": has_server_key,
            }
        if r_res.status_code == 200:
            resp = r_res.json().get("response") or {}
            if resp.get("success") == 1 and resp.get("steamid"):
                steam_id64 = str(resp["steamid"])

    # Verify public XML profile metadata & privacyState
    xml_url = (
        f"https://steamcommunity.com/profiles/{steam_id64}?xml=1"
        if steam_id64
        else f"https://steamcommunity.com/id/{val}?xml=1"
    )
    try:
        r_xml = requests.get(xml_url, headers={"User-Agent": USER_AGENT}, timeout=10)
        if r_xml.status_code == 200:
            root = ET.fromstring(r_xml.text)
            if root.tag == "response" and root.findtext("error"):
                return 404, {
                    "code": "NOT_FOUND",
                    "error": PRIVATE_OR_HIDDEN_MESSAGE,
                    "hasServerApiKey": has_server_key,
                }
            steam_id64 = (root.findtext("steamID64") or "").strip() or steam_id64
            persona_name = (root.findtext("steamID") or "").strip() or persona_name
            privacy_state = (root.findtext("privacyState") or "").strip() or privacy_state
    except Exception:
        pass

    if not steam_id64:
        return 404, {
            "code": "NOT_FOUND",
            "error": PRIVATE_OR_HIDDEN_MESSAGE,
            "hasServerApiKey": has_server_key,
        }

    if privacy_state and privacy_state != "public":
        return 403, {
            "code": "PRIVATE_PROFILE",
            "error": PRIVATE_OR_HIDDEN_MESSAGE,
            "hasServerApiKey": has_server_key,
        }

    if not api_key:
        return 503, {
            "code": "MISSING_STEAM_API_KEY",
            "error": "STEAM_API_KEY is required on the Function App to fetch full owned libraries.",
            "hasServerApiKey": False,
        }

    r_owned = requests.get(
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/",
        params={
            "key": api_key,
            "steamid": steam_id64,
            "include_appinfo": "true",
            "include_played_free_games": "true",
            "format": "json",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=14,
    )
    if r_owned.status_code in (401, 403):
        return 401, {
            "code": "INVALID_API_KEY",
            "error": "Steam rejected the Steam Web API key (HTTP 403).",
            "hasServerApiKey": has_server_key,
        }
    if r_owned.status_code != 200:
        return 502, {
            "code": "UPSTREAM_ERROR",
            "error": "Steam servers did not respond in time. Please try again.",
            "hasServerApiKey": has_server_key,
        }

    raw_games = (r_owned.json().get("response") or {}).get("games")
    if not isinstance(raw_games, list) or len(raw_games) == 0:
        return 403, {
            "code": "HIDDEN_LIBRARY",
            "error": PRIVATE_OR_HIDDEN_MESSAGE,
            "hasServerApiKey": has_server_key,
        }

    games = []
    total_mins = 0
    for g in raw_games:
        aid = g.get("appid")
        gname = g.get("name")
        if not aid or not gname:
            continue
        mins = int(g.get("playtime_forever") or 0)
        total_mins += mins
        games.append(
            {
                "appId": int(aid),
                "name": gname,
                "playtimeForeverMinutes": mins,
                "playtimeHours": round(mins / 60.0, 1),
                "coverUrl": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
            }
        )

    games.sort(key=lambda x: x["playtimeForeverMinutes"], reverse=True)
    return 200, {
        "profile": {
            "steamId64": steam_id64,
            "personaName": persona_name or val,
        },
        "games": games,
        "totalGames": len(games),
        "totalHours": round(total_mins / 60.0),
        "hasServerApiKey": has_server_key,
    }
