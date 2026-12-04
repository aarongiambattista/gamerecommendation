"""
Scrapes top & topic-rich Podcasts from Apple Podcasts / iTunes API + Apple Top Charts RSS,
expands Azure SQL category constraints to ('board', 'video', 'podcast'), bulk-loads podcasts
into broadmoorweather.database.windows.net / gamerecommendations, and writes fallback JSON/TS seeds.
"""

import html
import json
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
PODCAST_CHECKPOINT = SCRATCH / "podcasts_scraped.json"

SQL_SERVER = "broadmoorweather.database.windows.net"
SQL_DATABASE = "gamerecommendations"

PALETTE = [
    "#134E4A",
    "#1E3A5F",
    "#14532D",
    "#312E81",
    "#581C87",
    "#78350F",
    "#7C2D12",
    "#374151",
]

TOPIC_QUERIES: list[tuple[str, list[str]]] = [
    # Iconic anchor searches so classic shows always appear near the top
    ("Hardcore History Dan Carlin", ["History", "Longform History", "Military History", "Storytelling"]),
    ("99% Invisible Roman Mars", ["Design & Architecture", "Storytelling", "Documentary", "History"]),
    ("Acquired podcast", ["Business", "Startups & Venture", "Tech History", "Technology"]),
    ("Darknet Diaries", ["Cybersecurity", "Technology", "True Crime", "Storytelling"]),
    ("Serial podcast", ["Investigative Journalism", "True Crime", "Serialized Documentary"]),
    ("Criminal Phoebe Judge", ["True Crime", "Storytelling", "Documentary"]),
    ("The Rest Is History", ["History", "World History", "Conversational"]),
    ("Revolutions Mike Duncan", ["History", "Political History", "Serialized History"]),
    ("Fall of Civilizations", ["Ancient History", "History", "Longform History"]),
    ("Heavyweight Jonathan Goldstein", ["Storytelling", "Human Interest", "Documentary"]),
    ("Ologies Alie Ward", ["Science", "Nature", "Expert Interviews", "Comedy"]),
    ("Blank Check Griffin David", ["Movies & Film", "Filmographies", "Comedy"]),
    ("The Rewatchables", ["Movies & Film", "Pop Culture", "Conversational"]),
    ("Critical Role", ["Actual Play & RPG", "Tabletop", "Fantasy Fiction"]),
    ("Shut Up Sit Down board game", ["Board Games", "Tabletop", "Comedy"]),
    # Broad & deep subgenre sweeps (up to 200 shows per query)
    ("investigative journalism podcast", ["Investigative Journalism", "Documentary"]),
    ("true crime mystery", ["True Crime", "Mystery"]),
    ("cold case unsolved", ["True Crime", "Cold Cases", "Mystery"]),
    ("scam con artist fraud", ["Scams & Fraud", "True Crime", "Investigative Journalism"]),
    ("cybersecurity hacking infosec", ["Cybersecurity", "Technology"]),
    ("world history podcast", ["History", "World History"]),
    ("ancient history rome greece", ["Ancient History", "History"]),
    ("medieval history", ["Medieval History", "History"]),
    ("american history podcast", ["American History", "History"]),
    ("military history war", ["Military History", "History"]),
    ("biography historical figures", ["Biography", "History"]),
    ("mythology folklore legends", ["Mythology & Folklore", "Storytelling"]),
    ("narrative storytelling documentary", ["Storytelling", "Documentary"]),
    ("this american life radiolab", ["Storytelling", "Public Radio", "Documentary"]),
    ("science discovery research", ["Science"]),
    ("astronomy space astrophysics", ["Physics & Space", "Science"]),
    ("biology nature wildlife ecology", ["Biology & Nature", "Science"]),
    ("neuroscience brain psychology", ["Neuroscience", "Psychology", "Science"]),
    ("psychology human behavior", ["Psychology", "Social Science"]),
    ("philosophy ethics ideas", ["Philosophy", "Ideas & Society"]),
    ("economics freakonomics planet money", ["Economics", "Business", "Social Science"]),
    ("business strategy entrepreneurship", ["Business", "Entrepreneurship"]),
    ("startup venture capital tech", ["Startups & Venture", "Technology", "Business"]),
    ("personal finance investing money", ["Personal Finance", "Investing"]),
    ("artificial intelligence machine learning", ["Artificial Intelligence", "Technology"]),
    ("software engineering developer programming", ["Software Engineering", "Technology"]),
    ("tech news gadgets apple google", ["Tech News", "Technology"]),
    ("design architecture urbanism", ["Design & Architecture", "Arts"]),
    ("comedy interview podcast", ["Comedy", "Celebrity Interviews"]),
    ("improv comedy podcast", ["Improv Comedy", "Comedy"]),
    ("stand up comedians", ["Stand-Up & Comedians", "Comedy"]),
    ("trivia quiz panel show", ["Trivia & Panel Show", "Comedy"]),
    ("movies film cinema review", ["Movies & Film", "TV & Film"]),
    ("horror movies film", ["Horror", "Movies & Film"]),
    ("television tv prestige recap", ["TV & Recap", "TV & Film"]),
    ("pop culture entertainment", ["Pop Culture", "Society & Culture"]),
    ("music history songwriters album", ["Music History", "Music"]),
    ("books literature authors reading", ["Books & Literature", "Arts"]),
    ("video games gaming podcast", ["Video Games", "Gaming"]),
    ("indie games retro gaming", ["Retro & Indie Games", "Video Games"]),
    ("board games tabletop gaming", ["Board Games", "Tabletop"]),
    ("dungeons dragons actual play rpg", ["Actual Play & RPG", "Tabletop"]),
    ("audio drama fiction full cast", ["Audio Drama", "Fiction"]),
    ("science fiction sci-fi audio drama", ["Science Fiction", "Audio Drama", "Fiction"]),
    ("horror supernatural fiction podcast", ["Horror & Supernatural", "Audio Drama", "Fiction"]),
    ("daily news headlines", ["Daily News", "News"]),
    ("politics elections policy", ["Politics", "Government"]),
    ("geopolitics foreign affairs", ["Geopolitics", "World News"]),
    ("supreme court law legal", ["Law & Legal", "Politics"]),
    ("nfl football analytics", ["NFL & Football", "Sports"]),
    ("nba basketball podcast", ["NBA & Basketball", "Sports"]),
    ("baseball mlb podcast", ["Baseball", "Sports"]),
    ("soccer premier league champions", ["Soccer", "Sports"]),
    ("formula 1 f1 motorsport", ["Motorsport & F1", "Sports"]),
    ("health longevity nutrition fitness", ["Health & Longevity", "Health & Fitness"]),
    ("mental health therapy mindfulness", ["Mental Health", "Psychology"]),
    ("food cooking chefs restaurants", ["Food & Cooking", "Culture"]),
    ("travel outdoors adventure", ["Travel & Outdoors", "Society & Culture"]),
    ("parenting family relationships", ["Relationships & Family", "Society & Culture"]),
]

