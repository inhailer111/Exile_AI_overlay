# Exile AI Overlay (Path of Exile 1 & 2)

A lightweight, ToS-safe in-game AI companion, **Path of Building (PoB Redux)** viewer, **live PoE Trade** browser, and **1-keypress GeForce Now automated price-checker** built for Linux (Zorin OS / Ubuntu / X11).

> **GGG ToS Safe:** Read-only companion overlay only — never sends automated clicks, keystrokes, or macros into Path of Exile.

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/pob-tree.png" alt="Local PoB Redux Interactive 2D Passive Tree with AI Added/Removed Diffs" width="380" /><br />
      <strong>PoB Tab — Interactive 2D Passive Tree &amp; AI Diffs</strong><br />
      <sub>Gold (Allocated) · Green (AI Added) · Red (AI Removed)</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/build-path.png" alt="Current Build Path Checklist" width="380" /><br />
      <strong>Path Tab — Stage-by-Stage Build Progression</strong><br />
      <sub>Progress tracking, PoB Redux shortcuts &amp; 1-click Trade searches</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/pob-gear.png" alt="Equipped Gear Tooltips with Fractured and Crafted Mods" width="380" /><br />
      <strong>PoB Tab — Expandable Gear &amp; Mod Tooltips</strong><br />
      <sub>Implicit, fractured, explicit &amp; crafted mods with linked sockets</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/pob-gems.png" alt="Skill Gems and Colored Linked Socket Chains" width="380" /><br />
      <strong>PoB Tab — Skill Gems &amp; Socket Links</strong><br />
      <sub>R/G/B/W linked socket chains, gem levels &amp; quality</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/setup-hotkeys.png" alt="Live Global Hotkey Recorder and Setup Tab" width="380" /><br />
  <strong>Setup Tab — Live Global Hotkeys (Instant Apply) &amp; AI Settings</strong>
</p>

---

## Features

### Floating Chromium HUD (`electron-hud/`)
- Always-on-top, frameless floating overlay tuned for low-power Intel iGPUs/CPUs running alongside **GeForce Now** or native PoE.
- Two streamlined tabs: **`◈ Exile AI`** (Chat, PoB, Path, Trade, Setup) and **`⚖ PoE Trade`** (live official trade site with direct whisper / instant buyout).
- Quick titlebar controls: **`📊 PoB`** (launch/toggle local PoB Redux), **`💬 Chat`**, **`↻`** (cache-bust reload), **`📌`** (pin on top), **`—`** (collapse to bar), and **`✕`** (clean quit).

### 1-Keypress GeForce Now Automated Price Check (Zero Copy-Paste!)
- GeForce Now blocks copy-paste out of the stream — hover any item in-game and press **`F8`** (customizable in **`Setup → Global Hotkeys`**).
- Instantly captures the screen via `maim` (before any window switch, so tooltips never vanish or clip), sends it to the AI for Vision reading, cross-checks live **`poe.ninja`** economy data + official **Instant Buyout (`securable`)** PoE Trade listings, and pops the HUD with a keep/sell/craft/upgrade verdict.

### Local Path of Building (`PoB` Tab)
- Connects directly to your local **PoB Redux** `.xml` builds (`~/Documents/Path of Building/Builds/`).
- **Interactive 2D Passive Tree Canvas** (0% WebGL overhead): pan, zoom, hover any node for stats, and inspect live **Gold (Allocated)**, **Green (AI Added)**, and **Red (AI Removed)** passive diffs right inside the overlay without alt-tabbing.
- **Equipped Gear:** Expandable rarity-colored item cards with implicit, explicit, fractured, and crafted mods plus `CHANGED` badges.
- **Gems & Links:** Full skill setups rendered with authentic `R`/`G`/`B`/`W` linked socket chains.
- **AI Changes & Backups:** Every AI edit automatically saves a timestamped XML backup in `data/pob-backups/` and logs exact changes.

### Current Build Path (`Path` Tab)
- Stage-by-stage upgrade tracker persisted in `build_path.json` with a live completion progress bar, hide-completed filter, direct PoB Redux buttons, and one-click Trade search per milestone.

### Live PoE 1 & 2 Trade + `poe.ninja` Economy (`Trade` Tab)
- Pure Python 3 standard-library local server (`127.0.0.1:8765`, zero third-party Python packages required).
- Official PoE 1 & PoE 2 Trade API search with fuzzy stat-ID matching, **Instant Buyout (`securable`)** defaults, and Awakened-style `Ctrl+C` clipboard item parsing (for native PoE).
- Fast 30-minute cached **`poe.ninja`** economy client covering Currency, Fragments, Scarabs, Uniques, Skill Gems, Cluster Jewels, and Divination Cards.

