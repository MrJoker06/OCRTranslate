"""CPU-only OCR and translation for local images, UTF-8 text and PDFs."""

import argparse
import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from languages import DIRECTIONS, LANGUAGES, TESSERACT_LANGUAGES

PROFILE_OPTIONS = {
    "4": ("small", 2, 1800, 180),
    "8": ("small", 2, 2200, 200),
    "2": ("tess", 1, 1600, 150),
}
TEXT_EXTENSIONS = {".txt", ".md"}
IMAGE_EXTENSIONS = {".png", ".jpeg", ".jpg", ".webp", ".bmp", ".tif", ".tiff"}
CJK_CHAR = r"[\u3000-\u30ff\u3400-\u9fff\uff01\uff1f]"


def frozen_profile():
    if not getattr(sys, "frozen", False):
        return None
    profile_path = Path(__file__).with_name("build-profile.json")
    return json.loads(profile_path.read_text(encoding="utf-8"))["profile"]


def bundled_assets():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "assets"
    return Path("assets")


def tesseract_command():
    override = os.environ.get("TESSERACT_CMD")
    if override:
        override_path = Path(override)
        return str(override_path.resolve()) if override_path.is_file() else override
    if getattr(sys, "frozen", False):
        portable = Path(sys.executable).resolve().parent / "tools" / "tesseract" / "tesseract.exe"
        return str(portable)
    return "tesseract"


def run_tesseract(command, payload, threads, cwd):
    search_directory = None
    if getattr(sys, "frozen", False) and os.name == "nt":
        import ctypes

        # An external executable uses its own DLLs, without PyInstaller's DLL directory.
        search_directory = ctypes.windll.kernel32.SetDllDirectoryW
        search_directory.argtypes = [ctypes.c_wchar_p]
        search_directory.restype = ctypes.c_int
        search_directory(None)
    try:
        return subprocess.run(
            command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, cwd=cwd,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            env={**os.environ, "OMP_THREAD_LIMIT": str(threads)},
        )
    finally:
        if search_directory is not None:
            search_directory(sys._MEIPASS)


def configure_threads(threads):
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[key] = str(threads)
    os.environ["OMP_DYNAMIC"] = "FALSE"
    os.environ.setdefault("UCX_VFS_ENABLE", "n")


def joined_lines(rows):
    if not rows:
        return ""
    segments = [rows[0]["text"]]
    for previous, current in zip(rows, rows[1:]):
        x0, y0, _, y1 = previous["box"]
        x, y, _, _ = current["box"]
        height = max(1, y1 - y0)
        unfinished = not segments[-1].endswith((".", "!", "?", "。", "！", "？", ":", "："))
        if unfinished and 0 < y - y0 <= 2.3 * height and abs(x - x0) < 0.8 * height:
            cjk_boundary = re.search(CJK_CHAR + "$", segments[-1]) and re.match(CJK_CHAR, current["text"])
            separator = "" if cjk_boundary else " "
            segments[-1] += separator + current["text"]
        else:
            segments.append(current["text"])
    return "\n".join(segments)


