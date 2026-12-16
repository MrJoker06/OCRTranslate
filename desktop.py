"""Windows desktop interface for the offline OCR and translation engine."""

import argparse
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from contextlib import closing
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.font import Font

from languages import CODES_BY_NAME, LANGUAGES
from ocr_translate import bundled_assets, frozen_profile
from translation_engine import DesktopPipeline, EngineBar, EngineChoice, settings_file
from screen_selection import capture_region

BACKGROUND = "#eef2f6"
PANEL = "#ffffff"
INK = "#182538"
MUTED = "#486078"
ACCENT = "#1c5b88"
INPUT_HINT = "可输入或粘贴文字，也可以框选屏幕。文件请在文档模式打开。"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


class Desktop:
    def __init__(self, root, assets, profile, *, dialogs=True, mount=None, model_lock=None):
        self.mount = mount if mount is not None else root
        self.model_lock = model_lock if model_lock is not None else threading.Lock()
        self.root = root
        self.pipeline = DesktopPipeline(assets, profile)
        self.input_path = None
        self.input_image = None
        self.events = queue.SimpleQueue()
        self.cancel = threading.Event()
        self.busy = False
        self.selecting = False
        self.close_requested = False
        self.dialogs = dialogs
        self.error = None

        self.source = tk.StringVar(value=LANGUAGES["en"])
        self.target = tk.StringVar(value=LANGUAGES["zh"])
        self.translate = tk.BooleanVar(value=True)
        self.path_text = tk.StringVar(value=INPUT_HINT)
        self.route = tk.StringVar()
        self.status = tk.StringVar(value="就绪")
        self._layout(profile)
        self.update_route()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def _layout(self, profile):
        root = self.root
        root.title("离线 OCR 与翻译")
        root.geometry("1120x720")
        root.minsize(800, 560)
        root.configure(background=BACKGROUND)

        family = "Microsoft YaHei UI" if os.name == "nt" else "Noto Sans CJK SC"
        self.body_font = Font(root=root, family=family, size=10)
        self.title_font = Font(root=root, family=family, size=20, weight="bold")
        self.heading_font = Font(root=root, family=family, size=11, weight="bold")
        root.option_add("*TCombobox*Listbox.font", self.body_font)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=self.body_font, foreground=INK, background=BACKGROUND)
        style.configure("TButton", padding=(10, 6), background=PANEL, bordercolor="#c8d3de")
        style.map("TButton", background=[("active", "#e0edf7"), ("disabled", BACKGROUND)])
        style.configure("Run.TButton", padding=(18, 7), background=ACCENT,
                        foreground=PANEL, font=self.heading_font, bordercolor=ACCENT)
        style.map("Run.TButton", background=[("active", "#174c73"), ("disabled", "#a8b7c5")],
                  foreground=[("disabled", PANEL)])
        style.configure("TCombobox", padding=(6, 5))
        style.map("TCombobox", fieldbackground=[("readonly", PANEL), ("disabled", BACKGROUND)])
        style.configure("TCheckbutton", padding=(6, 4))
        style.configure("TProgressbar", background=ACCENT, troughcolor="#dbe6ef", thickness=4)

        layout = ttk.Frame(self.mount, padding=(24, 20, 24, 18))
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(5, weight=1)

        title = ttk.Frame(layout)
        title.grid(row=0, column=0, sticky="ew", pady=(0, 15))
        ttk.Label(title, text="离线 OCR 与翻译", font=self.title_font).pack(side="left")
        ttk.Label(title, text=f"本地 CPU  ·  {profile} GB 配置", foreground=MUTED).pack(side="right")

        self._notice_bar(layout)

        source_bar = ttk.Frame(layout)
        source_bar.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self.screen_button = ttk.Button(source_bar, text="框选屏幕…", command=self.select_screen)
        self.screen_button.pack(side="left", padx=(8, 0))
        self.clear_button = ttk.Button(source_bar, text="清除", command=self.clear)
        self.clear_button.pack(side="left", padx=(8, 12))
        ttk.Label(source_bar, textvariable=self.path_text, foreground=MUTED, width=38,
                  anchor="w").pack(side="left", fill="x", expand=True)

        toolbar = ttk.Frame(layout)
        toolbar.grid(row=3, column=0, sticky="ew")
        choices = tuple(LANGUAGES.values())
        ttk.Label(toolbar, text="源语言").pack(side="left", padx=(0, 5))
        self.source_box = ttk.Combobox(toolbar, state="readonly", values=choices, width=9,
                                       textvariable=self.source)
        self.source_box.pack(side="left")
        self.swap_button = ttk.Button(toolbar, text="⇄", width=3, command=self.swap)
        self.swap_button.pack(side="left", padx=8)
        ttk.Label(toolbar, text="目标语言").pack(side="left", padx=(0, 5))
        self.target_box = ttk.Combobox(toolbar, state="readonly", values=choices, width=9,
                                       textvariable=self.target)
        self.target_box.pack(side="left")
        self.switch = ttk.Checkbutton(toolbar, text="启用翻译", variable=self.translate,
                                      command=self.language_changed)
        self.switch.pack(side="left", padx=(10, 0))
        self.run_button = ttk.Button(toolbar, text="开始处理", style="Run.TButton", command=self.start)
        self.run_button.pack(side="right")

        for box in (self.source_box, self.target_box):
            box.bind("<<ComboboxSelected>>", self.language_changed)

        ttk.Label(layout, textvariable=self.route, foreground=MUTED).grid(
            row=4, column=0, sticky="w", pady=(7, 8),
        )
        panes = ttk.Frame(layout)
        panes.grid(row=5, column=0, sticky="nsew")
        panes.columnconfigure((0, 1), weight=1, uniform="panes")
        panes.rowconfigure(0, weight=1)

        self.left = self._pane(panes, 0, "原文 / 文字输入", editable=True)
        self.right = self._pane(panes, 1, "译文", editable=False)
        self.left.edit_modified(False)
        self.left.bind("<<Modified>>", self.text_changed)

        footer = ttk.Frame(layout)
        footer.grid(row=6, column=0, sticky="ew", pady=(11, 0))
        ttk.Label(footer, textvariable=self.status, foreground=MUTED).pack(side="left")
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=85)
        self.save_button = ttk.Button(footer, text="保存结果…", command=self.save, state="disabled")
        self.save_button.pack(side="right")
        self.stop_button = ttk.Button(footer, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="right", padx=(0, 8))
        root.bind("<Control-Shift-S>", self.select_screen)
        root.bind("<Control-Return>", self.start)

    def _notice_bar(self, parent):
        background = "#e0edf7"
        normal_padding = parent.cget("padding")
        bar = tk.Frame(parent, bg=background, padx=12, pady=8)
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        bar.columnconfigure(1, weight=1)
        label = tk.Label(bar, text="使用提示", font=self.heading_font, bg=background, fg=ACCENT,
                         padx=0, pady=0, borderwidth=0)
        label.grid(row=0, column=0, padx=(0, 12))
        text = tk.Text(bar, font=self.body_font, bg=background, fg=INK, width=1, height=1,
                       wrap="char", borderwidth=0, highlightthickness=0, state="disabled")
        text.grid(row=0, column=1, sticky="ew")
        scroll = ttk.Scrollbar(bar, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)

        def fit(_event=None):
            if text.winfo_width() <= 1 or not bar.winfo_manager():
                return
            # Keep both editors usable in short windows with large system fonts.
            compact = parent.winfo_height() < 21 * self.body_font.metrics("linespace")
            parent.configure(padding=(24, 4) if compact else normal_padding)
            bar.configure(pady=4 if compact else 8)
            limit = 1 if compact else 3
            lines = text.count("1.0", "end", "displaylines")[0]
            text.configure(height=min(limit, lines))
            label.grid_configure(sticky="w" if compact else "nw")
            if lines > limit:
                scroll.grid(row=0, column=2, sticky="ns", padx=(8, 0))
            else:
                scroll.grid_remove()

        def refresh(event=None):
            if event is not None and event.widget is not self.root:
                return
            try:
                value = (APP_DIR / "使用提示.txt").read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                value = ""
            if not value:
                bar.grid_remove()
                parent.configure(padding=normal_padding)
                return
            bar.grid()
            if value != text.get("1.0", "end-1c"):
                self._replace(text, value)
                text.yview_moveto(0)
            fit()

        parent.bind("<Configure>", fit)
        text.bind("<Configure>", fit)
        self.root.bind("<FocusIn>", refresh, add="+")
        refresh()

    def _pane(self, parent, column, label, editable):
        frame = tk.Frame(parent, background=PANEL, highlightthickness=1, highlightbackground="#d1dce6")
        frame.grid(row=0, column=column, sticky="nsew", padx=(0, 7) if column == 0 else (7, 0))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        heading = tk.Frame(frame, background=PANEL, padx=13, pady=6)
        heading.grid(row=0, column=0, columnspan=2, sticky="ew")
        tk.Label(heading, text=label, font=self.heading_font, fg=INK, bg=PANEL).pack(side="left")
        box = tk.Text(frame, font=self.body_font, fg=INK, bg=PANEL, wrap="word", width=16, height=9,
                      padx=13, pady=8, borderwidth=0, highlightthickness=0, undo=editable,
                      insertbackground=INK, selectbackground="#d5eafa", selectforeground=INK)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=scroll.set, state="normal" if editable else "disabled")
        box.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        scroll.grid(row=1, column=1, sticky="ns", pady=(0, 8), padx=(2, 5))
        ttk.Button(heading, text="复制", command=lambda: self.copy(box)).pack(side="right")
        return box

    def update_route(self, _event=None):
        use_translation = self.translate.get()
        self.target_box.configure(state="readonly" if use_translation and not self.busy else "disabled")
        self.swap_button.configure(state="normal" if use_translation and not self.busy else "disabled")
        source = CODES_BY_NAME[self.source.get()]
        target = CODES_BY_NAME[self.target.get()]
        if not use_translation:
            self.route.set(f"OCR 语言  {LANGUAGES[source]}  ·  仅提取原文")
        elif source == target:
            self.route.set("请选择不同的源语言和目标语言。")
        else:
            self.route.set(f"{LANGUAGES[source]} → {LANGUAGES[target]}  ·  直译")

    def language_changed(self, _event=None):
        self._replace(self.right, "")
        self.save_button.configure(state="disabled")
        self.update_route()

    def text_changed(self, _event=None):
        if not self.left.edit_modified():
            return
        self.left.edit_modified(False)
        if not self.busy and self.input_path is None and self.input_image is None:
            self._replace(self.right, "")
            self.save_button.configure(state="disabled")
            self.status.set("就绪")

    def swap(self):
        first, second = self.source.get(), self.target.get()
        self.source.set(second)
        self.target.set(first)
        self.language_changed()

    def open_file(self, _event=None):
        if self.busy or self.selecting:
            return
        value = filedialog.askopenfilename(
            parent=self.root,
            filetypes=[("图片、PDF 和文字", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.pdf *.txt *.md"),
                       ("所有文件", "*.*")],
        )
        if value:
            self.clear()
            self.input_path = Path(value)
            name = self.input_path.name
            self.path_text.set(name if len(name) <= 62 else name[:59] + "…")
            self.left.configure(state="disabled", undo=False)

    def select_screen(self, _event=None):
        if self.busy or self.selecting:
            return "break"
        if self.translate.get() and self.source.get() == self.target.get():
            self.status.set("请选择不同的源语言和目标语言。")
            return "break"
        self.selecting = True
        was_maximized = self.root.state() == "zoomed"
        self.root.withdraw()

        def complete(image, error):
            self.selecting = False
            self.root.deiconify()
            if was_maximized:
                self.root.state("zoomed")
            self.root.lift()
            if error:
                self.status.set("截图失败")
                if self.dialogs:
                    messagebox.showerror("截图失败", str(error), parent=self.root)
            elif image is None:
                self.status.set("已取消截图")
            else:
                self.process_selection(image)

        # Let the window manager remove the main window before taking the snapshot.
        self.root.after(150, lambda: capture_region(self.root, complete))
        return "break"

    def process_selection(self, image):
        self.clear()
        self.input_image = image
        self.path_text.set(f"屏幕选区 · {image.width} × {image.height} 像素")
        self.left.configure(state="disabled", undo=False)
        self.start()

    def clear(self):
        if self.busy:
            return
        self.input_path = None
        if self.input_image is not None:
            self.input_image.close()
            self.input_image = None
        self.left.configure(undo=True)
        self._replace(self.left, "", editable=True)
        self._replace(self.right, "")
        self.path_text.set(INPUT_HINT)
        self.save_button.configure(state="disabled")
        self.status.set("就绪")
        self.left.focus_set()

    @staticmethod
    def _replace(box, text, *, editable=False):
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.edit_reset()
        box.configure(state="normal" if editable else "disabled")

    @staticmethod
    def _append(box, text):
        if not text:
            return
        previous_state = box.cget("state")
        box.configure(state="normal")
        if box.index("end-1c") != "1.0":
            box.insert("end", "\n\n")
        box.insert("end", text)
        box.configure(state=previous_state)

    def start(self, _event=None):
        if self.busy or self.selecting:
            return
        text = self.left.get("1.0", "end-1c")
        graphical_input = self.input_path is not None or self.input_image is not None
        source, target = CODES_BY_NAME[self.source.get()], CODES_BY_NAME[self.target.get()]
        do_translate = self.translate.get()
        if do_translate and source == target:
            self.status.set("请选择不同的源语言和目标语言。")
            return
        if not graphical_input and not text.strip():
            self.status.set("请输入或粘贴原文，也可以框选屏幕。")
            return

        self.busy = True
        self.cancel.clear()
        self.error = None
        self.page_count = 0
        if graphical_input:
            self._replace(self.left, "")
        self.left.configure(state="disabled")
        self._replace(self.right, "")
        for widget in (self.screen_button, self.clear_button, self.switch, self.run_button,
                       self.save_button, self.source_box):
            widget.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.update_route()
        self.progress.pack(side="left", padx=12)
        self.progress.start(12)
        self.status.set("正在处理…")
        worker = threading.Thread(
            target=self._work,
            args=(self.input_path, self.input_image, text, source, target, do_translate),
            daemon=True,
        )
        worker.start()
        self.root.after(50, self._poll)

    def _work(self, path, image, text, source, target, do_translate):
        with self.model_lock:
            self._work_serial(path, image, text, source, target, do_translate)

    def _work_serial(self, path, image, text, source, target, do_translate):
        direction = f"{source}-{target}"
        try:
            if path:
                with closing(self.pipeline.process(path, direction, not do_translate, source)) as pages:
                    while not self.cancel.is_set():
                        page = next(pages, None)
                        if page is None:
                            break
                        if not self.cancel.is_set():
                            self.events.put(("page", page))
            elif image is not None:
                page = self.pipeline.process_image(image, direction, True, source, screen_selection=True)
                if not self.cancel.is_set():
                    # Keep the recognized text even if optional translation fails.
                    self.events.put(("page", page))
                    if do_translate and page["text"].strip():
                        translated = self.pipeline.translate(page["text"], direction)
                        if not self.cancel.is_set():
                            self.events.put(("screen_translation", translated))
            else:
                page = self.pipeline.process_text(text, direction, not do_translate)
                if not self.cancel.is_set():
                    self.events.put(("page", page))
        except Exception as error:
            self.events.put(("error", str(error)))
        finally:
            self.events.put(("done", self.cancel.is_set()))

    def _poll(self):
        while True:
            try:
                result, value = self.events.get_nowait()
            except queue.Empty:
                self.root.after(50, self._poll)
                return
            if result == "page":
                self.page_count += 1
                prefix = f"第 {value['page']} 页\n" if self.input_path and self.input_path.suffix.lower() == ".pdf" else ""
                if self.input_path is not None or self.input_image is not None:
                    self._append(self.left, prefix + value["text"])
                if value["translation"]:
                    self._append(self.right, prefix + value["translation"])
                self.status.set(f"已处理 {self.page_count} 页")
            elif result == "screen_translation":
                self._append(self.right, value)
            elif result == "error":
                self.error = value
            else:
                self._finish(cancelled=value)
                return


    def _finish(self, cancelled):
        self.progress.stop()
        self.progress.pack_forget()
        self.busy = False
        if self.close_requested:
            self.root.destroy()
            return
        self.stop_button.configure(state="disabled")
        self.source_box.configure(state="readonly")
        for widget in (self.screen_button, self.clear_button, self.switch, self.run_button):
            widget.configure(state="normal")
        has_screen_text = self.input_image is not None and self.left.get("1.0", "end-1c").strip()
        if has_screen_text:
            # A usable screen result is now editable text, not a pending image.
            self.input_image.close()
            self.input_image = None
            self.left.configure(undo=True)
            self.left.edit_reset()
            self.left.edit_modified(False)
        if self.input_path is None and self.input_image is None:
            self.left.configure(state="normal")
        empty_capture = self.input_image is not None and not has_screen_text
        self.save_button.configure(state="normal" if self.page_count and not empty_capture else "disabled")
        self.update_route()
        if self.error:
            self.status.set("处理失败")
            if self.dialogs:
                messagebox.showerror("处理失败", self.error, parent=self.root)
        elif cancelled:
            self.status.set("已停止，保留已完成的内容")
        else:
            self.status.set("选区内未识别到文字" if empty_capture else "处理完成")

    def stop(self):
        self.cancel.set()
        self.stop_button.configure(state="disabled")
        self.status.set("正在停止当前任务…")

    def close(self):
        if self.busy:
            self.close_requested = True
            self.stop()
        else:
            self.root.destroy()

    def copy(self, box):
        text = box.get("1.0", "end-1c")
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status.set("已复制")

    def save(self):
        name = filedialog.asksaveasfilename(parent=self.root, defaultextension=".txt",
                                            filetypes=[("UTF-8 文本", "*.txt")])
        if not name:
            return
        source = self.left.get("1.0", "end-1c")
        translation = self.right.get("1.0", "end-1c")
        destination = Path(name)
        try:
            if self.input_path and destination.resolve() == self.input_path.resolve():
                raise ValueError("请选择另一个文件名，保留输入文件。")
            result = f"原文\n{source}\n\n译文\n{translation}\n" if translation else source + "\n"
            destination.write_text(result, encoding="utf-8")
        except (OSError, ValueError) as error:
            messagebox.showerror("保存失败", str(error), parent=self.root)
        else:
            self.status.set("已保存")


def self_test(app, output, selection_path=None):
    """Exercise widgets and the GUI task queue using a real offline model."""
    app.root.withdraw()
    app.source.set(LANGUAGES["ja"])
    app.target.set(LANGUAGES["zh"])
    app.update_route()
    assert app.route.get() == "日语 → 简体中文  ·  直译"
    app.translate.set(False)
    app.update_route()
    assert str(app.target_box.cget("state")) == "disabled"
    app.left.insert("1.0", "ファイルが保存されました。")
    app.start()
    wait_until_idle(app)
    assert not app.right.get("1.0", "end-1c")
    app.translate.set(True)
    app.update_route()
    app.start()
    wait_until_idle(app)
    result = app.right.get("1.0", "end-1c")
    assert "保存" in result
    checks = {"translation": result, "route": app.route.get()}
    if selection_path is not None:
        from PIL import Image

        image_calls, text_calls = [], []
        process_image, process_text = app.pipeline.process_image, app.pipeline.process_text

        def count_image(*args, **kwargs):
            assert kwargs.get("screen_selection") is True
            image_calls.append(1)
            return process_image(*args, **kwargs)

        def record_text(*args):
            text_calls.append(args[0])
            return process_text(*args)

        app.pipeline.process_image = count_image
        app.pipeline.process_text = record_text
        with Image.open(selection_path) as image:
            app.process_selection(image.convert("RGB"))
        wait_until_idle(app)
        assert "ファイル" in app.left.get("1.0", "end-1c")
        assert app.right.get("1.0", "end-1c")
        assert str(app.left.cget("state")) == "normal" and app.input_image is None
        assert len(image_calls) == 1 and not text_calls
        captured = app.left.get("1.0", "end-1c")
        app.run_button.invoke()
        wait_until_idle(app)
        assert len(image_calls) == 1 and text_calls == [captured]
        edited = "ファイルが保存されました。 METIS_SCREEN_EDIT_482951"
        app.left.delete("1.0", "end")
        app.left.insert("1.0", edited)
        app.root.update()
        assert not app.right.get("1.0", "end-1c")
        app.run_button.invoke()
        wait_until_idle(app)
        assert len(image_calls) == 1 and text_calls == [captured, edited]
        assert app.left.get("1.0", "end-1c") == edited
        checks["screen_selection_ocr_calls"] = len(image_calls)
        checks["screen_selection_edited_text_translated"] = True
        checks["selection_translation"] = app.right.get("1.0", "end-1c")
        assert "保存" in checks["selection_translation"]
        app.clear()
        assert app.input_image is None
    output.write_text(json.dumps(checks, ensure_ascii=False), encoding="utf-8")


def wait_until_idle(app):
    deadline = time.monotonic() + 120
    while app.busy and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.02)
    if app.busy:
        raise TimeoutError("GUI smoke test timed out.")
    if app.error:
        raise RuntimeError(app.error)


