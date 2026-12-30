"""Official Path of Exile 1 & 2 Trade API client and item clipboard parser."""

from __future__ import annotations

import json
import logging
import math
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs, load_config

log = logging.getLogger("exile_ai.poe_trade")

USER_AGENT = "OAuth ExileAI-Overlay/1.0 (local-desktop-companion)"

_CACHE_TTL_LEAGUES = 6 * 3600
_CACHE_TTL_STATS = 24 * 3600
_MEM_CACHE: dict[str, tuple[float, Any]] = {}


class TradeError(RuntimeError):
    """Raised when the PoE Trade API rejects or fails a request."""


def _api_base(game: str) -> str:
    return "https://www.pathofexile.com/api/trade2" if game == "poe2" else "https://www.pathofexile.com/api/trade"


def _web_search_url(game: str, league: str, query_id: str) -> str:
    enc_league = urllib.parse.quote(league, safe="")
    if game == "poe2":
        return f"https://www.pathofexile.com/trade2/search/poe2/{enc_league}/{query_id}"
    return f"https://www.pathofexile.com/trade/search/{enc_league}/{query_id}"


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    cfg = load_config()
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    poesessid = cfg.get("poesessid", "").strip()
    if poesessid:
        headers["Cookie"] = f"POESESSID={poesessid}"

    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except OSError as read_exc:
            log.debug("Failed reading PoE Trade error body: %s", read_exc)
        if exc.code == 429:
            retry_after = exc.headers.get("Retry-After", "a few")
            raise TradeError(
                f"PoE Trade API rate limit hit (HTTP 429). Wait {retry_after} seconds and retry."
            ) from exc
        if exc.code == 403:
            raise TradeError(
                "PoE Trade API returned HTTP 403 (Cloudflare/session check). "
                "Adding your POESESSID cookie in Settings usually resolves this."
            ) from exc
        msg = f"PoE Trade API error (HTTP {exc.code})"
        try:
            err_json = json.loads(body)
            if isinstance(err_json, dict) and err_json.get("error"):
                err_detail = err_json["error"]
                if isinstance(err_detail, dict):
                    msg = f"{msg}: {err_detail.get('message', err_detail)}"
                else:
                    msg = f"{msg}: {err_detail}"
        except Exception:
            if body:
                msg = f"{msg}: {body[:200]}"
        raise TradeError(msg) from exc
    except urllib.error.URLError as exc:
        raise TradeError(f"Could not reach pathofexile.com: {exc.reason}") from exc


def _load_cached(key: str, ttl: int, fetcher) -> Any:
    now = time.time()
    cached = _MEM_CACHE.get(key)
    if cached and (now - cached[0]) < ttl:
        return cached[1]

    ensure_dirs()
    disk_path = DATA_DIR / f"cache_{key}.json"
    if disk_path.exists():
        try:
            mtime = disk_path.stat().st_mtime
            if (now - mtime) < ttl:
                data = json.loads(disk_path.read_text(encoding="utf-8"))
                _MEM_CACHE[key] = (mtime, data)
                return data
        except (OSError, json.JSONDecodeError) as exc:
            log.debug("Ignoring corrupt PoE Trade cache %s: %s", disk_path.name, exc)

    data = fetcher()
    _MEM_CACHE[key] = (now, data)
    try:
        disk_path.write_text(json.dumps(data), encoding="utf-8")
    except OSError as exc:
        log.debug("Could not write PoE Trade cache %s: %s", disk_path.name, exc)
    return data


def get_leagues(game: str = "poe2", force_refresh: bool = False) -> list[dict[str, str]]:
    """Return active leagues for PoE 1 or PoE 2."""
    game = "poe2" if game == "poe2" else "poe1"
    cache_key = f"leagues_{game}"
    if force_refresh:
        _MEM_CACHE.pop(cache_key, None)
        p = DATA_DIR / f"cache_{cache_key}.json"
        if p.exists():
            p.unlink(missing_ok=True)

    def _fetch() -> list[dict[str, str]]:
        url = f"{_api_base(game)}/data/leagues"
        resp = _http_json(url)
        entries = resp.get("result", [])
        leagues = []
        for item in entries:
            lid = item.get("id")
            text = item.get("text", lid)
            realm = item.get("realm", "")
            # Prefer PC / poe2 leagues first
            if game == "poe2" and realm not in ("", "poe2"):
                continue
            if game == "poe1" and realm not in ("", "pc"):
                continue
            if lid:
                leagues.append({"id": lid, "text": text, "realm": realm})
        return leagues or [{"id": "Standard", "text": "Standard", "realm": game}]

    try:
        return _load_cached(cache_key, _CACHE_TTL_LEAGUES, _fetch)
    except TradeError:
        return [{"id": "Standard", "text": "Standard", "realm": game}]


