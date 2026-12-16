# OCRTranslate：Windows 离线 OCR 与翻译

**[下载 Windows x64 体验版](https://github.com/MrJoker06/OCRTranslate/releases/latest)**

下载 Releases 的 `OCRTranslate-4GB.zip`（约 624 MiB）。完整解压后，双击 `OCRTranslate.exe`。不要只复制 EXE；相邻的 `_internal`、`assets` 和 `tools` 等目录应保持原位。目标系统无需另装 Python。

- **基础模式**：输入、粘贴或框选屏幕，识别后的文字可编辑并直接重译。
- **文档模式**：预览 PDF、DOCX、PPTX、Markdown 等，可缩放和框选，原文可编辑。Office 文件是简化预览，复杂版式建议先转 PDF。
- **离线翻译**：默认模型已随包提供。Hy-MT3 GGUF 不在此压缩包中，可另外获取并导入。使用方式见 [运行说明](运行说明.md)；批处理见 [CLI 说明](README-CLI.md)。

以下为本地构建说明。模型来源及校验信息见 [model-manifest.json](model-manifest.json)，第三方许可文件随各组件提供。


在 Windows 10/11 x64 上构建后，双击 `OCRTranslate.exe` 打开图形界面。支持框选屏幕、粘贴文字，以及导入图片、扫描 PDF、带文字层的 PDF 和 UTF-8 文本。处理结果在左右两栏显示，可复制或保存为 UTF-8 TXT。

## 图形界面

基础模式标题下方显示 [使用提示.txt](使用提示.txt) 的内容。打包时会将这个文件复制到 `OCRTranslate.exe` 旁边。打包后可以直接修改这份文本，无需重新编译。

1. 选择 **源语言** 和 **目标语言**。简体中文、日语、韩语、法语、英语都可以作为源语言或目标语言。关闭 **启用翻译** 时，程序只提取原文。
2. 点击 **框选屏幕…**，或在工具窗口内按 `Ctrl+Shift+S`。工具窗口会先隐藏，在屏幕上拖动鼠标，松开后立即处理。按 `Esc` 或右键取消。
3. 也可以点击 **打开文件…**，或在左栏粘贴文字，再点击 **开始处理**。已框选的选区可以换语向后点 **开始处理** 重跑。点 **清除** 可回到手动文字输入。
4. 左栏显示原文，右栏显示译文。用各栏的 **复制** 按钮，或点击 **保存结果…** 导出。截图选区在内存中处理，不需要先保存成图片。

**五种语言的 20 个方向共用一个 M2M100 418M INT8 翻译模型。** 例如日语 → 简体中文、韩语 → 法语，都由该模型直接生成目标语言。界面显示源语言和目标语言的直译路径。OCR 引擎先从图片或扫描页提取文字，所以只提取原文时可以关掉翻译。

## 构建 Windows EXE

联网构建机安装 **Python 3.12 x64**，保留安装程序中的 Tcl/Tk 组件。运行机使用随包发布的 Python 和 Tcl/Tk。需要时可提前安装 [Microsoft Visual C++ x64 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)。

### 双击编译 4 GB 版

双击项目根目录的 [一键编译.cmd](一键编译.cmd)。脚本构建内置 M2M100 的 4 GB 版，自动测试 OCR、翻译和图形界面。通过后会打开 `dist\日期-时间-毫秒\`，其中的 `OCRTranslate-4GB.zip` 可直接分发。每次使用新目录，失败时窗口会保留错误信息。运行 `.\一键编译.cmd -NoOpen` 可跳过打开目录。

默认使用下方的标准构建流程，首次运行可能需要联网。已按离线构建说明准备好 `prepared-assets` 和 `wheelhouse` 的电脑可以直接双击编译。

如果已有装齐本项目固定版本依赖的 Python 3.12 x64 环境和完整模型，可在根目录新建 `Build.local.psd1`，填入本机路径。这个文件由 Git 忽略。

```powershell
@{
    BuildPython = 'D:\OCRBuild\venv\Scripts\python.exe'
    Assets = 'D:\OCRTranslate-4GB\assets'
}
```

找到上述环境和模型时，脚本会跳过安装和下载，仍会校验模型并运行自检。若环境已清理，脚本会退回标准构建流程。需要指定标准构建所用的解释器时，在同一配置中增加一行 `PythonExe = 'C:\Python312\python.exe'`。含中文路径的配置文件请保存为带 BOM 的 UTF-8。

### 手动选择构建参数

解压项目，在当前目录打开 PowerShell。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Build-Windows.ps1 -Profile 4
```

脚本会下载并校验依赖和模型，打包 GUI 与命令行程序，并自动测试 GUI 的文本和内存图像输入、多语言 OCR、混合 PDF、日中和韩法直译。通过后会生成：

```text
dist\OCRTranslate-4GB\OCRTranslate.exe
dist\OCRTranslate-4GB\OCRTranslateCLI.exe
dist\OCRTranslate-4GB.zip
```

把分发 ZIP 或整目录复制到离线机。运行时需要保留 `_internal` 和 `assets`。默认查找 `py -3.12`，可通过 `-PythonExe 'C:\Python312\python.exe'` 指定解释器。重复出包时可以用 `-OutputDirectory .\dist-2` 指定新目录。

| 档位 | OCR | 翻译及 OCR 模型磁盘占用 |
| --- | --- | ---: |
| 4 GB，默认 | PP-OCRv6 small，韩语用 PP-OCRv5 Korean | 约 516 MiB |
| 8 GB | PP-OCRv6 small，韩语用 PP-OCRv5 Korean | 约 516 MiB |
| 2 GB | 按源语言选择 Tesseract 5 fast 语言数据 | 约 484 MiB |

首次构建下载约 473 MiB 的统一翻译模型，脚本按固定版本和 SHA-256 校验。表中空间是翻译与 OCR 模型文件的合计，程序和运行库另计。统一翻译模型在开启翻译时按需加载，切换语向时复用。2 GB 档需要构建机提供 x64 Tesseract 5，脚本将程序、相邻 DLL 和语言包一起打入分发包。见 [Tesseract Windows 下载说明](https://tesseract-ocr.github.io/tessdoc/Downloads.html)。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Build-Windows.ps1 -Profile 8
powershell -NoProfile -ExecutionPolicy Bypass -File .\Build-Windows.ps1 -Profile 2 -TesseractDir 'C:\Program Files\Tesseract-OCR'
```

## 构建机需要断网时

先在联网 Windows x64 电脑准备 wheel 和模型。以下示例为 4 GB。

```powershell
py -3.12 -m venv .\prep
.\prep\Scripts\python.exe -m pip download --only-binary=:all: -r .\requirements-standard.txt -r .\requirements-build.txt -d .\wheelhouse
.\prep\Scripts\python.exe -m pip install --no-index --find-links .\wheelhouse -r .\requirements-standard.txt
.\prep\Scripts\python.exe .\prepare_assets.py --assets .\prepared-assets --profile 4
```

复制项目目录、`wheelhouse` 和本版准备出的 `prepared-assets`，在离线 Windows x64 构建机运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Build-Windows.ps1 -Profile 4 -Wheelhouse .\wheelhouse -Assets .\prepared-assets
```

准备 8 GB 版时改为 `-Profile 8`。准备 2 GB 版时使用 `requirements-lite.txt`，并复制 Tesseract 运行目录。推理只使用本机模型。

## 命令行

```powershell
.\OCRTranslateCLI.exe .\samples\ja_sample.png --direction ja-zh --output .\日语译文.jsonl
.\OCRTranslateCLI.exe .\samples\ko_sample.png --ocr-only --source-language ko
.\OCRTranslateCLI.exe --text "Le fichier a été enregistré." --direction fr-en
```

命令行保留逐页 JSONL、文字框和置信度。扫描件有不完整文字层时，可加 `--force-ocr`。脚本按页渲染 PDF，尽量限制长文档的图像占用。

## 验证与模型来源

五种语言的 20 个语向用同一套模型做了 Linux 断网样例验证。4 GB 配置处理 20 个语向、4 张截图和 4 页 PDF 的一次连续测试中，应用进程的峰值 RSS 约 1.2 GiB。原生 Windows 的运行结果以构建脚本的出包检查为准。测试里的 FAB 专业词「ロット」被误译成过「彩票」，界面保留原文供核对。

- 基础模型为 Meta 发布的 [M2M100 418M](https://huggingface.co/facebook/m2m100_418M)。本版采用 [myDubber 的 CTranslate2 INT8 转换版](https://huggingface.co/mydubber-org/m2m100-418M-ct2-int8)，固定到 `71ff251591f41fa743595db5577a144460d77296`，许可随模型分发。
- 标准 OCR 使用 [RapidOCR 模型列表](https://rapidai.github.io/RapidOCRDocs/main/en/model_list/) 中的 PP-OCRv6 small 和 PP-OCRv5 Korean。轻量档使用 [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0)。
- Windows 打包使用 [PyInstaller](https://www.pyinstaller.org/en/stable/)。两个入口共用运行库和模型目录。

## 两种模式（离线）
- 基础模式用于直接输入、粘贴或框选屏幕后翻译。识别出的文字可编辑，点开始会直接翻译改过的文字。基础模式不导入文件。
- 文档模式统一打开 PDF、DOCX、PPTX、UTF-8 Markdown/TXT 和 PNG、JPG、WebP、BMP、TIFF 图片。左边预览，右边可编辑当前页的原文和译文显示区。「翻译当前原文」不会重新识别。两种模式各自保留内容，不会写回原文件。
- 拖动预览缩放滑块可切换 25%–400%；按住 Ctrl 滚动鼠标以光标处为中心缩放。滚轮上下滚动，Shift+滚轮横向滚动；也可拖滚动条。点击「适合窗口」恢复整页。当预览区获得焦点时，也可用 Ctrl++ / Ctrl+- / Ctrl+0。
- 在预览中拖动框选后，点「识别框选区」。缩放不会改变框选区域。
- DOCX/PPTX 是离线简化预览，不能完整复现 Office 字体、分页、复杂图形或动画。旧版 DOC/PPT 或需要原版式时，可先另存为 PDF。


## 两个离线翻译引擎
- 顶部「翻译引擎」在基础模式和文档模式共用。M2M100 快速版默认选中，开箱可用；OCR 识别不受引擎影响。
- 可选高质量：从 [腾讯官方模型页](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) 获取 Hy-MT3-1.8B 的 GGUF 量化文件（建议 Q4_K_M，约 1.35 GB），点击「导入并启用 GGUF」选择本机文件。程序只保存路径，不复制、不联网，不把模型打入基础包。
- 首次翻译需要加载模型，CPU 速度因设备而异。模型挪动后要重新导入。可随时切回 M2M100；不要在任务运行时切换。
- 重新编译时，PowerShell -LlamaArchive 接收官方 llama.cpp b13004 Windows x64 CPU ZIP（脚本验证其 SHA-256）；没有此参数只构建 M2M100 可独立使用的基础版本。