def create_workspaces(root, assets, profile, *, dialogs=True, settings=None, runtime=None):
    from document_pane import DocumentPane

    notebook = ttk.Notebook(root)
    basic_frame, doc_frame = ttk.Frame(notebook), ttk.Frame(notebook)
    notebook.add(basic_frame, text="基础模式")
    notebook.add(doc_frame, text="文档模式")
    lock = threading.Lock()
    basic = Desktop(root, assets, profile, dialogs=dialogs, mount=basic_frame, model_lock=lock)
    documents = DocumentPane(doc_frame, root, basic.pipeline, lock)
    default_runtime = APP_DIR / "tools" / "llama-cpu"
    manager = EngineChoice(runtime or default_runtime, settings=settings, threads=basic.pipeline.threads)
    basic.pipeline.choice = manager
    def refresh_outputs():
        basic.language_changed()
        documents._changed_language(None)
    basic.engine_bar = EngineBar(root, manager, lambda: basic.busy or basic.selecting or documents.busy, refresh_outputs)
    notebook.pack(fill="both", expand=True)

    def active_document():
        return notebook.select() == str(doc_frame)

    def open_active(event):
        notebook.select(doc_frame)
        return documents.open_file(event)

    def run_active(event):
        if active_document():
            return documents.translate(event)
        basic.start(event)
        return "break"

    def screen_active(event):
        if not active_document():
            basic.select_screen(event)
        return "break"

    def close():
        if basic.selecting:
            return
        if basic.busy:
            basic.stop()
        if basic.busy or documents.busy:
            if not getattr(close, "waiting", False):
                close.waiting = True
                def finish_close():
                    if basic.busy or documents.busy:
                        root.after(50, finish_close)
                    else:
                        documents.close()
                        manager.close()
                        root.destroy()
                root.after(50, finish_close)
            return
        documents.close()
        manager.close()
        root.destroy()

    root.bind("<Control-o>", open_active)
    root.bind("<Control-Return>", run_active)
    root.bind("<Control-Shift-S>", screen_active)
    root.protocol("WM_DELETE_WINDOW", close)
    return basic, documents, notebook