### Dynamic Profit & ROI Trade Radar (`Radar` Tab — Zero Static Recipes!)
- Discovers live profit plays starting at **2c** with an instant **`🔄 Sync Now`** button and configurable **auto-sync (`Off` / `5m` / `15m` / `30m` / `1h`) while the HUD is open** (stops automatically when you close the overlay):
  - **🏆 Top-3 "Best Right Now" Spotlight & Filterable Playbook:** Filter by method (`All`, `Arbitrage`, `Craft`, `Gems`, `Farm/Fast`), effort (`Low` / `Med` / `High`), and working budget (`2–50c`, `50–250c`, `1–5 Div`, `All`), ranked by `Profit × ROI × Speed × Consistency`.
  - **🔄 Spread-Adjusted Arbitrage (`🟢 Zero-RNG` & `🟡 Exact-Math`):** Exact Markov-chain KEEP-set math for Harvest Deafening & Corrupted Essences, Zero-RNG Splinter/Shard assemblies & Divination Card full-set turn-ins, Boss Fragment swaps, and two-sided liquid `3→1` flips — every card bakes in an 8% Faustus buy/sell spread buffer and displays a **`🛑 Buy ≤ Xc`** max safe ceiling (rarity-weighted Fossil/Delirium Orb traps are intentionally excluded).
  - **🛠 Dynamic Craft & Flip Guide:** Live material costs + **Fast Sell / Market / High-Roll** suggested listing prices on every play.
  - **⚡ Live Turnover Probe:** Checks the cheapest 10 Instant Buyout listings for any item and measures median listing age (`🔥 Blazing <20m`, `⚡ Fast <2h`, `🟡 Moderate`, `🧊 Slow`) + outlier-safe median price.
  - **💰 My Sales:** On-demand public listing checker & sold-item detector for your PoE account.

### Dual AI Chat Modes (`Chat` Tab)
- **Standalone Gemini Agent:** Paste a free API key from [Google AI Studio](https://aistudio.google.com/apikey) in **`Setup`** for built-in AI chat with Vision, live PoE Trade tool-calling, and `notes.md` / `build_path.json` context.
- **Antigravity Live Mirror:** Connects directly to an active Antigravity session via an auto-stopping inbox listener (automatically pauses when the HUD closes or after 45 min idle — never runs 24/7).

---

## Requirements (Linux / Zorin OS / Ubuntu)

- **Python 3.10+** (standard library only — no `pip install` required for the server)
- **Node.js 20+ & npm** (for the Electron/Chromium HUD)
- **X11 capture & window helpers** (recommended for GeForce Now hotkeys & screenshots):
  ```bash
  sudo apt update && sudo apt install -y maim xdotool wmctrl xclip curl
  ```

---

## Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/inhailer111/Exile_AI_overlay.git
cd Exile_AI_overlay
```

### 2. Install the Chromium HUD dependencies & verify setup
```bash
cd electron-hud
npm install
cd ..
python3 server.py --doctor
```

### 3. Launch the Overlay
```bash
./launch-gfn-overlay.sh
```
This automatically starts the local Python server on `http://127.0.0.1:8765` and opens the floating always-on-top Chromium HUD.

### 4. Register Desktop Hotkeys (Zorin OS / GNOME — Optional)
To bind system-level shortcuts (`Super+X`, `Ctrl+Alt+X`, `Ctrl+Alt+D`) and restart the overlay cleanly:
```bash
./scripts/setup-zorin-shortcuts.sh
```

### 5. Set Up Local Path of Building (`PoB Redux` — Optional)
To install hardware-tuned **PoB Redux** and download the passive tree geometry used by the overlay's **`PoB`** tab:
```bash
./scripts/setup-local-pob.sh
```
Save your build in PoB Redux (`Ctrl+S` into `~/Documents/Path of Building/Builds/`) and it will appear automatically in the overlay's **`PoB`** tab.

---

## Alternative: Steam In-Game Overlay (`Shift+Tab`)

If you play natively on Steam (not GeForce Now):
1. Start only the local backend:
   ```bash
   ./start-server.sh
   ```
2. Press **`Shift+Tab`** in-game → open Steam's Web Browser → navigate to `http://127.0.0.1:8765`.
3. Click **Pin** in Steam's browser and toggle the compact HUD button in the top-right of Exile AI.

---

## Global Hotkeys

All HUD hotkeys can be changed **live without restarting** in **`Setup → Global Hotkeys`** (click **`Record`** and press any key or combo):

| Default Hotkey | Action |
|---|---|
| **`F8`** *(or `Ctrl+Alt+D`)* | Instant GeForce Now screen capture & automated live price check |
| **`F9`** *(or `Super+X`)* | Show / hide the floating Exile AI HUD |
| **`F10`** *(or `Ctrl+Alt+X`)* | Pop / hide Antigravity chat window |

---

## Setting Up Standalone AI (Optional)

1. Get a free API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Open the **`Setup`** tab inside the overlay, paste your key under **Gemini API Key**, click **`Save Settings`**, and click **`Load Models`**.
3. Switch the **`Chat`** tab toggle to **Standalone AI** and add your build notes in **`Build & Play Notes`** (`notes.md`).

---

## Project Structure

```text
Exile_AI_overlay/
├── server.py                  # Pure-stdlib local HTTP/SSE API server (127.0.0.1:8765)
├── launch-gfn-overlay.sh      # Starts server + floating Electron/Chromium HUD
├── start-server.sh            # Starts local server only (for Steam Shift+Tab browser)
├── electron-hud/              # Floating Chromium multi-tab HUD (Exile AI + PoE Trade)
├── web/                       # Overlay web UI (Chat, PoB Tree/Gear/Gems, Path, Trade, Setup)
├── exile_ai/                  # Trade API, poe.ninja client, PoB XML/tree parsers, Gemini agent, doctor
├── scripts/                   # Capture, hotkeys, PoB Redux launcher, CLI helpers, inbox listener
├── tests/                     # Offline unit tests (`python3 -m unittest discover -s tests`)
└── docs/screenshots/          # Overlay preview screenshots
```

### Running Tests
```bash
python3 -m unittest discover -s tests -v
```

*(Note: `config.json`, `notes.md`, `build_path.json`, and `data/` are auto-generated locally on first run and excluded from Git.)*
