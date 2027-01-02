/* Exile AI — Modular WoW-Style Overlay Controller (Drag, Resize, Snap Grid & Live Widgets) */
(() => {
  const $ = (id) => document.getElementById(id);

  const state = {
    editMode: false,
    layouts: null,
    config: null,
    pobGeo: null,
    pobBuild: null,
    activeStreamId: null,
    activeStreamEl: null,
    activeStreamText: "",
    hoverCount: 0,
  };

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, ms = 2200) {
    const el = $("overlayToast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), ms);
  }

  async function api(path, opts = {}) {
    const req = { headers: { "Content-Type": "application/json" }, ...opts };
    if (req.body && typeof req.body !== "string") req.body = JSON.stringify(req.body);
    const resp = await fetch(path, req);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  /* ===================== CLICK-THROUGH MANAGEMENT ===================== */
  function syncClickThrough() {
    if (!window.exileOverlay?.setClickThrough) return;
    if (state.editMode || !$("shareModal").classList.contains("hidden")) {
      window.exileOverlay.setClickThrough(false);
    } else {
      window.exileOverlay.setClickThrough(state.hoverCount <= 0);
    }
  }

  function bindHoverClickThrough(el) {
    el.addEventListener("pointerenter", () => {
      state.hoverCount += 1;
      syncClickThrough();
    });
    el.addEventListener("pointerleave", () => {
      state.hoverCount = Math.max(0, state.hoverCount - 1);
      syncClickThrough();
    });
  }

  /* ===================== ANCHOR-AWARE GEOMETRY & SNAPPING ===================== */
  function getActivePresetObj() {
    if (!state.layouts) return null;
    const pid = state.layouts.active_preset || "mapping";
    return state.layouts.presets?.[pid] || state.layouts.presets?.mapping || null;
  }

  function widgetRectFromConfig(cfg, wid = "") {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const isMin = Boolean(cfg.minimized);
    const minBarH = state.editMode ? 62 : 36;
    const baseW = isMin && wid === "control_dock" ? 156 : (cfg.w || 320);
    const baseH = isMin ? (wid === "control_dock" ? (state.editMode ? 72 : 44) : minBarH) : (cfg.h || 160);
    const w = Math.min(baseW, vw - 16);
    const h = Math.min(baseH, vh - 16);
    let left = cfg.x || 24;
    let top = cfg.y || 24;
    switch (cfg.anchor) {
      case "top-right":
        left = vw - w - (cfg.x || 0);
        top = cfg.y || 0;
        break;
      case "bottom-left":
        left = cfg.x || 0;
        top = vh - h - (cfg.y || 0);
        break;
      case "bottom-right":
        left = vw - w - (cfg.x || 0);
        top = vh - h - (cfg.y || 0);
        break;
      case "bottom-center":
        left = Math.round((vw - w) / 2) + (cfg.x || 0);
        top = vh - h - (cfg.y || 0);
        break;
      case "center":
        left = Math.round((vw - w) / 2) + (cfg.x || 0);
        top = Math.round((vh - h) / 2) + (cfg.y || 0);
        break;
      default:
        left = cfg.x || 0;
        top = cfg.y || 0;
    }
    left = Math.max(4, Math.min(vw - w - 4, Math.round(left)));
    top = Math.max(4, Math.min(vh - h - 4, Math.round(top)));
    return { left, top, w: Math.round(w), h: Math.round(h) };
  }

  function configFromRect(left, top, w, h, prevCfg = {}) {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rightDist = vw - (left + w);
    const bottomDist = vh - (top + h);
    const centerDist = Math.abs((left + w / 2) - vw / 2);

    let anchor = "top-left";
    let x = left;
    let y = top;

    if (bottomDist <= top && bottomDist < 180 && centerDist < 80) {
      anchor = "bottom-center";
      x = Math.round((left + w / 2) - vw / 2);
      y = Math.max(0, Math.round(bottomDist));
    } else if (rightDist < left && bottomDist < top) {
      anchor = "bottom-right";
      x = Math.max(0, Math.round(rightDist));
      y = Math.max(0, Math.round(bottomDist));
    } else if (rightDist < left) {
      anchor = "top-right";
      x = Math.max(0, Math.round(rightDist));
      y = Math.max(0, Math.round(top));
    } else if (bottomDist < top) {
      anchor = "bottom-left";
      x = Math.max(0, Math.round(left));
      y = Math.max(0, Math.round(bottomDist));
    } else {
      anchor = "top-left";
      x = Math.max(0, Math.round(left));
      y = Math.max(0, Math.round(top));
    }

    const isMin = Boolean(prevCfg.minimized);
    return {
      visible: prevCfg.visible !== false,
      minimized: isMin,
      anchor,
      x,
      y,
      // Preserve saved expanded size if dragged while minimized!
      w: isMin ? (prevCfg.w || Math.round(w)) : Math.round(w),
      h: isMin ? (prevCfg.h || Math.round(h)) : Math.round(h),
      opacity: prevCfg.opacity ?? 0.94,
      scale: prevCfg.scale ?? 1.0,
    };
  }

  function toggleWidgetMinimized(wid, forceState = null) {
    const preset = getActivePresetObj();
    const cfg = preset?.widgets?.[wid];
    if (!cfg) return;
    cfg.minimized = forceState === null ? !cfg.minimized : Boolean(forceState);
    applyLayoutToDom();
    persistLayouts();
  }

  function applyLayoutToDom() {
    const preset = getActivePresetObj();
    if (!preset) return;
    if (preset.mode === "classic") {
      window.exileOverlay?.switchToClassic?.();
      return;
    }

    let visibleSplitCount = 0;
    let minimizedSplitCount = 0;

    document.querySelectorAll(".exile-widget").forEach((el) => {
      const wid = el.dataset.widgetId;
      const cfg = preset.widgets?.[wid];
      if (!cfg) return;
      const isMin = Boolean(cfg.minimized);
      const rect = widgetRectFromConfig(cfg, wid);
      el.style.left = `${rect.left}px`;
      el.style.top = `${rect.top}px`;
      el.style.width = `${rect.w}px`;
      el.style.height = `${rect.h}px`;
      el.style.opacity = String(cfg.opacity ?? 0.94);
      el.classList.toggle("w-hidden", !cfg.visible);
      el.classList.toggle("w-minimized", isMin);
      const anc = el.querySelector(".drag-anchor");
      if (anc) anc.textContent = `${cfg.anchor} (${cfg.x}, ${cfg.y})`;
      const visBtn = el.querySelector(".vis-toggle-btn");
      if (visBtn) visBtn.textContent = cfg.visible ? "👁" : "⊘";
      const minBtn = el.querySelector(".min-toggle-btn");
      if (minBtn) {
        minBtn.textContent = isMin ? "▢" : "—";
        minBtn.title = isMin ? `Expand ${el.dataset.label || wid}` : `Minimize ${el.dataset.label || wid}`;
      }
      if (wid !== "control_dock" && cfg.visible) {
        visibleSplitCount += 1;
        if (isMin) minimizedSplitCount += 1;
      }
    });

    // Update dock active/minimized pills
    document.querySelectorAll("[data-toggle-widget]").forEach((btn) => {
      const wid = btn.dataset.toggleWidget;
      const cfg = preset.widgets?.[wid];
      btn.classList.toggle("active", Boolean(cfg?.visible && !cfg?.minimized));
      btn.classList.toggle("minimized", Boolean(cfg?.visible && cfg?.minimized));
    });

    const allMin = visibleSplitCount > 0 && minimizedSplitCount === visibleSplitCount;
    if ($("dockMinAllLbl")) $("dockMinAllLbl").textContent = allMin ? "Exp All" : "Min All";

    // Redraw mini passive tree after resize / expand
    drawMiniTree();
  }

  function renderPresetSelect() {
    const sel = $("presetSelect");
    if (!sel || !state.layouts) return;
    sel.innerHTML = "";
    for (const [pid, pval] of Object.entries(state.layouts.presets || {})) {
      const opt = document.createElement("option");
      opt.value = pid;
      opt.textContent = pval.label || pid;
      sel.appendChild(opt);
    }
    sel.value = state.layouts.active_preset || "mapping";
    const snapOn = Boolean(state.layouts.snap_enabled);
    const g = state.layouts.grid_size || 8;
    $("snapToggleBtn").textContent = snapOn ? `Snap: On (${g}px)` : "Snap: Off";
    $("snapToggleBtn").classList.toggle("active", snapOn);
  }

  function setEditMode(enabled) {
    state.editMode = Boolean(enabled);
    document.body.classList.toggle("edit-mode", state.editMode);
    $("editToolbar").classList.toggle("hidden", !state.editMode);
    $("dockLockIcon").textContent = state.editMode ? "🔓" : "🔒";
    $("dockLockLabel").textContent = state.editMode ? "Edit Mode" : "Locked";
    if (!state.editMode) {
      $("snapLineV").classList.add("hidden");
      $("snapLineH").classList.add("hidden");
    }
    applyLayoutToDom();
    syncClickThrough();
  }

  async function persistLayouts(toastMsg = null) {
    if (!state.layouts) return;
    try {
      const resp = await api("/api/layouts", { method: "POST", body: state.layouts });
      state.layouts = resp.layouts;
      if (toastMsg) showToast(toastMsg);
    } catch (err) {
      showToast(`Save failed: ${err.message}`, 3000);
    }
  }

  /* ===================== DRAG & RESIZE WITH 8PX GRID + EDGE SNAPPING ===================== */
  function snapCoord(val, w, isHorizontal, currentWid) {
    const snapOn = Boolean(state.layouts?.snap_enabled);
    const grid = state.layouts?.grid_size || 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const limit = isHorizontal ? vw : vh;
    let out = val;
    let guidePos = null;

    if (snapOn) {
      out = Math.round(out / grid) * grid;
      // Snap to viewport edges & center crosshair
      const candidates = [24, limit - w - 24, Math.round((limit - w) / 2)];
      const guideMap = new Map([
        [24, 24],
        [limit - w - 24, limit - 24],
        [Math.round((limit - w) / 2), Math.round(limit / 2)],
      ]);

      // Also snap to sibling widget edges
      document.querySelectorAll(".exile-widget").forEach((other) => {
        if (other.dataset.widgetId === currentWid) return;
        const r = other.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return;
        const edgeA = isHorizontal ? r.left : r.top;
        const edgeB = isHorizontal ? r.right : r.bottom;
        candidates.push(edgeA, edgeB + 16, edgeA - w - 16, edgeB - w);
        guideMap.set(edgeA, edgeA);
        guideMap.set(edgeB + 16, edgeB);
        guideMap.set(edgeA - w - 16, edgeA);
        guideMap.set(edgeB - w, edgeB);
      });

      for (const cand of candidates) {
        if (Math.abs(out - cand) <= 10) {
          out = cand;
          guidePos = guideMap.get(cand) ?? cand;
          break;
        }
      }
    }

    out = Math.max(4, Math.min(limit - w - 4, out));
    return { val: Math.round(out), guide: guidePos };
  }

  function initDragAndResize() {
    document.querySelectorAll(".exile-widget").forEach((widget) => {
      bindHoverClickThrough(widget);
      const wid = widget.dataset.widgetId;
      const bar = widget.querySelector(".widget-drag-bar");
      const visBtn = widget.querySelector(".vis-toggle-btn");

      visBtn?.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const preset = getActivePresetObj();
        if (!preset?.widgets?.[wid]) return;
        preset.widgets[wid].visible = !preset.widgets[wid].visible;
        applyLayoutToDom();
      });

      // Drag from top grip bar
      bar?.addEventListener("pointerdown", (ev) => {
        if (!state.editMode || ev.target.closest("button")) return;
        ev.preventDefault();
        const startX = ev.clientX;
        const startY = ev.clientY;
        const r = widget.getBoundingClientRect();
        widget.classList.add("dragging");

        const onMove = (me) => {
          const sx = snapCoord(r.left + (me.clientX - startX), r.width, true, wid);
          const sy = snapCoord(r.top + (me.clientY - startY), r.height, false, wid);
          widget.style.left = `${sx.val}px`;
          widget.style.top = `${sy.val}px`;

          const gv = $("snapLineV");
          const gh = $("snapLineH");
          if (sx.guide !== null) {
            gv.style.left = `${sx.guide}px`;
            gv.classList.remove("hidden");
          } else {
            gv.classList.add("hidden");
          }
          if (sy.guide !== null) {
            gh.style.top = `${sy.guide}px`;
            gh.classList.remove("hidden");
          } else {
            gh.classList.add("hidden");
          }
        };

        const onUp = () => {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          widget.classList.remove("dragging");
          $("snapLineV").classList.add("hidden");
          $("snapLineH").classList.add("hidden");
          const finalR = widget.getBoundingClientRect();
          const preset = getActivePresetObj();
          if (preset?.widgets?.[wid]) {
            preset.widgets[wid] = configFromRect(finalR.left, finalR.top, finalR.width, finalR.height, preset.widgets[wid]);
            applyLayoutToDom();
          }
        };

        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
      });

      // Corner resize handles
      widget.querySelectorAll(".resize-handle").forEach((handle) => {
        handle.addEventListener("pointerdown", (ev) => {
          if (!state.editMode) return;
          ev.preventDefault();
          ev.stopPropagation();
          const dir = handle.dataset.dir;
          const startX = ev.clientX;
          const startY = ev.clientY;
          const r = widget.getBoundingClientRect();
          const grid = state.layouts?.snap_enabled ? (state.layouts.grid_size || 8) : 1;
          widget.classList.add("resizing");

          const onMove = (me) => {
            const dx = me.clientX - startX;
            const dy = me.clientY - startY;
            let left = r.left;
            let top = r.top;
            let w = r.width;
            let h = r.height;

            if (dir.includes("e")) w = r.width + dx;
            if (dir.includes("s")) h = r.height + dy;
            if (dir.includes("w")) {
              w = r.width - dx;
              left = r.left + dx;
            }
            if (dir.includes("n")) {
              h = r.height - dy;
              top = r.top + dy;
            }

            w = Math.max(220, Math.round(w / grid) * grid);
            h = Math.max(56, Math.round(h / grid) * grid);
            widget.style.left = `${Math.max(4, Math.round(left))}px`;
            widget.style.top = `${Math.max(4, Math.round(top))}px`;
            widget.style.width = `${w}px`;
            widget.style.height = `${h}px`;
          };

          const onUp = () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            widget.classList.remove("resizing");
            const finalR = widget.getBoundingClientRect();
            const preset = getActivePresetObj();
            if (preset?.widgets?.[wid]) {
              preset.widgets[wid] = configFromRect(finalR.left, finalR.top, finalR.width, finalR.height, preset.widgets[wid]);
              applyLayoutToDom();
            }
          };

          window.addEventListener("pointermove", onMove);
          window.addEventListener("pointerup", onUp);
        });
      });
    });
  }

  /* ===================== LIVE WIDGET DATA LOADERS ===================== */
  async function refreshBuildPathWidget() {
    try {
      const { build_path: bp } = await api("/api/build-path");
      const steps = bp.steps || [];
      const done = steps.filter((s) => s.done).length;
      const pct = steps.length ? Math.round((done / steps.length) * 100) : 0;
      const stg = (bp.stage || "Active").split("—")[0].trim().slice(0, 16);
      $("wBpStage").textContent = `${stg} · ${pct}%`;
      $("wBpFill").style.width = `${pct}%`;
      $("wBpPct").textContent = `${pct}%`;
      const next = steps.find((s) => !s.done);
      $("wBpNextTitle").textContent = next ? next.title : "All milestones completed!";
    } catch (_) {}
  }

  function drawMiniTree() {
    const canvas = $("wPobCanvas");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 20) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const ab = state.pobBuild;
    const geo = state.pobGeo;
    if (!ab || !geo || !geo.nodes) {
      ctx.fillStyle = "#98938a";
      ctx.font = "11px sans-serif";
      ctx.fillText("Save a PoB Redux build to preview tree delta", 12, rect.height / 2);
      return;
    }

    const alloc = new Set((ab.allocated_nodes || []).map(String));
    const added = new Set((ab.diff_nodes?.added || []).map(String));
    const removed = new Set((ab.diff_nodes?.removed || []).map(String));
    const focusIds = [...alloc, ...added, ...removed];
    const pts = [];
    for (const id of focusIds) {
      const n = geo.nodes[id];
      if (n && typeof n.x === "number" && typeof n.y === "number") pts.push(n);
    }
    if (!pts.length) return;

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const p of pts) {
      if (p.x < minX) minX = p.x;
      if (p.x > maxX) maxX = p.x;
      if (p.y < minY) minY = p.y;
      if (p.y > maxY) maxY = p.y;
    }
    const pad = 16;
    const spanX = Math.max(100, maxX - minX);
    const spanY = Math.max(100, maxY - minY);
    const scale = Math.min((rect.width - pad * 2) / spanX, (rect.height - pad * 2) / spanY);
    const tx = (x) => pad + (x - minX) * scale + ((rect.width - pad * 2) - spanX * scale) / 2;
    const ty = (y) => pad + (y - minY) * scale + ((rect.height - pad * 2) - spanY * scale) / 2;

    // Edges between allocated/diff nodes
    ctx.strokeStyle = "rgba(212, 175, 106, 0.32)";
    ctx.lineWidth = 1;
    for (const id of focusIds) {
      const n = geo.nodes[id];
      if (!n || !n.out) continue;
      for (const oid of n.out) {
        const s = String(oid);
        if (!alloc.has(s) && !added.has(s) && !removed.has(s)) continue;
        const m = geo.nodes[s];
        if (!m) continue;
        ctx.beginPath();
        ctx.moveTo(tx(n.x), ty(n.y));
        ctx.lineTo(tx(m.x), ty(m.y));
        ctx.stroke();
      }
    }

    // Nodes (Gold allocated, Green added, Red removed)
    for (const id of focusIds) {
      const n = geo.nodes[id];
      if (!n) continue;
      let color = "#f2d493";
      let rad = n.isNotable || n.isKeystone ? 3.2 : 1.9;
      if (added.has(id)) { color = "#4ade80"; rad = 4.0; }
      else if (removed.has(id)) { color = "#f87171"; rad = 4.0; }
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(tx(n.x), ty(n.y), rad, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  async function refreshPobWidget() {
    try {
      const data = await api("/api/pob/status");
      state.pobBuild = data.active_build || null;
      const ab = state.pobBuild;
      if (ab?.stats) {
        const es = ab.stats.EnergyShield ? `${Math.round(Number(ab.stats.EnergyShield)).toLocaleString()} ES` : "";
        const dps = ab.stats.CombinedDPS ? `${(Number(ab.stats.CombinedDPS) / 1e6).toFixed(2)}M DPS` : "";
        $("wPobStatPill").textContent = [es, dps].filter(Boolean).join(" · ") || `Lv.${ab.meta?.level || "?"}`;
      }
      const prop = data.pending_proposal;
      if (prop && prop.id) {
        $("wPobPropLabel").textContent = `✨ ${prop.summary_label || "AI Edit Ready"}`;
        $("wPobPropBar").dataset.proposalId = prop.id;
        $("wPobPropBar").classList.remove("hidden");
      } else {
        $("wPobPropBar").classList.add("hidden");
      }
      if (!state.pobGeo) {
        const geo = await api(`/api/pob/tree${ab?.tree_version ? `?version=${encodeURIComponent(ab.tree_version)}` : ""}`);
        if (geo && geo.nodes) state.pobGeo = geo;
      }
      drawMiniTree();
    } catch (_) {}
  }

  async function refreshRadarWidget(force = false) {
    const list = $("wRadarList");
    const btn = $("wRadarSyncBtn");
    if (btn) btn.disabled = true;
    try {
      const league = state.config?.league || "Standard";
      const data = await api(`/api/radar/scan?league=${encodeURIComponent(league)}&method=arbitrage&limit=6&refresh=${force ? "1" : "0"}`);
      const rows = (data.top3 || []).slice(0, 4);
      const topPill = $("wRadarTopPill");
      if (!rows.length) {
        if (topPill) topPill.classList.add("hidden");
        list.innerHTML = `<div class="w-muted">No active Arbitrage plays in ${escapeHtml(league)}</div>`;
      } else {
        if (topPill) {
          topPill.textContent = `+${Math.round(rows[0].profit || 0)}c`;
          topPill.classList.remove("hidden");
        }
        list.innerHTML = rows
          .map(
            (r) => `
            <div class="w-radar-row" title="${escapeHtml(r.summary || "")}">
              <span class="w-radar-nm">${escapeHtml(r.name)}</span>
              <span class="w-radar-val">+${Math.round(r.profit || 0)}c (${Math.round(r.roi_pct || 0)}%)</span>
            </div>`
          )
          .join("");
      }
    } catch (err) {
      list.innerHTML = `<div class="w-muted">${escapeHtml(err.message)}</div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderPriceCheckPayload(fr) {
    const item = fr.item || {};
    const ninjaTop = (fr.ninja?.matches || [])[0];
    const tr = fr.trade;
    const body = $("wPcBody");
    body.querySelector(".w-pc-name").textContent = item.name || item.base_type || "Captured Item";
    body.querySelector(".w-pc-base").textContent =
      [item.base_type && item.base_type !== item.name ? item.base_type : "", item.item_level ? `iLvl ${item.item_level}` : "", `${fr.elapsed_ms || 0}ms`]
        .filter(Boolean)
        .join(" · ");
    body.querySelector(".w-pc-mods").innerHTML = (item.mods || [])
      .slice(0, 6)
      .map((m) => `<div>${escapeHtml(typeof m === "string" ? m : m.text || "")}</div>`)
      .join("") || `<div class="w-muted">Read via ${escapeHtml(fr.engine || "OCR")}</div>`;
    $("wPcNinja").textContent = ninjaTop ? `${ninjaTop.chaos}c${ninjaTop.divine ? ` (${ninjaTop.divine} div)` : ""}` : "—";
    $("wPcTrade").textContent = tr?.summary ? `${tr.summary.min}–${tr.summary.median} ${tr.summary.currency}` : "—";
    const verdict = ninjaTop && ninjaTop.chaos >= 30 ? "KEEP / SELL" : "CHECK ROLLS";
    $("wPcVerdict").textContent = verdict;
    if ($("wPcMiniPill")) {
      $("wPcMiniPill").textContent = ninjaTop ? `${ninjaTop.chaos}c · ${verdict}` : verdict;
    }
    // Auto-expand Price Check widget when a fresh F8 scan lands
    const preset = getActivePresetObj();
    if (preset?.widgets?.price_check) {
      preset.widgets.price_check.visible = true;
      preset.widgets.price_check.minimized = false;
      applyLayoutToDom();
    }
    if (tr?.trade_url) {
      $("wPcLink").href = tr.trade_url;
      $("wPcLink").classList.remove("hidden");
    } else {
      $("wPcLink").classList.add("hidden");
    }
  }

  /* ===================== QUICK AI CHAT WIDGET ===================== */
  async function sendOverlayChat(text) {
    const msgs = $("wChatMsgs");
    const uEl = document.createElement("div");
    uEl.className = "w-msg user";
    uEl.textContent = text;
    msgs.appendChild(uEl);

    const streamId = `ov_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const aEl = document.createElement("div");
    aEl.className = "w-msg assistant";
    aEl.textContent = "Thinking…";
    msgs.appendChild(aEl);
    msgs.scrollTop = msgs.scrollHeight;

    state.activeStreamId = streamId;
    state.activeStreamEl = aEl;
    state.activeStreamText = "";

    try {
      const resp = await api("/api/chat", {
        method: "POST",
        body: {
          stream_id: streamId,
          message: text,
          game: state.config?.game || "poe1",
          league: state.config?.league || "Standard",
        },
      });
      aEl.textContent = resp.assistant_message?.content || "Done.";
    } catch (err) {
      aEl.textContent = `Error: ${err.message}`;
    } finally {
      state.activeStreamId = null;
      state.activeStreamEl = null;
      msgs.scrollTop = msgs.scrollHeight;
    }
  }

  /* ===================== SSE LIVE EVENTS ===================== */
  function connectEvents() {
    const es = new EventSource("/api/events");
    es.addEventListener("chat_stream", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (state.activeStreamId && p.stream_id === state.activeStreamId && state.activeStreamEl && p.delta) {
          state.activeStreamText += p.delta;
          state.activeStreamEl.textContent = state.activeStreamText;
          $("wChatMsgs").scrollTop = $("wChatMsgs").scrollHeight;
        }
      } catch (_) {}
    });
    es.addEventListener("pob_proposal", () => refreshPobWidget());
    es.addEventListener("capture", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (p.fast_result?.ok) {
          renderPriceCheckPayload(p.fast_result);
          showToast(`⚡ Price Checked in ${p.fast_result.elapsed_ms} ms!`);
        } else if (p.kind === "image") {
          $("wPcVerdict").textContent = "SENT TO AI";
          showToast("Tooltip captured — analyzing with AI Vision…");
        }
      } catch (_) {}
    });
  }

  /* ===================== TOOLBAR & DOCK WIRING ===================== */
  function bindControls() {
    bindHoverClickThrough($("editToolbar"));

    $("dockLockBtn").addEventListener("click", () => setEditMode(!state.editMode));
    $("dockClassicBtn").addEventListener("click", () => {
      if (window.exileOverlay?.switchToClassic) {
        window.exileOverlay.switchToClassic();
      } else {
        window.location.href = "/";
      }
    });
    $("dockTradeBtn").addEventListener("click", () => {
      if (window.exileOverlay?.openTrade) {
        window.exileOverlay.openTrade(state.config?.game || "poe1");
      } else {
        window.open("https://www.pathofexile.com/trade", "_blank", "noopener");
      }
    });

    // Individual minimize / expand buttons + double-click on any widget header
    document.querySelectorAll("[data-min-widget]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        toggleWidgetMinimized(btn.dataset.minWidget);
      });
    });
    document.querySelectorAll(".exile-widget .w-head").forEach((hdr) => {
      hdr.addEventListener("dblclick", (ev) => {
        if (ev.target.closest("button")) return;
        const wid = hdr.closest(".exile-widget")?.dataset?.widgetId;
        if (wid) toggleWidgetMinimized(wid);
      });
    });

    $("dockMinAllBtn")?.addEventListener("click", () => {
      const preset = getActivePresetObj();
      if (!preset?.widgets) return;
      const splitIds = Object.keys(preset.widgets).filter((id) => id !== "control_dock" && preset.widgets[id].visible);
      const shouldExpand = splitIds.length > 0 && splitIds.every((id) => preset.widgets[id].minimized);
      for (const id of splitIds) {
        preset.widgets[id].minimized = !shouldExpand;
      }
      applyLayoutToDom();
      persistLayouts(shouldExpand ? "Expanded all widgets" : "Minimized all widgets");
    });

    $("expandAllBtn")?.addEventListener("click", () => {
      const preset = getActivePresetObj();
      if (!preset?.widgets) return;
      for (const id of Object.keys(preset.widgets)) {
        preset.widgets[id].minimized = false;
      }
      applyLayoutToDom();
      persistLayouts("Expanded all widgets");
    });

    document.querySelectorAll("[data-toggle-widget]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wid = btn.dataset.toggleWidget;
        const preset = getActivePresetObj();
        const cfg = preset?.widgets?.[wid];
        if (!cfg) return;
        if (!cfg.visible) {
          cfg.visible = true;
          cfg.minimized = false;
        } else if (cfg.minimized) {
          cfg.minimized = false;
        } else {
          cfg.minimized = true;
        }
        applyLayoutToDom();
        persistLayouts();
      });
    });

    $("presetSelect").addEventListener("change", (e) => {
      if (!state.layouts) return;
      state.layouts.active_preset = e.target.value;
      applyLayoutToDom();
      persistLayouts(`Switched to ${state.layouts.presets[e.target.value]?.label || e.target.value}`);
    });

    $("snapToggleBtn").addEventListener("click", () => {
      if (!state.layouts) return;
      state.layouts.snap_enabled = !state.layouts.snap_enabled;
      renderPresetSelect();
    });

    $("resetLayoutBtn").addEventListener("click", async () => {
      const pid = state.layouts?.active_preset || "mapping";
      const resp = await api("/api/layouts/reset", { method: "POST", body: { preset_id: pid } });
      state.layouts = resp.layouts;
      renderPresetSelect();
      applyLayoutToDom();
      showToast("Preset reset to default!");
    });

    $("saveLockBtn").addEventListener("click", async () => {
      await persistLayouts("Layout saved & locked!");
      setEditMode(false);
    });

    // Share / Export-Import modal
    $("exportImportBtn").addEventListener("click", () => {
      $("shareTextarea").value = JSON.stringify(state.layouts, null, 2);
      $("shareModal").classList.remove("hidden");
      syncClickThrough();
    });
    $("shareCloseBtn").addEventListener("click", () => {
      $("shareModal").classList.add("hidden");
      syncClickThrough();
    });
    $("shareCopyBtn").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("shareTextarea").value);
        showToast("Copied layout JSON!");
      } catch (_) {}
    });
    $("shareImportBtn").addEventListener("click", async () => {
      try {
        const parsed = JSON.parse($("shareTextarea").value);
        const resp = await api("/api/layouts", { method: "POST", body: parsed });
        state.layouts = resp.layouts;
        renderPresetSelect();
        applyLayoutToDom();
        $("shareModal").classList.add("hidden");
        syncClickThrough();
        showToast("Imported layout!");
      } catch (err) {
        showToast(`Invalid JSON: ${err.message}`, 3500);
      }
    });

    $("wRadarSyncBtn").addEventListener("click", () => refreshRadarWidget(true));
    $("wTriggerPcBtn").addEventListener("click", () => {
      if (window.exileOverlay?.triggerPriceCheck) {
        window.exileOverlay.triggerPriceCheck();
      } else {
        showToast("Press F8 while hovering an item in-game!");
      }
    });

    $("wPobApplyBtn").addEventListener("click", async () => {
      const pid = $("wPobPropBar").dataset.proposalId || null;
      await api("/api/pob/proposal/apply", { method: "POST", body: { proposal_id: pid } });
      showToast("Applied PoB edits (backup saved)!");
      refreshPobWidget();
    });
    $("wPobDiscardBtn").addEventListener("click", async () => {
      await api("/api/pob/proposal/discard", { method: "POST", body: {} });
      showToast("Discarded proposal.");
      refreshPobWidget();
    });

    $("wChatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const txt = $("wChatInput").value.trim();
      if (!txt) return;
      $("wChatInput").value = "";
      sendOverlayChat(txt);
    });

    window.addEventListener("keydown", (e) => {
      if (e.key === "F11") {
        e.preventDefault();
        setEditMode(!state.editMode);
      } else if (e.key === "Escape" && state.editMode) {
        setEditMode(false);
      }
    });
    window.addEventListener("resize", applyLayoutToDom);

    if (window.exileOverlay?.onToggleEditMode) {
      window.exileOverlay.onToggleEditMode(() => setEditMode(!state.editMode));
    }
  }

  async function init() {
    initDragAndResize();
    bindControls();
    try {
      const [{ config }, { layouts }] = await Promise.all([api("/api/config"), api("/api/layouts")]);
      state.config = config;
      state.layouts = layouts;
      if ($("wChatModel")) $("wChatModel").textContent = config.model || "AI";
      renderPresetSelect();
      applyLayoutToDom();
      connectEvents();
      refreshBuildPathWidget();
      refreshPobWidget();
      refreshRadarWidget(false);
    } catch (err) {
      showToast(`Overlay init error: ${err.message}`, 4000);
    }
  }

  init();
})();
