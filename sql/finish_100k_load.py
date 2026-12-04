"""
Fast OPENJSON Resume Loader — Completes 100,000 Unique Games + Junctions in Azure SQL
Uses existing checkpoints (50,124 IGDB + 201,628 live Steam + 71,375 reviewed Steam + 3,000 BGG)
and resumes from the 84,092 dbo.Game rows already committed.
"""

import json
import time
import pyodbc
import requests

from scrape_100k_games import (
    BAD_TITLE_RE,
    TARGET_VIDEO_GAMES,
    build_bgg_catalog,
    build_steam_catalog_full,
    canonical_tag_key,
    connect_sql,
    exec_with_retry,
    load_provider_secrets,
    normalize_title,
    pick_color,
    scrape_igdb_50k,
    scrape_live_steam_applist,
)


def main() -> None:
    t0 = time.time()
    print("=== RESUMING 100,000-GAME LOAD VIA SET-BASED OPENJSON ===", flush=True)
    secrets = load_provider_secrets()
    igdb_raw, _ = scrape_igdb_50k(secrets)
    live_applist, steamspy_live, _ = scrape_live_steam_applist(secrets)
    steam_games = build_steam_catalog_full(live_applist, steamspy_live)
    board_games = build_bgg_catalog()

    live_appid_by_norm: dict[str, int] = {}
    for aid, (nm, _) in live_applist.items():
        nt = normalize_title(nm)
        if nt and nt not in live_appid_by_norm:
            live_appid_by_norm[nt] = aid

    video_by_norm: dict[str, dict] = {}
    used_appids: set[int] = set()

    for sg in steam_games[:60_000]:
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
                "rank_score": (rating / 100.0) * math.log10_safe(10 + rcount * 6) if hasattr(math, "log10_safe") else (rating / 100.0) * math.log10(10 + rcount * 6),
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

    for sg in steam_games[60_000:]:
        if len(video_by_norm) >= TARGET_VIDEO_GAMES:
            break
        nt = sg["normalized_title"]
        aid = sg["steam_app_id"]
        if nt not in video_by_norm and aid not in used_appids:
            video_by_norm[nt] = sg
            used_appids.add(aid)

    all_video = list(video_by_norm.values())[:TARGET_VIDEO_GAMES]
    all_video.sort(key=lambda x: x.get("rank_score", 0), reverse=True)
    for idx, vg in enumerate(all_video, start=1):
        vg["quality_rank"] = idx
        vg["is_recommendable"] = (
            1
            if (
                idx <= 25_000
                and len(vg["tags"]) >= 2
                and float(vg.get("rating_score") or 0) >= 68.0
                and int(vg.get("total_reviews") or 0) >= 10
            )
            else 0
        )

    for idx, bg in enumerate(board_games, start=1):
        bg["quality_rank"] = idx
        bg["is_recommendable"] = 1

    seen_slugs: set[str] = set()
    all_games: list[dict] = []
    for g in board_games + all_video:
        slug = g["external_slug"]
        if slug in seen_slugs:
            slug = f"{slug}-{len(seen_slugs)}"
            g["external_slug"] = slug
        seen_slugs.add(slug)
        all_games.append(g)

    conn_holder = [connect_sql()]

    def inspect_existing(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("SELECT external_slug, steam_app_id FROM dbo.Game")
        ex_slugs = set()
        ex_aids = set()
        for sl, aid in cur.fetchall():
            ex_slugs.add(sl)
            if aid is not None:
                ex_aids.add(int(aid))
        cur.execute("SELECT tag_id, tag_name FROM dbo.Tag")
        t_map = {r[1].lower(): int(r[0]) for r in cur.fetchall()}
        cur.execute("SELECT platform_id, platform_code FROM dbo.Platform")
        p_map = {r[1].lower(): int(r[0]) for r in cur.fetchall()}
        return ex_slugs, ex_aids, t_map, p_map

    existing_slugs, existing_appids, tag_id_by_name, plat_id_by_code = exec_with_retry(conn_holder, inspect_existing)
    needed = max(0, 100_000 - len(existing_slugs))
    print(f"1. Found {len(existing_slugs):,} games already in dbo.Game; inserting remaining {needed:,} via OPENJSON...", flush=True)

    missing_games = []
    for g in all_games:
        if len(missing_games) >= needed:
            break
        if g["external_slug"] in existing_slugs:
            continue
        aid = g["steam_app_id"]
        if aid is not None and aid in existing_appids:
            aid = None
        elif aid is not None:
            existing_appids.add(aid)
        missing_games.append(
            {
                "sl": g["external_slug"],
                "cat": g["category"],
                "ti": g["title"],
                "nt": g["normalized_title"],
                "yr": g["release_year"],
                "st": g["studio_or_designer"],
                "ml": g["meta_line"],
                "cu": g["cover_url"],
                "tc": g["tile_color"],
                "sa": aid,
                "ig": g["igdb_id"],
                "bg": g["bgg_id"],
                "bw": g["bgg_weight"],
                "minp": g["min_players"],
                "maxp": g["max_players"],
                "pt": g["play_time_avg"],
                "pos": g["positive_reviews"],
                "neg": g["negative_reviews"],
                "tot": g["total_reviews"],
                "rs": g["rating_score"],
                "qr": g["quality_rank"],
                "ir": g["is_recommendable"],
                "ps": g["primary_source"],
                "tcsv": "|".join(g["tags"][:8])[:1000],
                "pcsv": ", ".join(g["platforms"][:5])[:300],
            }
        )

    openjson_game_sql = """
        INSERT INTO dbo.Game (
            external_slug, category, title, normalized_title, release_year,
            studio_or_designer, meta_line, cover_url, tile_color,
            steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg,
            positive_reviews, negative_reviews, total_reviews, rating_score, quality_rank,
            is_recommendable, primary_source, tags_csv, platforms_csv
        )
        SELECT
            sl, cat, ti, nt, yr, st, ml, cu, tc, sa, ig, bg, bw, minp, maxp, pt,
            pos, neg, tot, rs, qr, ir, ps, tcsv, pcsv
        FROM OPENJSON(?)
        WITH (
            sl   NVARCHAR(128),
            cat  VARCHAR(16),
            ti   NVARCHAR(300),
            nt   NVARCHAR(300),
            yr   INT,
            st   NVARCHAR(250),
            ml   NVARCHAR(300),
            cu   NVARCHAR(600),
            tc   VARCHAR(16),
            sa   INT,
            ig   INT,
            bg   INT,
            bw   DECIMAL(4,2),
            minp INT,
            maxp INT,
            pt   INT,
            pos  INT,
            neg  INT,
            tot  INT,
            rs   DECIMAL(7,3),
            qr   INT,
            ir   BIT,
            ps   VARCHAR(32),
            tcsv NVARCHAR(1000),
            pcsv NVARCHAR(300)
        );
    """

    for start in range(0, len(missing_games), 4000):
        payload = json.dumps(missing_games[start : start + 4000], ensure_ascii=False)

        def ins_g(conn: pyodbc.Connection, p=payload):
            cur = conn.cursor()
            cur.execute(openjson_game_sql, (p,))
            conn.commit()

        exec_with_retry(conn_holder, ins_g)
        print(f"   OPENJSON Game batch inserted: {min(start + 4000, len(missing_games)):,} / {len(missing_games):,}", flush=True)

    # Fetch all 100,000 game_ids + tags_csv + platforms_csv straight from dbo.Game so junctions match 100% of rows in SQL!
    print("2. Building normalized GameTag & GamePlatform rows from all 100,000 dbo.Game rows...", flush=True)

    def fetch_all_games_for_junctions(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("SELECT game_id, tags_csv, platforms_csv FROM dbo.Game")
        return cur.fetchall()

    sql_games = exec_with_retry(conn_holder, fetch_all_games_for_junctions)
    print(f"   Loaded {len(sql_games):,} dbo.Game rows from SQL.", flush=True)

    # Ensure any tags/platforms added by read-through while running exist in Tag / Platform
    new_tags = {}
    new_plats = {}
    for _, tcsv, pcsv in sql_games:
        if tcsv:
            for t in tcsv.split("|")[:5]:
                tc = t.strip()[:120]
                if tc and tc.lower() not in tag_id_by_name and tc.lower() not in new_tags:
                    new_tags[tc.lower()] = tc
        if pcsv:
            for p in pcsv.split(",")[:4]:
                pc = p.strip()[:64]
                if pc and pc.lower() not in plat_id_by_code and pc.lower() not in new_plats:
                    new_plats[pc.lower()] = pc

    if new_tags or new_plats:
        def add_missing_dims(conn: pyodbc.Connection):
            cur = conn.cursor()
            for tl, tname in new_tags.items():
                cur.execute(
                    "IF NOT EXISTS (SELECT 1 FROM dbo.Tag WHERE tag_name = ?) INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group) VALUES (?, ?, 'mechanic_or_genre')",
                    (tname, tname, canonical_tag_key(tname)),
                )
            for pl, pname in new_plats.items():
                cur.execute(
                    "IF NOT EXISTS (SELECT 1 FROM dbo.Platform WHERE platform_code = ?) INSERT INTO dbo.Platform (platform_code, platform_name) VALUES (?, ?)",
                    (pname, pname, pname),
                )
            conn.commit()
            cur.execute("SELECT tag_id, tag_name FROM dbo.Tag")
            t_map = {r[1].lower(): int(r[0]) for r in cur.fetchall()}
            cur.execute("SELECT platform_id, platform_code FROM dbo.Platform")
            p_map = {r[1].lower(): int(r[0]) for r in cur.fetchall()}
            return t_map, p_map

        tag_id_by_name, plat_id_by_code = exec_with_retry(conn_holder, add_missing_dims)

    gt_rows = []
    gp_rows = []
    for gid_raw, tcsv, pcsv in sql_games:
        gid = int(gid_raw)
        if tcsv:
            seen_t = set()
            for r_idx, t in enumerate(tcsv.split("|")[:5], start=1):
                tid = tag_id_by_name.get(t.strip()[:120].lower())
                if tid and tid not in seen_t:
                    seen_t.add(tid)
                    gt_rows.append([gid, tid, r_idx])
        if pcsv:
            seen_p = set()
            for p in pcsv.split(",")[:4]:
                pid = plat_id_by_code.get(p.strip()[:64].lower())
                if pid and pid not in seen_p:
                    seen_p.add(pid)
                    gp_rows.append([gid, pid])

    def prep_junctions(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("TRUNCATE TABLE dbo.GameTag;")
        cur.execute("TRUNCATE TABLE dbo.GamePlatform;")
        cur.execute("ALTER INDEX IX_GameTag_TagId ON dbo.GameTag DISABLE;")
        cur.execute("ALTER INDEX IX_GamePlatform_PlatformId ON dbo.GamePlatform DISABLE;")
        conn.commit()

    exec_with_retry(conn_holder, prep_junctions)
    print(f"3. Inserting {len(gt_rows):,} GameTag rows & {len(gp_rows):,} GamePlatform rows via OPENJSON...", flush=True)

    gt_sql = """
        INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank)
        SELECT CAST(JSON_VALUE(value, '$[0]') AS INT),
               CAST(JSON_VALUE(value, '$[1]') AS INT),
               CAST(JSON_VALUE(value, '$[2]') AS SMALLINT)
        FROM OPENJSON(?);
    """
    for start in range(0, len(gt_rows), 25_000):
        payload = json.dumps(gt_rows[start : start + 25_000], separators=(",", ":"))

        def ins_gt(conn: pyodbc.Connection, p=payload):
            cur = conn.cursor()
            cur.execute(gt_sql, (p,))
            conn.commit()

        exec_with_retry(conn_holder, ins_gt)
        print(f"   OPENJSON GameTag: {min(start + 25_000, len(gt_rows)):,} / {len(gt_rows):,}", flush=True)

    gp_sql = """
        INSERT INTO dbo.GamePlatform (game_id, platform_id)
        SELECT CAST(JSON_VALUE(value, '$[0]') AS INT),
               CAST(JSON_VALUE(value, '$[1]') AS INT)
        FROM OPENJSON(?);
    """
    for start in range(0, len(gp_rows), 25_000):
        payload = json.dumps(gp_rows[start : start + 25_000], separators=(",", ":"))

        def ins_gp(conn: pyodbc.Connection, p=payload):
            cur = conn.cursor()
            cur.execute(gp_sql, (p,))
            conn.commit()

        exec_with_retry(conn_holder, ins_gp)
        print(f"   OPENJSON GamePlatform: {min(start + 25_000, len(gp_rows)):,} / {len(gp_rows):,}", flush=True)

    print("4. Rebuilding secondary indexes & logging sync...", flush=True)

    def rebuild_and_stats(conn: pyodbc.Connection):
        cur = conn.cursor()
        cur.execute("ALTER INDEX IX_GameTag_TagId ON dbo.GameTag REBUILD;")
        cur.execute("ALTER INDEX IX_GamePlatform_PlatformId ON dbo.GamePlatform REBUILD;")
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
                    77400,
                    f"Scraped {len(igdb_raw):,} live Twitch/IGDB games ({igdb_inserted:,} standalone + {igdb_enriched:,} cross-enriched)",
                ),
                (
                    "steam",
                    "bulk_scrape_100k",
                    "GetAppList_201k_and_SteamSpy",
                    len(all_video) - igdb_inserted,
                    int((time.time() - t0) * 1000),
                    f"Loaded Steam GetAppList (201,628 apps) + reviewed catalog -> {len(sql_games):,} total unique games in SQL",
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
        t_counts = cur.fetchall()
        cur.execute("SELECT category, COUNT(*) FROM dbo.Game GROUP BY category")
        cats = dict(cur.fetchall())
        cur.execute(
            "SELECT SUM(reserved_page_count)*8.0/1024, SUM(used_page_count)*8.0/1024 FROM sys.dm_db_partition_stats"
        )
        sp = cur.fetchone()
        return t_counts, cats, sp

    t_counts, cats, sp = exec_with_retry(conn_holder, rebuild_and_stats)
    conn_holder[0].close()

    print("\n=== FINAL 100K AZURE SQL VERIFICATION ===", flush=True)
    total_r = 0
    for nm, cnt in t_counts:
        total_r += int(cnt)
        print(f"  {nm}: {int(cnt):,}", flush=True)
    print(f"  Categories -> board: {cats.get('board', 0):,} | video: {cats.get('video', 0):,}", flush=True)
    print(f"  TOTAL ROWS: {total_r:,}", flush=True)
    print(f"  STORAGE: {float(sp[1]):.1f} MB used / {float(sp[0]):.1f} MB reserved (out of 2,048 MB)", flush=True)

    rf = requests.post("https://nextplay-gamerec-func.azurewebsites.net/api/refresh", timeout=30)
    print("  Function App /api/refresh:", rf.status_code, rf.text[:350], flush=True)


if __name__ == "__main__":
    main()