KEYWORD_TAG_BOOSTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bcrime|murder|killer|detective|forensic|cold case\b", re.I), "True Crime"),
    (re.compile(r"\bhistory|historical|ancient|empire|war|century|revolution\b", re.I), "History"),
    (re.compile(r"\bcyber|hack|security|darknet|malware\b", re.I), "Cybersecurity"),
    (re.compile(r"\bai\b|artificial intelligence|machine learning|llm", re.I), "Artificial Intelligence"),
    (re.compile(r"\bcode|coding|software|developer|programming|javascript|python\b", re.I), "Software Engineering"),
    (re.compile(r"\bstartup|venture|founder|investing|wall street|market|econom", re.I), "Economics & Business"),
    (re.compile(r"\bboard game|tabletop|meeple|bgg\b", re.I), "Board Games"),
    (re.compile(r"\bd&d|dungeons|pathfinder|actual play|roleplaying\b", re.I), "Actual Play & RPG"),
    (re.compile(r"\bvideo game|playstation|nintendo|xbox|steam|gaming\b", re.I), "Video Games"),
    (re.compile(r"\bmovie|cinema|film|oscars|hollywood\b", re.I), "Movies & Film"),
    (re.compile(r"\bphysics|astronomy|space|quantum|cosmos\b", re.I), "Physics & Space"),
    (re.compile(r"\bphilosoph|stoic|ethics\b", re.I), "Philosophy"),
    (re.compile(r"\bpsycholog|brain|neuro|behavior|therapy\b", re.I), "Psychology"),
]

