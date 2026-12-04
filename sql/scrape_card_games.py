"""
Card Games Scraper & Azure SQL Loader for Nextplay (Board Games Section)
Combines:
  1. Live Wikidata SPARQL scrape for Card Games, TCGs/CCGs, Trick-Taking, Climbing/Shedding & Traditional Card Games
  2. Curated 2022–2026 modern card game hits & traditional standard-deck classics
  3. Deep BGG Card Game extraction from bgg_details.csv / bgg_ratings.csv / bgg_weights.csv
  4. Enriches existing dbo.Game ('board') card games with 'Card Game' + specific subgenre tags
  5. Bulk-loads new card games via SQL Server OPENJSON into broadmoorweather / gamerecommendations
"""

import csv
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

CLEAN_MECH_MAP = {
    "Cooperative Game": "Cooperative",
    "Deck, Bag, and Pool Building": "Deck Building",
    "Area Majority / Influence": "Area Control",
    "Area Control / Area Influence": "Area Control",
    "Network and Route Building": "Network Building",
    "Variable Player Powers": "Asymmetric Powers",
    "Closed Drafting": "Card Drafting",
    "Trick-taking": "Trick-Taking",
    "Ladder Climbing": "Climbing & Shedding",
    "Melding and Splaying": "Rummy & Meld-Making",
    "Solo / Solitaire Game": "Solo Friendly",
    "Hidden Roles": "Social Deduction",
    "Campaign / Battle Card Driven": "Campaign",
    "Legacy Game": "Campaign",
    "Paper-and-Pencil": "Roll & Write",
    "Auction/Bidding": "Auction / Bidding",
    "Simultaneous Action Selection": "Simultaneous Action",
}

