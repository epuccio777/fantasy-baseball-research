"""
Scrapers for FantasyPros MLB data (Playwright) + FanGraphs WAR (Steamer/ZiPS)
+ MLB Pipeline Top 100 prospects.

FantasyPros sources:
  - Rankings:    https://www.fantasypros.com/mlb/rankings/overall.php
  - ADP:         https://www.fantasypros.com/mlb/adp/overall.php
  - Hitter proj: https://www.fantasypros.com/mlb/projections/hitters.php
  - Pitcher proj: https://www.fantasypros.com/mlb/projections/pitchers.php

MLB Pipeline source:
  - Top 100 prospects: https://www.mlb.com/milb/prospects
    Fields: rank, name, position, team, level (A/AA/AAA/MLB/ROK), ETA

FanGraphs sources (WAR):
  - Steamer batting:  https://www.fangraphs.com/api/projections?type=steamer&stats=bat&...
  - Steamer pitching: https://www.fangraphs.com/api/projections?type=steamer&stats=pit&...
  - ZiPS batting:     https://www.fangraphs.com/api/projections?type=zips&stats=bat&...
  - ZiPS pitching:    https://www.fangraphs.com/api/projections?type=zips&stats=pit&...
  WAR from both systems is averaged when both are available.
"""

import asyncio
import re
import logging
import requests

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/121.0.0.0 Safari/537.36"
)

PITCHER_POSITIONS = {"SP", "RP", "P", "CL"}

