"""Download and verify the offline models on a connected build computer."""

import argparse
import hashlib
import importlib.util
import json
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen


MANIFEST = Path(__file__).with_name("model-manifest.json")
MODEL_URL = (
    "https://huggingface.co/mydubber-org/m2m100-418M-ct2-int8/"
    "resolve/71ff251591f41fa743595db5577a144460d77296"
)
TESSDATA = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0"
RAPID = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx"
TESS_SHA = {
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "chi_sim": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "jpn": "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d",
    "kor": "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2",
    "fra": "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca",
}
SMALL_SHA = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}
KOREAN_MODEL = "korean_PP-OCRv5_rec_mobile.onnx"
KOREAN_SHA = "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"
TINY_SHA = {
    "det": "f42c0fbd294d95eac1a550e131b277dac97462c8025fa4b6c3cec1b7894bd3d5",
    "rec": "e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b",
}


def require_hash(path, expected):
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
            raise ValueError(f"SHA-256 mismatch: {path}. Remove the corrupt file and retry.")


def fetch(url, path, expected):
    if path.is_file():
        require_hash(path, expected)
        return
    print(f"Downloading {path.name}", flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        tmp_path = Path(temp) / path.name
        with urlopen(url, timeout=90) as response, tmp_path.open("wb") as output:
            shutil.copyfileobj(response, output)
        require_hash(tmp_path, expected)
        tmp_path.replace(path)


def prepare(root, profile, tiny):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for entry in manifest:
        relative = Path(entry["asset"])
        if relative.parts[0] == "m2m100":
            fetch(f"{MODEL_URL}/{relative.name}?download=true", root / relative, entry["sha256"])

    if profile == "2":
        for lang, sha in TESS_SHA.items():
            name = f"{lang}.traineddata"
            fetch(f"{TESSDATA}/{name}", root / "tessdata" / name, sha)
        return

    package = importlib.util.find_spec("rapidocr")
    if package is None:
        raise ValueError("Install requirements-standard.txt before preparing OCR models.")
    bundled = Path(package.origin).parent / "models"
    output = root / "rapidocr"
    output.mkdir(parents=True, exist_ok=True)
    for name, sha in SMALL_SHA.items():
        require_hash(bundled / name, sha)
        shutil.copy2(bundled / name, output / name)
    fetch(f"{RAPID}/PP-OCRv5/rec/{KOREAN_MODEL}", output / KOREAN_MODEL, KOREAN_SHA)
    if tiny:
        for task, sha in TINY_SHA.items():
            name = f"PP-OCRv6_{task}_tiny.onnx"
            fetch(f"{RAPID}/PP-OCRv6/{task}/{name}", output / name, sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=Path("assets"))
    parser.add_argument("--profile", choices=("4", "8", "2"), default="4")
    parser.add_argument("--tiny", action="store_true")
    arguments = parser.parse_args()
    prepare(arguments.assets, arguments.profile, arguments.tiny)
    print(f"Prepared {arguments.assets.resolve()}")
