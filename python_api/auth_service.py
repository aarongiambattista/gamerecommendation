"""
Passwordless Magic-Link Email Authentication & User Shelf/Future-List/Recommendations Sync
Uses Azure Communication Services Email + Azure SQL (gamerecommendations).
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any

from azure.communication.email import EmailClient

from db import get_connection, pick_color

DEFAULT_SWA_ORIGIN = os.environ.get(
    "PUBLIC_SWA_ORIGIN", "https://gamerecs.giambattista.io"
)
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _get_auth_secret() -> bytes:
    sec = os.environ.get("NEXTPLAY_AUTH_SECRET", "").strip()
    if not sec:
        sec = "nextplay-fallback-hmac-key-override-in-appsettings"
    return sec.encode("utf-8")


def create_session_token(user_id: int, email: str, ttl_days: int = 30) -> str:
    payload = {
        "uid": int(user_id),
        "email": email.lower(),
        "exp": int(time.time()) + ttl_days * 86400,
    }
    raw_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    sig = hmac.new(_get_auth_secret(), raw_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw_b64}.{sig}"


def verify_session_token(auth_header: str | None) -> tuple[int, str] | None:
    if not auth_header:
        return None
    token = auth_header.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    parts = token.split(".")
    if len(parts) != 2:
        return None
    raw_b64, sig = parts
    expected_sig = hmac.new(_get_auth_secret(), raw_b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = raw_b64 + "=" * (-len(raw_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return int(payload["uid"]), str(payload["email"])
    except Exception:
        return None


def request_magic_link(email_raw: str, redirect_path: str = "/board-games", client_origin: str = "") -> tuple[int, dict[str, Any]]:
    email = (email_raw or "").strip().lower()
    if not EMAIL_REGEX.fullmatch(email) or len(email) > 254:
        return 400, {"error": "Please enter a valid email address."}

    rp_str = str(redirect_path)
    if rp_str.startswith("/video-games"):
        safe_path = "/video-games"
    elif rp_str.startswith("/podcasts"):
        safe_path = "/podcasts"
    elif rp_str.startswith("/profile"):
        safe_path = "/profile"
    else:
        safe_path = "/board-games"

    origin = DEFAULT_SWA_ORIGIN.rstrip("/")
    if client_origin and (
        "azurestaticapps.net" in client_origin
        or "giambattista.io" in client_origin
        or client_origin.startswith("http://localhost:")
        or client_origin.startswith("http://127.0.0.1:")
    ):
        origin = client_origin.rstrip("/")

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    conn = get_connection(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT COUNT(*)
            FROM dbo.MagicLinkToken
            WHERE email = ? AND created_at > DATEADD(MINUTE, -15, SYSUTCDATETIME())
            """,
            (email,),
        )
        recent_cnt = int(cur.fetchone()[0])
        if recent_cnt >= 6:
            return 429, {"error": "Too many login links requested recently. Please check your inbox or wait a few minutes."}

        cur.execute(
            """
            INSERT INTO dbo.MagicLinkToken (email, token_hash, redirect_path, expires_at)
            VALUES (?, ?, ?, DATEADD(MINUTE, 20, SYSUTCDATETIME()))
            """,
            (email, token_hash, safe_path),
        )
    finally:
        conn.close()

    login_url = f"{origin}{safe_path}?magic_token={raw_token}"

    acs_conn = os.environ.get("ACS_CONNECTION_STRING", "").strip()
    acs_sender = os.environ.get("ACS_SENDER_EMAIL", "").strip()
    if not acs_conn or not acs_sender:
        return 503, {"error": "Email service is not configured on the server yet."}

    email_client = EmailClient.from_connection_string(acs_conn)
    message = {
        "senderAddress": acs_sender,
        "recipients": {"to": [{"address": email}]},
        "content": {
            "subject": "Your Nextplay Login Link",
            "plainText": (
                f"Sign in to Nextplay\n\n"
                f"Click the link below to log in and sync your board games, video games, podcasts, Future List, and recommendations:\n\n"
                f"{login_url}\n\n"
                f"This one-time link expires in 20 minutes. If you didn't request it, you can safely ignore this email."
            ),
            "html": (
                "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;background:#F6F1E7;padding:32px;'>"
                "<div style='max-width:520px;margin:0 auto;background:#FFFDF8;border:1px solid #E3DAC8;border-radius:16px;padding:28px;color:#1F1B16;'>"
                "<h2 style='margin:0 0 12px;font-size:22px;'>Sign in to Nextplay</h2>"
                "<p style='margin:0 0 20px;font-size:15px;line-height:1.5;color:#5C5346;'>"
                "Click the button below to log in seamlessly—no password needed. Your board games, video games, podcasts, Future List, and recommendations will sync across devices."
                "</p>"
                f"<p style='margin:0 0 22px;'><a href='{login_url}' style='display:inline-block;background:#C2410C;color:#FFFFFF;text-decoration:none;font-weight:600;font-size:15px;padding:12px 22px;border-radius:10px;'>Log in to Nextplay</a></p>"
                "<p style='margin:0;font-size:12.5px;color:#5C5346;'>This single-use link expires in 20 minutes. If you didn't request this email, you can ignore it.</p>"
                "</div></div>"
            ),
        },
    }

    poller = email_client.begin_send(message)
    return 200, {
        "ok": True,
        "email": email,
        "operationId": getattr(poller, "id", None),
        "message": f"We emailed a one-time login link to {email}. Check your inbox (and spam folder) to sign in.",
    }