def main():
    # Native libraries that log to standard streams expect usable file objects on pythonw.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=bundled_assets())
    parser.add_argument("--profile", choices=("4", "8", "2"), default="4")
    parser.add_argument("--self-test", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--self-test-image", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--document-self-test", type=Path, nargs=2, metavar=("FIXTURES", "RESULT"), help=argparse.SUPPRESS)
    parser.add_argument("--engine-self-test", type=Path, nargs=2, metavar=("GGUF", "RESULT"), help=argparse.SUPPRESS)
    parser.add_argument("--engine-runtime", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not getattr(sys, "frozen", False):
        import ctypes

        set_awareness = getattr(ctypes.windll.user32, "SetProcessDpiAwarenessContext", None)
        if set_awareness is not None and not set_awareness(ctypes.c_void_p(-4)):
            set_awareness(ctypes.c_void_p(-3))
    root = tk.Tk()
    testing = bool(args.self_test or args.document_self_test or args.engine_self_test)
    app, documents, notebook = create_workspaces(root, args.assets, frozen_profile() or args.profile,
                                                 dialogs=not testing, settings=None if testing else settings_file(),
                                                 runtime=args.engine_runtime if testing else None)
    if args.self_test:
        try:
            self_test(app, args.self_test, args.self_test_image)
        finally:
            documents.close()
            root.destroy()
    elif args.document_self_test:
        from document_self_test import document_self_test
        fixtures, result = args.document_self_test
        try:
            document_self_test(root, app, documents, notebook, fixtures, result)
        except Exception as exc:
            result.write_text(json.dumps({"error": str(exc)}, ensure_ascii=False), encoding="utf-8")
            raise
        finally:
            documents.close()
            root.destroy()
    elif args.engine_self_test:
        from engine_self_test import engine_self_test
        model, result = args.engine_self_test
        try:
            engine_self_test(root, app, documents, notebook, model, result)
        except Exception as exc:
            result.write_text(json.dumps({"error": str(exc)}, ensure_ascii=False), encoding="utf-8")
            raise
        finally:
            documents.close()
            app.pipeline.choice.close()
            root.destroy()
    else:
        root.mainloop()


if __name__ == "__main__":
    main()
