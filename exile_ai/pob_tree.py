"""Fast parser & cache for local Path of Building TreeData/*/tree.lua geometry."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs

TREEDATA_DIR = DATA_DIR / "pob-engine" / "src" / "TreeData"
_MEM_TREES: dict[str, dict[str, Any]] = {}

# Official PoE orbit angles (in degrees) for 16- and 40-node orbits
_ANGLES_16 = [0, 30, 45, 60, 90, 120, 135, 150, 180, 210, 225, 240, 270, 300, 315, 330]
_ANGLES_40 = [
    0, 10, 20, 30, 40, 45, 50, 60, 70, 80,
    90, 100, 110, 120, 130, 135, 140, 150, 160, 170,
    180, 190, 200, 210, 220, 225, 230, 240, 250, 260,
    270, 280, 290, 300, 310, 315, 320, 330, 340, 350,
]


def _orbit_angle_rad(orbit_index: int, skills_in_orbit: int) -> float:
    if skills_in_orbit == 16:
        deg = _ANGLES_16[orbit_index % 16]
        return math.radians(deg)
    if skills_in_orbit == 40:
        deg = _ANGLES_40[orbit_index % 40]
        return math.radians(deg)
    if skills_in_orbit <= 1:
        return 0.0
    return (2.0 * math.pi * orbit_index) / skills_in_orbit


def _resolve_tree_dir(version: str | None = None) -> tuple[str, Path | None]:
    if not TREEDATA_DIR.is_dir():
        return "", None
    if version:
        v = version.strip().replace(".", "_")
        cand = TREEDATA_DIR / v
        if (cand / "tree.lua").is_file():
            return v, cand
    # Pick newest standard 3_xx directory (skip ruthless/alternate)
    dirs = []
    for p in TREEDATA_DIR.iterdir():
        if p.is_dir() and re.fullmatch(r"3_\d+", p.name) and (p / "tree.lua").is_file():
            minor = int(p.name.split("_")[1])
            dirs.append((minor, p.name, p))
    if not dirs:
        return "", None
    dirs.sort(reverse=True)
    _, ver_name, best_dir = dirs[0]
    return ver_name, best_dir


def _extract_brace_block(text: str, start_brace: int) -> str:
    """Extract balanced {...} block respecting Lua string literals."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start_brace, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_brace : i + 1]
    return ""


