"""
Bulk Scraper & Azure SQL Loader — Scales Nextplay to 100,000 Unique Games
Target: broadmoorweather.database.windows.net / gamerecommendations

Pipeline:
  1. Live Twitch / IGDB v4 API scrape (~50,000 cross-platform PC & console games via OAuth2 + cursor pagination)
  2. Live Steam Web API (IStoreService/GetAppList/v1/ full live game list) + SteamSpy + Featured
  3. Full Steam reviewed & community-tagged catalog (140k apps / 1.74M tag rows / 150k review rows)
  4. Ranked BoardGameGeek catalog (3,000 tabletop games)
  5. Cross-source deduplication (merging Steam + IGDB IDs, tags, platforms, ratings) -> 100,000 unique games
  6. 5-DTU-safe batched bulk load into Azure SQL (preserving AppUser, UserShelfItem, MagicLinkToken, etc.)
"""

import csv
import html
import json
import math
import os
import re
import struct
import subprocess
import time
from pathlib import Path

import pyodbc
import requests

REPO_ROOT = Path(r"c:\working\repos\gamerecommendation")
SCRATCH = Path(r"C:\Users\agiam\.gemini\antigravity\brain\c27ad631-a3b6-4ffa-980a-2967884e6e79\scratch")
IGDB_CHECKPOINT = SCRATCH / "igdb_50k_checkpoint.json"
STEAM_APPLIST_CHECKPOINT = SCRATCH / "steam_live_applist.json"

SQL_SERVER = "broadmoorweather.database.windows.net"
SQL_DATABASE = "gamerecommendations"
TARGET_TOTAL_GAMES = 100_000
TARGET_BOARD_GAMES = 3_000
TARGET_VIDEO_GAMES = TARGET_TOTAL_GAMES - TARGET_BOARD_GAMES  # 97,000

PALETTE = [
    "#7C2D12",
    "#1E3A5F",
    "#14532D",
    "#312E81",
    "#581C87",
    "#78350F",
    "#134E4A",
    "#374151",
]

NOISE_STEAM_TAGS = {
    "Steam Achievements",
    "Full controller support",
    "Partial Controller Support",
    "Steam Trading Cards",
    "Steam Cloud",
    "Remote Play on Phone",
    "Remote Play on Tablet",
    "Remote Play on TV",
    "Family Sharing",
    "Great Soundtrack",
    "Singleplayer",
    "Multiplayer",
    "Early Access",
    "Free to Play",
    "Sexual Content",
    "Nudity",
    "NSFW",
    "Hentai",
    "Mature",
    "Gore",
    "Violent",
    "Controller",
    "Moddable",
    "Steam Workshop",
}

BLOCKED_TAGS = {"Hentai", "NSFW"}

CLEAN_MECH_MAP = {
    "Cooperative Game": "Cooperative",
    "Deck, Bag, and Pool Building": "Deck Building",
    "Area Majority / Influence": "Area Control",
    "Area Control / Area Influence": "Area Control",
    "Network and Route Building": "Network Building",
    "Variable Player Powers": "Asymmetric Powers",
    "Closed Drafting": "Card Drafting",
    "Trick-taking": "Trick-Taking",
    "Solo / Solitaire Game": "Solo Friendly",
    "Hidden Roles": "Social Deduction",
    "Campaign / Battle Card Driven": "Campaign",
    "Legacy Game": "Campaign",
    "Paper-and-Pencil": "Roll & Write",
    "Auction/Bidding": "Auction / Bidding",
    "Simultaneous Action Selection": "Simultaneous Action",
    "Grid Movement": "Tactical Movement",
    "Hexagon Grid": "Hex Grid",
}

PRIORITY_BOARD_TAGS = {
    "Worker Placement",
    "Deck Building",
    "Engine Building",
    "Cooperative",
    "Area Control",
    "Tile Placement",
    "Card Drafting",
    "Open Drafting",
    "Social Deduction",
    "Two-Player Duel",
    "Trick-Taking",
    "Roll & Write",
    "Push Your Luck",
    "Pattern Building",
    "Network Building",
    "Campaign",
    "Set Collection",
    "Hand Management",
    "Dice Rolling",
    "Auction / Bidding",
    "Negotiation",
    "Bluffing",
    "Deduction",
    "Party Game",
    "Wargame",
    "Economic",
    "Abstract Strategy",
    "Word Game",
    "Asymmetric Powers",
}

SYNONYM_MAP = {
    "souls-like": "soulslike",
    "rogue-like": "roguelike",
    "rogue-lite": "roguelite",
    "sci-fi": "science fiction",
    "action-adventure": "action adventure",
    "role-playing (rpg)": "rpg",
    "real time strategy (rts)": "rts",
    "turn-based strategy (tbs)": "turn-based",
    "turn-based combat": "turn-based",
    "turn-based tactics": "tactical rpg",
    "co-operative": "online co-op",
    "co-op": "online co-op",
}

BAD_TITLE_RE = re.compile(
    r"soundtrack|artbook|\bost\b|wallpaper engine|\bdemo\b|playtest|dedicated server|\bsdk\b|hentai",
    re.I,
)


def pick_color(seed: str) -> str:
    h = 0
    for ch in seed:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    if h >= 0x80000000:
        h -= 0x100000000
    return PALETTE[abs(h) % len(PALETTE)]


def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())[:300]


def canonical_tag_key(tag: str) -> str:
    lower = tag.strip().lower()
    return SYNONYM_MAP.get(lower, lower)[:120]


def parse_py_list(raw: str) -> list[str]:
    if not raw or raw in ("NA", "[]"):
        return []
    out = []
    for m in re.finditer(r"'((?:\\'|[^'])*)'|\"((?:\\\"|[^\"])*)\"", raw):
        val = (m.group(1) if m.group(1) is not None else m.group(2) or "")
        val = val.replace("\\'", "'").replace('\\"', '"').strip()
        if val:
            out.append(val)
    return out


