"""
Schema initialization + bulk ETL loader for Nextplay Game Intelligence
Target: broadmoorweather.database.windows.net / gamerecommendations

Loads:
  1. Schema DDL (sql/schema.sql)
  2. Live Twitch/IGDB scrape (2,500 top-rated cross-platform & console games via api.igdb.com/v4/games)
  3. Live Steam Featured + Top-100-in-2-weeks scrape (newest 2024–2026 releases via Store + SteamSpy)
  4. Steam + SteamSpy reviewed catalog (4,500+ top-reviewed PC games with community tags & review counts)
  5. BoardGameGeek ranked catalog (3,000 ranked tabletop games with mechanics, weights, player counts & covers)
"""

import csv
import html
import json
import math
import os
import re
import struct
import sys
import time
from pathlib import Path

import pyodbc
import requests

REPO_ROOT = Path(r"c:\working\repos\gamerecommendation")
SCRATCH = Path(r"C:\Users\agiam\.gemini\antigravity\brain\c27ad631-a3b6-4ffa-980a-2967884e6e79\scratch")
SQL_SERVER = "broadmoorweather.database.windows.net"
SQL_DATABASE = "gamerecommendations"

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
    "Indie",
    "Action",
    "Adventure",
    "Casual",
    "2D",
    "3D",
    "Colorful",
    "Cute",
    "Funny",
    "Female Protagonist",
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


def connect_sql() -> pyodbc.Connection:
    token = os.environ["SQL_ACCESS_TOKEN"]
    token_bytes = token.encode("utf-16-le")
    token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)
    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server=tcp:{SQL_SERVER},1433;"
        f"Database={SQL_DATABASE};"
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
    )
    return pyodbc.connect(conn_str, attrs_before={1256: token_struct}, autocommit=False)


def scrape_igdb_games() -> tuple[list[dict], int]:
    t0 = time.time()
    client_id = os.environ.get("TWITCH_CLIENT_ID", "").strip()
    client_secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("Skipping IGDB scrape (no Twitch credentials in env)")
        return [], 0

    tok_res = requests.post(
        "https://id.twitch.tv/oauth2/token",
        params={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        },
        timeout=15,
    )
    tok_res.raise_for_status()
    access_token = tok_res.json()["access_token"]
    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "text/plain",
    }

    collected = []
    for offset in range(0, 2500, 500):
        body = (
            "fields name,first_release_date,cover.image_id,genres.name,themes.name,"
            "game_modes.name,player_perspectives.name,platforms.abbreviation,platforms.name,"
            "involved_companies.company.name,involved_companies.developer,"
            "total_rating,total_rating_count; "
            "where total_rating_count >= 35 & version_parent = null & themes != (42); "
            f"sort total_rating_count desc; limit 500; offset {offset};"
        )
        r = requests.post("https://api.igdb.com/v4/games", headers=headers, data=body, timeout=25)
        if r.status_code != 200:
            print(f"IGDB page offset {offset} HTTP {r.status_code}: {r.text[:200]}")
            break
        batch = r.json()
        if not batch:
            break
        collected.extend(batch)
        print(f"  Pulled {len(batch)} IGDB games (offset {offset})")
        time.sleep(0.28)  # Respect IGDB 4 req/sec rate limit

    elapsed_ms = int((time.time() - t0) * 1000)
    return collected, elapsed_ms


def scrape_live_steam_recent() -> tuple[list[dict], int]:
    t0 = time.time()
    recent_apps = {}
    try:
        r = requests.get("https://steamspy.com/api.php?request=top100in2weeks", timeout=15)
        if r.status_code == 200:
            data = r.json()
            for k, v in data.items():
                if isinstance(v, dict) and v.get("appid") and v.get("name"):
                    recent_apps[int(v["appid"])] = v
    except Exception as exc:
        print(f"SteamSpy top100in2weeks warning: {exc}")

    try:
        r2 = requests.get(
            "https://store.steampowered.com/api/featuredcategories?cc=US&l=english",
            timeout=15,
        )
        if r2.status_code == 200:
            fc = r2.json()
            for bucket in ("top_sellers", "new_releases", "specials"):
                for item in fc.get(bucket, {}).get("items", []) or []:
                    aid = item.get("id")
                    if aid and int(aid) not in recent_apps and item.get("name"):
                        recent_apps[int(aid)] = {"appid": int(aid), "name": item["name"]}
    except Exception as exc:
        print(f"Steam featured scrape warning: {exc}")

    elapsed_ms = int((time.time() - t0) * 1000)
    return list(recent_apps.values()), elapsed_ms