def verify_magic_link(raw_token: str) -> tuple[int, dict[str, Any]]:
    cleaned = (raw_token or "").strip()
    if len(cleaned) < 16:
        return 400, {"error": "Invalid login link token."}

    token_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    conn = get_connection(autocommit=False)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.MagicLinkToken
            SET consumed_at = SYSUTCDATETIME()
            OUTPUT INSERTED.email, INSERTED.redirect_path
            WHERE token_hash = ?
              AND consumed_at IS NULL
              AND expires_at > SYSUTCDATETIME()
            """,
            (token_hash,),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return 401, {"error": "This login link has expired or was already used. Request a fresh link."}

        email = str(row[0]).lower()
        redirect_path = str(row[1] or "/board-games")

        cur.execute("SELECT user_id FROM dbo.AppUser WHERE email = ?", (email,))
        urow = cur.fetchone()
        if urow:
            user_id = int(urow[0])
            cur.execute("UPDATE dbo.AppUser SET last_login_at = SYSUTCDATETIME() WHERE user_id = ?", (user_id,))
        else:
            cur.execute(
                "INSERT INTO dbo.AppUser (email, last_login_at) OUTPUT INSERTED.user_id VALUES (?, SYSUTCDATETIME())",
                (email,),
            )
            user_id = int(cur.fetchone()[0])

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    session_token = create_session_token(user_id, email)
    state = load_user_state(user_id)
    return 200, {
        "ok": True,
        "sessionToken": session_token,
        "redirectPath": redirect_path,
        "user": {"userId": user_id, "email": email},
        "state": state,
    }


def load_user_state(user_id: int) -> dict[str, Any]:
    conn = get_connection(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT email, steam_input, steam_persona, steam_id64, steam_imported_count, steam_total_hours
            FROM dbo.AppUser
            WHERE user_id = ?
            """,
            (user_id,),
        )
        urow = cur.fetchone()
        steam_meta = None
        if urow and urow.steam_input:
            steam_meta = {
                "steamInput": urow.steam_input,
                "personaName": urow.steam_persona or urow.steam_input,
                "steamId64": urow.steam_id64 or "",
                "importedCount": int(urow.steam_imported_count or 0),
                "totalHours": int(urow.steam_total_hours or 0),
                "lastSyncedAt": "",
            }

        cur.execute(
            """
            SELECT
                category, external_slug, title, meta_line, tags_csv, cover_url, tile_color,
                status, source, playtime_hours, steam_app_id, manual_override,
                bgg_weight, min_players, max_players, play_time_avg, rec_note
            FROM dbo.UserShelfItem
            WHERE user_id = ?
            ORDER BY shelf_item_id ASC
            """,
            (user_id,),
        )
        board_items: list[dict[str, Any]] = []
        video_items: list[dict[str, Any]] = []
        podcast_items: list[dict[str, Any]] = []
        for r in cur.fetchall():
            item: dict[str, Any] = {
                "id": r.external_slug,
                "title": r.title,
                "meta": r.meta_line,
                "tags": [t for t in (r.tags_csv or "").split("|") if t],
                "tileColor": r.tile_color or pick_color(r.external_slug),
                "status": r.status,
                "source": r.source,
                "manualOverride": bool(r.manual_override),
            }
            if r.cover_url:
                item["coverUrl"] = r.cover_url
            if r.playtime_hours is not None:
                item["playtimeHours"] = float(r.playtime_hours)
            if r.steam_app_id is not None:
                item["appId"] = int(r.steam_app_id)
            if r.bgg_weight is not None:
                item["bggWeight"] = float(r.bgg_weight)
            if r.min_players is not None:
                item["minPlayers"] = int(r.min_players)
            if r.max_players is not None:
                item["maxPlayers"] = int(r.max_players)
            if r.play_time_avg is not None:
                item["playTimeAvg"] = int(r.play_time_avg)
            if r.rec_note:
                item["recNote"] = r.rec_note

            if r.category == "board":
                board_items.append(item)
            elif r.category == "podcast":
                podcast_items.append(item)
            else:
                video_items.append(item)

        cur.execute(
            "SELECT category, recommendations_json FROM dbo.UserRecommendationSnapshot WHERE user_id = ?",
            (user_id,),
        )
        saved_recs: dict[str, Any] = {"board": [], "video": [], "podcast": []}
        for r in cur.fetchall():
            try:
                saved_recs[r.category] = json.loads(r.recommendations_json)
            except Exception:
                saved_recs[r.category] = []

        return {
            "boardItems": board_items,
            "videoItems": video_items,
            "podcastItems": podcast_items,
            "steamMeta": steam_meta,
            "savedRecommendations": saved_recs,
        }
    finally:
        conn.close()


