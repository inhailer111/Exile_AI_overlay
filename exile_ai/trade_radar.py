"""Dynamic, on-demand Path of Exile Trade Radar (zero static recipes, zero 24/7 polling).

Combines three real-time market velocity & profit signals:
  1. Live poe.ninja Exchange Volume (`volumePrimaryValue`) + 7d sparkline momentum
  2. Dynamic Stash Spikes & Live Meta Gem/Cluster Flips (computed live from poe.ninja)
  3. On-demand Live PoE Trade Instant-Buyout Listing-Age ("Turnover") Probe + Seller Sales Tracker
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import statistics
import time
import urllib.parse
import urllib.request
from typing import Any

from .config import DATA_DIR, ensure_dirs
from .poe_trade import TradeError, build_trade_query, search_trade

CACHE_TTL = 10 * 60  # 10 min cache for fast repeated filtering (bypassed with refresh=True)
_RAW_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

EXCHANGE_CATEGORIES = (
    "Currency",
    "Fragment",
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

STASH_CATEGORIES = (
    "SkillGem",
    "ClusterJewel",
    "UniqueFlask",
    "UniqueJewel",
    "UniqueAccessory",
    "UniqueArmour",
    "UniqueWeapon",
    "Invitation",
)

LISTINGS_SNAPSHOT_FILE = DATA_DIR / "radar_listings_snapshot.json"


def _fetch_json(url: str, timeout: int = 12) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ExileAI-Overlay/2.1 (local-radar)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _fetch_raw_overview(
    league: str, category: str, is_exchange: bool, force_refresh: bool = False
) -> dict[str, Any]:
    now = time.time()
    kind = "exch" if is_exchange else "stash"
    key = f"radar_{kind}_{league.lower()}_{category.lower()}"
    if not force_refresh:
        cached = _RAW_CACHE.get(key)
        if cached and (now - cached[0]) < CACHE_TTL:
            return cached[1]

    enc = urllib.parse.quote(league, safe="")
    if is_exchange:
        url = (
            f"https://poe.ninja/poe1/api/economy/exchange/current/overview"
            f"?league={enc}&type={category}"
        )
    else:
        url = (
            f"https://poe.ninja/poe1/api/economy/stash/current/item/overview"
            f"?league={enc}&type={category}"
        )
    try:
        raw = _fetch_json(url)
    except Exception:
        return {}
    if raw and raw.get("lines"):
        _RAW_CACHE[key] = (now, raw)
    return raw


def _parse_exchange_items(raw: dict[str, Any], category: str, div_chaos: float) -> list[dict[str, Any]]:
    items_by_id: dict[str, dict[str, Any]] = {}
    for it in raw.get("items", []):
        if it.get("id"):
            items_by_id[it["id"]] = it
    for it in (raw.get("core") or {}).get("items", []):
        if it.get("id") and it["id"] not in items_by_id:
            items_by_id[it["id"]] = it

    out: list[dict[str, Any]] = []
    for line in raw.get("lines", []):
        iid = line.get("id", "")
        meta = items_by_id.get(iid, {})
        name = meta.get("name") or iid
        chaos = line.get("primaryValue")
        if not name or chaos is None:
            continue
        chaos_f = float(chaos)
        vol = float(line.get("volumePrimaryValue") or 0.0)
        spark = line.get("sparkline") or {}
        change_7d = float(spark.get("totalChange") or 0.0)
        unit_vol = round(vol / chaos_f, 1) if chaos_f > 0 else 0.0
        out.append(
            {
                "name": name,
                "base_type": "",
                "category": meta.get("category") or category,
                "source": "exchange",
                "chaos": round(chaos_f, 2),
                "divine": round(chaos_f / div_chaos, 2) if div_chaos > 0 else None,
                "volume_chaos": round(vol, 1),
                "unit_volume": unit_vol,
                "change_7d": round(change_7d, 1),
                "listing_count": None,
                "details": f"~{int(unit_vol):,} units/hr · {int(vol):,}c vol" if vol >= 10 else "Low exchange vol",
                "velocity_tier": (
                    "blazing" if vol >= 25000 else ("fast" if vol >= 4000 else ("moderate" if vol >= 500 else "slow"))
                ),
            }
        )
    return out


def _parse_stash_items(raw: dict[str, Any], category: str, div_chaos: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in raw.get("lines", []):
        name = line.get("name", "")
        chaos = line.get("chaosValue")
        if not name or chaos is None:
            continue
        chaos_f = float(chaos)
        div_val = line.get("divineValue")
        listing_count = int(line.get("listingCount") or line.get("count") or 0)
        spark = line.get("sparkLine") or {}
        change_7d = float(spark.get("totalChange") or 0.0)
        base = line.get("baseType") or ""
        variant = str(line.get("variant") or "")
        extra = []
        if base and base != name:
            extra.append(base)
        if variant:
            extra.append(variant)
        if line.get("corrupted"):
            extra.append("Corrupted")
        if line.get("links"):
            extra.append(f"{line['links']}L")
        if listing_count:
            extra.append(f"{listing_count} listed")

        out.append(
            {
                "name": name,
                "base_type": base,
                "variant": variant,
                "gem_level": line.get("gemLevel"),
                "gem_quality": line.get("gemQuality"),
                "corrupted": bool(line.get("corrupted")),
                "level_req": line.get("levelRequired"),
                "category": category,
                "source": "stash",
                "chaos": round(chaos_f, 2),
                "divine": round(float(div_val), 2) if div_val is not None else (round(chaos_f / div_chaos, 2) if div_chaos > 0 else None),
                "volume_chaos": 0.0,
                "unit_volume": 0.0,
                "change_7d": round(change_7d, 1),
                "listing_count": listing_count,
                "details": " · ".join(extra),
                "velocity_tier": (
                    "fast" if listing_count >= 120 else ("moderate" if listing_count >= 35 else "slow")
                ),
            }
        )
    return out


def _get_divine_and_gcp_rates(currency_raw: dict[str, Any]) -> tuple[float, float]:
    items_by_id = {it.get("id"): it.get("name", "") for it in currency_raw.get("items", []) if it.get("id")}
    div_c = 200.0
    gcp_c = 2.5
    for line in currency_raw.get("lines", []):
        nm = items_by_id.get(line.get("id", ""), "").lower()
        val = line.get("primaryValue")
        if val is None:
            continue
        if nm == "divine orb":
            div_c = float(val)
        elif nm == "gemcutter's prism":
            gcp_c = float(val)
    return div_c, gcp_c


def scan_market(
    *,
    league: str = "Covens",
    mode: str = "fastest",
    category: str = "all",
    min_chaos: float = 2.0,
    max_chaos: float = 5000.0,
    limit: int = 30,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """On-demand dynamic market scan (no static recipes).

    Modes:
      - 'fastest': Highest live Exchange trade volume & velocity (Faustus Currency Exchange)
      - 'spikes':  Biggest rising 7d momentum with real liquidity across Exchange + Stash
      - 'flips':   Dynamic live Skill Gem (20/0->20/20, 20/20->21/20) & hot Cluster Base margins
    """
    mode = (mode or "fastest").lower().strip()
    cat_filter = (category or "all").strip()

    tasks: list[tuple[str, bool]] = [("Currency", True)]
    seen = {("Currency", True)}

    if mode == "fastest":
        for c in EXCHANGE_CATEGORIES:
            if (c, True) not in seen:
                tasks.append((c, True))
                seen.add((c, True))
    elif mode == "flips":
        for c, is_ex in [("SkillGem", False), ("ClusterJewel", False), ("Essence", True), ("Fossil", True)]:
            if (c, is_ex) not in seen:
                tasks.append((c, is_ex))
                seen.add((c, is_ex))
    else:  # spikes (scans both exchange + stash!)
        for c in EXCHANGE_CATEGORIES:
            if (c, True) not in seen:
                tasks.append((c, True))
                seen.add((c, True))
        for c in STASH_CATEGORIES:
            if (c, False) not in seen:
                tasks.append((c, False))
                seen.add((c, False))

    raws: dict[tuple[str, bool], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = {
            pool.submit(_fetch_raw_overview, league, c, is_ex, force_refresh): (c, is_ex)
            for c, is_ex in tasks
        }
        for fut, key in futs.items():
            try:
                raws[key] = fut.result()
            except Exception:
                raws[key] = {}

    div_chaos, gcp_chaos = _get_divine_and_gcp_rates(raws.get(("Currency", True), {}))

    results: list[dict[str, Any]] = []

    if mode == "fastest":
        for c in EXCHANGE_CATEGORIES:
            rows = _parse_exchange_items(raws.get((c, True), {}), c, div_chaos)
            for r in rows:
                if r["name"].lower() in ("chaos orb", "divine orb"):
                    continue
                if cat_filter != "all" and cat_filter.lower() not in (c.lower(), r["category"].lower()):
                    continue
                if r["chaos"] < min_chaos or r["chaos"] > max_chaos:
                    continue
                if r["volume_chaos"] < 150:
                    continue
                # Velocity score rewards high volume + positive momentum
                mom_mult = 1.0 + max(-0.25, min(0.6, r["change_7d"] / 100.0))
                r["score"] = round(r["volume_chaos"] * mom_mult, 1)
                results.append(r)
        results.sort(key=lambda x: (x["score"], x["volume_chaos"]), reverse=True)

    elif mode == "spikes":
        all_rows: list[dict[str, Any]] = []
        for c in EXCHANGE_CATEGORIES:
            for r in _parse_exchange_items(raws.get((c, True), {}), c, div_chaos):
                if r["volume_chaos"] >= 600 and r["change_7d"] >= 10.0:
                    r["score"] = round(r["change_7d"] * (1.0 + min(4.0, r["volume_chaos"] / 5000.0)), 1)
                    all_rows.append(r)
        for c in STASH_CATEGORIES:
            for r in _parse_stash_items(raws.get((c, False), {}), c, div_chaos):
                # Require real market depth (listing_count >= 25) to filter noisy low-supply spikes!
                lc = r["listing_count"] or 0
                if lc >= 25 and r["change_7d"] >= 12.0:
                    # Cap extreme low-base % jumps so high-depth real movers rank cleanly at top
                    eff_chg = min(250.0, r["change_7d"])
                    depth_mult = 1.0 + min(5.0, lc / 60.0)
                    r["score"] = round(eff_chg * depth_mult, 1)
                    all_rows.append(r)

        for r in all_rows:
            if cat_filter != "all" and cat_filter.lower() not in r["category"].lower():
                continue
            if r["chaos"] < min_chaos or r["chaos"] > max_chaos:
                continue
            results.append(r)
        results.sort(key=lambda x: (x["score"], x["change_7d"]), reverse=True)

    elif mode == "flips":
        # 1. Dynamic Meta Skill Gem flips (20/0 -> 20/20 via GCPs, or 20/20 -> 21/20 Vaal EV!)
        gem_rows = _parse_stash_items(raws.get(("SkillGem", False), {}), "SkillGem", div_chaos)
        by_gem: dict[str, dict[str, dict[str, Any]]] = {}
        for g in gem_rows:
            if (g["listing_count"] or 0) < 12:
                continue
            v = g.get("variant") or ""
            if v in ("20", "20/20", "21/20c", "21/23c", "1/20"):
                by_gem.setdefault(g["name"], {})[v] = g

        gcp20_cost = round(20.0 * gcp_chaos, 1)
        for gname, variants in by_gem.items():
            # Flip A: Buy 20/0 + 20 GCP -> Sell 20/20
            g20 = variants.get("20")
            g2020 = variants.get("20/20")
            if g20 and g2020 and (g2020["listing_count"] or 0) >= 20:
                cost = g20["chaos"] + gcp20_cost
                profit = g2020["chaos"] - cost
                if profit >= 15.0 and min_chaos <= g2020["chaos"] <= max_chaos:
                    roi = round((profit / max(1.0, cost)) * 100.0, 0)
                    results.append(
                        {
                            "name": gname,
                            "base_type": "",
                            "category": "Gem 20/20 Flip",
                            "source": "dynamic_flip",
                            "chaos": g2020["chaos"],
                            "divine": g2020["divine"],
                            "est_cost": round(cost, 1),
                            "est_profit": round(profit, 1),
                            "roi_pct": roi,
                            "change_7d": g2020["change_7d"],
                            "listing_count": g2020["listing_count"],
                            "details": (
                                f"20/0 ({g20['chaos']:.0f}c) + 20 GCP ({gcp20_cost:.0f}c) → 20/20 ({g2020['chaos']:.0f}c) · "
                                f"+{profit:.0f}c ({int(roi)}% ROI) · {g2020['listing_count']} listed"
                            ),
                            "velocity_tier": "fast" if (g2020["listing_count"] or 0) >= 60 else "moderate",
                            "score": round(profit * (1.0 + min(2.0, (g2020["listing_count"] or 0) / 80.0)), 1),
                        }
                    )
            # Flip B: Level/Vaal 20/20 -> 21/20c (~12.5% Vaal hit rate, +12.5% stays 20/20)
            g2120 = variants.get("21/20c")
            if g2020 and g2120 and (g2120["listing_count"] or 0) >= 20:
                # Conservative EV: 1/8 chance to hit 21/20c, 5/8 chance to stay ~20/20c (~60% value)
                ev = (0.125 * g2120["chaos"]) + (0.625 * g2020["chaos"] * 0.65)
                cost = g2020["chaos"] + 1.0  # +1 Vaal Orb
                profit = ev - cost
                if profit >= 25.0 and min_chaos <= g2120["chaos"] <= max_chaos:
                    roi = round((profit / max(1.0, cost)) * 100.0, 0)
                    results.append(
                        {
                            "name": gname,
                            "base_type": "",
                            "category": "Gem Vaal 21/20 EV",
                            "source": "dynamic_flip",
                            "chaos": g2120["chaos"],
                            "divine": g2120["divine"],
                            "est_cost": round(cost, 1),
                            "est_profit": round(profit, 1),
                            "roi_pct": roi,
                            "change_7d": g2120["change_7d"],
                            "listing_count": g2120["listing_count"],
                            "details": (
                                f"Vaal 20/20 ({g2020['chaos']:.0f}c) → 21/20c ({g2120['chaos']:.0f}c) · "
                                f"EV +{profit:.0f}c/gem · {g2120['listing_count']} listed"
                            ),
                            "velocity_tier": "fast" if (g2120["listing_count"] or 0) >= 50 else "moderate",
                            "score": round(profit * (1.0 + min(2.0, (g2120["listing_count"] or 0) / 60.0)), 1),
                        }
                    )

        # 2. Hot high-demand Cluster Jewel bases (ilvl 84+ with strong depth & value)
        cl_rows = _parse_stash_items(raws.get(("ClusterJewel", False), {}), "ClusterJewel", div_chaos)
        for cl in cl_rows:
            if (cl["listing_count"] or 0) < 25:
                continue
            if cl["chaos"] < max(15.0, min_chaos) or cl["chaos"] > max_chaos:
                continue
            if cl["change_7d"] >= 0 or (cl["listing_count"] or 0) >= 60:
                score = cl["chaos"] * (1.0 + max(0.0, cl["change_7d"] / 40.0)) * min(2.5, (cl["listing_count"] or 0) / 50.0)
                results.append(
                    {
                        "name": f"{cl['base_type']}: {cl['name']}",
                        "base_type": cl["base_type"],
                        "category": "Hot Cluster Base",
                        "source": "dynamic_flip",
                        "chaos": cl["chaos"],
                        "divine": cl["divine"],
                        "change_7d": cl["change_7d"],
                        "listing_count": cl["listing_count"],
                        "details": f"{cl['variant']} · ilvl {cl.get('level_req') or '?'} · {cl['listing_count']} listed",
                        "velocity_tier": "fast" if (cl["listing_count"] or 0) >= 80 else "moderate",
                        "score": round(score, 1),
                    }
                )

        if cat_filter != "all":
            results = [r for r in results if cat_filter.lower() in r["category"].lower()]
        results.sort(key=lambda x: x["score"], reverse=True)

    return {
        "ok": True,
        "league": league,
        "mode": mode,
        "category": cat_filter,
        "divine_chaos": round(div_chaos, 1),
        "gcp_chaos": round(gcp_chaos, 2),
        "scanned_at": time.time(),
        "total_matches": len(results),
        "items": results[:limit],
    }


def _outlier_safe_median(values: list[float]) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    if len(vals) >= 4:
        # Drop lowest 1 (price fixer) and highest 1 (outlier)
        vals = vals[1:-1]
    return round(float(statistics.median(vals)), 2)


def _parse_iso_age_minutes(iso_str: str) -> float | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - dt).total_seconds() / 60.0
        return max(0.0, age)
    except Exception:
        return None


def probe_live_turnover(
    *,
    term: str,
    game: str = "poe1",
    league: str = "Covens",
    status: str = "securable",
) -> dict[str, Any]:
    """Measure real-world sales velocity on Path of Exile Trade!

    Queries the cheapest 10 Instant Buyout listings and computes their median listing age:
      - If the cheapest 10 listings were all posted < 20 min ago, old cheap listings are
        being bought out immediately -> BLAZING FAST turnover!
      - If the cheapest listings have been sitting for 24h+, turnover is SLOW / STALE.
    """
    term = term.strip()
    if not term:
        raise ValueError("Item name / term is required")

    payload = build_trade_query(term=term, game=game, online_only=True)
    payload["query"]["status"] = {"option": status}
    res = search_trade(payload, game=game, league=league, max_results=10)
    listings = res.get("listings") or []

    ages_min: list[float] = []
    prices_by_cur: dict[str, list[float]] = {}
    for l in listings:
        age = _parse_iso_age_minutes(str(l.get("indexed") or ""))
        if age is not None:
            ages_min.append(age)
        amt = l.get("price_amount")
        cur = l.get("price_currency")
        if amt is not None and cur:
            prices_by_cur.setdefault(str(cur), []).append(float(amt))

    med_age = round(statistics.median(ages_min), 1) if ages_min else None
    min_age = round(min(ages_min), 1) if ages_min else None

    if med_age is None:
        speed_label = "No listings"
        speed_tier = "none"
    elif med_age <= 20:
        speed_label = f"🔥 Blazing Fast (~{int(round(med_age))}m median age)"
        speed_tier = "blazing"
    elif med_age <= 120:
        speed_label = f"⚡ Fast (~{int(round(med_age))}m median age)"
        speed_tier = "fast"
    elif med_age <= 720:
        speed_label = f"🟡 Moderate (~{round(med_age / 60.0, 1)}h median age)"
        speed_tier = "moderate"
    else:
        speed_label = f"🧊 Slow / Stale (~{round(med_age / 60.0, 1)}h median age)"
        speed_tier = "slow"

    # Dominant currency outlier-safe median
    dom_cur = max(prices_by_cur.items(), key=lambda kv: len(kv[1]))[0] if prices_by_cur else ""
    dom_prices = prices_by_cur.get(dom_cur, [])
    med_price = _outlier_safe_median(dom_prices) if dom_prices else None
    min_price = round(min(dom_prices), 2) if dom_prices else None

    return {
        "ok": True,
        "term": term,
        "league": league,
        "status": status,
        "total_listings": res.get("total", 0),
        "sampled": len(listings),
        "median_age_min": med_age,
        "newest_age_min": min_age,
        "speed_tier": speed_tier,
        "speed_label": speed_label,
        "price_currency": dom_cur,
        "min_price": min_price,
        "median_price": med_price,
        "trade_url": res.get("trade_url", ""),
    }


def check_my_listings(
    *,
    account: str,
    game: str = "poe1",
    league: str = "Covens",
    status: str = "any",
) -> dict[str, Any]:
    """On-demand public seller listing checker & automatic sold-item detector (from poe-craft-radar)."""
    acct = account.strip()
    if not acct:
        raise ValueError("PoE account name is required (e.g. Boxicorn#5753)")

    payload = {
        "query": {
            "status": {"option": status},
            "filters": {
                "trade_filters": {
                    "filters": {
                        "account": {"input": acct},
                    }
                }
            },
        },
        "sort": {"price": "asc"},
    }
    res = search_trade(payload, game=game, league=league, max_results=20)
    listings = res.get("listings") or []

    # Load previous snapshot to detect disappeared (likely sold!) items
    ensure_dirs()
    prev_map: dict[str, dict[str, Any]] = {}
    if LISTINGS_SNAPSHOT_FILE.is_file():
        try:
            snap = json.loads(LISTINGS_SNAPSHOT_FILE.read_text(encoding="utf-8"))
            if snap.get("account", "").lower() == acct.lower() and snap.get("league") == league:
                prev_map = snap.get("items", {})
        except Exception:
            pass

    cur_map: dict[str, dict[str, Any]] = {}
    items_out: list[dict[str, Any]] = []
    for l in listings:
        lid = str(l.get("id") or "")
        entry = {
            "id": lid,
            "name": l.get("name", "Unknown Item"),
            "price_amount": l.get("price_amount"),
            "price_currency": l.get("price_currency") or "",
            "indexed": l.get("indexed") or "",
            "age_min": _parse_iso_age_minutes(str(l.get("indexed") or "")),
        }
        if lid:
            cur_map[lid] = entry
        items_out.append(entry)

    # Items present in previous snapshot but gone now -> likely sold!
    likely_sold = [v for k, v in prev_map.items() if k not in cur_map]

    try:
        LISTINGS_SNAPSHOT_FILE.write_text(
            json.dumps(
                {
                    "account": acct,
                    "league": league,
                    "checked_at": time.time(),
                    "items": cur_map,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass

    return {
        "ok": True,
        "account": acct,
        "league": league,
        "total_active": res.get("total", len(items_out)),
        "shown": len(items_out),
        "items": items_out,
        "likely_sold": likely_sold,
        "trade_url": res.get("trade_url", ""),
    }