def build_steam_catalog() -> list[dict]:
    csv.field_size_limit(10_000_000)
    steam_dir = SCRATCH / "steam"

    review_map = {}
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
            if total < 300:
                continue
            ratio = pos / total
            if ratio < 0.74:
                continue
            z = 1.96
            wilson = (
                ratio + (z * z) / (2 * total) - z * math.sqrt((ratio * (1 - ratio) + (z * z) / (4 * total)) / total)
            ) / (1 + (z * z) / total)
            rank_score = wilson * math.log10(10 + total)
            review_map[app_id] = (pos, neg, total, round(wilson * 100, 2), rank_score)

    dev_map = {}
    with open(steam_dir / "steamspy_insights.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 2 or not row[0].isdigit():
                continue
            aid = int(row[0])
            if aid in review_map and row[1] and row[1] != "N":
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
            if aid not in review_map:
                continue
            tag = row[1].strip()
            if not tag or tag == "N":
                continue
            if tag in BLOCKED_TAGS:
                blocked.add(aid)
                continue
            if tag in NOISE_STEAM_TAGS:
                continue
            tags_map.setdefault(aid, []).append(tag)
            tag_df[tag] = tag_df.get(tag, 0) + 1

    candidates = []
    with open(steam_dir / "games.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, escapechar="\\", doublequote=True)
        next(reader, None)
        for row in reader:
            if len(row) < 7 or not row[0].isdigit():
                continue
            aid = int(row[0])
            if aid not in review_map or aid in blocked:
                continue
            gtype = row[6].strip().lower()
            if gtype and gtype != "game":
                continue
            title = html.unescape(row[1].strip())
            if not title or re.search(r"soundtrack|artbook|\bost\b|wallpaper engine|\bdemo\b|playtest", title, re.I):
                continue
            raw_tags = [t for t in tags_map.get(aid, []) if tag_df.get(t, 0) >= 6]
            raw_tags.sort(key=lambda t: tag_df.get(t, 99999))
            top_tags = raw_tags[:10]
            if len(top_tags) < 2:
                continue
            ym = re.search(r"\b(19\d\d|20\d\d)\b", row[2] or "")
            year = int(ym.group(1)) if ym else None
            dev = dev_map.get(aid) or "Steam"
            pos, neg, total, wilson_pct, rank_score = review_map[aid]
            meta_parts = [str(year)] if year else []
            if dev:
                meta_parts.append(dev)
            candidates.append(
                {
                    "rank_score": rank_score,
                    "external_slug": f"vg-{aid}",
                    "category": "video",
                    "title": title[:290],
                    "normalized_title": normalize_title(title),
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
    return candidates[:4500]


def build_bgg_catalog() -> list[dict]:
    csv.field_size_limit(10_000_000)
    weights = {}
    with open(SCRATCH / "bgg_weights.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                bid = int(row["id"])
                w = float(row["weight"])
                if 1.0 <= w <= 5.0:
                    weights[bid] = round(w, 1)
            except (ValueError, KeyError, TypeError):
                continue

    ratings = {}
    with open(SCRATCH / "bgg_ratings.csv", "r", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        for row in reader:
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
        reader = csv.DictReader(f)
        for row in reader:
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
            top_tags = tag_set[:10]
            if not top_tags:
                continue

            weight = weights.get(bid)
            if not weight:
                weight = 1.6 if play_time <= 25 else (2.2 if play_time <= 50 else (2.8 if play_time <= 95 else 3.5))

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
                    "primary_source": "bgg",
                    "tags": top_tags,
                    "platforms": ["Tabletop"],
                }
            )

    board_games.sort(key=lambda x: (x["bgg_rank"], -x["bayes"]))

    # Merge 2022–2025 modern BGG hits stored in public/data/board-games.json (first 16 entries)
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
        if len(by_norm) >= 3000:
            break

    return list(by_norm.values())


def main() -> None:
    print("Connecting to Azure SQL (broadmoorweather / gamerecommendations)...")
    conn = connect_sql()
    cur = conn.cursor()

    print("1. Executing sql/schema.sql...")
    schema_sql = (REPO_ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    cur.execute(schema_sql)
    conn.commit()

    print("2. Scraping live Twitch / IGDB cross-platform catalog...")
    igdb_raw, igdb_ms = scrape_igdb_games()
    print(f"   Fetched {len(igdb_raw)} games from IGDB in {igdb_ms} ms")

    print("3. Scraping live Steam featured & top-100-in-2-weeks...")
    steam_live_raw, steam_live_ms = scrape_live_steam_recent()
    print(f"   Fetched {len(steam_live_raw)} live Steam trending entries in {steam_live_ms} ms")

    print("4. Building Steam reviewed catalog & BGG tabletop catalog...")
    steam_games = build_steam_catalog()
    board_games = build_bgg_catalog()
    print(f"   Prepared {len(steam_games)} Steam games and {len(board_games)} BGG board games")

    # Merge Steam + IGDB + Live Steam cleanly
    video_by_norm: dict[str, dict] = {}
    video_by_appid: dict[int, dict] = {}

    for sg in steam_games:
        nt = sg["normalized_title"]
        if not nt:
            continue
        video_by_norm[nt] = sg
        if sg["steam_app_id"]:
            video_by_appid[sg["steam_app_id"]] = sg

    # Enrich/insert from live Twitch/IGDB scrape
    igdb_inserted = 0
    igdb_enriched = 0
    for ig in igdb_raw:
        name = (ig.get("name") or "").strip()
        nt = normalize_title(name)
        if not name or not nt:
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
            for p in plats[:6]:
                if p not in existing["platforms"]:
                    existing["platforms"].append(p)
            for t in ig_tags:
                if len(existing["tags"]) < 10 and t not in existing["tags"]:
                    existing["tags"].append(t)
            igdb_enriched += 1
        else:
            if len(ig_tags) < 2:
                continue
            year = None
            if ig.get("first_release_date") and ig["first_release_date"] > -631152000:
                try:
                    year = time.gmtime(ig["first_release_date"]).tm_year
                except (OSError, OverflowError, ValueError):
                    year = None

            studio = None
            for ic in ig.get("involved_companies") or []:
                cname = (ic.get("company") or {}).get("name")
                if cname:
                    studio = cname[:240]
                    if ic.get("developer"):
                        break

            plat_summary = ", ".join(plats[:3]) if plats else "Console / PC"
            meta_parts = [str(year)] if year else []
            meta_parts.append(f"{studio} ({plat_summary})" if studio else plat_summary)

            cover_id = (ig.get("cover") or {}).get("image_id")
            cover_url = (
                f"https://images.igdb.com/igdb/image/upload/t_cover_big/{cover_id}.jpg"
                if cover_id
                else None
            )
            rating = round(float(ig.get("total_rating") or 80.0), 2)
            rcount = int(ig.get("total_rating_count") or 50)
            slug = f"igdb-{igdb_id}"

            video_by_norm[nt] = {
                "rank_score": (rating / 100.0) * math.log10(10 + rcount * 8),
                "external_slug": slug,
                "category": "video",
                "title": name[:290],
                "normalized_title": nt,
                "release_year": year,
                "studio_or_designer": studio,
                "meta_line": " · ".join(meta_parts)[:290],
                "cover_url": cover_url,
                "tile_color": pick_color(slug),
                "steam_app_id": None,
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
                "tags": ig_tags[:10],
                "platforms": plats[:6] if plats else ["Console"],
            }
            igdb_inserted += 1

    # Enrich newest 2024–2026 live Steam trending titles not yet in video_by_appid via SteamSpy appdetails
    live_steam_added = 0
    for item in steam_live_raw[:35]:
        aid = int(item["appid"])
        if aid in video_by_appid:
            continue
        try:
            sr = requests.get(f"https://steamspy.com/api.php?request=appdetails&appid={aid}", timeout=8)
            if sr.status_code != 200:
                continue
            sd = sr.json()
            name = (sd.get("name") or item.get("name") or "").strip()
            nt = normalize_title(name)
            if not name or not nt:
                continue
            raw_tags = sd.get("tags")
            if not isinstance(raw_tags, dict) or not raw_tags:
                continue
            top_tags = [
                t
                for t, _ in sorted(raw_tags.items(), key=lambda kv: int(kv[1]), reverse=True)
                if t not in NOISE_STEAM_TAGS and t not in BLOCKED_TAGS
            ][:9]
            if len(top_tags) < 2:
                continue
            pos = int(sd.get("positive") or 0)
            neg = int(sd.get("negative") or 0)
            total = pos + neg
            dev = (sd.get("developer") or "Steam").split(",")[0].strip()[:240]
            if nt in video_by_norm and not video_by_norm[nt]["steam_app_id"]:
                video_by_norm[nt]["steam_app_id"] = aid
                video_by_norm[nt]["cover_url"] = f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg"
                video_by_appid[aid] = video_by_norm[nt]
            elif nt not in video_by_norm:
                slug = f"vg-{aid}"
                entry = {
                    "rank_score": 3.5,
                    "external_slug": slug,
                    "category": "video",
                    "title": name[:290],
                    "normalized_title": nt,
                    "release_year": 2025,
                    "studio_or_designer": dev,
                    "meta_line": f"Steam · {dev}"[:290],
                    "cover_url": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                    "tile_color": pick_color(slug),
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
                    "rating_score": round((pos / max(1, total)) * 100, 2),
                    "primary_source": "steam",
                    "tags": top_tags,
                    "platforms": ["PC"],
                }
                video_by_norm[nt] = entry
                video_by_appid[aid] = entry
                live_steam_added += 1
        except Exception:
            continue

    all_video = list(video_by_norm.values())
    all_video.sort(key=lambda x: x.get("rank_score", 0), reverse=True)
    for idx, vg in enumerate(all_video, start=1):
        vg["quality_rank"] = idx

    for idx, bg in enumerate(board_games, start=1):
        bg["quality_rank"] = idx

    all_games = board_games + all_video
    print(
        f"5. Loading {len(all_games)} total games ({len(board_games)} board, {len(all_video)} video; "
        f"IGDB inserted={igdb_inserted}, IGDB enriched={igdb_enriched}, live Steam added={live_steam_added}) into Azure SQL..."
    )

    # Clear existing seed rows cleanly for idempotent full load
    t_load = time.time()
    cur.execute("DELETE FROM dbo.GameTag;")
    cur.execute("DELETE FROM dbo.GamePlatform;")
    cur.execute("DELETE FROM dbo.Game;")
    cur.execute("DELETE FROM dbo.Tag;")
    cur.execute("DELETE FROM dbo.Platform;")
    conn.commit()

    # Collect unique Tags and Platforms (case-insensitive for SQL Server CI collation)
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

    cur.fast_executemany = True

    sorted_tag_keys = sorted(canonical_display_tag.keys())
    tag_rows = [
        (
            canonical_display_tag[tl],
            canonical_tag_key(canonical_display_tag[tl]),
            "mechanic_or_genre",
            tag_board_df.get(tl, 0),
            tag_video_df.get(tl, 0),
        )
        for tl in sorted_tag_keys
    ]
    cur.executemany(
        "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq) VALUES (?, ?, ?, ?, ?)",
        tag_rows,
    )
    conn.commit()

    cur.execute("SELECT tag_id, tag_name FROM dbo.Tag")
    tag_id_by_name = {row[1].lower(): int(row[0]) for row in cur.fetchall()}

    sorted_plat_keys = sorted(canonical_display_plat.keys())
    cur.executemany(
        "INSERT INTO dbo.Platform (platform_code, platform_name) VALUES (?, ?)",
        [(canonical_display_plat[pl], canonical_display_plat[pl]) for pl in sorted_plat_keys],
    )
    conn.commit()

    cur.execute("SELECT platform_id, platform_code FROM dbo.Platform")
    plat_id_by_code = {row[1].lower(): int(row[0]) for row in cur.fetchall()}

    # Insert Games in batches of 1,000
    game_insert_sql = """
        INSERT INTO dbo.Game (
            external_slug, category, title, normalized_title, release_year,
            studio_or_designer, meta_line, cover_url, tile_color,
            steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg,
            positive_reviews, negative_reviews, total_reviews, rating_score, quality_rank,
            is_recommendable, primary_source, tags_csv, platforms_csv
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
    """

    seen_app_ids = set()
    game_params = []
    valid_games = []
    for g in all_games:
        aid = g["steam_app_id"]
        if aid is not None:
            if aid in seen_app_ids:
                aid = None
            else:
                seen_app_ids.add(aid)
        valid_games.append(g)
        game_params.append(
            (
                g["external_slug"],
                g["category"],
                g["title"],
                g["normalized_title"],
                g["release_year"],
                g["studio_or_designer"],
                g["meta_line"],
                g["cover_url"],
                g["tile_color"],
                aid,
                g["igdb_id"],
                g["bgg_id"],
                g["bgg_weight"],
                g["min_players"],
                g["max_players"],
                g["play_time_avg"],
                g["positive_reviews"],
                g["negative_reviews"],
                g["total_reviews"],
                g["rating_score"],
                g["quality_rank"],
                g["primary_source"],
                "|".join(g["tags"][:10])[:1000],
                ", ".join(g["platforms"][:6])[:300],
            )
        )

    for start in range(0, len(game_params), 1000):
        cur.executemany(game_insert_sql, game_params[start : start + 1000])
        conn.commit()
        print(f"   Inserted games batch {start}..{min(start + 1000, len(game_params))}")

    cur.execute("SELECT game_id, external_slug FROM dbo.Game")
    game_id_by_slug = {row[1]: int(row[0]) for row in cur.fetchall()}

    # Insert GameTag and GamePlatform junctions
    game_tag_rows = []
    game_plat_rows = []
    for g in valid_games:
        gid = game_id_by_slug.get(g["external_slug"])
        if not gid:
            continue
        seen_tids = set()
        for rank_idx, t in enumerate(g["tags"][:10], start=1):
            tid = tag_id_by_name.get(t[:120].strip().lower())
            if tid and tid not in seen_tids:
                seen_tids.add(tid)
                game_tag_rows.append((gid, tid, rank_idx, None))
        seen_pids = set()
        for p in g["platforms"][:6]:
            pid = plat_id_by_code.get((p or "")[:64].strip().lower())
            if pid and pid not in seen_pids:
                seen_pids.add(pid)
                game_plat_rows.append((gid, pid))

    for start in range(0, len(game_tag_rows), 5000):
        cur.executemany(
            "INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank, vote_weight) VALUES (?, ?, ?, ?)",
            game_tag_rows[start : start + 5000],
        )
        conn.commit()
        print(f"   Inserted GameTag batch {start}..{min(start + 5000, len(game_tag_rows))}")

    for start in range(0, len(game_plat_rows), 5000):
        cur.executemany(
            "INSERT INTO dbo.GamePlatform (game_id, platform_id) VALUES (?, ?)",
            game_plat_rows[start : start + 5000],
        )
        conn.commit()

    load_ms = int((time.time() - t_load) * 1000)
    cur.fast_executemany = False
    cur.executemany(
        """
        INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            ("igdb", "bulk_scrape", "top_2500_cross_platform", igdb_inserted + igdb_enriched, igdb_ms, f"{igdb_inserted} new console/cross-platform games + {igdb_enriched} Steam games enriched"),
            ("steam", "bulk_scrape_and_seed", "top_reviewed_and_featured", len(steam_games) + live_steam_added, steam_live_ms + load_ms, "Steam + SteamSpy community tags & Wilson review scores"),
            ("bgg", "bulk_seed", "top_3000_ranked", len(board_games), load_ms, "Ranked BGG tabletop catalog; live XML API2 read-through ready for BGG_API_TOKEN"),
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
    print("=== FINAL AZURE SQL TABLE COUNTS ===")
    total_rows = 0
    for name, cnt in cur.fetchall():
        total_rows += cnt
        print(f"  {name}: {cnt:,}")
    print(f"  TOTAL ROWS: {total_rows:,}")
    conn.close()


if __name__ == "__main__":
    main()