IGNORE_APPLE_GENRES = {"Podcasts"}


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
    return tag.strip().lower()[:120]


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
    tb = token.encode("utf-16-le")
    ts = struct.pack(f"<I{len(tb)}s", len(tb), tb)
    conn = pyodbc.connect(
        f"Driver={{ODBC Driver 18 for SQL Server}};Server=tcp:{SQL_SERVER},1433;Database={SQL_DATABASE};Encrypt=yes;Connection Timeout=60;",
        attrs_before={1256: ts},
        autocommit=False,
    )
    conn.timeout = 180
    return conn


def scrape_podcasts() -> tuple[list[dict], int]:
    if PODCAST_CHECKPOINT.exists() and PODCAST_CHECKPOINT.stat().st_size > 500_000:
        cached = json.loads(PODCAST_CHECKPOINT.read_text(encoding="utf-8"))
        if len(cached) >= 2500:
            print(f"  Loaded {len(cached):,} scraped podcasts from checkpoint.", flush=True)
            return cached, 0

    t0 = time.time()
    session = requests.Session()
    session.headers.update({"User-Agent": "NextplayPodcastIndexer/1.0"})

    top_chart_ranks: dict[int, int] = {}
    try:
        r_top = session.get(
            "https://rss.marketingtools.apple.com/api/v2/us/podcasts/top/100/podcasts.json",
            timeout=15,
        )
        if r_top.status_code == 200:
            results = (r_top.json().get("feed") or {}).get("results") or []
            for rank_i, item in enumerate(results, start=1):
                if str(item.get("id", "")).isdigit():
                    top_chart_ranks[int(item["id"])] = rank_i
            print(f"  Fetched {len(top_chart_ranks)} US Top Chart podcasts from Apple RSS.", flush=True)
    except Exception as exc:
        print(f"  Apple RSS chart warning: {exc}", flush=True)

    by_cid: dict[int, dict] = {}
    by_norm: dict[str, int] = {}

    for idx_q, (term, seeded_tags) in enumerate(TOPIC_QUERIES, start=1):
        limit = 25 if idx_q <= 15 else 200
        try:
            r = session.get(
                "https://itunes.apple.com/search",
                params={
                    "media": "podcast",
                    "entity": "podcast",
                    "country": "US",
                    "limit": limit,
                    "term": term,
                },
                timeout=15,
            )
            if r.status_code == 403 or r.status_code == 429:
                time.sleep(2.5)
                r = session.get(
                    "https://itunes.apple.com/search",
                    params={"media": "podcast", "entity": "podcast", "country": "US", "limit": limit, "term": term},
                    timeout=15,
                )
            if r.status_code != 200:
                continue
            rows = r.json().get("results") or []
        except Exception:
            continue

        for pos_idx, item in enumerate(rows):
            cid = item.get("collectionId")
            raw_title = html.unescape((item.get("collectionName") or item.get("trackName") or "").strip())
            if not cid or not raw_title:
                continue
            cid = int(cid)
            nt = normalize_title(raw_title)
            if not nt or len(nt) < 2:
                continue

            # Deduplicate identical normalized title across duplicate feeds
            if nt in by_norm and by_norm[nt] != cid:
                target_cid = by_norm[nt]
                existing = by_cid[target_cid]
                for st in seeded_tags:
                    if st not in existing["tags"] and len(existing["tags"]) < 9:
                        existing["tags"].append(st)
                existing["score"] += max(0.2, (limit - pos_idx) / limit)
                continue

            artist = html.unescape((item.get("artistName") or "Podcast").strip())[:240]
            ep_count = int(item.get("trackCount") or 0)
            if ep_count > 0 and ep_count < 3:
                continue

            rel_date = str(item.get("releaseDate") or "")
            ym = re.match(r"^(19\d\d|20\d\d)", rel_date)
            year = int(ym.group(1)) if ym else 0

            apple_genres = [
                g.strip()
                for g in (item.get("genres") or [])
                if g and g.strip() not in IGNORE_APPLE_GENRES
            ]

            combined_tags: list[str] = []
            # Only apply query topic tags strongly to top 80 results of that query so tail items stay clean
            relevant_seed_tags = seeded_tags if pos_idx < 85 else seeded_tags[:1]
            for t in apple_genres + relevant_seed_tags:
                if t and t not in combined_tags:
                    combined_tags.append(t)

            blob = f"{raw_title} {artist} {' '.join(apple_genres)}"
            for rx, boost_tag in KEYWORD_TAG_BOOSTS:
                if rx.search(blob) and boost_tag not in combined_tags:
                    combined_tags.append(boost_tag)

            if not combined_tags:
                combined_tags = ["Society & Culture"]

            cover = item.get("artworkUrl600") or item.get("artworkUrl100") or None

            if cid in by_cid:
                existing = by_cid[cid]
                for t in combined_tags:
                    if t not in existing["tags"] and len(existing["tags"]) < 9:
                        existing["tags"].append(t)
                existing["score"] += max(0.3, (limit - pos_idx) / limit) * (2.5 if idx_q <= 15 and pos_idx < 3 else 1.0)
                if not existing["cover_url"] and cover:
                    existing["cover_url"] = cover
            else:
                slug = f"pod-{cid}"
                ep_str = f"{ep_count:,} episodes" if ep_count > 0 else "Podcast series"
                meta_line = f"{artist} · {ep_str}"[:290]
                chart_bonus = (120 - top_chart_ranks[cid]) * 0.35 if cid in top_chart_ranks else 0.0
                anchor_bonus = 25.0 if (idx_q <= 15 and pos_idx == 0) else 0.0
                ep_bonus = min(3.0, ep_count / 80.0)
                score = chart_bonus + anchor_bonus + ep_bonus + ((limit - pos_idx) / limit) * 2.0

                by_norm[nt] = cid
                by_cid[cid] = {
                    "score": score,
                    "external_slug": slug,
                    "category": "podcast",
                    "title": raw_title[:290],
                    "normalized_title": nt,
                    "release_year": year or None,
                    "studio_or_designer": artist,
                    "meta_line": meta_line,
                    "cover_url": cover,
                    "tile_color": pick_color(slug),
                    "play_time_avg": ep_count or None,
                    "total_reviews": ep_count or 25,
                    "rating_score": 85.0,
                    "tags": combined_tags[:9],
                    "platforms": ["Apple Podcasts", "RSS"],
                }

        if idx_q % 15 == 0 or idx_q == len(TOPIC_QUERIES):
            print(f"    Scraped query {idx_q}/{len(TOPIC_QUERIES)}: {len(by_cid):,} unique podcasts...", flush=True)
        time.sleep(0.12)

    podcasts = list(by_cid.values())
    podcasts.sort(key=lambda x: x["score"], reverse=True)
    for idx, p in enumerate(podcasts, start=1):
        p["quality_rank"] = idx
        p["is_recommendable"] = 1 if len(p["tags"]) >= 2 else 0

    PODCAST_CHECKPOINT.write_text(json.dumps(podcasts, ensure_ascii=False), encoding="utf-8")
    elapsed_ms = int((time.time() - t0) * 1000)
    print(f"  Scraped & ranked {len(podcasts):,} unique podcasts in {elapsed_ms / 1000:.1f}s.", flush=True)
    return podcasts, elapsed_ms


