"""
Nextplay Game Intelligence — Python v2 Azure Functions API
Backed by Azure SQL Database (broadmoorweather.database.windows.net / gamerecommendations)
with automatic read-through fallback to Twitch/IGDB, Steam/SteamSpy, and BoardGameGeek XML API2.
"""

import datetime as dt
import gzip
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import azure.functions as func

from auth_service import (
    load_user_state,
    request_magic_link,
    save_user_category_state,
    verify_magic_link,
    verify_session_token,
)
from db import (
    SQL_DATABASE,
    SQL_SERVER,
    get_connection,
    normalize_title,
    row_to_catalog_game,
    upsert_external_games,
)
from openapi_spec import (
    build_openapi_spec,
    build_postman_collection,
    build_postman_environment,
)
from providers import (
    fetch_audible_podcast_by_asin,
    fetch_podcast_by_id,
    fetch_steam_app_enriched,
    fetch_steam_library,
    get_provider_status,
    search_bgg_external,
    search_igdb_external,
    search_podcast_external,
    search_steam_external,
)
from recommender import compute_recommendations

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

DOCS_DIR = Path(__file__).parent / "static_docs"
DEFAULT_FUNC_ORIGIN = os.environ.get(
    "PUBLIC_FUNC_ORIGIN", "https://nextplay-gamerec-func.azurewebsites.net"
)

# Short-TTL worker memory cache (protects Basic 5-DTU SQL database while keeping reads instant)
_worker_cache: dict[str, tuple[float, Any]] = {}


def _cache_get(key: str, ttl_seconds: float, bypass: bool = False) -> Any | None:
    if bypass:
        return None
    entry = _worker_cache.get(key)
    if entry and (time.time() - entry[0]) < ttl_seconds:
        return entry[1]
    return None


def _cache_set(key: str, val: Any) -> None:
    _worker_cache[key] = (time.time(), val)


def _cors_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    base = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-functions-key, x-steam-api-key",
    }
    if extra:
        base.update(extra)
    return base


def _json_response(
    req: func.HttpRequest,
    payload: Any,
    status_code: int = 200,
    cache_control: str = "no-cache",
    extra_headers: dict[str, str] | None = None,
) -> func.HttpResponse:
    raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    headers = _cors_headers(
        {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": cache_control,
        }
    )
    if extra_headers:
        headers.update(extra_headers)

    accept_enc = (req.headers.get("Accept-Encoding") or "").lower()
    if "gzip" in accept_enc and len(raw) > 2048:
        compressed = gzip.compress(raw, compresslevel=5)
        headers["Content-Encoding"] = "gzip"
        headers["Vary"] = "Accept-Encoding"
        return func.HttpResponse(body=compressed, status_code=status_code, headers=headers)

    return func.HttpResponse(body=raw, status_code=status_code, headers=headers)


