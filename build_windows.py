"""Build, smoke-test, and publish one Windows x64 OCR profile."""

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from prepare_assets import KOREAN_MODEL, require_hash

ROOT = Path(__file__).resolve().parent
IMAGE = "en_normal.png"
DETECTOR = "PP-OCRv6_det_small.onnx"
RECOGNIZER = "PP-OCRv6_rec_small.onnx"
CLASSIFIER = "ch_ppocr_mobile_v2.0_cls_mobile.onnx"
LLAMA_ARCHIVE_SHA256 = "b77d931d78768aa0647e55a594d1fe3edb94f515d57c753e6e7e7c7d85820b94"


def ensure_win64_pe(path, subsystem=None):
    with path.open("rb") as handle:
        if handle.read(2) != b"MZ":
            raise ValueError(f"{path.name} is not a Windows PE file.")
        handle.seek(0x3C)
        header_offset = int.from_bytes(handle.read(4), "little")
        handle.seek(header_offset)
        header = handle.read(6)
        if header != b"PE\x00\x00\x64\x86":
            raise ValueError(f"{path.name} must be a Windows x64 executable.")
        if subsystem is not None:
            handle.seek(header_offset + 4 + 20 + 68)
            if int.from_bytes(handle.read(2), "little") != subsystem:
                raise ValueError(f"{path.name} has the wrong Windows subsystem.")


def selected_asset(profile, name):
    if name.startswith("m2m100/"):
        return True
    if name.startswith("tessdata/"):
        return profile == "2"
    if name.startswith("rapidocr/"):
        return profile != "2" and Path(name).name in (DETECTOR, RECOGNIZER, CLASSIFIER, KOREAN_MODEL)
    return False


def copy_assets(source, target, profile):
    manifest = json.loads((ROOT / "model-manifest.json").read_text(encoding="utf-8"))
    selected = [entry for entry in manifest if selected_asset(profile, entry["asset"])]
    for entry in selected:
        relative = entry["asset"]
        original = source / relative
        if not original.is_file():
            raise FileNotFoundError(f"Missing model asset: {original}")
        require_hash(original, entry["sha256"])
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, destination)
    (target / "manifest.json").write_text(
        json.dumps(selected, indent=2) + "\n", encoding="utf-8",
    )


def copy_tesseract(folder, target):
    executable = folder / "tesseract.exe"
    ensure_win64_pe(executable)
    target.mkdir(parents=True)
    shutil.copy2(executable, target)
    for file in folder.iterdir():
        if file.is_file() and (file.suffix.lower() == ".dll" or
                               file.stem.lower().startswith(("license", "copying", "notice", "authors"))):
            shutil.copy2(file, target)


def copy_llama_archive(archive_path, folder):
    require_hash(archive_path, LLAMA_ARCHIVE_SHA256)
    wanted = {"llama-server.exe", "llama-server-impl.dll", "llama-common.dll",
              "llama.dll", "libomp.dll", "mtmd.dll", "LICENSE-LLVM-OpenMP"}
    folder.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        if not wanted <= names:
            raise ValueError("Incomplete llama.cpp runtime archive.")
        wanted |= {name for name in names if "/" not in name and name.startswith("ggml") and name.endswith(".dll")}
        for name in sorted(wanted):
            with archive.open(name) as source, (folder / name).open("xb") as target:
                shutil.copyfileobj(source, target)
        ensure_win64_pe(folder / "llama-server.exe")
    shutil.copy2(ROOT / "LICENSE-llama.cpp", folder)
    result = subprocess.run([str(folder / "llama-server.exe"), "--version"], cwd=folder,
                            capture_output=True, check=True, timeout=20)
    if b"13004" not in result.stderr + result.stdout:
        raise RuntimeError("Unexpected llama.cpp server version.")


def run_frozen(executable, options, cwd):
    target = cwd / "识别结果.jsonl"
    result = subprocess.run(
        [str(executable), *options, "--output", str(target)],
        cwd=cwd, capture_output=True, check=False, timeout=180,
        env={key: val for key, val in os.environ.items() if key.upper() != "TESSERACT_CMD"},
    )
    if result.returncode:
        diagnostic = result.stderr.decode("utf-8", errors="replace").strip()
        diagnostics = f" {diagnostic}" if diagnostic else ""
        raise RuntimeError(f"{executable.name} smoke test failed (exit {result.returncode}).{diagnostics}")
    return [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]


