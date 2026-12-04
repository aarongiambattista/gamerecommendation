"""
Azure SQL Database helper for Nextplay Python Function API.
Connects passwordlessly using Entra ID Managed Identity (or AzureCliCredential locally)
against broadmoorweather.database.windows.net / gamerecommendations.
"""

import os
import re
import struct
import threading
import time
from typing import Any

import pyodbc
from azure.identity import AzureCliCredential, ManagedIdentityCredential

SQL_SERVER = os.environ.get("SQL_SERVER", "broadmoorweather.database.windows.net")
SQL_DATABASE = os.environ.get("SQL_DATABASE", "gamerecommendations")
SQL_COPT_SS_ACCESS_TOKEN = 1256
TOKEN_SCOPE = "https://database.windows.net/.default"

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

_token_lock = threading.Lock()
_cached_token_struct: bytes | None = None
_cached_token_expiry: float = 0.0
_credential = None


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


def _get_token_struct() -> bytes:
    global _cached_token_struct, _cached_token_expiry, _credential
    now = time.time()
    if _cached_token_struct and now < (_cached_token_expiry - 300):
        return _cached_token_struct

    with _token_lock:
        now = time.time()
        if _cached_token_struct and now < (_cached_token_expiry - 300):
            return _cached_token_struct

        if _credential is None:
            is_azure = bool(os.environ.get("WEBSITE_SITE_NAME") or os.environ.get("IDENTITY_ENDPOINT"))
            client_id = os.environ.get("AZURE_CLIENT_ID")
            if is_azure:
                _credential = (
                    ManagedIdentityCredential(client_id=client_id)
                    if client_id
                    else ManagedIdentityCredential()
                )
            else:
                _credential = AzureCliCredential()

        tok = _credential.get_token(TOKEN_SCOPE)
        raw_bytes = tok.token.encode("utf-16-le")
        _cached_token_struct = struct.pack(f"<I{len(raw_bytes)}s", len(raw_bytes), raw_bytes)
        _cached_token_expiry = float(tok.expires_on)
        return _cached_token_struct


def get_connection(autocommit: bool = True) -> pyodbc.Connection:
    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server=tcp:{SQL_SERVER},1433;"
        f"Database={SQL_DATABASE};"
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=20;"
    )
    return pyodbc.connect(
        conn_str,
        attrs_before={SQL_COPT_SS_ACCESS_TOKEN: _get_token_struct()},
        autocommit=autocommit,
    )


def row_to_catalog_game(row: Any) -> dict[str, Any]:
    tags_raw = row.tags_csv or ""
    tags = [t for t in tags_raw.split("|") if t]
    out: dict[str, Any] = {
        "id": row.external_slug,
        "category": row.category,
        "title": row.title,
        "year": int(row.release_year or 0),
        "meta": row.meta_line,
        "tags": tags,
        "tileColor": row.tile_color or pick_color(row.external_slug),
    }
    if row.cover_url:
        out["coverUrl"] = row.cover_url
    if row.steam_app_id is not None:
        out["appId"] = int(row.steam_app_id)
    if row.igdb_id is not None:
        out["igdbId"] = int(row.igdb_id)
    if row.bgg_id is not None:
        out["bggId"] = int(row.bgg_id)
    if row.bgg_weight is not None:
        out["bggWeight"] = float(row.bgg_weight)
    if row.min_players is not None:
        out["minPlayers"] = int(row.min_players)
    if row.max_players is not None:
        out["maxPlayers"] = int(row.max_players)
    if row.play_time_avg is not None:
        out["playTimeAvg"] = int(row.play_time_avg)
    if row.platforms_csv:
        out["platforms"] = [p.strip() for p in row.platforms_csv.split(",") if p.strip()]
    r_score = getattr(row, "rating_score", None)
    if r_score is not None:
        out["ratingScore"] = float(r_score)
    t_revs = getattr(row, "total_reviews", None)
    if t_revs is not None:
        out["totalReviews"] = int(t_revs)
    p_revs = getattr(row, "positive_reviews", None)
    if p_revs is not None:
        out["positiveReviews"] = int(p_revs)
    q_rank = getattr(row, "quality_rank", None)
    if q_rank is not None:
        out["qualityRank"] = int(q_rank)
    return out


