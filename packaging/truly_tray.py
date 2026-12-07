"""Truly's icon in the Windows notification area (the "tray"), ADR-0023.

Plain Win32 through ctypes (Shell_NotifyIconW, a popup menu), so it adds no package. It runs on its own thread
inside the window process (truly_window.py): closing the window only hides it, and Truly keeps running until
"Exit Truly" is picked here.

Left click: open the window. Right click: the menu.
The icon changes, and the tooltip says so, whenever the microphone is on.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_TIMER, WM_NULL = 0x0002, 0x0010, 0x0111, 0x0113, 0x0000
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0203, 0x0205, 0x007B
WM_APP_TRAY = 0x8000 + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO, NIIF_NOSOUND = 0x1, 0x10
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR, MF_DEFAULT = 0x0, 0x1, 0x8, 0x800, 0x1000
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD, TPM_BOTTOMALIGN = 0x2, 0x80, 0x100, 0x20
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40

LRESULT = ctypes.c_ssize_t
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)     # WINFUNCTYPE exists on Windows only
WNDPROC = _FUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    u.RegisterClassExW.restype = wintypes.ATOM
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                             wintypes.UINT]
    u.LoadImageW.restype = wintypes.HANDLE
    u.CreatePopupMenu.restype = wintypes.HMENU
    u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HWND, wintypes.LPVOID]
    u.TrackPopupMenu.restype = ctypes.c_int
    u.DestroyMenu.argtypes = [wintypes.HMENU]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
    u.SetTimer.restype = ctypes.c_size_t
    u.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = wintypes.BOOL
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.restype = LRESULT
    u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    u.RegisterWindowMessageW.restype = wintypes.UINT
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    return u


def menu_items(listening: bool, keep_audio: bool, start_in_tray: bool, available: bool, keep_minutes: float) -> list:
    """(id, label, flags) for the right-click menu; None is a separator. Kept apart from Win32 so it's testable."""
    mins = f"{keep_minutes:g}"
    return [
        (1, "Open Truly", MF_DEFAULT),
        None,
        (2, "Listen for \"Truly\" (mic on)" if listening else "Listen for \"Truly\"", (MF_CHECKED if listening else 0)
         | (0 if available else MF_GRAYED)),
        (3, f"Write out the last {mins} minutes", 0 if (listening and keep_audio) else MF_GRAYED),
        (4, f"Keep the last {mins} minutes of sound", (MF_CHECKED if keep_audio else 0) | (0 if available else MF_GRAYED)),
        None,
        (5, "Start Truly in the tray", MF_CHECKED if start_in_tray else 0),
        None,
        (9, "Exit Truly", 0),
    ]