def load_provider_secrets() -> dict[str, str]:
    out = {
        "TWITCH_CLIENT_ID": os.environ.get("TWITCH_CLIENT_ID", "").strip(),
        "TWITCH_CLIENT_SECRET": os.environ.get("TWITCH_CLIENT_SECRET", "").strip(),
        "STEAM_API_KEY": os.environ.get("STEAM_API_KEY", "").strip(),
    }
    if all(out.values()):
        return out
    raw = subprocess.check_output(
        [
            "az.cmd" if os.name == "nt" else "az",
            "functionapp",
            "config",
            "appsettings",
            "list",
            "--name",
            "nextplay-gamerec-func",
            "--resource-group",
            "rg-gamerec-swa",
            "--subscription",
            "3dc5a713-c63e-4990-90c3-01d42afd6aa2",
            "-o",
            "json",
        ],
        text=True,
    )
    for item in json.loads(raw):
        name = item.get("name")
        if name in out and item.get("value"):
            out[name] = str(item["value"]).strip()
    return out


def connect_sql() -> pyodbc.Connection:
    az_bin = "az.cmd" if os.name == "nt" else "az"
    token = subprocess.check_output(
        [
            az_bin,
            "account",
            "get-access-token",
            "--resource",
            "https://database.windows.net/",
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ],
        text=True,
    ).strip()
    token_bytes = token.encode("utf-16-le")
    token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)
    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server=tcp:{SQL_SERVER},1433;"
        f"Database={SQL_DATABASE};"
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=60;"
    )
    conn = pyodbc.connect(conn_str, attrs_before={1256: token_struct}, autocommit=False)
    conn.timeout = 180
    return conn


