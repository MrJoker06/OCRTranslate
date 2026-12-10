import math
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk
from document_preview import DOCUMENT_SUFFIXES, open_preview
from languages import CODES_BY_NAME, LANGUAGES


class DocumentPane:
    def __init__(self, parent, root, pipeline, lock):
        self.root, self.pipeline, self.lock = root, pipeline, lock
        self.document = self.page = self.photo = self.path = None
        self.index, self.states, self.busy, self.error = 0, {}, False, None
        self.selections = {}
        self.zoom, self.fit_mode = 1.0, True
        self.zoom_value = tk.DoubleVar(value=100)
        self.zoom_label = tk.StringVar(value="适合窗口")
        self._zoom_sync = False
        self._tile_event = self._tile_key = self._tile_id = None
        self.origin = (8, 8)
        self.scaled = self.content = (1, 1)
        self.extracted = {}
        self.source = tk.StringVar(value=LANGUAGES["en"])
        self.target = tk.StringVar(value=LANGUAGES["zh"])
        self.status = tk.StringVar(value="离线工作区。Word 和 PowerPoint 显示简化预览。")
        self.counter = tk.StringVar(value="–")
        self.name = tk.StringVar(value="未导入文档")
        p = ttk.Frame(parent, padding=12)
        p.pack(fill="both", expand=True)
        p.columnconfigure(0, weight=1)
        p.rowconfigure(2, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.pick = ttk.Button(top, text="打开文档…", command=self.open_file)
        self.pick.pack(side="left")
        ttk.Label(top, textvariable=self.name).pack(side="left", padx=10)
        tools = ttk.Frame(p)
        tools.grid(row=1, column=0, sticky="ew")
        self.languages = []
        for title, state in (("源语言", self.source), ("目标语言", self.target)):
            ttk.Label(tools, text=title).pack(side="left", padx=(0, 5))
            box = ttk.Combobox(tools, state="readonly", textvariable=state, values=tuple(LANGUAGES.values()), width=9)
            box.pack(side="left", padx=(0, 10))
            box.bind("<<ComboboxSelected>>", self._changed_language)
            self.languages.append(box)
        self.extract_button = ttk.Button(tools, text="提取当前页", command=self.extract)
        self.extract_button.pack(side="left", padx=5)
        self.translate_button = ttk.Button(tools, text="翻译当前原文", style="Run.TButton", command=self.translate)
        self.translate_button.pack(side="left")
        panes = ttk.Panedwindow(p, orient="horizontal")
        panes.grid(row=2, column=0, sticky="nsew", pady=7)
        preview, editor = ttk.Frame(panes, padding=(0, 0, 7, 0)), ttk.Frame(panes, padding=(7, 0, 0, 0))
        panes.add(preview, weight=1)
        panes.add(editor, weight=1)
        preview.columnconfigure(0, weight=1)
        preview.rowconfigure(2, weight=1)
        nav = ttk.Frame(preview)
        nav.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.prev = ttk.Button(nav, text="上一页", command=lambda: self.navigate(-1))
        self.next = ttk.Button(nav, text="下一页", command=lambda: self.navigate(1))
        self.prev.pack(side="left")
        ttk.Label(nav, textvariable=self.counter, width=13, anchor="center").pack(side="left")
        self.next.pack(side="left")
        self.crop_button = ttk.Button(nav, text="识别框选区", command=lambda: self.extract(crop=True))
        self.crop_button.pack(side="right")
        zoom_bar = ttk.Frame(preview)
        zoom_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 5))
        self.fit_button = ttk.Button(zoom_bar, text="适合窗口", command=self.fit)
        self.fit_button.pack(side="left")
        self.zoom_scale = ttk.Scale(zoom_bar, orient="horizontal", from_=25, to=400,
                                    variable=self.zoom_value, command=self._slider)
        self.zoom_scale.pack(side="left", fill="x", expand=True, padx=9)
        ttk.Label(zoom_bar, textvariable=self.zoom_label, width=14, anchor="e").pack(side="right")
        self.canvas = tk.Canvas(preview, bg="#dbe4ed", width=360, height=280,
                                highlightthickness=0, borderwidth=0, takefocus=True)
        self.canvas.grid(row=2, column=0, sticky="nsew")
        for axis, orientation, row, col, sticky in (("y", "vertical", 2, 1, "ns"), ("x", "horizontal", 3, 0, "ew")):
            bar = ttk.Scrollbar(preview, orient=orientation, command=getattr(self.canvas, axis+"view"))
            bar.grid(row=row, column=col, sticky=sticky)
            def on_scroll(first, last, sb=bar):
                sb.set(first, last)
                self._queue_tile()
            self.canvas.configure(**{axis+"scrollcommand": on_scroll})
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Control-MouseWheel>", self._wheel_zoom)
        self.canvas.bind("<Shift-MouseWheel>", self._wheel_horizontal)
        self.canvas.bind("<Control-plus>", lambda e: self._key_zoom(1))
        self.canvas.bind("<Control-equal>", lambda e: self._key_zoom(1))
        self.canvas.bind("<Control-minus>", lambda e: self._key_zoom(-1))
        self.canvas.bind("<Control-Key-0>", lambda e: self.fit())
        self.canvas.bind("<Configure>", lambda e: self._draw() if self.page is not None else None)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.anchor = self.crop = None
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure((0, 1), weight=1)
        self.original = self._text(editor, 0, "提取原文（可编辑）", True)
        self.translated = self._text(editor, 1, "译文", False)
        self.original.bind("<<Modified>>", self._edited)
        ttk.Label(p, textvariable=self.status, anchor="w").grid(row=3, column=0, sticky="ew")
        self._states()

    def _text(self, parent, row, title, editable):
        group = ttk.Labelframe(parent, text=title, padding=5)
        group.grid(row=row, column=0, sticky="nsew", pady=(0, 6) if row == 0 else 0)
        group.columnconfigure(0, weight=1)
        group.rowconfigure(0, weight=1)
        box = tk.Text(group, wrap="word", width=24, height=6, undo=editable, padx=7, pady=5,
                      state="normal" if editable else "disabled")
        bar = ttk.Scrollbar(group, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=bar.set)
        box.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        ttk.Button(group, text="复制", command=lambda: self._copy(box)).grid(row=1, column=0, sticky="e")
        return box

    def _copy(self, box):
        if text := self._get(box):
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

    def _states(self):
        ready = self.page is not None and not self.busy
        for widget, enabled in ((self.pick, not self.busy), (self.extract_button, ready),
                                (self.translate_button, ready), (self.prev, ready and self.index > 0),
                                (self.next, ready and self.index + 1 < self.document.count),
                                (self.crop_button, ready and self.crop is not None)):
            widget.configure(state="normal" if enabled else "disabled")
        self.fit_button.configure(state="normal" if self.page is not None else "disabled")
        self.zoom_scale.state(("!disabled",) if self.page is not None else ("disabled",))
        self.original.configure(state="normal" if ready else "disabled")
        for box in self.languages:
            box.configure(state="disabled" if self.busy else "readonly")

    @staticmethod
    def _get(box):
        return box.get("1.0", "end-1c")

    @staticmethod
    def _put(box, text, state="disabled"):
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.edit_reset()
        box.edit_modified(False)
        box.configure(state=state)

    def _save(self):
        if self.page is not None:
            self.states[self.index] = (self._get(self.original), self._get(self.translated))

    def _edited(self, _event):
        if self.original.edit_modified():
            self.original.edit_modified(False)
            self._put(self.translated, "")
            self._save()
            self.status.set("原文已修改，可直接点击「翻译当前原文」。")

    def _changed_language(self, _event):
        self.states = {i: (text, "") for i, (text, _) in self.states.items()}
        self._put(self.translated, "")
        self._save()

    def _run(self, fn, accept, status):
        if self.busy:
            return
        self.busy, self.error = True, None
        self.status.set(status)
        self._states()
        result = queue.SimpleQueue()

        def worker():
            try:
                with self.lock:
                    value = fn()
            except Exception as error:
                result.put((False, str(error)))
            else:
                result.put((True, value))

        def poll():
            try:
                ok, value = result.get_nowait()
            except queue.Empty:
                self.root.after(45, poll)
                return
            self.busy = False
            try:
                if not ok:
                    raise ValueError(value)
                accept(value)
            except Exception as error:
                self.error = str(error)
                self.status.set("操作失败：" + self.error)
            finally:
                self._states()

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(45, poll)

    def open_file(self, _event=None):
        if not self.busy:
            name = filedialog.askopenfilename(parent=self.root, title="打开离线文档",
                                              filetypes=[("支持的文件", "*.pdf *.docx *.pptx *.md *.markdown *.txt *.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"),
                                                         ("文档和纯文本", "*.pdf *.docx *.pptx *.md *.markdown *.txt"),
                                                         ("图片", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"),
                                                         ("所有文件", "*.*")])
            if name:
                self.load(Path(name))
        return "break"

    def load(self, path):
        if self.busy:
            return
        path = Path(path)
        if path.suffix.lower() not in DOCUMENT_SUFFIXES:
            self.status.set("支持 PDF、DOCX、PPTX、Markdown、TXT 和常见图片；旧 DOC/PPT 请转 PDF。")
            return
        old = self.document

        def task():
            document = open_preview(path)
            try:
                page = document.get_page(0)
            except Exception:
                document.close()
                raise
            if old is not None:
                old.close()
            return document, page

        def accept(result):
            self.document, page = result
            self.path = path
            self.name.set(path.name)
            self.states.clear()
            self.extracted.clear()
            self.selections.clear()
            self.fit_mode = True
            self._show(0, page)

        self._run(task, accept, "正在打开文档…")

    def navigate(self, delta):
        index = self.index + delta
        if self.busy or self.document is None or not 0 <= index < self.document.count:
            return
        self._save()
        self._run(lambda: self.document.get_page(index), lambda page: self._show(index, page), "正在渲染…")

    def _show(self, index, page):
        previous = self.page
        self.index, self.page = index, page
        self.crop, self.anchor = self.selections.get(index), None
        if previous is not None:
            previous.image.close()
            for image in previous.ocr_images:
                image.close()
        self._draw(reset=True)
        self.counter.set(f"{index + 1} / {self.document.count} {self.document.label}")
        self.extracted.setdefault(index, page.text)
        original, translated = self.states.get(index, (page.text, ""))
        self._put(self.original, original, "normal")
        self._put(self.translated, translated)
        pre = "简化预览 · " if self.path.suffix.lower() in (".docx", ".pptx") else ""
        hint = "可编辑原文，也可拖动框选预览区域。" if original else "无原生文字，点击提取当前页进行 OCR。"
        if page.ocr_images:
            hint = "点击提取当前页可补充嵌入图片中的文字。"
        self.status.set(pre + hint)

    def _viewport(self):
        return (max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height()))

    def _center(self):
        w, h = self._viewport()
        return w/2, h/2

    def _position(self, x, y):
        w, h = self.scaled
        a, b = self.origin
        return (min(1, max(0, (self.canvas.canvasx(x)-a) / w)),
                min(1, max(0, (self.canvas.canvasy(y)-b) / h)))

    def _point(self, event):
        x, y = self._position(event.x, event.y)
        iw, ih = self.page.image.size
        return round(x*iw), round(y*ih)

    def _draw(self, *, focus=None, reset=False):
        vw, vh = self._viewport()
        iw, ih = self.page.image.size
        if self.fit_mode:
            self.zoom = max(.001, min(1.0, max(1,vw-16)/iw, max(1,vh-16)/ih))
        self.scaled = (max(1, round(iw*self.zoom)), max(1, round(ih*self.zoom)))
        w, h = self.scaled
        self.origin = (max(8, (vw-w)//2), max(8, (vh-h)//2))
        self.content = (max(vw,w+16), max(vh,h+16))
        self.canvas.configure(scrollregion=(0, 0, *self.content))
        if reset or self.fit_mode:
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
        elif focus is not None:
            x, y, rx, ry = focus
            self.canvas.xview_moveto((self.origin[0]+w*rx-x) / self.content[0])
            self.canvas.yview_moveto((self.origin[1]+h*ry-y) / self.content[1])
        self._zoom_sync = True
        try:
            self.zoom_value.set(max(25, min(400, self.zoom*100)))
        finally:
            self._zoom_sync = False
        self.zoom_label.set(f"适合 · {self.zoom:.0%}" if self.fit_mode else f"{self.zoom:.0%}")
        self._tile_key = None
        self._render_tile()

    def _queue_tile(self):
        if self.page is not None and self._tile_event is None:
            self._tile_event = self.canvas.after_idle(self._render_tile)

    def _render_tile(self):
        self._tile_event = None
        if self.page is None or not self.canvas.winfo_exists():
            return
        vw, vh = self._viewport()
        iw, ih = self.page.image.size
        w, h = self.scaled
        a, b = self.origin
        left, top = self.canvas.canvasx(0), self.canvas.canvasy(0)
        x0, y0 = max(a, math.floor(left)-2), max(b, math.floor(top)-2)
        x1, y1 = min(a+w, math.ceil(left+vw)+2), min(b+h, math.ceil(top+vh)+2)
        key = (id(self.page), a, b, w, h, x0, y0, x1, y1)
        if key == self._tile_key:
            return
        self._tile_key = key
        if self._tile_id is not None:
            self.canvas.delete(self._tile_id)
            self._tile_id = None
        if x1 > x0 and y1 > y0:
            box = ((x0-a)*iw/w, (y0-b)*ih/h, min(iw,(x1-a)*iw/w), min(ih,(y1-b)*ih/h))
            with self.page.image.resize((x1-x0,y1-y0), Image.Resampling.LANCZOS, box=box) as patch:
                self.photo = ImageTk.PhotoImage(patch, master=self.root)
            self._tile_id = self.canvas.create_image(x0, y0, image=self.photo, anchor="nw")
            self.canvas.tag_lower(self._tile_id)
        if self.crop is not None:
            self._outline(self.crop)
        elif self.anchor is None:
            self.canvas.delete("selection")

    def set_zoom(self, amount, point=None):
        if self.page is None:
            return
        x, y = point or self._center()
        rx, ry = self._position(x, y)
        self.fit_mode = False
        self.zoom = min(4.0, max(.25, amount))
        self._draw(focus=(x, y, rx, ry))

    def fit(self):
        if self.page is not None:
            self.fit_mode = True
            self._draw(reset=True)
        return "break"

    def _slider(self, value):
        if not self._zoom_sync:
            self.set_zoom(float(value) / 100)

    @staticmethod
    def _wheel_steps(event):
        if event.delta:
            return (1 if event.delta > 0 else -1) * max(1, abs(event.delta)//120)
        return 0

    def _wheel(self, event):
        self.canvas.yview_moveto((self.canvas.canvasy(0)-52*self._wheel_steps(event)) / self.content[1])
        return "break"

    def _wheel_horizontal(self, event):
        self.canvas.xview_moveto((self.canvas.canvasx(0)-52*self._wheel_steps(event)) / self.content[0])
        return "break"

    def _wheel_zoom(self, event):
        if steps := self._wheel_steps(event):
            self.set_zoom(self.zoom*1.2**steps, (event.x, event.y))
        return "break"

    def _key_zoom(self, direction):
        self.set_zoom(self.zoom*1.2**direction)
        return "break"

    def _press(self, event):
        if not self.busy and self.page is not None:
            self.canvas.focus_set()
            self.anchor = self._point(event)
            self.selections.pop(self.index, None)
            self.crop = None
            self.canvas.delete("selection")
            self._states()

    def _bounds(self, event):
        a, b = self.anchor
        x, y = self._point(event)
        return min(a,x), min(b,y), max(a,x), max(b,y)

    def _outline(self, area):
        w, h = self.scaled
        iw, ih = self.page.image.size
        a,b,x,y = area
        self.canvas.delete("selection")
        ox, oy = self.origin
        self.canvas.create_rectangle(ox+a*w/iw, oy+b*h/ih, ox+x*w/iw, oy+y*h/ih, outline="#b32929",
                                     width=2, tags="selection")

    def _drag(self, event):
        if not self.busy and self.anchor is not None:
            self._outline(self._bounds(event))

    def _release(self, event):
        if not self.busy and self.anchor is not None:
            area = self._bounds(event)
            self.anchor = None
            if area[2]-area[0] >= 3 and area[3]-area[1] >= 3:
                self.crop = area
                self.selections[self.index] = area
                self._outline(area)
            else:
                self.canvas.delete("selection")
            self._states()

    def extract(self, _event=None, *, crop=False):
        if self.busy or self.page is None or (crop and self.crop is None):
            return
        original = self._get(self.original)
        if original.strip() and original != self.extracted.get(self.index, self.page.text):
            if not messagebox.askyesno("替换当前原文？", "重新提取会覆盖本页手动修改的原文。要继续吗？", parent=self.root):
                return
        page, selection = self.page, self.crop
        source = CODES_BY_NAME[self.source.get()]

        def read(image, chosen=False):
            return self.pipeline.process_image(image, source+"-zh", True, source, screen_selection=chosen)["text"].strip()

        def work():
            if crop:
                with page.image.crop(selection) as region:
                    return read(region, True)
            if not page.text.strip() and not page.ocr_images:
                text = read(page.image)
                if text or self.path.suffix.lower() != ".pdf":
                    return text
                # If full-page detection found nothing, recover sparse ink on white pages.
                with page.image.convert("L") as gray, gray.point(lambda v: 255 if v < 222 else 0) as ink:
                    box = ink.getbbox()
                if box is None:
                    return ""
                a,b,x,y = box
                width,height = page.image.size
                pad = max(8, round(min(x-a,y-b)*.22))
                bounded = (max(0,a-pad),max(0,b-pad),min(width,x+pad),min(height,y+pad))
                if (bounded[2]-bounded[0])*(bounded[3]-bounded[1]) > .70*width*height:
                    return ""
                with page.image.crop(bounded) as ink_region:
                    return read(ink_region, chosen=ink_region.width >= 1.8 * ink_region.height)
            parts = [page.text.strip()] if page.text.strip() else []
            for image in page.ocr_images:
                text = read(image, chosen=image.height <= 300 and image.width >= 1.8 * image.height)
                if text and text not in parts:
                    parts.append(text)
            return "\n\n".join(parts)

        def accept(text):
            if not text:
                self.status.set("未识别到文字，已保留原文。")
                return
            self.extracted[self.index] = text
            self._put(self.original, text, "normal")
            self._put(self.translated, "")
            self._save()
            self.status.set("提取完成，可编辑后再翻译。")

        self._run(work, accept, "正在提取文字…")

    def translate(self, _event=None):
        if self.busy or self.page is None:
            return "break"
        text = self._get(self.original)
        source, target = CODES_BY_NAME[self.source.get()], CODES_BY_NAME[self.target.get()]
        if not text.strip() or source == target:
            self.status.set("请先输入原文，并选择不同的源语言和目标语言。")
            return "break"
        self._put(self.translated, "")

        def accept(value):
            self._put(self.translated, value)
            self._save()
            self.status.set("翻译完成。")

        self._run(lambda: self.pipeline.translate(text, source+"-"+target), accept, "正在翻译原文…")
        return "break"

    def close(self):
        if self.page is not None:
            self.page.image.close()
            for image in self.page.ocr_images:
                image.close()
            self.page = None
        if self.document is not None:
            self.document.close()
            self.document = None