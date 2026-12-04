"""
Unified Loader:
  1. Scrapes Audible Podcasts & Audible Originals from https://api.audible.com/1.0/catalog/products
     (filtering strictly to content_type == 'Podcast' and content_delivery_type == 'PodcastParent')
  2. Merges Audible star ratings, review counts & Audible Originals with our 13,315 Apple Podcasts checkpoint
  3. Idempotently loads all ~15,000+ combined Podcasts into Azure SQL (dbo.Game / Tag / GameTag / GamePlatform)
  4. Runs the Card Games scraper & loader (Wikidata SPARQL + Curated TCG/LCG/Traditional + BGG Card Games)
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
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

import scrape_card_games

REPO_ROOT = Path(r"c:\working\repos\gamerecommendation")
SCRATCH = Path(r"C:\Users\agiam\.gemini\antigravity\brain\c27ad631-a3b6-4ffa-980a-2967884e6e79\scratch")
APPLE_CHECKPOINT = SCRATCH / "podcasts_expanded.json"
AUDIBLE_CHECKPOINT = SCRATCH / "audible_podcasts.json"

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

AUDIBLE_QUERIES: list[tuple[str, list[str]]] = [
    ("Audible Originals podcast", ["Audible Original", "Storytelling"]),
    ("Audible Original documentary", ["Audible Original", "Documentary"]),
    ("Audible Original true crime", ["Audible Original", "True Crime"]),
    ("Audible Original comedy", ["Audible Original", "Comedy"]),
    ("Audible Original drama", ["Audible Original", "Audio Drama", "Fiction"]),
    ("Audible Original history", ["Audible Original", "History"]),
    ("Audible Original science", ["Audible Original", "Science"]),
    ("Wondery podcast", ["Storytelling", "Documentary"]),
    ("true crime podcast", ["True Crime", "Investigative Journalism"]),
    ("investigative journalism podcast", ["Investigative Journalism", "Documentary"]),
    ("cold case mystery podcast", ["True Crime", "Cold Cases", "Mystery"]),
    ("heist con fraud podcast", ["Scams & Fraud", "True Crime"]),
    ("world history podcast", ["History", "World History"]),
    ("ancient history podcast", ["Ancient History", "History"]),
    ("military history war podcast", ["Military History", "History"]),
    ("american history biography podcast", ["American History", "Biography", "History"]),
    ("science astronomy physics podcast", ["Physics & Space", "Science"]),
    ("psychology neuroscience brain podcast", ["Psychology", "Neuroscience"]),
    ("philosophy ideas ethics podcast", ["Philosophy", "Ideas & Society"]),
    ("technology artificial intelligence podcast", ["Technology", "Artificial Intelligence"]),
    ("cybersecurity hacking podcast", ["Cybersecurity", "Technology"]),
    ("software programming developer podcast", ["Software Engineering", "Technology"]),
    ("business startups economics podcast", ["Business", "Economics", "Startups & Venture"]),
    ("personal finance investing podcast", ["Personal Finance", "Investing"]),
    ("comedy interview podcast", ["Comedy", "Celebrity Interviews"]),
    ("improv stand up comedy podcast", ["Comedy", "Improv Comedy"]),
    ("audio drama full cast podcast", ["Audio Drama", "Fiction"]),
    ("sci-fi fantasy audio drama podcast", ["Science Fiction", "Audio Drama", "Fiction"]),
    ("horror thriller supernatural podcast", ["Horror & Supernatural", "Audio Drama", "Fiction"]),
    ("movies film cinema podcast", ["Movies & Film", "TV & Film"]),
    ("television pop culture podcast", ["TV & Recap", "Pop Culture"]),
    ("video games gaming podcast", ["Video Games", "Gaming"]),
    ("board games tabletop dnd podcast", ["Board Games", "Tabletop", "Actual Play & RPG"]),
    ("books literature authors podcast", ["Books & Literature", "Arts"]),
    ("music history songwriting podcast", ["Music", "Music History"]),
    ("daily news politics geopolitics podcast", ["News", "Politics", "Geopolitics"]),
    ("sports nfl nba soccer f1 podcast", ["Sports"]),
    ("health fitness longevity therapy podcast", ["Health & Longevity", "Mental Health"]),
    ("mythology folklore legends podcast", ["Mythology & Folklore", "History"]),
    ("food cooking travel podcast", ["Food & Cooking", "Travel & Outdoors"]),
]


def pick_color(seed: str) -> str:
    h = 0
    for ch in seed:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    if h >= 0x80000000:
        h -= 0x100000000
    return PALETTE[abs(h) % len(PALETTE)]


def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())[:300]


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
    conn.timeout = 240
    return conn


def _fetch_audible_page(kw: str, page: int, seed_tags: list[str]) -> list[tuple[dict, list[str]]]:
    try:
        r = requests.get(
            "https://api.audible.com/1.0/catalog/products",
            params={
                "keywords": kw,
                "num_results": 50,
                "page": page,
                "response_groups": "contributors,media,rating,category_ladders,product_attrs",
            },
            headers={"User-Agent": "NextplayAudibleIndexer/1.0"},
            timeout=15,
        )
        if r.status_code != 200:
            return []
        prods = r.json().get("products") or []
        return [
            (p, seed_tags)
            for p in prods
            if p.get("content_type") == "Podcast" and p.get("content_delivery_type") == "PodcastParent"
        ]
    except Exception:
        return []


def scrape_audible_podcasts() -> tuple[list[dict], int]:
    if AUDIBLE_CHECKPOINT.exists() and AUDIBLE_CHECKPOINT.stat().st_size > 200_000:
        cached = json.loads(AUDIBLE_CHECKPOINT.read_text(encoding="utf-8"))
        if len(cached) >= 500:
            print(f"  Loaded {len(cached):,} Audible podcasts from checkpoint.", flush=True)
            return cached, 0

    t0 = time.time()
    tasks = []
    for kw, stags in AUDIBLE_QUERIES:
        for pg in (0, 1, 2):
            tasks.append((kw, pg, stags))

    raw_hits: list[tuple[dict, list[str]]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_fetch_audible_page, kw, pg, stags) for kw, pg, stags in tasks]
        for fut in as_completed(futures):
            raw_hits.extend(fut.result())

    by_asin: dict[str, dict] = {}
    for p, stags in raw_hits:
        asin = (p.get("asin") or "").strip()
        title = html.unescape((p.get("title") or "").strip())
        if not asin or not title:
            continue
        nt = normalize_title(title)
        if not nt:
            continue

        authors = [a.get("name", "").strip() for a in (p.get("authors") or []) if a.get("name")]
        narrators = [n.get("name", "").strip() for n in (p.get("narrators") or []) if n.get("name")]
        pub = (p.get("publisher_name") or "").strip()
        creator = (authors[0] if authors else (narrators[0] if narrators else (pub or "Audible")))[:240]

        is_audible_orig = "audible" in pub.lower() or "audible original" in " ".join(stags).lower()
        tags: list[str] = []
        if is_audible_orig:
            tags.append("Audible Original")

        for cl in p.get("category_ladders") or []:
            for rung in cl.get("ladder") or []:
                rname = (rung.get("name") or "").strip()
                if rname and rname not in ("Podcasts", "Audible Podcasts") and rname not in tags:
                    tags.append(rname)

        for st in stags:
            if st not in tags:
                tags.append(st)
        if not tags:
            tags = ["Storytelling", "Podcast"]

        r_dist = ((p.get("rating") or {}).get("overall_distribution")) or {}
        stars = float(r_dist.get("display_average_rating") or 0.0)
        num_ratings = int(r_dist.get("num_ratings") or 0)
        rating_100 = round(stars * 20.0, 1) if stars >= 2.5 else 82.0

        imgs = p.get("product_images") or {}
        cover = imgs.get("500") or imgs.get("1024") or next(iter(imgs.values()), None)

        rel = str(p.get("release_date") or "")
        ym = re.match(r"^(19\d\d|20\d\d)", rel)
        year = int(ym.group(1)) if ym else None

        slug = f"aud-{asin}"
        star_str = f" · {stars:.1f}/5 on Audible" if stars >= 3.0 and num_ratings >= 3 else ""
        meta = f"{creator}{star_str}"[:290]

        if asin in by_asin:
            ex = by_asin[asin]
            for t in tags:
                if t not in ex["tags"] and len(ex["tags"]) < 9:
                    ex["tags"].append(t)
        else:
            by_asin[asin] = {
                "asin": asin,
                "external_slug": slug,
                "category": "podcast",
                "title": title[:290],
                "normalized_title": nt,
                "release_year": year,
                "studio_or_designer": creator,
                "meta_line": meta,
                "cover_url": cover,
                "tile_color": pick_color(slug),
                "play_time_avg": None,
                "total_reviews": max(num_ratings, 15),
                "rating_score": rating_100,
                "stars": stars,
                "num_ratings": num_ratings,
                "is_audible_orig": is_audible_orig,
                "tags": tags[:9],
                "platforms": ["Audible"] if is_audible_orig else ["Audible", "RSS"],
            }

    audible_list = list(by_asin.values())
    AUDIBLE_CHECKPOINT.write_text(json.dumps(audible_list, ensure_ascii=False), encoding="utf-8")
    elapsed_ms = int((time.time() - t0) * 1000)
    print(f"  Scraped {len(audible_list):,} unique Audible Podcasts & Originals in {elapsed_ms / 1000:.1f}s.", flush=True)
    return audible_list, elapsed_ms


def main() -> None:
    print("=== STEP A: AUDIBLE + APPLE PODCASTS UNIFIED MERGE & SQL LOAD ===", flush=True)
    audible_podcasts, aud_ms = scrape_audible_podcasts()
    apple_podcasts = json.loads(APPLE_CHECKPOINT.read_text(encoding="utf-8"))
    print(f"  Merging {len(apple_podcasts):,} Apple Podcasts + {len(audible_podcasts):,} Audible Podcasts...", flush=True)

    merged_by_norm: dict[str, dict] = {}
    seen_slugs: set[str] = set()

    for ap in apple_podcasts:
        nt = ap["normalized_title"]
        slug = ap["external_slug"]
        if not nt or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        ap["primary_source"] = "itunes"
        merged_by_norm[nt] = ap

    audible_enriched = 0
    audible_added = 0
    for aud in audible_podcasts:
        nt = aud["normalized_title"]
        if nt in merged_by_norm:
            ex = merged_by_norm[nt]
            if "Audible" not in ex["platforms"]:
                ex["platforms"].insert(0, "Audible")
            for t in aud["tags"]:
                if t not in ex["tags"] and len(ex["tags"]) < 9:
                    ex["tags"].append(t)
            # If Audible has real listener star ratings, blend/upgrade rating_score & review count!
            if aud.get("stars", 0) >= 3.5 and aud.get("num_ratings", 0) >= 5:
                ex["rating_score"] = round(max(float(ex.get("rating_score") or 80.0), float(aud["rating_score"])), 1)
                ex["total_reviews"] = max(int(ex.get("total_reviews") or 0), int(aud["num_ratings"]))
            if not ex.get("cover_url") and aud.get("cover_url"):
                ex["cover_url"] = aud["cover_url"]
            audible_enriched += 1
        else:
            slug = aud["external_slug"]
            if slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            aud["primary_source"] = "audible"
            aud["score"] = (aud["rating_score"] / 10.0) + min(12.0, aud.get("num_ratings", 0) / 80.0) + (4.0 if aud.get("is_audible_orig") else 0.0)
            merged_by_norm[nt] = aud
            audible_added += 1

    all_podcasts = list(merged_by_norm.values())
    all_podcasts.sort(key=lambda x: (float(x.get("score", 5.0)), float(x.get("rating_score", 80.0))), reverse=True)
    for idx, p in enumerate(all_podcasts, start=1):
        p["quality_rank"] = idx
        p["is_recommendable"] = 1 if (idx <= 14_000 and len(p["tags"]) >= 2) else 0

    print(
        f"  Unified Podcast Catalog: {len(all_podcasts):,} unique shows "
        f"({audible_added:,} Audible-exclusive/new + {audible_enriched:,} cross-enriched with Audible ratings)!",
        flush=True,
    )

    conn = connect_sql()
    cur = conn.cursor()

    # Ensure 'Audible' platform & any new Audible tags exist
    cur.execute("SELECT LOWER(platform_code) FROM dbo.Platform")
    have_plats = {r[0] for r in cur.fetchall()}
    if "audible" not in have_plats:
        cur.execute("INSERT INTO dbo.Platform (platform_code, platform_name) VALUES ('Audible', 'Audible')")
        conn.commit()

    tag_pod_df: dict[str, int] = {}
    display_tags: dict[str, str] = {}
    for p in all_podcasts:
        for t in set(p["tags"]):
            tc = t[:120].strip()
            if tc:
                tl = tc.lower()
                display_tags.setdefault(tl, tc)
                tag_pod_df[tl] = tag_pod_df.get(tl, 0) + 1

    cur.execute("SELECT LOWER(tag_name) FROM dbo.Tag")
    have_tags = {r[0] for r in cur.fetchall()}
    new_tags = [
        (display_tags[tl], tl[:120], "podcast_topic", 0, 0, tag_pod_df[tl])
        for tl in sorted(display_tags.keys())
        if tl not in have_tags
    ]
    if new_tags:
        cur.fast_executemany = True
        cur.executemany(
            "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq, podcast_doc_freq) VALUES (?, ?, ?, ?, ?, ?)",
            new_tags,
        )
        conn.commit()

    # Replace podcast rows cleanly and insert with NOT EXISTS guard against concurrent read-through writes
    cur.execute("DELETE FROM dbo.Game WHERE category = 'podcast';")
    conn.commit()

    openjson_pod_sql = """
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
            j.ir, j.ps, j.tg, j.pl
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
            ps VARCHAR(32),
            tg NVARCHAR(1000),
            pl NVARCHAR(300)
        ) AS j
        WHERE NOT EXISTS (SELECT 1 FROM dbo.Game g WHERE g.external_slug = j.s);
    """

    for start in range(0, len(all_podcasts), 2500):
        chunk = all_podcasts[start : start + 2500]
        payload = json.dumps(
            [
                {
                    "s": p["external_slug"],
                    "t": p["title"],
                    "nt": p["normalized_title"],
                    "yr": p.get("release_year"),
                    "st": p.get("studio_or_designer"),
                    "m": p["meta_line"],
                    "c": p.get("cover_url"),
                    "tc": p["tile_color"],
                    "ep": p.get("play_time_avg"),
                    "rv": p.get("total_reviews"),
                    "rs": p.get("rating_score"),
                    "qr": p["quality_rank"],
                    "ir": p["is_recommendable"],
                    "ps": p.get("primary_source", "itunes"),
                    "tg": "|".join(p["tags"][:8])[:1000],
                    "pl": ", ".join(p["platforms"][:4])[:300],
                }
                for p in chunk
            ],
            ensure_ascii=False,
        )
        cur.execute(openjson_pod_sql, (payload,))
        conn.commit()
        print(f"    Inserted unified podcasts: {min(start + 2500, len(all_podcasts)):,} / {len(all_podcasts):,}", flush=True)

    print("  Syncing dbo.GameTag and dbo.GamePlatform set-based for all podcasts...", flush=True)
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

    cur.execute(
        """
        INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
        VALUES ('audible+apple_podcasts', 'unified_podcast_scrape', 'audible_originals_and_apple_16_genres', ?, ?, ?)
        """,
        (
            len(all_podcasts),
            aud_ms,
            f"Loaded {len(all_podcasts):,} podcasts ({audible_added:,} Audible-exclusive + {audible_enriched:,} Audible-enriched)",
        ),
    )
    conn.commit()
    conn.close()

    print("\n=== STEP B: RUNNING CARD GAMES SCRAPER & LOADER ===", flush=True)
    scrape_card_games.main()


if __name__ == "__main__":
    main()