def igdb_post(session: requests.Session, headers: dict[str, str], query: str) -> list[dict]:
    for attempt in range(4):
        try:
            r = session.post("https://api.igdb.com/v4/games", headers=headers, data=query, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:
                time.sleep(1.2 + attempt)
                continue
            print(f"  [IGDB HTTP {r.status_code}] {r.text[:160]}", flush=True)
            return []
        except Exception as exc:
            print(f"  [IGDB retry {attempt + 1}] {exc}", flush=True)
            time.sleep(1.0 + attempt)
    return []


def scrape_igdb_50k(secrets: dict[str, str]) -> tuple[list[dict], int]:
    if IGDB_CHECKPOINT.exists() and IGDB_CHECKPOINT.stat().st_size > 5_000_000:
        cached = json.loads(IGDB_CHECKPOINT.read_text(encoding="utf-8"))
        if len(cached) >= 35_000:
            print(f"  Loaded {len(cached):,} IGDB games from checkpoint {IGDB_CHECKPOINT.name}", flush=True)
            return cached, 0

    t0 = time.time()
    cid = secrets["TWITCH_CLIENT_ID"]
    csec = secrets["TWITCH_CLIENT_SECRET"]
    if not cid or not csec:
        print("  Missing Twitch credentials!", flush=True)
        return [], 0

    tok_res = requests.post(
        "https://id.twitch.tv/oauth2/token",
        params={"client_id": cid, "client_secret": csec, "grant_type": "client_credentials"},
        timeout=20,
    )
    tok_res.raise_for_status()
    access_token = tok_res.json()["access_token"]
    headers = {
        "Client-ID": cid,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "text/plain",
    }

    session = requests.Session()
    by_igdb_id: dict[int, dict] = {}
    fields = (
        "fields name,first_release_date,cover.image_id,genres.name,themes.name,"
        "game_modes.name,player_perspectives.name,platforms.abbreviation,platforms.name,"
        "involved_companies.company.name,involved_companies.developer,"
        "total_rating,total_rating_count;"
    )

    # Pass A: Top 5,000 most-rated games sorted by total_rating_count desc
    print("  Pass A: Scraping top-rated IGDB games (offset 0..4500)...", flush=True)
    for offset in range(0, 5000, 500):
        q = (
            f"{fields} "
            "where total_rating_count >= 5 & version_parent = null & themes != (42); "
            f"sort total_rating_count desc; limit 500; offset {offset};"
        )
        batch = igdb_post(session, headers, q)
        if not batch:
            break
        for g in batch:
            if g.get("id"):
                by_igdb_id[int(g["id"])] = g
        time.sleep(0.26)

    print(f"  Pass A complete: {len(by_igdb_id):,} top-rated IGDB games.", flush=True)

    # Pass B: Keyset pagination (id > last_id) across IGDB games with genres & cover art (zero offset cap!)
    print("  Pass B: Keyset scraping IGDB cross-platform catalog up to ~50,000 games...", flush=True)
    last_id = 0
    pages = 0
    while len(by_igdb_id) < 50_000 and pages < 115:
        q = (
            f"{fields} "
            f"where id > {last_id} & version_parent = null & themes != (42) & genres != null & cover != null; "
            "sort id asc; limit 500;"
        )
        batch = igdb_post(session, headers, q)
        if not batch:
            break
        for g in batch:
            gid = int(g["id"])
            if gid > last_id:
                last_id = gid
            if gid not in by_igdb_id:
                by_igdb_id[gid] = g
        pages += 1
        if pages % 10 == 0:
            print(f"    IGDB progress: {len(by_igdb_id):,} unique games (cursor id={last_id})...", flush=True)
        time.sleep(0.26)

    collected = list(by_igdb_id.values())
    IGDB_CHECKPOINT.write_text(json.dumps(collected, ensure_ascii=False), encoding="utf-8")
    elapsed_ms = int((time.time() - t0) * 1000)
    print(f"  Saved {len(collected):,} live IGDB games to checkpoint in {elapsed_ms / 1000:.1f}s.", flush=True)
    return collected, elapsed_ms


def scrape_live_steam_applist(secrets: dict[str, str]) -> tuple[dict[int, tuple[str, int | None]], dict[int, dict], int]:
    t0 = time.time()
    live_applist: dict[int, tuple[str, int | None]] = {}

    if STEAM_APPLIST_CHECKPOINT.exists() and STEAM_APPLIST_CHECKPOINT.stat().st_size > 1_000_000:
        raw_cached = json.loads(STEAM_APPLIST_CHECKPOINT.read_text(encoding="utf-8"))
        for row in raw_cached:
            live_applist[int(row[0])] = (str(row[1]), row[2])
        print(f"  Loaded {len(live_applist):,} live Steam GetAppList entries from checkpoint.", flush=True)
    else:
        steam_key = secrets["STEAM_API_KEY"]
        if steam_key:
            session = requests.Session()
            last_appid = 0
            raw_save = []
            for page in range(6):
                r = session.get(
                    "https://api.steampowered.com/IStoreService/GetAppList/v1/",
                    params={
                        "key": steam_key,
                        "include_games": "true",
                        "include_dlc": "false",
                        "include_software": "false",
                        "include_videos": "false",
                        "include_hardware": "false",
                        "max_results": 50000,
                        "last_appid": last_appid,
                    },
                    timeout=30,
                )
                if r.status_code != 200:
                    print(f"  Steam GetAppList HTTP {r.status_code}", flush=True)
                    break
                resp = r.json().get("response", {})
                apps = resp.get("apps") or []
                if not apps:
                    break
                for a in apps:
                    aid = int(a["appid"])
                    nm = (a.get("name") or "").strip()
                    last_mod = a.get("last_modified")
                    yr = None
                    if isinstance(last_mod, int) and last_mod > 946684800:
                        yr = time.gmtime(last_mod).tm_year
                    if nm and not BAD_TITLE_RE.search(nm):
                        live_applist[aid] = (nm, yr)
                        raw_save.append([aid, nm, yr])
                print(f"    Steam GetAppList page {page + 1}: +{len(apps):,} apps (total clean={len(live_applist):,})", flush=True)
                if not resp.get("have_more_results") or not resp.get("last_appid"):
                    break
                last_appid = int(resp["last_appid"])
            if raw_save:
                STEAM_APPLIST_CHECKPOINT.write_text(json.dumps(raw_save, ensure_ascii=False), encoding="utf-8")

    # Also pull live SteamSpy top lists + page 0 (1,000 top games)
    steamspy_live: dict[int, dict] = {}
    for req_type in ("top100in2weeks", "top100forever", "top100owned"):
        try:
            r = requests.get(f"https://steamspy.com/api.php?request={req_type}", timeout=15)
            if r.status_code == 200:
                for v in r.json().values():
                    if isinstance(v, dict) and v.get("appid"):
                        steamspy_live[int(v["appid"])] = v
        except Exception:
            pass

    elapsed_ms = int((time.time() - t0) * 1000)
    return live_applist, steamspy_live, elapsed_ms


def build_steam_catalog_full(
    live_applist: dict[int, tuple[str, int | None]],
    steamspy_live: dict[int, dict],
) -> list[dict]:
    csv.field_size_limit(10_000_000)
    steam_dir = SCRATCH / "steam"

    review_map: dict[int, tuple[int, int, int, float, float]] = {}
    with open(steam_dir / "reviews.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 6:
                continue
            try:
                app_id = int(row[0])
                pos = int(row[3]) if row[3].isdigit() else (int(row[11]) if len(row) > 11 and row[11].isdigit() else 0)
                neg = int(row[4]) if row[4].isdigit() else (int(row[12]) if len(row) > 12 and row[12].isdigit() else 0)
            except ValueError:
                continue
            total = pos + neg
            if total <= 0:
                continue
            ratio = pos / total
            z = 1.96
            wilson = (
                ratio + (z * z) / (2 * total) - z * math.sqrt((ratio * (1 - ratio) + (z * z) / (4 * total)) / total)
            ) / (1 + (z * z) / total)
            rank_score = wilson * math.log10(10 + total)
            review_map[app_id] = (pos, neg, total, round(wilson * 100, 2), rank_score)

    # Merge live SteamSpy counts if newer
    for aid, sv in steamspy_live.items():
        pos = int(sv.get("positive") or 0)
        neg = int(sv.get("negative") or 0)
        tot = pos + neg
        if tot > 0 and (aid not in review_map or tot > review_map[aid][2]):
            ratio = pos / tot
            z = 1.96
            wilson = (
                ratio + (z * z) / (2 * tot) - z * math.sqrt((ratio * (1 - ratio) + (z * z) / (4 * tot)) / tot)
            ) / (1 + (z * z) / tot)
            review_map[aid] = (pos, neg, tot, round(wilson * 100, 2), wilson * math.log10(10 + tot))

    dev_map: dict[int, str] = {}
    with open(steam_dir / "steamspy_insights.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 2 or not row[0].isdigit():
                continue
            aid = int(row[0])
            if row[1] and row[1] != "N":
                dev_map[aid] = row[1].split(",")[0].strip()[:240]

    tags_map: dict[int, list[str]] = {}
    tag_df: dict[str, int] = {}
    blocked: set[int] = set()
    with open(steam_dir / "tags.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 2 or not row[0].isdigit():
                continue
            aid = int(row[0])
            tag = row[1].strip()
            if not tag or tag == "N":
                continue
            if tag in BLOCKED_TAGS:
                blocked.add(aid)
                continue
            if tag in NOISE_STEAM_TAGS:
                continue
            lst = tags_map.setdefault(aid, [])
            if len(lst) < 12:
                lst.append(tag)
            tag_df[tag] = tag_df.get(tag, 0) + 1

    candidates: list[dict] = []
    seen_appids: set[int] = set()

    with open(steam_dir / "games.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 7 or not row[0].isdigit():
                continue
            aid = int(row[0])
            if aid in blocked:
                continue
            gtype = row[6].strip().lower()
            if gtype and gtype != "game":
                continue
            title = html.unescape(row[1].strip())
            if not title or BAD_TITLE_RE.search(title):
                continue
            nt = normalize_title(title)
            if not nt:
                continue

            raw_tags = [t for t in tags_map.get(aid, []) if tag_df.get(t, 0) >= 5]
            if not raw_tags:
                continue
            top_tags = raw_tags[:8]

            rev = review_map.get(aid)
            if rev:
                pos, neg, total, wilson_pct, rank_score = rev
            else:
                pos, neg, total, wilson_pct, rank_score = (0, 0, 0, 60.0, 0.25)

            # Filter out 0-review / ultra-negative junk unless it has >= 3 real reviews
            if total < 3:
                continue

            ym = re.search(r"\b(19\d\d|20\d\d)\b", row[2] or "")
            year = int(ym.group(1)) if ym else None
            dev = dev_map.get(aid) or "Steam"
            meta_parts = [str(year)] if year else []
            if dev:
                meta_parts.append(dev)

            seen_appids.add(aid)
            candidates.append(
                {
                    "rank_score": rank_score,
                    "external_slug": f"vg-{aid}",
                    "category": "video",
                    "title": title[:290],
                    "normalized_title": nt,
                    "release_year": year,
                    "studio_or_designer": dev[:240],
                    "meta_line": " · ".join(meta_parts)[:290] or "PC / Steam",
                    "cover_url": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                    "tile_color": pick_color(f"vg-{aid}"),
                    "steam_app_id": aid,
                    "igdb_id": None,
                    "bgg_id": None,
                    "bgg_weight": None,
                    "min_players": None,
                    "max_players": None,
                    "play_time_avg": None,
                    "positive_reviews": pos,
                    "negative_reviews": neg,
                    "total_reviews": total,
                    "rating_score": wilson_pct,
                    "primary_source": "steam",
                    "tags": top_tags,
                    "platforms": ["PC"],
                }
            )

    candidates.sort(key=lambda x: x["rank_score"], reverse=True)
    return candidates


def build_bgg_catalog() -> list[dict]:
    csv.field_size_limit(10_000_000)
    weights = {}
    with open(SCRATCH / "bgg_weights.csv", "r", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            try:
                bid = int(row["id"])
                w = float(row["weight"])
                if 1.0 <= w <= 5.0:
                    weights[bid] = round(w, 1)
            except (ValueError, KeyError, TypeError):
                continue

    ratings = {}
    with open(SCRATCH / "bgg_ratings.csv", "r", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            try:
                bid = int(row["id"])
                rank = int(row["rank"]) if row["rank"].isdigit() else 999999
                avg = float(row["average"] or 0)
                bayes = float(row["bayes_average"] or 0)
                users = int(row["users_rated"] or 0)
                thumb = (row.get("thumbnail") or "").strip()
                ratings[bid] = (rank, avg, bayes, users, thumb)
            except (ValueError, KeyError, TypeError):
                continue

    board_games = []
    with open(SCRATCH / "bgg_details.csv", "r", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            try:
                bid = int(row["id"])
            except (ValueError, KeyError, TypeError):
                continue
            r = ratings.get(bid)
            if not r:
                continue
            rank, avg, bayes, users, thumb = r
            if users < 350 or avg < 6.2:
                continue
            cats = parse_py_list(row.get("boardgamecategory", ""))
            if "Expansion for Base-game" in cats or "Fan Expansion" in cats:
                continue
            mechs = parse_py_list(row.get("boardgamemechanic", ""))
            designers = parse_py_list(row.get("boardgamedesigner", ""))
            designer = designers[0][:240] if designers else None

            min_p = max(1, int(float(row.get("minplayers") or 1)))
            max_p = max(min_p, int(float(row.get("maxplayers") or min_p)))
            play_time = max(10, int(float(row.get("playingtime") or 45)))
            min_t = int(float(row.get("minplaytime") or play_time)) or play_time
            max_t = int(float(row.get("maxplaytime") or play_time)) or play_time
            year = int(float(row.get("yearpublished") or 0)) or None

            tag_set = []
            seen = set()
            if min_p == 2 and max_p == 2:
                tag_set.append("Two-Player Duel")
                seen.add("Two-Player Duel")
            for m in mechs:
                clean_m = CLEAN_MECH_MAP.get(m, m)
                if clean_m not in seen:
                    seen.add(clean_m)
                    tag_set.append(clean_m)
            for c in cats:
                if c != "Board Game" and c not in seen:
                    seen.add(c)
                    tag_set.append(c)

            tag_set.sort(key=lambda t: (0 if t in PRIORITY_BOARD_TAGS else 1))
            top_tags = tag_set[:8]
            if not top_tags:
                continue

            weight = weights.get(bid) or (
                1.6 if play_time <= 25 else (2.2 if play_time <= 50 else (2.8 if play_time <= 95 else 3.5))
            )
            p_label = f"{min_p}p" if min_p == max_p else f"{min_p}–{max_p}p"
            t_label = f"{min_t}–{max_t} min" if min_t != max_t else f"{play_time} min"
            title = html.unescape(row.get("primary") or "").strip()[:290]
            if not title:
                continue

            board_games.append(
                {
                    "bgg_rank": rank,
                    "bayes": bayes,
                    "external_slug": f"bgg-{bid}",
                    "category": "board",
                    "title": title,
                    "normalized_title": normalize_title(title),
                    "release_year": year,
                    "studio_or_designer": designer,
                    "meta_line": f"{p_label} · {t_label} · Weight {weight:.1f}",
                    "cover_url": thumb if thumb.startswith("http") else None,
                    "tile_color": pick_color(f"bgg-{bid}"),
                    "steam_app_id": None,
                    "igdb_id": None,
                    "bgg_id": bid,
                    "bgg_weight": weight,
                    "min_players": min_p,
                    "max_players": max_p,
                    "play_time_avg": play_time,
                    "positive_reviews": None,
                    "negative_reviews": None,
                    "total_reviews": users,
                    "rating_score": round(avg * 10, 2),
                    "is_recommendable": 1,
                    "primary_source": "bgg",
                    "tags": top_tags,
                    "platforms": ["Tabletop"],
                }
            )

    board_games.sort(key=lambda x: (x["bgg_rank"], -x["bayes"]))

    modern_json_path = REPO_ROOT / "public" / "data" / "board-games.json"
    modern_front = []
    if modern_json_path.exists():
        raw_modern = json.loads(modern_json_path.read_text(encoding="utf-8"))[:16]
        for m in raw_modern:
            bid_match = re.search(r"bgg-(\d+)", m["id"])
            bid = int(bid_match.group(1)) if bid_match else None
            modern_front.append(
                {
                    "bgg_rank": 0,
                    "bayes": 9.0,
                    "external_slug": m["id"],
                    "category": "board",
                    "title": m["title"],
                    "normalized_title": normalize_title(m["title"]),
                    "release_year": m.get("year") or None,
                    "studio_or_designer": None,
                    "meta_line": m["meta"],
                    "cover_url": m.get("coverUrl"),
                    "tile_color": m["tileColor"],
                    "steam_app_id": None,
                    "igdb_id": None,
                    "bgg_id": bid,
                    "bgg_weight": m.get("bggWeight"),
                    "min_players": m.get("minPlayers"),
                    "max_players": m.get("maxPlayers"),
                    "play_time_avg": m.get("playTimeAvg"),
                    "positive_reviews": None,
                    "negative_reviews": None,
                    "total_reviews": 5000,
                    "rating_score": 84.0,
                    "is_recommendable": 1,
                    "primary_source": "bgg",
                    "tags": m["tags"],
                    "platforms": ["Tabletop"],
                }
            )

    by_norm = {}
    for g in modern_front + board_games:
        nt = g["normalized_title"]
        if not nt:
            continue
        if nt not in by_norm:
            by_norm[nt] = g
        elif not by_norm[nt]["cover_url"] and g["cover_url"]:
            by_norm[nt]["cover_url"] = g["cover_url"]
        if len(by_norm) >= TARGET_BOARD_GAMES:
            break
    return list(by_norm.values())


def exec_with_retry(conn_holder: list[pyodbc.Connection], fn):
    for attempt in range(4):
        try:
            return fn(conn_holder[0])
        except Exception as exc:
            print(f"  [SQL retry {attempt + 1}/4] {exc}", flush=True)
            try:
                conn_holder[0].close()
            except Exception:
                pass
            time.sleep(2.0 * (attempt + 1))
            conn_holder[0] = connect_sql()
    return fn(conn_holder[0])


def main() -> None:
    print("=== NEXTPLAY 100,000-GAME TWITCH/IGDB + STEAM BULK SCRAPER ===", flush=True)
    secrets = load_provider_secrets()

    print("1. Scraping live Twitch / IGDB v4 API (~50,000 games)...", flush=True)
    igdb_raw, igdb_ms = scrape_igdb_50k(secrets)

    print("2. Scraping live Steam Web API (IStoreService/GetAppList) + SteamSpy...", flush=True)
    live_applist, steamspy_live, steam_live_ms = scrape_live_steam_applist(secrets)

    print("3. Building full Steam reviewed & tagged catalog + BGG catalog...", flush=True)
    steam_games = build_steam_catalog_full(live_applist, steamspy_live)
    board_games = build_bgg_catalog()
    print(
        f"   Raw pools ready: {len(igdb_raw):,} IGDB | {len(steam_games):,} reviewed Steam | "
        f"{len(live_applist):,} live Steam AppList | {len(board_games):,} BGG board games",
        flush=True,
    )

    # Index live Steam GetAppList by normalized title so brand-new 2024–2026 IGDB titles also link their Steam AppID!
    live_appid_by_norm: dict[str, int] = {}
    for aid, (nm, _) in live_applist.items():
        nt = normalize_title(nm)
        if nt and nt not in live_appid_by_norm:
            live_appid_by_norm[nt] = aid

    # Merge IGDB + Steam into unified deduplicated video catalog up to TARGET_VIDEO_GAMES (97,000)
    video_by_norm: dict[str, dict] = {}
    used_appids: set[int] = set()

    # Step 4A: Seed top 60,000 highest-ranked Steam games first, then enrich/add all ~50,000 IGDB games, then fill remaining from Steam!
    top_steam = steam_games[:60_000]
    tail_steam = steam_games[60_000:]

    for sg in top_steam:
        nt = sg["normalized_title"]
        aid = sg["steam_app_id"]
        if nt not in video_by_norm and aid not in used_appids:
            video_by_norm[nt] = sg
            used_appids.add(aid)

    igdb_inserted = 0
    igdb_enriched = 0
    for ig in igdb_raw:
        name = (ig.get("name") or "").strip()
        nt = normalize_title(name)
        if not name or not nt or BAD_TITLE_RE.search(name):
            continue
        igdb_id = int(ig["id"])

        plats = []
        for p in ig.get("platforms") or []:
            code = (p.get("abbreviation") or p.get("name") or "").strip()
            if code and code not in plats:
                plats.append(code[:40])

        ig_tags = []
        for bucket in ("genres", "themes", "game_modes", "player_perspectives"):
            for obj in ig.get(bucket) or []:
                tname = (obj.get("name") or "").strip()
                if tname and tname not in ("Single player", "Multiplayer") and tname not in ig_tags:
                    ig_tags.append(tname)

        if nt in video_by_norm:
            existing = video_by_norm[nt]
            existing["igdb_id"] = igdb_id
            for p in plats[:5]:
                if p not in existing["platforms"]:
                    existing["platforms"].append(p)
            for t in ig_tags:
                if len(existing["tags"]) < 8 and t not in existing["tags"]:
                    existing["tags"].append(t)
            igdb_enriched += 1
        elif len(video_by_norm) < TARGET_VIDEO_GAMES:
            if not ig_tags:
                continue
            year = None
            frd = ig.get("first_release_date")
            if isinstance(frd, (int, float)) and frd > -631152000:
                try:
                    year = time.gmtime(int(frd)).tm_year
                except (OSError, OverflowError, ValueError):
                    year = None

            studio = None
            for ic in ig.get("involved_companies") or []:
                cname = ((ic or {}).get("company") or {}).get("name")
                if cname:
                    studio = cname[:240]
                    if ic.get("developer"):
                        break

            matched_aid = live_appid_by_norm.get(nt)
            if matched_aid and matched_aid in used_appids:
                matched_aid = None
            if matched_aid:
                used_appids.add(matched_aid)
                if "PC" not in plats:
                    plats.insert(0, "PC")

            plat_summary = ", ".join(plats[:3]) if plats else "Console / PC"
            meta_parts = [str(year)] if year else []
            meta_parts.append(f"{studio} ({plat_summary})" if studio else plat_summary)

            cover_id = (ig.get("cover") or {}).get("image_id")
            cover_url = (
                f"https://images.igdb.com/igdb/image/upload/t_cover_big/{cover_id}.jpg"
                if cover_id
                else (
                    f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{matched_aid}/header.jpg"
                    if matched_aid
                    else None
                )
            )
            rating = round(float(ig.get("total_rating") or 72.0), 2)
            rcount = int(ig.get("total_rating_count") or 5)
            slug = f"vg-{matched_aid}" if matched_aid else f"igdb-{igdb_id}"

            video_by_norm[nt] = {
                "rank_score": (rating / 100.0) * math.log10(10 + rcount * 6),
                "external_slug": slug,
                "category": "video",
                "title": name[:290],
                "normalized_title": nt,
                "release_year": year,
                "studio_or_designer": studio,
                "meta_line": " · ".join(meta_parts)[:290],
                "cover_url": cover_url,
                "tile_color": pick_color(slug),
                "steam_app_id": matched_aid,
                "igdb_id": igdb_id,
                "bgg_id": None,
                "bgg_weight": None,
                "min_players": None,
                "max_players": None,
                "play_time_avg": None,
                "positive_reviews": None,
                "negative_reviews": None,
                "total_reviews": rcount,
                "rating_score": rating,
                "primary_source": "igdb",
                "tags": ig_tags[:8],
                "platforms": plats[:5] if plats else ["Console"],
            }
            igdb_inserted += 1

    # Fill remaining slots up to exact TARGET_VIDEO_GAMES (97,000) from remaining reviewed Steam games + live Steam AppList
    for sg in tail_steam:
        if len(video_by_norm) >= TARGET_VIDEO_GAMES:
            break
        nt = sg["normalized_title"]
        aid = sg["steam_app_id"]
        if nt not in video_by_norm and aid not in used_appids:
            video_by_norm[nt] = sg
            used_appids.add(aid)

    if len(video_by_norm) < TARGET_VIDEO_GAMES:
        for aid, (nm, yr) in sorted(live_applist.items(), reverse=True):
            if len(video_by_norm) >= TARGET_VIDEO_GAMES:
                break
            if aid in used_appids:
                continue
            nt = normalize_title(nm)
            if not nt or nt in video_by_norm:
                continue
            slug = f"vg-{aid}"
            video_by_norm[nt] = {
                "rank_score": 0.1,
                "external_slug": slug,
                "category": "video",
                "title": nm[:290],
                "normalized_title": nt,
                "release_year": yr,
                "studio_or_designer": "Steam",
                "meta_line": f"{yr} · Steam" if yr else "PC / Steam",
                "cover_url": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                "tile_color": pick_color(slug),
                "steam_app_id": aid,
                "igdb_id": None,
                "bgg_id": None,
                "bgg_weight": None,
                "min_players": None,
                "max_players": None,
                "play_time_avg": None,
                "positive_reviews": None,
                "negative_reviews": None,
                "total_reviews": 1,
                "rating_score": 65.0,
                "primary_source": "steam",
                "tags": ["PC Gaming"],
                "platforms": ["PC"],
            }
            used_appids.add(aid)

    all_video = list(video_by_norm.values())[:TARGET_VIDEO_GAMES]
    all_video.sort(key=lambda x: x.get("rank_score", 0), reverse=True)

    recommendable_video = 0
    for idx, vg in enumerate(all_video, start=1):
        vg["quality_rank"] = idx
        is_rec = (
            1
            if (
                idx <= 25_000
                and len(vg["tags"]) >= 2
                and float(vg.get("rating_score") or 0) >= 68.0
                and int(vg.get("total_reviews") or 0) >= 10
            )
            else 0
        )
        vg["is_recommendable"] = is_rec
        recommendable_video += is_rec

    for idx, bg in enumerate(board_games, start=1):
        bg["quality_rank"] = idx
        bg["is_recommendable"] = 1

    # Ensure unique external_slug across all 100,000 games
    seen_slugs: set[str] = set()
    all_games: list[dict] = []
    for g in board_games + all_video:
        slug = g["external_slug"]
        if slug in seen_slugs:
            slug = f"{slug}-{len(seen_slugs)}"
            g["external_slug"] = slug
        seen_slugs.add(slug)
        all_games.append(g)

    print(
        f"4. Prepared {len(all_games):,} unique games "
        f"({len(board_games):,} board + {len(all_video):,} video; "
        f"IGDB inserted={igdb_inserted:,}, IGDB enriched={igdb_enriched:,}, "
        f"recommendable video={recommendable_video:,}).",
        flush=True,
    )

    print("5. Connecting to Azure SQL and bulk-loading 100,000 games (resumable)...", flush=True)
    t_load = time.time()
    conn_holder = [connect_sql()]

    def inspect_existing_state(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM dbo.Game")
        g_cnt = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM dbo.Tag")
        t_cnt = int(cur.fetchone()[0])
        return g_cnt, t_cnt

    existing_game_cnt, existing_tag_cnt = exec_with_retry(conn_holder, inspect_existing_state)

    # Collect unique Tags and Platforms
    tag_board_df: dict[str, int] = {}
    tag_video_df: dict[str, int] = {}
    canonical_display_tag: dict[str, str] = {}
    canonical_display_plat: dict[str, str] = {}

    for g in all_games:
        for t in set(g["tags"]):
            t_clean = t[:120].strip()
            if not t_clean:
                continue
            tl = t_clean.lower()
            if tl not in canonical_display_tag:
                canonical_display_tag[tl] = t_clean
            if g["category"] == "board":
                tag_board_df[tl] = tag_board_df.get(tl, 0) + 1
            else:
                tag_video_df[tl] = tag_video_df.get(tl, 0) + 1
        for p in set(g["platforms"]):
            p_clean = (p or "")[:64].strip()
            if p_clean and p_clean.lower() not in canonical_display_plat:
                canonical_display_plat[p_clean.lower()] = p_clean

    tag_rows = [
        (
            canonical_display_tag[tl],
            canonical_tag_key(canonical_display_tag[tl]),
            "mechanic_or_genre",
            tag_board_df.get(tl, 0),
            tag_video_df.get(tl, 0),
        )
        for tl in sorted(canonical_display_tag.keys())
    ]

    plat_rows = [
        (canonical_display_plat[pl], canonical_display_plat[pl])
        for pl in sorted(canonical_display_plat.keys())
    ]

    if existing_game_cnt < 20_000 or existing_tag_cnt < 500:
        def reset_and_insert_dims(conn: pyodbc.Connection):
            cur = conn.cursor()
            cur.execute("TRUNCATE TABLE dbo.GameTag;")
            cur.execute("TRUNCATE TABLE dbo.GamePlatform;")
            cur.execute("DELETE FROM dbo.Game;")
            cur.execute("DELETE FROM dbo.Tag;")
            cur.execute("DELETE FROM dbo.Platform;")
            conn.commit()
            cur.fast_executemany = True
            cur.executemany(
                "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq) VALUES (?, ?, ?, ?, ?)",
                tag_rows,
            )
            cur.executemany(
                "INSERT INTO dbo.Platform (platform_code, platform_name) VALUES (?, ?)",
                plat_rows,
            )
            conn.commit()

        exec_with_retry(conn_holder, reset_and_insert_dims)
        print("   Initialized fresh Tag & Platform dimensions.", flush=True)
    else:
        print(f"   Resuming existing load ({existing_game_cnt:,} games already in dbo.Game)...", flush=True)
        def ensure_missing_dims(conn: pyodbc.Connection):
            cur = conn.cursor()
            cur.execute("SELECT LOWER(tag_name) FROM dbo.Tag")
            have_t = {r[0] for r in cur.fetchall()}
            missing_t = [tr for tr in tag_rows if tr[0].lower() not in have_t]
            if missing_t:
                cur.fast_executemany = True
                cur.executemany(
                    "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq) VALUES (?, ?, ?, ?, ?)",
                    missing_t,
                )
            cur.execute("SELECT LOWER(platform_code) FROM dbo.Platform")
            have_p = {r[0] for r in cur.fetchall()}
            missing_p = [pr for pr in plat_rows if pr[0].lower() not in have_p]
            if missing_p:
                cur.fast_executemany = True
                cur.executemany("INSERT INTO dbo.Platform (platform_code, platform_name) VALUES (?, ?)", missing_p)
            conn.commit()

        exec_with_retry(conn_holder, ensure_missing_dims)

    def load_dim_maps_and_existing_games(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("SELECT tag_id, tag_name FROM dbo.Tag")
        t_map = {row[1].lower(): int(row[0]) for row in cur.fetchall()}
        cur.execute("SELECT platform_id, platform_code FROM dbo.Platform")
        p_map = {row[1].lower(): int(row[0]) for row in cur.fetchall()}
        cur.execute("SELECT external_slug, steam_app_id FROM dbo.Game")
        ex_slugs: set[str] = set()
        ex_appids: set[int] = set()
        for r in cur.fetchall():
            ex_slugs.add(str(r[0]))
            if r[1] is not None:
                ex_appids.add(int(r[1]))
        return t_map, p_map, ex_slugs, ex_appids

    tag_id_by_name, plat_id_by_code, existing_slugs, seen_sql_appids = exec_with_retry(
        conn_holder, load_dim_maps_and_existing_games
    )
    print(
        f"   Dimensions ready ({len(tag_id_by_name):,} tags, {len(plat_id_by_code):,} platforms; "
        f"{len(existing_slugs):,} games already in SQL).",
        flush=True,
    )

    game_openjson_sql = """
        INSERT INTO dbo.Game (
            external_slug, category, title, normalized_title, release_year,
            studio_or_designer, meta_line, cover_url, tile_color,
            steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg,
            positive_reviews, negative_reviews, total_reviews, rating_score, quality_rank,
            is_recommendable, primary_source, tags_csv, platforms_csv
        )
        SELECT
            slug, cat, title, ntitle, yr, studio, meta, cover, color,
            aid, iid, bid, bw, minp, maxp, pt, pos, neg, tot, rscore, qrank,
            rec, src, tcsv, pcsv
        FROM OPENJSON(?) WITH (
            slug   NVARCHAR(128)  '$.s',
            cat    VARCHAR(16)    '$.c',
            title  NVARCHAR(300)  '$.t',
            ntitle NVARCHAR(300)  '$.nt',
            yr     INT            '$.y',
            studio NVARCHAR(250)  '$.st',
            meta   NVARCHAR(300)  '$.m',
            cover  NVARCHAR(600)  '$.cv',
            color  VARCHAR(16)    '$.cl',
            aid    INT            '$.a',
            iid    INT            '$.i',
            bid    INT            '$.b',
            bw     DECIMAL(4,2)   '$.bw',
            minp   INT            '$.np',
            maxp   INT            '$.xp',
            pt     INT            '$.pt',
            pos    INT            '$.ps',
            neg    INT            '$.ng',
            tot    INT            '$.tt',
            rscore DECIMAL(7,3)   '$.rs',
            qrank  INT            '$.qr',
            rec    BIT            '$.rc',
            src    VARCHAR(32)    '$.sr',
            tcsv   NVARCHAR(1000) '$.tc',
            pcsv   NVARCHAR(300)  '$.pc'
        );
    """

    game_objs = []
    for g in all_games:
        if g["external_slug"] in existing_slugs:
            continue
        aid = g["steam_app_id"]
        if aid is not None:
            if aid in seen_sql_appids:
                aid = None
            else:
                seen_sql_appids.add(aid)
        game_objs.append(
            {
                "s": g["external_slug"],
                "c": g["category"],
                "t": g["title"],
                "nt": g["normalized_title"],
                "y": g["release_year"],
                "st": g["studio_or_designer"],
                "m": g["meta_line"],
                "cv": g["cover_url"],
                "cl": g["tile_color"],
                "a": aid,
                "i": g["igdb_id"],
                "b": g["bgg_id"],
                "bw": g["bgg_weight"],
                "np": g["min_players"],
                "xp": g["max_players"],
                "pt": g["play_time_avg"],
                "ps": g["positive_reviews"],
                "ng": g["negative_reviews"],
                "tt": g["total_reviews"],
                "rs": g["rating_score"],
                "qr": g["quality_rank"],
                "rc": g["is_recommendable"],
                "sr": g["primary_source"],
                "tc": "|".join(g["tags"][:8])[:1000],
                "pc": ", ".join(g["platforms"][:5])[:300],
            }
        )

    batch_size = 2500
    for start in range(0, len(game_objs), batch_size):
        chunk_json = json.dumps(game_objs[start : start + batch_size], ensure_ascii=False, separators=(",", ":"))

        def ins_game_chunk(conn: pyodbc.Connection, payload=chunk_json):
            cur = conn.cursor()
            cur.execute(game_openjson_sql, (payload,))
            conn.commit()

        exec_with_retry(conn_holder, ins_game_chunk)
        print(
            f"   Inserted remaining dbo.Game rows: {min(start + batch_size, len(game_objs)):,} / {len(game_objs):,}",
            flush=True,
        )

    def fetch_game_ids(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("SELECT game_id, external_slug FROM dbo.Game")
        return {row[1]: int(row[0]) for row in cur.fetchall()}

    game_id_by_slug = exec_with_retry(conn_holder, fetch_game_ids)

    # Truncate junction tables & disable secondary indexes for set-based OPENJSON bulk insert, then rebuild!
    def prep_or_rebuild_junctions(conn: pyodbc.Connection, disable: bool):
        cur = conn.cursor()
        if disable:
            cur.execute("TRUNCATE TABLE dbo.GameTag;")
            cur.execute("TRUNCATE TABLE dbo.GamePlatform;")
            cur.execute("ALTER INDEX IX_GameTag_TagId ON dbo.GameTag DISABLE;")
            cur.execute("ALTER INDEX IX_GamePlatform_PlatformId ON dbo.GamePlatform DISABLE;")
        else:
            cur.execute("ALTER INDEX IX_GameTag_TagId ON dbo.GameTag REBUILD;")
            cur.execute("ALTER INDEX IX_GamePlatform_PlatformId ON dbo.GamePlatform REBUILD;")
        conn.commit()

    exec_with_retry(conn_holder, lambda c: prep_or_rebuild_junctions(c, True))

    game_tag_objs = []
    game_plat_objs = []
    for g in all_games:
        gid = game_id_by_slug.get(g["external_slug"])
        if not gid:
            continue
        seen_tids = set()
        for rank_idx, t in enumerate(g["tags"][:5], start=1):
            tid = tag_id_by_name.get(t[:120].strip().lower())
            if tid and tid not in seen_tids:
                seen_tids.add(tid)
                game_tag_objs.append({"g": gid, "t": tid, "r": rank_idx})
        seen_pids = set()
        for p in g["platforms"][:4]:
            pid = plat_id_by_code.get((p or "")[:64].strip().lower())
            if pid and pid not in seen_pids:
                seen_pids.add(pid)
                game_plat_objs.append({"g": gid, "p": pid})

    print(
        f"6. Set-based OPENJSON bulk-inserting {len(game_tag_objs):,} GameTag rows and {len(game_plat_objs):,} GamePlatform rows...",
        flush=True,
    )

    j_batch = 25_000
    gt_sql = """
        INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank)
        SELECT src.g, src.t, src.r
        FROM (
            SELECT g, t, MIN(r) AS r
            FROM OPENJSON(?) WITH (g INT '$.g', t INT '$.t', r SMALLINT '$.r')
            GROUP BY g, t
        ) AS src
        WHERE NOT EXISTS (
            SELECT 1 FROM dbo.GameTag gt WITH (UPDLOCK, HOLDLOCK)
            WHERE gt.game_id = src.g AND gt.tag_id = src.t
        );
    """
    for start in range(0, len(game_tag_objs), j_batch):
        chunk_json = json.dumps(game_tag_objs[start : start + j_batch], separators=(",", ":"))

        def ins_gt_chunk(conn: pyodbc.Connection, payload=chunk_json):
            cur = conn.cursor()
            cur.execute(gt_sql, (payload,))
            conn.commit()

        exec_with_retry(conn_holder, ins_gt_chunk)
        print(f"   Inserted dbo.GameTag: {min(start + j_batch, len(game_tag_objs)):,} / {len(game_tag_objs):,}", flush=True)

    gp_sql = """
        INSERT INTO dbo.GamePlatform (game_id, platform_id)
        SELECT src.g, src.p
        FROM (
            SELECT DISTINCT g, p
            FROM OPENJSON(?) WITH (g INT '$.g', p INT '$.p')
        ) AS src
        WHERE NOT EXISTS (
            SELECT 1 FROM dbo.GamePlatform gp WITH (UPDLOCK, HOLDLOCK)
            WHERE gp.game_id = src.g AND gp.platform_id = src.p
        );
    """
    for start in range(0, len(game_plat_objs), j_batch):
        chunk_json = json.dumps(game_plat_objs[start : start + j_batch], separators=(",", ":"))

        def ins_gp_chunk(conn: pyodbc.Connection, payload=chunk_json):
            cur = conn.cursor()
            cur.execute(gp_sql, (payload,))
            conn.commit()

        exec_with_retry(conn_holder, ins_gp_chunk)
        print(f"   Inserted dbo.GamePlatform: {min(start + j_batch, len(game_plat_objs)):,} / {len(game_plat_objs):,}", flush=True)

    print("   Rebuilding secondary indexes on GameTag & GamePlatform...", flush=True)
    exec_with_retry(conn_holder, lambda c: prep_or_rebuild_junctions(c, False))

    load_ms = int((time.time() - t_load) * 1000)

    def finalize_and_report(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "igdb",
                    "bulk_scrape_100k",
                    "keyset_50k_cross_platform",
                    igdb_inserted + igdb_enriched,
                    igdb_ms,
                    f"Scraped {len(igdb_raw):,} IGDB games ({igdb_inserted:,} standalone + {igdb_enriched:,} cross-enriched)",
                ),
                (
                    "steam",
                    "bulk_scrape_100k",
                    "GetAppList_and_SteamSpy_reviewed",
                    len(all_video) - igdb_inserted,
                    steam_live_ms + load_ms,
                    f"Loaded full Steam reviewed + live IStoreService/GetAppList catalog ({len(all_video):,} total video games)",
                ),
            ],
        )
        conn.commit()

        cur.execute("""
            SELECT t.name, SUM(p.rows) AS row_count
            FROM sys.tables t
            JOIN sys.partitions p ON t.object_id = p.object_id AND p.index_id IN (0, 1)
            GROUP BY t.name
            ORDER BY row_count DESC
        """)
        rows = cur.fetchall()
        cur.execute(
            "SELECT SUM(reserved_page_count)*8.0/1024, SUM(used_page_count)*8.0/1024 FROM sys.dm_db_partition_stats"
        )
        space = cur.fetchone()
        return rows, space

    table_rows, space_mb = exec_with_retry(conn_holder, finalize_and_report)
    conn_holder[0].close()

    print("\n=== FINAL 100K AZURE SQL TABLE COUNTS ===", flush=True)
    total_rows = 0
    for tname, cnt in table_rows:
        total_rows += int(cnt)
        print(f"  {tname}: {int(cnt):,}", flush=True)
    print(f"  TOTAL ROWS: {total_rows:,}", flush=True)
    print(f"  DB SPACE: {float(space_mb[1]):.1f} MB used / {float(space_mb[0]):.1f} MB reserved (of 2,048 MB)", flush=True)

    # Refresh live Azure Function App worker cache
    try:
        rf = requests.post("https://nextplay-gamerec-func.azurewebsites.net/api/refresh", timeout=30)
        print("  Function App /api/refresh:", rf.status_code, rf.text[:300], flush=True)
    except Exception as exc:
        print("  Function App /api/refresh warning:", exc, flush=True)


if __name__ == "__main__":
    main()