def screen_text(rows):
    """Join adjacent boxes sharing a visual row, without changing original OCR boxes."""
    bands = []
    items = sorted((row for row in rows if row["text"].strip()),
                   key=lambda row: ((row["box"][1] + row["box"][3]) / 2, row["box"][0]))
    for row in items:
        x0, top, x1, bottom = row["box"]
        height = max(1, bottom - top)
        center = (top + bottom) / 2
        matches = []
        for band in bands:
            band_top, band_bottom, members = band
            overlap = min(bottom, band_bottom) - max(top, band_top)
            band_height = max(1, band_bottom - band_top)
            delta = abs(center - (band_top + band_bottom) / 2)
            if overlap >= 0.55 * min(height, band_height) and delta <= 0.45 * min(height, band_height):
                matches.append((delta, band))
        if matches:
            min(matches, key=lambda match: match[0])[1][2].append(row)
        else:
            # Keep the original band's bounds so a tall or slanted box cannot chain rows together.
            bands.append((top, bottom, [row]))

    lines = []
    for _, _, members in sorted(bands, key=lambda band: (band[0] + band[1]) / 2):
        members.sort(key=lambda row: row["box"][0])
        previous = members[0]
        line = previous["text"].strip()
        for current in members[1:]:
            left = previous["text"].strip()
            right = current["text"].strip()
            pbox, cbox = previous["box"], current["box"]
            height = max(1, min(pbox[3] - pbox[1], cbox[3] - cbox[1]))
            gap = cbox[0] - pbox[2]
            if gap > max(6, 1.3 * height):
                # Leave distant columns/labels as separate lines rather than joining them.
                lines.append(line)
                line = right
            else:
                # Some overlapping detector boxes repeat a piece of the same word.
                # Only remove an ASCII letter fragment backed by physical overlap;
                # never suppress whole rows, numbers, or measurement units.
                shared = 0
                if gap < 0:
                    char_width = min((pbox[2] - pbox[0]) / len(left.replace(" ", "")),
                                     (cbox[2] - cbox[0]) / len(right.replace(" ", "")))
                    for size in range(min(12, len(left), len(right)), 0, -1):
                        fragment = left[-size:]
                        isolated = left.split()[-1] == fragment or right.split()[0].lower() == fragment.lower()
                        if (isolated and fragment.isascii() and fragment.isalpha()
                                and fragment.lower() == right[:size].lower()
                                and -gap >= max(2, 0.75 * size * char_width)):
                            shared = size
                            break
                if shared:
                    line += right[shared:]
                    if cbox[2] > pbox[2]:
                        previous = current
                    continue
                cjk = re.search(CJK_CHAR + "$", left) and re.match(CJK_CHAR, right)
                punctuation = right[0] in ",.!?:;%)]}\u3001\u3002\uff0c\uff01\uff1f\uff1a\uff1b" or left[-1] in "([{\u300c\u300e"
                unit_fragment = gap <= 0.15 * height and (
                    (left[-1] in "-/" and right[0].isascii() and right[0].isalnum())
                    or (left[-1] == "." and left[:-1][-1:].isdigit() and right[0].isdigit())
                )
                line += ("" if cjk or punctuation or unit_fragment else " ") + right
            previous = current
        lines.append(line)
    return "\n".join(lines)


def model_file(path):
    if not path.is_file():
        raise FileNotFoundError(f"Missing local model {path}. Run prepare_assets.py on a connected computer.")
    return path


def order_ocr(rows, columns):
    if columns and len(rows) >= 6:
        xmin = min(row["box"][0] for row in rows)
        xmax = max(row["box"][2] for row in rows)
        for fraction in (0.50, 0.45, 0.55):
            split = xmin + (xmax - xmin) * fraction
            left = [row for row in rows if row["box"][2] < split]
            right = [row for row in rows if row["box"][0] > split]
            if len(left) < 3 or len(right) < 3 or len(left) + len(right) != len(rows):
                continue
            gutter = min(row["box"][0] for row in right) - max(row["box"][2] for row in left)
            left_top, left_bottom = min(r["box"][1] for r in left), max(r["box"][3] for r in left)
            right_top, right_bottom = min(r["box"][1] for r in right), max(r["box"][3] for r in right)
            overlap = min(left_bottom, right_bottom) - max(left_top, right_top)
            if gutter >= (xmax - xmin) * 0.035 and overlap > 0.5 * min(left_bottom - left_top, right_bottom - right_top):
                return order_ocr(left, False) + order_ocr(right, False)
    return sorted(rows, key=lambda row: (row["box"][1], row["box"][0]))


