"""Dynamic, on-demand Path of Exile Profit & ROI Trade Radar (zero static recipes, zero 24/7 polling).

Discovers live, mathematically scored profit opportunities from the current league economy:
  1. Consistent Faustus & Harvest Arbitrage (spread-adjusted Zero-RNG Splinter/Shard assemblies,
     Divination Card full-set turn-ins, exact Markov KEEP-set Deafening & Corrupted Essence rerolls,
     Boss Fragment Harvest swaps, and liquid 3-to-1 Essence/Oil vendor flips — NO fake unweighted Fossil/Deli EV!)
  2. Live Skill Gem Plays (Off-hand 1/0->20/20 leveling, 20/0+GCP->20/20, Eternal Lab Transfigured EV, Vaal 21/20 EV)
  3. Dynamic Profit Crafting (High-demand Cluster Jewel bases & Unique roll/Vaal flips with live material costs)
  4. High-Velocity Mapping & Boss Drops (Faustus Exchange volume x 7d momentum)
  5. On-demand Live PoE Trade Instant-Buyout Listing-Age ("Turnover") Probe & Seller Sales Tracker
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import math
import statistics
import time
import urllib.parse
import urllib.request
from typing import Any

from .config import DATA_DIR, ensure_dirs
from .poe_trade import TradeError, build_trade_query, search_trade

log = logging.getLogger("exile_ai.trade_radar")

CACHE_TTL = 3 * 60  # 3 min cache (bypassed immediately on Sync Now / force_refresh)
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

# Official 3-to-1 vendor Oil upgrade ladder
OIL_LADDER = (
    "Clear Oil",
    "Sepia Oil",
    "Amber Oil",
    "Verdant Oil",
    "Teal Oil",
    "Azure Oil",
    "Indigo Oil",
    "Violet Oil",
    "Crimson Oil",
    "Black Oil",
    "Opalescent Oil",
    "Silver Oil",
    "Golden Oil",
)

# Realistic Faustus Exchange buy/sell slippage buffers (8% round-trip: 4% buy + 4% sell).
# Raw Chaos / Divine Orb rewards carry 0% sell slippage since they are direct cash.
ARB_BUY_SPREAD = 1.04
ARB_SELL_SPREAD = 0.96

# Zero-RNG Splinter / Shard -> Full Item assemblies (verified PoE 1 stack sizes)
SPLINTER_ASSEMBLIES: tuple[tuple[str, int, str, str], ...] = (
    ("Simulacrum Splinter", 300, "Simulacrum", "Fragment"),
    ("Fracturing Shard", 20, "Fracturing Orb", "Currency"),
    ("Crescent Splinter", 10, "The Maven's Writ", "Fragment"),
    ("Timeless Eternal Empire Splinter", 100, "Timeless Eternal Emblem", "Fragment"),
    ("Timeless Karui Splinter", 100, "Timeless Karui Emblem", "Fragment"),
    ("Timeless Vaal Splinter", 100, "Timeless Vaal Emblem", "Fragment"),
    ("Timeless Templar Splinter", 100, "Timeless Templar Emblem", "Fragment"),
    ("Timeless Maraketh Splinter", 100, "Timeless Maraketh Emblem", "Fragment"),
    ("Ritual Splinter", 100, "Ritual Vessel", "Fragment"),
    ("Mirror Shard", 20, "Mirror of Kalandra", "Currency"),
)

# Zero-RNG static-reward Divination Card full-set turn-ins (card, stack, reward_name, reward_qty, reward_kind)
# reward_kind: 'cash' (Chaos/Divine Orb, 0% sell spread) | 'currency' | 'divcard' | 'unique'
DIV_CARD_SETS: tuple[tuple[str, int, str, int, str], ...] = (
    ("The Fortunate", 12, "Divine Orb", 2, "cash"),
    ("Divine Beauty", 12, "Divine Orb", 7, "cash"),
    ("The Sephirot", 11, "Divine Orb", 10, "cash"),
    ("Brother's Gift", 1, "Divine Orb", 5, "cash"),
    ("The Wrath", 8, "Chaos Orb", 10, "cash"),
    ("The Scout", 8, "Exalted Orb", 7, "currency"),
    ("Alluring Bounty", 7, "Exalted Orb", 10, "currency"),
    ("Abandoned Wealth", 5, "Exalted Orb", 3, "currency"),
    ("The Saint's Treasure", 10, "Exalted Orb", 2, "currency"),
    ("The Hoarder", 12, "Exalted Orb", 1, "currency"),
    ("The Union", 7, "Gemcutter's Prism", 10, "currency"),
    ("The Seeker", 9, "Orb of Annulment", 3, "currency"),
    ("The Inventor", 6, "Vaal Orb", 10, "currency"),
    ("No Traces", 9, "Orb of Scouring", 30, "currency"),
    ("Lucky Connections", 7, "Orb of Fusing", 20, "currency"),
    ("Seven Years Bad Luck", 13, "Mirror Shard", 1, "currency"),
    ("Unrequited Love", 16, "Mirror Shard", 19, "currency"),
    ("House of Mirrors", 9, "Mirror of Kalandra", 1, "currency"),
    ("The Patient", 8, "The Nurse", 1, "divcard"),
    ("The Nurse", 8, "The Doctor", 1, "divcard"),
    ("The Immortal", 10, "House of Mirrors", 1, "divcard"),
    ("The Doctor", 8, "Headhunter", 1, "unique"),
    ("The Apothecary", 5, "Mageblood", 1, "unique"),
    ("The Shieldbearer", 8, "The Squire", 1, "unique"),
    ("The Offspring", 7, "Ryslatha's Coil", 1, "unique"),
    ("The Escape", 5, "Seven-League Step", 1, "unique"),
    ("Love Through Ice", 4, "Unnatural Instinct", 1, "unique"),
    ("The Hunger", 9, "Taste of Hate", 1, "unique"),
)

# Harvest Boss Fragment Swaps (verified PoE 1 Horticrafting costs & pools)
# Deterministic 2-way pairs (800 Vivid LF per fragment, 100% guaranteed output):
UBER_ELDER_PAIRS: tuple[tuple[str, str, int, str], ...] = (
    ("Fragment of Terror", "Fragment of Emptiness", 800, "vivid"),
    ("Fragment of Shape", "Fragment of Knowledge", 800, "vivid"),
)
# Uniform 4-fragment sets (500 LF per fragment, exact 1-in-3 uniform roll among other 3):
UNIFORM_FRAG_SETS: tuple[tuple[str, tuple[str, ...], int, str], ...] = (
    (
        "Shaper Fragments",
        ("Fragment of the Hydra", "Fragment of the Phoenix", "Fragment of the Minotaur", "Fragment of the Chimera"),
        500,
        "wild",
    ),
    (
        "Elder Fragments",
        ("Fragment of Enslavement", "Fragment of Eradication", "Fragment of Constriction", "Fragment of Purification"),
        500,
        "primal",
    ),
    (
        "Conqueror Crests",
        ("Al-Hezmin's Crest", "Baran's Crest", "Drox's Crest", "Veritania's Crest"),
        500,
        "vivid",
    ),
)

SPECIAL_CORRUPTED_ESSENCES: tuple[str, ...] = (
    "Essence of Horror",
    "Essence of Insanity",
    "Essence of Hysteria",
    "Essence of Delirium",
)

LISTINGS_SNAPSHOT_FILE = DATA_DIR / "radar_listings_snapshot.json"


def _fetch_json(url: str, timeout: int = 12) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ExileAI-Overlay/2.2 (local-radar)",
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
    except Exception as exc:
        log.warning("poe.ninja radar fetch failed (%s/%s): %s", league, category, exc)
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
                "divine": (
                    round(float(div_val), 2)
                    if div_val is not None
                    else (round(chaos_f / div_chaos, 2) if div_chaos > 0 else None)
                ),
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


def _get_material_rates(currency_raw: dict[str, Any]) -> dict[str, float]:
    items_by_id = {it.get("id"): it.get("name", "") for it in currency_raw.get("items", []) if it.get("id")}
    rates = {
        "divine": 225.0,
        "gcp": 2.5,
        "alt": 0.11,
        "scour": 0.7,
        "vaal": 0.6,
        "vivid": 0.04,
        "primal": 0.05,
        "wild": 0.05,
    }
    mapping = {
        "divine orb": "divine",
        "gemcutter's prism": "gcp",
        "orb of alteration": "alt",
        "orb of scouring": "scour",
        "vaal orb": "vaal",
        "vivid crystallised lifeforce": "vivid",
        "primal crystallised lifeforce": "primal",
        "wild crystallised lifeforce": "wild",
    }
    for line in currency_raw.get("lines", []):
        nm = items_by_id.get(line.get("id", ""), "").lower()
        val = line.get("primaryValue")
        if val is not None and nm in mapping:
            rates[mapping[nm]] = float(val)
    return rates


def _fmt_price(c_val: float, div_c: float) -> str:
    if c_val >= div_c * 0.85:
        return f"{round(c_val / div_c, 2)} div (~{int(round(c_val))}c)"
    if c_val >= 10:
        return f"{int(round(c_val))}c"
    return f"{round(c_val, 1)}c"


def _make_list_pricing(sell_c: float, div_c: float, est_cost: float | None = None) -> dict[str, str]:
    if sell_c <= 0:
        return {}
    fast_c = max(1.0, sell_c * 0.94)
    prem_c = sell_c * 1.15
    max_craft = est_cost if (est_cost is not None and est_cost > 0) else max(1.0, sell_c * 0.65)
    return {
        "fast_sell": _fmt_price(fast_c, div_c),
        "market": _fmt_price(sell_c, div_c),
        "premium": _fmt_price(prem_c, div_c),
        "max_craft_cost": _fmt_price(max_craft, div_c),
    }


def _velocity_weight(tier: str) -> float:
    return {"blazing": 2.2, "fast": 1.6, "moderate": 1.0, "slow": 0.55}.get(tier, 1.0)


def _consistency_weight(tier: str) -> float:
    return {
        "guaranteed": 1.32,
        "low_var": 1.12,
        "medium_var": 0.90,
        "high_var": 0.78,
    }.get(tier, 1.0)


def _compute_opportunity_score(
    profit_c: float,
    roi_pct: float,
    velocity_tier: str,
    change_7d: float = 0.0,
    consistency_tier: str = "low_var",
) -> float:
    """Balanced ranking score: Profit x log(ROI) x Sell Speed x Consistency x gentle momentum."""
    p = max(1.0, profit_c)
    r_mult = 1.0 + math.log1p(max(0.0, min(600.0, roi_pct))) / 2.2
    v_mult = _velocity_weight(velocity_tier)
    c_mult = _consistency_weight(consistency_tier)
    m_mult = 1.0 + max(-0.15, min(0.35, change_7d / 120.0))
    return round(p * r_mult * v_mult * c_mult * m_mult, 1)


def _solve_markov_keep_sets(
    pool_size: int,
    cheapest: dict[str, Any],
    liquid_candidates: list[dict[str, Any]],
    stack_qty: int,
    lf_cost_per_roll: float,
    buy_spread: float = ARB_BUY_SPREAD,
    sell_spread: float = ARB_SELL_SPREAD,
) -> list[dict[str, Any]]:
    """Exact Markov-chain EV solver for uniform Harvest rerolls.

    For a uniform pool of `pool_size` distinct items where we start with a stack of
    `stack_qty` units of `cheapest` (outside KEEP set K of size k):
      - Hit probability per reroll:  p = k / (pool_size - 1)
      - Expected rerolls to hit K:   E[rolls] = (pool_size - 1) / k
      - Expected net sell revenue:   stack_qty * sell_spread * mean(price[i] for i in K)
      - Expected total cost:         stack_qty * cheapest.chaos * buy_spread + lf_cost_per_roll * E[rolls]
    Returns all positive-net KEEP configurations sorted by k (1..min(8, len)).
    """
    if pool_size < 2 or not liquid_candidates:
        return []
    ranked = sorted(
        [c for c in liquid_candidates if c["name"] != cheapest["name"] and c["chaos"] > 0],
        key=lambda x: x["chaos"],
        reverse=True,
    )
    if not ranked:
        return []

    base_buy_stack = cheapest["chaos"] * stack_qty * buy_spread
    results: list[dict[str, Any]] = []
    max_k = min(8, len(ranked))
    for k in range(1, max_k + 1):
        keep = ranked[:k]
        avg_rolls = (pool_size - 1.0) / float(k)
        exp_lf = lf_cost_per_roll * avg_rolls
        in_cost = base_buy_stack + exp_lf
        avg_sell_unit = sum(x["chaos"] for x in keep) / float(k)
        net_sell = avg_sell_unit * stack_qty * sell_spread
        net_profit = net_sell - in_cost
        if net_profit <= 0:
            continue
        roi = (net_profit / max(1.0, in_cost)) * 100.0
        # Max safe raw buy price per unit on Faustus before buy-spread eats the edge
        max_buy_unit = (net_sell - exp_lf) / max(1.0, stack_qty * buy_spread)
        results.append(
            {
                "k": k,
                "keep": keep,
                "avg_rolls": round(avg_rolls, 2),
                "exp_lf": round(exp_lf, 1),
                "in_cost": round(in_cost, 1),
                "net_sell": round(net_sell, 1),
                "profit": round(net_profit, 1),
                "roi_pct": round(roi, 1),
                "avg_sell_unit": round(avg_sell_unit, 2),
                "max_buy_unit": round(max_buy_unit, 2),
            }
        )
    return results


def scan_profit_playbook(
    *,
    league: str = "Standard",
    method: str = "all",
    effort: str = "all",
    min_budget: float = 2.0,
    max_budget: float = 5000.0,
    sort_by: str = "score",
    limit: int = 40,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Master dynamic ROI & fast-seller playbook (ZERO static recipes, starts as low as 2c!).

    Methods: 'all' | 'arbitrage' | 'craft' | 'gems' | 'farm'
    Effort:  'all' | 'low' | 'medium' | 'high'
    Sort:    'score' | 'profit' | 'roi' | 'speed'
    """
    method_f = (method or "all").lower().strip()
    effort_f = (effort or "all").lower().strip()
    sort_f = (sort_by or "score").lower().strip()

    # Only fetch the poe.ninja endpoints actually required for the selected method so live syncs stay super fast!
    if method_f == "arbitrage":
        tasks = [
            ("Currency", True),
            ("Fragment", True),
            ("DivinationCard", True),
            ("Essence", True),
            ("Oil", True),
            ("UniqueAccessory", False),
            ("UniqueArmour", False),
            ("UniqueJewel", False),
            ("UniqueFlask", False),
            ("UniqueWeapon", False),
        ]
    elif method_f == "gems":
        tasks = [("Currency", True), ("SkillGem", False)]
    elif method_f == "craft":
        tasks = [("Currency", True), ("ClusterJewel", False)]
    elif method_f == "farm":
        tasks = [(c, True) for c in EXCHANGE_CATEGORIES]
    else:
        tasks = [(c, True) for c in EXCHANGE_CATEGORIES]
        tasks.extend((c, False) for c in STASH_CATEGORIES)

    raws: dict[tuple[str, bool], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = {
            pool.submit(_fetch_raw_overview, league, c, is_ex, force_refresh): (c, is_ex)
            for c, is_ex in tasks
        }
        for fut, key in futs.items():
            try:
                raws[key] = fut.result()
            except Exception as exc:
                log.warning("Radar overview task %s failed: %s", key, exc)
                raws[key] = {}

    # Compute actual freshness timestamp from underlying cache entries
    now_ts = time.time()
    cache_timestamps = []
    for c, is_ex in tasks:
        ckey = f"radar_{'exch' if is_ex else 'stash'}_{league.lower()}_{c.lower()}"
        ent = _RAW_CACHE.get(ckey)
        if ent:
            cache_timestamps.append(ent[0])
    data_ts = min(cache_timestamps) if cache_timestamps else now_ts
    cache_age_sec = max(0, int(round(now_ts - data_ts)))

    rates = _get_material_rates(raws.get(("Currency", True), {}))
    div_c = rates["divine"]
    gcp_c = rates["gcp"]

    opps: list[dict[str, Any]] = []

    # =========================================================================
    # 1. CONSISTENT FAUSTUS & HARVEST ARBITRAGE (Spread-Adjusted, Zero Fake RNG!)
    # =========================================================================
    # Pre-parse Exchange & Unique maps needed across arbitrage strategies
    cur_rows = _parse_exchange_items(raws.get(("Currency", True), {}), "Currency", div_c)
    frag_rows = _parse_exchange_items(raws.get(("Fragment", True), {}), "Fragment", div_c)
    div_rows = _parse_exchange_items(raws.get(("DivinationCard", True), {}), "DivinationCard", div_c)
    ess_rows = _parse_exchange_items(raws.get(("Essence", True), {}), "Essence", div_c)
    oil_rows = _parse_exchange_items(raws.get(("Oil", True), {}), "Oil", div_c)

    cur_map = {x["name"]: x for x in cur_rows}
    frag_map = {x["name"]: x for x in frag_rows}
    div_map = {x["name"]: x for x in div_rows}
    exch_all = {**cur_map, **frag_map}

    # Uncorrupted floor prices for static-reward unique Divination Cards
    unique_map: dict[str, dict[str, Any]] = {}
    for ucat in ("UniqueAccessory", "UniqueArmour", "UniqueJewel", "UniqueFlask", "UniqueWeapon"):
        for u in _parse_stash_items(raws.get((ucat, False), {}), ucat, div_c):
            if u.get("corrupted") or (u.get("details") and "6L" in u["details"]):
                continue
            prev = unique_map.get(u["name"])
            if not prev or u["chaos"] < prev["chaos"]:
                unique_map[u["name"]] = u

    # 1a. ZERO-RNG Splinter & Shard -> Full Item Assembly (e.g. 300x Simulacrum Splinter -> Simulacrum, 20x Fracturing Shard -> Fracturing Orb)
    for spl_name, qty, out_name, out_cat in SPLINTER_ASSEMBLIES:
        si = exch_all.get(spl_name)
        oi = exch_all.get(out_name)
        if not si or not oi or si["chaos"] <= 0 or oi["chaos"] <= 0:
            continue
        if si["volume_chaos"] < 300 or oi["volume_chaos"] < 500:
            continue
        raw_in = qty * si["chaos"]
        adj_in = round(raw_in * ARB_BUY_SPREAD, 1)
        adj_out = round(oi["chaos"] * ARB_SELL_SPREAD, 1)
        profit = round(adj_out - adj_in, 1)
        if profit < 10.0:
            continue
        roi = round((profit / max(1.0, adj_in)) * 100.0, 1)
        max_buy_unit = round((adj_out / (qty * ARB_BUY_SPREAD)), 2)
        vel = oi["velocity_tier"]
        opps.append(
            {
                "id": f"arb_splinter_{out_name.lower().replace(' ', '_')[:22]}",
                "name": f"Zero-RNG Assembly: {qty}× {spl_name} → {out_name}",
                "search_term": out_name,
                "method_group": "arbitrage",
                "category": "Zero-RNG Assembly",
                "consistency_tier": "guaranteed",
                "consistency_label": "🟢 Zero-RNG",
                "max_buy_unit": f"≤ {max_buy_unit:.2f}c / {spl_name.split()[-1].lower()}",
                "effort": "low",
                "velocity_tier": vel,
                "velocity_label": f"Faustus {int(oi['volume_chaos']):,}c/hr vol",
                "input_cost": adj_in,
                "sell_price": adj_out,
                "profit": profit,
                "roi_pct": roi,
                "change_7d": oi["change_7d"],
                "chaos": oi["chaos"],
                "divine": oi["divine"],
                "list_pricing": _make_list_pricing(oi["chaos"], div_c, adj_in),
                "summary": f"Buy {qty}× {spl_name} (~{si['chaos']:.2f}c ea, net w/ spread {adj_in:.0f}c) → auto-combines into 1× {out_name} (net sell {adj_out:.0f}c) = +{profit:.0f}c guaranteed!",
                "steps": [
                    f"1) Place Faustus Chaos Buy Order for {qty}× {spl_name} at ≤ {max_buy_unit:.2f}c ea (live mid ~{si['chaos']:.2f}c; NEVER pay above {max_buy_unit:.2f}c!).",
                    f"2) Withdraw the {qty} stack into your inventory — it automatically combines into 1× {out_name} (zero clicks, zero RNG!).",
                    f"3) Cash out {out_name} on Faustus at ~{_fmt_price(oi['chaos'], div_c)} ({int(oi['volume_chaos']):,}c/hr live liquidity).",
                ],
                "tips": [
                    "100% Zero-RNG — profit is already discounted by an 8% Faustus buy/sell spread buffer!",
                    "Place Buy Orders slightly above top buyer so they fill passively while you run maps.",
                ],
                "est_note": f"Input vol: {int(si['volume_chaos']):,}c/hr · Output vol: {int(oi['volume_chaos']):,}c/hr · 8% spread baked in",
                "score": _compute_opportunity_score(profit, roi, vel, oi["change_7d"], "guaranteed"),
            }
        )

    # 1b. ZERO-RNG Divination Card Full-Set Turn-Ins (strictly after spread + real volume!)
    for cname, stack_sz, rname, rqty, rkind in DIV_CARD_SETS:
        ci = div_map.get(cname)
        if not ci or ci["chaos"] <= 0 or ci["volume_chaos"] < 500:
            continue
        if rkind == "cash":
            r_unit = 1.0 if rname == "Chaos Orb" else div_c
            sell_spread = 1.0  # Direct Chaos / Divine Orb cashout has zero sell-side spread!
            out_vol_lbl = "Direct Cash (Div/Chaos)"
            out_vel = "blazing"
        elif rkind == "currency":
            ri = cur_map.get(rname)
            if not ri or ri["volume_chaos"] < 500:
                continue
            r_unit = ri["chaos"]
            sell_spread = ARB_SELL_SPREAD
            out_vol_lbl = f"Faustus {int(ri['volume_chaos']):,}c/hr"
            out_vel = ri["velocity_tier"]
        elif rkind == "divcard":
            ri = div_map.get(rname)
            if not ri or ri["volume_chaos"] < 500:
                continue
            r_unit = ri["chaos"]
            sell_spread = ARB_SELL_SPREAD
            out_vol_lbl = f"Faustus {int(ri['volume_chaos']):,}c/hr"
            out_vel = ri["velocity_tier"]
        elif rkind == "unique":
            ri = unique_map.get(rname)
            if not ri or (ri.get("listing_count") or 0) < 25:
                continue
            r_unit = ri["chaos"]
            sell_spread = ARB_SELL_SPREAD
            out_vol_lbl = f"{ri['listing_count']} listed"
            out_vel = ri["velocity_tier"]
        else:
            continue

        raw_in = stack_sz * ci["chaos"]
        adj_in = round(raw_in * ARB_BUY_SPREAD, 1)
        adj_out = round(rqty * r_unit * sell_spread, 1)
        profit = round(adj_out - adj_in, 1)
        roi = round((profit / max(1.0, adj_in)) * 100.0, 1)
        if profit < 15.0 or roi < 3.5:
            continue
        max_buy_card = round(adj_out / (stack_sz * ARB_BUY_SPREAD), 1)
        # Use slower of card input velocity vs reward velocity
        vel_order = {"blazing": 3, "fast": 2, "moderate": 1, "slow": 0}
        vel = ci["velocity_tier"] if vel_order.get(ci["velocity_tier"], 1) <= vel_order.get(out_vel, 1) else out_vel
        reward_str = f"{rqty}× {rname}" if rqty > 1 else rname
        opps.append(
            {
                "id": f"arb_divset_{cname.lower().replace(' ', '_')[:22]}",
                "name": f"Zero-RNG Div Set: {stack_sz}× {cname} → {reward_str}",
                "search_term": cname,
                "method_group": "arbitrage",
                "category": "Zero-RNG Div Card Set",
                "consistency_tier": "guaranteed",
                "consistency_label": "🟢 Zero-RNG",
                "max_buy_unit": f"≤ {max_buy_card:.1f}c / card",
                "effort": "low",
                "velocity_tier": vel,
                "velocity_label": f"Card {int(ci['volume_chaos']):,}c/hr · {out_vol_lbl}",
                "input_cost": adj_in,
                "sell_price": adj_out,
                "profit": profit,
                "roi_pct": roi,
                "change_7d": ci["change_7d"],
                "chaos": adj_out,
                "divine": round(adj_out / div_c, 2),
                "list_pricing": _make_list_pricing(rqty * r_unit, div_c, adj_in),
                "summary": f"Buy {stack_sz}× {cname} (≤ {max_buy_card:.1f}c ea, live {ci['chaos']:.1f}c) → turn in to Lilly Roth for {reward_str} ({_fmt_price(adj_out, div_c)}) = +{profit:.0f}c net!",
                "steps": [
                    f"1) Place Faustus Buy Order for {stack_sz}× {cname} at ≤ {max_buy_card:.1f}c ea (live mid ~{ci['chaos']:.1f}c; stay below {max_buy_card:.1f}c!).",
                    f"2) Turn in the full stack of {stack_sz} at Lilly Roth in your hideout for guaranteed {reward_str}.",
                    (
                        f"3) Keep the raw {reward_str} — zero resale friction or listing wait!"
                        if rkind == "cash"
                        else f"3) Sell {reward_str} at ~{_fmt_price(rqty * r_unit * 0.96, div_c)} ({out_vol_lbl})."
                    ),
                ],
                "tips": [
                    f"100% Zero-RNG — Max Safe Buy Price is {max_buy_card:.1f}c/card (already includes {'4% buy' if rkind == 'cash' else '8% round-trip'} spread!).",
                    "Check Faustus live ask before instant-buying; using Buy Orders locks in the full margin.",
                ],
                "est_note": f"Card vol: {int(ci['volume_chaos']):,}c/hr · Reward: {_fmt_price(rqty * r_unit, div_c)}",
                "score": _compute_opportunity_score(profit, roi, vel, ci["change_7d"], "guaranteed"),
            }
        )

    # 1c. EXACT MARKOV-CHAIN HARVEST ESSENCE REROLLS (100% Uniform in PoE 1!)
    deaf = [e for e in ess_rows if e["name"].startswith("Deafening Essence of ") and e["chaos"] > 0]
    shriek = {
        e["name"].removeprefix("Shrieking Essence of "): e
        for e in ess_rows
        if e["name"].startswith("Shrieking Essence of ") and e["chaos"] > 0
    }
    deaf_by_kind = {e["name"].removeprefix("Deafening Essence of "): e for e in deaf}
    ess_by_name = {e["name"]: e for e in ess_rows}

    # 1c-i. Special Corrupted Essences (4-item uniform pool: Horror/Insanity/Hysteria/Delirium -> exact 1-in-3!)
    spec_items = [ess_by_name[nm] for nm in SPECIAL_CORRUPTED_ESSENCES if nm in ess_by_name and ess_by_name[nm]["chaos"] > 0]
    if len(spec_items) == 4:
        spec_liquid_in = [x for x in sorted(spec_items, key=lambda e: e["chaos"]) if x["volume_chaos"] >= 200]
        spec_liquid_out = [x for x in spec_items if x["volume_chaos"] >= 300]
        if spec_liquid_in and spec_liquid_out:
            cheapest_sp = spec_liquid_in[0]
            lf_stack = 30.0 * rates["primal"]
            sols = _solve_markov_keep_sets(
                pool_size=4,
                cheapest=cheapest_sp,
                liquid_candidates=spec_liquid_out,
                stack_qty=9,
                lf_cost_per_roll=lf_stack,
            )
            if sols:
                best_sp = max(sols, key=lambda s: s["profit"])
                if best_sp["profit"] >= 10.0:
                    keep_str = ", ".join(
                        f"{x['name'].removeprefix('Essence of ')} ({x['chaos']:.1f}c)" for x in best_sp["keep"]
                    )
                    top_sp = best_sp["keep"][0]
                    opps.append(
                        {
                            "id": "arb_harvest_corrupted_ess",
                            "name": f"Harvest Corrupted Essences (9× {cheapest_sp['name'].removeprefix('Essence of ')} → {top_sp['name'].removeprefix('Essence of ')})",
                            "search_term": top_sp["name"],
                            "method_group": "arbitrage",
                            "category": "Harvest Corrupted Essence (1-in-3)",
                            "consistency_tier": "low_var",
                            "consistency_label": f"🟡 Exact 1-in-3 (~{best_sp['avg_rolls']:.0f} clicks)",
                            "max_buy_unit": f"≤ {best_sp['max_buy_unit']:.1f}c / ess",
                            "effort": "low",
                            "velocity_tier": "fast" if top_sp["volume_chaos"] >= 2000 else "moderate",
                            "velocity_label": f"🔥 {int(top_sp['volume_chaos']):,}c/hr Faustus vol",
                            "input_cost": best_sp["in_cost"],
                            "sell_price": best_sp["net_sell"],
                            "profit": best_sp["profit"],
                            "roi_pct": best_sp["roi_pct"],
                            "change_7d": top_sp["change_7d"],
                            "chaos": best_sp["net_sell"],
                            "divine": round(best_sp["net_sell"] / div_c, 2),
                            "list_pricing": _make_list_pricing(best_sp["avg_sell_unit"], div_c, best_sp["in_cost"] / 9.0),
                            "summary": f"9× {cheapest_sp['name'].removeprefix('Essence of ')} ({cheapest_sp['chaos']:.1f}c ea) + ~{best_sp['avg_rolls']:.0f} clicks ({best_sp['exp_lf']:.1f}c LF) → KEEP {keep_str} = +{best_sp['profit']:.0f}c net after 8% spread!",
                            "steps": [
                                f"1) Buy 9× {cheapest_sp['name']} on Faustus at ≤ {best_sp['max_buy_unit']:.1f}c ea (live {cheapest_sp['chaos']:.1f}c; also check Insanity/Hysteria/Delirium for whichever is cheapest).",
                                f"2) Harvest 'Change a stack of Essences' (30 Primal LF ≈ {lf_stack:.2f}c/click). Corrupted essences ONLY swap among the 4 special essences (exact 1-in-3!).",
                                f"3) STOP & SELL on Faustus as soon as you hit: {keep_str} (avg {best_sp['avg_rolls']:.1f} clicks/stack).",
                            ],
                            "tips": [
                                "Ultra-low variance: only 4 special essences exist, so average clicks to hit is just ~3 rolls!",
                                "Always roll full stacks of 9 — Lifeforce is 30 Primal per stack regardless of stack size.",
                            ],
                            "est_note": f"8% Faustus spread baked in · Primal LF = {rates['primal']:.3f}c · Avg {best_sp['avg_rolls']:.1f} rolls ({best_sp['exp_lf']:.1f}c LF)",
                            "score": _compute_opportunity_score(best_sp["profit"], best_sp["roi_pct"], "fast", top_sp["change_7d"], "low_var"),
                        }
                    )

    # 1c-ii. Standard Deafening Essences (20-item uniform pool -> Exact Markov KEEP-set!)
    if len(deaf) >= 16:
        deaf_sorted = sorted(deaf, key=lambda x: x["chaos"])
        cheap_in = [e for e in deaf_sorted if e["volume_chaos"] >= 300] or deaf_sorted[:3]
        cheapest = cheap_in[0]
        liquid_out = [e for e in deaf if e["volume_chaos"] >= 500]
        lf_stack = 30.0 * rates["primal"]
        sols = _solve_markov_keep_sets(
            pool_size=20,
            cheapest=cheapest,
            liquid_candidates=liquid_out,
            stack_qty=9,
            lf_cost_per_roll=lf_stack,
        )
        if sols:
            # Fast Low-Variance KEEP set: highest profit with avg_rolls <= 5.5 (k >= 4)
            low_var_cands = [s for s in sols if s["avg_rolls"] <= 5.5]
            low_var = max(low_var_cands, key=lambda s: s["profit"]) if low_var_cands else min(sols, key=lambda s: s["avg_rolls"])
            max_ev = max(sols, key=lambda s: s["profit"])

            chosen_variants: list[tuple[str, str, str, dict[str, Any]]] = []
            if low_var["profit"] >= 12.0:
                chosen_variants.append(("low_var", "Fast Low-Var", "low_var", low_var))
            if max_ev["k"] != low_var["k"] and max_ev["profit"] >= max(20.0, low_var["profit"] * 1.28):
                chosen_variants.append(("max_ev", "Max Profit", "medium_var", max_ev))

            cheap_short = cheapest["name"].removeprefix("Deafening Essence of ")
            for tag, title_tag, c_tier, sol in chosen_variants:
                keep_names = ", ".join(
                    f"{x['name'].removeprefix('Deafening Essence of ')} ({x['chaos']:.0f}c)" for x in sol["keep"]
                )
                top_e = sol["keep"][0]
                opps.append(
                    {
                        "id": f"arb_harvest_deaf_{tag}",
                        "name": f"Harvest Deafening Essences ({title_tag} · Keep Top {sol['k']})",
                        "search_term": top_e["name"],
                        "method_group": "arbitrage",
                        "category": f"Harvest Essence ({title_tag})",
                        "consistency_tier": c_tier,
                        "consistency_label": (
                            f"🟡 Exact-Math (~{sol['avg_rolls']:.1f} clicks)"
                            if c_tier == "low_var"
                            else f"🟠 Exact-Math (~{sol['avg_rolls']:.0f} clicks)"
                        ),
                        "max_buy_unit": f"≤ {sol['max_buy_unit']:.1f}c / ess",
                        "effort": "low",
                        "velocity_tier": "blazing",
                        "velocity_label": f"🔥 Faustus Instant ({int(top_e['volume_chaos']):,}c/hr top vol)",
                        "input_cost": sol["in_cost"],
                        "sell_price": sol["net_sell"],
                        "profit": sol["profit"],
                        "roi_pct": sol["roi_pct"],
                        "change_7d": top_e["change_7d"],
                        "chaos": sol["net_sell"],
                        "divine": round(sol["net_sell"] / div_c, 2),
                        "list_pricing": _make_list_pricing(sol["avg_sell_unit"], div_c, sol["in_cost"] / 9.0),
                        "summary": f"9× {cheap_short} ({cheapest['chaos']:.1f}c ea) + ~{sol['avg_rolls']:.1f} clicks ({sol['exp_lf']:.1f}c LF) → KEEP {keep_names} = +{sol['profit']:.0f}c net/stack (after 8% spread!).",
                        "steps": [
                            f"1) Buy cheapest liquid Deafening stacks of 9 on Faustus ({cheap_short} @ {cheapest['chaos']:.1f}c; stay ≤ {sol['max_buy_unit']:.1f}c/ess).",
                            f"2) Harvest 'Change a stack of Essences' (30 Primal LF ≈ {lf_stack:.2f}c/click — exact 1-in-19 uniform odds per roll).",
                            f"3) KEEP & SELL ONLY: {keep_names}. Reroll everything else! (Avg {sol['avg_rolls']:.1f} clicks ≈ {sol['exp_lf']:.1f}c LF).",
                        ],
                        "tips": [
                            "NEVER settle for mid-tier essences — sticking strictly to the exact KEEP list above is what locks in the Markov EV!",
                            "Always reroll full stacks of 9 and run 3–5 stacks in a session to smooth out roll variance.",
                        ],
                        "est_note": f"Exact 20-essence Markov math · 8% Faustus spread baked in · Primal LF = {rates['primal']:.3f}c",
                        "score": _compute_opportunity_score(sol["profit"], sol["roi_pct"], "blazing", top_e["change_7d"], c_tier),
                    }
                )

    # 1d. Harvest Boss Fragment Swaps (Uber Elder 100% Deterministic Pairs + Shaper/Elder/Conqueror Uniform 1-in-3!)
    for f_a, f_b, lf_amt, lf_key in UBER_ELDER_PAIRS:
        ia, ib = frag_map.get(f_a), frag_map.get(f_b)
        if not ia or not ib or ia["volume_chaos"] < 200 or ib["volume_chaos"] < 200:
            continue
        lo, hi = (ia, ib) if ia["chaos"] <= ib["chaos"] else (ib, ia)
        lf_c = lf_amt * rates[lf_key]
        adj_in = round(lo["chaos"] * ARB_BUY_SPREAD + lf_c, 1)
        adj_out = round(hi["chaos"] * ARB_SELL_SPREAD, 1)
        profit = round(adj_out - adj_in, 1)
        if profit >= 5.0:
            roi = round((profit / max(1.0, adj_in)) * 100.0, 1)
            max_buy = round((adj_out - lf_c) / ARB_BUY_SPREAD, 1)
            vel = hi["velocity_tier"]
            opps.append(
                {
                    "id": f"arb_ue_pair_{lo['name'].split()[-1].lower()}",
                    "name": f"Zero-RNG Harvest Swap: {lo['name']} → {hi['name']}",
                    "search_term": hi["name"],
                    "method_group": "arbitrage",
                    "category": "Zero-RNG Fragment Swap",
                    "consistency_tier": "guaranteed",
                    "consistency_label": "🟢 Zero-RNG (100% Swap)",
                    "max_buy_unit": f"≤ {max_buy:.1f}c / frag",
                    "effort": "low",
                    "velocity_tier": vel,
                    "velocity_label": f"Faustus {int(hi['volume_chaos']):,}c/hr vol",
                    "input_cost": adj_in,
                    "sell_price": adj_out,
                    "profit": profit,
                    "roi_pct": roi,
                    "change_7d": hi["change_7d"],
                    "chaos": hi["chaos"],
                    "divine": hi["divine"],
                    "list_pricing": _make_list_pricing(hi["chaos"], div_c, adj_in),
                    "summary": f"Buy {lo['name']} (≤ {max_buy:.1f}c) + {lf_amt} {lf_key.title()} LF ({lf_c:.1f}c) → 100% guaranteed {hi['name']} (net {adj_out:.0f}c) = +{profit:.0f}c/click!",
                    "steps": [
                        f"1) Buy {lo['name']} on Faustus at ≤ {max_buy:.1f}c (live {lo['chaos']:.1f}c).",
                        f"2) Harvest bench: swap {lo['name']} → {hi['name']} ({lf_amt} {lf_key.title()} LF ≈ {lf_c:.1f}c; 100% deterministic pair!).",
                        f"3) Sell {hi['name']} on Faustus at ~{_fmt_price(hi['chaos'], div_c)}.",
                    ],
                    "tips": ["Uber Elder fragments swap strictly within their 2-fragment pair — zero RNG!"],
                    "est_note": f"8% spread baked in · {lf_amt} {lf_key.title()} LF = {lf_c:.1f}c",
                    "score": _compute_opportunity_score(profit * 2.0, roi, vel, hi["change_7d"], "guaranteed"),
                }
            )

    for set_label, members, lf_amt, lf_key in UNIFORM_FRAG_SETS:
        m_items = [frag_map[m] for m in members if m in frag_map and frag_map[m]["chaos"] > 0 and frag_map[m]["volume_chaos"] >= 150]
        if len(m_items) < 4:
            continue
        cheapest_f = min(m_items, key=lambda x: x["chaos"])
        lf_c = lf_amt * rates[lf_key]
        sols = _solve_markov_keep_sets(
            pool_size=4,
            cheapest=cheapest_f,
            liquid_candidates=m_items,
            stack_qty=1,
            lf_cost_per_roll=lf_c,
        )
        if not sols:
            continue
        best_f = max(sols, key=lambda s: s["profit"])
        if best_f["profit"] >= 4.0:
            keep_s = ", ".join(f"{x['name']} ({x['chaos']:.1f}c)" for x in best_f["keep"])
            top_f = best_f["keep"][0]
            opps.append(
                {
                    "id": f"arb_frag_{set_label.lower().replace(' ', '_')}",
                    "name": f"Harvest {set_label} Swap ({cheapest_f['name']} → Keep Top {best_f['k']})",
                    "search_term": top_f["name"],
                    "method_group": "arbitrage",
                    "category": "Harvest Fragment Swap",
                    "consistency_tier": "low_var",
                    "consistency_label": f"🟡 Exact 1-in-3 (~{best_f['avg_rolls']:.1f} clicks)",
                    "max_buy_unit": f"≤ {best_f['max_buy_unit']:.1f}c / frag",
                    "effort": "low",
                    "velocity_tier": top_f["velocity_tier"],
                    "velocity_label": f"Faustus {int(top_f['volume_chaos']):,}c/hr vol",
                    "input_cost": best_f["in_cost"],
                    "sell_price": best_f["net_sell"],
                    "profit": best_f["profit"],
                    "roi_pct": best_f["roi_pct"],
                    "change_7d": top_f["change_7d"],
                    "chaos": best_f["net_sell"],
                    "divine": round(best_f["net_sell"] / div_c, 2),
                    "list_pricing": _make_list_pricing(best_f["avg_sell_unit"], div_c, best_f["in_cost"]),
                    "summary": f"Buy {cheapest_f['name']} (≤ {best_f['max_buy_unit']:.1f}c) + {lf_amt} {lf_key.title()} LF ({lf_c:.1f}c/roll) → KEEP {keep_s} = +{best_f['profit']:.1f}c net!",
                    "steps": [
                        f"1) Buy {cheapest_f['name']} on Faustus at ≤ {best_f['max_buy_unit']:.1f}c (live {cheapest_f['chaos']:.1f}c).",
                        f"2) Harvest swap ({lf_amt} {lf_key.title()} LF ≈ {lf_c:.1f}c/click — exact 1-in-3 uniform odds).",
                        f"3) Stop & sell when hitting: {keep_s}.",
                    ],
                    "tips": ["Only buy fragments at or below Max Safe Buy Price so Faustus spread never eats the profit."],
                    "est_note": f"8% spread baked in · {lf_amt} {lf_key.title()} LF = {lf_c:.1f}c",
                    "score": _compute_opportunity_score(best_f["profit"] * 2.0, best_f["roi_pct"], top_f["velocity_tier"], top_f["change_7d"], "low_var"),
                }
            )

    # 1e. ZERO-RNG Liquid 3-to-1 Shrieking -> Deafening Vendor Arbitrage (BOTH input AND output must be liquid + beat 8% spread!)
    for kind, d_item in deaf_by_kind.items():
        s_item = shriek.get(kind)
        if not s_item or s_item["volume_chaos"] < 150 or d_item["volume_chaos"] < 300:
            continue
        adj_in = round(3.0 * s_item["chaos"] * ARB_BUY_SPREAD, 2)
        adj_out = round(d_item["chaos"] * ARB_SELL_SPREAD, 2)
        profit = round(adj_out - adj_in, 2)
        if profit >= 1.5:
            roi = round((profit / max(0.5, adj_in)) * 100.0, 1)
            max_buy_shriek = round(adj_out / (3.0 * ARB_BUY_SPREAD), 2)
            vel = d_item["velocity_tier"]
            opps.append(
                {
                    "id": f"ess_3to1_{kind.lower()}",
                    "name": f"3→1 Upgrade: {d_item['name']}",
                    "search_term": d_item["name"],
                    "method_group": "arbitrage",
                    "category": "3-to-1 Essence Flip",
                    "consistency_tier": "guaranteed",
                    "consistency_label": "🟢 Zero-RNG",
                    "max_buy_unit": f"≤ {max_buy_shriek:.2f}c / Shrieking",
                    "effort": "low",
                    "velocity_tier": vel,
                    "velocity_label": f"Faustus {int(d_item['volume_chaos']):,}c/hr vol",
                    "input_cost": adj_in,
                    "sell_price": adj_out,
                    "profit": profit,
                    "roi_pct": roi,
                    "change_7d": d_item["change_7d"],
                    "chaos": d_item["chaos"],
                    "divine": d_item["divine"],
                    "list_pricing": _make_list_pricing(d_item["chaos"], div_c, adj_in),
                    "summary": f"Buy 3× Shrieking (≤ {max_buy_shriek:.2f}c ea, net w/ spread {adj_in:.1f}c) → vendor 3-to-1 → sell Deafening (net {adj_out:.1f}c) = +{profit:.1f}c guaranteed.",
                    "steps": [
                        f"1) Place Faustus Buy Order for Shrieking Essence of {kind} at ≤ {max_buy_shriek:.2f}c ea (live {s_item['chaos']:.2f}c; vol {int(s_item['volume_chaos']):,}c/hr).",
                        f"2) Upgrade 3-to-1 in your Essence Tab into {d_item['name']}.",
                        f"3) Cash out {d_item['name']} on Faustus at ~{_fmt_price(d_item['chaos'], div_c)}.",
                    ],
                    "tips": [
                        "Zero RNG — BOTH input and output volumes verified liquid, with 8% Faustus spread already subtracted!",
                    ],
                    "est_note": f"Shrieking vol: {int(s_item['volume_chaos']):,}c/hr · Deafening vol: {int(d_item['volume_chaos']):,}c/hr",
                    "score": _compute_opportunity_score(profit * 5.0, roi, vel, d_item["change_7d"], "guaranteed"),
                }
            )

    # 1f. ZERO-RNG Liquid 3-to-1 Oil Vendor Arbitrage (BOTH sides liquid + beats 8% spread!)
    oil_map = {o["name"]: o for o in oil_rows}
    for i in range(len(OIL_LADDER) - 1):
        lo = oil_map.get(OIL_LADDER[i])
        hi = oil_map.get(OIL_LADDER[i + 1])
        if not lo or not hi or lo["volume_chaos"] < 150 or hi["volume_chaos"] < 200:
            continue
        adj_in = round(3.0 * lo["chaos"] * ARB_BUY_SPREAD, 2)
        adj_out = round(hi["chaos"] * ARB_SELL_SPREAD, 2)
        profit = round(adj_out - adj_in, 2)
        if profit >= 1.5:
            roi = round((profit / max(0.5, adj_in)) * 100.0, 1)
            max_buy_lo = round(adj_out / (3.0 * ARB_BUY_SPREAD), 2)
            vel = hi["velocity_tier"]
            opps.append(
                {
                    "id": f"oil_3to1_{i}",
                    "name": f"3→1 Oil Flip: {lo['name']} → {hi['name']}",
                    "search_term": hi["name"],
                    "method_group": "arbitrage",
                    "category": "3-to-1 Oil Flip",
                    "consistency_tier": "guaranteed",
                    "consistency_label": "🟢 Zero-RNG",
                    "max_buy_unit": f"≤ {max_buy_lo:.2f}c / {lo['name'].split()[0]}",
                    "effort": "low",
                    "velocity_tier": vel,
                    "velocity_label": f"Faustus {int(hi['volume_chaos']):,}c/hr vol",
                    "input_cost": adj_in,
                    "sell_price": adj_out,
                    "profit": profit,
                    "roi_pct": roi,
                    "change_7d": hi["change_7d"],
                    "chaos": hi["chaos"],
                    "divine": hi["divine"],
                    "list_pricing": _make_list_pricing(hi["chaos"], div_c, adj_in),
                    "summary": f"3× {lo['name']} (≤ {max_buy_lo:.2f}c ea, net {adj_in:.1f}c) → vendor 3-to-1 into {hi['name']} (net {adj_out:.1f}c) = +{profit:.1f}c guaranteed.",
                    "steps": [
                        f"1) Buy {lo['name']} via Faustus Buy Order at ≤ {max_buy_lo:.2f}c ea (live {lo['chaos']:.2f}c).",
                        f"2) Vendor 3-to-1 into {hi['name']}.",
                        f"3) Sell {hi['name']} on Faustus at ~{_fmt_price(hi['chaos'], div_c)}.",
                    ],
                    "tips": ["Guaranteed risk-free vendor spread — both tiers verified liquid after 8% spread!"],
                    "est_note": f"Input vol: {int(lo['volume_chaos']):,}c/hr · Output vol: {int(hi['volume_chaos']):,}c/hr",
                    "score": _compute_opportunity_score(profit * 4.0, roi, vel, hi["change_7d"], "guaranteed"),
                }
            )
    # Note: Harvest Fossil & Delirium Orb rerolls are intentionally EXCLUDED from Arbitrage
    # because PoE 1 heavily weights rare Fossils (Faceted/Fractured/Glyphic) and rare Delirium Orbs
    # (Diviner's/Skittering), making uniform-average EV misleading and inconsistent in practice.

    # =========================================================================
    # 2. LIVE SKILL GEM PLAYS (Off-hand 1/0->20/20, GCP 20/20, Vaal 21/20, Lab Transfigured!)
    # =========================================================================
    gem_rows = _parse_stash_items(raws.get(("SkillGem", False), {}), "SkillGem", div_c)
    by_gem: dict[str, dict[str, dict[str, Any]]] = {}
    for g in gem_rows:
        if (g["listing_count"] or 0) < 15:
            continue
        v = g.get("variant") or ""
        if v in ("1", "1/20", "20", "20/20", "21/20c", "21/23c"):
            by_gem.setdefault(g["name"], {})[v] = g

    gcp20_c = round(20.0 * gcp_c, 1)
    gem_opps: list[dict[str, Any]] = []
    for gname, vs in by_gem.items():
        g1 = vs.get("1")
        g120 = vs.get("1/20")
        g20 = vs.get("20")
        g2020 = vs.get("20/20")
        g2120 = vs.get("21/20c")

        # 2a. Off-Hand Weapon Swap Leveling (Buy 1/20 or 1/0 -> Level to 20/20 while mapping! Starts at 2c!)
        if g2020 and (g2020["listing_count"] or 0) >= 35 and g2020["chaos"] >= 20.0:
            buy_base = g120 if (g120 and g120["chaos"] < g2020["chaos"] * 0.6) else g1
            if buy_base:
                in_c = max(2.0, buy_base["chaos"] + (0.0 if buy_base is g120 else gcp20_c))
                profit = round(g2020["chaos"] - in_c, 1)
                if profit >= 18.0:
                    roi = round((profit / in_c) * 100.0, 1)
                    vel = "fast" if (g2020["listing_count"] or 0) >= 70 else "moderate"
                    is_trans = " of " in gname.lower()
                    gem_opps.append(
                        {
                            "id": f"gem_lvl_{gname[:24]}",
                            "name": f"Off-Hand Level: {gname} (→ 20/20)",
                            "search_term": gname,
                            "probe_meta": {"gem_level": 20, "gem_quality": 20},
                            "method_group": "gems",
                            "category": "Off-Hand Gem Leveling",
                            "consistency_tier": "guaranteed",
                            "consistency_label": "🟢 Zero-RNG",
                            "effort": "low",
                            "velocity_tier": vel,
                            "velocity_label": f"{g2020['listing_count']} listed (20/20)",
                            "input_cost": round(in_c, 1),
                            "sell_price": g2020["chaos"],
                            "profit": profit,
                            "roi_pct": roi,
                            "change_7d": g2020["change_7d"],
                            "chaos": g2020["chaos"],
                            "divine": g2020["divine"],
                            "list_pricing": _make_list_pricing(g2020["chaos"], div_c, in_c),
                            "summary": f"Buy {'1/20' if buy_base is g120 else '1/0 + 20 GCP'} (~{in_c:.0f}c) → level 6× in weapon swap → sell 20/20 for {g2020['chaos']:.0f}c (+{profit:.0f}c/gem, +{profit*6:.0f}c per 6-swap!).",
                            "steps": [
                                f"1) Buy 6 copies of {gname} ({'1/20' if buy_base is g120 else '1/0'} @ ~{buy_base['chaos']:.0f}c ea) and socket them in your off-hand weapon swap.",
                                f"2) Map normally until Lv. 20 (zero extra clicks!){'' if buy_base is g120 else f' Quality to 20% with 20 GCP (~{gcp20_c:.0f}c) or vendor Lv20+1GCP if Support.'}",
                                f"3) List clean 20/20 copies at ~{_fmt_price(g2020['chaos'] * 0.94, div_c)} for fast Instant Buyout sale.",
                            ],
                            "tips": [
                                "6× gems in off-hand weapon swap = 6× this profit passively while you map!"
                                + (" Transfigured gem — also great Eternal Lab Divine Font target!" if is_trans else ""),
                            ],
                            "est_note": f"20× GCP ≈ {gcp20_c:.0f}c · {g2020['listing_count']} active 20/20 listings",
                            "score": _compute_opportunity_score(profit, roi, vel, g2020["change_7d"]),
                        }
                    )

        # 2b. Instant 20/0 + 20 GCP -> 20/20 Flip (zero leveling!)
        if g20 and g2020 and (g2020["listing_count"] or 0) >= 25:
            in_c = round(g20["chaos"] + gcp20_c, 1)
            profit = round(g2020["chaos"] - in_c, 1)
            if profit >= 15.0:
                roi = round((profit / max(1.0, in_c)) * 100.0, 1)
                vel = "fast" if (g2020["listing_count"] or 0) >= 60 else "moderate"
                gem_opps.append(
                    {
                        "id": f"gem_gcp_{gname[:24]}",
                        "name": f"Instant 20/20 GCP Flip: {gname}",
                        "search_term": gname,
                        "probe_meta": {"gem_level": 20, "gem_quality": 20},
                        "method_group": "gems",
                        "category": "Instant 20/20 Gem Flip",
                        "consistency_tier": "guaranteed",
                        "consistency_label": "🟢 Zero-RNG",
                        "effort": "low",
                        "velocity_tier": vel,
                        "velocity_label": f"{g2020['listing_count']} listed (20/20)",
                        "input_cost": in_c,
                        "sell_price": g2020["chaos"],
                        "profit": profit,
                        "roi_pct": roi,
                        "change_7d": g2020["change_7d"],
                        "chaos": g2020["chaos"],
                        "divine": g2020["divine"],
                        "list_pricing": _make_list_pricing(g2020["chaos"], div_c, in_c),
                        "summary": f"Buy 20/0 ({g20['chaos']:.0f}c) + 20 GCP ({gcp20_c:.0f}c) → sell 20/20 at {g2020['chaos']:.0f}c (+{profit:.0f}c instant!).",
                        "steps": [
                            f"1) Buy uncorrupted Lv.20/0% {gname} via Instant Buyout (~{g20['chaos']:.0f}c).",
                            f"2) Apply 20× Gemcutter's Prisms (~{gcp20_c:.0f}c on Faustus).",
                            f"3) List immediately at {_fmt_price(g2020['chaos'] * 0.94, div_c)} for Fast Sell (market {g2020['chaos']:.0f}c).",
                        ],
                        "tips": ["Click ⚡ Turnover first to verify 20/20 listings are moving quickly before buying multiple copies."],
                        "est_note": f"GCP = {gcp_c:.2f}c · 20× GCP = {gcp20_c:.0f}c",
                        "score": _compute_opportunity_score(profit * 1.15, roi, vel, g2020["change_7d"]),
                    }
                )

        # 2c. Vaal 20/20 -> 21/20c EV Flip (Medium effort)
        if g2020 and g2120 and (g2120["listing_count"] or 0) >= 25:
            in_c = round(g2020["chaos"] + rates["vaal"], 1)
            # Conservative EV: 1/8 hit 21/20c, 5/8 stay 20/20c (~60% value), 2/8 brick/lvl19
            ev_c = round((0.125 * g2120["chaos"]) + (0.625 * g2020["chaos"] * 0.60), 1)
            profit = round(ev_c - in_c, 1)
            if profit >= 20.0:
                roi = round((profit / max(1.0, in_c)) * 100.0, 1)
                vel = "fast" if (g2120["listing_count"] or 0) >= 55 else "moderate"
                gem_opps.append(
                    {
                        "id": f"gem_vaal_{gname[:24]}",
                        "name": f"Vaal 21/20 EV: {gname}",
                        "search_term": gname,
                        "probe_meta": {"gem_level": 21, "gem_quality": 20},
                        "method_group": "gems",
                        "category": "Vaal 21/20 Gem EV",
                        "consistency_tier": "medium_var",
                        "consistency_label": "🟠 Vaal RNG (1-in-8)",
                        "effort": "medium",
                        "velocity_tier": vel,
                        "velocity_label": f"{g2120['listing_count']} listed (21/20c)",
                        "input_cost": in_c,
                        "sell_price": g2120["chaos"],
                        "profit": profit,
                        "roi_pct": roi,
                        "change_7d": g2120["change_7d"],
                        "chaos": g2120["chaos"],
                        "divine": g2120["divine"],
                        "list_pricing": _make_list_pricing(g2120["chaos"], div_c, in_c),
                        "summary": f"Vaal 20/20 ({g2020['chaos']:.0f}c) → 12.5% hit 21/20c ({g2120['chaos']:.0f}c) · EV +{profit:.0f}c/gem.",
                        "steps": [
                            f"1) Level or buy 6–8 copies of 20/20 {gname} (~{g2020['chaos']:.0f}c ea) to smooth out Vaal RNG.",
                            f"2) Vaal Orb ({rates['vaal']:.1f}c) each copy (~1 in 8 hits Lv.21/20%; ~5 in 8 stay 20/20c).",
                            f"3) List 21/20c jackpots at ~{_fmt_price(g2120['chaos'] * 0.94, div_c)} and recoup costs selling leftover 20/20c copies.",
                        ],
                        "tips": ["Do in batches of 6–8 (or level in weapon swap first) so one unlucky Vaal doesn't eat your bankroll."],
                        "est_note": f"21/20c = {_fmt_price(g2120['chaos'], div_c)} · Vaal = {rates['vaal']:.2f}c",
                        "score": _compute_opportunity_score(profit, roi, vel, g2120["change_7d"]),
                    }
                )

    gem_opps.sort(key=lambda x: x["score"], reverse=True)
    opps.extend(gem_opps[:14])

    # =========================================================================
    # 3. DYNAMIC PROFIT CRAFTING (Hot Cluster Jewels + High-Velocity Uniques!)
    # =========================================================================
    cl_rows = _parse_stash_items(raws.get(("ClusterJewel", False), {}), "ClusterJewel", div_c)
    craft_opps: list[dict[str, Any]] = []
    for cl in cl_rows:
        lc = cl["listing_count"] or 0
        if lc < 30 or cl["chaos"] < 8.0:
            continue
        var = cl.get("variant") or ""
        base_nm = cl["base_type"] or "Cluster Jewel"
        # Skip non-optimal passive counts (like 9-11p Large or 6p Medium) unless ilvl 84 high value
        is_opt = (
            ("8 passives" in var and "Large" in base_nm)
            or (("4 passives" in var or "5 passives" in var) and "Medium" in base_nm)
            or (("2 passives" in var or "3 passives" in var) and "Small" in base_nm)
            or ((cl.get("level_req") or 0) >= 84 and cl["chaos"] >= 35)
        )
        if not is_opt:
            continue
        base_c = cl["chaos"]
        # Estimate rolling mats (~120 Alts or 6 Harvest Reforges ≈ 12-25c for medium, 35-65c for large)
        if "Large" in base_nm:
            roll_mats = round(max(18.0, 45.0 * rates["vivid"] * 6), 1)
            target_sell = round(base_c * 2.1 + 45.0, 1)
            eff = "high" if (cl.get("level_req") or 0) >= 84 else "medium"
        elif "Medium" in base_nm:
            roll_mats = round(max(12.0, 120.0 * rates["alt"]), 1)
            target_sell = round(base_c * 2.2 + 35.0, 1)
            eff = "medium"
        else:
            roll_mats = round(max(8.0, 80.0 * rates["alt"]), 1)
            target_sell = round(base_c * 2.0 + 25.0, 1)
            eff = "low"

        in_c = round(base_c + roll_mats, 1)
        profit = round(target_sell - in_c, 1)
        if profit < 15.0:
            continue
        roi = round((profit / max(1.0, in_c)) * 100.0, 1)
        vel = "fast" if lc >= 90 else "moderate"
        guide = build_craft_guide(
            name=f"{base_nm}: {cl['name']}",
            category="ClusterJewel",
            base_type=base_nm,
            variant=var,
            details=cl["details"],
            chaos=target_sell,
            league=league,
        )
        craft_opps.append(
            {
                "id": f"cl_{cl['name'][:22]}_{var[:6]}",
                "name": f"Craft {base_nm}: {cl['name']} ({var})",
                "search_term": base_nm,
                "method_group": "craft",
                "category": "Cluster Profit Craft",
                "consistency_tier": "high_var" if eff == "high" else "medium_var",
                "consistency_label": "🔴 Craft RNG" if eff == "high" else "🟠 Craft RNG",
                "effort": eff,
                "velocity_tier": vel,
                "velocity_label": f"{lc} bases listed · {cl['change_7d']:+.0f}% 7d",
                "input_cost": in_c,
                "sell_price": target_sell,
                "profit": profit,
                "roi_pct": roi,
                "change_7d": cl["change_7d"],
                "chaos": target_sell,
                "divine": round(target_sell / div_c, 2),
                "list_pricing": _make_list_pricing(target_sell, div_c, in_c),
                "summary": f"Base ~{base_c:.0f}c ({var}, ilvl {cl.get('level_req') or '?'}) + ~{roll_mats:.0f}c mats → rolled target ~{target_sell:.0f}c (+{profit:.0f}c est).",
                "steps": guide["steps"],
                "tips": guide["tips"],
                "est_note": guide["est_note"],
                "score": _compute_opportunity_score(profit, roi, vel, cl["change_7d"]),
            }
        )

    craft_opps.sort(key=lambda x: x["score"], reverse=True)
    opps.extend(craft_opps[:12])

    # =========================================================================
    # 4. HIGH-VELOCITY MAPPING / BOSS DROPS & FAUSTUS SPREADS (Low effort, starts at 2c!)
    # =========================================================================
    farm_opps: list[dict[str, Any]] = []
    for c in EXCHANGE_CATEGORIES:
        for r in _parse_exchange_items(raws.get((c, True), {}), c, div_c):
            if r["name"].lower() in ("chaos orb", "divine orb"):
                continue
            if r["chaos"] < 2.0 or r["volume_chaos"] < 3500:
                continue
            # Estimate conservative ~10% Faustus Buy->Sell spread OR direct farm drop value
            spread_in = round(r["chaos"] * 0.90, 2)
            spread_profit = round(r["chaos"] - spread_in, 2)
            # Bulk stack (e.g. 10x for cheap items, 1x for >40c items)
            qty = 10 if r["chaos"] < 25 else (5 if r["chaos"] < 80 else 1)
            in_c = round(spread_in * qty, 1)
            sell_c = round(r["chaos"] * qty, 1)
            prof_c = round(sell_c - in_c, 1)
            roi = round((prof_c / max(1.0, in_c)) * 100.0, 1)
            vel = r["velocity_tier"]
            guide = build_craft_guide(
                name=r["name"], category=r["category"], chaos=r["chaos"], league=league
            )
            farm_opps.append(
                {
                    "id": f"farm_{r['name'][:24]}",
                    "name": f"{r['name']}" + (f" (×{qty} Bulk)" if qty > 1 else ""),
                    "search_term": r["name"],
                    "method_group": "farm",
                    "category": f"Hot {r['category']}",
                    "consistency_tier": "low_var",
                    "consistency_label": "🟡 Faustus Spread / Farm",
                    "effort": "low",
                    "velocity_tier": vel,
                    "velocity_label": f"🔥 {int(r['volume_chaos']):,}c/hr Faustus vol",
                    "input_cost": in_c,
                    "sell_price": sell_c,
                    "profit": prof_c,
                    "roi_pct": roi,
                    "change_7d": r["change_7d"],
                    "chaos": r["chaos"],
                    "divine": r["divine"],
                    "list_pricing": _make_list_pricing(r["chaos"], div_c, spread_in),
                    "summary": f"{r['chaos']:.1f}c ea · ~{int(r['unit_volume']):,} units/hr traded on Faustus ({r['change_7d']:+.1f}% 7d). Farm or flip ×{qty} stack (~+{prof_c:.0f}c).",
                    "steps": guide["steps"],
                    "tips": guide["tips"],
                    "est_note": f"Unit price: {r['chaos']:.2f}c · Faustus vol: {int(r['volume_chaos']):,}c/hr",
                    "score": _compute_opportunity_score(
                        max(prof_c, min(120.0, r["volume_chaos"] / 1800.0)),
                        roi + max(0.0, r["change_7d"]),
                        vel,
                        r["change_7d"],
                    ),
                }
            )

    farm_opps.sort(key=lambda x: x["score"], reverse=True)
    opps.extend(farm_opps[:14])

    # Apply user filters (method, effort, budget range on input_cost!)
    filtered = []
    for o in opps:
        if method_f != "all" and o["method_group"] != method_f:
            continue
        if effort_f != "all" and o["effort"] != effort_f:
            continue
        if o["input_cost"] < min_budget or o["input_cost"] > max_budget:
            continue
        filtered.append(o)

    if sort_f == "profit":
        filtered.sort(key=lambda x: (x["profit"], x["score"]), reverse=True)
    elif sort_f == "roi":
        filtered.sort(key=lambda x: (x["roi_pct"], x["profit"]), reverse=True)
    elif sort_f == "speed":
        filtered.sort(key=lambda x: (_velocity_weight(x["velocity_tier"]), x["score"]), reverse=True)
    else:
        filtered.sort(key=lambda x: x["score"], reverse=True)

    # Build Top 3 "Best Right Now" spotlight (try to diversify across method groups when method == 'all')
    top3: list[dict[str, Any]] = []
    if method_f == "all" and len(filtered) >= 3:
        used_groups: set[str] = set()
        for o in filtered:
            if o["method_group"] not in used_groups:
                top3.append(o)
                used_groups.add(o["method_group"])
            if len(top3) == 3:
                break
        for o in filtered:
            if len(top3) >= 3:
                break
            if o not in top3:
                top3.append(o)
    else:
        top3 = filtered[:3]

    top3_ids = {x["id"] for x in top3}
    rest = [x for x in filtered if x["id"] not in top3_ids][:limit]

    return {
        "ok": True,
        "league": league,
        "method": method_f,
        "effort": effort_f,
        "sort_by": sort_f,
        "divine_chaos": round(div_c, 1),
        "gcp_chaos": round(gcp_c, 2),
        "rates": {k: round(v, 2) for k, v in rates.items()},
        "scanned_at": now_ts,
        "data_synced_at": data_ts,
        "cache_age_sec": cache_age_sec,
        "fresh_pull": bool(force_refresh or cache_age_sec <= 5),
        "total_matches": len(filtered),
        "top3": top3,
        "items": rest,
    }


def scan_market(
    *,
    league: str = "Standard",
    mode: str = "fastest",
    category: str = "all",
    min_chaos: float = 2.0,
    max_chaos: float = 5000.0,
    limit: int = 30,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Backwards-compatible wrapper for CLI/legacy mode calls."""
    mode_map = {"fastest": "farm", "spikes": "all", "flips": "gems"}
    return scan_profit_playbook(
        league=league,
        method=mode_map.get(mode, "all"),
        min_budget=min_chaos,
        max_budget=max_chaos,
        limit=limit,
        force_refresh=force_refresh,
    )


def _outlier_safe_median(values: list[float]) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    if len(vals) >= 4:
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
    league: str = "Standard",
    status: str = "securable",
    gem_level: int | None = None,
    gem_quality: int | None = None,
) -> dict[str, Any]:
    """Measure real-world sales velocity on Path of Exile Trade (cheapest 10 Instant Buyouts)."""
    term = term.strip()
    if not term:
        raise ValueError("Item name / term is required")

    payload = build_trade_query(term=term, game=game, online_only=True)
    payload["query"]["status"] = {"option": status}
    if gem_level or gem_quality:
        misc = payload["query"].setdefault("filters", {}).setdefault("misc_filters", {}).setdefault("filters", {})
        if gem_level:
            misc["gem_level"] = {"min": int(gem_level)}
        if gem_quality:
            misc["quality"] = {"min": int(gem_quality)}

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


def build_craft_guide(
    *,
    name: str,
    category: str = "",
    base_type: str = "",
    variant: str = "",
    details: str = "",
    chaos: float | None = None,
    league: str = "Standard",
) -> dict[str, Any]:
    """Generate a dynamic, live-priced Basic Craft / Flip Guide + Suggested List Prices for any PoE item."""
    currency_raw = _fetch_raw_overview(league, "Currency", True, False)
    rates = _get_material_rates(currency_raw)

    nm_l = f"{name} {base_type} {details}".lower()
    cat_l = (category or "").lower()
    var_l = (variant or "").lower()

    method = "Flip / Arbitrage"
    steps: list[str] = []
    tips: list[str] = []
    est_note = ""

    if "cluster" in cat_l or "cluster jewel" in nm_l:
        method = "Cluster Rolling (Harvest / Alt-Regal)"
        size = "Large (8 passives)" if "large" in nm_l else ("Small (2-3 passives)" if "small" in nm_l else "Medium (4-5 passives)")
        reforge = f"Alt + Aug + Regal (~{round(100 * rates['alt'], 1)}c per 100 Alts) or matching Harvest Reforge"
        if any(w in nm_l for w in ("chaos", "poison", "wither")):
            reforge = f"Harvest Reforge Chaos (75 Vivid LF ≈ {round(75 * rates['vivid'], 1)}c/roll)"
        elif "crit" in nm_l:
            reforge = f"Harvest Reforge Critical (150 Vivid LF ≈ {round(150 * rates['vivid'], 1)}c/roll)"
        elif any(w in nm_l for w in ("fire", "burning", "ignite")):
            reforge = f"Harvest Reforge Fire (50 Wild LF ≈ {round(50 * rates['wild'], 1)}c/roll)"
        elif any(w in nm_l for w in ("cold", "chill", "freeze")):
            reforge = f"Harvest Reforge Cold (50 Primal LF ≈ {round(50 * rates['primal'], 1)}c/roll)"
        elif any(w in nm_l for w in ("lightning", "shock")):
            reforge = f"Harvest Reforge Lightning (50 Primal LF ≈ {round(50 * rates['primal'], 1)}c/roll)"
        elif any(w in nm_l for w in ("physical", "bleed", "impale")):
            reforge = f"Harvest Reforge Physical (50 Vivid LF ≈ {round(50 * rates['vivid'], 1)}c/roll)"
        elif any(w in nm_l for w in ("energy shield", "armour", "evasion", "block")):
            reforge = f"Harvest Reforge Defence (50 Vivid LF ≈ {round(50 * rates['vivid'], 1)}c/roll)"
        elif any(w in nm_l for w in ("spell", "cast", "brand", "curse")):
            reforge = f"Harvest Reforge Caster (50 Primal LF ≈ {round(50 * rates['primal'], 1)}c/roll)"
        elif any(w in nm_l for w in ("attack", "sword", "axe", "claw", "dagger", "bow", "wand", "dual", "two handed", "mace", "staff")):
            reforge = f"Harvest Reforge Attack (50 Wild LF ≈ {round(50 * rates['wild'], 1)}c/roll)"

        target_nots = (
            "3 meta notables (2 front + 1 cheap back)"
            if "large" in size.lower()
            else ("2 synergistic meta notables" if "medium" in size.lower() else "1 meta notable (e.g. Energy From Naught / Enduring Composure)")
        )
        steps = [
            f"1) Buy an uncorrupted {size} base — ilvl 68+ for cheap notable rolling, or ilvl 84+ for T1 35% Increased Effect.",
            f"2) Roll with {reforge} until you hit {target_nots}.",
            "3) Price-check the rolled notable pair via Instant Buyout and list at the Fast Sell price for quick turnover.",
        ]
        tips = [
            "4-passive and 5-passive Medium clusters use the exact same skill points — buy whichever base is cheaper!",
            "Avoid rolling 9–12 passive Large bases unless ilvl 84+ chasing 35% Effect + T1 stats.",
        ]
        est_note = f"Live mats: Alt {rates['alt']:.2f}c · Vivid {rates['vivid']:.2f}c · Wild {rates['wild']:.2f}c · Primal {rates['primal']:.2f}c"

    elif "gem" in cat_l or "support" in nm_l or any(v in var_l for v in ("20/20", "21/20", "21/23")):
        method = "Gem Leveling / GCP / Vaal & Lab"
        gcp20 = round(20 * rates["gcp"], 1)
        steps = [
            "1) Socket 6 copies in your off-hand weapon swap (6-socket bow/2H or dual 3-socket weapons) while mapping.",
            f"2) Quality to 20%: vendor Support Lv.20 + 1 GCP ({rates['gcp']:.1f}c) → 1/20 & re-level, or use 20 GCP (~{gcp20}c) / Lab Font on Active gems.",
            f"3) Sell clean 20/20s for guaranteed profit, or Vaal Orb ({rates['vaal']:.1f}c, ~12.5% for 21/20c) / Double Corrupt for 21/23c jackpots.",
        ]
        tips = ["Always compare 20/0 + 20 GCP vs 20/20 sell price before spending GCPs."]
        est_note = f"Live mats: 20× GCP ≈ {gcp20}c ({rates['gcp']:.2f}c ea) · Vaal {rates['vaal']:.2f}c"

    elif "essence" in cat_l or "essence of" in nm_l:
        method = "Harvest Essence Reroll & 3-to-1 Flip"
        reroll_c = round(30 * rates["primal"], 1)
        steps = [
            "1) Buy the cheapest Deafening Essences in stacks of 9 on Faustus Currency Exchange.",
            f"2) Harvest 'Change a stack of Essences' (30 Primal LF ≈ {reroll_c}c/stack of 9) into top Essences (Scorn, Woe, Zeal, Loathing, Envy).",
            "3) Bulk-sell winning stacks on Faustus for instant Chaos/Divines.",
        ]
        tips = ["Always reroll full stacks of 9 — Harvest charges 30 Lifeforce per stack, not per essence!"]
        est_note = f"30 Primal LF ≈ {reroll_c}c/stack · 1 div = {rates['divine']:.0f}c"

    elif "fossil" in cat_l or "fossil" in nm_l:
        method = "Delve Farming & Bulk Faustus Flip"
        steps = [
            "1) Target-farm in Delve or place low Faustus Chaos Buy Orders during off-peak hours.",
            "2) Sell in full bulk stacks for Divines on Faustus (bulk stacks carry a 10–20% premium).",
            "3) CAUTION: Avoid Harvest Fossil rerolling for profit — PoE 1 heavily weights rare Fossils (Faceted/Fractured/Glyphic) so uniform EV is a trap!",
        ]
        tips = ["Selling full stacks for Divines commands a 10–20% bulk premium."]
        est_note = f"1 div = {rates['divine']:.0f}c (Harvest Fossil rerolls are rarity-weighted!)"

    elif "delirium" in cat_l or "delirium orb" in nm_l:
        method = "Delirium Farming & Bulk Faustus Flip"
        steps = [
            "1) Farm Delirium Mirrors / Simulacrum or place Chaos Buy Orders for meta orbs (Diviner's/Skittering/Fine) on Faustus.",
            "2) Sell in bulk stacks of 10 on Faustus for fast turnover.",
            "3) CAUTION: Avoid Harvest Delirium Orb rerolling for profit — Diviner's and Skittering are heavily weighted against the player (~1 in 200+).",
        ]
        tips = ["Stick to Harvest Essence rerolls (uniform odds!) instead of weighted Delirium Orb rerolls."]
        est_note = f"1 div = {rates['divine']:.0f}c (Harvest Deli Orb rerolls are rarity-weighted!)"

    elif "oil" in cat_l or nm_l.endswith(" oil"):
        method = "3-to-1 Oil Upgrade & Faustus Spread"
        steps = [
            "1) Check if 3× of the tier below is cheaper than 1× of this Oil on Faustus.",
            "2) Buy the cheaper tier via Faustus Buy Orders, vendor 3-to-1, and list the upgraded Oil via Sell Orders.",
            "3) Or farm Blight maps with Oil Extractors.",
        ]
        tips = ["Silver and Golden Oils move fast whenever meta anoints trend."]
        est_note = f"1 div = {rates['divine']:.0f}c"

    elif "unique" in cat_l or "flask" in cat_l:
        method = "Roll-Range Flipping & Vaal Implicits"
        steps = [
            f"1) Click ⚡ Turnover to verify Instant Buyout listings for {name} are moving (<2h median age).",
            "2) Snipe top 15–20% roll copies listed near floor price and relist at the High Roll price.",
            f"3) For cheap meta non-flask uniques, Vaal Orb ({rates['vaal']:.1f}c) for jackpot implicits (Corrupted Blood immune, +1 Gems).",
        ]
        tips = ["Never Vaal flasks — instead enchant 20%q Unique Flasks with Instilling Orbs ('Used when Charges reach full') for 20–40% faster sales."]
        est_note = f"Vaal {rates['vaal']:.2f}c · 1 div = {rates['divine']:.0f}c"

    else:
        method = "Faustus Spread Flipping & Bulk Farming"
        steps = [
            f"1) Check Faustus Currency Exchange Buy Order vs Sell Order spread on {name}.",
            "2) Place a Chaos Buy Order just above top buyer (fills passively while you map), then list for Divines or higher Chaos.",
            "3) Or target-farm this mechanic directly — high Faustus volume guarantees instant cashout.",
        ]
        tips = [
            "🔥 Blazing Vol items cash out on Faustus in minutes with zero whispers!",
            "Keep at most ~25% of your bankroll in any single flip so you stay liquid.",
        ]
        est_note = f"1 div = {rates['divine']:.0f}c"

    list_pricing = _make_list_pricing(chaos, rates["divine"]) if (chaos is not None and chaos > 0) else {}

    return {
        "ok": True,
        "name": name,
        "category": category,
        "method": method,
        "list_pricing": list_pricing,
        "steps": steps,
        "tips": tips,
        "est_note": est_note,
    }


def check_my_listings(
    *,
    account: str,
    game: str = "poe1",
    league: str = "Standard",
    status: str = "any",
) -> dict[str, Any]:
    """On-demand public seller listing checker & automatic sold-item detector."""
    acct = account.strip()
    if not acct:
        raise ValueError("PoE account name is required (e.g. AccountName#1234)")

    payload = {
        "query": {
            "status": {"option": status},
            "filters": {"trade_filters": {"filters": {"account": {"input": acct}}}},
        },
        "sort": {"price": "asc"},
    }
    res = search_trade(payload, game=game, league=league, max_results=20)
    listings = res.get("listings") or []

    ensure_dirs()
    prev_map: dict[str, dict[str, Any]] = {}
    if LISTINGS_SNAPSHOT_FILE.is_file():
        try:
            snap = json.loads(LISTINGS_SNAPSHOT_FILE.read_text(encoding="utf-8"))
            if snap.get("account", "").lower() == acct.lower() and snap.get("league") == league:
                prev_map = snap.get("items", {})
        except (OSError, json.JSONDecodeError) as exc:
            log.debug("Could not load previous listings snapshot: %s", exc)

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
    except OSError as exc:
        log.debug("Could not write listings snapshot: %s", exc)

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
