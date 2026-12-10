"""Select a rectangle from a frozen desktop image."""

import os
import tkinter as tk

from PIL import ImageGrab, ImageTk


def capture_region(root, done):
    """Call done with the selected image, or with None if the user cancels."""
    snapshot = None
    picker = None
    try:
        windows = os.name == "nt"
        snapshot = ImageGrab.grab(all_screens=windows, include_layered_windows=windows)
        picker = RegionPicker(root, snapshot, done)
        picker.show()
    except (OSError, RuntimeError, tk.TclError) as error:
        if picker is not None:
            picker.window.destroy()
        if snapshot is not None:
            snapshot.close()
        done(None, error)


def position_on_windows_desktop(window, width, height):
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    metrics = user32.GetSystemMetrics
    left, top = metrics(76), metrics(77)  # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
    if (metrics(78), metrics(79)) != (width, height):  # SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN
        raise RuntimeError("显示器布局已变化，或屏幕缩放坐标不一致。请重新打开工具后再截图。")

    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    hwnd = get_ancestor(window.winfo_id(), 2)  # GA_ROOT gives the Tk wrapper HWND.
    set_window_pos = user32.SetWindowPos
    set_window_pos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, wintypes.UINT)
    set_window_pos.restype = wintypes.BOOL
    if not set_window_pos(hwnd, wintypes.HWND(-1), left, top, width, height, 0x0010):
        raise ctypes.WinError(ctypes.get_last_error())


class RegionPicker:
    def __init__(self, root, snapshot, done):
        self.root = root
        self.snapshot = snapshot
        self.done = done
        self.origin = None
        self.window = tk.Toplevel(root)
        self.window.withdraw()

    def show(self):
        width, height = self.snapshot.size
        window = self.window
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.geometry(f"{width}x{height}+0+0")
        self.canvas = tk.Canvas(window, cursor="crosshair", borderwidth=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.photo = ImageTk.PhotoImage(self.snapshot, master=window)
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.shades = [self.canvas.create_rectangle(0, 0, width, height, outline="", fill="black",
                                                     stipple="gray50") for _ in range(4)]
        for shade in self.shades[1:]:
            self.canvas.itemconfigure(shade, state="hidden")
        self.outline = self.canvas.create_rectangle(0, 0, 0, 0, outline="#69dcff", width=2, state="hidden")
        self.hint_background = self.canvas.create_rectangle(0, 0, 0, 0, fill="#173047", outline="",
                                                             tags="hint")
        self.hint_text = self.canvas.create_text(0, 0, text="拖动选择区域　Esc / 右键取消", fill="white",
                                                 anchor="nw", tags="hint")
        _, _, right, bottom = self.canvas.bbox(self.hint_text)
        self.hint_size = (right + 24, bottom + 14)

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        window.bind("<Escape>", self._cancel)
        window.bind("<Button-3>", self._cancel)
        window.protocol("WM_DELETE_WINDOW", self._cancel)
        window.deiconify()
        window.update_idletasks()
        if os.name == "nt":
            position_on_windows_desktop(window, width, height)
        window.update_idletasks()
        self._show_hint()
        window.grab_set()
        window.focus_force()

    def _show_hint(self):
        x, y = self.window.winfo_pointerxy()
        x -= self.canvas.winfo_rootx()
        y -= self.canvas.winfo_rooty()
        width, height = self.snapshot.size
        hint_width, hint_height = self.hint_size
        left = max(0, min(x + 14, width - hint_width))
        top = max(0, min(y + 18, height - hint_height))
        self.canvas.coords(self.hint_background, left, top, left + hint_width, top + hint_height)
        self.canvas.coords(self.hint_text, left + 12, top + 7)
        self.canvas.itemconfigure("hint", state="normal")

    def _bounds(self, event):
        width, height = self.snapshot.size
        x0, y0 = self.origin
        x1, y1 = max(0, min(width, event.x)), max(0, min(height, event.y))
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    def _press(self, event):
        width, height = self.snapshot.size
        self.origin = (max(0, min(width, event.x)), max(0, min(height, event.y)))
        self.canvas.itemconfigure("hint", state="hidden")
        self._drag(event)

    def _drag(self, event):
        if self.origin is None:
            return
        left, top, right, bottom = self._bounds(event)
        width, height = self.snapshot.size
        masks = ((0, 0, width, top), (0, top, left, bottom),
                 (right, top, width, bottom), (0, bottom, width, height))
        for shade, bounds in zip(self.shades, masks):
            self.canvas.coords(shade, *bounds)
            self.canvas.itemconfigure(shade, state="normal")
        self.canvas.coords(self.outline, left, top, right, bottom)
        self.canvas.itemconfigure(self.outline, state="normal")

    def _release(self, event):
        if self.origin is None:
            return
        left, top, right, bottom = self._bounds(event)
        self.origin = None
        if right - left < 4 or bottom - top < 4:
            self.canvas.coords(self.shades[0], 0, 0, *self.snapshot.size)
            for item in [*self.shades[1:], self.outline]:
                self.canvas.itemconfigure(item, state="hidden")
            self._show_hint()
            return
        self._finish(self.snapshot.crop((left, top, right, bottom)))

    def _cancel(self, _event=None):
        self._finish(None)

    def _finish(self, image):
        self.window.destroy()
        self.photo = None
        self.snapshot.close()
        self.done(image, None)
