/* Exile AI Overlay — Client App */
(() => {
  const state = {
    config: null,
    activeTab: "chat",
    buildPath: null,
    buildPathHash: "",
    pobSelectedPath: "",
    pobHash: "",
    pobActiveBuild: null,
    pobTreeGeo: null,
    pobTreeVersion: "",
    treeCam: { x: 0, y: 0, scale: 0.025, dragging: false, lastX: 0, lastY: 0 },
    chatMode: "mirror",
    mirrorHash: "",
    mirrorTimer: null,
    localSentPending: [],
    sessions: [],
    currentSessionId: null,
    pendingImageBase64: null,
    pendingImageMime: "image/png",
    parsedItem: null,
    manualStatFilters: [],
    isSending: false,
    activeStreamId: null,
    activeStreamEl: null,
    activeStreamText: "",
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg, duration = 2200) {
    const el = $("globalToast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), duration);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMarkdown(md) {
    // Lightweight safe Markdown formatter for compact overlay chat
    let text = escapeHtml(md || "");
    text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    text = text.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener">$1</a>'
    );

    const lines = text.split("\n");
    const out = [];
    let inList = false;
    for (const line of lines) {
      const m = line.match(/^\s*[-*•]\s+(.*)$/);
      if (m) {
        if (!inList) {
          out.push("<ul>");
          inList = true;
        }
        out.push(`<li>${m[1]}</li>`);
      } else {
        if (inList) {
          out.push("</ul>");
          inList = false;
        }
        if (line.trim()) {
          out.push(`<p>${line}</p>`);
        }
      }
    }
    if (inList) out.push("</ul>");
    return out.join("");
  }

  async function api(path, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json" },
      ...options,
    };
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function applyOpacity(val) {
    const num = Math.max(0.4, Math.min(1, Number(val) || 0.92));
    document.documentElement.style.setProperty("--bg-alpha", String(num));
    $("opacityRange").value = String(Math.round(num * 100));
    $("opacityValue").textContent = `${Math.round(num * 100)}%`;
    // Notify native Electron or GTK/WebKit2 overlay window if present
    try {
      if (window.exileHUD?.setOpacity) {
        window.exileHUD.setOpacity(num);
      } else if (window.webkit?.messageHandlers?.overlayOpacity) {
        window.webkit.messageHandlers.overlayOpacity.postMessage(num);
      }
    } catch (_) {}
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    if (tabName === "pob") {
      loadPobOverview(false);
    } else if (tabName === "path") {
      loadBuildPath(false);
    } else if (tabName === "chat" && state.chatMode === "mirror") {
      refreshMirror(false);
    }
  }

  async function copyToClipboard(text, label = "Copied to clipboard!") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(label);
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      showToast(label);
    }
  }

  /* ===================== TRADE RESULT CARD RENDERER ===================== */
  function buildTradeCardElement(result) {
    const card = document.createElement("div");
    card.className = "trade-card";

    const header = document.createElement("div");
    header.className = "trade-card-header";

    const pills = document.createElement("div");
    pills.className = "trade-summary-pills";

    const totalSpan = document.createElement("span");
    totalSpan.innerHTML = `<strong>${escapeHtml(result.total)}</strong> listed (${escapeHtml(result.league)})`;
    pills.appendChild(totalSpan);

    if (result.summary) {
      const s = result.summary;
      const minPill = document.createElement("span");
      minPill.className = "price-pill";
      minPill.textContent = `Min ${s.min} ${s.currency} · Med ${s.median}`;
      pills.appendChild(minPill);
    }

    header.appendChild(pills);

    if (result.trade_url) {
      const link = document.createElement("a");
      link.className = "gold-link";
      link.href = result.trade_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "Open Trade ↗";
      header.appendChild(link);
    }
    card.appendChild(header);

    const list = document.createElement("div");
    list.className = "listing-list";

    if (!result.listings || result.listings.length === 0) {
      const empty = document.createElement("div");
      empty.style.padding = "12px";
      empty.style.color = "var(--text-muted)";
      empty.textContent = "No matching online listings found. Try relaxing a mod filter or max price.";
      list.appendChild(empty);
    } else {
      for (const item of result.listings) {
        const row = document.createElement("div");
        row.className = "listing-row";

        if (item.icon) {
          const img = document.createElement("img");
          img.className = "listing-icon";
          img.src = item.icon;
          img.alt = "";
          img.loading = "lazy";
          row.appendChild(img);
        }

        const main = document.createElement("div");
        main.className = "listing-main";

        const top = document.createElement("div");
        top.className = "listing-top";
        const nameEl = document.createElement("div");
        nameEl.className = "listing-name";
        nameEl.textContent = item.name + (item.ilvl ? ` (iLvl ${item.ilvl})` : "");
        const priceEl = document.createElement("div");
        priceEl.className = "listing-price";
        priceEl.textContent =
          item.price_amount != null
            ? `${item.price_amount} ${item.price_currency}`
            : "Unpriced";
        top.append(nameEl, priceEl);
        main.appendChild(top);

        const allMods = [
          ...(item.implicit_mods || []),
          ...(item.fractured_mods || []),
          ...(item.explicit_mods || []),
        ].slice(0, 4);
        if (allMods.length) {
          const modsEl = document.createElement("div");
          modsEl.className = "listing-mods";
          for (const m of allMods) {
            const line = document.createElement("div");
            line.textContent = m;
            modsEl.appendChild(line);
          }
          main.appendChild(modsEl);
        }

        const foot = document.createElement("div");
        foot.className = "listing-foot";
        const seller = document.createElement("span");
        const statusClass =
          item.status === "online" ? "online" : item.status === "afk" ? "afk" : "";
        seller.innerHTML = `<span class="status-dot ${statusClass}"></span>${escapeHtml(
          item.seller_ign || item.seller_account || "Seller"
        )}`;
        foot.appendChild(seller);

        if (item.whisper) {
          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "mini-btn gold";
          copyBtn.textContent = "Copy Whisper";
          copyBtn.addEventListener("click", () =>
            copyToClipboard(item.whisper, "Whisper copied! Paste in PoE chat.")
          );
          foot.appendChild(copyBtn);
        }
        main.appendChild(foot);
        row.appendChild(main);
        list.appendChild(row);
      }
    }

    card.appendChild(list);
    return card;
  }

  /* ===================== CONFIG & LEAGUES ===================== */
  async function loadLeagues(game, selectedLeague = null) {
    const sel = $("leagueSelect");
    try {
      const data = await api(`/api/leagues?game=${encodeURIComponent(game)}`);
      sel.innerHTML = "";
      const leagues = data.leagues || [{ id: "Standard", text: "Standard" }];
      for (const lg of leagues) {
        const opt = document.createElement("option");
        opt.value = lg.id;
        opt.textContent = lg.text || lg.id;
        sel.appendChild(opt);
      }
      const target = selectedLeague || state.config?.league;
      if (target && leagues.some((l) => l.id === target)) {
        sel.value = target;
      } else if (leagues.length) {
        sel.value = leagues[0].id;
        await api("/api/config", { method: "POST", body: { league: sel.value } });
      }
    } catch (_) {
      sel.innerHTML = '<option value="Standard">Standard</option>';
    }
  }

  function syncProviderFormVisibility(presetKey) {
    const isGemini = presetKey === "gemini";
    $("geminiKeyField")?.classList.toggle("hidden", !isGemini);
    $("openaiBaseUrlField")?.classList.toggle("hidden", isGemini);
    $("openaiKeyField")?.classList.toggle("hidden", isGemini);
  }

  function applyEditionUi(isDev) {
    // Public Edition hides VS Code / Antigravity-only controls cleanly
    document.querySelector(".chat-mode-bar")?.classList.toggle("hidden", !isDev);
    $("devEngineField")?.classList.toggle("hidden", !isDev);
    if (!isDev && state.chatMode === "mirror") {
      setChatMode("gemini");
    }
  }

  async function loadConfig() {
    const { config } = await api("/api/config");
    state.config = config;

    document.querySelectorAll(".game-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.game === config.game);
    });

    applyEditionUi(Boolean(config.is_dev_edition));

    $("apiKeyBanner").classList.toggle(
      "hidden",
      (Boolean(config.is_dev_edition) && state.chatMode === "mirror") || Boolean(config.has_ai_ready)
    );
    $("apiKeyStatus").textContent = config.has_gemini_api_key
      ? `(saved: ${config.gemini_api_key_preview})`
      : "(not set)";
    if ($("openaiKeyStatus")) {
      $("openaiKeyStatus").textContent = config.has_openai_api_key
        ? `(saved: ${config.openai_api_key_preview})`
        : "(not set / optional for local)";
    }

    // Detect active provider preset
    let preset = "gemini";
    if (config.ai_provider === "openai_compat") {
      const bu = (config.openai_base_url || "").toLowerCase();
      if (bu.includes("openrouter.ai")) preset = "openrouter";
      else if (bu.includes("11434")) preset = "ollama";
      else if (bu.includes("1234")) preset = "lmstudio";
      else preset = "openai";
    }
    if ($("providerPresetSelect")) $("providerPresetSelect").value = preset;
    if ($("openaiBaseUrlInput")) $("openaiBaseUrlInput").value = config.openai_base_url || "";
    syncProviderFormVisibility(preset);

    if ($("engineSelect") && config.agent_engine) {
      $("engineSelect").value = config.agent_engine;
    }

    const modelSel = $("modelSelect");
    if (config.model && ![...modelSel.options].some((o) => o.value === config.model)) {
      const opt = document.createElement("option");
      opt.value = config.model;
      opt.textContent = config.model;
      modelSel.prepend(opt);
    }
    modelSel.value = config.model;
    if ($("customModelInput")) $("customModelInput").value = "";

    applyOpacity(config.opacity);
    $("app").classList.toggle("compact", Boolean(config.compact_mode));
    $("compactBtn").classList.toggle("active", Boolean(config.compact_mode));

    if ($("hotkeyPricecheckInput")) $("hotkeyPricecheckInput").value = config.hotkey_pricecheck || "F8";
    if ($("hotkeyHudInput")) $("hotkeyHudInput").value = config.hotkey_hud || "F9";
    if ($("hotkeyChatInput")) $("hotkeyChatInput").value = config.hotkey_chat || "F10";
    if ($("radarAccountInput") && config.poe_account) $("radarAccountInput").value = config.poe_account;

    await loadLeagues(config.game, config.league);
  }

  /* ===================== ANTIGRAVITY LIVE MIRROR ===================== */
  function updateBridgePill(active) {
    const pill = $("agBridgeStatus");
    if (!pill) return;
    pill.classList.toggle("online", Boolean(active));
    pill.classList.toggle("offline", !active);
    pill.textContent = active ? "● Connected" : "○ Standby";
    pill.title = active
      ? "Connected directly to this Antigravity chat — type below & hit Send!"
      : "Standby — say 'listen to overlay' in Antigravity to reconnect the live inbox.";
  }

  async function refreshMirror(forceScroll = false) {
    if (state.chatMode !== "mirror") return;
    try {
      const data = await api("/api/antigravity-mirror");
      updateBridgePill(Boolean(data.listener_active));
      const msgs = data.messages || [];
      const pending = data.pending_messages || [];

      // Clear local optimistic pending items once a newer assistant reply arrives
      const lastMsg = msgs[msgs.length - 1];
      if (state.localSentPending.length && lastMsg && lastMsg.role === "assistant") {
        const lastCreated = Date.parse(lastMsg.created_at || "") || 0;
        state.localSentPending = state.localSentPending.filter(
          (p) => p.sentAtMs > lastCreated + 1000
        );
      }

      const hash = `${msgs.length}:${lastMsg?.id || ""}:${(lastMsg?.content || "").length}:${pending.length}:${state.localSentPending.length}:${data.listener_active}`;
      if (hash === state.mirrorHash && !forceScroll) return;
      state.mirrorHash = hash;

      const container = $("chatMessages");
      const nearBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight < 90;
      container.innerHTML = "";
      if (!msgs.length && !pending.length && !state.localSentPending.length) {
        container.innerHTML = `
          <div class="empty-state">
            <h3>Connected to This Antigravity Chat</h3>
            <p>Type a message below and hit <strong>Send</strong> — it goes straight to Antigravity with full memory, local PoB Redux sync, and live PoE Trade!</p>
          </div>`;
        return;
      }
      for (const m of msgs) {
        appendMessageElement(m);
      }

      // Render queued/in-flight overlay messages awaiting Antigravity's reply
      const shownIds = new Set();
      for (const p of [...pending, ...state.localSentPending]) {
        const key = p.id || p.text;
        if (shownIds.has(key)) continue;
        shownIds.add(key);
        appendMessageElement({
          role: "user",
          content: p.text || "[Screenshot attached]",
        });
      }
      if (pending.length || state.localSentPending.length) {
        const waiting = document.createElement("div");
        waiting.className = "msg assistant";
        waiting.innerHTML = `<div class="msg-bubble"><span class="thinking-dots">Antigravity is working on your request...</span></div>`;
        container.appendChild(waiting);
      }

      if (forceScroll || nearBottom) {
        container.scrollTop = container.scrollHeight;
      }
    } catch (_) {}
  }

  function setChatMode(mode) {
    state.chatMode = mode;
    const isMirror = mode === "mirror";
    $("modeMirrorBtn").classList.toggle("active", isMirror);
    $("modeGeminiBtn").classList.toggle("active", !isMirror);
    $("sessionBar").classList.toggle("hidden", isMirror);
    $("agBridgeStatus").classList.toggle("hidden", !isMirror);
    $("apiKeyBanner").classList.toggle(
      "hidden",
      (Boolean(state.config?.is_dev_edition) && isMirror) || Boolean(state.config?.has_ai_ready)
    );
    $("chatInput").placeholder = isMirror
      ? "Message THIS Antigravity chat directly (PoB Redux, Trade, Build Path, or F7 / Ctrl+V screenshot)..."
      : "Ask Standalone Gemini AI, search trade, or Ctrl+V an item / GFN screenshot...";

    clearInterval(state.mirrorTimer);
    if (isMirror) {
      state.mirrorHash = "";
      refreshMirror(true);
      state.mirrorTimer = setInterval(() => {
        if (document.hidden || state.activeTab !== "chat") return;
        refreshMirror(false);
      }, 1800);
    } else if (state.currentSessionId) {
      loadMessages(state.currentSessionId);
    }
  }

  async function popAntigravityChat() {
    try {
      await api("/api/pop-antigravity", { method: "POST", body: {} });
    } catch (err) {
      showToast(err.message);
    }
  }

  /* ===================== LOCAL POB REDUX: TREE + GEAR + GEMS + CHANGELOG ===================== */
  function fmtNum(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v ?? "—");
    if (Math.abs(n) >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
    if (Math.abs(n) >= 10_000) return `${(n / 1_000).toFixed(1)}k`;
    return Math.round(n).toLocaleString();
  }

  function renderSocketChainHtml(socketsStr, gemsFallback = []) {
    // Renders e.g. "W-W-W-B-B-B" or "WW-W-W" as authentic colored linked socket dots
    if (socketsStr && /[RGBW]/i.test(socketsStr)) {
      const tokens = socketsStr.trim().split(/\s+/);
      return `<span class="socket-chain">${tokens
        .map((grp) => {
          const letters = grp.replace(/[^RGBW]/gi, "").toUpperCase().split("");
          return letters
            .map((c) => `<i class="sock-dot ${c}"></i>`)
            .join('<i class="sock-link"></i>');
        })
        .join('<i class="sock-gap"></i>')}</span>`;
    }
    if (gemsFallback.length) {
      return `<span class="socket-chain">${gemsFallback
        .map((g) => `<i class="sock-dot ${escapeHtml(g.color || "W")}"></i>`)
        .join('<i class="sock-link"></i>')}</span>`;
    }
    return "";
  }

  async function ensureTreeGeometry(version) {
    const ver = version || "";
    if (state.pobTreeGeo && state.pobTreeVersion === ver) return state.pobTreeGeo;
    const qs = ver ? `?version=${encodeURIComponent(ver)}` : "";
    const data = await api(`/api/pob/tree${qs}`);
    if (data && data.ok) {
      state.pobTreeGeo = data;
      state.pobTreeVersion = ver;
      return data;
    }
    return null;
  }

  function fitTreeCamera(onlyAllocated = true) {
    const geo = state.pobTreeGeo;
    const canvas = $("pobTreeCanvas");
    if (!geo || !canvas) return;
    const ab = state.pobActiveBuild;
    const allocIds = new Set(ab?.allocated_nodes || []);
    const addedIds = new Set(ab?.diff_nodes?.added || []);
    const removedIds = new Set(ab?.diff_nodes?.removed || []);
    const targetIds = new Set([...allocIds, ...addedIds, ...removedIds]);

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const [nid, info] of Object.entries(geo.nodes)) {
      if (onlyAllocated && targetIds.size > 0 && !targetIds.has(nid)) continue;
      if (!onlyAllocated && info[4]) continue; // skip floating ascendancy islands in full-tree fit
      const [x, y] = info;
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    if (!Number.isFinite(minX)) return;
    const pad = onlyAllocated ? 1400 : 800;
    const spanX = Math.max(1200, maxX - minX + pad * 2);
    const spanY = Math.max(1200, maxY - minY + pad * 2);
    const cw = canvas.clientWidth || 500;
    const ch = canvas.clientHeight || 360;
    state.treeCam.scale = Math.min(cw / spanX, ch / spanY);
    state.treeCam.x = (minX + maxX) / 2;
    state.treeCam.y = (minY + maxY) / 2;
    drawPassiveTree();
  }

  function drawPassiveTree() {
    const geo = state.pobTreeGeo;
    const canvas = $("pobTreeCanvas");
    if (!geo || !canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const cw = canvas.clientWidth || 500;
    const ch = canvas.clientHeight || 360;
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
      canvas.width = Math.round(cw * dpr);
      canvas.height = Math.round(ch * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);

    const { x: cx, y: cy, scale } = state.treeCam;
    const toScreenX = (wx) => (wx - cx) * scale + cw / 2;
    const toScreenY = (wy) => (wy - cy) * scale + ch / 2;

    const ab = state.pobActiveBuild;
    const alloc = new Set(ab?.allocated_nodes || []);
    const added = new Set(ab?.diff_nodes?.added || []);
    const removed = new Set(ab?.diff_nodes?.removed || []);
    const ascName = ab?.meta?.ascendancy || "";

    // 1. Background edges (dim) + Allocated / Diff edges (bright)
    ctx.lineWidth = Math.max(0.7, scale * 22);
    ctx.strokeStyle = "rgba(180, 165, 130, 0.14)";
    ctx.beginPath();
    for (const [a, b] of geo.edges) {
      const na = geo.nodes[a];
      const nb = geo.nodes[b];
      if (!na || !nb) continue;
      if (na[4] && na[4] !== ascName && !alloc.has(a)) continue;
      ctx.moveTo(toScreenX(na[0]), toScreenY(na[1]));
      ctx.lineTo(toScreenX(nb[0]), toScreenY(nb[1]));
    }
    ctx.stroke();

    // Allocated edges in bright gold
    ctx.lineWidth = Math.max(1.8, scale * 52);
    ctx.strokeStyle = "#d4af6a";
    ctx.beginPath();
    for (const [a, b] of geo.edges) {
      if (!alloc.has(a) || !alloc.has(b)) continue;
      const na = geo.nodes[a];
      const nb = geo.nodes[b];
      if (!na || !nb) continue;
      ctx.moveTo(toScreenX(na[0]), toScreenY(na[1]));
      ctx.lineTo(toScreenX(nb[0]), toScreenY(nb[1]));
    }
    ctx.stroke();

    // Added edges in emerald green
    if (added.size) {
      ctx.lineWidth = Math.max(2.2, scale * 65);
      ctx.strokeStyle = "#4ade80";
      ctx.beginPath();
      for (const [a, b] of geo.edges) {
        if (!((added.has(a) && (alloc.has(b) || added.has(b))) || (added.has(b) && (alloc.has(a) || added.has(a))))) continue;
        const na = geo.nodes[a];
        const nb = geo.nodes[b];
        if (!na || !nb) continue;
        ctx.moveTo(toScreenX(na[0]), toScreenY(na[1]));
        ctx.lineTo(toScreenX(nb[0]), toScreenY(nb[1]));
      }
      ctx.stroke();
    }

    // 2. Nodes
    const labeled = [];
    for (const [nid, info] of Object.entries(geo.nodes)) {
      const [wx, wy, kind, name, asc] = info;
      if (kind === "M" || kind === "C") continue;
      if (asc && asc !== ascName && !alloc.has(nid) && !added.has(nid) && !removed.has(nid)) continue;
      const sx = toScreenX(wx);
      const sy = toScreenY(wy);
      if (sx < -20 || sx > cw + 20 || sy < -20 || sy > ch + 20) continue;

      const isAdded = added.has(nid);
      const isRemoved = removed.has(nid);
      const isAlloc = alloc.has(nid);

      let baseR = kind === "K" ? 110 : kind === "N" || kind === "J" ? 72 : 40;
      let r = Math.max(kind === "K" ? 4.5 : kind === "N" ? 3.2 : 1.7, baseR * scale);

      ctx.beginPath();
      if (kind === "J") {
        // Diamond shape for Jewel Sockets
        ctx.moveTo(sx, sy - r * 1.25);
        ctx.lineTo(sx + r * 1.25, sy);
        ctx.lineTo(sx, sy + r * 1.25);
        ctx.lineTo(sx - r * 1.25, sy);
        ctx.closePath();
      } else {
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
      }

      if (isAdded) {
        ctx.fillStyle = "#4ade80";
        ctx.fill();
        ctx.lineWidth = 1.6;
        ctx.strokeStyle = "#ecfdf5";
        ctx.stroke();
        if (name) labeled.push([sx, sy - r - 4, `+ ${name}`, "#4ade80"]);
      } else if (isRemoved) {
        ctx.fillStyle = "#f87171";
        ctx.fill();
        ctx.lineWidth = 1.6;
        ctx.strokeStyle = "#fef2f2";
        ctx.stroke();
        if (name) labeled.push([sx, sy - r - 4, `- ${name}`, "#f87171"]);
      } else if (isAlloc) {
        ctx.fillStyle = kind === "K" ? "#f5d99a" : kind === "J" ? "#68c48d" : "#e3ba6c";
        ctx.fill();
        if (kind === "K" || (kind === "N" && scale > 0.045)) {
          labeled.push([sx, sy - r - 4, name, "#f5d99a"]);
        }
      } else {
        ctx.fillStyle = kind === "K" ? "rgba(212,175,106,0.38)" : "rgba(150,155,175,0.22)";
        ctx.fill();
      }
    }

    // 3. Draw crisp labels for Keystones & AI diff nodes
    if (labeled.length) {
      ctx.font = "600 10.5px Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      for (const [lx, ly, txt, color] of labeled.slice(0, 35)) {
        const w = ctx.measureText(txt).width + 8;
        ctx.fillStyle = "rgba(11, 13, 18, 0.85)";
        ctx.fillRect(lx - w / 2, ly - 11, w, 14);
        ctx.fillStyle = color;
        ctx.fillText(txt, lx, ly - 1);
      }
    }
  }

  function initTreeCanvasInteractions() {
    const canvas = $("pobTreeCanvas");
    const tip = $("treeNodeTooltip");
    if (!canvas) return;

    canvas.addEventListener("mousedown", (e) => {
      state.treeCam.dragging = true;
      state.treeCam.lastX = e.clientX;
      state.treeCam.lastY = e.clientY;
    });
    window.addEventListener("mouseup", () => {
      state.treeCam.dragging = false;
    });
    canvas.addEventListener("mousemove", (e) => {
      const geo = state.pobTreeGeo;
      if (!geo) return;
      if (state.treeCam.dragging) {
        const dx = e.clientX - state.treeCam.lastX;
        const dy = e.clientY - state.treeCam.lastY;
        state.treeCam.lastX = e.clientX;
        state.treeCam.lastY = e.clientY;
        state.treeCam.x -= dx / state.treeCam.scale;
        state.treeCam.y -= dy / state.treeCam.scale;
        drawPassiveTree();
        tip.classList.add("hidden");
        return;
      }

      // Hover hit-test nearest node
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const cw = canvas.clientWidth || 500;
      const ch = canvas.clientHeight || 360;
      const wx = (mx - cw / 2) / state.treeCam.scale + state.treeCam.x;
      const wy = (my - ch / 2) / state.treeCam.scale + state.treeCam.y;
      const hitRadius = Math.max(95, 14 / state.treeCam.scale);
      const hitR2 = hitRadius * hitRadius;

      let best = null;
      let bestD2 = hitR2;
      const ab = state.pobActiveBuild;
      const ascName = ab?.meta?.ascendancy || "";
      for (const [nid, info] of Object.entries(geo.nodes)) {
        if (info[2] === "M" || info[2] === "C") continue;
        if (info[4] && info[4] !== ascName) continue;
        const dx = info[0] - wx;
        const dy = info[1] - wy;
        const d2 = dx * dx + dy * dy;
        if (d2 < bestD2) {
          bestD2 = d2;
          best = [nid, info];
        }
      }
      if (!best) {
        tip.classList.add("hidden");
        return;
      }
      const [nid, info] = best;
      const isAdded = (ab?.diff_nodes?.added || []).includes(nid);
      const isRemoved = (ab?.diff_nodes?.removed || []).includes(nid);
      const tag = isAdded ? " (+ AI Added)" : isRemoved ? " (- AI Removed)" : "";
      tip.innerHTML = `
        <div class="tree-tooltip-name">${escapeHtml(info[3] || `Node ${nid}`)}${escapeHtml(tag)}</div>
        ${(info[5] || []).map((s) => `<div class="tree-tooltip-stat">${escapeHtml(s)}</div>`).join("")}
      `;
      tip.style.left = `${Math.min(cw - 220, Math.max(8, mx + 12))}px`;
      tip.style.top = `${Math.min(ch - 90, Math.max(8, my + 12))}px`;
      tip.classList.remove("hidden");
    });

    canvas.addEventListener("mouseleave", () => tip.classList.add("hidden"));
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.18 : 0.85;
        state.treeCam.scale = Math.max(0.012, Math.min(0.28, state.treeCam.scale * factor));
        drawPassiveTree();
      },
      { passive: false }
    );
  }

  function renderPobGearAndGems(ab) {
    const gearEl = $("pobGearList");
    const gemsEl = $("pobGemsList");
    if (!ab || ab.error) {
      gearEl.innerHTML = `<div class="card"><span class="muted">Save your build in PoB Redux (Ctrl+S) to view equipped gear &amp; mods here.</span></div>`;
      gemsEl.innerHTML = `<div class="card"><span class="muted">Save your build in PoB Redux (Ctrl+S) to view linked skill gems here.</span></div>`;
      return;
    }

    const changedSet = new Set(ab.changed_slots || []);
    const equipped = ab.equipped || [];
    if (!equipped.length) {
      gearEl.innerHTML = `<div class="card"><span class="muted">No equipped items found in this XML.</span></div>`;
    } else {
      gearEl.innerHTML = "";
      for (const it of equipped) {
        const isChg = changedSet.has(it.slot);
        const rSlug = (it.rarity || "normal").toLowerCase();
        const card = document.createElement("div");
        card.className = "gear-card" + (isChg ? " changed open" : "");

        const head = document.createElement("div");
        head.className = "gear-card-head";
        head.innerHTML = `
          <div style="min-width:0;">
            <div class="gear-slot-tag">${escapeHtml(it.slot)}${it.ilvl ? ` · iLvl ${escapeHtml(it.ilvl)}` : ""}${
              isChg ? '<span class="changed-badge">CHANGED</span>' : ""
            }</div>
            <div class="gear-title r-${escapeHtml(rSlug)}">${escapeHtml(it.name)}</div>
          </div>
          ${it.sockets ? renderSocketChainHtml(it.sockets) : ""}
        `;
        head.addEventListener("click", () => card.classList.toggle("open"));

        const body = document.createElement("div");
        body.className = "gear-mods-body";
        const imps = (it.implicits || [])
          .map((m) => `<div class="gear-mod-imp">${escapeHtml(m.text)}</div>`)
          .join("");
        const exps = (it.explicits || [])
          .map((m) => {
            const cls = m.crafted
              ? "gear-mod-crafted"
              : m.fractured
              ? "gear-mod-fractured"
              : "gear-mod-exp";
            return `<div class="${cls}">${escapeHtml(m.text)}</div>`;
          })
          .join("");
        body.innerHTML =
          (imps ? imps + (exps ? '<div class="gear-mod-div"></div>' : "") : "") +
          (exps || '<span class="muted">No explicit mods</span>') +
          (it.corrupted ? '<div class="gear-mod-corrupt">Corrupted</div>' : "");

        card.append(head, body);
        gearEl.appendChild(card);
      }
    }

    const groups = ab.skill_groups || [];
    if (!groups.length) {
      gemsEl.innerHTML = `<div class="card"><span class="muted">No skill gem groups found in this XML.</span></div>`;
    } else {
      gemsEl.innerHTML = "";
      for (const grp of groups) {
        const card = document.createElement("div");
        card.className = "gem-group-card" + (grp.is_main ? " main-skill" : "");
        const mainTag = grp.is_main ? '<span class="bp-stage-tag" style="margin-left:6px;">MAIN</span>' : "";
        const label = grp.label ? ` — ${grp.label}` : "";
        const chainHtml = renderSocketChainHtml(grp.sockets, grp.gems || []);
        const rowsHtml = (grp.gems || [])
          .map(
            (g) => `
            <div class="gem-row ${g.is_support ? "support" : ""}" style="${g.enabled ? "" : "opacity:0.45;text-decoration:line-through;"}">
              <span class="gem-name-wrap">
                <i class="sock-dot ${escapeHtml(g.color || "W")}" style="width:8px;height:8px;"></i>
                <span>${escapeHtml(g.name)}</span>
              </span>
              <span class="gem-lvl">Lv ${escapeHtml(g.level)} / ${escapeHtml(g.quality)}%</span>
            </div>`
          )
          .join("");

        card.innerHTML = `
          <div class="gem-group-head">
            <span class="gem-slot-name">${escapeHtml(grp.slot)}${escapeHtml(label)}${mainTag}</span>
            ${chainHtml}
          </div>
          ${rowsHtml}
        `;
        gemsEl.appendChild(card);
      }
    }
  }

  async function loadPobOverview(force = false) {
    try {
      const qs = state.pobSelectedPath
        ? `?path=${encodeURIComponent(state.pobSelectedPath)}`
        : "";
      const data = await api(`/api/pob/status${qs}`);
      const hash = JSON.stringify({
        b: (data.builds || []).map((x) => `${x.path}:${x.mtime}`),
        c: (data.changelog || []).slice(0, 5).map((x) => x.id),
        a: data.active_build?.path || "",
        p: data.pending_proposal?.id || "",
      });
      if (!force && hash === state.pobHash) return;
      state.pobHash = hash;

      // Render staged AI PoB proposal banner (Suggest -> Preview -> Apply)
      const propCard = $("pobProposalCard");
      const prop = data.pending_proposal;
      if (propCard) {
        if (prop && prop.id) {
          $("pobProposalTitle").textContent = `✨ Pending AI PoB Edit: ${prop.summary_label || prop.build_name}`;
          $("pobProposalDiffs").innerHTML = (prop.diff_preview || [])
            .map(
              (d) =>
                `<div class="pob-chg-row"><span class="pob-chg-area">${escapeHtml(d.area)}:</span><span>${escapeHtml(d.detail)}</span></div>`
            )
            .join("") || `<div class="muted">Staged edits ready to apply.</div>`;
          propCard.dataset.proposalId = prop.id;
          propCard.classList.remove("hidden");
        } else {
          propCard.classList.add("hidden");
        }
      }

      const sel = $("pobBuildSelect");
      const builds = data.builds || [];
      sel.innerHTML = "";
      if (!builds.length) {
        sel.innerHTML = `<option value="">No saved .xml builds yet — import your character &amp; Save in PoB Redux</option>`;
      } else {
        for (const b of builds) {
          const opt = document.createElement("option");
          opt.value = b.path;
          opt.textContent = b.name;
          sel.appendChild(opt);
        }
        if (state.pobSelectedPath && builds.some((b) => b.path === state.pobSelectedPath)) {
          sel.value = state.pobSelectedPath;
        } else {
          state.pobSelectedPath = builds[0].path;
          sel.value = state.pobSelectedPath;
        }
      }

      const grid = $("pobStatsGrid");
      const ab = data.active_build;
      state.pobActiveBuild = ab || null;

      if (!ab || ab.error) {
        grid.innerHTML = `<div class="hint" style="grid-column:1/-1;">${
          ab?.error
            ? escapeHtml(ab.error)
            : "Import your character in PoB Redux and press Ctrl+S to save — your Passive Tree, Gear, Linked Gems &amp; AI diffs will appear here automatically."
        }</div>`;
      } else {
        const s = ab.stats || {};
        const dps = s.CombinedDPS || s.FullDPS || s.TotalDPS;
        const boxes = [
          ["DPS", dps ? fmtNum(dps) : "—"],
          ["Energy Shield", s.EnergyShield ? fmtNum(s.EnergyShield) : "—"],
          ["Effective HP", s.TotalEHP ? fmtNum(s.TotalEHP) : "—"],
          ["Phys Max Hit", s.PhysicalMaximumHitTaken ? fmtNum(s.PhysicalMaximumHitTaken) : "—"],
          ["Evasion", s.Evasion ? fmtNum(s.Evasion) : "—"],
          ["Spell Suppress", s.EffectiveSpellSuppressionChance ? `${Math.round(Number(s.EffectiveSpellSuppressionChance))}%` : "—"],
          ["Crit Chance", s.CritChance ? `${Number(s.CritChance).toFixed(1)}%` : "—"],
          ["Resists", `${s.FireResist ?? "?"}/${s.ColdResist ?? "?"}/${s.LightningResist ?? "?"}`],
          ["Passives", `${ab.passive_count ?? "—"} · Lv.${ab.meta?.level || "?"}`],
        ];
        grid.innerHTML = boxes
          .map(
            ([lbl, val]) =>
              `<div class="pob-stat-box"><div class="pob-stat-label">${escapeHtml(
                lbl
              )}</div><div class="pob-stat-val">${escapeHtml(val)}</div></div>`
          )
          .join("");
      }

      renderPobGearAndGems(ab);

      // Load local tree geometry & draw passive tree (with AI Added/Removed highlights!)
      const geo = await ensureTreeGeometry(ab?.tree_version || "");
      if (geo) {
        const addN = ab?.diff_nodes?.added?.length || 0;
        const rmN = ab?.diff_nodes?.removed?.length || 0;
        $("treeStatusHint").textContent = ab
          ? `Tree v${geo.version} · ${ab.passive_count || 0} allocated${
              addN || rmN ? ` · +${addN} added / -${rmN} removed by AI` : ""
            } · Drag to pan, scroll to zoom`
          : `Tree v${geo.version} ready · Save your build in PoB Redux to highlight your path`;
        fitTreeCamera(Boolean(ab?.allocated_nodes?.length));
      }

      // Render "What Exile AI Changed & Where" changelog
      const chgEl = $("pobChangelogList");
      const logs = data.changelog || [];
      if (!logs.length) {
        chgEl.innerHTML = `<span class="muted">No AI edits logged yet — ask me to test or edit your PoB Redux build and every exact change will show here!</span>`;
      } else {
        chgEl.innerHTML = logs
          .slice(0, 10)
          .map((entry) => {
            const when = new Date((entry.timestamp || 0) * 1000).toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            });
            const rows = (entry.changes || [])
              .map(
                (c) =>
                  `<div class="pob-chg-row"><span class="pob-chg-area">${escapeHtml(
                    c.area
                  )}:</span><span>${escapeHtml(c.detail)}</span></div>`
              )
              .join("");
            return `<div class="pob-chg-card">
              <div class="pob-chg-head"><span>${escapeHtml(entry.summary || entry.build_name)}</span><span class="muted">${escapeHtml(when)}</span></div>
              ${rows}
            </div>`;
          })
          .join("");
      }
    } catch (_) {}
  }

  /* ===================== CURRENT BUILD PATH ===================== */
  async function loadBuildPath(forceRender = false) {
    try {
      const { build_path } = await api("/api/build-path");
      const hash = JSON.stringify(build_path);
      if (!forceRender && hash === state.buildPathHash) return;
      state.buildPath = build_path;
      state.buildPathHash = hash;
      renderBuildPath();
    } catch (_) {}
  }

  async function saveBuildPathState(bp) {
    const { build_path } = await api("/api/build-path", {
      method: "POST",
      body: bp,
    });
    state.buildPath = build_path;
    state.buildPathHash = JSON.stringify(build_path);
    renderBuildPath();
  }

  function renderBuildPath() {
    const bp = state.buildPath;
    if (!bp) return;

    $("bpTitleDisplay").textContent = bp.name || "Current Build Path";

    $("bpNameInput").value = bp.name || "";
    $("bpAscInput").value = bp.ascendancy || "";
    $("bpStageInput").value = bp.stage || "";
    if ($("bpPobInput")) $("bpPobInput").value = bp.pob_build || "";

    const metaBits = [];
    if (bp.pob_build) metaBits.push(`<span class="bp-pill">PoB: ${escapeHtml(bp.pob_build)}</span>`);
    if (bp.ascendancy) metaBits.push(`<span class="bp-pill">${escapeHtml(bp.ascendancy)}</span>`);
    if (bp.stage) metaBits.push(`<span class="bp-pill">${escapeHtml(bp.stage)}</span>`);
    $("bpMetaSummary").innerHTML =
      metaBits.join("") || `<span class="muted">Click Edit Info or tell Antigravity your build to fill this in.</span>`;

    const steps = bp.steps || [];
    const doneCount = steps.filter((s) => s.done).length;
    const pct = steps.length ? Math.round((doneCount / steps.length) * 100) : 0;
    $("bpProgressText").textContent = `${doneCount} / ${steps.length} completed (${pct}%)`;
    $("bpProgressFill").style.width = `${pct}%`;

    const hideDone = $("bpHideDoneChk").checked;
    const list = $("bpStepsList");
    list.innerHTML = "";

    const visible = steps
      .map((s, idx) => ({ s, idx }))
      .filter(({ s }) => !hideDone || !s.done);

    if (!visible.length) {
      list.innerHTML = `<div class="card"><span class="muted">${
        steps.length ? "All visible steps completed!" : "No steps yet — add one below or ask Antigravity to generate your build path."
      }</span></div>`;
      return;
    }

    for (const { s, idx } of visible) {
      const card = document.createElement("div");
      card.className = "bp-step" + (s.done ? " done" : "");

      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.className = "bp-step-chk";
      chk.checked = Boolean(s.done);
      chk.addEventListener("change", async () => {
        bp.steps[idx].done = chk.checked;
        await saveBuildPathState(bp);
      });

      const body = document.createElement("div");
      body.className = "bp-step-body";

      const top = document.createElement("div");
      top.className = "bp-step-top";
      const stageTag = document.createElement("span");
      stageTag.className = "bp-stage-tag";
      stageTag.textContent = s.stage || "Step";

      const controls = document.createElement("div");
      controls.style.display = "flex";
      controls.style.gap = "3px";

      if (idx > 0) {
        const upBtn = document.createElement("button");
        upBtn.type = "button";
        upBtn.className = "mini-btn ghost";
        upBtn.textContent = "↑";
        upBtn.title = "Move up";
        upBtn.addEventListener("click", async () => {
          [bp.steps[idx - 1], bp.steps[idx]] = [bp.steps[idx], bp.steps[idx - 1]];
          await saveBuildPathState(bp);
        });
        controls.appendChild(upBtn);
      }
      if (idx < steps.length - 1) {
        const dnBtn = document.createElement("button");
        dnBtn.type = "button";
        dnBtn.className = "mini-btn ghost";
        dnBtn.textContent = "↓";
        dnBtn.title = "Move down";
        dnBtn.addEventListener("click", async () => {
          [bp.steps[idx + 1], bp.steps[idx]] = [bp.steps[idx], bp.steps[idx + 1]];
          await saveBuildPathState(bp);
        });
        controls.appendChild(dnBtn);
      }
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "mini-btn ghost";
      delBtn.textContent = "✕";
      delBtn.title = "Delete step";
      delBtn.addEventListener("click", async () => {
        bp.steps.splice(idx, 1);
        await saveBuildPathState(bp);
      });
      controls.appendChild(delBtn);

      top.append(stageTag, controls);
      body.appendChild(top);

      const titleEl = document.createElement("div");
      titleEl.className = "bp-step-title";
      titleEl.textContent = s.title;
      body.appendChild(titleEl);

      if (s.details) {
        const detEl = document.createElement("div");
        detEl.className = "bp-step-details";
        detEl.textContent = s.details;
        body.appendChild(detEl);
      }

      if (s.trade_query) {
        const acts = document.createElement("div");
        acts.className = "bp-step-actions";
        const tradeBtn = document.createElement("button");
        tradeBtn.type = "button";
        tradeBtn.className = "mini-btn gold";
        tradeBtn.textContent = `⚖ Search Trade: ${s.trade_query}`;
        tradeBtn.addEventListener("click", () => {
          switchTab("trade");
          // Switch to Manual Trade subtab and execute live search
          document.querySelectorAll(".subtab-btn").forEach((b) =>
            b.classList.toggle("active", b.dataset.subtab === "manual")
          );
          document.querySelectorAll(".subtab-content").forEach((c) =>
            c.classList.toggle("active", c.id === "subtab-manual")
          );
          $("mTerm").value = s.trade_query;
          $("manualTradeForm").dispatchEvent(new Event("submit", { cancelable: true }));
        });
        acts.appendChild(tradeBtn);
        body.appendChild(acts);
      }

      card.append(chk, body);
      list.appendChild(card);
    }
  }

  /* ===================== SESSIONS & CHAT ===================== */
  async function loadSessions(selectId = null) {
    const data = await api("/api/sessions");
    state.sessions = data.sessions || [];
    const sel = $("sessionSelect");
    sel.innerHTML = "";
    for (const s of state.sessions) {
      const opt = document.createElement("option");
      opt.value = String(s.id);
      opt.textContent = `${s.title} (${s.game.toUpperCase()})`;
      sel.appendChild(opt);
    }
    const targetId = selectId || state.currentSessionId || data.default_session_id;
    state.currentSessionId = Number(targetId);
    sel.value = String(state.currentSessionId);
    await loadMessages(state.currentSessionId);
  }

  async function loadMessages(sessionId) {
    const { messages } = await api(`/api/sessions/${sessionId}/messages`);
    const container = $("chatMessages");
    container.innerHTML = "";

    if (!messages.length) {
      container.innerHTML = `
        <div class="empty-state">
          <h3>Wraeclast Companion Ready</h3>
          <p>Ask about builds, crafting, bosses, or trade searches — or press <strong>Ctrl+V</strong> to paste a PoE item or GeForce Now tooltip screenshot.</p>
        </div>`;
      return;
    }

    for (const msg of messages) {
      appendMessageElement(msg);
    }
    container.scrollTop = container.scrollHeight;
  }

  function appendMessageElement(msg) {
    const container = $("chatMessages");
    const empty = container.querySelector(".empty-state");
    if (empty) empty.remove();

    const wrap = document.createElement("div");
    wrap.className = `msg ${msg.role}`;

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.innerHTML = renderMarkdown(msg.content);
    wrap.appendChild(bubble);

    if (msg.meta?.trade_results && Array.isArray(msg.meta.trade_results)) {
      for (const tr of msg.meta.trade_results) {
        wrap.appendChild(buildTradeCardElement(tr));
      }
    }

    if (msg.role === "assistant" && msg.meta?.model) {
      const meta = document.createElement("div");
      meta.className = "msg-meta";
      meta.textContent = msg.meta.model;
      wrap.appendChild(meta);
    }

    container.appendChild(wrap);
    container.scrollTop = container.scrollHeight;
    return wrap;
  }

  function setPendingImage(dataUrl, mime = "image/png") {
    state.pendingImageBase64 = dataUrl;
    state.pendingImageMime = mime;
    const box = $("pendingAttachment");
    box.innerHTML = "";
    const left = document.createElement("div");
    left.style.cssText = "display:flex;align-items:center;gap:8px;";
    const img = document.createElement("img");
    img.className = "pending-thumb";
    img.alt = "Tooltip preview";
    if (/^data:image\/(png|jpeg|jpg|webp|gif);base64,/i.test(String(dataUrl || ""))) {
      img.src = dataUrl;
    }
    const label = document.createElement("span");
    label.textContent = "Item screenshot attached (Vision ready)";
    left.appendChild(img);
    left.appendChild(label);
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "mini-btn ghost";
    rmBtn.id = "removeAttachBtn";
    rmBtn.textContent = "✕";
    rmBtn.addEventListener("click", clearPendingAttachment);
    box.appendChild(left);
    box.appendChild(rmBtn);
    box.classList.remove("hidden");
  }

  function clearPendingAttachment() {
    state.pendingImageBase64 = null;
    $("pendingAttachment").classList.add("hidden");
    $("pendingAttachment").innerHTML = "";
  }

  async function sendChatMessage(customText = null) {
    if (state.isSending) return;
    const input = $("chatInput");
    const text = (customText !== null ? customText : input.value).trim();
    const imgB64 = state.pendingImageBase64;
    const imgMime = state.pendingImageMime;

    if (!text && !imgB64) return;

    state.isSending = true;
    $("sendBtn").disabled = true;
    if (customText === null) input.value = "";
    clearPendingAttachment();

    // Direct send to THIS Antigravity chat when in Live Mirror mode!
    if (state.chatMode === "mirror") {
      try {
        const resp = await api("/api/antigravity-send", {
          method: "POST",
          body: {
            message: text,
            image_base64: imgB64,
            image_mime: imgMime,
            game: state.config?.game || "poe1",
            league: $("leagueSelect").value || "Standard",
          },
        });
        state.localSentPending.push({
          id: resp.entry?.id || String(Date.now()),
          text: text || "[Screenshot attached]",
          sentAtMs: Date.now(),
        });
        state.mirrorHash = "";
        await refreshMirror(true);
        if (!resp.listener_active) {
          showToast("Queued! Say 'listen to overlay' in Antigravity if it's in standby.", 3500);
        }
      } catch (err) {
        showToast(`Send failed: ${err.message}`, 3500);
      } finally {
        state.isSending = false;
        $("sendBtn").disabled = false;
      }
      return;
    }

    appendMessageElement({
      role: "user",
      content: text || "[Item screenshot attached]",
    });

    const streamId = `s_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const thinking = document.createElement("div");
    thinking.className = "msg assistant";
    thinking.innerHTML = `<div class="msg-bubble"><span class="thinking-dots">Consulting Wraeclast &amp; Trade API...</span></div>`;
    $("chatMessages").appendChild(thinking);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;

    state.activeStreamId = streamId;
    state.activeStreamEl = thinking;
    state.activeStreamText = "";

    try {
      const resp = await api("/api/chat", {
        method: "POST",
        body: {
          session_id: state.currentSessionId,
          stream_id: streamId,
          message: text,
          image_base64: imgB64,
          image_mime: imgMime,
          game: state.config?.game || "poe2",
          league: $("leagueSelect").value || "Standard",
        },
      });
      state.activeStreamId = null;
      state.activeStreamEl = null;
      thinking.remove();
      appendMessageElement(resp.assistant_message);
    } catch (err) {
      state.activeStreamId = null;
      state.activeStreamEl = null;
      thinking.remove();
      appendMessageElement({
        role: "assistant",
        content: `**Error:** ${err.message}`,
      });
    } finally {
      state.isSending = false;
      $("sendBtn").disabled = false;
    }
  }

  /* ===================== PRICE CHECK & TRADE TAB ===================== */
  async function parseItemText(rawText) {
    if (!rawText.trim()) {
      showToast("Paste a PoE item first (Ctrl+C in-game)");
      return;
    }
    try {
      const data = await api("/api/item/parse", {
        method: "POST",
        body: {
          raw_text: rawText,
          game: state.config?.game || "poe2",
          match_stats: true,
        },
      });
      state.parsedItem = data.item;
      renderParsedItem(data.item);
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderParsedItem(item) {
    const card = $("parsedItemCard");
    card.classList.remove("hidden");

    const hdr = $("parsedItemHeader");
    const raritySlug = (item.rarity || "normal").toLowerCase();
    hdr.className = `poe-item-header rarity-${raritySlug}`;
    const metaParts = [];
    if (item.item_class) metaParts.push(item.item_class);
    if (item.item_level) metaParts.push(`iLvl ${item.item_level}`);
    if (item.corrupted) metaParts.push("Corrupted");

    hdr.innerHTML = `
      <div class="poe-item-name">${escapeHtml(item.name || item.base_type || "Unknown Item")}</div>
      ${
        item.base_type && item.base_type !== item.name
          ? `<div class="poe-item-sub">${escapeHtml(item.base_type)}</div>`
          : ""
      }
      <div class="poe-item-sub">${escapeHtml(metaParts.join(" · "))}</div>
    `;

    const modsEl = $("parsedModsList");
    modsEl.innerHTML = "";
    const isUnique = raritySlug === "unique";

    (item.mods || []).forEach((mod, idx) => {
      const row = document.createElement("div");
      row.className = "mod-row" + (mod.stat_id ? "" : " unmatched");

      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.dataset.idx = String(idx);
      chk.disabled = !mod.stat_id;
      chk.checked = !isUnique && Boolean(mod.stat_id) && idx < 4;

      const label = document.createElement("span");
      label.className = `mod-text ${mod.type || ""}`;
      label.textContent = mod.text;
      label.title = mod.stat_id ? `Matched: ${mod.stat_label} (${mod.stat_id})` : "No exact trade stat match";

      const minInput = document.createElement("input");
      minInput.type = "number";
      minInput.step = "any";
      minInput.className = "mod-min-input";
      minInput.placeholder = "min";
      minInput.disabled = !mod.stat_id;
      if (mod.suggested_min != null) {
        minInput.value = String(mod.suggested_min);
      }

      row.append(chk, label, minInput);
      modsEl.appendChild(row);
    });

    if (!item.mods || !item.mods.length) {
      modsEl.innerHTML = `<div class="hint">No explicit mod filters needed — will search by item name/base type.</div>`;
    }
  }

  async function runPriceCheck() {
    if (!state.parsedItem) return;
    const area = $("tradeResultsArea");
    area.innerHTML = `<div class="card"><span class="thinking-dots">Querying official PoE Trade API...</span></div>`;

    const selectedStats = [];
    document.querySelectorAll("#parsedModsList .mod-row").forEach((row) => {
      const chk = row.querySelector('input[type="checkbox"]');
      const minIn = row.querySelector(".mod-min-input");
      if (chk && chk.checked) {
        const mod = state.parsedItem.mods[Number(chk.dataset.idx)];
        if (mod?.stat_id) {
          selectedStats.push({
            id: mod.stat_id,
            min: minIn.value !== "" ? Number(minIn.value) : null,
          });
        }
      }
    });

    try {
      const { result } = await api("/api/trade/price-check", {
        method: "POST",
        body: {
          item: state.parsedItem,
          game: state.config?.game || "poe2",
          league: $("leagueSelect").value || "Standard",
          selected_stats: selectedStats,
          use_base_type: $("useBaseTypeChk").checked,
          online_only: $("pcOnlineOnlyChk").checked,
        },
      });
      area.innerHTML = "";
      area.appendChild(buildTradeCardElement(result));
    } catch (err) {
      area.innerHTML = `<div class="card"><div class="toast error">${escapeHtml(err.message)}</div></div>`;
    }
  }

  function renderManualStatFilters() {
    const container = $("activeStatFilters");
    container.innerHTML = "";
    state.manualStatFilters.forEach((sf, idx) => {
      const row = document.createElement("div");
      row.className = "mod-row";
      row.innerHTML = `
        <button type="button" class="mini-btn ghost" data-rm="${idx}">✕</button>
        <span class="mod-text">${escapeHtml(sf.text)}</span>
        <input type="number" step="any" class="mod-min-input" placeholder="min" value="${
          sf.min ?? ""
        }" data-min="${idx}" />
      `;
      container.appendChild(row);
    });
    container.querySelectorAll("[data-rm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.manualStatFilters.splice(Number(btn.dataset.rm), 1);
        renderManualStatFilters();
      });
    });
    container.querySelectorAll("[data-min]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.min);
        state.manualStatFilters[idx].min = inp.value === "" ? null : Number(inp.value);
      });
    });
  }

  /* ===================== SSE HOTKEY CAPTURE STREAM ===================== */
  function connectEvents() {
    const es = new EventSource("/api/events");
    es.addEventListener("connected", () => {
      $("statusDot").classList.remove("offline");
    });
    es.onerror = () => {
      $("statusDot").classList.add("offline");
    };
    es.addEventListener("pob_proposal", () => {
      loadPobOverview(true);
    });
    es.addEventListener("chat_stream", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (!state.activeStreamId || payload.stream_id !== state.activeStreamId || !state.activeStreamEl) {
          return;
        }
        if (payload.delta) {
          state.activeStreamText += payload.delta;
          const bubble = state.activeStreamEl.querySelector(".msg-bubble");
          if (bubble) {
            bubble.innerHTML = renderMarkdown(state.activeStreamText);
            $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
          }
        }
      } catch (_) {}
    });
    es.addEventListener("capture", async (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.kind === "item_text" && payload.raw_text) {
          switchTab("trade");
          $("itemPasteInput").value = payload.raw_text;
          await parseItemText(payload.raw_text);
          await runPriceCheck();
          showToast("Captured item & ran live price check!");
        } else if (payload.kind === "image" && payload.image_base64) {
          switchTab("chat");
          const dataUrl = `data:${payload.image_mime || "image/png"};base64,${payload.image_base64}`;
          if (payload.fast_result && payload.fast_result.ok) {
            const fr = payload.fast_result;
            const tradeCards = fr.trade ? [fr.trade] : [];
            appendMessageElement({
              role: "assistant",
              content: `**${fr.summary_text || "Instant Price Check"}**`,
              meta: { model: `Fast OCR (${fr.engine} · ${fr.elapsed_ms}ms)`, trade_results: tradeCards },
            });
            setPendingImage(dataUrl, payload.image_mime || "image/jpeg");
            showToast(`⚡ Instant Price Check in ${fr.elapsed_ms} ms!`);
          } else if (payload.already_queued && state.chatMode === "mirror") {
            state.localSentPending.push({
              id: payload.queued_entry?.id || String(Date.now()),
              text: "📸 GFN Tooltip Captured — running automated price check...",
              sentAtMs: Date.now(),
            });
            state.mirrorHash = "";
            await refreshMirror(true);
            showToast("Captured tooltip — price checking now!");
          } else {
            setPendingImage(dataUrl, payload.image_mime || "image/jpeg");
            showToast("GFN tooltip screenshot captured — sending for price check!");
            if (state.chatMode === "mirror" || state.config?.has_gemini_api_key) {
              const activeLeague = $("leagueSelect")?.value || state.config?.league || "Standard";
              const charName = (state.buildPath?.pob_build || "").trim();
              const charPart = charName ? ` for ${charName}` : " for my active build";
              await sendChatMessage(`AUTO PRICE CHECK (GFN Tooltip Capture): Read this item tooltip screenshot, give me its live ${activeLeague} price, and tell me if it's worth keeping/selling/crafting or an upgrade${charPart}.`);
            }
          }
        }
      } catch (_) {}
    });
  }

  /* ===================== EVENT WIRING ===================== */
  function bindEvents() {
    // Primary tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchTab(btn.dataset.tab);
        if (btn.dataset.tab === "pob") {
          setTimeout(() => drawPassiveTree(), 40);
        }
      });
    });

    // PoB sub-tabs (Tree / Gear / Gems / AI Changes)
    document.querySelectorAll(".pob-subtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".pob-subtab").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        document.querySelectorAll(".pob-subview").forEach((v) =>
          v.classList.toggle("active", v.id === `pobview-${btn.dataset.pobtab}`)
        );
        if (btn.dataset.pobtab === "tree") {
          setTimeout(() => drawPassiveTree(), 30);
        }
      });
    });

    $("treeFitBtn").addEventListener("click", () => fitTreeCamera(true));
    $("treeFullBtn").addEventListener("click", () => fitTreeCamera(false));
    initTreeCanvasInteractions();

    // Chat mode switch (Antigravity Live Mirror vs Standalone Gemini)
    $("modeMirrorBtn").addEventListener("click", () => setChatMode("mirror"));
    $("modeGeminiBtn").addEventListener("click", () => setChatMode("gemini"));
    $("popAntigravityBtn").addEventListener("click", popAntigravityChat);

    // Local PoB Redux tab events
    $("pobBuildSelect").addEventListener("change", (e) => {
      state.pobSelectedPath = e.target.value;
      loadPobOverview(true);
    });
    $("pobApplyProposalBtn")?.addEventListener("click", async () => {
      const pid = $("pobProposalCard")?.dataset?.proposalId || null;
      try {
        await api("/api/pob/proposal/apply", { method: "POST", body: { proposal_id: pid } });
        showToast("Applied edits to PoB Redux (timestamped backup saved)!");
        await loadPobOverview(true);
      } catch (err) {
        showToast(err.message, 3500);
      }
    });
    $("pobDiscardProposalBtn")?.addEventListener("click", async () => {
      try {
        await api("/api/pob/proposal/discard", { method: "POST", body: {} });
        showToast("Discarded staged PoB proposal.");
        await loadPobOverview(true);
      } catch (err) {
        showToast(err.message, 3500);
      }
    });
    $("pobRefreshBtn").addEventListener("click", () => {
      loadPobOverview(true);
      showToast("Refreshed local PoB builds!");
    });
    $("pobOpenBtn").addEventListener("click", async () => {
      try {
        await api("/api/pob/open", { method: "POST", body: {} });
      } catch (err) {
        showToast(err.message);
      }
    });

    // Current Build Path events
    $("bpViewPobBtn").addEventListener("click", () => {
      switchTab("pob");
      setTimeout(() => drawPassiveTree(), 40);
    });
    $("bpOpenPobBtn").addEventListener("click", async () => {
      try {
        await api("/api/pob/open", { method: "POST", body: {} });
      } catch (err) {
        showToast(err.message);
      }
    });
    $("bpEditMetaBtn").addEventListener("click", () => {
      $("bpMetaForm").classList.toggle("hidden");
    });
    $("bpHideDoneChk").addEventListener("change", renderBuildPath);
    $("bpMetaForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const bp = state.buildPath || { steps: [] };
      bp.name = $("bpNameInput").value.trim() || "My Current Build";
      bp.ascendancy = $("bpAscInput").value.trim();
      bp.stage = $("bpStageInput").value.trim();
      bp.pob_build = $("bpPobInput").value.trim();
      await saveBuildPathState(bp);
      $("bpMetaForm").classList.add("hidden");
      showToast("Build info saved!");
    });
    $("bpAddStepForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = $("bpNewTitle").value.trim();
      if (!title) return;
      const bp = state.buildPath || { steps: [] };
      bp.steps = bp.steps || [];
      bp.steps.push({
        id: `step-${Date.now()}`,
        stage: $("bpNewStage").value.trim() || "Upgrade",
        title,
        details: $("bpNewDetails").value.trim(),
        trade_query: $("bpNewTrade").value.trim(),
        done: false,
      });
      await saveBuildPathState(bp);
      $("bpNewStage").value = "";
      $("bpNewTitle").value = "";
      $("bpNewDetails").value = "";
      $("bpNewTrade").value = "";
      showToast("Added step to Current Build Path!");
    });

    // Subtabs inside Trade
    document.querySelectorAll(".subtab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".subtab-btn").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        document.querySelectorAll(".subtab-content").forEach((c) =>
          c.classList.toggle("active", c.id === `subtab-${btn.dataset.subtab}`)
        );
      });
    });

    // Game switch (PoE 2 / PoE 1)
    document.querySelectorAll(".game-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const game = btn.dataset.game;
        document.querySelectorAll(".game-btn").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        await api("/api/config", { method: "POST", body: { game } });
        state.config.game = game;
        await loadLeagues(game);
        showToast(`Switched to ${game === "poe2" ? "Path of Exile 2" : "Path of Exile 1"}`);
      });
    });

    // League select
    $("leagueSelect").addEventListener("change", async (e) => {
      const league = e.target.value;
      await api("/api/config", { method: "POST", body: { league } });
      state.config.league = league;
    });

    // Compact Steam HUD toggle
    $("compactBtn").addEventListener("click", async () => {
      const compact = !$("app").classList.contains("compact");
      $("app").classList.toggle("compact", compact);
      $("compactBtn").classList.toggle("active", compact);
      await api("/api/config", { method: "POST", body: { compact_mode: compact } });
    });

    // Sessions
    $("sessionSelect").addEventListener("change", (e) => {
      state.currentSessionId = Number(e.target.value);
      loadMessages(state.currentSessionId);
    });
    $("newSessionBtn").addEventListener("click", async () => {
      const { session } = await api("/api/sessions", {
        method: "POST",
        body: { title: "New Chat", game: state.config?.game || "poe2" },
      });
      await loadSessions(session.id);
    });
    $("clearSessionBtn").addEventListener("click", async () => {
      if (!state.currentSessionId) return;
      await api(`/api/sessions/${state.currentSessionId}/clear`, { method: "POST", body: {} });
      await loadMessages(state.currentSessionId);
    });

    $("goSetupBtn").addEventListener("click", () => switchTab("setup"));

    // Chat form
    $("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendChatMessage();
    });
    $("chatInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
      }
    });

    // Quick chips
    document.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        $("chatInput").value = chip.dataset.prompt || "";
        $("chatInput").focus();
      });
    });

    // Image upload
    $("imageInput").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => setPendingImage(reader.result, file.type || "image/png");
      reader.readAsDataURL(file);
      e.target.value = "";
    });

    // Global paste handler for screenshots or PoE Ctrl+C items
    document.addEventListener("paste", (e) => {
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          const blob = it.getAsFile();
          if (blob) {
            const reader = new FileReader();
            reader.onload = () => {
              switchTab("chat");
              setPendingImage(reader.result, blob.type || "image/png");
              showToast("Screenshot pasted! Press Send to analyze.");
            };
            reader.readAsDataURL(blob);
            e.preventDefault();
            return;
          }
        }
      }
      const text = e.clipboardData?.getData("text/plain") || "";
      if (text.includes("Rarity:") && text.includes("--------")) {
        // If user pasted into the Trade box, auto-parse it!
        if (document.activeElement === $("itemPasteInput")) {
          setTimeout(() => parseItemText($("itemPasteInput").value), 30);
        }
      }
    });

    // Price check controls
    $("readClipboardBtn").addEventListener("click", async () => {
      try {
        const text = await navigator.clipboard.readText();
        $("itemPasteInput").value = text;
        await parseItemText(text);
      } catch (_) {
        showToast("Browser blocked clipboard read — click the box and press Ctrl+V.");
      }
    });
    $("parseItemBtn").addEventListener("click", () => parseItemText($("itemPasteInput").value));
    $("runPriceCheckBtn").addEventListener("click", runPriceCheck);
    $("askAiItemBtn").addEventListener("click", () => {
      const raw = $("itemPasteInput").value.trim();
      if (!raw) {
        showToast("Paste a PoE item first.");
        return;
      }
      switchTab("chat");
      sendChatMessage(`Evaluate and price-check this item for me:\n\n${raw}`);
    });

    // Manual trade search stat autocomplete
    let statTimer = null;
    $("statSearchInput").addEventListener("input", (e) => {
      const q = e.target.value.trim();
      clearTimeout(statTimer);
      if (q.length < 2) {
        $("statSuggestions").classList.add("hidden");
        return;
      }
      statTimer = setTimeout(async () => {
        try {
          const data = await api(
            `/api/stats/search?q=${encodeURIComponent(q)}&game=${encodeURIComponent(
              state.config?.game || "poe2"
            )}`
          );
          const box = $("statSuggestions");
          box.innerHTML = "";
          if (!data.matches?.length) {
            box.classList.add("hidden");
            return;
          }
          for (const m of data.matches) {
            const opt = document.createElement("div");
            opt.className = "stat-option";
            opt.innerHTML = `<span class="stat-type-badge">${escapeHtml(m.type)}</span>${escapeHtml(
              m.text
            )}`;
            opt.addEventListener("click", () => {
              state.manualStatFilters.push({ id: m.id, text: m.text, min: null });
              renderManualStatFilters();
              $("statSearchInput").value = "";
              box.classList.add("hidden");
            });
            box.appendChild(opt);
          }
          box.classList.remove("hidden");
        } catch (_) {}
      }, 240);
    });

    // Manual trade search submit
    $("manualTradeForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const area = $("tradeResultsArea");
      area.innerHTML = `<div class="card"><span class="thinking-dots">Searching live PoE trade...</span></div>`;
      try {
        const { result } = await api("/api/trade/search", {
          method: "POST",
          body: {
            game: state.config?.game || "poe2",
            league: $("leagueSelect").value || "Standard",
            term: $("mTerm").value.trim() || null,
            rarity: $("mRarity").value || null,
            max_price: $("mMaxPrice").value ? Number($("mMaxPrice").value) : null,
            price_currency: $("mCurrency").value || null,
            stat_filters: state.manualStatFilters.map((s) => ({ id: s.id, min: s.min })),
            online_only: $("mOnlineOnly").checked,
          },
        });
        area.innerHTML = "";
        area.appendChild(buildTradeCardElement(result));
      } catch (err) {
        area.innerHTML = `<div class="card"><div class="toast error">${escapeHtml(err.message)}</div></div>`;
      }
    });

    // Hotkey recorder + live apply
    let recordingTarget = null;
    let recordingBtn = null;

    function stopHotkeyRecording() {
      if (recordingBtn) {
        recordingBtn.textContent = "Record";
        recordingBtn.classList.remove("active");
      }
      recordingTarget = null;
      recordingBtn = null;
    }

    function formatKeyEventToAccel(e) {
      const k = e.key;
      if (["Control", "Shift", "Alt", "Meta", "OS"].includes(k)) return null;
      const parts = [];
      if (e.ctrlKey) parts.push("Ctrl");
      if (e.altKey) parts.push("Alt");
      if (e.shiftKey) parts.push("Shift");
      if (e.metaKey) parts.push("Super");
      let main = k;
      if (/^F\d{1,2}$/i.test(k)) main = k.toUpperCase();
      else if (k === " ") main = "Space";
      else if (k.length === 1) main = k.toUpperCase();
      else if (k.startsWith("Arrow")) main = k.replace("Arrow", "");
      else if (k === "Insert" || k === "Delete" || k === "Home" || k === "End" || k === "PageUp" || k === "PageDown" || k === "Tab" || k === "Backspace") main = k;
      parts.push(main);
      return parts.join("+");
    }

    document.querySelectorAll(".hotkey-rec-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.dataset.target;
        if (recordingBtn === btn) {
          stopHotkeyRecording();
          return;
        }
        stopHotkeyRecording();
        recordingTarget = $(targetId);
        recordingBtn = btn;
        btn.textContent = "Press key...";
        btn.classList.add("active");
      });
    });

    window.addEventListener(
      "keydown",
      (e) => {
        if (!recordingTarget) return;
        e.preventDefault();
        e.stopPropagation();
        if (e.key === "Escape") {
          stopHotkeyRecording();
          return;
        }
        const accel = formatKeyEventToAccel(e);
        if (!accel) return;
        recordingTarget.value = accel;
        stopHotkeyRecording();
      },
      true
    );

    $("hotkeyForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      stopHotkeyRecording();
      const toast = $("hotkeyToast");
      const pc = ($("hotkeyPricecheckInput")?.value || "F8").trim();
      const hud = ($("hotkeyHudInput")?.value || "F9").trim();
      const chat = ($("hotkeyChatInput")?.value || "F10").trim();
      try {
        const resp = await api("/api/config", {
          method: "POST",
          body: {
            hotkey_pricecheck: pc,
            hotkey_hud: hud,
            hotkey_chat: chat,
          },
        });
        state.config = resp.config;
        const st = resp.hotkeys_status || {};
        const failedVals = Object.values(st.failed || {});
        if (failedVals.length) {
          toast.textContent = `Saved, but couldn't bind: ${failedVals.join(", ")}`;
          toast.classList.remove("hidden");
          toast.classList.add("error");
        } else {
          toast.textContent = `Hotkeys live! Price Check: ${pc} · HUD: ${hud} · Chat: ${chat}`;
          toast.classList.remove("hidden", "error");
          setTimeout(() => toast.classList.add("hidden"), 3500);
        }
        showToast(`Price Check hotkey set to ${pc}!`);
      } catch (err) {
        toast.textContent = err.message;
        toast.classList.remove("hidden");
        toast.classList.add("error");
      }
    });

    // Settings form
    $("opacityRange").addEventListener("input", (e) => {
      applyOpacity(Number(e.target.value) / 100);
    });

    $("providerPresetSelect")?.addEventListener("change", (e) => {
      const key = e.target.value;
      syncProviderFormVisibility(key);
      const presets = state.config?.provider_presets || {};
      const p = presets[key];
      if (p) {
        if ($("openaiBaseUrlInput") && p.base_url !== undefined) {
          $("openaiBaseUrlInput").value = p.base_url;
        }
        if ($("customModelInput") && p.default_model) {
          $("customModelInput").value = p.default_model;
        }
      }
    });

    $("refreshModelsBtn").addEventListener("click", async () => {
      const btn = $("refreshModelsBtn");
      btn.textContent = "Loading...";
      try {
        const preset = $("providerPresetSelect")?.value || "gemini";
        const prov = preset === "gemini" ? "gemini" : "openai_compat";
        const baseUrl = ($("openaiBaseUrlInput")?.value || "").trim();
        const qs = new URLSearchParams({ provider: prov });
        if (prov === "openai_compat" && baseUrl) qs.set("base_url", baseUrl);
        const { models } = await api(`/api/models?${qs.toString()}`);
        const sel = $("modelSelect");
        const prev = sel.value;
        sel.innerHTML = "";
        for (const m of models) {
          const opt = document.createElement("option");
          opt.value = m.id;
          opt.textContent = `${m.id} (${m.display_name})`;
          sel.appendChild(opt);
        }
        if (models.some((m) => m.id === prev)) sel.value = prev;
        showToast(`Loaded ${models.length} models!`);
      } catch (err) {
        showToast(err.message, 3500);
      } finally {
        btn.textContent = "Load Models";
      }
    });

    $("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const preset = $("providerPresetSelect")?.value || "gemini";
      const aiProvider = preset === "gemini" ? "gemini" : "openai_compat";
      const customModel = ($("customModelInput")?.value || "").trim();
      const updates = {
        ai_provider: aiProvider,
        openai_base_url: ($("openaiBaseUrlInput")?.value || "").trim(),
        agent_engine: $("engineSelect")?.value || "gemini_rest",
        model: customModel || $("modelSelect").value,
        opacity: Number($("opacityRange").value) / 100,
      };
      const keyVal = $("apiKeyInput").value.trim();
      if (keyVal) updates.gemini_api_key = keyVal;
      const oaiKey = ($("openaiKeyInput")?.value || "").trim();
      if (oaiKey) updates.openai_api_key = oaiKey;
      const sessVal = $("poesessidInput").value.trim();
      if (sessVal) updates.poesessid = sessVal;

      const toast = $("settingsToast");
      try {
        await api("/api/config", { method: "POST", body: updates });
        $("apiKeyInput").value = "";
        if ($("openaiKeyInput")) $("openaiKeyInput").value = "";
        $("poesessidInput").value = "";
        await loadConfig();
        toast.textContent = "Settings saved!";
        toast.classList.remove("hidden", "error");
        setTimeout(() => toast.classList.add("hidden"), 2500);
      } catch (err) {
        toast.textContent = err.message;
        toast.classList.remove("hidden");
        toast.classList.add("error");
      }
    });

    // Notes
    $("saveNotesBtn").addEventListener("click", async () => {
      await api("/api/notes", { method: "POST", body: { notes: $("notesInput").value } });
      showToast("Notes saved to notes.md!");
    });

    /* ===================== DYNAMIC PROFIT & ROI RADAR (ON-DEMAND + LIVE AUTO-SYNC) ===================== */
    let radarMethod = "all";
    let radarHasScanned = false;
    let radarLastSyncedAt = null; // epoch ms of underlying price data
    let radarAutoSyncTimer = null;
    let radarSyncInFlight = false;

    function updateRadarSyncBadge() {
      const el = $("radarSyncStatus");
      if (!el) return;
      if (!radarLastSyncedAt) {
        el.textContent = "Click Sync Now for live prices";
        return;
      }
      const ageSec = Math.max(0, Math.floor((Date.now() - radarLastSyncedAt) / 1000));
      const d = new Date(radarLastSyncedAt);
      const hhmm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      let ago = "just now";
      if (ageSec >= 3600) ago = `${Math.floor(ageSec / 3600)}h ${Math.floor((ageSec % 3600) / 60)}m ago`;
      else if (ageSec >= 60) ago = `${Math.floor(ageSec / 60)}m ago`;
      else if (ageSec >= 10) ago = `${ageSec}s ago`;
      const mins = Number($("radarAutoSyncSelect")?.value || "0");
      const nextTxt = mins > 0 ? ` · Auto ${mins === 60 ? "1h" : `${mins}m`}` : " · Manual";
      el.textContent = `Synced ${hhmm} (${ago})${nextTxt}`;
    }

    function scheduleRadarAutoSync() {
      if (radarAutoSyncTimer) {
        clearInterval(radarAutoSyncTimer);
        radarAutoSyncTimer = null;
      }
      const mins = Number($("radarAutoSyncSelect")?.value || "0");
      try {
        localStorage.setItem("exile_ai_radar_autosync_min", String(mins));
      } catch (_) {}
      updateRadarSyncBadge();
      if (mins > 0) {
        radarAutoSyncTimer = setInterval(() => {
          if (document.hidden || radarMethod === "sales" || radarSyncInFlight) return;
          runRadarScan(true, true);
        }, mins * 60 * 1000);
      }
    }

    // Restore saved auto-sync preference (defaults to Every 15 min)
    try {
      const savedSync = localStorage.getItem("exile_ai_radar_autosync_min");
      if (savedSync !== null && $("radarAutoSyncSelect")) {
        $("radarAutoSyncSelect").value = savedSync;
      }
    } catch (_) {}
    scheduleRadarAutoSync();
    setInterval(updateRadarSyncBadge, 15000);

    function fmtChaosShort(c, divC) {
      const n = Number(c || 0);
      if (divC && n >= divC * 0.85) return `${(n / divC).toFixed(2)}d`;
      if (n >= 10) return `${Math.round(n)}c`;
      return `${n.toFixed(1)}c`;
    }

    function renderTurnoverBox(container, res) {
      const priceTxt =
        res.median_price != null
          ? `Min ${res.min_price} / Median ${res.median_price} ${res.price_currency}`
          : "No priced listings";
      container.innerHTML = `
        <div class="radar-turnover-box">
          <div><strong>${escapeHtml(res.speed_label)}</strong> · ${escapeHtml(res.total_listings || 0)} Instant Buyouts</div>
          <div class="muted">${escapeHtml(priceTxt)}${res.newest_age_min != null ? ` · newest ${Math.round(res.newest_age_min)}m ago` : ""}</div>
          ${res.trade_url ? `<div><a href="${escapeHtml(res.trade_url)}" target="_blank" rel="noopener" class="gold-link">Open Live Instant Buyouts ↗</a></div>` : ""}
        </div>
      `;
      container.classList.remove("hidden");
    }

    function buildGuideHtml(it) {
      const lp = it.list_pricing || {};
      const maxBuyHtml = it.max_buy_unit
        ? `<div class="radar-max-buy">🛑 <strong>Max Safe Buy Price:</strong> ${escapeHtml(it.max_buy_unit)} <span class="muted">(stay at or below this on Faustus!)</span></div>`
        : "";
      const priceHtml = lp.market
        ? `<div class="radar-list-price">
            <span>💰 <strong>Fast Sell:</strong> ${escapeHtml(lp.fast_sell)}</span>
            <span>· <strong>Market:</strong> ${escapeHtml(lp.market)}</span>
            <span>· <strong>High Roll / Bulk:</strong> ${escapeHtml(lp.premium)}</span>
            <span class="muted">(Target cost ≤ ${escapeHtml(lp.max_craft_cost)})</span>
          </div>`
        : "";
      return `
        <div class="radar-guide-box">
          <div class="radar-guide-head">🛠 Step-by-Step Guide (${escapeHtml(it.category || "Profit Play")})</div>
          ${maxBuyHtml}
          ${priceHtml}
          ${(it.steps || []).map((s) => `<div class="radar-guide-step">${escapeHtml(s)}</div>`).join("")}
          ${(it.tips || []).map((t) => `<div class="radar-guide-tip">💡 ${escapeHtml(t)}</div>`).join("")}
          ${it.est_note ? `<div class="muted" style="font-size:10.5px;">${escapeHtml(it.est_note)}</div>` : ""}
        </div>
      `;
    }

    function buildRadarOpportunityCard(it, league, divC, isSpotlight, rankNum) {
      const card = document.createElement("div");
      card.className = `radar-card ${it.velocity_tier || "moderate"}${isSpotlight ? " spotlight" : ""}`;

      const effLabel = it.effort === "low" ? "😌 Low" : it.effort === "high" ? "🔥 High" : "⚙ Med";
      const velBadge =
        it.velocity_tier === "blazing"
          ? `<span class="radar-pill hot">🔥 ${escapeHtml(it.velocity_label || "Blazing")}</span>`
          : it.velocity_tier === "fast"
          ? `<span class="radar-pill up">⚡ ${escapeHtml(it.velocity_label || "Fast")}</span>`
          : `<span class="radar-pill">${escapeHtml(it.velocity_label || "Moderate")}</span>`;

      const cTier = it.consistency_tier || "";
      const cBadgeCls =
        cTier === "guaranteed"
          ? "guaranteed"
          : cTier === "low_var"
          ? "low-var"
          : cTier === "medium_var"
          ? "med-var"
          : cTier === "high_var"
          ? "down"
          : "";
      const consistencyBadge = it.consistency_label
        ? `<span class="radar-pill ${cBadgeCls}">${escapeHtml(it.consistency_label)}</span>`
        : "";
      const maxBuyPill = it.max_buy_unit
        ? `<span class="radar-pill max-buy">🛑 Buy ${escapeHtml(it.max_buy_unit)}</span>`
        : "";

      const chg = Number(it.change_7d || 0);
      const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
      const chgSign = chg > 0 ? "+" : "";

      card.innerHTML = `
        <div class="radar-top">
          <div class="radar-name">${isSpotlight ? `🏆 #${rankNum} ` : `#${rankNum} `}${escapeHtml(it.name)}</div>
          <div class="radar-price">+${escapeHtml(fmtChaosShort(it.profit, divC))}</div>
        </div>
        <div class="radar-badges">
          ${consistencyBadge}
          ${maxBuyPill}
          <span class="radar-pill">${escapeHtml(it.category || "")}</span>
          <span class="radar-pill">${effLabel}</span>
          ${velBadge}
          ${chg !== 0 ? `<span class="radar-pill ${chgCls}">${chgSign}${chg}% 7d</span>` : ""}
        </div>
        <div class="radar-metrics-grid">
          <div class="radar-metric"><div class="radar-metric-lbl">Input</div><div class="radar-metric-val">${escapeHtml(fmtChaosShort(it.input_cost, divC))}</div></div>
          <div class="radar-metric"><div class="radar-metric-lbl">Sell</div><div class="radar-metric-val">${escapeHtml(fmtChaosShort(it.sell_price, divC))}</div></div>
          <div class="radar-metric"><div class="radar-metric-lbl">Profit</div><div class="radar-metric-val profit">+${escapeHtml(fmtChaosShort(it.profit, divC))}</div></div>
          <div class="radar-metric"><div class="radar-metric-lbl">ROI</div><div class="radar-metric-val roi">+${Math.round(Number(it.roi_pct || 0))}%</div></div>
        </div>
        <div class="radar-details">${escapeHtml(it.summary || "")}</div>
        <div class="radar-actions">
          <button type="button" class="mini-btn gold r-guide-btn">${isSpotlight ? "▾ Hide Guide" : "🛠 Craft Guide"}</button>
          <button type="button" class="mini-btn r-turn-btn">⚡ Turnover</button>
          <button type="button" class="mini-btn r-trade-btn">⚖ Trade</button>
          <button type="button" class="mini-btn ghost r-ai-btn">🤖 Ask AI</button>
        </div>
        <div class="r-turn-out hidden"></div>
        <div class="r-guide-out${isSpotlight ? "" : " hidden"}">${isSpotlight ? buildGuideHtml(it) : ""}</div>
      `;

      const searchTerm = it.search_term || it.name;
      const probeMeta = it.probe_meta || {};
      const turnOut = card.querySelector(".r-turn-out");
      const guideOut = card.querySelector(".r-guide-out");

      card.querySelector(".r-guide-btn").addEventListener("click", (ev) => {
        const btn = ev.currentTarget;
        const opening = guideOut.classList.contains("hidden");
        if (opening && !guideOut.innerHTML) {
          guideOut.innerHTML = buildGuideHtml(it);
        }
        guideOut.classList.toggle("hidden", !opening);
        btn.textContent = opening ? "▾ Hide Guide" : "🛠 Craft Guide";
      });

      card.querySelector(".r-turn-btn").addEventListener("click", async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = "Probing...";
        try {
          const res = await api("/api/radar/turnover", {
            method: "POST",
            body: {
              term: searchTerm,
              league,
              game: state.config?.game || "poe1",
              gem_level: probeMeta.gem_level || null,
              gem_quality: probeMeta.gem_quality || null,
            },
          });
          renderTurnoverBox(turnOut, res);
        } catch (err) {
          turnOut.innerHTML = `<div class="toast error">${escapeHtml(err.message)}</div>`;
          turnOut.classList.remove("hidden");
        } finally {
          btn.disabled = false;
          btn.textContent = "⚡ Turnover";
        }
      });

      card.querySelector(".r-trade-btn").addEventListener("click", async () => {
        try {
          const res = await api("/api/radar/turnover", {
            method: "POST",
            body: {
              term: searchTerm,
              league,
              game: state.config?.game || "poe1",
              gem_level: probeMeta.gem_level || null,
              gem_quality: probeMeta.gem_quality || null,
            },
          });
          if (res.trade_url) {
            window.open(res.trade_url, "_blank", "noopener");
          } else {
            showToast("No live Instant Buyout listings found.");
          }
        } catch (err) {
          showToast(err.message, 3500);
        }
      });

      card.querySelector(".r-ai-btn").addEventListener("click", () => {
        switchTab("chat");
        $("chatInput").value = `Walk me through executing "${it.name}" in ${league} (input ~${it.input_cost}c -> sell ~${it.sell_price}c, +${Math.round(it.roi_pct || 0)}% ROI). Any traps or faster alternatives right now?`;
        $("chatInput").focus();
      });

      return card;
    }

    async function runRadarScan(forceRefresh = false, silent = false) {
      if (radarSyncInFlight) return;
      radarSyncInFlight = true;
      const area = $("radarResultsArea");
      const league = $("leagueSelect")?.value || state.config?.league || "Standard";
      const effort = $("radarEffortSelect")?.value || "all";
      const sortBy = $("radarSortSelect")?.value || "score";
      const minC = $("radarMinC")?.value || "2";
      const maxC = $("radarMaxC")?.value || "5000";
      const quickBtn = $("radarQuickSyncBtn");
      const refBtn = $("radarRefreshBtn");
      if (quickBtn) {
        quickBtn.disabled = true;
        quickBtn.textContent = "⏳ Syncing...";
      }
      if (refBtn) refBtn.disabled = true;
      if (!silent || !radarHasScanned) {
        area.innerHTML = `<div class="card"><span class="thinking-dots">${forceRefresh ? "Syncing fresh live" : "Scanning live"} ${escapeHtml(league)} prices...</span></div>`;
      }
      try {
        const qs = new URLSearchParams({
          league,
          method: radarMethod,
          effort,
          sort: sortBy,
          min_c: minC,
          max_c: maxC,
          limit: "35",
          refresh: forceRefresh ? "1" : "0",
        });
        const data = await api(`/api/radar/scan?${qs.toString()}`);
        radarHasScanned = true;
        radarLastSyncedAt = data.data_synced_at ? data.data_synced_at * 1000 : Date.now();
        updateRadarSyncBadge();
        const divC = data.divine_chaos || 225;
        if ($("radarMetaBadge")) {
          $("radarMetaBadge").textContent = `${data.league} · 1 div = ${divC}c · ${data.total_matches} plays`;
        }
        const top3 = data.top3 || [];
        const rest = data.items || [];
        if (!top3.length && !rest.length) {
          area.innerHTML = `<div class="card"><span class="muted">No plays matched ${escapeHtml(minC)}–${escapeHtml(maxC)}c (${escapeHtml(radarMethod)} / ${escapeHtml(effort)}). Try widening your budget or switching Method/Effort to All.</span></div>`;
          return;
        }
        area.innerHTML = "";

        if (top3.length) {
          const hTop = document.createElement("div");
          hTop.className = "radar-section-label";
          hTop.textContent = "🏆 Top 3 Best Right Now";
          area.appendChild(hTop);
          top3.forEach((it, idx) => {
            area.appendChild(buildRadarOpportunityCard(it, league, divC, true, idx + 1));
          });
        }

        if (rest.length) {
          const hRest = document.createElement("div");
          hRest.className = "radar-section-label";
          hRest.style.marginTop = "6px";
          hRest.textContent = `📊 All Ranked Plays (${rest.length} more)`;
          area.appendChild(hRest);
          rest.forEach((it, idx) => {
            area.appendChild(buildRadarOpportunityCard(it, league, divC, false, top3.length + idx + 1));
          });
        }
        if (forceRefresh && !silent) {
          showToast(`Synced live ${data.league} prices (${data.total_matches} plays)`);
        }
      } catch (err) {
        if (!silent) {
          area.innerHTML = `<div class="card"><div class="toast error">${escapeHtml(err.message)}</div></div>`;
        }
      } finally {
        radarSyncInFlight = false;
        if (quickBtn) {
          quickBtn.disabled = false;
          quickBtn.textContent = "🔄 Sync Now";
        }
        if (refBtn) refBtn.disabled = false;
      }
    }

    async function runMyListingsCheck() {
      const acct = ($("radarAccountInput")?.value || "").trim();
      const league = $("leagueSelect")?.value || state.config?.league || "Standard";
      const area = $("radarResultsArea");
      if (!acct) {
        showToast("Enter your PoE account name first (e.g. AccountName#1234)");
        return;
      }
      area.innerHTML = `<div class="card"><span class="thinking-dots">Checking public listings for ${escapeHtml(acct)}...</span></div>`;
      try {
        const res = await api("/api/radar/my-listings", {
          method: "POST",
          body: { account: acct, league, game: state.config?.game || "poe1" },
        });
        area.innerHTML = "";
        if (res.likely_sold?.length) {
          const soldCard = document.createElement("div");
          soldCard.className = "radar-card fast";
          soldCard.innerHTML = `
            <div class="radar-name">🎉 Likely Sold Since Last Check (${res.likely_sold.length})</div>
            ${res.likely_sold
              .map((s) => `<div class="radar-details">• ${escapeHtml(s.name)} — ${escapeHtml(s.price_amount ?? "?")} ${escapeHtml(s.price_currency || "")}</div>`)
              .join("")}
          `;
          area.appendChild(soldCard);
        }
        const headCard = document.createElement("div");
        headCard.className = "card";
        headCard.innerHTML = `
          <div class="card-head">
            <span>Active Public Listings (${escapeHtml(res.total_active)})</span>
            ${res.trade_url ? `<a href="${escapeHtml(res.trade_url)}" target="_blank" rel="noopener" class="gold-link">View on Trade ↗</a>` : ""}
          </div>
          ${
            (res.items || []).length
              ? res.items
                  .map((it) => {
                    const ageTxt = it.age_min != null ? (it.age_min < 60 ? `${Math.round(it.age_min)}m` : `${(it.age_min / 60).toFixed(1)}h`) : "";
                    return `<div class="radar-details" style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid rgba(255,255,255,0.05);"><span>${escapeHtml(it.name)}</span><span><strong>${escapeHtml(it.price_amount ?? "?")} ${escapeHtml(it.price_currency || "")}</strong> ${ageTxt ? `· ${ageTxt}` : ""}</span></div>`;
                  })
                  .join("")
              : '<span class="muted">No active public listings found for this account in ' + escapeHtml(league) + ".</span>"
          }
        `;
        area.appendChild(headCard);
      } catch (err) {
        area.innerHTML = `<div class="card"><div class="toast error">${escapeHtml(err.message)}</div></div>`;
      }
    }

    document.querySelectorAll(".radar-method-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        radarMethod = btn.dataset.method;
        document.querySelectorAll(".radar-method-btn").forEach((b) => b.classList.toggle("active", b === btn));
        const isSales = radarMethod === "sales";
        $("radarMarketControls")?.classList.toggle("hidden", isSales);
        $("radarSalesControls")?.classList.toggle("hidden", !isSales);
        if (!isSales && radarHasScanned) {
          runRadarScan(false);
        }
      });
    });

    document.querySelectorAll(".radar-preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".radar-preset-btn").forEach((b) => b.classList.toggle("active", b === btn));
        if ($("radarMinC")) $("radarMinC").value = btn.dataset.min || "2";
        if ($("radarMaxC")) $("radarMaxC").value = btn.dataset.max || "5000";
      });
    });

    $("radarAutoSyncSelect")?.addEventListener("change", () => {
      scheduleRadarAutoSync();
      const mins = Number($("radarAutoSyncSelect")?.value || "0");
      showToast(mins > 0 ? `Radar auto-sync set to every ${mins === 60 ? "1 hour" : `${mins} min`}` : "Radar auto-sync turned off (Manual Sync)");
    });

    $("radarQuickSyncBtn")?.addEventListener("click", () => {
      if (radarMethod === "sales") {
        runMyListingsCheck();
      } else {
        runRadarScan(true);
      }
    });
    $("radarScanBtn")?.addEventListener("click", () => runRadarScan(false));
    $("radarRefreshBtn")?.addEventListener("click", () => runRadarScan(true));
    $("radarCheckSalesBtn")?.addEventListener("click", runMyListingsCheck);

    $("radarProbeForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const term = ($("radarProbeInput")?.value || "").trim();
      const out = $("radarProbeResult");
      if (!term) return;
      out.innerHTML = `<span class="thinking-dots">Probing live Instant Buyout turnover for ${escapeHtml(term)}...</span>`;
      out.classList.remove("hidden");
      try {
        const res = await api("/api/radar/turnover", {
          method: "POST",
          body: {
            term,
            league: $("leagueSelect")?.value || state.config?.league || "Standard",
            game: state.config?.game || "poe1",
          },
        });
        renderTurnoverBox(out, res);
      } catch (err) {
        out.innerHTML = `<div class="toast error">${escapeHtml(err.message)}</div>`;
      }
    });
  }

  async function init() {
    bindEvents();
    try {
      await loadConfig();
      await loadSessions();
      await loadBuildPath(true);
      await loadPobOverview(true);
      setInterval(() => {
        if (document.hidden || state.activeTab !== "path") return;
        loadBuildPath(false);
      }, 4000);
      setInterval(() => {
        if (document.hidden || state.activeTab !== "pob") return;
        loadPobOverview(false);
      }, 4000);
      document.addEventListener("visibilitychange", () => {
        if (document.hidden) return;
        if (state.activeTab === "pob") loadPobOverview(false);
        else if (state.activeTab === "path") loadBuildPath(false);
        else if (state.activeTab === "chat" && state.chatMode === "mirror") refreshMirror(false);
      });
      setChatMode(state.config?.is_dev_edition && !state.config?.has_ai_ready ? "mirror" : "gemini");
      const { notes } = await api("/api/notes");
      $("notesInput").value = notes || "";
      connectEvents();
    } catch (err) {
      $("statusDot").classList.add("offline");
      showToast(`Startup error: ${err.message}`, 4000);
    }
  }

  init();
})();
