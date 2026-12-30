"""Sub-second 3-tier GeForce Now price-check pipeline (zero hard runtime deps).

Tier 1: Compact cursor-cropped JPEG image (~40-95 KB instead of 2-5 MB PNG)
Tier 2: Optional local CPU OCR fast-path (RapidOCR ONNX or Tesseract CLI) ->
        tooltip item extraction -> parallel poe.ninja + Instant Buyout PoE Trade lookup (~0.5-1.5s)
Tier 3: Automatic fallback signal for Gemini Vision when OCR is unavailable or low confidence.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import logging
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .poe_ninja import lookup_ninja_price
from .poe_trade import TradeError, build_trade_query, parse_clipboard_item, search_trade

log = logging.getLogger("exile_ai.fast_pricecheck")

_RAPID_OCR_INSTANCE: Any = None
_RAPID_OCR_CHECKED = False


def detect_local_ocr_engine() -> str | None:
    """Return the fastest available local CPU OCR engine ('rapidocr' | 'tesseract' | None)."""
    global _RAPID_OCR_CHECKED, _RAPID_OCR_INSTANCE
    if not _RAPID_OCR_CHECKED:
        _RAPID_OCR_CHECKED = True
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _RAPID_OCR_INSTANCE = RapidOCR()
        except Exception:
            _RAPID_OCR_INSTANCE = None
    if _RAPID_OCR_INSTANCE is not None:
        return "rapidocr"
    if shutil.which("tesseract"):
        return "tesseract"
    return None


def run_local_ocr(image_bytes: bytes, *, suffix: str = ".jpg") -> tuple[str, float, str]:
    """Run local CPU OCR on tooltip image bytes. Returns (text, confidence 0..1, engine)."""
    engine = detect_local_ocr_engine()
    if not engine or not image_bytes:
        return "", 0.0, "none"

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        tf.write(image_bytes)
        tmp_path = Path(tf.name)

    try:
        if engine == "rapidocr" and _RAPID_OCR_INSTANCE is not None:
            result, _ = _RAPID_OCR_INSTANCE(str(tmp_path))
            if not result:
                return "", 0.0, "rapidocr"
            lines: list[str] = []
            scores: list[float] = []
            for item in result:
                if len(item) >= 3 and item[1]:
                    lines.append(str(item[1]).strip())
                    try:
                        scores.append(float(item[2]))
                    except (TypeError, ValueError):
                        pass
            conf = (sum(scores) / len(scores)) if scores else 0.0
            return "\n".join(lines), round(conf, 3), "rapidocr"

        if engine == "tesseract":
            # TSV output gives per-word OCR confidence so we know when to fall back to Vision
            tsv = subprocess.check_output(
                ["tesseract", str(tmp_path), "stdout", "--psm", "6", "tsv"],
                stderr=subprocess.DEVNULL,
                timeout=4,
                text=True,
            )
            lines_map: dict[tuple[str, str, str], list[str]] = {}
            confs: list[float] = []
            for row in tsv.splitlines()[1:]:
                cols = row.split("\t")
                if len(cols) < 12:
                    continue
                word = cols[11].strip()
                if not word:
                    continue
                try:
                    c = float(cols[10])
                    if c >= 0:
                        confs.append(c / 100.0)
                except ValueError:
                    pass
                key = (cols[2], cols[3], cols[4])
                lines_map.setdefault(key, []).append(word)
            text = "\n".join(" ".join(words) for words in lines_map.values())
            conf = (sum(confs) / len(confs)) if confs else 0.0
            return text, round(conf, 3), "tesseract"
    except (OSError, subprocess.SubprocessError, Exception) as exc:
        log.debug("Local OCR (%s) failed: %s", engine, exc)
        return "", 0.0, engine
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    return "", 0.0, "none"


_NOISE_LINE_RE = re.compile(
    r"^(?:requires|requirements|level\s+\d+|str|dex|int|quality|armour|evasion|energy shield|"
    r"physical damage|elemental damage|critical strike chance|attacks per second|weapon range|"
    r"item level|sockets|stack size|right click|shift click|place into|unidentified|corrupted|"
    r"mirrored|split|fractured item|synthesised item|experience|mana|cooldown|cast time|"
    r"cost|lasts\s+\d|consumes\s+\d|\d+/\d+|currently has)",
    re.IGNORECASE,
)


def extract_item_from_ocr_text(raw_text: str) -> dict[str, Any]:
    """Extract PoE item name, base type, ilvl, corruption, and mod lines from noisy OCR text."""
    text = (raw_text or "").replace("\r\n", "\n").strip()
    if not text:
        return {"name": "", "base_type": "", "item_level": None, "corrupted": False, "mods": [], "is_clipboard": False}

    # If the text already resembles a Ctrl+C item paste, delegate to parse_clipboard_item()
    if "Rarity:" in text and "--------" in text:
        parsed = parse_clipboard_item(text)
        parsed["is_clipboard"] = True
        return parsed

    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) >= 2 and not re.fullmatch(r"[\W_]+", ln)]

    item_level: int | None = None
    corrupted = False
    gem_level: int | None = None
    gem_quality: int | None = None

    for ln in lines:
        m_ilvl = re.search(r"Item\s*Level\s*:?\s*(\d{1,3})", ln, re.IGNORECASE)
        if m_ilvl:
            item_level = int(m_ilvl.group(1))
        if re.fullmatch(r"corrupted", ln, re.IGNORECASE):
            corrupted = True
        m_lvl = re.search(r"^Level\s*:?\s*(\d{1,2})\b", ln, re.IGNORECASE)
        if m_lvl:
            gem_level = int(m_lvl.group(1))
        m_qual = re.search(r"Quality\s*:?\s*\+?(\d{1,2})%", ln, re.IGNORECASE)
        if m_qual:
            gem_quality = int(m_qual.group(1))

    # Candidate header lines appear at the top before stats/requirements
    header_candidates: list[str] = []
    for ln in lines[:6]:
        if _NOISE_LINE_RE.match(ln):
            break
        # Ignore lines that look like pure numeric stat modifiers
        if re.match(r"^[+\-]?\d+%?\s", ln) or ln.startswith('"'):
            break
        # Strip leading/trailing OCR punctuation artifacts around title bars
        cleaned = re.sub(r"^[^A-Za-z0-9']+|\s*[^A-Za-z0-9')]+$", "", ln).strip()
        if 3 <= len(cleaned) <= 52 and re.search(r"[A-Za-z]{3,}", cleaned):
            header_candidates.append(cleaned)
        if len(header_candidates) >= 2:
            break

    name = header_candidates[0] if header_candidates else ""
    base_type = header_candidates[1] if len(header_candidates) >= 2 else ""

    # Remaining mod-like lines (lines containing numbers or known keywords after header)
    mods: list[str] = []
    for ln in lines[len(header_candidates):]:
        if _NOISE_LINE_RE.match(ln) or ln.startswith('"'):
            continue
        if re.search(r"\d|cannot|can't|explode|allocates|added passive skill|grants level", ln, re.IGNORECASE):
            mods.append(ln)

    return {
        "name": name,
        "base_type": base_type,
        "item_level": item_level,
        "corrupted": corrupted,
        "gem_level": gem_level,
        "gem_quality": gem_quality,
        "mods": mods[:12],
        "is_clipboard": False,
    }


def fast_price_check_image(
    image_base64: str,
    *,
    image_mime: str = "image/jpeg",
    game: str = "poe1",
    league: str = "Standard",
    min_confidence: float = 0.58,
) -> dict[str, Any]:
    """Run Tier-2 local OCR + parallel poe.ninja & Instant Buyout lookup.

    Returns `ok=True, mode='local_ocr'` when a clean price check succeeded locally,
    or `ok=False, mode='fallback_needed'` so callers immediately fall back to Gemini Vision.
    """
    t0 = time.perf_counter()
    engine = detect_local_ocr_engine()
    if not engine:
        return {
            "ok": False,
            "mode": "fallback_needed",
            "reason": "No local OCR engine installed (install tesseract-ocr or rapidocr-onnxruntime for sub-second offline OCR)",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    try:
        clean_b64 = image_base64.split(",", 1)[-1]
        img_bytes = base64.b64decode(clean_b64)
    except Exception as exc:
        return {
            "ok": False,
            "mode": "fallback_needed",
            "reason": f"Invalid base64 image: {exc}",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    suffix = ".jpg" if "jpeg" in (image_mime or "").lower() or "jpg" in (image_mime or "").lower() else ".png"
    ocr_text, conf, used_engine = run_local_ocr(img_bytes, suffix=suffix)
    item = extract_item_from_ocr_text(ocr_text)
    search_term = item.get("name") or item.get("base_type") or ""

    if conf < min_confidence or len(search_term) < 3:
        return {
            "ok": False,
            "mode": "fallback_needed",
            "reason": f"Low OCR confidence ({conf:.2f}) or item name unclear ('{search_term}')",
            "engine": used_engine,
            "confidence": conf,
            "item": item,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    # Query poe.ninja + live PoE Trade Instant Buyout in parallel!
    def _do_ninja() -> dict[str, Any]:
        if game != "poe1":
            return {"league": league, "query": search_term, "matches": []}
        try:
            return lookup_ninja_price(search_term, league=league, limit=5)
        except Exception as exc:
            log.debug("Fast pricecheck poe.ninja failed: %s", exc)
            return {"league": league, "query": search_term, "matches": []}

    def _do_trade() -> dict[str, Any] | None:
        try:
            payload = build_trade_query(term=search_term, game=game, online_only=True)
            payload["query"]["status"] = {"option": "securable"}
            if item.get("gem_level") or item.get("gem_quality"):
                misc = payload["query"].setdefault("filters", {}).setdefault("misc_filters", {}).setdefault("filters", {})
                if item.get("gem_level"):
                    misc["gem_level"] = {"min": int(item["gem_level"])}
                if item.get("gem_quality"):
                    misc["quality"] = {"min": int(item["gem_quality"])}
            return search_trade(payload, game=game, league=league, max_results=6)
        except TradeError as exc:
            log.debug("Fast pricecheck Trade API failed: %s", exc)
            return None
        except Exception as exc:
            log.debug("Fast pricecheck Trade unexpected error: %s", exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ninja = pool.submit(_do_ninja)
        f_trade = pool.submit(_do_trade)
        ninja_res = f_ninja.result()
        trade_res = f_trade.result()

    ninja_matches = ninja_res.get("matches") or []
    trade_total = (trade_res or {}).get("total", 0)
    if not ninja_matches and trade_total == 0:
        return {
            "ok": False,
            "mode": "fallback_needed",
            "reason": f"OCR read '{search_term}' but no exact poe.ninja or Instant Buyout match found — falling back to Vision",
            "engine": used_engine,
            "confidence": conf,
            "item": item,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    # Build a crisp instant summary string
    parts = [f"⚡ Fast Price Check ({used_engine} · {int((time.perf_counter() - t0) * 1000)} ms): {search_term}"]
    if ninja_matches:
        top = ninja_matches[0]
        div_txt = f" ({top['divine']} div)" if top.get("divine") else ""
        parts.append(f"poe.ninja: {top['name']} ≈ {top['chaos']}c{div_txt}")
    if trade_res and trade_res.get("summary"):
        s = trade_res["summary"]
        parts.append(f"Instant Buyout ({trade_total} listed): min {s['min']} / med {s['median']} {s['currency']}")

    return {
        "ok": True,
        "mode": "local_ocr",
        "engine": used_engine,
        "confidence": conf,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "league": league,
        "game": game,
        "item": item,
        "ninja": ninja_res,
        "trade": trade_res,
        "summary_text": " · ".join(parts),
    }