def write_frontend_seeds(podcasts: list[dict]) -> None:
    public_items = [
        {
            "id": p["external_slug"],
            "category": "podcast",
            "title": p["title"],
            "year": p["release_year"] or 0,
            "meta": p["meta_line"],
            "tags": p["tags"][:8],
            "platforms": p["platforms"],
            "coverUrl": p["cover_url"],
            "tileColor": p["tile_color"],
        }
        for p in podcasts[:300]
    ]
    out_json = REPO_ROOT / "public" / "data" / "podcasts.json"
    out_json.write_text(json.dumps(public_items, ensure_ascii=False, indent=2), encoding="utf-8")

    ts_items = public_items[:40]
    ts_code = (
        "import type { CatalogGame } from '../types';\n\n"
        f"export const PODCASTS: CatalogGame[] = {json.dumps(ts_items, ensure_ascii=False, indent=2)};\n"
    )
    (REPO_ROOT / "src" / "data" / "podcasts.ts").write_text(ts_code, encoding="utf-8")
    print(f"  Wrote {len(public_items)} fallback items to public/data/podcasts.json and 40 to src/data/podcasts.ts.", flush=True)


def main() -> None:
    print("=== NEXTPLAY PODCASTS SCRAPER & AZURE SQL LOADER ===", flush=True)
    podcasts, scrape_ms = scrape_podcasts()
    write_frontend_seeds(podcasts)

    print("Connecting to Azure SQL (broadmoorweather / gamerecommendations)...", flush=True)
    conn = connect_sql()
    cur = conn.cursor()

    print("1. Expanding SQL CHECK constraints to include 'podcast'...", flush=True)
    cur.execute("""
        IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_Game_Category')
            ALTER TABLE dbo.Game DROP CONSTRAINT CK_Game_Category;
        ALTER TABLE dbo.Game WITH NOCHECK ADD CONSTRAINT CK_Game_Category CHECK (category IN ('board', 'video', 'podcast'));

        IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_UserShelfItem_Category')
            ALTER TABLE dbo.UserShelfItem DROP CONSTRAINT CK_UserShelfItem_Category;
        ALTER TABLE dbo.UserShelfItem WITH NOCHECK ADD CONSTRAINT CK_UserShelfItem_Category CHECK (category IN ('board', 'video', 'podcast'));

        IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_UserRecSnapshot_Category')
            ALTER TABLE dbo.UserRecommendationSnapshot DROP CONSTRAINT CK_UserRecSnapshot_Category;
        ALTER TABLE dbo.UserRecommendationSnapshot WITH NOCHECK ADD CONSTRAINT CK_UserRecSnapshot_Category CHECK (category IN ('board', 'video', 'podcast'));

        IF COL_LENGTH('dbo.Tag', 'podcast_doc_freq') IS NULL
            ALTER TABLE dbo.Tag ADD podcast_doc_freq INT NOT NULL CONSTRAINT DF_Tag_PodcastDf DEFAULT (0);
    """)
    conn.commit()

    print("2. Clearing any previous podcast catalog rows (leaving 100,000 board & video games untouched)...", flush=True)
    cur.execute("DELETE FROM dbo.Game WHERE category = 'podcast';")
    conn.commit()

    # Upsert podcast Tags & Platforms
    tag_pod_df: dict[str, int] = {}
    display_tags: dict[str, str] = {}
    for p in podcasts:
        for t in set(p["tags"]):
            tc = t[:120].strip()
            if tc:
                tl = tc.lower()
                display_tags.setdefault(tl, tc)
                tag_pod_df[tl] = tag_pod_df.get(tl, 0) + 1

    cur.execute("SELECT LOWER(tag_name) FROM dbo.Tag")
    existing_tags = {r[0] for r in cur.fetchall()}
    new_tag_rows = [
        (display_tags[tl], canonical_tag_key(display_tags[tl]), "podcast_topic", 0, 0, tag_pod_df[tl])
        for tl in sorted(display_tags.keys())
        if tl not in existing_tags
    ]
    if new_tag_rows:
        cur.fast_executemany = True
        cur.executemany(
            "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq, podcast_doc_freq) VALUES (?, ?, ?, ?, ?, ?)",
            new_tag_rows,
        )
        conn.commit()

    cur.execute("SELECT LOWER(platform_code) FROM dbo.Platform")
    existing_plats = {r[0] for r in cur.fetchall()}
    for pcode in ("Apple Podcasts", "RSS"):
        if pcode.lower() not in existing_plats:
            cur.execute("INSERT INTO dbo.Platform (platform_code, platform_name) VALUES (?, ?)", (pcode, pcode))
    conn.commit()

    print(f"3. Set-based OPENJSON bulk-inserting {len(podcasts):,} podcasts into dbo.Game...", flush=True)
    t_load = time.time()
    game_openjson_sql = """
        INSERT INTO dbo.Game (
            external_slug, category, title, normalized_title, release_year,
            studio_or_designer, meta_line, cover_url, tile_color,
            play_time_avg, total_reviews, rating_score, quality_rank,
            is_recommendable, primary_source, tags_csv, platforms_csv
        )
        SELECT
            j.s, 'podcast', j.t, j.nt, j.yr,
            j.st, j.m, j.c, j.tc,
            j.ep, j.rv, j.rs, j.qr,
            j.ir, 'itunes', j.tg, j.pl
        FROM OPENJSON(?)
        WITH (
            s  NVARCHAR(128),
            t  NVARCHAR(300),
            nt NVARCHAR(300),
            yr INT,
            st NVARCHAR(250),
            m  NVARCHAR(300),
            c  NVARCHAR(600),
            tc VARCHAR(16),
            ep INT,
            rv INT,
            rs DECIMAL(7,3),
            qr INT,
            ir BIT,
            tg NVARCHAR(1000),
            pl NVARCHAR(300)
        ) AS j;
    """

    for start in range(0, len(podcasts), 2500):
        chunk = podcasts[start : start + 2500]
        payload = json.dumps(
            [
                {
                    "s": p["external_slug"],
                    "t": p["title"],
                    "nt": p["normalized_title"],
                    "yr": p["release_year"],
                    "st": p["studio_or_designer"],
                    "m": p["meta_line"],
                    "c": p["cover_url"],
                    "tc": p["tile_color"],
                    "ep": p["play_time_avg"],
                    "rv": p["total_reviews"],
                    "rs": p["rating_score"],
                    "qr": p["quality_rank"],
                    "ir": p["is_recommendable"],
                    "tg": "|".join(p["tags"][:8])[:1000],
                    "pl": ", ".join(p["platforms"])[:300],
                }
                for p in chunk
            ],
            ensure_ascii=False,
        )
        cur.execute(game_openjson_sql, (payload,))
        conn.commit()
        print(f"   Inserted podcasts: {min(start + 2500, len(podcasts)):,} / {len(podcasts):,}", flush=True)

    print("4. Populating dbo.GameTag and dbo.GamePlatform for podcasts inside SQL Server...", flush=True)
    cur.execute("""
        INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank)
        SELECT DISTINCT g.game_id, t.tag_id, 1
        FROM dbo.Game g
        CROSS APPLY STRING_SPLIT(g.tags_csv, '|') s
        JOIN dbo.Tag t ON t.tag_name = LTRIM(RTRIM(s.value))
        WHERE g.category = 'podcast'
          AND g.tags_csv IS NOT NULL
          AND LEN(LTRIM(RTRIM(s.value))) > 0
          AND NOT EXISTS (
              SELECT 1 FROM dbo.GameTag gt WHERE gt.game_id = g.game_id AND gt.tag_id = t.tag_id
          );

        INSERT INTO dbo.GamePlatform (game_id, platform_id)
        SELECT DISTINCT g.game_id, p.platform_id
        FROM dbo.Game g
        CROSS APPLY STRING_SPLIT(g.platforms_csv, ',') s
        JOIN dbo.Platform p ON p.platform_code = LTRIM(RTRIM(s.value))
        WHERE g.category = 'podcast'
          AND g.platforms_csv IS NOT NULL
          AND LEN(LTRIM(RTRIM(s.value))) > 0
          AND NOT EXISTS (
              SELECT 1 FROM dbo.GamePlatform gp WHERE gp.game_id = g.game_id AND gp.platform_id = p.platform_id
          );
    """)
    conn.commit()

    load_ms = int((time.time() - t_load) * 1000)
    cur.execute(
        """
        INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
        VALUES ('apple_podcasts', 'bulk_scrape_podcasts', 'top_charts_and_75_topics', ?, ?, 'Scraped Apple Podcasts Top Charts + 75 topic/subgenre queries into Azure SQL')
        """,
        (len(podcasts), scrape_ms + load_ms),
    )
    conn.commit()

    cur.execute("SELECT category, COUNT(*) FROM dbo.Game GROUP BY category ORDER BY COUNT(*) DESC")
    print("\n=== UPDATED dbo.Game CATEGORY COUNTS ===", flush=True)
    for cat, cnt in cur.fetchall():
        print(f"  {cat}: {int(cnt):,}", flush=True)
    conn.close()


if __name__ == "__main__":
    main()