class Translation:
    def __init__(self, directory, threads, beam):
        source_file = model_file(directory / "sentencepiece.bpe.model")
        for name in ("model.bin", "config.json", "shared_vocabulary.json"):
            model_file(directory / name)

        import ctranslate2
        import sentencepiece

        self.tokenizer = sentencepiece.SentencePieceProcessor(model_proto=source_file.read_bytes())
        self.engine = ctranslate2.Translator(
            str(directory), device="cpu", compute_type="int8",
            inter_threads=1, intra_threads=threads,
        )
        self.beam = beam

    def __call__(self, text, source, target):
        # The same weights accept a source language tag and generate the chosen target language.
        source_tag, target_tag = f"__{source}__", f"__{target}__"
        parts = re.split(r"\n+|(?<=[.!?])\s+|(?<=[。！？])", text.strip())
        translated = []
        for part in parts:
            tokens = self.tokenizer.encode(part.strip(), out_type=str)
            for offset in range(0, len(tokens), 180):
                segment = [source_tag, *tokens[offset:offset + 180], "</s>"]
                response = self.engine.translate_batch(
                    [segment], target_prefix=[[target_tag]], beam_size=self.beam,
                    max_decoding_length=360,
                )[0].hypotheses[0]
                if response[:1] != [target_tag]:
                    raise RuntimeError("The translation model returned an unexpected language tag.")
                translated.append(self.tokenizer.decode_pieces(response[1:]).strip())
        return "\n".join(translated)


