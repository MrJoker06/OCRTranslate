"""Offline GUI translation engine selection; OCR and CLI defaults stay unchanged."""
from __future__ import annotations

import atexit
import json
import os
import tempfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from hy_backend import HyTranslator, validate_model
from ocr_translate import Pipeline

FAST = "M2M100（快速，内置）"
QUALITY = "Hy-MT3-1.8B（高质量）"


def settings_file():
    folder = os.environ.get("APPDATA")
    return (Path(folder) if folder else Path.home() / ".config") / "Metis" / "OCRTranslate" / "settings.json"


class EngineChoice:
    def __init__(self, runtime, settings=None, threads=4):
        self.runtime = Path(runtime)
        self.settings = settings
        self.threads = threads
        self.engine, self.model, self.hy = "m2m", None, None
        self.config_error = ""
        if settings is not None:
            try:
                raw = json.loads(settings.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or raw.get("engine") not in ("m2m", "hy"):
                    raise ValueError("unsupported preferences")
                value = raw.get("model")
                if value is not None and not isinstance(value, str):
                    raise ValueError("invalid model path")
                self.engine = raw["engine"]
                self.model = Path(value) if value else None
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError):
                self.config_error = "设置文件无法读取，已使用内置引擎。"
        atexit.register(self.close)

    def _persist(self, engine, model):
        if self.settings is None:
            return
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        current = {"engine": engine, "model": str(model) if model else None}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.settings.parent,
                                             prefix=".engine-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(current, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.settings)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def choose(self, engine, model=None):
        if engine not in ("m2m", "hy"):
            raise ValueError("未知翻译引擎。")
        model = self.model if model is None else Path(model)
        if engine == "hy":
            if model is None:
                raise ValueError("请先导入下载好的腾讯 Hy-MT3-1.8B GGUF 文件。")
            if os.name == "nt" and str(model).startswith(("\\\\", "//")):
                raise ValueError("请选择本机磁盘的模型文件，不能使用网络路径。")
            model = validate_model(model)
            if os.name == "nt" and not (self.runtime / "llama-server.exe").is_file():
                raise RuntimeError("缺少离线运行组件，请从完整正式包解压运行。")
        self._persist(engine, model)
        self.close()
        self.engine, self.model, self.config_error = engine, model, ""

    def run(self, text, direction, fast):
        if self.engine == "m2m":
            return fast(text, direction)
        if self.model is None or not self.model.is_file():
            raise RuntimeError("Hy-MT3 模型文件已缺失，请重新导入，或切换回内置 M2M100。")
        if self.hy is None:
            self.hy = HyTranslator(self.runtime, self.model, threads=self.threads)
        source, target = direction.split("-", 1)
        return self.hy(text, source, target)

    def close(self):
        if self.hy is not None:
            translator, self.hy = self.hy, None
            translator.close()


class DesktopPipeline(Pipeline):
    choice = None

    def translate(self, text, direction):
        if self.choice is None:
            return super().translate(text, direction)
        return self.choice.run(text, direction, super().translate)


class EngineBar:
    def __init__(self, root, choice, blocked, changed):
        self.root, self.choice, self.blocked, self.changed = root, choice, blocked, changed
        frame = ttk.Frame(root, padding=(12, 5, 12, 3))
        frame.pack(fill="x")
        ttk.Label(frame, text="翻译引擎").pack(side="left")
        self.value = tk.StringVar()
        self.hint = tk.StringVar()
        self.box = ttk.Combobox(frame, textvariable=self.value, values=(FAST, QUALITY), width=23, state="readonly")
        self.box.pack(side="left", padx=6)
        self.box.bind("<<ComboboxSelected>>", self._picked)
        ttk.Button(frame, text="导入并启用 GGUF…", command=self.browse).pack(side="left", padx=(0, 8))
        ttk.Label(frame, textvariable=self.hint, width=52, anchor="w").pack(side="left", fill="x", expand=True)
        self.refresh()

    def refresh(self):
        self.value.set(QUALITY if self.choice.engine == "hy" else FAST)
        model = self.choice.model
        if self.choice.config_error:
            hint = self.choice.config_error
        elif self.choice.engine == "hy":
            hint = model.name if model is not None and model.is_file() else "模型文件已缺失，请重新导入或切回内置引擎。"
        else:
            hint = "两种模式共用 · 全程离线"
        self.hint.set(hint)

    def _apply(self, engine, model=None):
        try:
            self.choice.choose(engine, model)
        except (OSError, ValueError, RuntimeError) as error:
            self.refresh()
            self.hint.set(str(error))
            return False
        self.refresh()
        self.changed()
        return True

    def _busy(self):
        if not self.blocked():
            return False
        self.refresh()
        self.hint.set("请等待当前识别、翻译或框选结束后再切换。")
        return True

    def _picked(self, _event=None):
        if not self._busy():
            self._apply("hy" if self.value.get() == QUALITY else "m2m")

    def browse(self):
        if self._busy():
            return
        name = filedialog.askopenfilename(parent=self.root, title="选择本机 Tencent Hy-MT3-1.8B 模型",
                                          filetypes=[("GGUF 模型", "*.gguf")])
        if name:
            self._apply("hy", Path(name))