def upsert_external_games(
    games: list[dict[str, Any]],
    source_name: str,
    operation: str,
    query_term: str | None = None,
    duration_ms: int | None = None,
) -> list[dict[str, Any]]:
    """
    Upserts newly discovered external API games (Steam, IGDB, or BGG) into dbo.Game,
    dbo.Tag, dbo.GameTag, dbo.Platform, dbo.GamePlatform, and logs to dbo.ExternalSyncLog.
    """
    if not games:
        return []

    persisted: list[dict[str, Any]] = []
    conn = get_connection(autocommit=False)
    try:
        cur = conn.cursor()
        upserted_count = 0

        for g in games:
            slug = str(g["id"])[:128]
            category = str(g["category"])
            title = str(g["title"])[:300]
            norm_title = normalize_title(title)
            if not norm_title:
                continue

            tags: list[str] = [str(t).strip()[:120] for t in (g.get("tags") or []) if str(t).strip()][:10]
            platforms: list[str] = [str(p).strip()[:64] for p in (g.get("platforms") or []) if str(p).strip()][:6]
            tags_csv = "|".join(tags)[:1000]
            plats_csv = ", ".join(platforms)[:300]
            tile_color = g.get("tileColor") or pick_color(slug)
            steam_app_id = int(g["appId"]) if g.get("appId") else None
            igdb_id = int(g["igdbId"]) if g.get("igdbId") else None
            bgg_id = int(g["bggId"]) if g.get("bggId") else None
            is_rec = 1 if g.get("isRecommendable", len(tags) >= 2) else 0

            # Check if game already exists by slug, steam_app_id, or category+normalized_title
            cur.execute(
                """
                SELECT TOP 1 game_id, external_slug, tags_csv, cover_url
                FROM dbo.Game
                WHERE external_slug = ?
                   OR (steam_app_id IS NOT NULL AND steam_app_id = ?)
                   OR (category = ? AND normalized_title = ?)
                """,
                (slug, steam_app_id, category, norm_title),
            )
            existing = cur.fetchone()

            if existing:
                game_id = int(existing.game_id)
                slug = existing.external_slug
                # Enrich tags_csv / cover_url / external IDs if previously missing
                new_tags_csv = existing.tags_csv if (existing.tags_csv and len(existing.tags_csv) >= len(tags_csv)) else tags_csv
                new_cover = existing.cover_url or g.get("coverUrl")
                cur.execute(
                    """
                    UPDATE dbo.Game
                    SET tags_csv = ?,
                        cover_url = ?,
                        igdb_id = COALESCE(igdb_id, ?),
                        bgg_id = COALESCE(bgg_id, ?),
                        updated_at = SYSUTCDATETIME()
                    WHERE game_id = ?
                    """,
                    (new_tags_csv, new_cover, igdb_id, bgg_id, game_id),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO dbo.Game (
                        external_slug, category, title, normalized_title, release_year,
                        studio_or_designer, meta_line, cover_url, tile_color,
                        steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg,
                        positive_reviews, negative_reviews, total_reviews, rating_score, quality_rank,
                        is_recommendable, primary_source, tags_csv, platforms_csv
                    )
                    OUTPUT INSERTED.game_id
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        slug,
                        category,
                        title,
                        norm_title,
                        g.get("year") or None,
                        g.get("studio") or None,
                        str(
                            g.get("meta")
                            or (
                                "Board game"
                                if category == "board"
                                else ("Podcast" if category == "podcast" else "Video game")
                            )
                        )[:300],
                        g.get("coverUrl"),
                        tile_color,
                        steam_app_id,
                        igdb_id,
                        bgg_id,
                        g.get("bggWeight"),
                        g.get("minPlayers"),
                        g.get("maxPlayers"),
                        g.get("playTimeAvg"),
                        g.get("positiveReviews"),
                        g.get("negativeReviews"),
                        g.get("totalReviews"),
                        g.get("ratingScore"),
                        9999,
                        is_rec,
                        source_name,
                        tags_csv,
                        plats_csv or None,
                    ),
                )
                game_id = int(cur.fetchone()[0])
                upserted_count += 1

            # Sync normalized Tag & GameTag rows
            for rank_idx, tname in enumerate(tags, start=1):
                cur.execute("SELECT tag_id FROM dbo.Tag WHERE tag_name = ?", (tname,))
                trow = cur.fetchone()
                if trow:
                    tag_id = int(trow[0])
                else:
                    cur.execute(
                        "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group) OUTPUT INSERTED.tag_id VALUES (?, ?, 'read_through')",
                        (tname, canonical_tag_key(tname)),
                    )
                    tag_id = int(cur.fetchone()[0])

                cur.execute(
                    """
                    IF NOT EXISTS (SELECT 1 FROM dbo.GameTag WHERE game_id = ? AND tag_id = ?)
                        INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank) VALUES (?, ?, ?)
                    """,
                    (game_id, tag_id, game_id, tag_id, rank_idx),
                )

            for pcode in platforms:
                cur.execute("SELECT platform_id FROM dbo.Platform WHERE platform_code = ?", (pcode,))
                prow = cur.fetchone()
                if prow:
                    plat_id = int(prow[0])
                else:
                    cur.execute(
                        "INSERT INTO dbo.Platform (platform_code, platform_name) OUTPUT INSERTED.platform_id VALUES (?, ?)",
                        (pcode, pcode),
                    )
                    plat_id = int(cur.fetchone()[0])

                cur.execute(
                    """
                    IF NOT EXISTS (SELECT 1 FROM dbo.GamePlatform WHERE game_id = ? AND platform_id = ?)
                        INSERT INTO dbo.GamePlatform (game_id, platform_id) VALUES (?, ?)
                    """,
                    (game_id, plat_id, game_id, plat_id),
                )

            out_item = dict(g)
            out_item["id"] = slug
            out_item["tileColor"] = tile_color
            persisted.append(out_item)

        if upserted_count > 0:
            cur.execute(
                """
                INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
                VALUES (?, ?, ?, ?, ?, 'Read-through API cache upsert')
                """,
                (source_name, operation, (query_term or "")[:200], upserted_count, duration_ms),
            )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return persisted
