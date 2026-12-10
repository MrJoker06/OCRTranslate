"""Optional, entirely local Hy-MT backend for the OCR desktop app."""
from __future__ import annotations

import atexit
import http.client
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path


LANGUAGE_NAMES = {"zh": "简体中文", "en": "英语", "ja": "日语", "ko": "韩语", "fr": "法语"}
_CONTEXT = 2048
_SOURCE_BUDGET = 464
_MAX_GENERATION = 1280
_MAX_RESPONSE = 4 * 1024 * 1024
_BREAK = re.compile(r"[。！？；.!?;]\s*|\n+|[ \t]+")
_PARAGRAPHS = re.compile(r"(\n[ \t]*\n+)")


def validate_model(path):
    """Validate the external file container without loading its weights or copying it."""
    try:
        model = Path(path).expanduser().resolve(strict=True)
        if model.suffix.lower() != ".gguf" or not model.is_file():
            raise ValueError("请选择 Hy‑MT 的 .gguf 模型文件。")
        if model.stat().st_size < 1024 * 1024:
            raise ValueError("GGUF 文件太小，可能未完整下载。")
        with model.open("rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or header[:4] != b"GGUF":
            raise ValueError("这不是有效的 GGUF 模型文件。")
        version, tensors, metadata = struct.unpack("<IQQ", header[4:])
        if version not in (2, 3) or not (0 < tensors < 500000 and 0 < metadata < 500000):
            raise ValueError("GGUF 文件头无效或版本不受支持。")
        return model
    except OSError as error:
        raise ValueError("找不到或无法读取所选的 Hy‑MT 模型，请重新选择文件。") from error


class HyTranslator:
    """Manage one bundled CPU runner; requests never leave IPv4 loopback."""

    def __init__(self, runtime_dir, model_path, threads=4):
        self.runtime_dir = Path(runtime_dir)
        self.model_path = validate_model(model_path)
        self.threads = min(8, max(1, int(threads)))
        self._process = None
        self._port = None
        self._key = None
        self._lock = threading.RLock()
        self._closed = False
        atexit.register(self.close)

    def _request(self, endpoint, payload=None, timeout=15):
        # A direct socket client does not use system proxy or environment variables.
        client = http.client.HTTPConnection("127.0.0.1", self._port, timeout=timeout)
        try:
            headers = {"Authorization": "Bearer " + self._key, "Content-Type": "application/json"}
            data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            client.request("GET" if data is None else "POST", endpoint, body=data, headers=headers)
            result = client.getresponse()
            body = result.read(_MAX_RESPONSE + 1)
            if result.status != 200 or len(body) > _MAX_RESPONSE:
                raise RuntimeError(f"本机 Hy‑MT 推理组件返回错误（HTTP {result.status}）。")
            return json.loads(body.decode("utf-8"))
        finally:
            client.close()

    def _stop(self):
        proc, self._process = self._process, None
        self._port = self._key = None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        except ProcessLookupError:
            pass

    def _start(self):
        if self._closed:
            raise RuntimeError("Hy‑MT 引擎已关闭，请重新选择引擎。")
        if self._process is not None and self._process.poll() is None:
            return
        self._stop()
        if not self.model_path.is_file():
            raise ValueError("找不到已导入的 Hy‑MT 模型，请重新选择 .gguf 文件。")
        executable = self.runtime_dir / ("llama-server.exe" if os.name == "nt" else "llama-server")
        if not executable.is_file():
            raise RuntimeError("缺少 Hy‑MT 本机推理组件。请使用完整的程序目录，不要只移动 EXE。")
        # No LAN listener, no Web UI, no model download, no cloud fallback.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            self._port = sock.getsockname()[1]
        self._key = secrets.token_urlsafe(32)
        command = [
            str(executable.resolve()), "--host", "127.0.0.1", "--port", str(self._port),
            "--api-key", self._key, "--no-webui", "--no-context-shift",
            "-m", str(self.model_path), "-ngl", "0", "-t", str(self.threads),
            "-c", str(_CONTEXT), "-np", "1",
        ]
        try:
            self._process = subprocess.Popen(
                command, cwd=str(self.runtime_dir.resolve()), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and self._process.poll() is None:
                try:
                    status = self._request("/health", timeout=1)
                    if status.get("status") == "ok" and self._process.poll() is None:
                        return
                except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                    pass
                time.sleep(0.18)
            if self._process.poll() is not None:
                raise RuntimeError("Hy‑MT 无法载入：请确认模型完整、与推理组件兼容，并且内存充足。")
            raise RuntimeError("Hy‑MT 启动超时。请检查模型所在磁盘和可用内存。")
        except OSError as error:
            self._stop()
            raise RuntimeError("无法启动 Hy‑MT 本机推理组件。") from error
        except Exception:
            self._stop()
            raise

    def _count(self, value):
        reply = self._request("/tokenize", {"content": value, "add_special": False})
        return len(reply["tokens"])

    def _segments(self, value):
        # Keep paragraphs intact while they fit. Split long passages at sentences
        # or spaces rather than using a fixed byte boundary.
        while value:
            prefix = value[:1850]
            if len(prefix) == len(value) and self._count(prefix) <= _SOURCE_BUDGET:
                yield value
                return
            lo, hi = 1, len(prefix)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self._count(prefix[:mid]) <= _SOURCE_BUDGET:
                    lo = mid
                else:
                    hi = mid - 1
            cut = lo
            natural = next((m.end() for m in reversed(list(_BREAK.finditer(prefix[:cut])))
                            if m.end() >= cut * 0.72), None)
            if natural is not None:
                cut = natural
            yield value[:cut]
            value = value[cut:]

    def _translate(self, value, target):
        prompt = ("将以下文本翻译为" + LANGUAGE_NAMES[target] +
                  "，注意只需要输出翻译后的结果，不要额外解释：\n" + value)
        reply = self._request("/v1/chat/completions", {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": _MAX_GENERATION, "stream": False,
        }, timeout=180)
        choice = reply["choices"][0]
        result = (choice["message"].get("content") or "").strip()
        if choice.get("finish_reason") == "length":
            raise RuntimeError("Hy‑MT 单段译文达到长度上限，请分段后再试。")
        if not result:
            raise RuntimeError("Hy‑MT 未返回译文，请尝试缩小选区或重新选择引擎。")
        return result

    def __call__(self, text, source_code, target_code):
        if not text.strip():
            return ""
        if source_code == target_code:
            return text
        if source_code not in LANGUAGE_NAMES or target_code not in LANGUAGE_NAMES:
            raise ValueError("Hy‑MT 不支持当前选择的语种。")
        with self._lock:
            self._start()
            try:
                output = []
                for i, block in enumerate(_PARAGRAPHS.split(text.strip())):
                    if i % 2:
                        output.append(block)
                        continue
                    pieces = [self._translate(part.strip(), target_code)
                              for part in self._segments(block) if part.strip()]
                    output.append(("" if target_code in {"zh", "ja"} else " ").join(pieces))
                return "".join(output).strip()
            except (OSError, json.JSONDecodeError, http.client.HTTPException, KeyError, IndexError, TypeError) as error:
                self._stop()
                raise RuntimeError("Hy‑MT 本机引擎中断或返回异常；请重试或切回内置引擎。") from error

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self._stop()
                finally:
                    atexit.unregister(self.close)
