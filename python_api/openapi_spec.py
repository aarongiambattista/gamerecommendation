"""
OpenAPI 3.0.3 specification and Postman v2.1 Collection/Environment builder
for Nextplay Game Intelligence Python Azure Functions API.
"""

from typing import Any


def build_openapi_spec(server_origin: str = "https://nextplay-gamerec-func.azurewebsites.net") -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Nextplay Game Intelligence API",
            "version": "2.0.0",
            "description": (
                "Live Python v2 Azure Functions REST API backed by Azure SQL Database "
                "(`broadmoorweather.database.windows.net / gamerecommendations`).\n\n"
                "### Architecture & Read-Through Caching\n"
                "- **Database-First:** All catalog, search, profile, and recommendation calls query `dbo.Game` in Azure SQL first.\n"
                "- **Automatic Read-Through Fallback:** When `GET /api/games/search` or `GET /api/games/{slug}` misses or has sparse matches in SQL, "
                "the Function App automatically queries **Twitch / IGDB v4**, **Steam Store + SteamSpy**, or **BoardGameGeek XML API2** (when `BGG_API_TOKEN` is set), "
                "persists newly discovered titles, tags, and platforms into `dbo.Game` / `dbo.Tag` / `dbo.GameTag`, and logs the sync in `dbo.ExternalSyncLog`.\n"
                "- **Authentication:** All read, search, recommendation, and public Steam import endpoints are `ANONYMOUS` with CORS (`*`) and transparent `gzip` compression. "
                "`POST /api/sync-catalog` requires an Azure Function key (`x-functions-key`).\n"
                "- **Web App & Docs:** Live at `https://gamerecs.giambattista.io` (`/help` and `/swagger-ui.html`)."
            ),
        },
        "servers": [
            {"url": server_origin, "description": "Primary Python v2 Azure Function App (API Execution Host)"},
        ],
        "externalDocs": {
            "description": "Nextplay API Help Page (gamerecs.giambattista.io/help)",
            "url": "https://gamerecs.giambattista.io/help",
        },
        "tags": [
            {
                "name": "Telemetry & Cache",
                "description": "Live Azure SQL connectivity probes, 11-table row telemetry, sync logs, and worker memory cache invalidation.",
            },
            {
                "name": "Catalog & DB-First Search",
                "description": "Database-first catalog bootstrap, read-through omni-search (SQL -> IGDB / Steam / BGG), and single-entity profiles.",
            },
            {
                "name": "Recommendations & Steam Import",
                "description": "IDF cosine-similarity recommendation engine and public Steam library + playtime importer.",
            },
            {
                "name": "Passwordless Accounts & Cloud Sync",
                "description": "Email magic-link sign-up / login via Azure Communication Services and persistent user shelves, Future List, and recommendations in Azure SQL.",
            },
            {
                "name": "Catalog Ingestion & Tooling",
                "description": "Protected on-demand external scraper sync, OpenAPI 3.0 spec, and Postman collection generators.",
            },
        ],
        "components": {
            "securitySchemes": {
                "BearerSessionAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Session token returned by POST /api/auth/verify-link",
                },
                "FunctionKeyAuth": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "x-functions-key",
                    "description": "Azure Function Key required only for POST /api/sync-catalog",
                }
            },
            "schemas": {
                "CatalogGame": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "example": "vg-646570"},
                        "category": {"type": "string", "enum": ["board", "video", "podcast"]},
                        "title": {"type": "string", "example": "Slay the Spire"},
                        "year": {"type": "integer", "example": 2019},
                        "meta": {"type": "string", "example": "2019 · Mega Crit"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "platforms": {"type": "array", "items": {"type": "string"}},
                        "coverUrl": {"type": "string", "nullable": True},
                        "tileColor": {"type": "string", "example": "#312E81"},
                        "appId": {"type": "integer", "nullable": True},
                        "igdbId": {"type": "integer", "nullable": True},
                        "bggId": {"type": "integer", "nullable": True},
                        "bggWeight": {"type": "number", "nullable": True},
                        "minPlayers": {"type": "integer", "nullable": True},
                        "maxPlayers": {"type": "integer", "nullable": True},
                        "playTimeAvg": {"type": "integer", "nullable": True},
                    },
                },
                "ShelfInputItem": {
                    "type": "object",
                    "required": ["title"],
                    "properties": {
                        "id": {"type": "string", "example": "vg-646570"},
                        "title": {"type": "string", "example": "Slay the Spire"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "source": {"type": "string", "enum": ["manual", "steam"], "default": "manual"},
                        "playtimeHours": {"type": "number", "example": 84.5},
                        "appId": {"type": "integer", "nullable": True},
                    },
                },
            },
        },
        "paths": {
            "/api/health": {
                "get": {
                    "tags": ["Telemetry & Cache"],
                    "operationId": "getHealth",
                    "summary": "Live Azure SQL connectivity probe, 7-table row counts, category breakdown, and active external API provider flags.",
                    "parameters": [
                        {
                            "name": "refresh",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "enum": [0, 1], "default": 0},
                            "description": "Set to 1 to bypass the 30-second worker cache and run a fresh SQL query.",
                        }
                    ],
                    "responses": {
                        "200": {"description": "OK — Live Azure SQL telemetry returned."},
                        "500": {"description": "SQL connection error."},
                    },
                }
            },
            "/api/refresh": {
                "post": {
                    "tags": ["Telemetry & Cache"],
                    "operationId": "postRefreshCache",
                    "summary": "Evicts all short-TTL worker memory caches and verifies live Azure SQL row counts (also accepts GET).",
                    "responses": {"200": {"description": "OK — Worker cache cleared."}},
                }
            },
            "/api/sync-logs": {
                "get": {
                    "tags": ["Telemetry & Cache"],
                    "operationId": "getSyncLogs",
                    "summary": "Returns recent bulk ETL and live read-through API cache upsert events from dbo.ExternalSyncLog.",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "default": 25},
                            "description": "Maximum log entries to return (1–100).",
                        }
                    ],
                    "responses": {"200": {"description": "OK — Sync audit rows returned."}},
                }
            },
            "/api/catalog": {
                "get": {
                    "tags": ["Catalog & DB-First Search"],
                    "operationId": "getCatalog",
                    "summary": "Loads the quality-ranked board or video game recommendation catalog from Azure SQL dbo.Game (gzipped + cached).",
                    "parameters": [
                        {
                            "name": "category",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "enum": ["board", "video", "podcast"], "default": "video"},
                            "description": "Target game tab ('board' or 'video').",
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "default": 4000},
                            "description": "Maximum games to return (10–6000).",
                        },
                        {
                            "name": "refresh",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "enum": [0, 1], "default": 0},
                            "description": "Set to 1 to bypass worker cache.",
                        },
                    ],
                    "responses": {"200": {"description": "OK — Catalog array returned from Azure SQL."}},
                }
            },
            "/api/games/search": {
                "get": {
                    "tags": ["Catalog & DB-First Search"],
                    "operationId": "searchGames",
                    "summary": "DB-first type-ahead search across dbo.Game; automatically falls back to Twitch/IGDB, Steam/SteamSpy, or BGG API on sparse matches and caches new games into SQL.",
                    "parameters": [
                        {
                            "name": "category",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "enum": ["board", "video", "podcast"], "default": "video"},
                            "description": "Category to search ('board' or 'video').",
                        },
                        {
                            "name": "q",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "example": "Chrono Trigger"},
                            "description": "Title or mechanic/genre search query (min 2 chars).",
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "default": 10},
                            "description": "Maximum results (1–25).",
                        },
                        {
                            "name": "allow_external",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "enum": [0, 1], "default": 1},
                            "description": "1 (default) enables live IGDB/Steam/BGG read-through fallback when SQL has < 5 matches.",
                        },
                    ],
                    "responses": {"200": {"description": "OK — Search results with source attribution."}},
                }
            },
            "/api/games/{slug}": {
                "get": {
                    "tags": ["Catalog & DB-First Search"],
                    "operationId": "getGameBySlug",
                    "summary": "Returns full game metadata, normalized tags, platforms, and review metrics from Azure SQL (with Steam read-through on vg-{appid} cache miss).",
                    "parameters": [
                        {
                            "name": "slug",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "example": "vg-646570"},
                            "description": "Game external_slug (e.g. vg-646570, bgg-266192, igdb-1025).",
                        }
                    ],
                    "responses": {
                        "200": {"description": "OK — Detailed game record."},
                        "404": {"description": "Game not found in SQL or external providers."},
                    },
                }
            },
            "/api/recommend": {
                "post": {
                    "tags": ["Recommendations & Steam Import"],
                    "operationId": "postRecommend",
                    "summary": "Computes IDF-weighted cosine-similarity recommendations directly against the Azure SQL catalog given liked and disliked shelf items.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["category", "liked"],
                                    "properties": {
                                        "category": {"type": "string", "enum": ["board", "video", "podcast"], "example": "video"},
                                        "liked": {
                                            "type": "array",
                                            "items": {"$ref": "#/components/schemas/ShelfInputItem"},
                                        },
                                        "disliked": {
                                            "type": "array",
                                            "items": {"$ref": "#/components/schemas/ShelfInputItem"},
                                        },
                                        "dampenedTags": {
                                            "type": "object",
                                            "additionalProperties": {"type": "number"},
                                            "description": "Optional genre/tag penalty counts from 'Less like this'.",
                                        },
                                        "shuffleSeed": {
                                            "type": "integer",
                                            "default": 0,
                                            "description": "Optional variety shuffle seed.",
                                        },
                                        "limit": {"type": "integer", "default": 12},
                                    },
                                },
                                "example": {
                                    "category": "video",
                                    "liked": [
                                        {"id": "vg-646570", "title": "Slay the Spire", "source": "steam", "playtimeHours": 120},
                                        {"id": "vg-2379780", "title": "Balatro", "source": "manual"},
                                    ],
                                    "disliked": [{"id": "vg-730", "title": "Counter-Strike 2"}],
                                    "limit": 8,
                                },
                            }
                        },
                    },
                    "responses": {"200": {"description": "OK — Ranked recommendations with FitLabels and reasons."}},
                }
            },
            "/api/steam/import": {
                "post": {
                    "tags": ["Recommendations & Steam Import"],
                    "operationId": "postSteamImport",
                    "summary": "Resolves a public Steam username/URL/SteamID64, checks dbo.SteamProfileCache, pulls owned games & playtime, and read-through enriches uncatalogued games into Azure SQL.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["steamInput"],
                                    "properties": {
                                        "steamInput": {"type": "string", "example": "robinwalker"},
                                        "resync": {"type": "boolean", "default": False},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "OK — Normalized Steam library + enriched SQL tags."},
                        "403": {"description": "Profile or game details set to private/friends-only."},
                        "404": {"description": "Steam profile not found."},
                    },
                },
                "get": {
                    "tags": ["Recommendations & Steam Import"],
                    "operationId": "getSteamStatus",
                    "summary": "Checks whether server-side STEAM_API_KEY is configured (`?status=1`) or imports by `?username=`.",
                    "parameters": [
                        {
                            "name": "status",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "enum": [0, 1], "default": 1},
                        },
                        {
                            "name": "username",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string"},
                        },
                    ],
                    "responses": {"200": {"description": "OK — Status or library payload."}},
                },
            },
            "/api/auth/request-link": {
                "post": {
                    "tags": ["Passwordless Accounts & Cloud Sync"],
                    "operationId": "postAuthRequestLink",
                    "summary": "Sends a single-use passwordless Magic Login Link email via Azure Communication Services.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["email"],
                                    "properties": {
                                        "email": {"type": "string", "format": "email", "example": "reader@example.com"},
                                        "redirectPath": {"type": "string", "default": "/board-games"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "OK — Magic login link sent."}},
                }
            },
            "/api/auth/verify-link": {
                "post": {
                    "tags": ["Passwordless Accounts & Cloud Sync"],
                    "operationId": "postAuthVerifyLink",
                    "summary": "Consumes a single-use magic_token, creates/loads dbo.AppUser, and returns a 30-day Bearer session token plus saved cloud state.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["token"],
                                    "properties": {"token": {"type": "string"}},
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "OK — Session token and user state returned."}},
                }
            },
            "/api/user/state": {
                "get": {
                    "tags": ["Passwordless Accounts & Cloud Sync"],
                    "operationId": "getUserState",
                    "summary": "Loads the authenticated user's saved Board Games shelf, Video Games shelf, Future List (Interested In), and saved Recommendations from Azure SQL.",
                    "security": [{"BearerSessionAuth": []}],
                    "responses": {"200": {"description": "OK — Cloud user state returned."}, "401": {"description": "Unauthorized."}},
                },
                "post": {
                    "tags": ["Passwordless Accounts & Cloud Sync"],
                    "operationId": "postUserState",
                    "summary": "Persists the authenticated user's shelf items, Future List, Steam sync metadata, and latest recommendations snapshot into Azure SQL.",
                    "security": [{"BearerSessionAuth": []}],
                    "responses": {"200": {"description": "OK — State persisted to Azure SQL."}, "401": {"description": "Unauthorized."}},
                },
            },
            "/api/sync-catalog": {
                "post": {
                    "tags": ["Catalog Ingestion & Tooling"],
                    "operationId": "postSyncCatalog",
                    "summary": "Protected admin endpoint (requires x-functions-key) that scrapes trending Steam & top-rated IGDB releases and upserts new entries into Azure SQL.",
                    "security": [{"FunctionKeyAuth": []}],
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "source": {"type": "string", "enum": ["all", "igdb", "steam"], "default": "all"},
                                        "query": {"type": "string", "example": "Metroid"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "OK — Sync completed and logged to dbo.ExternalSyncLog."},
                        "401": {"description": "Missing or invalid x-functions-key."},
                    },
                }
            },
            "/api/openapi.json": {
                "get": {
                    "tags": ["Catalog Ingestion & Tooling"],
                    "operationId": "getOpenApiSpec",
                    "summary": "Returns this OpenAPI 3.0.3 JSON specification.",
                    "responses": {"200": {"description": "OK — OpenAPI 3.0 JSON."}},
                }
            },
        },
    }