def smoke_test(program, desktop, root):
    cwd = root / "离线验证 工作目录"
    cwd.mkdir()
    screenshot = cwd / "示例 截图.png"
    shutil.copy2(ROOT / "fixtures" / IMAGE, screenshot)
    rows = run_frozen(program, [str(screenshot)], cwd)
    if len(rows) != 1 or rows[0]["source"] != "image-ocr":
        raise RuntimeError("Smoke test expected one OCR result.")
    if "PHOTO-01" not in rows[0]["text"] or "PHOTO-01" not in rows[0]["translation"]:
        raise RuntimeError("Smoke test failed to OCR and translate the screenshot.")
    print("PASS: image OCR and translation, unicode paths, alternate working directory", flush=True)

    pdf = cwd / "文字与扫描.pdf"
    shutil.copy2(ROOT / "fixtures" / "mixed.pdf", pdf)
    rows = run_frozen(program, [str(pdf)], cwd)
    expected = ["pdf-text", "pdf-ocr", "pdf-text", "pdf-ocr"]
    if [page["source"] for page in rows] != expected or not all(page["translation"] for page in rows):
        raise RuntimeError("Smoke test failed to process the mixed PDF.")
    print("PASS: PDF text layer and page-by-page OCR", flush=True)

    samples = {
        "ja": ("ja_sample.png", "ファイル"),
        "ko": ("ko_sample.png", "파일"),
        "fr": ("fr_sample.png", "enregistré"),
    }
    for language, (name, expected_text) in samples.items():
        image = ROOT / "fixtures" / name
        rows = run_frozen(program, [str(image), "--ocr-only", "--source-language", language], cwd)
        if len(rows) != 1 or expected_text not in rows[0]["text"] or rows[0]["translation"]:
            raise RuntimeError(f"Smoke test failed to recognize {language} in OCR-only mode.")
    print("PASS: Japanese, Korean and French OCR-only", flush=True)

    rows = run_frozen(program, ["--text", "파일이 저장되었습니다.", "--direction", "ko-fr"], cwd)
    if len(rows) != 1 or "fichier" not in rows[0]["translation"].lower():
        raise RuntimeError("Smoke test failed to translate Korean to French.")

    graphic_check = cwd / "图形界面测试.json"
    result = subprocess.run(
        [str(desktop), "--self-test", str(graphic_check), "--self-test-image",
         str(ROOT / "fixtures" / "ja_sample.png")], cwd=cwd, capture_output=True, timeout=150,
    )
    if result.returncode or not graphic_check.is_file():
        diagnostic = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"The graphical interface smoke test failed. {diagnostic}")
    windows = json.loads(graphic_check.read_text(encoding="utf-8"))
    if "保存" not in windows["translation"] or windows["route"] != "日语 → 简体中文  ·  直译":
        raise RuntimeError("Graphical interface direct Japanese-to-Chinese translation failed.")
    if "保存" not in windows["selection_translation"]:
        raise RuntimeError("Graphical interface failed to process an in-memory selection.")
    print("PASS: GUI text input and in-memory image OCR, translation switch, and direct translation", flush=True)


def build(profile, source_models, output_directory, tesseract, llama_archive):
    label = f"OCRTranslate-{profile}GB"
    output_directory.mkdir(parents=True, exist_ok=True)
    final = output_directory / label
    archive = final.with_suffix(".zip")
    if final.exists() or archive.exists():
        raise FileExistsError(f"{final} or {archive} already exists. Use another output directory.")

    with tempfile.TemporaryDirectory(dir=output_directory, prefix=".ocr-build-") as directory:
        stage = Path(directory)
        settings = stage / "build-profile.json"
        settings.write_text(json.dumps({"profile": profile}) + "\n", encoding="utf-8")
        layout = stage / label
        layout.mkdir()
        copy_assets(source_models, layout / "assets", profile)
        if profile == "2":
            copy_tesseract(tesseract, layout / "tools" / "tesseract")
        if llama_archive:
            copy_llama_archive(llama_archive, layout / "tools" / "llama-cpu")

        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
             "--distpath", str(stage / "frozen"), "--workpath", str(stage / "pyinstaller"),
             str(ROOT / "OCRTranslate.spec")],
            cwd=ROOT,
            env={**os.environ, "OCR_BUILD_PROFILE": profile, "OCR_BUILD_PROFILE_JSON": str(settings)},
            check=True,
        )
        shutil.copytree(stage / "frozen" / "OCRTranslate", layout, dirs_exist_ok=True)
        shutil.copytree(ROOT / "fixtures", layout / "samples")
        shutil.copy2(ROOT / "运行说明.md", layout)
        shutil.copy2(ROOT / "使用提示.txt", layout)
        executable = layout / "OCRTranslate.exe"
        cli = layout / "OCRTranslateCLI.exe"
        ensure_win64_pe(executable, subsystem=2)
        ensure_win64_pe(cli, subsystem=3)
        smoke_test(cli, executable, stage)

        # Publish only smoke-tested files. Keep the model directories beside the executable.
        packed = Path(shutil.make_archive(str(stage / label), "zip", stage, label))
        layout.rename(final)
        try:
            packed.rename(archive)
        except OSError:
            final.rename(layout)
            raise

    print(f"EXE: {final / executable.name}\nZIP: {archive}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("4", "8", "2"), required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--tesseract-dir", type=Path)
    parser.add_argument("--llama-archive", type=Path, help="Verified official CPU runtime b13004 Windows x64 ZIP for optional Hy-MT3.")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        parser.error("The builder requires Windows x64 and Python 3.12 x64.")
    if args.profile == "2" and args.tesseract_dir is None:
        parser.error("Profile 2 requires --tesseract-dir.")
    try:
        build(args.profile, args.assets.resolve(), args.output_directory.resolve(),
              args.tesseract_dir.resolve() if args.tesseract_dir else None,
              args.llama_archive.resolve() if args.llama_archive else None)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Build failed: {error}\n")


if __name__ == "__main__":
    main()