def get_stats_index(game: str = "poe2") -> list[dict[str, str]]:
    """Fetch and flatten all PoE trade stat filter definitions."""
    game = "poe2" if game == "poe2" else "poe1"
    cache_key = f"stats_{game}"

    def _fetch() -> list[dict[str, str]]:
        url = f"{_api_base(game)}/data/stats"
        resp = _http_json(url)
        flat: list[dict[str, str]] = []
        for group in resp.get("result", []):
            group_label = group.get("label", "")
            for entry in group.get("entries", []):
                eid = entry.get("id")
                text = entry.get("text")
                if eid and text:
                    flat.append(
                        {
                            "id": eid,
                            "text": text,
                            "type": entry.get("type", group_label.lower()),
                            "norm": _normalize_stat_text(text),
                        }
                    )
        return flat

    return _load_cached(cache_key, _CACHE_TTL_STATS, _fetch)


_NUM_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize_stat_text(text: str) -> str:
    """Normalize a mod line into a comparable template with '#' placeholders."""
    cleaned = re.sub(
        r"\s*\((?:implicit|enchant|crafted|fractured|rune|desecrated|augmented|mutated|scourge)\)\s*$",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\[([^\]|]+)\|([^\]]+)\]", r"\2", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]", r"\1", cleaned)
    # Replace numeric values with '#'
    cleaned = re.sub(r"(?<![a-zA-Z])[+-]?\d+(?:\.\d+)?(?=%|\b)", "#", cleaned)
    cleaned = re.sub(r"\+#", "#", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def find_matching_stats(
    query_text: str,
    game: str = "poe2",
    preferred_type: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Find the best matching official PoE trade stat IDs for a mod string or phrase."""
    stats = get_stats_index(game)
    norm_q = _normalize_stat_text(query_text)
    q_tokens = set(_WORD_RE.findall(norm_q))
    if not q_tokens:
        return []

    type_priority = {
        "pseudo": 4,
        "explicit": 3,
        "implicit": 2,
        "enchant": 1,
        "crafted": 1,
        "rune": 1,
        "fractured": 1,
    }

    scored: list[tuple[float, dict[str, str]]] = []
    for entry in stats:
        enorm = entry["norm"]
        etype = entry.get("type", "")
        score = 0.0

        if enorm == norm_q:
            score = 100.0
        elif norm_q in enorm:
            score = 65.0 + (len(norm_q) / max(len(enorm), 1)) * 20.0
        else:
            etokens = set(_WORD_RE.findall(enorm))
            overlap = q_tokens & etokens
            if not overlap:
                continue
            recall = len(overlap) / len(q_tokens)
            precision = len(overlap) / max(len(etokens), 1)
            if recall < 0.5:
                continue
            score = recall * 45.0 + precision * 20.0

        if preferred_type and etype == preferred_type:
            score += 8.0
        else:
            score += type_priority.get(etype, 0) * 0.5

        scored.append((score, entry))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = []
    seen_ids: set[str] = set()
    for score, entry in scored:
        if entry["id"] in seen_ids:
            continue
        seen_ids.add(entry["id"])
        results.append(
            {
                "id": entry["id"],
                "text": entry["text"],
                "type": entry["type"],
                "score": round(score, 1),
            }
        )
        if len(results) >= limit:
            break
    return results


def is_poe_item_text(text: str) -> bool:
    """Detect whether pasted text looks like a Ctrl+C item from PoE 1 or PoE 2."""
    if not text:
        return False
    return ("Rarity:" in text and "--------" in text) or text.strip().startswith("Item Class:")


def parse_clipboard_item(raw_text: str) -> dict[str, Any]:
    """Parse PoE 1 / PoE 2 Ctrl+C or Ctrl+Alt+C item text into structured data."""
    text = raw_text.replace("\r\n", "\n").strip()
    sections = [
        [line.strip() for line in block.split("\n") if line.strip()]
        for block in text.split("--------")
    ]
    sections = [s for s in sections if s]

    parsed: dict[str, Any] = {
        "item_class": "",
        "rarity": "Unknown",
        "name": "",
        "base_type": "",
        "item_level": None,
        "quality": None,
        "sockets": "",
        "corrupted": False,
        "unidentified": False,
        "mirrored": False,
        "mods": [],
        "raw": text,
    }

    if not sections:
        return parsed

    # Section 0: Header (Item Class, Rarity, Name, Base Type)
    header = sections[0]
    name_lines: list[str] = []
    for line in header:
        if line.startswith("Item Class:"):
            parsed["item_class"] = line.split(":", 1)[1].strip()
        elif line.startswith("Rarity:"):
            parsed["rarity"] = line.split(":", 1)[1].strip()
        else:
            name_lines.append(line)

    if len(name_lines) >= 2:
        parsed["name"] = name_lines[0]
        parsed["base_type"] = name_lines[1]
    elif len(name_lines) == 1:
        parsed["name"] = name_lines[0]
        parsed["base_type"] = name_lines[0]

    # Skip lines that are metadata, headers, flavor, or instructions
    meta_prefixes = (
        "Requirements:",
        "Level:",
        "Str:",
        "Dex:",
        "Int:",
        "Item Level:",
        "Quality:",
        "Sockets:",
        "Stack Size:",
        "Armour:",
        "Evasion Rating:",
        "Energy Shield:",
        "Ward:",
        "Block:",
        "Physical Damage:",
        "Elemental Damage:",
        "Chaos Damage:",
        "Critical Strike Chance:",
        "Critical Hit Chance:",
        "Attacks per Second:",
        "Weapon Range:",
        "Spirit:",
        "Reload Time:",
        "Charm Slots:",
        "Area Level:",
        "Map Tier:",
        "Waystone Tier:",
        "Item Quantity:",
        "Item Rarity:",
        "Monster Pack Size:",
        "Right click",
        "Left click",
        "Place into",
        "Travel to",
        "Note:",
        "{ ",
    )

    mod_sections: list[list[str]] = []
    for block in sections[1:]:
        is_meta_block = False
        for line in block:
            if line.startswith("Item Level:"):
                m = re.search(r"(\d+)", line)
                if m:
                    parsed["item_level"] = int(m.group(1))
                is_meta_block = True
            elif line.startswith("Quality:"):
                m = re.search(r"(\d+)", line)
                if m:
                    parsed["quality"] = int(m.group(1))
                is_meta_block = True
            elif line.startswith("Sockets:"):
                parsed["sockets"] = line.split(":", 1)[1].strip()
                is_meta_block = True
            elif line == "Corrupted":
                parsed["corrupted"] = True
                is_meta_block = True
            elif line == "Unidentified":
                parsed["unidentified"] = True
                is_meta_block = True
            elif line == "Mirrored":
                parsed["mirrored"] = True
                is_meta_block = True
            elif line.startswith(meta_prefixes):
                is_meta_block = True

        if is_meta_block:
            continue

        # Filter out pure flavor text blocks (common at bottom of uniques)
        if parsed["rarity"] == "Unique" and block == sections[-1]:
            has_digits = any(re.search(r"\d", l) for l in block)
            has_tag = any(
                re.search(r"\((implicit|enchant|rune|crafted|fractured)\)", l, re.I)
                for l in block
            )
            if not has_digits and not has_tag and len(block) <= 4:
                continue

        mod_sections.append(block)

    for block in mod_sections:
        for line in block:
            # Skip PoE Alt-copy tier header lines like "{ Prefix Modifier ... }"
            if line.startswith("{") and line.endswith("}"):
                continue
            mod_type = "explicit"
            tag_match = re.search(
                r"\((implicit|enchant|crafted|fractured|rune|desecrated)\)\s*$",
                line,
                flags=re.IGNORECASE,
            )
            if tag_match:
                mod_type = tag_match.group(1).lower()

            clean_line = re.sub(
                r"\s*\((?:implicit|enchant|crafted|fractured|rune|desecrated|augmented)\)\s*$",
                "",
                line,
                flags=re.IGNORECASE,
            ).strip()

            nums = [float(x) for x in _NUM_RE.findall(clean_line)]
            avg_val = None
            if len(nums) == 1:
                avg_val = nums[0]
            elif len(nums) >= 2:
                avg_val = round(sum(nums[:2]) / 2.0, 2)

            parsed["mods"].append(
                {
                    "text": clean_line,
                    "raw_line": line,
                    "type": mod_type,
                    "values": nums,
                    "value": avg_val,
                    "suggested_min": (
                        math.floor(avg_val * 0.8) if avg_val is not None and avg_val > 0 else None
                    ),
                }
            )

    return parsed


def enrich_item_with_stat_ids(parsed_item: dict[str, Any], game: str = "poe2") -> dict[str, Any]:
    """Attach official GGG stat IDs to each parsed mod on an item."""
    enriched = dict(parsed_item)
    mods_out = []
    for mod in parsed_item.get("mods", []):
        m = dict(mod)
        try:
            matches = find_matching_stats(
                mod["text"], game=game, preferred_type=mod.get("type"), limit=2
            )
            if matches and matches[0]["score"] >= 55.0:
                m["stat_id"] = matches[0]["id"]
                m["stat_label"] = matches[0]["text"]
                m["match_score"] = matches[0]["score"]
            else:
                m["stat_id"] = None
                m["stat_label"] = None
                m["match_score"] = matches[0]["score"] if matches else 0.0
        except TradeError:
            m["stat_id"] = None
            m["stat_label"] = None
            m["match_score"] = 0.0
        mods_out.append(m)
    enriched["mods"] = mods_out
    return enriched


def build_trade_query(
    *,
    name: str | None = None,
    base_type: str | None = None,
    term: str | None = None,
    rarity: str | None = None,
    stat_filters: list[dict[str, Any]] | None = None,
    min_ilvl: int | None = None,
    corrupted: bool | None = None,
    max_price: float | None = None,
    price_currency: str | None = None,
    online_only: bool = True,
    game: str = "poe2",
) -> dict[str, Any]:
    """Build a valid GGG PoE 1 / PoE 2 trade search JSON payload."""
    query: dict[str, Any] = {
        "status": {"option": "available" if online_only else "any"},
        "stats": [{"type": "and", "filters": []}],
    }

    if term:
        query["term"] = term.strip()
    if name:
        query["name"] = name.strip()
    if base_type:
        query["type"] = base_type.strip()

    filters: dict[str, Any] = {}

    if rarity and rarity.lower() in ("normal", "magic", "rare", "unique", "nonunique"):
        filters.setdefault("type_filters", {"filters": {}})["filters"]["rarity"] = {
            "option": rarity.lower()
        }

    if min_ilvl is not None or corrupted is not None:
        misc_f = filters.setdefault("misc_filters", {"filters": {}})["filters"]
        if min_ilvl is not None:
            misc_f["ilvl"] = {"min": int(min_ilvl)}
        if corrupted is not None:
            misc_f["corrupted"] = {"option": "true" if corrupted else "false"}

    if max_price is not None:
        price_obj: dict[str, Any] = {"max": float(max_price)}
        if price_currency:
            price_obj["option"] = price_currency.lower()
        filters.setdefault("trade_filters", {"filters": {}})["filters"]["price"] = price_obj

    if filters:
        query["filters"] = filters

    if stat_filters:
        built_stats = []
        for sf in stat_filters:
            sid = sf.get("id")
            if not sid:
                continue
            val: dict[str, Any] = {}
            if sf.get("min") is not None and sf.get("min") != "":
                val["min"] = float(sf["min"])
            if sf.get("max") is not None and sf.get("max") != "":
                val["max"] = float(sf["max"])
            entry: dict[str, Any] = {"id": sid, "disabled": False}
            if val:
                entry["value"] = val
            built_stats.append(entry)
        if built_stats:
            query["stats"] = [{"type": "and", "filters": built_stats}]

    return {
        "query": query,
        "sort": {"price": "asc"},
    }


def search_trade(
    query_payload: dict[str, Any],
    game: str = "poe2",
    league: str = "Standard",
    max_results: int = 10,
) -> dict[str, Any]:
    """Execute search -> fetch on the official PoE 1 or PoE 2 trade API."""
    game = "poe2" if game == "poe2" else "poe1"
    enc_league = urllib.parse.quote(league, safe="")

    if game == "poe2":
        search_url = f"{_api_base(game)}/search/poe2/{enc_league}"
    else:
        search_url = f"{_api_base(game)}/search/{enc_league}"

    search_resp = _http_json(search_url, method="POST", payload=query_payload)
    query_id = search_resp.get("id", "")
    result_ids: list[str] = search_resp.get("result", [])
    total = int(search_resp.get("total", len(result_ids)))
    web_url = _web_search_url(game, league, query_id) if query_id else ""

    if not result_ids:
        return {
            "game": game,
            "league": league,
            "query_id": query_id,
            "total": 0,
            "trade_url": web_url,
            "summary": None,
            "listings": [],
        }

    batch = result_ids[: max(1, min(int(max_results), 10))]
    ids_csv = ",".join(batch)
    fetch_url = f"{_api_base(game)}/fetch/{ids_csv}?query={urllib.parse.quote(query_id)}"
    if game == "poe2":
        fetch_url += "&realm=poe2"

    fetch_resp = _http_json(fetch_url, method="GET")
    raw_items = fetch_resp.get("result", [])

    listings: list[dict[str, Any]] = []
    prices_by_currency: dict[str, list[float]] = {}

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        listing = entry.get("listing", {}) or {}
        item = entry.get("item", {}) or {}
        price = listing.get("price") or {}
        account = listing.get("account") or {}
        online_info = account.get("online")

        amount = price.get("amount")
        currency = price.get("currency", "")
        if isinstance(amount, (int, float)) and currency:
            prices_by_currency.setdefault(currency, []).append(float(amount))

        status = "offline"
        if isinstance(online_info, dict):
            status = online_info.get("status") or "online"
        elif online_info:
            status = "online"

        item_name = " ".join(
            part for part in [item.get("name", ""), item.get("typeLine", "")] if part
        ).strip()

        listings.append(
            {
                "id": entry.get("id", ""),
                "name": item_name or item.get("baseType", "Unknown Item"),
                "base_type": item.get("baseType", ""),
                "ilvl": item.get("ilvl"),
                "corrupted": bool(item.get("corrupted")),
                "icon": item.get("icon", ""),
                "rarity": item.get("rarity", ""),
                "price_amount": amount,
                "price_currency": currency,
                "price_type": price.get("type", ""),
                "indexed": listing.get("indexed", ""),
                "seller_account": account.get("name", ""),
                "seller_ign": account.get("lastCharacterName", ""),
                "status": status,
                "whisper": listing.get("whisper", ""),
                "implicit_mods": item.get("implicitMods", []) or [],
                "explicit_mods": item.get("explicitMods", []) or [],
                "enchant_mods": item.get("enchantMods", []) or [],
                "rune_mods": item.get("runeMods", []) or [],
                "fractured_mods": item.get("fracturedMods", []) or [],
            }
        )

    summary = None
    if prices_by_currency:
        # Pick the most common currency among fetched listings
        top_currency, vals = max(prices_by_currency.items(), key=lambda kv: len(kv[1]))
        summary = {
            "currency": top_currency,
            "min": min(vals),
            "median": round(statistics.median(vals), 2),
            "max": max(vals),
            "sample_count": len(vals),
            "currencies": {
                cur: {
                    "count": len(v),
                    "min": min(v),
                    "median": round(statistics.median(v), 2),
                }
                for cur, v in prices_by_currency.items()
            },
        }

    return {
        "game": game,
        "league": league,
        "query_id": query_id,
        "total": total,
        "trade_url": web_url,
        "summary": summary,
        "listings": listings,
    }


def price_check_parsed_item(
    parsed_item: dict[str, Any],
    *,
    game: str = "poe2",
    league: str = "Standard",
    selected_stats: list[dict[str, Any]] | None = None,
    use_base_type: bool = True,
    online_only: bool = True,
) -> dict[str, Any]:
    """Build and execute a live price-check search for a parsed item."""
    rarity = (parsed_item.get("rarity") or "").strip()
    name = parsed_item.get("name", "").strip()
    base_type = parsed_item.get("base_type", "").strip()

    if rarity == "Unique":
        payload = build_trade_query(
            name=name or None,
            base_type=base_type if base_type and base_type != name else None,
            stat_filters=selected_stats,
            corrupted=True if parsed_item.get("corrupted") else None,
            online_only=online_only,
            game=game,
        )
    elif rarity in ("Currency", "Gem", "Divination Card"):
        payload = build_trade_query(
            base_type=base_type or name or None,
            online_only=online_only,
            game=game,
        )
    else:
        # Rare / Magic / Normal: search by selected stat filters (+ optional base type)
        stat_filters = selected_stats
        if stat_filters is None:
            # Auto-pick up to 4 matched explicit/implicit mods at 80% roll floor
            enriched = enrich_item_with_stat_ids(parsed_item, game=game)
            stat_filters = []
            for mod in enriched.get("mods", []):
                if mod.get("stat_id"):
                    stat_filters.append(
                        {
                            "id": mod["stat_id"],
                            "min": mod.get("suggested_min"),
                        }
                    )
                if len(stat_filters) >= 4:
                    break
        payload = build_trade_query(
            base_type=base_type if (use_base_type and base_type) else None,
            stat_filters=stat_filters,
            online_only=online_only,
            game=game,
        )

    result = search_trade(payload, game=game, league=league, max_results=10)
    result["query_payload"] = payload
    return result