def _resolve_origin(req: func.HttpRequest) -> str:
    try:
        parsed = urlparse(req.url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    except Exception:
        pass
    return DEFAULT_FUNC_ORIGIN


def _load_sql_catalog(category: str, limit: int = 6000, bypass_cache: bool = False) -> list[dict[str, Any]]:
    cache_key = f"catalog:{category}:{limit}"
    cached = _cache_get(cache_key, ttl_seconds=120.0, bypass=bypass_cache)
    if cached is not None:
        return cached

    conn = get_connection(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT TOP (?)
                external_slug, category, title, release_year, meta_line,
                cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                bgg_weight, min_players, max_players, play_time_avg,
                positive_reviews, total_reviews, rating_score, quality_rank,
                tags_csv, platforms_csv
            FROM dbo.Game WITH (NOLOCK)
            WHERE category = ? AND is_recommendable = 1
            ORDER BY COALESCE(quality_rank, 999999) ASC, game_id ASC
            """,
            (limit, category),
        )
        items = [row_to_catalog_game(r) for r in cur.fetchall()]
    finally:
        conn.close()

    _cache_set(cache_key, items)
    return items


def _query_health_telemetry() -> dict[str, Any]:
    conn = get_connection(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT t.name AS table_name, SUM(p.rows) AS row_count
            FROM sys.tables t
            JOIN sys.partitions p ON t.object_id = p.object_id AND p.index_id IN (0, 1)
            GROUP BY t.name
            ORDER BY row_count DESC
            """
        )
        table_counts = [
            {"table_name": r.table_name, "row_count": int(r.row_count)}
            for r in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT
                SUM(CASE WHEN category = 'board' THEN 1 ELSE 0 END) AS board_count,
                SUM(CASE WHEN category = 'video' THEN 1 ELSE 0 END) AS video_count,
                SUM(CASE WHEN category = 'podcast' THEN 1 ELSE 0 END) AS podcast_count,
                MIN(CASE WHEN release_year >= 1950 THEN release_year END) AS min_year,
                MAX(release_year) AS max_year
            FROM dbo.Game
            """
        )
        stats = cur.fetchone()
        board_cnt = int(stats.board_count or 0)
        video_cnt = int(stats.video_count or 0)
        podcast_cnt = int(stats.podcast_count or 0)
        min_y = int(stats.min_year or 1980)
        max_y = int(stats.max_year or 2026)
    finally:
        conn.close()

    total_rows = sum(x["row_count"] for x in table_counts)
    return {
        "status": "ok",
        "mode": "live_azure_sql",
        "driver": "pyodbc (Entra Managed Identity)",
        "server": SQL_SERVER,
        "database": SQL_DATABASE,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "years_range": [min_y, max_y],
        "games_count": board_cnt + video_cnt + podcast_cnt,
        "board_games_count": board_cnt,
        "video_games_count": video_cnt,
        "podcasts_count": podcast_cnt,
        "total_rows": total_rows,
        "providers": get_provider_status(),
        "table_counts": table_counts,
    }


# ============================================================================
# 1. TELEMETRY & CACHE ENDPOINTS
# ============================================================================
@app.route(route="health", methods=["GET", "OPTIONS"])
def get_health(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        bypass = req.params.get("refresh") == "1"
        cached = _cache_get("health", ttl_seconds=30.0, bypass=bypass)
        if cached is not None:
            return _json_response(req, cached)
        data = _query_health_telemetry()
        _cache_set("health", data)
        return _json_response(req, data)
    except Exception as exc:
        logging.exception("Health check failed")
        return _json_response(req, {"status": "error", "error": str(exc)}, status_code=500)


@app.route(route="refresh", methods=["GET", "POST", "OPTIONS"])
def refresh_cache(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        cleared = len(_worker_cache)
        _worker_cache.clear()
        health = _query_health_telemetry()
        _cache_set("health", health)
        return _json_response(
            req,
            {
                "status": "ok",
                "cache_entries_cleared": cleared,
                "generated_at": health["generated_at"],
                "games_count": health["games_count"],
                "board_games_count": health["board_games_count"],
                "video_games_count": health["video_games_count"],
                "podcasts_count": health["podcasts_count"],
                "total_rows": health["total_rows"],
            },
        )
    except Exception as exc:
        logging.exception("Cache refresh failed")
        return _json_response(req, {"status": "error", "error": str(exc)}, status_code=500)


@app.route(route="sync-logs", methods=["GET", "OPTIONS"])
def get_sync_logs(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        limit = max(1, min(100, int(req.params.get("limit") or 25)))
        conn = get_connection(autocommit=True)
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT TOP (?) sync_id, source_name, operation, query_term, records_upserted, duration_ms, notes, executed_at
                FROM dbo.ExternalSyncLog
                ORDER BY sync_id DESC
                """,
                (limit,),
            )
            logs = [
                {
                    "sync_id": int(r.sync_id),
                    "source_name": r.source_name,
                    "operation": r.operation,
                    "query_term": r.query_term,
                    "records_upserted": int(r.records_upserted),
                    "duration_ms": int(r.duration_ms) if r.duration_ms is not None else None,
                    "notes": r.notes,
                    "executed_at": r.executed_at.isoformat() if r.executed_at else None,
                }
                for r in cur.fetchall()
            ]
        finally:
            conn.close()
        return _json_response(req, {"count": len(logs), "logs": logs})
    except Exception as exc:
        logging.exception("Sync logs error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


# ============================================================================
# 2. CATALOG & DB-FIRST READ-THROUGH SEARCH
# ============================================================================
@app.route(route="catalog", methods=["GET", "OPTIONS"])
def get_catalog(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        category = (req.params.get("category") or "video").strip().lower()
        if category not in ("board", "video", "podcast"):
            return _json_response(req, {"error": "category must be 'board', 'video', or 'podcast'"}, status_code=400)
        limit = max(10, min(6000, int(req.params.get("limit") or 6000)))
        bypass = req.params.get("refresh") == "1"
        items = _load_sql_catalog(category, limit=limit, bypass_cache=bypass)
        return _json_response(
            req,
            {
                "category": category,
                "source": "azure_sql",
                "count": len(items),
                "items": items,
            },
            cache_control="public, max-age=60",
        )
    except Exception as exc:
        logging.exception("Catalog load error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


@app.route(route="games/search", methods=["GET", "OPTIONS"])
def search_games(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        category = (req.params.get("category") or "video").strip().lower()
        if category not in ("board", "video", "podcast"):
            return _json_response(req, {"error": "category must be 'board', 'video', or 'podcast'"}, status_code=400)

        q = (req.params.get("q") or "").strip()
        if len(q) < 2:
            return _json_response(req, {"source": "azure_sql", "items": []})

        limit = max(1, min(25, int(req.params.get("limit") or 10)))
        allow_ext = req.params.get("allow_external", "1") != "0"
        force_ext = req.params.get("refresh") == "1"
        norm_q = normalize_title(q)
        q_lower = q.lower()

        search_cache_key = f"search:{category}:{norm_q}:{limit}"
        cached_search = _cache_get(search_cache_key, ttl_seconds=300.0, bypass=force_ext)
        if cached_search is not None:
            return _json_response(req, cached_search, cache_control="public, max-age=60")

        # Fast path 0: Sub-2ms in-worker search index across recommendable catalog (titles, hosts/studios, tags)
        db_items: list[dict[str, Any]] = []
        seen_slugs: set[str] = set()
        warm_cat = _cache_get(f"catalog:{category}:6000", ttl_seconds=300.0)
        if warm_cat is None and category in ("podcast", "board"):
            warm_cat = _load_sql_catalog(category, limit=6000)
        if warm_cat:
            tier0, tier1, tier2 = [], [], []
            for item in warm_cat:
                t_low = item["title"].lower()
                nt = normalize_title(item["title"])
                if nt == norm_q or t_low == q_lower:
                    tier0.append(item)
                elif nt.startswith(norm_q) or t_low.startswith(q_lower) or f" {q_lower}" in t_low:
                    tier1.append(item)
                elif q_lower in t_low or q_lower in (item.get("meta") or "").lower():
                    tier2.append(item)
                if len(tier0) + len(tier1) >= limit:
                    break
            for hit in (tier0 + tier1 + tier2)[:limit]:
                seen_slugs.add(hit["id"])
                db_items.append(hit)

        has_warm_hit = any(normalize_title(x["title"]) == norm_q for x in db_items) or len(db_items) >= 3

        # Step 1: Covering B-tree Index Seek on IX_Game_Category_NormalizedTitle & IX_Game_Category_Studio only when needed
        if not has_warm_hit and (len(db_items) < min(limit, 5) or force_ext):
            conn = get_connection(autocommit=True)
            try:
                cur = conn.cursor()
                if norm_q:
                    cur.execute(
                        """
                        SELECT TOP (?)
                            external_slug, category, title, release_year, meta_line,
                            cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                            bgg_weight, min_players, max_players, play_time_avg,
                            positive_reviews, total_reviews, rating_score, quality_rank,
                            tags_csv, platforms_csv,
                            CASE
                                WHEN normalized_title = ? THEN 0
                                WHEN normalized_title LIKE ? THEN 1
                                WHEN studio_or_designer LIKE ? THEN 2
                                ELSE 3
                            END AS match_tier
                        FROM (
                            SELECT TOP 20
                                external_slug, category, title, normalized_title, studio_or_designer,
                                release_year, meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                                bgg_weight, min_players, max_players, play_time_avg,
                                positive_reviews, total_reviews, rating_score, quality_rank, tags_csv, platforms_csv
                            FROM dbo.Game WITH (NOLOCK)
                            WHERE category = ? AND normalized_title LIKE ?
                            ORDER BY COALESCE(quality_rank, 999999) ASC

                            UNION ALL

                            SELECT TOP 15
                                external_slug, category, title, normalized_title, studio_or_designer,
                                release_year, meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                                bgg_weight, min_players, max_players, play_time_avg,
                                positive_reviews, total_reviews, rating_score, quality_rank, tags_csv, platforms_csv
                            FROM dbo.Game WITH (NOLOCK)
                            WHERE category = ? AND studio_or_designer IS NOT NULL AND studio_or_designer LIKE ?
                            ORDER BY COALESCE(quality_rank, 999999) ASC

                            UNION ALL

                            SELECT TOP 20
                                external_slug, category, title, normalized_title, studio_or_designer,
                                release_year, meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                                bgg_weight, min_players, max_players, play_time_avg,
                                positive_reviews, total_reviews, rating_score, quality_rank, tags_csv, platforms_csv
                            FROM dbo.Game WITH (NOLOCK)
                            WHERE category = ?
                              AND is_recommendable = 1
                              AND quality_rank <= 5000
                              AND normalized_title LIKE ?
                            ORDER BY quality_rank ASC
                        ) AS combined
                        ORDER BY match_tier ASC, COALESCE(quality_rank, 999999) ASC
                        """,
                        (
                            limit * 2,
                            norm_q,
                            f"{norm_q}%",
                            f"{q}%",
                            category,
                            f"{norm_q}%",
                            category,
                            f"{q}%",
                            category,
                            f"%{norm_q}%",
                        ),
                    )
                    for r in cur.fetchall():
                        if r.external_slug not in seen_slugs:
                            g_obj = row_to_catalog_game(r)
                            seen_slugs.add(g_obj["id"])
                            db_items.append(g_obj)
                            if len(db_items) >= limit:
                                break

                has_exact = any(normalize_title(x["title"]) == norm_q for x in db_items)
                if not has_exact and len(db_items) < 3:
                    rem = limit - len(db_items)
                    cur.execute(
                        """
                        SELECT TOP (?)
                            external_slug, category, title, release_year, meta_line,
                            cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                            bgg_weight, min_players, max_players, play_time_avg,
                            positive_reviews, total_reviews, rating_score, quality_rank,
                            tags_csv, platforms_csv
                        FROM dbo.Game WITH (NOLOCK)
                        WHERE category = ?
                          AND (normalized_title LIKE ? OR tags_csv LIKE ?)
                        ORDER BY COALESCE(quality_rank, 999999) ASC
                        """,
                        (rem + 5, category, f"%{norm_q}%" if norm_q else f"%{q}%", f"%{q}%"),
                    )
                    for r in cur.fetchall():
                        if r.external_slug not in seen_slugs:
                            seen_slugs.add(r.external_slug)
                            db_items.append(row_to_catalog_game(r))
                            if len(db_items) >= limit:
                                break
            finally:
                conn.close()

        source_used = "azure_sql"

        # Step 2: Read-through fallback to external APIs ONLY when SQL misses (len>=3) or ?refresh=1!
        if allow_ext and len(q) >= 3 and (len(db_items) == 0 or force_ext):
            t_ext = time.time()
            ext_discovered: list[dict[str, Any]] = []
            ext_provider = ""

            if category == "video":
                igdb_hits = search_igdb_external(q, limit=5)
                steam_hits = search_steam_external(q, limit=4)
                ext_discovered = igdb_hits + steam_hits
                ext_provider = "igdb+steam" if igdb_hits else "steam"
            elif category == "podcast":
                ext_discovered = search_podcast_external(q, limit=6)
                ext_provider = "apple+audible_podcasts"
            else:
                bgg_hits = search_bgg_external(q, limit=6)
                ext_discovered = bgg_hits
                ext_provider = "bgg"

            if ext_discovered:
                ext_ms = int((time.time() - t_ext) * 1000)
                seen_norms = {normalize_title(x["title"]) for x in db_items}
                for p_item in ext_discovered:
                    nt = normalize_title(p_item["title"])
                    if nt and nt not in seen_norms:
                        seen_norms.add(nt)
                        db_items.append(p_item)
                source_used = f"azure_sql+{ext_provider}"

                # Persist newly discovered external items to Azure SQL asynchronously so search response returns immediately!
                def _bg_upsert(items=ext_discovered, prov=ext_provider, term=q, dur=ext_ms):
                    try:
                        upsert_external_games(
                            items,
                            source_name=prov,
                            operation="read_through_search",
                            query_term=term,
                            duration_ms=dur,
                        )
                    except Exception as up_exc:
                        logging.warning("Async read-through SQL upsert warning: %s", up_exc)

                threading.Thread(target=_bg_upsert, daemon=True).start()

        response_payload = {
            "query": q,
            "category": category,
            "source": source_used,
            "count": len(db_items[:limit]),
            "items": db_items[:limit],
        }
        _cache_set(search_cache_key, response_payload)
        return _json_response(req, response_payload, cache_control="public, max-age=60")
    except Exception as exc:
        logging.exception("Search games error")
        return _json_response(req, {"error": str(exc), "items": []}, status_code=500)


@app.route(route="games/{slug}", methods=["GET", "OPTIONS"])
def get_game_by_slug(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    slug = (req.route_params.get("slug") or "").strip()
    if slug.lower() == "search":
        return search_games(req)
    if not slug:
        return _json_response(req, {"error": "Missing game slug"}, status_code=400)

    try:
        conn = get_connection(autocommit=True)
        row = None
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT TOP 1
                    game_id, external_slug, category, title, release_year, studio_or_designer,
                    meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id,
                    bgg_weight, min_players, max_players, play_time_avg,
                    positive_reviews, negative_reviews, total_reviews, rating_score,
                    quality_rank, is_recommendable, primary_source, tags_csv, platforms_csv, updated_at
                FROM dbo.Game
                WHERE external_slug = ?
                """,
                (slug,),
            )
            row = cur.fetchone()
        finally:
            conn.close()

        if row:
            base = row_to_catalog_game(row)
            base.update(
                {
                    "source": "azure_sql",
                    "primarySource": row.primary_source,
                    "studioOrDesigner": row.studio_or_designer,
                    "positiveReviews": row.positive_reviews,
                    "negativeReviews": row.negative_reviews,
                    "totalReviews": row.total_reviews,
                    "ratingScore": float(row.rating_score) if row.rating_score is not None else None,
                    "qualityRank": row.quality_rank,
                    "isRecommendable": bool(row.is_recommendable),
                    "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
                }
            )
            return _json_response(req, base)

        # Read-through fallback if vg-{appid} or pod-{collectionId} was requested directly and not yet in SQL
        m_vg = re.fullmatch(r"vg-(\d+)", slug)
        if m_vg:
            t0 = time.time()
            enriched = fetch_steam_app_enriched(int(m_vg.group(1)))
            if enriched:
                upsert_external_games(
                    [enriched],
                    source_name="steam",
                    operation="read_through_slug",
                    query_term=slug,
                    duration_ms=int((time.time() - t0) * 1000),
                )
                enriched["source"] = "read_through_steam_saved_to_sql"
                return _json_response(req, enriched)

        m_pod = re.fullmatch(r"pod-(\d+)", slug)
        if m_pod:
            t0 = time.time()
            pod = fetch_podcast_by_id(int(m_pod.group(1)))
            if pod:
                upsert_external_games(
                    [pod],
                    source_name="apple_podcasts",
                    operation="read_through_slug",
                    query_term=slug,
                    duration_ms=int((time.time() - t0) * 1000),
                )
                pod["source"] = "read_through_apple_podcasts_saved_to_sql"
                return _json_response(req, pod)

        m_aud = re.fullmatch(r"aud-([A-Za-z0-9]{10})", slug)
        if m_aud:
            t0 = time.time()
            aud_pod = fetch_audible_podcast_by_asin(m_aud.group(1).upper())
            if aud_pod:
                upsert_external_games(
                    [aud_pod],
                    source_name="audible_podcasts",
                    operation="read_through_slug",
                    query_term=slug,
                    duration_ms=int((time.time() - t0) * 1000),
                )
                aud_pod["source"] = "read_through_audible_saved_to_sql"
                return _json_response(req, aud_pod)

        return _json_response(req, {"error": f"Game '{slug}' not found"}, status_code=404)
    except Exception as exc:
        logging.exception("Get game by slug error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


# ============================================================================
# 3. RECOMMENDATIONS & STEAM LIBRARY IMPORT
# ============================================================================
@app.route(route="recommend", methods=["POST", "OPTIONS"])
def post_recommend(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        body = req.get_json()
    except ValueError:
        return _json_response(req, {"error": "Invalid JSON body"}, status_code=400)

    category = str(body.get("category") or "video").strip().lower()
    if category not in ("board", "video", "podcast"):
        return _json_response(req, {"error": "category must be 'board', 'video', or 'podcast'"}, status_code=400)

    liked = body.get("liked") or []
    disliked = body.get("disliked") or []
    excluded = body.get("allShelfItems") or (liked + disliked)
    limit = max(1, min(48, int(body.get("limit") or 12)))
    dampened_tags = body.get("dampenedTags") if isinstance(body.get("dampenedTags"), dict) else None
    shuffle_seed = int(body.get("shuffleSeed") or 0)

    try:
        catalog = _load_sql_catalog(category, limit=6000)
        recs = compute_recommendations(
            liked,
            disliked,
            catalog,
            excluded_items=excluded,
            limit=limit,
            dampened_tags=dampened_tags,
            shuffle_seed=shuffle_seed,
        )
        return _json_response(
            req,
            {
                "category": category,
                "catalog_size": len(catalog),
                "count": len(recs),
                "recommendations": recs,
            },
        )
    except Exception as exc:
        logging.exception("Recommendation error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


@app.route(route="steam/import", methods=["GET", "POST", "OPTIONS"])
def steam_import(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())

    has_server_key = bool(os.environ.get("STEAM_API_KEY", "").strip())
    if req.method == "GET" and req.params.get("status") == "1" and not req.params.get("username"):
        return _json_response(req, {"ok": True, "hasServerApiKey": has_server_key})

    body: dict[str, Any] = {}
    if req.method == "POST":
        try:
            body = req.get_json()
        except ValueError:
            body = {}

    steam_input = str(body.get("steamInput") or body.get("username") or req.params.get("username") or "").strip()
    resync = bool(body.get("resync") or req.params.get("resync") == "1")
    override_key = (req.headers.get("x-steam-api-key") or str(body.get("apiKey") or "")).strip()

    try:
        # Check SQL SteamProfileCache if input is a 17-digit SteamID64 and not resyncing
        if not resync and re.fullmatch(r"\d{17}", steam_input):
            conn = get_connection(autocommit=True)
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT payload_json
                    FROM dbo.SteamProfileCache
                    WHERE steam_id64 = ? AND DATEDIFF(SECOND, cached_at, SYSUTCDATETIME()) < 600
                    """,
                    (steam_input,),
                )
                crow = cur.fetchone()
                if crow and crow.payload_json:
                    cached_payload = json.loads(crow.payload_json)
                    cached_payload["cachedInSql"] = True
                    return _json_response(req, cached_payload)
            finally:
                conn.close()

        status_code, payload = fetch_steam_library(steam_input, override_key=override_key)
        if status_code != 200 or not payload.get("games"):
            return _json_response(req, payload, status_code=status_code)

        games = payload["games"]
        app_ids = [int(g["appId"]) for g in games if g.get("appId")]

        # Enrich owned games directly from Azure SQL dbo.Game first, and read-through fetch top played misses!
        sql_tags_by_appid: dict[int, list[str]] = {}
        if app_ids:
            conn = get_connection(autocommit=True)
            try:
                cur = conn.cursor()
                for start in range(0, len(app_ids), 500):
                    chunk = app_ids[start : start + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    cur.execute(
                        f"SELECT steam_app_id, tags_csv FROM dbo.Game WHERE steam_app_id IN ({placeholders})",
                        chunk,
                    )
                    for r in cur.fetchall():
                        if r.steam_app_id and r.tags_csv:
                            sql_tags_by_appid[int(r.steam_app_id)] = [t for t in r.tags_csv.split("|") if t]
            finally:
                conn.close()

        # Read-through enrich up to 8 top-played (>= 2h) uncatalogued Steam games & save them to Azure SQL!
        missing_played = [
            g for g in games if g["appId"] not in sql_tags_by_appid and g.get("playtimeHours", 0) >= 2.0
        ][:8]
        if missing_played:
            t_rt = time.time()
            newly_fetched = []
            for mg in missing_played:
                enriched = fetch_steam_app_enriched(int(mg["appId"]))
                if enriched:
                    newly_fetched.append(enriched)
                    sql_tags_by_appid[int(mg["appId"])] = enriched["tags"]
            if newly_fetched:
                try:
                    upsert_external_games(
                        newly_fetched,
                        source_name="steam",
                        operation="steam_import_read_through",
                        query_term=payload["profile"]["steamId64"],
                        duration_ms=int((time.time() - t_rt) * 1000),
                    )
                except Exception as exc:
                    logging.warning("Steam import read-through upsert warning: %s", exc)

        for g in games:
            g["tags"] = sql_tags_by_appid.get(int(g["appId"]), [])

        # Save to dbo.SteamProfileCache (10-minute TTL)
        sid = payload["profile"]["steamId64"]
        try:
            conn = get_connection(autocommit=True)
            try:
                cur = conn.cursor()
                payload_str = json.dumps(payload, ensure_ascii=False)
                cur.execute(
                    """
                    MERGE dbo.SteamProfileCache AS tgt
                    USING (SELECT ? AS steam_id64) AS src
                    ON tgt.steam_id64 = src.steam_id64
                    WHEN MATCHED THEN
                        UPDATE SET persona_name = ?, total_games = ?, total_hours = ?, payload_json = ?, cached_at = SYSUTCDATETIME()
                    WHEN NOT MATCHED THEN
                        INSERT (steam_id64, persona_name, total_games, total_hours, payload_json)
                        VALUES (?, ?, ?, ?, ?);
                    """,
                    (
                        sid,
                        payload["profile"]["personaName"][:150],
                        int(payload["totalGames"]),
                        int(payload["totalHours"]),
                        payload_str,
                        sid,
                        payload["profile"]["personaName"][:150],
                        int(payload["totalGames"]),
                        int(payload["totalHours"]),
                        payload_str,
                    ),
                )
            finally:
                conn.close()
        except Exception as cache_exc:
            logging.warning("SteamProfileCache write warning: %s", cache_exc)

        return _json_response(req, payload)
    except Exception as exc:
        logging.exception("Steam import error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


# ============================================================================
# 4. PASSWORDLESS MAGIC-LINK AUTH & CLOUD SHELF / RECOMMENDATIONS SYNC
# ============================================================================
@app.route(route="auth/request-link", methods=["POST", "OPTIONS"])
def auth_request_link(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        body = req.get_json()
    except ValueError:
        return _json_response(req, {"error": "Invalid JSON body"}, status_code=400)

    email = str(body.get("email") or "").strip()
    redirect_path = str(body.get("redirectPath") or "/board-games").strip()
    client_origin = str(body.get("origin") or req.headers.get("Origin") or "").strip()

    try:
        status_code, payload = request_magic_link(email, redirect_path=redirect_path, client_origin=client_origin)
        return _json_response(req, payload, status_code=status_code)
    except Exception as exc:
        logging.exception("Magic link request error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


@app.route(route="auth/verify-link", methods=["POST", "OPTIONS"])
def auth_verify_link(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        body = req.get_json()
    except ValueError:
        return _json_response(req, {"error": "Invalid JSON body"}, status_code=400)

    raw_token = str(body.get("token") or "").strip()
    try:
        status_code, payload = verify_magic_link(raw_token)
        return _json_response(req, payload, status_code=status_code)
    except Exception as exc:
        logging.exception("Magic link verify error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


@app.route(route="user/state", methods=["GET", "POST", "OPTIONS"])
def user_state(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())

    session = verify_session_token(req.headers.get("Authorization"))
    if not session:
        return _json_response(req, {"error": "Unauthorized — valid Bearer token required."}, status_code=401)
    user_id, email = session

    try:
        if req.method == "GET":
            state = load_user_state(user_id)
            return _json_response(req, {"ok": True, "user": {"userId": user_id, "email": email}, "state": state})

        body = req.get_json()
        category = str(body.get("category") or "").strip().lower()
        merge_only = bool(body.get("mergeOnly"))

        if category in ("board", "video", "podcast"):
            items = body.get("items") if isinstance(body.get("items"), list) else []
            recs = body.get("recommendations") if isinstance(body.get("recommendations"), list) else None
            steam_meta = body.get("steamMeta") if isinstance(body.get("steamMeta"), dict) else None
            res = save_user_category_state(
                user_id=user_id,
                category=category,
                items=items,
                recommendations=recs,
                steam_meta=steam_meta,
                merge_only=merge_only,
            )
            return _json_response(req, res)

        # Support saving all categories at once (e.g. initial guest -> account merge on sign-in)
        if isinstance(body.get("boardItems"), list):
            save_user_category_state(
                user_id=user_id,
                category="board",
                items=body["boardItems"],
                recommendations=body.get("boardRecommendations"),
                merge_only=merge_only,
            )
        if isinstance(body.get("videoItems"), list):
            save_user_category_state(
                user_id=user_id,
                category="video",
                items=body["videoItems"],
                recommendations=body.get("videoRecommendations"),
                steam_meta=body.get("steamMeta"),
                merge_only=merge_only,
            )
        if isinstance(body.get("podcastItems"), list):
            save_user_category_state(
                user_id=user_id,
                category="podcast",
                items=body["podcastItems"],
                recommendations=body.get("podcastRecommendations"),
                merge_only=merge_only,
            )
        state = load_user_state(user_id)
        return _json_response(req, {"ok": True, "user": {"userId": user_id, "email": email}, "state": state})
    except Exception as exc:
        logging.exception("User state sync error")
        return _json_response(req, {"error": str(exc)}, status_code=500)


# ============================================================================
# 5. PROTECTED ON-DEMAND SYNC ENDPOINT
# ============================================================================
@app.route(route="sync-catalog", methods=["POST", "OPTIONS"], auth_level=func.AuthLevel.FUNCTION)
def sync_catalog(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    try:
        body = req.get_json()
    except ValueError:
        body = {}

    source = str(body.get("source") or "all").lower()
    query = str(body.get("query") or "RPG").strip()
    t0 = time.time()
    discovered: list[dict[str, Any]] = []

    if source in ("all", "igdb"):
        discovered.extend(search_igdb_external(query, limit=10))
    if source in ("all", "steam"):
        discovered.extend(search_steam_external(query, limit=6))
    if source in ("all", "bgg"):
        discovered.extend(search_bgg_external(query, limit=6))

    persisted = upsert_external_games(
        discovered,
        source_name=source,
        operation="manual_sync_endpoint",
        query_term=query,
        duration_ms=int((time.time() - t0) * 1000),
    )
    _worker_cache.clear()
    return _json_response(
        req,
        {
            "status": "ok",
            "query": query,
            "fetched": len(discovered),
            "processed": len(persisted),
        },
    )


# ============================================================================
# 5. DOCUMENTATION, OPENAPI 3.0 & POSTMAN ENDPOINTS (/api/help, /api/swagger-ui.html)
# ============================================================================
@app.route(route="openapi.json", methods=["GET", "OPTIONS"])
def get_openapi(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    spec = build_openapi_spec(server_origin=_resolve_origin(req))
    return _json_response(req, spec, cache_control="public, max-age=300")


@app.route(route="postman/collection", methods=["GET", "OPTIONS"])
def get_postman_collection(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    col = build_postman_collection(_resolve_origin(req))
    return _json_response(
        req,
        col,
        extra_headers={"Content-Disposition": 'attachment; filename="Nextplay_Game_API.postman_collection.json"'},
    )


@app.route(route="postman/environment", methods=["GET", "OPTIONS"])
def get_postman_environment(req: func.HttpRequest) -> func.HttpResponse:
    if req.method == "OPTIONS":
        return func.HttpResponse(status_code=204, headers=_cors_headers())
    env_obj = build_postman_environment(_resolve_origin(req))
    return _json_response(
        req,
        env_obj,
        extra_headers={"Content-Disposition": 'attachment; filename="Nextplay_Game_API.postman_environment.json"'},
    )


@app.route(route="help", methods=["GET"])
def serve_help_page(req: func.HttpRequest) -> func.HttpResponse:
    html_path = DOCS_DIR / "help.html"
    if not html_path.exists():
        return func.HttpResponse("Help page not found", status_code=404)
    return func.HttpResponse(
        body=html_path.read_text(encoding="utf-8"),
        status_code=200,
        headers=_cors_headers({"Content-Type": "text/html; charset=utf-8"}),
    )


@app.route(route="swagger-ui.html", methods=["GET"])
def serve_swagger_page(req: func.HttpRequest) -> func.HttpResponse:
    html_path = DOCS_DIR / "swagger-ui.html"
    if not html_path.exists():
        return func.HttpResponse("Swagger UI page not found", status_code=404)
    return func.HttpResponse(
        body=html_path.read_text(encoding="utf-8"),
        status_code=200,
        headers=_cors_headers({"Content-Type": "text/html; charset=utf-8"}),
    )