def _parse_tree_lua(lua_path: Path, version: str) -> dict[str, Any]:
    text = lua_path.read_text(encoding="utf-8", errors="replace")

    # 1. Constants (orbitRadii, skillsPerOrbit)
    orbit_radii = [0, 82, 162, 335, 493, 662, 846]
    skills_per_orbit = [1, 6, 16, 16, 40, 72, 72]
    m_rad = re.search(r'\["orbitRadii"\]\s*=\s*\{([^}]+)\}', text)
    if m_rad:
        orbit_radii = [int(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", m_rad.group(1))]
    m_spo = re.search(r'\["skillsPerOrbit"\]\s*=\s*\{([^}]+)\}', text)
    if m_spo:
        skills_per_orbit = [int(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", m_spo.group(1))]

    # 2. Groups (1-indexed list of {x, y, isProxy})
    groups: dict[int, tuple[float, float, bool]] = {}
    g_marker = text.find('\n\t["groups"] = {')
    if g_marker == -1:
        g_marker = text.find('["groups"] = {')
    if g_marker != -1:
        g_brace = text.find("{", g_marker)
        g_block = _extract_brace_block(text, g_brace)
        # Groups in tree.lua are either array items `\t\t{ ... }` or keyed `\t\t[123] = { ... }`
        g_idx = 0
        pos = 1
        while pos < len(g_block) - 1:
            # Find next top-level group entry at depth 1 inside g_block
            m_key = re.search(r"\n\t\t(?:\[(\d+)\]\s*=\s*)?\{", g_block[pos:])
            if not m_key:
                break
            entry_start = pos + m_key.end() - 1
            entry_str = _extract_brace_block(g_block, entry_start)
            if not entry_str:
                break
            if m_key.group(1):
                gid = int(m_key.group(1))
            else:
                g_idx += 1
                gid = g_idx
            mx = re.search(r'\["x"\]\s*=\s*(-?\d+(?:\.\d+)?)', entry_str)
            my = re.search(r'\["y"\]\s*=\s*(-?\d+(?:\.\d+)?)', entry_str)
            is_proxy = '["isProxy"] = true' in entry_str
            if mx and my:
                groups[gid] = (float(mx.group(1)), float(my.group(1)), is_proxy)
            pos = entry_start + len(entry_str)

    # 3. Nodes (keyed by integer skill ID)
    nodes_out: dict[str, list[Any]] = {}
    edges_raw: list[tuple[str, str]] = []
    n_marker = text.find('\n\t["nodes"] = {')
    if n_marker != -1:
        n_brace = text.find("{", n_marker)
        n_block = _extract_brace_block(text, n_brace)
        pos = 1
        while pos < len(n_block) - 1:
            m_nk = re.search(r'\n\t\t\[(?:"?(\d+)"?)\]\s*=\s*\{', n_block[pos:])
            if not m_nk:
                break
            nid = m_nk.group(1)
            entry_start = pos + m_nk.end() - 1
            entry_str = _extract_brace_block(n_block, entry_start)
            if not entry_str:
                break
            pos = entry_start + len(entry_str)

            if '["isProxy"] = true' in entry_str:
                continue
            mg = re.search(r'\["group"\]\s*=\s*(\d+)', entry_str)
            if not mg:
                continue
            gid = int(mg.group(1))
            if gid not in groups:
                continue
            gx, gy, g_proxy = groups[gid]
            if g_proxy:
                continue

            mo = re.search(r'\["orbit"\]\s*=\s*(\d+)', entry_str)
            moi = re.search(r'\["orbitIndex"\]\s*=\s*(\d+)', entry_str)
            orb = int(mo.group(1)) if mo else 0
            orb_i = int(moi.group(1)) if moi else 0
            rad = orbit_radii[orb] if orb < len(orbit_radii) else 0
            spo = skills_per_orbit[orb] if orb < len(skills_per_orbit) else 1
            ang = _orbit_angle_rad(orb_i, spo)
            x = round(gx + rad * math.sin(ang), 1)
            y = round(gy - rad * math.cos(ang), 1)

            m_name = re.search(r'\["name"\]\s*=\s*"((?:[^"\\]|\\.)*)"', entry_str)
            name = m_name.group(1).replace('\\"', '"') if m_name else ""
            m_asc = re.search(r'\["ascendancyName"\]\s*=\s*"((?:[^"\\]|\\.)*)"', entry_str)
            asc = m_asc.group(1) if m_asc else ""

            if '["isKeystone"] = true' in entry_str:
                kind = "K"
            elif '["isNotable"] = true' in entry_str:
                kind = "N"
            elif '["isJewelSocket"] = true' in entry_str:
                kind = "J"
            elif '["isMastery"] = true' in entry_str:
                kind = "M"
            elif '["classStartIndex"]' in entry_str:
                kind = "C"
            else:
                kind = "S"

            # Extract stats list (keep concise)
            stats: list[str] = []
            m_st = re.search(r'\["stats"\]\s*=\s*\{([^}]*)\}', entry_str)
            if m_st:
                for sm in re.finditer(r'"((?:[^"\\]|\\.)*)"', m_st.group(1)):
                    stats.append(sm.group(1).replace("\\n", " ").replace('\\"', '"'))

            # Extract outgoing edges
            m_out = re.search(r'\["out"\]\s*=\s*\{([^}]*)\}', entry_str)
            if m_out:
                for om in re.finditer(r'"(\d+)"', m_out.group(1)):
                    edges_raw.append((nid, om.group(1)))

            nodes_out[nid] = [x, y, kind, name, asc, stats[:5]]

    # Filter edges: both endpoints exist, neither is mastery/classStart, and same ascendancy
    seen_edges: set[tuple[str, str]] = set()
    edges_out: list[list[str]] = []
    for a, b in edges_raw:
        if a not in nodes_out or b not in nodes_out:
            continue
        na, nb = nodes_out[a], nodes_out[b]
        if na[2] in ("M", "C") or nb[2] in ("M", "C"):
            continue
        if na[4] != nb[4]:
            continue
        pair = (a, b) if a < b else (b, a)
        if pair in seen_edges:
            continue
        seen_edges.add(pair)
        edges_out.append([a, b])

    return {
        "version": version,
        "node_count": len(nodes_out),
        "edge_count": len(edges_out),
        "nodes": nodes_out,
        "edges": edges_out,
    }


def get_tree_geometry(version: str | None = None) -> dict[str, Any]:
    ver, tdir = _resolve_tree_dir(version)
    if not tdir:
        return {"ok": False, "error": "Local PoB TreeData not found. Run ./scripts/setup-local-pob.sh first."}

    if ver in _MEM_TREES:
        return _MEM_TREES[ver]

    ensure_dirs()
    cache_path = DATA_DIR / f"cache_pob_tree_{ver}.json"
    if cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if data.get("node_count", 0) > 500:
                _MEM_TREES[ver] = data
                return data
        except Exception:
            pass

    data = _parse_tree_lua(tdir / "tree.lua", ver)
    data["ok"] = True
    try:
        cache_path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    except OSError:
        pass
    _MEM_TREES[ver] = data
    return data