# Modern 2022–2026 card game hits, TCGs/LCGs, and timeless traditional card games
CURATED_CARD_GAMES: list[dict] = [
    {"slug": "cg-magic-the-gathering", "title": "Magic: The Gathering", "year": 1993, "designer": "Richard Garfield", "min_p": 2, "max_p": 4, "time": 30, "weight": 3.2, "rating": 82.5, "reviews": 42000, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Hand Management", "Fantasy"]},
    {"slug": "cg-disney-lorcana", "title": "Disney Lorcana", "year": 2023, "designer": "Ryan Miller & Steve Warner", "min_p": 2, "max_p": 4, "time": 30, "weight": 2.3, "rating": 79.5, "reviews": 6500, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Hand Management", "Two-Player Duel"]},
    {"slug": "cg-star-wars-unlimited", "title": "Star Wars: Unlimited", "year": 2024, "designer": "Danny Schaefer", "min_p": 2, "max_p": 4, "time": 25, "weight": 2.4, "rating": 83.4, "reviews": 5200, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Hand Management", "Science Fiction"]},
    {"slug": "cg-pokemon-tcg", "title": "Pokémon Trading Card Game", "year": 1996, "designer": "Tsunekazu Ishihara", "min_p": 2, "max_p": 2, "time": 25, "weight": 2.2, "rating": 75.0, "reviews": 18000, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Set Collection"]},
    {"slug": "cg-yugioh-tcg", "title": "Yu-Gi-Oh! Trading Card Game", "year": 1999, "designer": "Kazuki Takahashi", "min_p": 2, "max_p": 2, "time": 25, "weight": 2.9, "rating": 73.5, "reviews": 15000, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Hand Management"]},
    {"slug": "cg-flesh-and-blood", "title": "Flesh and Blood", "year": 2019, "designer": "James White", "min_p": 2, "max_p": 4, "time": 35, "weight": 3.4, "rating": 81.2, "reviews": 4800, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Hand Management", "Fantasy"]},
    {"slug": "cg-one-piece-card-game", "title": "One Piece Card Game", "year": 2022, "designer": "Bandai", "min_p": 2, "max_p": 2, "time": 25, "weight": 2.4, "rating": 80.5, "reviews": 3200, "tags": ["Card Game", "TCG / Collectible Card Game", "Deck Construction", "Two-Player Duel", "Hand Management"]},
    {"slug": "cg-altered-tcg", "title": "Altered", "year": 2024, "designer": "Régis Bonnessée", "min_p": 2, "max_p": 4, "time": 25, "weight": 2.3, "rating": 78.2, "reviews": 2900, "tags": ["Card Game", "TCG / Collectible Card Game", "Two-Player Duel", "Hand Management"]},
    {"slug": "cg-sorcery-contested-realm", "title": "Sorcery: Contested Realm", "year": 2023, "designer": "Erik Olofsson", "min_p": 2, "max_p": 2, "time": 45, "weight": 3.3, "rating": 83.0, "reviews": 1800, "tags": ["Card Game", "TCG / Collectible Card Game", "Tactical Movement", "Two-Player Duel", "Fantasy"]},
    {"slug": "cg-marvel-champions", "title": "Marvel Champions: The Card Game", "year": 2019, "designer": "Michael Boggs & Nate French", "min_p": 1, "max_p": 4, "time": 60, "weight": 2.9, "rating": 81.8, "reviews": 22000, "tags": ["Card Game", "Living Card Game (LCG)", "Cooperative", "Hand Management", "Solo Friendly", "Asymmetric Powers"]},
    {"slug": "cg-arkham-horror-lcg", "title": "Arkham Horror: The Card Game", "year": 2016, "designer": "Nate French & MJ Newman", "min_p": 1, "max_p": 4, "time": 90, "weight": 3.5, "rating": 81.6, "reviews": 44000, "tags": ["Card Game", "Living Card Game (LCG)", "Cooperative", "Campaign", "Hand Management", "Solo Friendly"]},
    {"slug": "cg-lotr-lcg", "title": "The Lord of the Rings: The Card Game", "year": 2011, "designer": "Nate French", "min_p": 1, "max_p": 4, "time": 60, "weight": 3.2, "rating": 78.5, "reviews": 19000, "tags": ["Card Game", "Living Card Game (LCG)", "Cooperative", "Hand Management", "Solo Friendly", "Fantasy"]},
    {"slug": "cg-android-netrunner", "title": "Android: Netrunner", "year": 2012, "designer": "Richard Garfield & Lukas Litzsinger", "min_p": 2, "max_p": 2, "time": 45, "weight": 3.4, "rating": 79.8, "reviews": 29000, "tags": ["Card Game", "Living Card Game (LCG)", "Two-Player Duel", "Bluffing", "Asymmetric Powers", "Science Fiction"]},
    {"slug": "cg-scout", "title": "SCOUT", "year": 2019, "designer": "Kei Kajino", "min_p": 2, "max_p": 5, "time": 20, "weight": 1.4, "rating": 78.6, "reviews": 24000, "tags": ["Card Game", "Climbing & Shedding", "Hand Management", "Small-Box Card Game"]},
    {"slug": "cg-sea-salt-and-paper", "title": "Sea Salt & Paper", "year": 2022, "designer": "Bruno Cathala & Théo Rivière", "min_p": 2, "max_p": 4, "time": 30, "weight": 1.4, "rating": 76.2, "reviews": 18000, "tags": ["Card Game", "Set Collection", "Push Your Luck", "Hand Management", "Small-Box Card Game"]},
    {"slug": "cg-forest-shuffle", "title": "Forest Shuffle", "year": 2023, "designer": "Kosch", "min_p": 2, "max_p": 5, "time": 60, "weight": 2.1, "rating": 78.8, "reviews": 14000, "tags": ["Card Game", "Tableau Building", "Hand Management", "Set Collection", "Nature"]},
    {"slug": "cg-faraway", "title": "Faraway", "year": 2023, "designer": "Johannes Goupy & Corentin Lebrat", "min_p": 2, "max_p": 6, "time": 25, "weight": 1.7, "rating": 77.2, "reviews": 11000, "tags": ["Card Game", "Card Drafting", "Hand Management", "Tableau Building", "Small-Box Card Game"]},
    {"slug": "cg-vale-of-eternity", "title": "The Vale of Eternity", "year": 2023, "designer": "Eric Hong", "min_p": 2, "max_p": 4, "time": 40, "weight": 2.0, "rating": 77.5, "reviews": 7500, "tags": ["Card Game", "Card Drafting", "Engine Building", "Tableau Building", "Fantasy"]},
    {"slug": "cg-trio", "title": "Trio", "year": 2021, "designer": "Kaya Miyano", "min_p": 3, "max_p": 6, "time": 15, "weight": 1.1, "rating": 75.8, "reviews": 9000, "tags": ["Card Game", "Set Collection", "Deduction", "Party Game", "Small-Box Card Game"]},
    {"slug": "cg-cat-in-the-box", "title": "Cat in the Box: Deluxe Edition", "year": 2022, "designer": "Muneyuki Yokouchi", "min_p": 2, "max_p": 5, "time": 35, "weight": 2.0, "rating": 77.0, "reviews": 13000, "tags": ["Card Game", "Trick-Taking", "Hand Management", "Small-Box Card Game"]},
    {"slug": "cg-radlands", "title": "Radlands", "year": 2021, "designer": "Daniel Piechnick", "min_p": 2, "max_p": 2, "time": 30, "weight": 2.2, "rating": 79.4, "reviews": 14000, "tags": ["Card Game", "Two-Player Duel", "Hand Management", "Tableau Building", "Small-Box Card Game"]},
    {"slug": "cg-mindbug", "title": "Mindbug: First Contact", "year": 2022, "designer": "Richard Garfield & Skaff Elias", "min_p": 2, "max_p": 2, "time": 20, "weight": 1.8, "rating": 77.1, "reviews": 9500, "tags": ["Card Game", "Two-Player Duel", "Hand Management", "Bluffing", "Small-Box Card Game"]},
    {"slug": "cg-regicide", "title": "Regicide", "year": 2020, "designer": "Paul Abrahams, Luke Badger & Andy Richdale", "min_p": 1, "max_p": 4, "time": 25, "weight": 2.0, "rating": 78.4, "reviews": 8200, "tags": ["Card Game", "Cooperative", "Traditional Card Game", "Hand Management", "Solo Friendly", "Small-Box Card Game"]},
    {"slug": "cg-flip-7", "title": "Flip 7", "year": 2024, "designer": "Eric Olsen", "min_p": 3, "max_p": 18, "time": 20, "weight": 1.1, "rating": 76.5, "reviews": 4500, "tags": ["Card Game", "Push Your Luck", "Party Game", "Small-Box Card Game"]},
    {"slug": "cg-the-gang", "title": "The Gang", "year": 2024, "designer": "John Cooper & Kory Heath", "min_p": 3, "max_p": 6, "time": 20, "weight": 1.5, "rating": 78.9, "reviews": 5800, "tags": ["Card Game", "Cooperative", "Traditional Card Game", "Deduction", "Party Game"]},
    # Timeless Traditional & Standard-Deck Card Games
    {"slug": "cg-cribbage", "title": "Cribbage", "year": 1630, "designer": "John Suckling (Traditional)", "min_p": 2, "max_p": 4, "time": 30, "weight": 1.9, "rating": 78.0, "reviews": 16000, "tags": ["Card Game", "Traditional Card Game", "Hand Management", "Two-Player Duel", "Set Collection"]},
    {"slug": "cg-euchre", "title": "Euchre", "year": 1840, "designer": "Traditional", "min_p": 4, "max_p": 4, "time": 25, "weight": 1.8, "rating": 75.5, "reviews": 9000, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Partnership"]},
    {"slug": "cg-spades", "title": "Spades", "year": 1938, "designer": "Traditional", "min_p": 4, "max_p": 4, "time": 40, "weight": 1.9, "rating": 76.0, "reviews": 8500, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Partnership"]},
    {"slug": "cg-hearts", "title": "Hearts", "year": 1850, "designer": "Traditional", "min_p": 3, "max_p": 6, "time": 35, "weight": 1.7, "rating": 75.2, "reviews": 11000, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Hand Management"]},
    {"slug": "cg-contract-bridge", "title": "Contract Bridge", "year": 1925, "designer": "Harold Stirling Vanderbilt", "min_p": 4, "max_p": 4, "time": 60, "weight": 3.8, "rating": 80.5, "reviews": 9200, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Auction / Bidding", "Partnership"]},
    {"slug": "cg-gin-rummy", "title": "Gin Rummy", "year": 1909, "designer": "Elwood T. Baker", "min_p": 2, "max_p": 4, "time": 30, "weight": 1.6, "rating": 75.0, "reviews": 7500, "tags": ["Card Game", "Traditional Card Game", "Rummy & Meld-Making", "Set Collection", "Two-Player Duel"]},
    {"slug": "cg-canasta", "title": "Canasta", "year": 1939, "designer": "Segundo Santos & Alberto Serrato", "min_p": 2, "max_p": 6, "time": 60, "weight": 2.0, "rating": 74.0, "reviews": 5500, "tags": ["Card Game", "Traditional Card Game", "Rummy & Meld-Making", "Set Collection", "Partnership"]},
    {"slug": "cg-pinochle", "title": "Pinochle", "year": 1860, "designer": "Traditional", "min_p": 2, "max_p": 4, "time": 45, "weight": 2.3, "rating": 74.8, "reviews": 4800, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Rummy & Meld-Making", "Auction / Bidding"]},
    {"slug": "cg-texas-holdem", "title": "Texas Hold'em Poker", "year": 1920, "designer": "Traditional", "min_p": 2, "max_p": 10, "time": 60, "weight": 2.4, "rating": 79.0, "reviews": 18000, "tags": ["Card Game", "Traditional Card Game", "Bluffing", "Push Your Luck", "Auction / Bidding"]},
    {"slug": "cg-tichu", "title": "Tichu", "year": 1991, "designer": "Urs Hostettler", "min_p": 4, "max_p": 4, "time": 60, "weight": 2.3, "rating": 79.5, "reviews": 22000, "tags": ["Card Game", "Climbing & Shedding", "Traditional Card Game", "Partnership", "Hand Management"]},
    {"slug": "cg-skat", "title": "Skat", "year": 1810, "designer": "Traditional", "min_p": 3, "max_p": 4, "time": 45, "weight": 2.9, "rating": 77.0, "reviews": 4200, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Auction / Bidding"]},
    {"slug": "cg-scopa", "title": "Scopa", "year": 1700, "designer": "Traditional", "min_p": 2, "max_p": 4, "time": 25, "weight": 1.5, "rating": 73.5, "reviews": 4100, "tags": ["Card Game", "Traditional Card Game", "Hand Management", "Set Collection"]},
    {"slug": "cg-oh-hell", "title": "Oh Hell! (Wizard / Up and Down the River)", "year": 1930, "designer": "Geoffrey Mott-Smith", "min_p": 3, "max_p": 7, "time": 40, "weight": 1.7, "rating": 74.5, "reviews": 5200, "tags": ["Card Game", "Traditional Card Game", "Trick-Taking", "Hand Management"]},
    {"slug": "cg-five-crowns", "title": "Five Crowns", "year": 1996, "designer": " Marsha J. Falco", "min_p": 1, "max_p": 7, "time": 45, "weight": 1.3, "rating": 72.5, "reviews": 7200, "tags": ["Card Game", "Rummy & Meld-Making", "Set Collection", "Small-Box Card Game"]},
    {"slug": "cg-skyjo", "title": "SKYJO", "year": 2015, "designer": "Alexander Bernhardt", "min_p": 2, "max_p": 8, "time": 30, "weight": 1.1, "rating": 73.8, "reviews": 9800, "tags": ["Card Game", "Push Your Luck", "Party Game", "Small-Box Card Game"]},
    {"slug": "cg-monopoly-deal", "title": "Monopoly Deal Card Game", "year": 2008, "designer": "Katharine Chapman", "min_p": 2, "max_p": 5, "time": 15, "weight": 1.3, "rating": 72.0, "reviews": 14000, "tags": ["Card Game", "Set Collection", "Hand Management", "Small-Box Card Game"]},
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


def canonical_tag_key(tag: str) -> str:
    return tag.strip().lower()[:120]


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


def scrape_wikidata_card_games() -> tuple[list[dict], int]:
    t0 = time.time()
    sparql = """
    SELECT DISTINCT ?item ?itemLabel ?year ?designerLabel ?image ?typeLabel WHERE {
      VALUES ?type { wd:Q142714 wd:Q734698 wd:Q1501199 wd:Q2232934 wd:Q17009567 }
      ?item wdt:P31 ?type .
      OPTIONAL { ?item wdt:P571|wdt:P577 ?date . BIND(YEAR(?date) AS ?year) }
      OPTIONAL { ?item wdt:P287|wdt:P178 ?designer . }
      OPTIONAL { ?item wdt:P18 ?image . }
      SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
    }
    LIMIT 1800
    """
    out = []
    try:
        r = requests.get(
            "https://query.wikidata.org/sparql",
            params={"query": sparql, "format": "json"},
            headers={"User-Agent": "NextplayCardGameIndexer/1.0 (https://gamerecs.giambattista.io)"},
            timeout=25,
        )
        if r.status_code == 200:
            bindings = (r.json().get("results") or {}).get("bindings") or []
            seen_qids = set()
            for b in bindings:
                uri = (b.get("item") or {}).get("value", "")
                qid = uri.rsplit("/", 1)[-1]
                label = (b.get("itemLabel") or {}).get("value", "").strip()
                if not qid or not label or qid in seen_qids or re.fullmatch(r"Q\d+", label):
                    continue
                # Skip video-game-only digital entries if tagged Digital
                if re.search(r"\bvideo game|online\b", label, re.I):
                    continue
                seen_qids.add(qid)

                yr_raw = (b.get("year") or {}).get("value", "")
                year = int(yr_raw) if yr_raw.lstrip("-").isdigit() and 1400 <= int(yr_raw) <= 2026 else None
                designer = (b.get("designerLabel") or {}).get("value", "").strip()
                if re.fullmatch(r"Q\d+", designer):
                    designer = ""
                img = (b.get("image") or {}).get("value", "").strip() or None
                tlabel = (b.get("typeLabel") or {}).get("value", "").lower()

                tags = ["Card Game"]
                if "collectible" in tlabel or "trading" in label.lower():
                    tags.extend(["TCG / Collectible Card Game", "Deck Construction"])
                elif "trick" in tlabel:
                    tags.extend(["Trick-Taking", "Traditional Card Game"])
                elif "shedding" in tlabel:
                    tags.extend(["Climbing & Shedding", "Traditional Card Game"])
                elif "deck-building" in tlabel:
                    tags.extend(["Deck Building", "Hand Management"])
                else:
                    tags.extend(["Hand Management", "Traditional Card Game"])

                slug = f"wd-{qid.lower()}"
                out.append(
                    {
                        "external_slug": slug,
                        "category": "board",
                        "title": label[:290],
                        "normalized_title": normalize_title(label),
                        "release_year": year,
                        "studio_or_designer": designer[:240] or None,
                        "meta_line": f"2–4p · 30 min · Card Game" + (f" · {designer[:60]}" if designer else ""),
                        "cover_url": img,
                        "tile_color": pick_color(slug),
                        "bgg_id": None,
                        "bgg_weight": 2.0,
                        "min_players": 2,
                        "max_players": 4,
                        "play_time_avg": 30,
                        "total_reviews": 150,
                        "rating_score": 73.0,
                        "is_recommendable": 1,
                        "primary_source": "wikidata",
                        "tags": tags[:8],
                        "platforms": ["Card Game", "Tabletop"],
                    }
                )
            print(f"  Scraped {len(out):,} card games live from Wikidata SPARQL.", flush=True)
    except Exception as exc:
        print(f"  Wikidata SPARQL warning: {exc}", flush=True)
    return out, int((time.time() - t0) * 1000)


def extract_bgg_card_games() -> tuple[list[dict], dict[int, list[str]]]:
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

    card_games = []
    bgg_card_tags_by_id: dict[int, list[str]] = {}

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
            cats = parse_py_list(row.get("boardgamecategory", ""))
            if "Expansion for Base-game" in cats or "Fan Expansion" in cats:
                continue
            mechs = parse_py_list(row.get("boardgamemechanic", ""))

            is_card_cat = "Card Game" in cats or "Collectible Components" in cats
            is_card_mech = any(
                m in mechs
                for m in ("Trick-taking", "Deck, Bag, and Pool Building", "Ladder Climbing", "Melding and Splaying")
            )
            if not is_card_cat and not is_card_mech:
                continue

            is_traditional = any("Traditional" in c for c in cats)
            min_users = 35 if is_traditional else 65
            min_avg = 5.1 if is_traditional else 5.8
            if users < min_users or avg < min_avg:
                continue

            title = html.unescape(row.get("primary") or "").strip()[:290]
            if not title:
                continue

            designers = parse_py_list(row.get("boardgamedesigner", ""))
            designer = designers[0][:240] if designers else None
            min_p = max(1, int(float(row.get("minplayers") or 1)))
            max_p = max(min_p, int(float(row.get("maxplayers") or min_p)))
            play_time = max(10, int(float(row.get("playingtime") or 30)))
            min_t = int(float(row.get("minplaytime") or play_time)) or play_time
            max_t = int(float(row.get("maxplaytime") or play_time)) or play_time
            year = int(float(row.get("yearpublished") or 0)) or None

            tags = ["Card Game"]
            if "Collectible Components" in cats or re.search(r"\btcg\b|trading card", title, re.I):
                tags.append("TCG / Collectible Card Game")
            if re.search(r"the card game|\blcg\b", title, re.I) and "Cooperative Game" in mechs:
                tags.append("Living Card Game (LCG)")
            if is_traditional or (year and year < 1960):
                tags.append("Traditional Card Game")
            if play_time <= 30 and max_p >= 2:
                tags.append("Small-Box Card Game")
            if min_p == 2 and max_p == 2:
                tags.append("Two-Player Duel")

            for m in mechs:
                cm = CLEAN_MECH_MAP.get(m, m)
                if cm not in tags:
                    tags.append(cm)
            for c in cats:
                if c not in ("Board Game", "Card Game") and c not in tags:
                    tags.append(c)

            top_tags = tags[:9]
            bgg_card_tags_by_id[bid] = top_tags

            weight = weights.get(bid) or (
                1.4 if play_time <= 25 else (2.0 if play_time <= 45 else (2.6 if play_time <= 80 else 3.2))
            )
            p_label = f"{min_p}p" if min_p == max_p else f"{min_p}–{max_p}p"
            t_label = f"{min_t}–{max_t} min" if min_t != max_t else f"{play_time} min"
            # Boost traditional card games' rating slightly so classics like Euchre/Cribbage aren't penalized by heavy-Euro BGG bias
            eff_rating = max(73.0, round(avg * 10, 2)) if is_traditional else round(avg * 10, 2)

            card_games.append(
                {
                    "bgg_rank": rank,
                    "bayes": bayes,
                    "external_slug": f"bgg-{bid}",
                    "category": "board",
                    "title": title,
                    "normalized_title": normalize_title(title),
                    "release_year": year,
                    "studio_or_designer": designer,
                    "meta_line": f"{p_label} · {t_label} · Weight {weight:.1f} · Card Game"[:290],
                    "cover_url": thumb if thumb.startswith("http") else None,
                    "tile_color": pick_color(f"bgg-{bid}"),
                    "bgg_id": bid,
                    "bgg_weight": weight,
                    "min_players": min_p,
                    "max_players": max_p,
                    "play_time_avg": play_time,
                    "total_reviews": users,
                    "rating_score": eff_rating,
                    "is_recommendable": 1 if (users >= 120 and eff_rating >= 62.0) or is_traditional else 0,
                    "primary_source": "bgg_cards",
                    "tags": top_tags,
                    "platforms": ["Card Game", "Tabletop"],
                }
            )

    card_games.sort(key=lambda x: (x["bgg_rank"], -x["bayes"]))
    return card_games, bgg_card_tags_by_id


def main() -> None:
    print("=== NEXTPLAY CARD GAMES SCRAPER & LOADER ===", flush=True)
    wd_cards, wd_ms = scrape_wikidata_card_games()
    bgg_cards, bgg_card_tags_by_id = extract_bgg_card_games()
    print(f"  Extracted {len(bgg_cards):,} BGG card games + {len(CURATED_CARD_GAMES)} curated modern/classic card games.", flush=True)

    curated_formatted = []
    for c in CURATED_CARD_GAMES:
        p_label = f"{c['min_p']}p" if c["min_p"] == c["max_p"] else f"{c['min_p']}–{c['max_p']}p"
        curated_formatted.append(
            {
                "external_slug": c["slug"],
                "category": "board",
                "title": c["title"],
                "normalized_title": normalize_title(c["title"]),
                "release_year": c["year"],
                "studio_or_designer": c["designer"],
                "meta_line": f"{p_label} · {c['time']} min · Weight {c['weight']:.1f} · Card Game",
                "cover_url": None,
                "tile_color": pick_color(c["slug"]),
                "bgg_id": None,
                "bgg_weight": c["weight"],
                "min_players": c["min_p"],
                "max_players": c["max_p"],
                "play_time_avg": c["time"],
                "total_reviews": c["reviews"],
                "rating_score": c["rating"],
                "is_recommendable": 1,
                "primary_source": "curated_cards",
                "tags": c["tags"],
                "platforms": ["Card Game", "Tabletop"],
            }
        )

    print("Connecting to Azure SQL (broadmoorweather / gamerecommendations)...", flush=True)
    conn = connect_sql()
    cur = conn.cursor()

    cur.execute("SELECT game_id, external_slug, normalized_title, bgg_id, tags_csv, cover_url FROM dbo.Game WHERE category = 'board'")
    existing_by_norm = {}
    existing_slugs = set()
    enrich_updates = []

    for r in cur.fetchall():
        gid = int(r.game_id)
        slug = str(r.external_slug)
        nt = str(r.normalized_title)
        bid = int(r.bgg_id) if r.bgg_id is not None else None
        existing_slugs.add(slug)
        existing_by_norm[nt] = (gid, slug, r.tags_csv or "", r.cover_url)

        if bid and bid in bgg_card_tags_by_id:
            cur_tags = [t for t in (r.tags_csv or "").split("|") if t]
            changed = False
            for ct in bgg_card_tags_by_id[bid][:4]:
                if ct not in cur_tags and len(cur_tags) < 10:
                    cur_tags.insert(0 if ct == "Card Game" else len(cur_tags), ct)
                    changed = True
            if changed:
                enrich_updates.append(("|".join(cur_tags)[:1000], gid))

    # Also enrich existing board games matching curated card games (e.g. Arkham Horror LCG, Marvel Champions, Scout, etc.)
    for cf in curated_formatted:
        nt = cf["normalized_title"]
        if nt in existing_by_norm:
            gid, _, old_csv, _ = existing_by_norm[nt]
            cur_tags = [t for t in old_csv.split("|") if t]
            for ct in cf["tags"]:
                if ct not in cur_tags and len(cur_tags) < 10:
                    cur_tags.insert(0 if ct == "Card Game" else len(cur_tags), ct)
            enrich_updates.append(("|".join(cur_tags)[:1000], gid))

    if enrich_updates:
        cur.fast_executemany = True
        cur.executemany("UPDATE dbo.Game SET tags_csv = ? WHERE game_id = ?", enrich_updates)
        conn.commit()
        print(f"  Enriched {len(enrich_updates):,} existing board games with 'Card Game' & card subgenre tags.", flush=True)

    # Deduplicate new card games not yet in dbo.Game
    to_insert = []
    seen_norms = set(existing_by_norm.keys())

    # Merge cover URLs from BGG/Wikidata into curated entries if matching normalized_title
    cover_lookup = {}
    for src in bgg_cards + wd_cards:
        if src.get("cover_url") and src["normalized_title"] not in cover_lookup:
            cover_lookup[src["normalized_title"]] = src["cover_url"]

    for item in curated_formatted + bgg_cards + wd_cards:
        nt = item["normalized_title"]
        slug = item["external_slug"]
        if not nt or nt in seen_norms or slug in existing_slugs:
            continue
        if not item.get("cover_url") and nt in cover_lookup:
            item["cover_url"] = cover_lookup[nt]
        seen_norms.add(nt)
        existing_slugs.add(slug)
        to_insert.append(item)
        if len(to_insert) >= 5500:
            break

    # Assign quality_rank continuing smoothly (with top curated/ranked card games ranked high so they appear in catalog!)
    for idx, item in enumerate(to_insert, start=1):
        # Interleave high-signal card games into top 6000 quality_rank so /api/catalog?category=board includes them!
        item["quality_rank"] = 250 + idx if idx <= 800 else 3000 + idx

    # Ensure new Tags & 'Card Game' Platform exist
    new_tag_names = {}
    for item in to_insert + curated_formatted:
        for t in item["tags"]:
            tc = t[:120].strip()
            if tc:
                new_tag_names.setdefault(tc.lower(), tc)

    cur.execute("SELECT LOWER(tag_name) FROM dbo.Tag")
    have_tags = {r[0] for r in cur.fetchall()}
    missing_tags = [
        (new_tag_names[tl], canonical_tag_key(new_tag_names[tl]), "card_game", 10, 0)
        for tl in sorted(new_tag_names.keys())
        if tl not in have_tags
    ]
    if missing_tags:
        cur.fast_executemany = True
        cur.executemany(
            "INSERT INTO dbo.Tag (tag_name, canonical_key, tag_group, board_doc_freq, video_doc_freq) VALUES (?, ?, ?, ?, ?)",
            missing_tags,
        )
        conn.commit()

    cur.execute("SELECT LOWER(platform_code) FROM dbo.Platform")
    have_plats = {r[0] for r in cur.fetchall()}
    if "card game" not in have_plats:
        cur.execute("INSERT INTO dbo.Platform (platform_code, platform_name) VALUES ('Card Game', 'Card Game')")
        conn.commit()

    print(f"  Bulk-inserting {len(to_insert):,} new card games into dbo.Game via OPENJSON...", flush=True)
    t_load = time.time()
    openjson_sql = """
        INSERT INTO dbo.Game (
            external_slug, category, title, normalized_title, release_year,
            studio_or_designer, meta_line, cover_url, tile_color,
            bgg_id, bgg_weight, min_players, max_players, play_time_avg,
            total_reviews, rating_score, quality_rank,
            is_recommendable, primary_source, tags_csv, platforms_csv
        )
        SELECT
            j.s, 'board', j.t, j.nt, j.yr,
            j.st, j.m, j.c, j.tc,
            j.bid, j.bw, j.minp, j.maxp, j.pt,
            j.rv, j.rs, j.qr,
            j.ir, j.ps, j.tg, j.pl
        FROM OPENJSON(?)
        WITH (
            s    NVARCHAR(128),
            t    NVARCHAR(300),
            nt   NVARCHAR(300),
            yr   INT,
            st   NVARCHAR(250),
            m    NVARCHAR(300),
            c    NVARCHAR(600),
            tc   VARCHAR(16),
            bid  INT,
            bw   DECIMAL(4,2),
            minp INT,
            maxp INT,
            pt   INT,
            rv   INT,
            rs   DECIMAL(7,3),
            qr   INT,
            ir   BIT,
            ps   VARCHAR(32),
            tg   NVARCHAR(1000),
            pl   NVARCHAR(300)
        ) AS j;
    """

    for start in range(0, len(to_insert), 2000):
        chunk = to_insert[start : start + 2000]
        payload = json.dumps(
            [
                {
                    "s": g["external_slug"],
                    "t": g["title"],
                    "nt": g["normalized_title"],
                    "yr": g["release_year"],
                    "st": g["studio_or_designer"],
                    "m": g["meta_line"],
                    "c": g["cover_url"],
                    "tc": g["tile_color"],
                    "bid": g["bgg_id"],
                    "bw": g["bgg_weight"],
                    "minp": g["min_players"],
                    "maxp": g["max_players"],
                    "pt": g["play_time_avg"],
                    "rv": g["total_reviews"],
                    "rs": g["rating_score"],
                    "qr": g["quality_rank"],
                    "ir": g["is_recommendable"],
                    "ps": g["primary_source"],
                    "tg": "|".join(g["tags"][:8])[:1000],
                    "pl": ", ".join(g["platforms"])[:300],
                }
                for g in chunk
            ],
            ensure_ascii=False,
        )
        cur.execute(openjson_sql, (payload,))
        conn.commit()
        print(f"    Inserted card games: {min(start + 2000, len(to_insert)):,} / {len(to_insert):,}", flush=True)

    print("  Syncing dbo.GameTag and dbo.GamePlatform for card games inside SQL Server...", flush=True)
    cur.execute("""
        INSERT INTO dbo.GameTag (game_id, tag_id, tag_rank)
        SELECT DISTINCT g.game_id, t.tag_id, 1
        FROM dbo.Game g
        CROSS APPLY STRING_SPLIT(g.tags_csv, '|') s
        JOIN dbo.Tag t ON t.tag_name = LTRIM(RTRIM(s.value))
        WHERE g.category = 'board'
          AND g.tags_csv LIKE '%Card Game%'
          AND NOT EXISTS (
              SELECT 1 FROM dbo.GameTag gt WHERE gt.game_id = g.game_id AND gt.tag_id = t.tag_id
          );

        INSERT INTO dbo.GamePlatform (game_id, platform_id)
        SELECT DISTINCT g.game_id, p.platform_id
        FROM dbo.Game g
        CROSS APPLY STRING_SPLIT(g.platforms_csv, ',') s
        JOIN dbo.Platform p ON p.platform_code = LTRIM(RTRIM(s.value))
        WHERE g.category = 'board'
          AND g.platforms_csv LIKE '%Card Game%'
          AND NOT EXISTS (
              SELECT 1 FROM dbo.GamePlatform gp WHERE gp.game_id = g.game_id AND gp.platform_id = p.platform_id
          );
    """)
    conn.commit()

    load_ms = int((time.time() - t_load) * 1000)
    cur.execute(
        """
        INSERT INTO dbo.ExternalSyncLog (source_name, operation, query_term, records_upserted, duration_ms, notes)
        VALUES ('bgg+wikidata', 'bulk_scrape_card_games', 'tcg_lcg_tricktaking_traditional', ?, ?, 'Loaded dedicated card games, TCGs/LCGs, trick-taking & traditional card games into Board Games')
        """,
        (len(to_insert) + len(enrich_updates), wd_ms + load_ms),
    )
    conn.commit()

    cur.execute("SELECT category, COUNT(*) FROM dbo.Game GROUP BY category ORDER BY COUNT(*) DESC")
    print("\n=== UPDATED dbo.Game COUNTS ===", flush=True)
    for cat, cnt in cur.fetchall():
        print(f"  {cat}: {int(cnt):,}", flush=True)
    cur.execute("SELECT COUNT(*) FROM dbo.Game WHERE category = 'board' AND tags_csv LIKE '%Card Game%'")
    print(f"  Total Card Games in Board section: {int(cur.fetchone()[0]):,}", flush=True)
    conn.close()

    try:
        rf = requests.post("https://nextplay-gamerec-func.azurewebsites.net/api/refresh", timeout=30)
        print("  POST /api/refresh ->", rf.status_code, rf.text[:260], flush=True)
    except Exception as exc:
        print("  /api/refresh warning:", exc, flush=True)


if __name__ == "__main__":
    main()
