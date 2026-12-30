"""Fast cached poe.ninja economy price lookup for Path of Exile 1 (zero GGG rate limits)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import time
import urllib.parse
import urllib.request
from typing import Any

from .config import DATA_DIR, ensure_dirs

log = logging.getLogger("exile_ai.poe_ninja")

CACHE_TTL = 30 * 60  # 30 minutes
_MEM_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}

EXCHANGE_TYPES = (
    "Currency",
    "Fragment",
    "Scarab",
    "DivinationCard",
    "Essence",
    "Fossil",
    "Oil",
    "DeliriumOrb",
    "Tattoo",
    "Omen",
    "Artifact",
    "AllflameEmber",
)
STASH_TYPES = (
    "UniqueWeapon",
    "UniqueArmour",
    "UniqueAccessory",
    "UniqueFlask",
    "UniqueJewel",
    "UniqueMap",
    "SkillGem",
    "ClusterJewel",
    "Invitation",
)


def _fetch_json(url: str, timeout: int = 12) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ExileAI-Overlay/2.0 (local-companion)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _load_category(league: str, category: str, is_exchange: bool) -> list[dict[str, Any]]:
    now = time.time()
    kind = "exch" if is_exchange else "stash"
    key = f"ninja_v2_{kind}_{league.lower()}_{category.lower()}"
    cached = _MEM_CACHE.get(key)
    if cached and (now - cached[0]) < CACHE_TTL:
        return cached[1]

    ensure_dirs()
    disk = DATA_DIR / f"cache_{key}.json"
    if disk.is_file() and (now - disk.stat().st_mtime) < CACHE_TTL:
        try:
            data = json.loads(disk.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                _MEM_CACHE[key] = (disk.stat().st_mtime, data)
                return data
        except (OSError, json.JSONDecodeError) as exc:
            log.debug("Ignoring stale/corrupt poe.ninja cache %s: %s", disk.name, exc)

    enc_league = urllib.parse.quote(league, safe="")
    if is_exchange:
        url = (
            f"https://poe.ninja/poe1/api/economy/exchange/current/overview"
            f"?league={enc_league}&type={category}"
        )
    else:
        url = (
            f"https://poe.ninja/poe1/api/economy/stash/current/item/overview"
            f"?league={enc_league}&type={category}"
        )

    try:
        raw = _fetch_json(url)
    except Exception as exc:
        log.warning("poe.ninja fetch failed (%s/%s): %s", league, category, exc)
        return []

    rows: list[dict[str, Any]] = []
    if is_exchange:
        items_by_id: dict[str, dict[str, Any]] = {}
        for item in raw.get("items", []):
            if item.get("id"):
                items_by_id[item["id"]] = item
        for item in (raw.get("core") or {}).get("items", []):
            if item.get("id") and item["id"] not in items_by_id:
                items_by_id[item["id"]] = item

        for line in raw.get("lines", []):
            item_id = line.get("id", "")
            meta = items_by_id.get(item_id, {})
            name = meta.get("name") or item_id
            chaos = line.get("primaryValue")
            if name and chaos is not None:
                subcat = meta.get("category") or category
                vol = line.get("volumePrimaryValue")
                details = f"vol {int(vol):,}c" if isinstance(vol, (int, float)) and vol >= 100 else ""
                rows.append(
                    {
                        "name": name,
                        "category": subcat,
                        "chaos": round(float(chaos), 2),
                        "divine": None,
                        "details": details,
                    }
                )
    else:
        for line in raw.get("lines", []):
            name = line.get("name", "")
            base = line.get("baseType", "")
            chaos = line.get("chaosValue")
            div = line.get("divineValue")
            if name and chaos is not None:
                extra = []
                if base and base != name:
                    extra.append(base)
                if line.get("variant"):
                    extra.append(str(line["variant"]))
                if line.get("gemLevel"):
                    extra.append(f"Lv{line['gemLevel']}/{line.get('gemQuality', 0)}%")
                if line.get("corrupted"):
                    extra.append("Corrupted")
                if line.get("links"):
                    extra.append(f"{line['links']}L")
                rows.append(
                    {
                        "name": name,
                        "base": base,
                        "category": category,
                        "chaos": round(float(chaos), 2),
                        "divine": round(float(div), 2) if div is not None else None,
                        "details": " · ".join(extra),
                    }
                )

    if rows:
        _MEM_CACHE[key] = (now, rows)
        try:
            disk.write_text(json.dumps(rows), encoding="utf-8")
        except OSError as exc:
            log.debug("Could not write poe.ninja disk cache %s: %s", disk.name, exc)
    return rows


def lookup_ninja_price(
    query: str,
    league: str = "Standard",
    categories: tuple[str, ...] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Search poe.ninja economy prices across Currency, Uniques, Gems, Fragments, etc."""
    q = query.strip().lower()
    if not q:
        return {"league": league, "query": query, "matches": []}

    exch_cats = [c for c in EXCHANGE_TYPES if not categories or c in categories]
    stash_cats = [c for c in STASH_TYPES if not categories or c in categories]

    tasks: list[tuple[str, bool]] = [("Currency", True)]
    seen = {("Currency", True)}
    for c in exch_cats:
        if (c, True) not in seen:
            tasks.append((c, True))
            seen.add((c, True))
    for c in stash_cats:
        if (c, False) not in seen:
            tasks.append((c, False))
            seen.add((c, False))

    loaded: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_load_category, league, cat, is_ex): (cat, is_ex) for cat, is_ex in tasks}
        for fut, key in futs.items():
            try:
                loaded[key] = fut.result()
            except Exception:
                loaded[key] = []

    div_chaos = None
    for row in loaded.get(("Currency", True), []):
        if row["name"].lower() == "divine orb":
            div_chaos = row["chaos"]
            break

    matches: list[tuple[int, dict[str, Any]]] = []
    for cat in exch_cats:
        for row in loaded.get((cat, True), []):
            nl = row["name"].lower()
            if nl == q:
                matches.append((100, row))
            elif q in nl:
                matches.append((70, row))

    for cat in stash_cats:
        for row in loaded.get((cat, False), []):
            nl = row["name"].lower()
            bl = (row.get("base") or "").lower()
            if nl == q:
                matches.append((100, row))
            elif q in nl:
                matches.append((70, row))
            elif bl and q in bl:
                matches.append((45, row))

    matches.sort(key=lambda pair: (pair[0], pair[1].get("chaos", 0)), reverse=True)
    out = []
    for _score, item in matches[:limit]:
        entry = dict(item)
        if entry.get("divine") is None and div_chaos and entry.get("chaos"):
            entry["divine"] = round(entry["chaos"] / div_chaos, 2)
        out.append(entry)

    return {
        "league": league,
        "query": query,
        "divine_chaos": div_chaos,
        "matches": out,
    }
