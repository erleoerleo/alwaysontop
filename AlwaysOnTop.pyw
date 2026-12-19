"""
AlwaysOnTop (Python edition)

Mirror a region of any window into a small always-on-top overlay.
Standard library only (tkinter + ctypes). Uses the Windows DWM thumbnail API,
the same live, GPU composited mirroring that taskbar previews use.
"""

import ctypes
import os
import queue
import sys
import tempfile
import threading
import traceback
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")
dwmapi = ctypes.WinDLL("dwmapi")
kernel32 = ctypes.WinDLL("kernel32")


def message_box(text, title="Always On Top"):
    user32.MessageBoxW(None, text, title, 0x40)


# DPI awareness must be set before any window exists, so all coordinates are real pixels.
try:
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
    _dpi_ok = user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
except AttributeError:
    _dpi_ok = False
if not _dpi_ok:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    message_box("This Python installation has no tkinter.\n\n"
                "Reinstall Python from python.org with the 'tcl/tk and IDLE' option enabled.")
    sys.exit(1)


# ----------------------------------------------------------------------- Win32
HWND = wintypes.HWND
HANDLE = wintypes.HANDLE


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [("dwFlags", wintypes.DWORD), ("rcDestination", RECT), ("rcSource", RECT),
                ("opacity", ctypes.c_ubyte), ("fVisible", wintypes.BOOL),
                ("fSourceClientAreaOnly", wintypes.BOOL)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, wintypes.LPARAM)


def _proto(dll, name, restype, *argtypes):
    f = getattr(dll, name)
    f.restype = restype
    f.argtypes = list(argtypes)
    return f


EnumWindows = _proto(user32, "EnumWindows", wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
IsWindowVisible = _proto(user32, "IsWindowVisible", wintypes.BOOL, HWND)
IsWindow = _proto(user32, "IsWindow", wintypes.BOOL, HWND)
IsIconic = _proto(user32, "IsIconic", wintypes.BOOL, HWND)
GetWindowTextLengthW = _proto(user32, "GetWindowTextLengthW", ctypes.c_int, HWND)
GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, HWND, wintypes.LPWSTR, ctypes.c_int)
GetWindowLongW = _proto(user32, "GetWindowLongW", ctypes.c_long, HWND, ctypes.c_int)
SetWindowLongW = _proto(user32, "SetWindowLongW", ctypes.c_long, HWND, ctypes.c_int, ctypes.c_long)
GetWindow = _proto(user32, "GetWindow", HWND, HWND, wintypes.UINT)
GetAncestor = _proto(user32, "GetAncestor", HWND, HWND, wintypes.UINT)
GetWindowThreadProcessId = _proto(user32, "GetWindowThreadProcessId", wintypes.DWORD, HWND,
                                  ctypes.POINTER(wintypes.DWORD))
GetWindowRect = _proto(user32, "GetWindowRect", wintypes.BOOL, HWND, ctypes.POINTER(RECT))
ShowWindow = _proto(user32, "ShowWindow", wintypes.BOOL, HWND, ctypes.c_int)
SetForegroundWindow = _proto(user32, "SetForegroundWindow", wintypes.BOOL, HWND)
GetCursorPos = _proto(user32, "GetCursorPos", wintypes.BOOL, ctypes.POINTER(POINT))
MonitorFromPoint = _proto(user32, "MonitorFromPoint", HANDLE, POINT, wintypes.DWORD)
GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", wintypes.BOOL, HANDLE, ctypes.POINTER(MONITORINFO))
GetSystemMetrics = _proto(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
RegisterHotKey = _proto(user32, "RegisterHotKey", wintypes.BOOL, HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
GetMessageW = _proto(user32, "GetMessageW", wintypes.BOOL, ctypes.POINTER(wintypes.MSG), HWND,
                     wintypes.UINT, wintypes.UINT)
GetDC = _proto(user32, "GetDC", HANDLE, HWND)
ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, HWND, HANDLE)

CreateCompatibleDC = _proto(gdi32, "CreateCompatibleDC", HANDLE, HANDLE)
CreateDIBSection = _proto(gdi32, "CreateDIBSection", HANDLE, HANDLE, ctypes.POINTER(BITMAPINFO),
                          wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), HANDLE, wintypes.DWORD)