FG_API_BASE = "https://www.fangraphs.com/api/projections"
FG_HTTP_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.fangraphs.com/",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalize_name(name: str) -> str:
    """Lower-case, strip accents/punctuation, collapse whitespace."""
    name = name.strip()
    # Remove suffixes like Jr., Sr., III
    name = re.sub(r"\b(Jr\.?|Sr\.?|II|III|IV)\b", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[^a-zA-Z\s]", "", name)
    return " ".join(name.lower().split())


def parse_player_cell(text: str):
    """
    Parse player cell text like:
      'Shohei Ohtani LAD DH'
      'Shohei Ohtani (LAD - DH)'
      'Shohei Ohtani\nLAD - DH'
    Returns (name, team, position).
    """
    text = text.strip()
    # Replace newlines with space
    text = re.sub(r"\s+", " ", text)

    # Pattern: Name (TEAM - POS) or Name TEAM - POS or Name TEAM POS
    m = re.match(
        r"^(.+?)\s*[\(\[]?\s*([A-Z]{2,4})\s*[-–]?\s*([A-Z0-9,/]+)\s*[\)\]]?$",
        text,
    )
    if m:
        return m.group(1).strip(), m.group(2).strip(), m.group(3).strip()

    return text, "", ""


def safe_float(val):
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def safe_int(val):
    f = safe_float(val)
    return int(round(f)) if f is not None else None


# ---------------------------------------------------------------------------
# Generic table extractor (runs in browser via page.evaluate)
# ---------------------------------------------------------------------------

TABLE_JS = """
() => {
    // Try known selectors, then fall back to first visible table
    const selectors = [
        'table#ranking-table',
        'table#data',
        'table.player-table',
        'table.table',
        'table'
    ];
    let table = null;
    for (const s of selectors) {
        table = document.querySelector(s);
        if (table) break;
    }
    if (!table) return {headers: [], rows: []};

    const headers = Array.from(table.querySelectorAll('thead th'))
        .map(th => th.textContent.trim());

    const rows = Array.from(table.querySelectorAll('tbody tr')).map(tr => {
        // Some FantasyPros cells wrap the player name in an <a> tag
        const cells = Array.from(tr.querySelectorAll('td')).map(td => {
            const link = td.querySelector('a');
            return {
                text: td.textContent.trim(),
                playerName: link ? link.textContent.trim() : null,
                dataVal: td.getAttribute('data-sort') || td.getAttribute('data-value')
            };
        });
        return cells;
    }).filter(row => row.length > 0);

    return {headers, rows};
}
"""


async def extract_table(page) -> dict:
    """Return {headers: [...], rows: [[cell, ...], ...]} from the page."""
    # Try to expand to show all rows (DataTables "Show All" select)
    try:
        await page.select_option("select[name*='DataTables_Table']", "-1")
        await page.wait_for_timeout(1500)
    except Exception:
        pass

    return await page.evaluate(TABLE_JS)


async def wait_for_table(page):
    """Wait for any table with rows to appear."""
    await page.wait_for_selector("table tbody tr", timeout=90000)


# ---------------------------------------------------------------------------
# Individual page scrapers
# ---------------------------------------------------------------------------

async def scrape_rankings(ctx) -> list:
    """Scrape overall expert consensus rankings."""
    page = await ctx.new_page()
    players = []
    try:
        logger.info("Scraping overall rankings...")
        await page.goto(
            "https://www.fantasypros.com/mlb/rankings/overall.php",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await wait_for_table(page)
        data = await extract_table(page)

        headers = [h.lower().strip() for h in data["headers"]]

        for row in data["rows"]:
            if not row:
                continue
            cells = [c["text"] for c in row]
            player_name = next((c["playerName"] for c in row if c["playerName"]), None)

            # Rank is usually first column
            rank = safe_int(cells[0]) if cells else None

            # Player cell is usually second; parse name/team/pos from it
            player_text = cells[1] if len(cells) > 1 else ""
            if player_name:
                name = player_name
                # Team/pos often in the same cell after the name
                remainder = player_text.replace(player_name, "").strip()
                _, team, pos = parse_player_cell(
                    player_name + " " + remainder if remainder else player_text
                )
            else:
                name, team, pos = parse_player_cell(player_text)

            if not name:
                continue

            players.append(
                {
                    "name": name,
                    "team": team,
                    "position": pos,
                    "overall_rank": rank,
                }
            )
    except Exception as e:
        logger.error(f"Rankings scrape failed: {e}")
    finally:
        await page.close()
    logger.info(f"  Got {len(players)} ranked players")
    return players


async def scrape_adp(ctx) -> list:
    """Scrape ADP (average draft position) data."""
    page = await ctx.new_page()
    players = []
    try:
        logger.info("Scraping ADP...")
        await page.goto(
            "https://www.fantasypros.com/mlb/adp/overall.php",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await wait_for_table(page)
        data = await extract_table(page)

        for row in data["rows"]:
            if not row:
                continue
            cells = [c["text"] for c in row]
            player_name = next((c["playerName"] for c in row if c["playerName"]), None)

            player_text = cells[0] if cells else ""
            if player_name:
                name = player_name
                remainder = player_text.replace(player_name, "").strip()
                _, team, pos = parse_player_cell(
                    player_name + " " + remainder if remainder else player_text
                )
            else:
                name, team, pos = parse_player_cell(player_text)

            # ADP is usually the 3rd column (idx 2) on ADP page
            adp_val = None
            for i in range(1, min(4, len(cells))):
                v = safe_float(cells[i])
                if v is not None:
                    adp_val = v
                    break

            if not name:
                continue

            players.append(
                {
                    "name": name,
                    "team": team,
                    "position": pos,
                    "adp": adp_val,
                }
            )
    except Exception as e:
        logger.error(f"ADP scrape failed: {e}")
    finally:
        await page.close()
    logger.info(f"  Got {len(players)} ADP entries")
    return players


async def scrape_mlb_prospects(ctx) -> list:
    """Scrape MLB Pipeline Top 100 prospects (rank, name, position, team, level, ETA)."""
    page = await ctx.new_page()
    prospects = []
    try:
        logger.info("Scraping MLB Pipeline Top 100 prospects...")
        await page.goto(
            "https://www.mlb.com/milb/prospects",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await page.wait_for_timeout(4000)

        # Dismiss cookie/consent overlay if present
        await page.evaluate(
            "const el = document.getElementById('onetrust-consent-sdk'); if (el) el.remove();"
        )
        await page.wait_for_timeout(500)

        # Expand to show all 100 prospects
        btn = await page.query_selector("text=Show Full List")
        if btn:
            await btn.click()
            await page.wait_for_timeout(5000)

        body_text = await page.inner_text("body")
        lines = [l.strip() for l in body_text.splitlines() if l.strip()]

        # Find the header row
        header_idx = None
        for i, l in enumerate(lines):
            if "RANK" in l and "PLAYER" in l and "POSITION" in l:
                header_idx = i
                break

        if header_idx is None:
            logger.warning("MLB Pipeline: header row not found")
            return []

        # Each player block is 6 consecutive lines:
        #   rank, name, position, team, level, "ETA\tAGE\t..."
        data_lines = lines[header_idx + 1:]
        i = 0
        while i + 5 < len(data_lines):
            rank_str = data_lines[i]
            if not rank_str.isdigit():
                i += 1
                continue

            name     = data_lines[i + 1]
            position = data_lines[i + 2]
            team     = data_lines[i + 3]
            level    = data_lines[i + 4]
            info     = data_lines[i + 5]

            parts = info.split("\t")
            eta = parts[0].strip() if parts else None

            # Stop when we've left the prospect rows
            if not name or "Headlines" in name:
                break

            prospects.append({
                "name": name,
                "team": team,
                "position": position,
                "level": level,
                "prospect_rank": int(rank_str),
                "prospect_eta": eta,
                "is_prospect": True,
            })
            i += 6

    except Exception as e:
        logger.error(f"MLB Pipeline scrape failed: {e}")
    finally:
        await page.close()
    logger.info(f"  Got {len(prospects)} MLB Pipeline prospects")
    return prospects


async def scrape_hitter_projections(ctx) -> list:
    """Scrape 2026 hitter projections (HR, RBI, R, SB, OPS)."""
    page = await ctx.new_page()
    players = []
    try:
        logger.info("Scraping hitter projections...")
        await page.goto(
            "https://www.fantasypros.com/mlb/projections/hitters.php",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await wait_for_table(page)
        data = await extract_table(page)

        headers = [h.lower().strip() for h in data["headers"]]
        logger.info(f"  Hitter headers: {headers}")

        # Map header names to indices
        col = {}
        for i, h in enumerate(headers):
            if "player" in h:
                col["player"] = i
            elif h in ("hr", "home runs"):
                col["hr"] = i
            elif h in ("rbi",):
                col["rbi"] = i
            elif h in ("r", "runs"):
                col["runs"] = i
            elif h in ("sb", "stolen bases"):
                col["sb"] = i
            elif h in ("ops",):
                col["ops"] = i
            elif h in ("avg", "average"):
                col["avg"] = i
            elif h in ("obp",):
                col["obp"] = i
            elif h in ("slg",):
                col["slg"] = i

        for row in data["rows"]:
            if not row:
                continue
            cells = [c["text"] for c in row]
            player_name = next((c["playerName"] for c in row if c["playerName"]), None)

            player_idx = col.get("player", 0)
            player_text = cells[player_idx] if len(cells) > player_idx else ""

            if player_name:
                name = player_name
                remainder = player_text.replace(player_name, "").strip()
                _, team, pos = parse_player_cell(
                    player_name + " " + remainder if remainder else player_text
                )
            else:
                name, team, pos = parse_player_cell(player_text)

            def get(key):
                idx = col.get(key)
                return safe_float(cells[idx]) if idx is not None and idx < len(cells) else None

            # Compute OPS from OBP + SLG if OPS column missing
            ops = get("ops")
            if ops is None:
                obp = get("obp")
                slg = get("slg")
                if obp is not None and slg is not None:
                    ops = round(obp + slg, 3)

            if not name:
                continue

            players.append(
                {
                    "name": name,
                    "team": team,
                    "position": pos,
                    "player_type": "batter",
                    "hr": get("hr"),
                    "rbi": get("rbi"),
                    "runs": get("runs"),
                    "sb": get("sb"),
                    "ops": ops,
                }
            )
    except Exception as e:
        logger.error(f"Hitter projections scrape failed: {e}")
    finally:
        await page.close()
    logger.info(f"  Got {len(players)} hitter projections")
    return players


async def scrape_pitcher_projections(ctx) -> list:
    """Scrape 2026 pitcher projections (K, ERA, QS, SV+HLD, K/9)."""
    page = await ctx.new_page()
    players = []
    try:
        logger.info("Scraping pitcher projections...")
        await page.goto(
            "https://www.fantasypros.com/mlb/projections/pitchers.php",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await wait_for_table(page)
        data = await extract_table(page)

        headers = [h.lower().strip() for h in data["headers"]]
        logger.info(f"  Pitcher headers: {headers}")

        col = {}
        for i, h in enumerate(headers):
            if "player" in h:
                col["player"] = i
            elif h in ("so", "k", "strikeouts"):
                col["k"] = i
            elif h in ("era",):
                col["era"] = i
            elif h in ("qs", "quality starts"):
                col["qs"] = i
            elif h in ("sv", "saves"):
                col["sv"] = i
            elif h in ("hld", "holds"):
                col["hld"] = i
            elif h in ("sv+hld", "sv + hld", "saves+holds"):
                col["sv_hld"] = i
            elif h in ("k/9", "k9"):
                col["k_per_9"] = i
            elif h in ("ip", "innings"):
                col["ip"] = i

        for row in data["rows"]:
            if not row:
                continue
            cells = [c["text"] for c in row]
            player_name = next((c["playerName"] for c in row if c["playerName"]), None)

            player_idx = col.get("player", 0)
            player_text = cells[player_idx] if len(cells) > player_idx else ""

            if player_name:
                name = player_name
                remainder = player_text.replace(player_name, "").strip()
                _, team, pos = parse_player_cell(
                    player_name + " " + remainder if remainder else player_text
                )
            else:
                name, team, pos = parse_player_cell(player_text)

            def get(key):
                idx = col.get(key)
                return safe_float(cells[idx]) if idx is not None and idx < len(cells) else None

            # Saves+Holds: prefer combined column, else sum individual
            sv_hld = get("sv_hld")
            if sv_hld is None:
                sv = get("sv") or 0
                hld = get("hld") or 0
                sv_hld = sv + hld if (sv or hld) else None

            # Compute K/9 from SO and IP if not directly available
            k_per_9 = get("k_per_9")
            if k_per_9 is None:
                k_val = get("k")
                ip_val = get("ip")
                if k_val and ip_val and ip_val > 0:
                    k_per_9 = round((k_val / ip_val) * 9, 2)

            if not name:
                continue

            players.append(
                {
                    "name": name,
                    "team": team,
                    "position": pos,
                    "player_type": "pitcher",
                    "k": get("k"),
                    "era": get("era"),
                    "qs": get("qs"),
                    "saves_holds": sv_hld,
                    "k_per_9": k_per_9,
                }
            )
    except Exception as e:
        logger.error(f"Pitcher projections scrape failed: {e}")
    finally:
        await page.close()
    logger.info(f"  Got {len(players)} pitcher projections")
    return players


# ---------------------------------------------------------------------------
# FanGraphs WAR scrapers — Steamer + ZiPS (averaged)
# ---------------------------------------------------------------------------

def _fg_player_name(p: dict) -> str:
    return (
        p.get("PlayerName") or p.get("playerName")
        or p.get("Name") or p.get("name") or ""
    )


def _process_fg_war_data(data: list, stat_type: str, acc: dict):
    """
    Accumulate WAR and QS values from a FanGraphs JSON response.
    stat_type: 'bat' or 'pit'
    acc: {normalized_name: {bat_war: [...], pit_war: [...], qs: [...], name: str}}
    """
    war_key = "bat_war" if stat_type == "bat" else "pit_war"
    for p in data:
        name = _fg_player_name(p)
        if not name:
            continue
        key = normalize_name(name)
        if not key:
            continue
        if key not in acc:
            acc[key] = {"bat_war": [], "pit_war": [], "qs": [], "name": name}

        war = p.get("WAR")
        if war is not None:
            try:
                acc[key][war_key].append(float(war))
            except (ValueError, TypeError):
                pass

        # QS is only in pitcher projections
        if stat_type == "pit":
            qs = p.get("QS")
            if qs is not None:
                try:
                    acc[key]["qs"].append(float(qs))
                except (ValueError, TypeError):
                    pass


async def _fg_api_fetch(proj_type: str, stat_type: str) -> list:
    """Direct HTTP call to FanGraphs projections API. Returns parsed JSON list."""
    url = (
        f"{FG_API_BASE}?type={proj_type}&stats={stat_type}"
        f"&pos=all&team=0&players=0&lg=all"
    )
    resp = requests.get(url, headers=FG_HTTP_HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()


async def _fg_playwright_fetch(ctx, proj_type: str, stat_type: str) -> list:
    """
    Playwright fallback: load the FanGraphs projections page and intercept
    the JSON API response the page fires to populate its grid.
    """
    page = await ctx.new_page()
    captured = []

    async def handle_route(route):
        response = await route.fetch()
        try:
            body = await response.json()
            if isinstance(body, list) and body:
                captured.extend(body)
        except Exception:
            pass
        await route.fulfill(response=response)

    await page.route("*fangraphs.com/api/projections*", handle_route)

    fg_url = (
        f"https://www.fangraphs.com/projections.aspx"
        f"?pos=all&stats={stat_type}&type={proj_type}"
    )
    try:
        await page.goto(fg_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(6000)
    except Exception:
        pass
    finally:
        await page.close()

    return captured


async def scrape_fangraphs_war(ctx) -> dict:
    """
    Fetch WAR projections from FanGraphs for both Steamer and ZiPS.
    For each player, WAR values from the two systems are averaged when both
    are available, giving a consensus estimate.

    Strategy per system/stat_type combo:
      1. Try direct HTTP call to the FanGraphs JSON API (fast, no browser).
      2. If that fails, intercept the network request Playwright makes when
         loading the projections page (slower but identical data).

    Returns:
        {normalized_name: {'bat_war': float|None, 'pit_war': float|None}}
    """
    acc = {}  # normalized_name -> {bat_war: [...], pit_war: [...], name: str}

    for proj_type in ("steamer", "zips"):
        for stat_type in ("bat", "pit"):
            label = f"{proj_type}/{stat_type}"
            data = []

            # Attempt 1 — direct API
            try:
                data = await _fg_api_fetch(proj_type, stat_type)
                logger.info(f"  FanGraphs {label}: {len(data)} players via API")
            except Exception as e:
                logger.warning(f"  FanGraphs {label} API failed ({e}) — trying Playwright")

            # Attempt 2 — Playwright intercept
            if not data:
                try:
                    data = await _fg_playwright_fetch(ctx, proj_type, stat_type)
                    logger.info(f"  FanGraphs {label}: {len(data)} players via Playwright")
                except Exception as e:
                    logger.error(f"  FanGraphs {label} Playwright also failed: {e}")

            if data:
                _process_fg_war_data(data, stat_type, acc)

    # Average across projection systems and return
    result = {}
    for key, vals in acc.items():
        entry = {"name": vals["name"]}
        if vals["bat_war"]:
            entry["bat_war"] = round(sum(vals["bat_war"]) / len(vals["bat_war"]), 1)
        if vals["pit_war"]:
            entry["pit_war"] = round(sum(vals["pit_war"]) / len(vals["pit_war"]), 1)
        if vals["qs"]:
            entry["qs"] = round(sum(vals["qs"]) / len(vals["qs"]))
        result[key] = entry

    total = sum(1 for v in result.values() if v.get("bat_war") or v.get("pit_war"))
    qs_total = sum(1 for v in result.values() if v.get("qs") is not None)
    logger.info(f"  FanGraphs WAR: {total} players | QS: {qs_total} pitchers")
    return result


# ---------------------------------------------------------------------------
# Merge all data sources into a unified player list
# ---------------------------------------------------------------------------

OF_POSITIONS = {"LF", "CF", "RF"}
PITCHER_POS_MAP = {"RHP": "SP", "LHP": "SP"}  # MLB Pipeline uses RHP/LHP

def normalize_position(position: str) -> str:
    """Collapse LF/CF/RF → OF, RHP/LHP → SP, strip DH."""
    parts = re.split(r"[/,]", position.upper())
    seen = []
    for p in parts:
        p = p.strip()
        if p == "DH":
            continue
        p = "OF" if p in OF_POSITIONS else p
        p = PITCHER_POS_MAP.get(p, p)
        if p and p not in seen:
            seen.append(p)
    return ",".join(seen)


def infer_player_type(position: str) -> str:
    pos_upper = position.upper()
    parts = re.split(r"[/,]", pos_upper)
    for p in parts:
        if p.strip() in PITCHER_POSITIONS:
            return "pitcher"
    return "batter"


def merge_data(rankings, adp, mlb_prospects, hitter_proj, pitcher_proj, fg_war=None) -> list:
    """
    Merge all data sources by normalized player name.
    Priority: projection data for stats, rankings/ADP for rank context.
    fg_war: optional dict from scrape_fangraphs_war() for WAR values.
    """
    players = {}  # normalized_name -> dict

    def upsert(name, team, position, **kwargs):
        key = normalize_name(name)
        if not key:
            return
        position = normalize_position(position or "")
        if key not in players:
            players[key] = {
                "name": name,
                "team": team or "",
                "position": position,
                "player_type": infer_player_type(position),
                "is_prospect": False,
                "overall_rank": None,
                "adp": None,
                "prospect_rank": None,
                "prospect_eta": None,
                "level": None,
                "hr": None,
                "rbi": None,
                "runs": None,
                "sb": None,
                "ops": None,
                "batter_war": None,
                "k": None,
                "k_per_9": None,
                "qs": None,
                "saves_holds": None,
                "era": None,
                "pitcher_war": None,
            }
        p = players[key]
        # Update non-null fields
        if team and not p["team"]:
            p["team"] = team
        if position and not p["position"]:
            p["position"] = position
        for k, v in kwargs.items():
            if v is not None:
                p[k] = v

    for r in rankings:
        upsert(r["name"], r.get("team", ""), r.get("position", ""),
               overall_rank=r.get("overall_rank"))

    for r in adp:
        upsert(r["name"], r.get("team", ""), r.get("position", ""),
               adp=r.get("adp"))

    for r in mlb_prospects:
        upsert(r["name"], r.get("team", ""), r.get("position", ""),
               is_prospect=True,
               prospect_rank=r.get("prospect_rank"),
               prospect_eta=r.get("prospect_eta"),
               level=r.get("level"))

    for r in hitter_proj:
        upsert(r["name"], r.get("team", ""), r.get("position", ""),
               player_type="batter",
               hr=r.get("hr"),
               rbi=r.get("rbi"),
               runs=r.get("runs"),
               sb=r.get("sb"),
               ops=r.get("ops"))

    for r in pitcher_proj:
        upsert(r["name"], r.get("team", ""), r.get("position", ""),
               player_type="pitcher",
               k=r.get("k"),
               era=r.get("era"),
               qs=r.get("qs"),
               saves_holds=r.get("saves_holds"),
               k_per_9=r.get("k_per_9"))

    # Apply FanGraphs WAR + QS (Steamer/ZiPS averaged)
    if fg_war:
        for key, player in players.items():
            fg = fg_war.get(key)
            if not fg:
                continue
            # WAR — always overwrite with FanGraphs consensus; two-way players get both
            if fg.get("bat_war") is not None:
                player["batter_war"] = fg["bat_war"]
            if fg.get("pit_war") is not None:
                player["pitcher_war"] = fg["pit_war"]
            # QS — fill from FanGraphs if FantasyPros didn't provide it
            if fg.get("qs") is not None and player["qs"] is None:
                player["qs"] = fg["qs"]

    # Sort by overall_rank (nulls last), then ADP
    result = list(players.values())
    result.sort(key=lambda p: (
        p["overall_rank"] is None,
        p["overall_rank"] or 9999,
        p["adp"] is None,
        p["adp"] or 9999,
    ))
    return result


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

async def scrape_all() -> list:
    """Run all scrapers in a single browser session and return merged data."""
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
        )

        # Scrape sequentially to avoid rate limiting
        rankings = await scrape_rankings(ctx)
        adp = await scrape_adp(ctx)
        mlb_prospects = await scrape_mlb_prospects(ctx)
        hitter_proj = await scrape_hitter_projections(ctx)
        pitcher_proj = await scrape_pitcher_projections(ctx)
        fg_war = await scrape_fangraphs_war(ctx)

        await browser.close()

    return merge_data(rankings, adp, mlb_prospects, hitter_proj, pitcher_proj, fg_war)


def run_scrape() -> list:
    """Synchronous wrapper for Flask routes."""
    return asyncio.run(scrape_all())
