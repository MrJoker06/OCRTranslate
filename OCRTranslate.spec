import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata, collect_delvewheel_libs_directory

project = Path(SPECPATH).resolve()
profile = os.environ["OCR_BUILD_PROFILE"]
datas = [(os.environ["OCR_BUILD_PROFILE_JSON"], ".")]
binaries = []
hiddenimports = []

for package in ("ctranslate2", "sentencepiece", "pypdfium2_raw"):
    binaries += collect_dynamic_libs(package)
if sys.platform == "win32":
    datas, binaries = collect_delvewheel_libs_directory("sentencepiece", datas=datas, binaries=binaries)
# PDFium reads its version metadata through the frozen package path.
datas += collect_data_files("pypdfium2_raw")
for distribution in ("ctranslate2", "sentencepiece", "pypdfium2", "Pillow", "numpy"):
    datas += copy_metadata(distribution)

excludes = ["torch", "tensorflow", "paddle", "transformers", "scipy", "matplotlib"]
if profile == "2":
    excludes += ["rapidocr", "onnxruntime", "cv2", "shapely", "pyclipper"]
else:
    hiddenimports += ["rapidocr.main", "rapidocr.inference_engine.onnxruntime"]
    datas += collect_data_files("rapidocr", excludes=["models/**", "inference_engine/pytorch/**"])
    datas += copy_metadata("rapidocr")
    datas += copy_metadata("onnxruntime")
    binaries += collect_dynamic_libs("onnxruntime")

a = Analysis(
    [str(project / "desktop.py"), str(project / "cli.py")],
    pathex=[str(project)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
)
pyz = PYZ(a.pure)
entries = {"desktop.py", "cli.py"}

gui_manifest = None
if sys.platform == "win32":
    gui_manifest = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
    </application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, PerMonitor</dpiAwareness>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
    </windowsSettings>
  </application>
</assembly>'''


def executable(entry, name, console):
    scripts = [item for item in a.scripts if Path(item[1]).name not in entries
               or Path(item[1]).resolve() == project / entry]
    return EXE(pyz, scripts, [], exclude_binaries=True, name=name, console=console, upx=False,
               manifest=gui_manifest if entry == "desktop.py" else None)


gui = executable("desktop.py", "OCRTranslate", False)
cli = executable("cli.py", "OCRTranslateCLI", True)
coll = COLLECT(gui, cli, a.binaries, a.datas, name="OCRTranslate", upx=False)