SelectObject = _proto(gdi32, "SelectObject", HANDLE, HANDLE, HANDLE)
BitBlt = _proto(gdi32, "BitBlt", wintypes.BOOL, HANDLE, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, HANDLE, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
DeleteObject = _proto(gdi32, "DeleteObject", wintypes.BOOL, HANDLE)
DeleteDC = _proto(gdi32, "DeleteDC", wintypes.BOOL, HANDLE)

DwmGetWindowAttribute = _proto(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, HWND, wintypes.DWORD,
                               ctypes.c_void_p, wintypes.DWORD)
DwmRegisterThumbnail = _proto(dwmapi, "DwmRegisterThumbnail", ctypes.c_long, HWND, HWND, ctypes.POINTER(HANDLE))
DwmUnregisterThumbnail = _proto(dwmapi, "DwmUnregisterThumbnail", ctypes.c_long, HANDLE)
DwmUpdateThumbnailProperties = _proto(dwmapi, "DwmUpdateThumbnailProperties", ctypes.c_long, HANDLE,
                                      ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES))
DwmQueryThumbnailSourceSize = _proto(dwmapi, "DwmQueryThumbnailSourceSize", ctypes.c_long, HANDLE,
                                     ctypes.POINTER(SIZE))

OpenProcess = _proto(kernel32, "OpenProcess", HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
QueryFullProcessImageNameW = _proto(kernel32, "QueryFullProcessImageNameW", wintypes.BOOL, HANDLE,
                                    wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
CloseHandle = _proto(kernel32, "CloseHandle", wintypes.BOOL, HANDLE)

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20
WS_EX_TOOLWINDOW = 0x80
WS_EX_LAYERED = 0x80000
WS_EX_APPWINDOW = 0x40000
GW_OWNER = 4
GA_ROOT = 2
SW_RESTORE = 9
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x312
SRCCOPY = 0x00CC0020
HK_CLICK, HK_HIDE = 1, 2


def get_title(hwnd):
    n = GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_rect(hwnd):
    r = RECT()
    GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def frame_bounds(hwnd):
    """Visible bounds of a window, without the invisible resize borders."""
    r = RECT()
    if DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    return window_rect(hwnd)


def is_cloaked(hwnd):
    v = ctypes.c_int(0)
    return DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), 4) == 0 and v.value != 0


def process_name(pid):
    h = OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "?"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.splitext(os.path.basename(buf.value))[0]
        return "?"
    finally:
        CloseHandle(h)


def list_windows():
    my_pid = os.getpid()
    names = {}
    result = []

    def cb(hwnd, _):
        if not hwnd or not IsWindowVisible(hwnd):
            return True
        title = get_title(hwnd)
        if not title or title == "Program Manager":
            return True
        if GetWindow(hwnd, GW_OWNER):
            return True
        ex = GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return True
        if is_cloaked(hwnd):
            return True
        pid = wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid:
            return True
        if pid.value not in names:
            names[pid.value] = process_name(pid.value)
        result.append((hwnd, title, names[pid.value]))
        return True

    EnumWindows(WNDENUMPROC(cb), 0)
    return result


def work_area_at_cursor():
    p = POINT()
    GetCursorPos(ctypes.byref(p))
    mon = MonitorFromPoint(p, 2)  # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    GetMonitorInfoW(mon, ctypes.byref(mi))
    w = mi.rcWork
    return w.left, w.top, w.right - w.left, w.bottom - w.top


def virtual_screen():
    return GetSystemMetrics(76), GetSystemMetrics(77), GetSystemMetrics(78), GetSystemMetrics(79)