class Pipeline:
    def __init__(self, assets, profile="4", ocr=None, threads=None, max_side=None,
                 psm=6, upscale=None, columns=True, beam=4, detector_size=736,
                 min_text_chars=16, force_ocr=False, detector_cap=3000, rotate_input=0):
        default_ocr, default_threads, default_side, self.dpi = PROFILE_OPTIONS[profile]
        self.ocr_kind = ocr or default_ocr
        self.threads = threads or default_threads
        self.max_side = max_side or default_side
        self.profile, self.assets = profile, assets
        self.psm, self.columns = psm, columns
        self.upscale = upscale
        self.beam, self.detector_size = beam, detector_size
        self.min_text_chars, self.force_ocr = min_text_chars, force_ocr
        self.detector_cap, self.rotate_input = detector_cap, rotate_input
        self.ocr_engine = None
        self.ocr_model = None
        self.translator = None
        configure_threads(self.threads)

    def translate(self, text, direction):
        if not text.strip():
            return ""
        if direction not in DIRECTIONS:
            raise ValueError(f"Unsupported language pair: {direction}")
        if self.translator is None:
            self.translator = Translation(self.assets / "m2m100", self.threads, self.beam)
        source, target = direction.split("-")
        return self.translator(text, source, target)

    def _rapid(self, image, source_language, *, use_cls=None, detector_size=None):
        recognizer = "korean" if source_language == "ko" else "multi"
        if self.ocr_engine is None or self.ocr_model != recognizer:
            from rapidocr import ModelType, OCRVersion, RapidOCR
            import cv2
            import onnxruntime

            cv2.setNumThreads(1)
            onnxruntime.disable_telemetry_events()
            directory = self.assets / "rapidocr"
            kind = self.ocr_kind
            params = {
                "Det.model_type": ModelType(kind),
                "Det.model_path": str(model_file(directory / f"PP-OCRv6_det_{kind}.onnx")),
                "Cls.model_path": str(model_file(directory / "ch_ppocr_mobile_v2.0_cls_mobile.onnx")),
                "EngineConfig.onnxruntime.intra_op_num_threads": self.threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "Global.log_level": "error",
                "Global.max_side_len": self.max_side,
                "Det.limit_side_len": self.detector_size,
                "Det.limit_type": "min",
            }
            if recognizer == "korean":
                params.update({
                    "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.lang_type": "korean",
                    "Rec.model_type": ModelType.MOBILE, "Rec.rec_img_shape": [3, 48, 320],
                    "Rec.model_path": str(model_file(directory / "korean_PP-OCRv5_rec_mobile.onnx")),
                })
            else:
                if kind == "tiny" and source_language == "ja":
                    raise ValueError("Select the small OCR model to recognize Japanese.")
                params.update({"Rec.model_type": ModelType(kind),
                               "Rec.model_path": str(model_file(directory / f"PP-OCRv6_rec_{kind}.onnx"))})
            self.ocr_engine = None
            self.ocr_engine = RapidOCR(params=params)
            self.ocr_model = recognizer
        import numpy as np

        if self.detector_cap:
            from PIL import Image

            rgb = image.convert("RGB")
            width, height = rgb.size
            short, long = sorted((width, height))
            required_short = math.ceil(long * (detector_size or self.detector_size) / self.detector_cap)
            if short < required_short:
                padded_size = (width, required_short) if width >= height else (required_short, height)
                padded = Image.new("RGB", padded_size, rgb.getpixel((width - 1, height - 1)))
                padded.paste(rgb, (0, 0))
                rgb = padded
        else:
            rgb = image.convert("RGB")
        pixels = np.asarray(rgb)[:, :, ::-1].copy()
        engine = self.ocr_engine
        if use_cls is None and detector_size is None:
            result = engine(pixels)
        else:
            previous_use_cls = engine.use_cls
            detector = engine._load_det_model() if detector_size is not None else None
            previous_limit = detector.limit_side_len if detector is not None else None
            try:
                if detector is not None:
                    detector.limit_side_len = detector_size
                result = engine(pixels, use_cls=use_cls)
            finally:
                # Do not leak screen-only settings to a later file or larger capture.
                engine.use_cls = previous_use_cls
                if detector is not None:
                    detector.limit_side_len = previous_limit
        if not getattr(result, "txts", None):
            return []
        return [
            {"text": value, "box": [float(min(quad[:, 0])), float(min(quad[:, 1])),
                                   float(max(quad[:, 0])), float(max(quad[:, 1]))],
             "score": float(score)}
            for quad, value, score in zip(result.boxes, result.txts, result.scores)
            if min(quad[:, 0]) < image.width and min(quad[:, 1]) < image.height
        ]

    def _tesseract(self, image, source_language, psm):
        from PIL import ImageOps

        tessdata = self.assets / "tessdata"
        primary = TESSERACT_LANGUAGES[source_language]
        codes = (primary, "eng") if source_language in {"ja", "ko", "fr"} else (primary,)
        language = "+".join(codes)
        for code in codes:
            model_file(tessdata / f"{code}.traineddata")
        data = io.BytesIO()
        ImageOps.grayscale(image).save(data, format="BMP")
        with tempfile.TemporaryDirectory(prefix="ocr-") as directory:
            work = Path(directory)
            try:
                command = [tesseract_command(), "stdin", "result", "--tessdata-dir",
                           str(tessdata.resolve()), "-l", language, "--psm", str(psm),
                           "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=1"]
                result = run_tesseract(command, data.getvalue(), self.threads, work)
            except FileNotFoundError as exc:
                raise FileNotFoundError("Tesseract is missing. Install it or set TESSERACT_CMD.") from exc
            if result.returncode:
                raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
            tsv = (work / "result.tsv").read_text(encoding="utf-8")
            native_text = (work / "result.txt").read_text(encoding="utf-8")
        lines = defaultdict(list)
        for word in csv.DictReader(io.StringIO(tsv), delimiter="\t",
                                   quoting=csv.QUOTE_NONE):
            if word["level"] == "5" and word["text"] and word["text"].strip():
                key = (word["block_num"], word["par_num"], word["line_num"])
                lines[key].append(word)
        rows = []
        native_lines = [line.strip() for line in native_text.splitlines() if line.strip()]
        for index, words in enumerate(lines.values()):
            left, top, right, bottom = [], [], [], []
            for word in words:
                x, y, w, h = [int(word[key]) for key in ("left", "top", "width", "height")]
                left.append(x)
                top.append(y)
                right.append(x + w)
                bottom.append(y + h)
            value = " ".join(word["text"] for word in words)
            if len(native_lines) == len(lines):
                native = native_lines[index]
                if "".join(value.split()) == "".join(native.split()):
                    value = native
            if source_language in {"zh", "ja"}:
                value = re.sub(rf"(?<={CJK_CHAR}) +(?={CJK_CHAR})", "", value)
            rows.append({"text": value, "box": [min(left), min(top), max(right), max(bottom)],
                         "score": sum(float(word["conf"]) for word in words) / (100 * len(words))})
        return rows

    def read_image(self, original, source_language, psm=None, *, use_cls=None, detector_size=None):
        from PIL import Image, ImageOps

        if original.width * original.height > 24_000_000:
            raise ValueError("Image exceeds 24 megapixels. Save a smaller copy or OCR a cropped region.")
        if original.mode in {"RGBA", "LA"} or "transparency" in original.info:
            rgba = original.convert("RGBA")
            background = Image.new("RGBA", rgba.size, "white")
            background.alpha_composite(rgba)
            original = background.convert("RGB")
        image = ImageOps.exif_transpose(original)
        if self.rotate_input == 180:
            image = image.transpose(Image.Transpose.ROTATE_180)
        width, height = image.size
        preferred_scale = self.upscale
        if preferred_scale is None:
            preferred_scale = 2 if self.profile == "2" and source_language not in {"ko", "zh"} else 1
        scale = min(preferred_scale, self.max_side / max(width, height))
        if scale != 1:
            image = image.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                                 Image.Resampling.LANCZOS)
        rows = (self._tesseract(image, source_language, self.psm if psm is None else psm)
                if self.ocr_kind == "tess" else self._rapid(image, source_language, use_cls=use_cls, detector_size=detector_size))
        rows = order_ocr(rows, self.columns)
        for row in rows:
            x0, y0, x1, y1 = row["box"]
            box = [max(0, x0 * width / image.width), max(0, y0 * height / image.height),
                   min(width, x1 * width / image.width), min(height, y1 * height / image.height)]
            if self.rotate_input == 180:
                box = [width - box[2], height - box[3], width - box[0], height - box[1]]
            row["box"] = [round(coord, 1) for coord in box]
        return rows

    def _pdf_units(self, path, source_language):
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(path)
        try:
            for index in range(len(document)):
                page = document[index]
                bitmap = None
                try:
                    start = time.perf_counter()
                    text_page = page.get_textpage()
                    try:
                        text = text_page.get_text_bounded().strip()
                    finally:
                        text_page.close()
                    rows = []
                    if not self.force_ocr and sum(ch.isalnum() for ch in text) >= self.min_text_chars:
                        source = "pdf-text"
                    else:
                        width, height = page.get_size()
                        scale = min(self.dpi / 72, self.max_side / max(width, height))
                        bitmap = page.render(scale=scale)
                        image = bitmap.to_pil().copy()
                        rows = self.read_image(image, source_language, psm=3)
                        text = "\n".join(row["text"] for row in rows) or text
                        source = "pdf-ocr" if rows else "pdf-ocr-empty"
                    yield (index + 1, source, text, rows, time.perf_counter() - start)
                finally:
                    if bitmap is not None:
                        bitmap.close()
                    page.close()
        finally:
            document.close()

    def _image_unit(self, image, source_language, *, screen_selection=False):
        start = time.perf_counter()
        korean_screen = screen_selection and source_language == "ko"
        small_korean = korean_screen and image.height <= 64 and image.width <= 360 and image.width >= 1.8 * image.height
        rows = self.read_image(image, source_language, use_cls=False if korean_screen else None,
                               detector_size=128 if small_korean else None)
        text = screen_text(rows) if screen_selection else "\n".join(row["text"] for row in rows)
        return (1, "image-ocr", text, rows,
                time.perf_counter() - start)

    def _input_units(self, path, source_language):
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            yield from self._pdf_units(path, source_language)
        elif suffix in TEXT_EXTENSIONS:
            start = time.perf_counter()
            text = path.read_text(encoding="utf-8-sig")
            yield (1, "text", text, [], time.perf_counter() - start)
        elif suffix in IMAGE_EXTENSIONS:
            from PIL import Image

            with Image.open(path) as image:
                unit = self._image_unit(image, source_language)
            yield unit
        else:
            raise ValueError(f"Unsupported input extension: {suffix}")

    def _process_unit(self, unit, direction, ocr_only, *, screen_selection=False):
        page, source, text, rows, read_seconds = unit
        start = time.perf_counter()
        translation = "" if ocr_only else self.translate(joined_lines(rows) if rows and not screen_selection else text, direction)
        return {"page": page, "source": source, "text": text, "translation": translation,
                "blocks": rows, "read_seconds": read_seconds, "translate_seconds": time.perf_counter() - start}

    def process(self, path, direction="en-zh", ocr_only=False, source_language=None):
        source_language = source_language or direction.split("-", 1)[0]
        units = self._input_units(path, source_language)
        try:
            for unit in units:
                yield self._process_unit(unit, direction, ocr_only)
        finally:
            units.close()

    def process_image(self, image, direction="en-zh", ocr_only=False, source_language=None, *, screen_selection=False):
        source_language = source_language or direction.split("-", 1)[0]
        unit = self._image_unit(image, source_language, screen_selection=screen_selection)
        return self._process_unit(unit, direction, ocr_only, screen_selection=screen_selection)

    def process_text(self, text, direction="en-zh", ocr_only=False):
        return {
            "page": 1, "source": "text", "text": text,
            "translation": "" if ocr_only else self.translate(text, direction), "blocks": [],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("--text", help="Translate inline text without OCR.")
    profile = frozen_profile()
    available_profiles = (profile,) if profile else PROFILE_OPTIONS
    backends = (PROFILE_OPTIONS[profile][0],) if profile else ("small", "tiny", "tess")
    parser.add_argument("--assets", type=Path, default=bundled_assets())
    parser.add_argument("--profile", choices=available_profiles, default=profile or "4")
    parser.add_argument("--direction", choices=DIRECTIONS, default="en-zh")
    parser.add_argument("--source-language", choices=LANGUAGES, help="Select the OCR language in OCR-only mode.")
    parser.add_argument("--ocr", choices=backends)
    parser.add_argument("--threads", type=int, choices=range(1, 9))
    parser.add_argument("--upscale", type=int, choices=(1, 2),
                        help="Optionally enlarge small text before OCR, within the image size limit.")
    parser.add_argument("--output", type=Path, help="UTF-8 JSON Lines. Default is standard output.")
    parser.add_argument("--ocr-only", action="store_true")
    parser.add_argument("--rotate-input", type=int, choices=(0, 180), default=0,
                        help="Rotate input pixels before OCR when the entire screenshot is upside down.")
    parser.add_argument("--force-ocr", action="store_true", help="Read pixels even on PDF pages with text.")
    args = parser.parse_args()
    if (args.input is None) == (args.text is None):
        parser.error("Provide one input file or --text.")
    if args.source_language and not args.ocr_only:
        parser.error("--source-language requires --ocr-only. For translation, use --direction.")
    if args.input and args.output and args.input.resolve() == args.output.resolve():
        parser.error("Output must point to a different file from the input.")

    try:
        pipeline = Pipeline(args.assets, args.profile, ocr=args.ocr, threads=args.threads,
                            force_ocr=args.force_ocr, rotate_input=args.rotate_input, upscale=args.upscale)
        if args.input is None:
            result = [pipeline.process_text(args.text, args.direction, args.ocr_only)]
        else:
            result = pipeline.process(args.input, args.direction, args.ocr_only, args.source_language)
        if args.output:
            with args.output.open("w", encoding="utf-8", newline="\n") as handle:
                for page in result:
                    handle.write(json.dumps(page, ensure_ascii=False) + "\n")
        else:
            sys.stdout.reconfigure(encoding="utf-8")
            for page in result:
                print(json.dumps(page, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