def save_user_category_state(
    user_id: int,
    category: str,
    items: list[dict[str, Any]],
    recommendations: list[dict[str, Any]] | None = None,
    steam_meta: dict[str, Any] | None = None,
    merge_only: bool = False,
) -> dict[str, Any]:
    conn = get_connection(autocommit=False)
    try:
        cur = conn.cursor()

        if category == "video" and isinstance(steam_meta, dict) and steam_meta.get("steamInput"):
            cur.execute(
                """
                UPDATE dbo.AppUser
                SET steam_input = ?,
                    steam_persona = ?,
                    steam_id64 = ?,
                    steam_imported_count = ?,
                    steam_total_hours = ?
                WHERE user_id = ?
                """,
                (
                    str(steam_meta.get("steamInput"))[:120],
                    str(steam_meta.get("personaName") or "")[:150],
                    str(steam_meta.get("steamId64") or "")[:24],
                    int(steam_meta.get("importedCount") or 0),
                    int(steam_meta.get("totalHours") or 0),
                    user_id,
                ),
            )

        if not merge_only:
            cur.execute(
                "DELETE FROM dbo.UserShelfItem WHERE user_id = ? AND category = ?",
                (user_id, category),
            )

        seen_slugs: set[str] = set()
        if merge_only:
            cur.execute(
                "SELECT external_slug FROM dbo.UserShelfItem WHERE user_id = ? AND category = ?",
                (user_id, category),
            )
            seen_slugs = {str(r[0]).lower() for r in cur.fetchall()}

        rows_to_insert = []
        for item in items:
            slug = str(item.get("id") or "").strip()[:128]
            title = str(item.get("title") or "").strip()[:300]
            status = str(item.get("status") or "liked").strip()
            if not slug or not title or status not in ("liked", "disliked", "interested", "neutral", "barely_played", "removed"):
                continue
            if slug.lower() in seen_slugs:
                continue
            seen_slugs.add(slug.lower())

            tags_csv = "|".join(str(t) for t in (item.get("tags") or [])[:10])[:1000]
            rows_to_insert.append(
                (
                    user_id,
                    category,
                    slug,
                    title,
                    str(item.get("meta") or "")[:300],
                    tags_csv or None,
                    str(item.get("coverUrl"))[:600] if item.get("coverUrl") else None,
                    str(item.get("tileColor") or pick_color(slug))[:16],
                    status,
                    str(item.get("source") or "manual")[:16],
                    float(item["playtimeHours"]) if item.get("playtimeHours") is not None else None,
                    int(item["appId"]) if item.get("appId") else None,
                    1 if item.get("manualOverride", True) else 0,
                    float(item["bggWeight"]) if item.get("bggWeight") is not None else None,
                    int(item["minPlayers"]) if item.get("minPlayers") is not None else None,
                    int(item["maxPlayers"]) if item.get("maxPlayers") is not None else None,
                    int(item["playTimeAvg"]) if item.get("playTimeAvg") is not None else None,
                    str(item.get("recNote"))[:400] if item.get("recNote") else None,
                )
            )

        if rows_to_insert:
            cur.fast_executemany = True
            cur.executemany(
                """
                INSERT INTO dbo.UserShelfItem (
                    user_id, category, external_slug, title, meta_line, tags_csv, cover_url, tile_color,
                    status, source, playtime_hours, steam_app_id, manual_override,
                    bgg_weight, min_players, max_players, play_time_avg, rec_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            cur.fast_executemany = False

        if recommendations is not None:
            rec_json = json.dumps(recommendations[:24], ensure_ascii=False)
            cur.execute(
                """
                MERGE dbo.UserRecommendationSnapshot AS tgt
                USING (SELECT ? AS user_id, ? AS category) AS src
                ON tgt.user_id = src.user_id AND tgt.category = src.category
                WHEN MATCHED THEN
                    UPDATE SET recommendations_json = ?, updated_at = SYSUTCDATETIME()
                WHEN NOT MATCHED THEN
                    INSERT (user_id, category, recommendations_json)
                    VALUES (?, ?, ?);
                """,
                (user_id, category, rec_json, user_id, category, rec_json),
            )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ok": True, "savedItems": len(rows_to_insert)}