def intersect(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return x1, y1, max(0, x2 - x1), max(0, y2 - y1)


DIM_TABLE = bytes(int(v * 0.42) for v in range(256))


def capture_screen(x, y, w, h):
    """Screenshot a screen area. Returns paths to a normal and a dimmed PPM file."""
    hdc = GetDC(None)
    mem = CreateCompatibleDC(hdc)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h  # top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bits = ctypes.c_void_p()
    hbmp = CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = SelectObject(mem, hbmp)
    BitBlt(mem, 0, 0, w, h, hdc, x, y, SRCCOPY)
    raw = ctypes.string_at(bits.value, w * h * 4)
    SelectObject(mem, old)
    DeleteObject(hbmp)
    DeleteDC(mem)
    ReleaseDC(None, hdc)

    rgb = bytearray(w * h * 3)
    rgb[0::3] = raw[2::4]
    rgb[1::3] = raw[1::4]
    rgb[2::3] = raw[0::4]
    header = b"P6\n%d %d\n255\n" % (w, h)
    tmp = tempfile.gettempdir()
    bright = os.path.join(tmp, "alwaysontop_shot.ppm")
    dim = os.path.join(tmp, "alwaysontop_shot_dim.ppm")
    with open(bright, "wb") as f:
        f.write(header)
        f.write(rgb)
    with open(dim, "wb") as f:
        f.write(header)
        f.write(rgb.translate(DIM_TABLE))
    return bright, dim


def hotkey_thread(q):
    ok_t = RegisterHotKey(None, HK_CLICK, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("T"))
    ok_h = RegisterHotKey(None, HK_HIDE, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("H"))
    q.put(("registered", bool(ok_t and ok_h)))
    msg = wintypes.MSG()
    while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY:
            q.put(("hotkey", msg.wParam))


# ------------------------------------------------------------- Region selector
class RegionSelector:
    def __init__(self, root, frame, bright_path, dim_path, scale):
        x, y, w, h = frame
        self.w, self.h = w, h
        self.result = None
        self.start = None
        self.sel = None

        self.top = top = tk.Toplevel(root)
        top.overrideredirect(True)
        top.geometry("%dx%d+%d+%d" % (w, h, x, y))
        top.attributes("-topmost", True)

        self.bright = tk.PhotoImage(file=bright_path)
        self.dim = tk.PhotoImage(file=dim_path)
        for p in (bright_path, dim_path):
            try:
                os.remove(p)
            except OSError:
                pass
        self.sel_img = tk.PhotoImage()

        c = self.c = tk.Canvas(top, width=w, height=h, highlightthickness=0, bd=0, cursor="crosshair")
        c.pack(fill="both", expand=True)
        c.create_image(0, 0, anchor="nw", image=self.dim)
        self.sel_item = c.create_image(0, 0, anchor="nw", image=self.sel_img, state="hidden")
        self.rect_item = c.create_rectangle(0, 0, 0, 0, outline="#0096ff", width=2, state="hidden")
        self.size_item = c.create_text(0, 0, anchor="sw", fill="white", state="hidden",
                                       font=("Segoe UI", 10))

        msg = "Drag to select the area to keep on top.     Enter = whole window     Esc = cancel"
        t = c.create_text(w // 2, int(30 * scale), text=msg, fill="white", font=("Segoe UI", 11))
        bx1, by1, bx2, by2 = c.bbox(t)
        pad = int(10 * scale)
        box = c.create_rectangle(bx1 - pad, by1 - pad // 2, bx2 + pad, by2 + pad // 2,
                                 fill="#16181c", outline="#16181c")
        c.tag_lower(box, t)

        c.bind("<ButtonPress-1>", self.on_down)
        c.bind("<B1-Motion>", self.on_move)
        c.bind("<ButtonRelease-1>", self.on_up)
        c.bind("<Button-3>", lambda e: self.finish(None))
        top.bind("<Escape>", lambda e: self.finish(None))
        top.bind("<Return>", lambda e: self.finish(self.sel or (0, 0, self.w, self.h)))

    def run(self):
        self.top.update_idletasks()
        self.top.lift()
        self.top.focus_force()
        self.top.grab_set()
        self.top.wait_window()
        return self.result

    def finish(self, result):
        self.result = result
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        self.top.destroy()

    def clamp(self, x, y):
        return max(0, min(self.w, x)), max(0, min(self.h, y))

    def on_down(self, e):
        self.start = self.clamp(e.x, e.y)
        self.sel = None
        for item in (self.sel_item, self.rect_item, self.size_item):
            self.c.itemconfigure(item, state="hidden")

    def on_move(self, e):
        if not self.start:
            return
        x, y = self.clamp(e.x, e.y)
        x1, y1 = min(self.start[0], x), min(self.start[1], y)
        x2, y2 = max(self.start[0], x), max(self.start[1], y)
        if x2 - x1 < 1 or y2 - y1 < 1:
            return
        self.sel = (x1, y1, x2 - x1, y2 - y1)
        self.c.tk.call(str(self.sel_img), "copy", str(self.bright), "-from", x1, y1, x2, y2,
                       "-to", 0, 0, "-shrink")
        self.c.coords(self.sel_item, x1, y1)
        self.c.coords(self.rect_item, x1, y1, x2, y2)
        self.c.coords(self.size_item, x1 + 4, max(18, y1 - 4))
        self.c.itemconfigure(self.size_item, text="%d x %d" % (x2 - x1, y2 - y1))
        for item in (self.sel_item, self.rect_item, self.size_item):
            self.c.itemconfigure(item, state="normal")

    def on_up(self, e):
        if self.sel and self.sel[2] >= 16 and self.sel[3] >= 16:
            self.finish(self.sel)
        else:
            self.sel = None
            self.start = None
            for item in (self.sel_item, self.rect_item, self.size_item):
                self.c.itemconfigure(item, state="hidden")


# --------------------------------------------------------------------- Overlay
class Overlay:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.scale = app.scale
        self.source = 0
        self.thumb = 0
        self.dest = 0
        self.src = (0, 0, 1, 1)       # region in the source window's thumbnail coordinates
        self.aspect = 16 / 9
        self.geom = [0, 0, 320, 180]  # x, y, w, h
        self.click_through = False
        self.hidden = False
        self.opacity = 1.0
        self.drag = None
        self.border = 0
        self.flash_job = None

        self.win = win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="black")

        self.canvas = c = tk.Canvas(win, bg="black", highlightthickness=0, bd=0, cursor="fleur")
        c.pack(fill="both", expand=True)
        self.msg_item = c.create_text(0, 0, fill="gray", justify="center", font=("Segoe UI", 9),
                                      text="Nothing to show.\nIs the source window minimized?\n"
                                           "Right-click for options.")
        c.bind("<ButtonPress-1>", self.on_down)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag", None))
        c.bind("<Motion>", self.on_hover)
        c.bind("<Button-3>", self.on_menu)

        self.op_var = tk.IntVar(value=100)
        self.ct_var = tk.BooleanVar(value=False)
        m = self.menu = tk.Menu(win, tearoff=0)
        m.add_command(label="Select a different area", command=lambda: app.select_area(self.source))
        m.add_command(label="Pick another window", command=app.show_picker)
        m.add_separator()
        op = tk.Menu(m, tearoff=0)
        for pct in (100, 90, 75, 60, 40):
            op.add_radiobutton(label="%d%%" % pct, value=pct, variable=self.op_var,
                               command=lambda v=pct: self.set_opacity(v / 100.0))
        m.add_cascade(label="Opacity", menu=op)
        m.add_command(label="Original size (1:1)", command=lambda: self.resize_keep_center(self.src[2]))
        m.add_checkbutton(label="Click-through   (Ctrl+Alt+T)", variable=self.ct_var,
                          command=lambda: self.set_click_through(self.ct_var.get()))
        m.add_command(label="Hide   (Ctrl+Alt+H)", command=self.toggle_hidden)
        m.add_separator()
        m.add_command(label="Exit", command=app.quit)

    # ---- window handles and thumbnail
    def hwnd(self):
        return GetAncestor(self.win.winfo_id(), GA_ROOT) or 0

    def ensure_thumb(self):
        dest = self.hwnd()
        if self.thumb and dest == self.dest:
            return True
        self.unregister()
        th = HANDLE()
        if DwmRegisterThumbnail(dest, self.source, ctypes.byref(th)) != 0 or not th.value:
            return False
        self.thumb, self.dest = th.value, dest
        return True

    def unregister(self):
        if self.thumb:
            DwmUnregisterThumbnail(self.thumb)
            self.thumb = 0

    def update_thumb(self):
        w, h = self.geom[2], self.geom[3]
        self.canvas.coords(self.msg_item, w // 2, h // 2)
        if not self.thumb:
            return
        b = self.border
        sx, sy, sw, sh = self.src
        p = DWM_THUMBNAIL_PROPERTIES()
        p.dwFlags = 0x1 | 0x2 | 0x4 | 0x8 | 0x10
        p.rcDestination = RECT(b, b, w - b, h - b)
        p.rcSource = RECT(sx, sy, sx + sw, sy + sh)
        p.opacity = 255
        p.fVisible = not self.hidden
        p.fSourceClientAreaOnly = False
        DwmUpdateThumbnailProperties(self.thumb, ctypes.byref(p))

    # ---- source
    def set_source(self, hwnd, sel):
        """sel = (x, y, w, h) in screen pixels, as selected over the source window."""
        first = not self.source
        self.unregister()
        self.source = hwnd
        self.aspect = sel[2] / float(sel[3])
        self.hidden = False

        if first:
            ax, ay, aw, ah = work_area_at_cursor()
            w = min(sel[2], int(aw * 0.35))
            h = int(round(w / self.aspect))
            if h > ah * 0.5:
                h = int(ah * 0.5)
                w = int(round(h * self.aspect))
            m = int(24 * self.scale)
            self.geom = [ax + aw - w - m, ay + ah - h - m, w, h]
        else:
            w = self.geom[2]
            self.geom = [self.geom[0], self.geom[1], w, int(round(w / self.aspect))]

        self.apply_geom()
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        if not self.ensure_thumb():
            self.source = 0
            self.win.withdraw()
            return False

        # The thumbnail origin is the source window's full rect. Which rect that is
        # differs by Windows version and maximized state, so compare sizes.
        size = SIZE()
        DwmQueryThumbnailSourceSize(self.thumb, ctypes.byref(size))
        wr = window_rect(hwnd)
        fr = frame_bounds(hwnd)
        ox, oy = wr[0], wr[1]
        if (size.cx, size.cy) != (wr[2], wr[3]) and (size.cx, size.cy) == (fr[2], fr[3]):
            ox, oy = fr[0], fr[1]
        self.src = (sel[0] - ox, sel[1] - oy, sel[2], sel[3])

        self.apply_style()
        self.update_thumb()
        return True

    def clear_source(self):
        self.unregister()
        self.source = 0
        self.win.withdraw()

    def show(self):
        if not self.source:
            return
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self.ensure_thumb()
        self.apply_style()
        self.update_thumb()

    def withdraw(self):
        self.win.withdraw()

    # ---- geometry
    def apply_geom(self):
        x, y, w, h = self.geom
        self.win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.update_thumb()

    def min_width(self):
        return max(int(80 * self.scale), int(45 * self.scale * self.aspect) + 1)

    def resize_keep_center(self, w):
        if not self.source:
            return
        w = max(self.min_width(), int(w))
        h = int(round(w / self.aspect))
        cx = self.geom[0] + self.geom[2] // 2
        cy = self.geom[1] + self.geom[3] // 2
        self.geom = [cx - w // 2, cy - h // 2, w, h]
        self.apply_geom()

    def edges(self, x, y):
        g = int(10 * self.scale)
        w, h = self.geom[2], self.geom[3]
        return x < g, x >= w - g, y < g, y >= h - g  # left, right, top, bottom

    def on_hover(self, e):
        if self.drag:
            return
        l, r, t, b = self.edges(e.x, e.y)
        if (t and l) or (b and r):
            cur = "size_nw_se"
        elif (t and r) or (b and l):
            cur = "size_ne_sw"
        elif l or r:
            cur = "size_we"
        elif t or b:
            cur = "size_ns"
        else:
            cur = "fleur"
        self.canvas.configure(cursor=cur)

    def on_down(self, e):
        self.canvas.focus_set()
        self.drag = (e.x_root, e.y_root, list(self.geom), self.edges(e.x, e.y))

    def on_drag(self, e):
        if not self.drag:
            return
        sx, sy, (x0, y0, w0, h0), (l, r, t, b) = self.drag
        dx, dy = e.x_root - sx, e.y_root - sy
        if not (l or r or t or b):
            self.geom = [x0 + dx, y0 + dy, w0, h0]
            self.apply_geom()
            return
        if l or r:
            w = w0 + (dx if r else -dx)
        else:
            w = int(round((h0 + (dy if b else -dy)) * self.aspect))
        w = max(self.min_width(), w)
        h = int(round(w / self.aspect))
        x = x0 + w0 - w if l else x0
        y = y0 + h0 - h if t else y0
        self.geom = [x, y, w, h]
        self.apply_geom()

    def on_wheel(self, e):
        f = 1.1 if e.delta > 0 else 1 / 1.1
        self.resize_keep_center(self.geom[2] * f)

    def on_menu(self, e):
        self.op_var.set(int(round(self.opacity * 100)))
        self.ct_var.set(self.click_through)
        self.menu.entryconfigure(6, label="Show   (Ctrl+Alt+H)" if self.hidden else "Hide   (Ctrl+Alt+H)")
        self.menu.tk_popup(e.x_root, e.y_root)

    # ---- opacity, click-through, hide
    def apply_style(self):
        alpha = 0.0 if self.hidden else self.opacity
        layered_needed = self.click_through or self.hidden
        if layered_needed and alpha > 0.99:
            alpha = 0.99  # Tk only keeps the window layered below 100%
        self.win.attributes("-alpha", alpha)
        hwnd = self.hwnd()
        ex = GetWindowLongW(hwnd, GWL_EXSTYLE)
        if layered_needed:
            ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        self.win.attributes("-topmost", True)

    def set_opacity(self, v):
        self.opacity = v
        self.apply_style()

    def set_click_through(self, on):
        if not self.source:
            return
        self.click_through = on
        self.apply_style()
        self.flash("#ff8c00" if on else "#0096ff")
        self.app.set_status("Click-through is ON. Press Ctrl+Alt+T to turn it off." if on
                            else "Click-through is OFF. You can move and resize the overlay.")

    def toggle_hidden(self):
        if not self.source:
            return
        self.hidden = not self.hidden
        self.apply_style()
        self.update_thumb()

    def flash(self, color):
        """Show a colored frame around the video for a moment, without stealing focus."""
        if self.flash_job:
            self.root.after_cancel(self.flash_job)
        self.border = max(3, int(3 * self.scale))
        self.canvas.configure(bg=color)
        self.update_thumb()

        def done():
            self.flash_job = None
            self.border = 0
            self.canvas.configure(bg="black")
            self.update_thumb()

        self.flash_job = self.root.after(1500, done)


# ------------------------------------------------------------------------- App
class App:
    def __init__(self):
        self.root = root = tk.Tk()
        self.scale = root.winfo_fpixels("1i") / 96.0
        self.busy = False
        root.title("Always On Top (Python)")
        root.protocol("WM_DELETE_WINDOW", self.quit)

        s = self.scale
        w, h = int(700 * s), int(460 * s)
        root.geometry("%dx%d+%d+%d" % (w, h, (root.winfo_screenwidth() - w) // 2,
                                         (root.winfo_screenheight() - h) // 2))
        root.minsize(int(420 * s), int(300 * s))

        pad = int(10 * s)
        ttk.Label(root, padding=(pad, pad, pad, 0), justify="left",
                  text="1. Double-click the window you want to watch (e.g. your Chrome window with the video).\n"
                       "2. Then drag a rectangle around the part you want to keep on top.\n"
                       "Right-click the overlay for options. Minimize this window, closing it exits the app.").pack(fill="x")

        frame = ttk.Frame(root, padding=pad)
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(frame, columns=("title", "app"), show="headings", selectmode="browse")
        self.tree.heading("title", text="Window")
        self.tree.heading("app", text="App")
        self.tree.column("title", width=int(480 * s))
        self.tree.column("app", width=int(160 * s))
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.choose())
        self.tree.bind("<Return>", lambda e: self.choose())

        bar = ttk.Frame(root, padding=(pad, 0, pad, pad))
        bar.pack(fill="x")
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="Exit", command=self.quit).pack(side="right", padx=(int(6 * s), 0))
        ttk.Button(bar, text="Select", command=self.choose).pack(side="right", padx=(int(6 * s), 0))
        ttk.Button(bar, text="Refresh", command=self.populate).pack(side="right")
        ttk.Button(bar, text="Hide/Show overlay", command=lambda: self.overlay.toggle_hidden()).pack(
            side="right", padx=(0, int(18 * s)))
        ttk.Button(bar, text="Click-through on/off",
                   command=lambda: self.overlay.set_click_through(not self.overlay.click_through)).pack(
            side="right", padx=(0, int(6 * s)))

        self.overlay = Overlay(self)
        root.bind_all("<MouseWheel>", self.on_wheel)

        self.hotkeys = queue.Queue()
        threading.Thread(target=hotkey_thread, args=(self.hotkeys,), daemon=True).start()
        root.after(50, self.poll_hotkeys)
        root.after(1000, self.watch_source)

        self.populate()

    # ---- picker
    def populate(self):
        self.tree.delete(*self.tree.get_children())
        for hwnd, title, app in list_windows():
            self.tree.insert("", "end", iid=str(hwnd), values=(title, app))
        kids = self.tree.get_children()
        if kids:
            self.tree.selection_set(kids[0])
            self.tree.focus(kids[0])
        self.tree.focus_set()

    def choose(self):
        sel = self.tree.selection()
        if sel:
            self.select_area(int(sel[0]))

    def show_picker(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.populate()

    def set_status(self, text):
        self.status.configure(text=text)

    # ---- area selection
    def wait(self, ms):
        v = tk.IntVar()
        self.root.after(ms, v.set, 1)
        self.root.wait_variable(v)

    def select_area(self, hwnd):
        if self.busy:
            return
        if not hwnd or not IsWindow(hwnd):
            self.show_picker()
            return
        self.busy = True
        result = None
        frame = None
        try:
            self.overlay.withdraw()
            if IsIconic(hwnd):
                ShowWindow(hwnd, SW_RESTORE)
            SetForegroundWindow(hwnd)
            self.root.withdraw()
            self.wait(450)

            frame = intersect(frame_bounds(hwnd), virtual_screen())
            if frame[2] < 20 or frame[3] < 20:
                message_box("That window is not visible on screen. Restore it and try again.")
            else:
                bright, dim = capture_screen(*frame)
                result = RegionSelector(self.root, frame, bright, dim, self.scale).run()
        finally:
            self.busy = False

        if result:
            sel = (frame[0] + result[0], frame[1] + result[1], result[2], result[3])
            if self.overlay.set_source(hwnd, sel):
                self.root.title("Always On Top (Python) - " + get_title(hwnd))
                self.set_status("Showing: " + get_title(hwnd))
                self.root.iconify()
                return
            message_box("Could not mirror that window. Try another one.")
            self.show_picker()
        elif self.overlay.source:
            self.overlay.show()
            self.root.iconify()
        else:
            self.show_picker()

    # ---- background tasks
    def on_wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        if w is self.overlay.canvas or w is self.overlay.win:
            self.overlay.on_wheel(e)

    def poll_hotkeys(self):
        try:
            while True:
                kind, val = self.hotkeys.get_nowait()
                if kind == "registered" and not val:
                    self.set_status("Hotkeys Ctrl+Alt+T / Ctrl+Alt+H are taken by another app "
                                    "(is the other AlwaysOnTop running?).")
                elif kind == "hotkey" and val == HK_CLICK:
                    self.overlay.set_click_through(not self.overlay.click_through)
                elif kind == "hotkey" and val == HK_HIDE:
                    self.overlay.toggle_hidden()
        except queue.Empty:
            pass
        self.root.after(50, self.poll_hotkeys)

    def watch_source(self):
        src = self.overlay.source
        if src and not self.busy and not IsWindow(src):
            self.overlay.clear_source()
            self.set_status("The source window was closed. Pick another one.")
            self.show_picker()
        self.root.after(1000, self.watch_source)

    def quit(self):
        self.overlay.unregister()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    try:
        App().run()
    except Exception:
        message_box("Always On Top crashed:\n\n" + traceback.format_exc())


if __name__ == "__main__":
    main()