def build_postman_collection(server_origin: str) -> dict[str, Any]:
    return {
        "info": {
            "name": "Nextplay Game Intelligence API",
            "description": "Complete Postman v2.1 Collection for the Python Azure Functions + Azure SQL (broadmoorweather / gamerecommendations) API.",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "variable": [
            {"key": "baseUrl", "value": server_origin, "type": "string"},
            {"key": "category", "value": "video", "type": "string"},
            {"key": "gameSlug", "value": "vg-646570", "type": "string"},
            {"key": "searchQuery", "value": "Zelda", "type": "string"},
            {"key": "functionKey", "value": "", "type": "string"},
        ],
        "item": [
            {
                "name": "Telemetry & Cache",
                "item": [
                    {
                        "name": "GET /api/health",
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/health"},
                    },
                    {
                        "name": "POST /api/refresh",
                        "request": {"method": "POST", "url": "{{baseUrl}}/api/refresh"},
                    },
                    {
                        "name": "GET /api/sync-logs",
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/sync-logs?limit=20"},
                    },
                ],
            },
            {
                "name": "Catalog & DB-First Search",
                "item": [
                    {
                        "name": "GET /api/catalog",
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/catalog?category={{category}}&limit=100"},
                    },
                    {
                        "name": "GET /api/games/search",
                        "request": {
                            "method": "GET",
                            "url": "{{baseUrl}}/api/games/search?category={{category}}&q={{searchQuery}}&limit=10",
                        },
                    },
                    {
                        "name": "GET /api/games/{slug}",
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/games/{{gameSlug}}"},
                    },
                ],
            },
            {
                "name": "Recommendations & Steam Import",
                "item": [
                    {
                        "name": "POST /api/recommend",
                        "request": {
                            "method": "POST",
                            "header": [{"key": "Content-Type", "value": "application/json"}],
                            "url": "{{baseUrl}}/api/recommend",
                            "body": {
                                "mode": "raw",
                                "raw": '{\n  "category": "video",\n  "liked": [\n    {"id": "vg-646570", "title": "Slay the Spire", "source": "steam", "playtimeHours": 120},\n    {"id": "vg-2379780", "title": "Balatro", "source": "manual"}\n  ],\n  "disliked": [{"id": "vg-730", "title": "Counter-Strike 2"}],\n  "limit": 8\n}',
                            },
                        },
                    },
                    {
                        "name": "GET /api/steam/import?status=1",
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/steam/import?status=1"},
                    },
                ],
            },
        ],
    }


def build_postman_environment(server_origin: str) -> dict[str, Any]:
    return {
        "name": "Nextplay Game Intelligence API — Production & SWA",
        "values": [
            {"key": "baseUrl", "value": server_origin, "enabled": True, "type": "default"},
            {
                "key": "swaUrl",
                "value": "https://gamerecs.giambattista.io",
                "enabled": True,
                "type": "default",
            },
            {"key": "category", "value": "video", "enabled": True, "type": "default"},
            {"key": "gameSlug", "value": "vg-646570", "enabled": True, "type": "default"},
            {"key": "searchQuery", "value": "Zelda", "enabled": True, "type": "default"},
            {"key": "functionKey", "value": "", "enabled": True, "type": "secret"},
        ],
        "_postman_variable_scope": "environment",
    }
