"""Local Path of Building (PoB Redux) XML reader, safe editor, diff tracker & LuaJIT calc."""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ROOT_DIR, ensure_dirs

POB_ENGINE_DIR = DATA_DIR / "pob-engine"
POB_SRC_DIR = POB_ENGINE_DIR / "src"
LOCAL_BUILDS_DIR = DATA_DIR / "builds"
POB_REDUX_BUILDS_DIR = Path.home() / "Documents" / "Path of Building" / "Builds"
POB_CHANGELOG_FILE = DATA_DIR / "pob_changelog.json"
POB_CALC_LUA = ROOT_DIR / "scripts" / "pob_calc.lua"

CANDIDATE_BUILD_DIRS = [
    POB_REDUX_BUILDS_DIR,
    Path.home() / ".config/pob-redux/Builds",
    Path.home() / ".local/share/dev.pobredux.desktop/Builds",
    Path.home() / ".local/share/Path of Building/Builds",
    LOCAL_BUILDS_DIR,
]


def decode_pob_code(code_or_url: str) -> str:
    """Decode a PoB export code or pobb.in URL into raw PoB XML."""
    raw = code_or_url.strip()
    if raw.startswith("http://") or raw.startswith("https://"):
        url = raw.rstrip("/")
        if "pobb.in/" in url and not url.endswith("/raw"):
            url = url + "/raw"
        req = urllib.request.Request(url, headers={"User-Agent": "ExileAI-Overlay/2.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()

    if raw.startswith("<?xml") or raw.startswith("<PathOfBuilding"):
        return raw

    b64 = raw.replace("-", "+").replace("_", "/")
    pad = (-len(b64)) % 4
    if pad:
        b64 += "=" * pad
    compressed = base64.b64decode(b64)
    return zlib.decompress(compressed).decode("utf-8", errors="replace")


def list_local_builds() -> list[dict[str, Any]]:
    """Find local Path of Building .xml build files (PoB Redux first, newest first)."""
    ensure_dirs()
    LOCAL_BUILDS_DIR.mkdir(parents=True, exist_ok=True)
    found: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for d in CANDIDATE_BUILD_DIRS:
        if not d.is_dir():
            continue
        for p in d.rglob("*.xml"):
            if p.name.startswith(".") or ".backup." in p.name:
                continue
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            st = p.stat()
            found.append(
                {
                    "name": p.stem,
                    "path": str(rp),
                    "mtime": st.st_mtime,
                    "size": st.st_size,
                    "folder": str(d),
                }
            )
    found.sort(key=lambda x: x["mtime"], reverse=True)
    return found


def load_pob_changelog(limit: int = 20) -> list[dict[str, Any]]:
    ensure_dirs()
    if not POB_CHANGELOG_FILE.is_file():
        return []
    try:
        data = json.loads(POB_CHANGELOG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data[:limit]
    except Exception:
        pass
    return []


def record_pob_change(
    *,
    build_name: str,
    build_path: str,
    summary: str,
    changes: list[dict[str, str]],
    backup_path: str = "",
) -> dict[str, Any]:
    """Append an AI edit record so the overlay's PoB tab shows exactly what changed and where."""
    ensure_dirs()
    entries = load_pob_changelog(limit=50)
    entry = {
        "id": f"chg-{int(time.time() * 1000)}",
        "timestamp": time.time(),
        "build_name": build_name,
        "build_path": build_path,
        "backup_path": backup_path,
        "summary": summary,
        "changes": changes,
    }
    entries.insert(0, entry)
    POB_CHANGELOG_FILE.write_text(json.dumps(entries[:40], indent=2) + "\n", encoding="utf-8")
    return entry


def _parse_pob_item_block(raw: str, iid: str) -> dict[str, Any]:
    """Parse PoB XML <Item> text into rarity, display name, sockets, and clean mod lists."""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    rarity = "Normal"
    name_lines: list[str] = []
    sockets = ""
    ilvl = ""
    corrupted = False
    implicits: list[str] = []
    explicits: list[str] = []

    imp_count = 0
    in_mods = False
    meta_prefixes = (
        "Rarity:", "Unique ID:", "Item Level:", "Quality:", "Sockets:",
        "LevelReq:", "Implicits:", "Variant:", "Selected Variant:",
        "Armour:", "ArmourBasePercentile:", "Evasion:", "EvasionBasePercentile:",
        "Energy Shield:", "EnergyShieldBasePercentile:", "Ward:", "Block:",
        "Crafted:", "Prefix:", "Suffix:", "Catalyst:", "CatalystQuality:",
        "League:", "Radius:", "Limited to:", "Cluster Jewel", "Influence:",
        "Searing Exarch Item", "Eater of Worlds Item", "Shaper Item", "Elder Item",
        "Crusader Item", "Hunter Item", "Redeemer Item", "Warlord Item",
        "Fractured Item", "Synthesised Item", "Mirrored",
    )

    for ln in lines:
        if ln.startswith("Rarity:"):
            rarity = ln.split(":", 1)[1].strip().title()
            continue
        if ln.startswith("Sockets:"):
            sockets = ln.split(":", 1)[1].strip()
            continue
        if ln.startswith("Item Level:"):
            ilvl = ln.split(":", 1)[1].strip()
            continue
        if ln.startswith("Implicits:"):
            try:
                imp_count = int(ln.split(":", 1)[1].strip())
            except ValueError:
                imp_count = 0
            in_mods = True
            continue
        if ln == "Corrupted":
            corrupted = True
            continue
        if ln.startswith(meta_prefixes) or ln.startswith("{") and ln.endswith("}"):
            continue

        if not in_mods:
            if ":" not in ln and not ln.startswith("----"):
                name_lines.append(ln)
        else:
            # Strip PoB internal tags like {crafted}, {fractured}, {tags:...}, {range:0.5}
            is_crafted = "{crafted}" in ln
            is_fractured = "{fractured}" in ln
            clean = re.sub(r"\{[^}]*\}", "", ln).strip()
            if not clean:
                continue
            mod_obj = {
                "text": clean,
                "crafted": is_crafted,
                "fractured": is_fractured,
            }
            if len(implicits) < imp_count:
                implicits.append(mod_obj)
            else:
                explicits.append(mod_obj)

    title = name_lines[0] if name_lines else f"Item #{iid}"
    base = name_lines[1] if len(name_lines) > 1 else ""
    display = f"{title} — {base}" if base and base != title else title
    return {
        "id": iid,
        "rarity": rarity,
        "title": title,
        "base": base,
        "name": display,
        "sockets": sockets,
        "ilvl": ilvl,
        "corrupted": corrupted,
        "implicits": implicits,
        "explicits": explicits,
        "raw": raw,
    }


def _guess_gem_color(name: str, skill_id: str = "") -> str:
    low = (name + " " + skill_id).lower()
    if any(k in low for k in ("support", "awakened")):
        pass
    # Quick heuristic for classic PoE gem colors (R/G/B/W)
    red_hints = ("strength", "steelskin", "molten", "immortal", "determination", "vitality", "purity of fire", "anger", "enduring", "blood", "lifetap", "empower", "melee", "brutality", "fortify", "berserk", "leap slam", "shield charge", "ancestral", "warbanner", "punishment", "flammability", "vulnerability", "totem", "inspiration", "increased duration", "cast when damage", "damage on full", "arrogance", "guardian's blessing")
    green_hints = ("lancing", "cyclone", "grace", "haste", "precision", "whirling", "withering step", "dash", "blink", "smoke", "phase", "volley", "multiple projectiles", "faster attacks", "mark on hit", "sniper", "poacher", "void manipulation", "swift affliction", "vicious", "nightblade", "elusive", "culling", "enhance", "hypothermia", "cold", "ice", "hatred", "blood rage", "temporal", "automation")
    blue_hints = ("forbidden", "discipline", "zealotry", "wrath", "clarity", "malevolence", "frost shield", "lightning", "arc", "spark", "wither", "despair", "assassin", "critical", "cast on critical", "spell", "arcane", "energy", "concentrated", "increased area", "controlled destruction", "efficacy", "enlighten", "arcanist", "flame dash", "sigil", "tempest", "bone offering", "flesh offering", "convocation", "minion", "animate", "less duration", "unbound", "power charge", "hex", "curse")
    if any(h in low for h in blue_hints):
        return "B"
    if any(h in low for h in green_hints):
        return "G"
    if any(h in low for h in red_hints):
        return "R"
    return "W"


def parse_pob_xml_summary(xml_text: str, *, build_path: str = "") -> dict[str, Any]:
    """Fast pure-Python detailed summary of a PoB Redux / PoB XML file."""
    root = ET.fromstring(xml_text)
    build_el = root.find("Build")
    stats: dict[str, str] = {}
    meta: dict[str, Any] = {}
    if build_el is not None:
        meta = {
            "level": build_el.attrib.get("level", ""),
            "class": build_el.attrib.get("className", ""),
            "ascendancy": build_el.attrib.get("ascendClassName", ""),
            "bandit": build_el.attrib.get("bandit", ""),
            "pantheon_major": build_el.attrib.get("pantheonMajorGod", ""),
            "pantheon_minor": build_el.attrib.get("pantheonMinorGod", ""),
            "main_socket_group": build_el.attrib.get("mainSocketGroup", ""),
        }
        for ps in build_el.findall("PlayerStat"):
            k = ps.attrib.get("stat")
            v = ps.attrib.get("value")
            if k and v is not None:
                stats[k] = v

    notes_el = root.find("Notes")
    notes = (notes_el.text or "").strip() if notes_el is not None else ""

    # Parse equipped items mapped by slot name with full mods
    items_by_id: dict[str, dict[str, Any]] = {}
    equipped: list[dict[str, Any]] = []
    items_el = root.find("Items")
    if items_el is not None:
        for it in items_el.findall("Item"):
            iid = it.attrib.get("id", "")
            raw = (it.text or "").strip()
            items_by_id[iid] = _parse_pob_item_block(raw, iid)

        active_set_id = items_el.attrib.get("activeItemSet", "1")
        slot_container = None
        for iset in items_el.findall("ItemSet"):
            if iset.attrib.get("id") == active_set_id:
                slot_container = iset
                break
        if slot_container is None:
            slot_container = items_el.find("ItemSet") or items_el

        for sl in slot_container.findall("Slot"):
            slot_name = sl.attrib.get("name", "")
            iid = sl.attrib.get("itemId", "0")
            if slot_name and iid and iid != "0" and iid in items_by_id:
                info = items_by_id[iid]
                equipped.append(
                    {
                        "slot": slot_name,
                        "item_id": iid,
                        "rarity": info["rarity"],
                        "title": info["title"],
                        "base": info["base"],
                        "name": info["name"],
                        "sockets": info["sockets"],
                        "ilvl": info["ilvl"],
                        "corrupted": info["corrupted"],
                        "implicits": info["implicits"],
                        "explicits": info["explicits"],
                        "active": sl.attrib.get("active", "true"),
                    }
                )

    # Active skill groups with gem levels, quality, support flag, and socket links
    skills_el = root.find("Skills")
    skill_groups: list[dict[str, Any]] = []
    slot_sockets_map = {e["slot"]: e.get("sockets", "") for e in equipped}
    if skills_el is not None:
        active_skill_set = skills_el.attrib.get("activeSkillSet", "1")
        s_container = None
        for sset in skills_el.findall("SkillSet"):
            if sset.attrib.get("id") == active_skill_set:
                s_container = sset
                break
        if s_container is None:
            s_container = skills_el.find("SkillSet") or skills_el

        for idx, sg in enumerate(s_container.findall("Skill"), 1):
            if sg.attrib.get("enabled", "true") == "false":
                continue
            slot = sg.attrib.get("slot", "") or "Unassigned"
            label = sg.attrib.get("label", "")
            gems = []
            for g in sg.findall("Gem"):
                gname = g.attrib.get("nameSpec", "")
                if not gname:
                    continue
                skill_id = g.attrib.get("skillId", "") or g.attrib.get("gemId", "")
                is_support = "support" in gname.lower() or "support" in skill_id.lower()
                gems.append(
                    {
                        "name": gname,
                        "level": g.attrib.get("level", "1"),
                        "quality": g.attrib.get("quality", "0"),
                        "enabled": g.attrib.get("enabled", "true") != "false",
                        "is_support": is_support,
                        "color": _guess_gem_color(gname, skill_id),
                    }
                )
            if gems:
                skill_groups.append(
                    {
                        "index": idx,
                        "slot": slot,
                        "label": label,
                        "sockets": slot_sockets_map.get(slot, ""),
                        "is_main": str(idx) == str(meta.get("main_socket_group", "")),
                        "gems": gems,
                    }
                )

    # Active passive tree nodes + tree version + diff against latest backup
    tree_version = ""
    allocated_nodes: list[str] = []
    tree_el = root.find("Tree")
    if tree_el is not None:
        active_spec_idx = int(tree_el.attrib.get("activeSpec", "1") or "1") - 1
        specs = tree_el.findall("Spec")
        if 0 <= active_spec_idx < len(specs):
            spec = specs[active_spec_idx]
            tree_version = spec.attrib.get("treeVersion", "")
            nodes_str = spec.attrib.get("nodes", "")
            allocated_nodes = [n.strip() for n in nodes_str.split(",") if n.strip()]

    # Compute passive tree diff against most recent backup (if Exile AI edited this build)
    diff_added: list[str] = []
    diff_removed: list[str] = []
    changed_slots: list[str] = []
    if build_path:
        changelog = load_pob_changelog(limit=10)
        bp_resolved = str(Path(build_path).resolve())
        latest_entry = next(
            (e for e in changelog if str(Path(e.get("build_path", "")).resolve()) == bp_resolved),
            None,
        )
        if latest_entry:
            for chg in latest_entry.get("changes", []):
                area = chg.get("area", "")
                if area.startswith("Item: "):
                    changed_slots.append(area.removeprefix("Item: ").strip())
            bpath = Path(latest_entry.get("backup_path", ""))
            if bpath.is_file():
                try:
                    b_root = ET.parse(bpath).getroot()
                    b_tree = b_root.find("Tree")
                    if b_tree is not None:
                        b_idx = int(b_tree.attrib.get("activeSpec", "1") or "1") - 1
                        b_specs = b_tree.findall("Spec")
                        if 0 <= b_idx < len(b_specs):
                            old_nodes = {
                                n.strip()
                                for n in b_specs[b_idx].attrib.get("nodes", "").split(",")
                                if n.strip()
                            }
                            cur_set = set(allocated_nodes)
                            diff_added = sorted(cur_set - old_nodes)
                            diff_removed = sorted(old_nodes - cur_set)
                except Exception:
                    pass

    key_stat_names = [
        "CombinedDPS",
        "TotalDPS",
        "FullDPS",
        "AverageDamage",
        "Speed",
        "CritChance",
        "CritMultiplier",
        "HitChance",
        "Life",
        "EnergyShield",
        "Mana",
        "ManaUnreserved",
        "TotalEHP",
        "PhysicalMaximumHitTaken",
        "FireMaximumHitTaken",
        "ColdMaximumHitTaken",
        "LightningMaximumHitTaken",
        "ChaosMaximumHitTaken",
        "Evasion",
        "Armour",
        "EffectiveSpellSuppressionChance",
        "EffectiveMovementSpeedMod",
        "FireResist",
        "ColdResist",
        "LightningResist",
        "ChaosResist",
        "Str",
        "Dex",
        "Int",
    ]
    summary_stats = {k: stats[k] for k in key_stat_names if k in stats}

    return {
        "meta": meta,
        "stats": summary_stats,
        "tree_version": tree_version,
        "passive_count": len(allocated_nodes),
        "allocated_nodes": allocated_nodes,
        "diff_nodes": {"added": diff_added, "removed": diff_removed},
        "changed_slots": changed_slots,
        "equipped": equipped,
        "item_count": len(items_by_id),
        "skill_groups": skill_groups[:16],
        "notes_preview": notes[:1200],
    }


def apply_pob_xml_edits(
    build_path: str,
    *,
    save_as_copy: bool = False,
    equip_items: dict[str, str] | None = None,
    config_bools: dict[str, bool] | None = None,
    config_numbers: dict[str, float | int] | None = None,
    pantheon_major: str | None = None,
    pantheon_minor: str | None = None,
    notes_append: str | None = None,
    add_nodes: list[int] | None = None,
    remove_nodes: list[int] | None = None,
    summary_label: str = "Updated build in PoB Redux",
) -> dict[str, Any]:
    """Safely edit a local PoB Redux .xml build (always backing up first) and record exact changes."""
    src = Path(build_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"PoB build file not found: {src}")

    backup_dir = DATA_DIR / "pob-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"{src.stem}.{int(time.time())}.backup.xml"
    shutil.copy2(src, backup_path)

    tree = ET.parse(src)
    root = tree.getroot()
    changes: list[dict[str, str]] = []

    build_el = root.find("Build")
    if build_el is not None:
        if pantheon_major is not None:
            old = build_el.attrib.get("pantheonMajorGod", "")
            build_el.set("pantheonMajorGod", pantheon_major)
            changes.append({"area": "Pantheon (Major)", "detail": f"{old or 'None'} → {pantheon_major}"})
        if pantheon_minor is not None:
            old = build_el.attrib.get("pantheonMinorGod", "")
            build_el.set("pantheonMinorGod", pantheon_minor)
            changes.append({"area": "Pantheon (Minor)", "detail": f"{old or 'None'} → {pantheon_minor}"})

    # Equip / replace items by slot name
    if equip_items:
        items_el = root.find("Items")
        if items_el is None:
            items_el = ET.SubElement(root, "Items", {"activeItemSet": "1"})
        max_id = 0
        for it in items_el.findall("Item"):
            try:
                max_id = max(max_id, int(it.attrib.get("id", "0")))
            except ValueError:
                pass

        active_set_id = items_el.attrib.get("activeItemSet", "1")
        slot_container = None
        for iset in items_el.findall("ItemSet"):
            if iset.attrib.get("id") == active_set_id:
                slot_container = iset
                break
        if slot_container is None:
            slot_container = items_el.find("ItemSet") or items_el

        for slot_name, raw_item in equip_items.items():
            max_id += 1
            new_id = str(max_id)
            item_el = ET.SubElement(items_el, "Item", {"id": new_id})
            item_el.text = "\n" + raw_item.strip() + "\n"

            target_slot = None
            for sl in slot_container.findall("Slot"):
                if sl.attrib.get("name") == slot_name:
                    target_slot = sl
                    break
            if target_slot is None:
                target_slot = ET.SubElement(slot_container, "Slot", {"name": slot_name, "itemId": new_id})
            else:
                target_slot.set("itemId", new_id)

            first_lines = [l.strip() for l in raw_item.strip().splitlines() if l.strip() and not l.startswith("Rarity:")]
            label = " — ".join(first_lines[:2]) if first_lines else f"Item #{new_id}"
            changes.append({"area": f"Item: {slot_name}", "detail": f"Equipped {label}"})

    # Config booleans & numbers
    if config_bools or config_numbers:
        cfg_el = root.find("Config")
        if cfg_el is None:
            cfg_el = ET.SubElement(root, "Config")
        cfg_set = cfg_el.find("ConfigSet") or cfg_el

        def _set_input(name: str, attr: str, val_str: str) -> None:
            for inp in cfg_set.findall("Input"):
                if inp.attrib.get("name") == name:
                    inp.set(attr, val_str)
                    return
            ET.SubElement(cfg_set, "Input", {"name": name, attr: val_str})

        for k, v in (config_bools or {}).items():
            _set_input(k, "boolean", "true" if v else "false")
            changes.append({"area": "Config", "detail": f"{k} = {'ON' if v else 'OFF'}"})
        for k, v in (config_numbers or {}).items():
            _set_input(k, "number", str(v))
            changes.append({"area": "Config", "detail": f"{k} = {v}"})

    # Passive tree nodes add/remove
    if add_nodes or remove_nodes:
        tree_el = root.find("Tree")
        if tree_el is not None:
            active_idx = int(tree_el.attrib.get("activeSpec", "1") or "1") - 1
            specs = tree_el.findall("Spec")
            if 0 <= active_idx < len(specs):
                spec = specs[active_idx]
                cur_nodes = [n.strip() for n in spec.attrib.get("nodes", "").split(",") if n.strip()]
                node_set = list(dict.fromkeys(cur_nodes))
                rm_set = {str(x) for x in (remove_nodes or [])}
                if rm_set:
                    node_set = [n for n in node_set if n not in rm_set]
                    changes.append({"area": "Passive Tree", "detail": f"Removed node IDs: {', '.join(sorted(rm_set))}"})
                added = []
                for x in (add_nodes or []):
                    sx = str(x)
                    if sx not in node_set:
                        node_set.append(sx)
                        added.append(sx)
                if added:
                    changes.append({"area": "Passive Tree", "detail": f"Added node IDs: {', '.join(added)}"})
                spec.set("nodes", ",".join(node_set))

    # Append notes
    if notes_append:
        notes_el = root.find("Notes")
        if notes_el is None:
            notes_el = ET.SubElement(root, "Notes")
        existing = (notes_el.text or "").rstrip()
        notes_el.text = (existing + "\n\n" + notes_append.strip()).strip()
        changes.append({"area": "Notes", "detail": "Updated PoB Notes section"})

    target_path = src.with_name(f"{src.stem} - ExileAI.xml") if save_as_copy else src
    tree.write(target_path, encoding="utf-8", xml_declaration=True)

    log_entry = record_pob_change(
        build_name=target_path.stem,
        build_path=str(target_path),
        summary=summary_label,
        changes=changes,
        backup_path=str(backup_path),
    )
    return {
        "ok": True,
        "target_path": str(target_path),
        "backup_path": str(backup_path),
        "changelog_entry": log_entry,
    }


def headless_engine_status() -> dict[str, Any]:
    luajit_bin = shutil.which("luajit") or ("/usr/bin/luajit" if Path("/usr/bin/luajit").is_file() else "")
    has_wrapper = (POB_SRC_DIR / "HeadlessWrapper.lua").is_file()
    return {
        "ready": bool(luajit_bin and has_wrapper),
        "luajit": luajit_bin,
        "pob_src_dir": str(POB_SRC_DIR),
        "has_wrapper": has_wrapper,
    }


def run_headless_calc(
    xml_text: str,
    *,
    test_item_text: str | None = None,
    timeout: int = 25,
) -> dict[str, Any]:
    """Run official PathOfBuildingCommunity HeadlessWrapper.lua via LuaJIT (0% GPU)."""
    st = headless_engine_status()
    if not st["ready"]:
        return {
            "ok": False,
            "error": (
                "Local LuaJIT PoB engine not set up yet. "
                "Run `./scripts/setup-local-pob.sh` once to install luajit and PathOfBuildingCommunity."
            ),
            "xml_summary": parse_pob_xml_summary(xml_text),
        }

    with tempfile.TemporaryDirectory(prefix="exile_pob_") as tmp:
        tmp_dir = Path(tmp)
        xml_path = tmp_dir / "build.xml"
        xml_path.write_text(xml_text, encoding="utf-8")
        item_path = ""
        if test_item_text and test_item_text.strip():
            ip = tmp_dir / "test_item.txt"
            ip.write_text(test_item_text.strip(), encoding="utf-8")
            item_path = str(ip)

        cmd = [st["luajit"], str(POB_CALC_LUA), str(xml_path)]
        if item_path:
            cmd.append(item_path)

        proc = subprocess.run(
            cmd,
            cwd=str(POB_SRC_DIR),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        stdout = proc.stdout.strip()
        marker = "__EXILE_POB_JSON__"
        if marker in stdout:
            json_str = stdout.split(marker, 1)[1].strip()
            try:
                return json.loads(json_str)
            except json.JSONDecodeError as exc:
                return {"ok": False, "error": f"Failed to parse PoB JSON: {exc}", "raw": json_str[:500]}

        return {
            "ok": False,
            "error": f"Headless PoB exited with code {proc.returncode}",
            "stderr": proc.stderr[-800:],
            "stdout": stdout[-500:],
        }
