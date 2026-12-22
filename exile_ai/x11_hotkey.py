"""Zero-dependency X11 global hotkey listener using ctypes + libX11.so.6."""

from __future__ import annotations

import ctypes
import ctypes.util
import threading
from typing import Callable

# X11 constants
KEY_PRESS = 2
GRAB_MODE_ASYNC = 1
CONTROL_MASK = 1 << 2
MOD1_MASK = 1 << 3  # Alt
MOD2_MASK = 1 << 4  # NumLock
MOD4_MASK = 1 << 6  # Super / Windows key
LOCK_MASK = 1 << 1  # CapsLock

# XEvent is 192 bytes (24 longs on 64-bit)
class XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xkey", XKeyEvent),
        ("pad", ctypes.c_long * 24),
    ]


_XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _ignore_x_error(_display, _error_event) -> int:
    return 0


_ERROR_HANDLER_REF = _XErrorHandler(_ignore_x_error)


class X11HotkeyListener:
    """Listens for global X11 hotkeys on a background thread without crashing on conflicts."""

    def __init__(self) -> None:
        self._bindings: list[tuple[str, int, Callable[[], None]]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def register(self, keysym_name: str, modifiers: int, callback: Callable[[], None]) -> None:
        self._bindings.append((keysym_name, modifiers, callback))

    def start(self) -> bool:
        lib_name = ctypes.util.find_library("X11") or "libX11.so.6"
        try:
            x11 = ctypes.cdll.LoadLibrary(lib_name)
        except OSError:
            return False

        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XGrabKey.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        x11.XSetErrorHandler.argtypes = [_XErrorHandler]
        x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(XEvent)]
        x11.XPending.argtypes = [ctypes.c_void_p]
        x11.XPending.restype = ctypes.c_int

        display = x11.XOpenDisplay(None)
        if not display:
            return False

        x11.XSetErrorHandler(_ERROR_HANDLER_REF)
        root = x11.XDefaultRootWindow(display)

        # Grab each key with all NumLock/CapsLock combinations
        lock_combos = (0, LOCK_MASK, MOD2_MASK, LOCK_MASK | MOD2_MASK)
        lookup: dict[tuple[int, int], Callable[[], None]] = {}

        for sym_name, mod_mask, cb in self._bindings:
            ks = x11.XStringToKeysym(sym_name.encode("ascii"))
            if not ks:
                continue
            kc = int(x11.XKeysymToKeycode(display, ks))
            if not kc:
                continue
            lookup[(kc, mod_mask)] = cb
            for extra in lock_combos:
                x11.XGrabKey(
                    display,
                    kc,
                    mod_mask | extra,
                    root,
                    0,
                    GRAB_MODE_ASYNC,
                    GRAB_MODE_ASYNC,
                )

        x11.XFlush(display)

        def _loop() -> None:
            ev = XEvent()
            clean_mask = CONTROL_MASK | MOD1_MASK | MOD4_MASK
            while not self._stop.is_set():
                if x11.XPending(display):
                    x11.XNextEvent(display, ctypes.byref(ev))
                    if ev.type == KEY_PRESS:
                        kc = int(ev.xkey.keycode)
                        mods = int(ev.xkey.state) & clean_mask
                        cb = lookup.get((kc, mods))
                        if cb:
                            try:
                                cb()
                            except Exception:
                                pass
                else:
                    self._stop.wait(0.05)

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