class Tray:
    """on: dict of callbacks: open, toggle_listening, transcribe, toggle_keep, toggle_start, exit, poll.
    poll() returns {"listening", "keep_audio", "start_in_tray", "available", "keep_minutes"} (called every 2 s)."""

    def __init__(self, icon: str, icon_listening: str, on: dict, title: str = "Truly"):
        self.icon_path, self.icon_listening_path = icon, icon_listening
        self.on, self.title = on, title
        self.hwnd = None
        self.state = {"listening": False, "keep_audio": True, "start_in_tray": False, "available": False,
                      "keep_minutes": 10}
        self.ready = threading.Event()
        self.ok = False                   # the icon is really in the tray
        self._told_hidden = False
        self._ticks = 0

    def start(self) -> "Tray":
        threading.Thread(target=self._run, name="Tray", daemon=True).start()
        self.ready.wait(8)
        return self

    # ------------------------------------------------------------ Win32
    def _run(self) -> None:
        u = _user32()
        self.u = u
        self.shell = ctypes.WinDLL("shell32")
        self.shell.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self.shell.Shell_NotifyIconW.restype = wintypes.BOOL
        k32 = ctypes.WinDLL("kernel32")
        k32.GetModuleHandleW.argtypes, k32.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HMODULE
        hinst = k32.GetModuleHandleW(None)
        self._proc = WNDPROC(self._wndproc)          # kept alive for as long as the window exists
        wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=self._proc, hInstance=hinst,
                         lpszClassName="TrulyTray")
        u.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = u.CreateWindowExW(0, "TrulyTray", "Truly tray", 0, 0, 0, 0, 0, None, None, hinst, None)
        self.taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        u.GetSystemMetrics.argtypes, u.GetSystemMetrics.restype = [ctypes.c_int], ctypes.c_int
        small = u.GetSystemMetrics(49) or 16                 # SM_CXSMICON: the tray's icon size at this DPI
        load = lambda p: u.LoadImageW(None, p, IMAGE_ICON, small, small, LR_LOADFROMFILE)  # noqa: E731
        self.hicon = load(self.icon_path)
        self.hicon_listening = load(self.icon_listening_path) or self.hicon
        if not self.hicon:
            print(f"tray: couldn't load the icon {self.icon_path}", file=sys.stderr, flush=True)
        # Right after sign-in the taskbar may not be up yet: try for a while before giving up on the icon
        for _ in range(20):
            self.ok = bool(self._notify(NIM_ADD))
            if self.ok:
                break
            time.sleep(1.0)
        print("tray: icon shown" if self.ok else "tray: Windows refused the tray icon", file=sys.stderr, flush=True)
        u.SetTimer(self.hwnd, 1, 1000, None)
        self.ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def _data(self, flags: int) -> NOTIFYICONDATAW:
        d = NOTIFYICONDATAW()
        d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        d.hWnd, d.uID, d.uFlags, d.uCallbackMessage = self.hwnd, 1, flags, WM_APP_TRAY
        listening = self.state["listening"]
        d.hIcon = self.hicon_listening if listening else self.hicon
        d.szTip = (f"{self.title} - listening (mic on)" if listening else self.title)[:127]
        return d

    def _notify(self, what: int) -> bool:
        return bool(self.shell.Shell_NotifyIconW(what, ctypes.byref(self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP))))

    def balloon(self, title: str, text: str) -> None:
        if not self.hwnd:
            return
        d = self._data(NIF_INFO)
        d.szInfoTitle, d.szInfo, d.dwInfoFlags = title[:63], text[:255], NIIF_INFO | NIIF_NOSOUND
        self.shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(d))

    def told_hidden(self) -> bool:
        """The first time the window is closed, say once that Truly is still here."""
        first = not self._told_hidden
        self._told_hidden = True
        return first

    def refresh(self) -> None:
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_TIMER, 2, 0)

    def stop(self) -> None:
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_APP_TRAY:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._call("open")
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._menu()
                return 0
            if msg == WM_TIMER:
                self._ticks += 1
                if "tick" in self.on:
                    self.on["tick"]()                  # the window's "show yourself" check, every second
                if wparam == 2 or self._ticks % 2 == 0:
                    self._poll()
                return 0
            if msg == self.taskbar_created:            # Explorer restarted: put the icon back
                self._notify(NIM_ADD)
                return 0
            if msg == WM_CLOSE:
                self.u.KillTimer(hwnd, 1)
                self.shell.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data(0)))
                self.u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self.u.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 — never let a Python error escape into Windows
            pass
        return self.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _poll(self) -> None:
        def run():
            try:
                new = self.on["poll"]()
            except Exception:  # noqa: BLE001
                return
            changed = new.get("listening") != self.state.get("listening")
            self.state.update(new)
            if changed and self.hwnd:
                self._notify(NIM_MODIFY)
        threading.Thread(target=run, daemon=True).start()

    def _call(self, name: str) -> None:
        fn = self.on.get(name)
        if fn is not None:
            threading.Thread(target=fn, daemon=True).start()   # never block the tray's message loop

    def _menu(self) -> None:
        u = self.u
        s = self.state
        h = u.CreatePopupMenu()
        for item in menu_items(s["listening"], s["keep_audio"], s["start_in_tray"], s["available"],
                               s["keep_minutes"]):
            if item is None:
                u.AppendMenuW(h, MF_SEPARATOR, 0, None)
            else:
                u.AppendMenuW(h, MF_STRING | item[2], item[0], item[1])
        pt = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(pt))
        u.SetForegroundWindow(self.hwnd)               # so the menu closes when clicking elsewhere
        cmd = u.TrackPopupMenu(h, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY | TPM_BOTTOMALIGN, pt.x, pt.y, 0,
                               self.hwnd, None)
        u.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        u.DestroyMenu(h)
        names = {1: "open", 2: "toggle_listening", 3: "transcribe", 4: "toggle_keep", 5: "toggle_start", 9: "exit"}
        if cmd in names:
            self._call(names[cmd])


def available() -> bool:
    return os.name == "nt"
