#!/usr/bin/env python3
"""Native Linux GTK3 + WebKit2GTK Multi-Tab HUD for GeForce Now & Borderless Games.

Includes live persistent tabs for:
  1. Exile AI (Live Antigravity Chat Mirror + Price Check + Notes)
  2. Solved Exile (https://app.solvedexile.com)
  3. PoE Trade (https://www.pathofexile.com/trade & /trade2 — Direct Whisper ready)
Plus a 1-click button to pop up this Antigravity chat in frameless HUD mode.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
PID_FILE = DATA_DIR / "overlay.pid"
WEBKIT_PROFILE_DIR = DATA_DIR / "webkit-profile"

# Prevent WebKit2GTK 4.1 blank/invisible window bug on Linux/NVIDIA/X11
os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
os.environ.setdefault("WEBKIT_DISABLE_COMPOSITING_MODE", "1")

try:
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("WebKit2", "4.1")
    except ValueError:
        gi.require_version("WebKit2", "4.0")
    from gi.repository import Gdk, GLib, Gtk, WebKit2
except Exception as exc:
    sys.stderr.write(
        "GTK3 / WebKit2GTK bindings not available.\n"
        f"Details: {exc}\n"
        "Install on Zorin OS / Ubuntu with:\n"
        "  sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1\n"
    )
    sys.exit(2)


class ExileOverlayWindow(Gtk.Window):
    def __init__(self, url: str = "http://127.0.0.1:8765", width: int = 560, height: int = 780):
        super().__init__(title="Exile AI Overlay")
        self.url = url
        self.expanded_size = (width, height)
        self.collapsed = False
        self.pinned = True
        self.trade_is_poe2 = False
        self._last_toggle_ts = 0.0

        self.set_default_size(width, height)
        self.set_decorated(False)
        self.set_keep_above(True)
        self.stick()
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_opacity(0.95)

        # Persistent WebKit2 context so Solved Exile builds & PoE Trade login stay saved
        WEBKIT_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        data_mgr = WebKit2.WebsiteDataManager(
            base_data_directory=str(WEBKIT_PROFILE_DIR / "data"),
            base_cache_directory=str(WEBKIT_PROFILE_DIR / "cache"),
        )
        self.web_ctx = WebKit2.WebContext.new_with_website_data_manager(data_mgr)
        cookie_mgr = self.web_ctx.get_cookie_manager()
        cookie_mgr.set_persistent_storage(
            str(WEBKIT_PROFILE_DIR / "cookies.sqlite"),
            WebKit2.CookiePersistentStorage.SQLITE,
        )

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root_box)

        # Custom dark-gold draggable title strip
        bar_ev = Gtk.EventBox()
        bar_ev.connect("button-press-event", self._on_bar_drag)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        bar.set_margin_start(8)
        bar.set_margin_end(6)
        bar.set_margin_top(4)
        bar.set_margin_bottom(4)
        bar_ev.add(bar)

        title_lbl = Gtk.Label()
        title_lbl.set_markup(
            '<span foreground="#d4af6a" weight="bold" size="small">◈ EXILE AI HUD</span>'
        )
        title_lbl.set_xalign(0)
        bar.pack_start(title_lbl, True, True, 0)

        # Pop actual Antigravity chat window button
        pop_btn = Gtk.Button(label="💬 Chat")
        pop_btn.set_tooltip_text("Pop / Hide your Antigravity Chat over GeForce Now")
        pop_btn.set_relief(Gtk.ReliefStyle.NONE)
        pop_btn.connect("clicked", self._pop_antigravity)
        bar.pack_start(pop_btn, False, False, 0)

        # Reload active tab
        reload_btn = Gtk.Button(label="↻")
        reload_btn.set_tooltip_text("Reload current tab")
        reload_btn.set_relief(Gtk.ReliefStyle.NONE)
        reload_btn.connect("clicked", self._reload_current_tab)
        bar.pack_start(reload_btn, False, False, 0)

        self.pin_btn = Gtk.Button(label="📌")
        self.pin_btn.set_tooltip_text("Toggle Always on Top")
        self.pin_btn.set_relief(Gtk.ReliefStyle.NONE)
        self.pin_btn.connect("clicked", self._toggle_pin)
        bar.pack_start(self.pin_btn, False, False, 0)

        self.collapse_btn = Gtk.Button(label="—")
        self.collapse_btn.set_tooltip_text("Collapse / Expand HUD")
        self.collapse_btn.set_relief(Gtk.ReliefStyle.NONE)
        self.collapse_btn.connect("clicked", self._toggle_collapse)
        bar.pack_start(self.collapse_btn, False, False, 0)

        hide_btn = Gtk.Button(label="✕")
        hide_btn.set_tooltip_text("Hide Overlay (use toggle hotkey to bring back)")
        hide_btn.set_relief(Gtk.ReliefStyle.NONE)
        hide_btn.connect("clicked", lambda *_: self.hide())
        bar.pack_start(hide_btn, False, False, 0)

        root_box.pack_start(bar_ev, False, False, 0)

        # Top-level HUD Notebook Tabs: Exile AI | Solved Exile | PoE Trade
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        root_box.pack_start(self.notebook, True, True, 0)

        # Tab 1: Exile AI local companion
        self.ucm = WebKit2.UserContentManager()
        self.ucm.register_script_message_handler("overlayOpacity")
        self.ucm.connect("script-message-received::overlayOpacity", self._on_js_opacity)

        self.exile_view = self._make_webview(ucm=self.ucm, open_external_in_trade_tab=True)
        self.exile_view.load_uri(self.url)
        self.notebook.append_page(self.exile_view, Gtk.Label(label="◈ Exile AI"))

        # Tab 2: Solved Exile (loaded lazily on first click to keep startup instant)
        self.solved_loaded = False
        self.solved_view = self._make_webview()
        self.notebook.append_page(self.solved_view, Gtk.Label(label="🌳 Solved Exile"))

        # Tab 3: Live PoE Trade (with PoE 1 / PoE 2 quick bar)
        self.trade_loaded = False
        trade_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        trade_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        trade_bar.set_margin_start(6)
        trade_bar.set_margin_end(6)
        trade_bar.set_margin_top(3)
        trade_bar.set_margin_bottom(3)

        poe1_btn = Gtk.Button(label="PoE 1 Trade")
        poe1_btn.set_relief(Gtk.ReliefStyle.NONE)
        poe1_btn.connect("clicked", lambda *_: self._open_trade_url("https://www.pathofexile.com/trade"))

        poe2_btn = Gtk.Button(label="PoE 2 Trade")
        poe2_btn.set_relief(Gtk.ReliefStyle.NONE)
        poe2_btn.connect("clicked", lambda *_: self._open_trade_url("https://www.pathofexile.com/trade2"))

        back_btn = Gtk.Button(label="←")
        back_btn.set_relief(Gtk.ReliefStyle.NONE)
        back_btn.connect("clicked", lambda *_: self.trade_view.go_back())

        trade_bar.pack_start(back_btn, False, False, 0)
        trade_bar.pack_start(poe1_btn, False, False, 0)
        trade_bar.pack_start(poe2_btn, False, False, 0)
        trade_box.pack_start(trade_bar, False, False, 0)

        self.trade_view = self._make_webview()
        trade_box.pack_start(self.trade_view, True, True, 0)
        self.notebook.append_page(trade_box, Gtk.Label(label="⚖ PoE Trade"))

        self.notebook.connect("switch-page", self._on_switch_page)

        # Dark obsidian + gold styling
        screen = self.get_screen()
        css = Gtk.CssProvider()
        css.load_from_data(
            b"""
            window {
                background-color: #0b0d12;
                border: 1px solid rgba(212, 175, 106, 0.45);
            }
            notebook > header {
                background-color: #10131b;
                border-bottom: 1px solid rgba(212, 175, 106, 0.25);
            }
            notebook > header tab {
                background-color: #10131b;
                color: #9b968c;
                padding: 4px 10px;
                border: none;
            }
            notebook > header tab:checked {
                background-color: #181c28;
                color: #f0cf8b;
                border-bottom: 2px solid #d4af6a;
            }
            button {
                color: #d4af6a;
                padding: 2px 7px;
                min-height: 20px;
                min-width: 22px;
            }
            button:hover {
                background-color: rgba(212, 175, 106, 0.2);
            }
            """
        )
        Gtk.StyleContext.add_provider_for_screen(
            screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.connect("destroy", Gtk.main_quit)
        self._start_hud_bridge_client()

    def _start_hud_bridge_client(self):
        """Background SSE listener receiving AI commands from server.py to drive Solved Exile & Trade tabs."""
        base_url = self.url.rstrip("/")

        def _post_result(req_id: str, payload: dict):
            body = {"req_id": req_id, **payload}
            try:
                req = urllib.request.Request(
                    f"{base_url}/api/hud-result",
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=5).read()
            except Exception:
                pass

        def _run_js_on_solved(req_id: str, js_code: str, switch_tab: bool = False):
            def _exec_js():
                def _on_done(view, async_res, _user_data):
                    try:
                        js_res = view.run_javascript_finish(async_res)
                        val = js_res.get_js_value()
                        raw = val.to_string() if val else "{}"
                        try:
                            parsed = json.loads(raw)
                        except Exception:
                            parsed = {"ok": True, "raw": raw}
                        threading.Thread(
                            target=_post_result, args=(req_id, parsed), daemon=True
                        ).start()
                    except Exception as exc:
                        threading.Thread(
                            target=_post_result,
                            args=(req_id, {"ok": False, "error": str(exc)}),
                            daemon=True,
                        ).start()

                self.solved_view.run_javascript(js_code, None, _on_done, None)

            if switch_tab:
                self.notebook.set_current_page(1)
            if not self.solved_loaded:
                self.solved_loaded = True
                self.solved_view.load_uri("https://app.solvedexile.com")
                # Give Solved Exile a brief moment to bootstrap before running JS
                GLib.timeout_add(2800, lambda: (_exec_js(), False)[1])
                return

            _exec_js()

        def _handle_cmd_main_thread(cmd: dict):
            req_id = cmd.get("req_id", "")
            action = cmd.get("action", "")
            params = cmd.get("params") or {}

            if action == "switch_hud_tab":
                tab_map = {"exile": 0, "solved": 1, "trade": 2}
                idx = tab_map.get(str(params.get("tab", "")).lower(), 0)
                if idx == 1 and not self.solved_loaded:
                    self.solved_loaded = True
                    self.solved_view.load_uri("https://app.solvedexile.com")
                elif idx == 2 and not self.trade_loaded:
                    self.trade_loaded = True
                    self.trade_view.load_uri("https://www.pathofexile.com/trade")
                self.notebook.set_current_page(idx)
                threading.Thread(
                    target=_post_result, args=(req_id, {"ok": True, "tab": idx}), daemon=True
                ).start()
                return False

            if action == "open_trade_url":
                uri = str(params.get("url") or "https://www.pathofexile.com/trade")
                self._open_trade_url(uri)
                threading.Thread(
                    target=_post_result, args=(req_id, {"ok": True, "url": uri}), daemon=True
                ).start()
                return False

            if action == "solved_exile_navigate":
                uri = str(params.get("url") or "https://app.solvedexile.com")
                self.solved_loaded = True
                self.solved_view.load_uri(uri)
                if params.get("switch_tab", True):
                    self.notebook.set_current_page(1)
                threading.Thread(
                    target=_post_result, args=(req_id, {"ok": True, "url": uri}), daemon=True
                ).start()
                return False

            if action == "solved_exile_inspect":
                js = r"""
                (() => {
                  try {
                    const vis = (el) => {
                      const r = el.getBoundingClientRect();
                      return r.width > 0 && r.height > 0;
                    };
                    const buttons = Array.from(document.querySelectorAll('button, [role="button"], [role="tab"], a'))
                      .filter(vis)
                      .map(el => ({
                        tag: el.tagName.toLowerCase(),
                        text: (el.innerText || el.getAttribute('aria-label') || el.title || '').trim().slice(0, 70),
                        id: el.id || '',
                        role: el.getAttribute('role') || ''
                      }))
                      .filter(x => x.text)
                      .slice(0, 50);
                    const inputs = Array.from(document.querySelectorAll('input, textarea, select'))
                      .filter(vis)
                      .map(el => ({
                        tag: el.tagName.toLowerCase(),
                        type: el.type || '',
                        placeholder: el.placeholder || '',
                        aria: el.getAttribute('aria-label') || '',
                        name: el.name || '',
                        id: el.id || '',
                        value: (el.value || '').slice(0, 80)
                      }))
                      .slice(0, 30);
                    const text = (document.body.innerText || '').replace(/\s+\n/g, '\n').trim().slice(0, 2800);
                    return JSON.stringify({
                      ok: true,
                      url: location.href,
                      title: document.title,
                      buttons,
                      inputs,
                      text_preview: text
                    });
                  } catch (e) {
                    return JSON.stringify({ok: false, error: String(e)});
                  }
                })()
                """
                _run_js_on_solved(req_id, js, switch_tab=bool(params.get("switch_tab", False)))
                return False

            if action == "solved_exile_click":
                target_text = json.dumps(str(params.get("text") or "").strip().lower())
                selector = json.dumps(str(params.get("selector") or "").strip())
                js = f"""
                (() => {{
                  try {{
                    const wantText = {target_text};
                    const wantSel = {selector};
                    let el = null;
                    if (wantSel) {{
                      el = document.querySelector(wantSel);
                    }}
                    if (!el && wantText) {{
                      const cands = Array.from(document.querySelectorAll('button, [role="button"], [role="tab"], a, label, div, span'))
                        .filter(n => {{
                          const r = n.getBoundingClientRect();
                          return r.width > 0 && r.height > 0;
                        }});
                      el = cands.find(n => (n.innerText || n.getAttribute('aria-label') || '').trim().toLowerCase() === wantText)
                        || cands.find(n => (n.innerText || n.getAttribute('aria-label') || '').trim().toLowerCase().includes(wantText));
                    }}
                    if (!el) return JSON.stringify({{ok: false, error: 'Element not found on Solved Exile'}});
                    el.scrollIntoView({{block: 'center'}});
                    el.click();
                    return JSON.stringify({{ok: true, clicked: (el.innerText || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 80)}});
                  }} catch (e) {{
                    return JSON.stringify({{ok: false, error: String(e)}});
                  }}
                }})()
                """
                _run_js_on_solved(req_id, js, switch_tab=bool(params.get("switch_tab", True)))
                return False

            if action == "solved_exile_type":
                match_hint = json.dumps(str(params.get("target") or "").strip().lower())
                selector = json.dumps(str(params.get("selector") or "").strip())
                value = json.dumps(str(params.get("value") or ""))
                press_enter = "true" if params.get("press_enter", False) else "false"
                js = f"""
                (() => {{
                  try {{
                    const hint = {match_hint};
                    const sel = {selector};
                    const val = {value};
                    let el = sel ? document.querySelector(sel) : null;
                    if (!el) {{
                      const fields = Array.from(document.querySelectorAll('input, textarea')).filter(n => {{
                        const r = n.getBoundingClientRect();
                        return r.width > 0 && r.height > 0 && !n.disabled;
                      }});
                      if (hint) {{
                        el = fields.find(n =>
                          (n.placeholder || '').toLowerCase().includes(hint) ||
                          (n.getAttribute('aria-label') || '').toLowerCase().includes(hint) ||
                          (n.name || '').toLowerCase().includes(hint) ||
                          (n.id || '').toLowerCase().includes(hint)
                        );
                      }}
                      if (!el) el = fields[0];
                    }}
                    if (!el) return JSON.stringify({{ok: false, error: 'No visible input/textarea found on Solved Exile'}});
                    el.focus();
                    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                    if (setter) setter.call(el, val);
                    else el.value = val;
                    el.dispatchEvent(new Event('input', {{bubbles: true}}));
                    el.dispatchEvent(new Event('change', {{bubbles: true}}));
                    if ({press_enter}) {{
                      el.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', code: 'Enter', bubbles: true}}));
                      el.dispatchEvent(new KeyboardEvent('keyup', {{key: 'Enter', code: 'Enter', bubbles: true}}));
                    }}
                    return JSON.stringify({{ok: true, field: el.placeholder || el.name || el.id || el.tagName, value_len: val.length}});
                  }} catch (e) {{
                    return JSON.stringify({{ok: false, error: String(e)}});
                  }}
                }})()
                """
                _run_js_on_solved(req_id, js, switch_tab=bool(params.get("switch_tab", True)))
                return False

            threading.Thread(
                target=_post_result,
                args=(req_id, {"ok": False, "error": f"Unknown HUD action: {action}"}),
                daemon=True,
            ).start()
            return False

        def _sse_loop():
            while True:
                try:
                    req = urllib.request.Request(f"{base_url}/api/hud-commands")
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        while True:
                            raw_line = resp.readline()
                            if not raw_line:
                                break
                            line = raw_line.decode("utf-8", errors="replace").strip()
                            if line.startswith("data:"):
                                data_str = line[5:].strip()
                                try:
                                    cmd = json.loads(data_str)
                                    if isinstance(cmd, dict) and cmd.get("req_id"):
                                        GLib.idle_add(_handle_cmd_main_thread, cmd)
                                except Exception:
                                    pass
                except Exception:
                    time.sleep(1.5)

        threading.Thread(target=_sse_loop, daemon=True).start()

    def _make_webview(self, ucm=None, open_external_in_trade_tab: bool = False):
        if ucm is not None:
            wv = WebKit2.WebView.new_with_user_content_manager(ucm)
        else:
            wv = WebKit2.WebView.new_with_context(self.web_ctx)
        wv.set_background_color(Gdk.RGBA(0.043, 0.051, 0.071, 1.0))
        settings = wv.get_settings()
        settings.set_enable_developer_extras(False)
        settings.set_javascript_can_access_clipboard(True)

        if open_external_in_trade_tab:
            wv.connect("decide-policy", self._on_exile_decide_policy)
            wv.connect("create", self._on_exile_create_window)
        return wv

    def _on_switch_page(self, _nb, _page, page_num: int):
        if page_num == 1 and not self.solved_loaded:
            self.solved_loaded = True
            self.solved_view.load_uri("https://app.solvedexile.com")
        elif page_num == 2 and not self.trade_loaded:
            self.trade_loaded = True
            self.trade_view.load_uri("https://www.pathofexile.com/trade")

    def _open_trade_url(self, uri: str):
        self.trade_loaded = True
        self.trade_view.load_uri(uri)
        self.notebook.set_current_page(2)

    def _reload_current_tab(self, _btn):
        idx = self.notebook.get_current_page()
        if idx == 0:
            self.exile_view.reload()
        elif idx == 1:
            self.solved_view.reload()
        elif idx == 2:
            self.trade_view.reload()

    def _pop_antigravity(self, _btn):
        script = ROOT_DIR / "scripts" / "toggle-antigravity-popup.sh"
        if script.is_file():
            subprocess.Popen([str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _on_bar_drag(self, _widget, event):
        if event.button == 1:
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        return False

    def _toggle_pin(self, _btn):
        self.pinned = not self.pinned
        self.set_keep_above(self.pinned)
        self.pin_btn.set_label("📌" if self.pinned else "○")

    def _toggle_collapse(self, _btn):
        if not self.collapsed:
            self.expanded_size = self.get_size()
            self.notebook.hide()
            self.resize(290, 34)
            self.collapse_btn.set_label("▢")
            self.collapsed = True
        else:
            self.notebook.show()
            self.resize(*self.expanded_size)
            self.collapse_btn.set_label("—")
            self.collapsed = False

    def _on_js_opacity(self, _ucm, js_result):
        try:
            val = js_result.get_js_value().to_double()
            self.set_opacity(max(0.45, min(1.0, float(val))))
        except Exception:
            pass

    def _route_external_uri(self, uri: str):
        if "pathofexile.com/trade" in uri:
            self._open_trade_url(uri)
        elif "solvedexile.com" in uri:
            self.solved_loaded = True
            self.solved_view.load_uri(uri)
            self.notebook.set_current_page(1)
        else:
            subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _on_exile_decide_policy(self, _webview, decision, decision_type):
        if decision_type in (
            WebKit2.PolicyDecisionType.NAVIGATION_ACTION,
            WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION,
        ):
            nav = decision.get_navigation_action()
            uri = nav.get_request().get_uri() if nav else ""
            if uri and not uri.startswith("http://127.0.0.1") and not uri.startswith("http://localhost"):
                self._route_external_uri(uri)
                decision.ignore()
                return True
        return False

    def _on_exile_create_window(self, _webview, nav_action):
        uri = nav_action.get_request().get_uri() if nav_action else ""
        if uri:
            self._route_external_uri(uri)
        return None

    def toggle_visibility(self):
        now = time.monotonic()
        if (now - self._last_toggle_ts) < 0.25:
            return False
        self._last_toggle_ts = now
        if self.get_visible() and self.is_active():
            self.hide()
        else:
            self.show_all()
            if self.collapsed:
                self.notebook.hide()
            self.set_keep_above(self.pinned)
            self.deiconify()
            self.present_with_time(Gdk.CURRENT_TIME)
        return False


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
    win = ExileOverlayWindow(url=url)
    win.show_all()
    win.present()

    # SIGUSR1 toggles show/hide; SIGUSR2 forces show (used after tooltip capture)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, win.toggle_visibility)

    def _force_show():
        win.show_all()
        if win.collapsed:
            win.notebook.hide()
        win.set_keep_above(win.pinned)
        win.present()
        return False

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, _force_show)

    # Built-in X11 global hotkeys (zero Zorin Settings needed):
    #   Super+X or F9  -> Toggle this Exile AI HUD
    #   F10            -> Pop / Hide Antigravity Chat Popup
    try:
        sys.path.insert(0, str(ROOT_DIR))
        from exile_ai.x11_hotkey import MOD4_MASK, X11HotkeyListener

        hk = X11HotkeyListener()
        hk.register("x", MOD4_MASK, lambda: GLib.idle_add(win.toggle_visibility))
        hk.register("F9", 0, lambda: GLib.idle_add(win.toggle_visibility))
        hk.register("F10", 0, lambda: GLib.idle_add(lambda: (win._pop_antigravity(None), False)[1]))
        hk.start()
    except Exception:
        hk = None

    try:
        Gtk.main()
    finally:
        if hk:
            hk.stop()
        PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
