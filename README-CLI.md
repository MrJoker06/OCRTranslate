# OCRTranslateCLI 使用说明

适用于 Windows x64 的 OCRTranslate 4GB 目录版。命令行版用 CPU 在本机处理，翻译使用内置 M2M100，不联网，不需要另外安装 Python。**CLI 不支持 Hy，不读取图形版的引擎设置。** 需要框选屏幕、预览 Word/PPT 或使用 Hy 时，请打开 `OCRTranslate.exe`。

## 1. 快速开始

完整解压，保留 EXE 旁的 `_internal` 和 `assets` 目录，不要只复制 EXE。打开 PowerShell，进入程序目录：

```powershell
Set-Location -LiteralPath 'D:\GPTDownload\Metis-OCR-Windows-4GB-20261205\OCRTranslate-4GB'
.\OCRTranslateCLI.exe --help
```

如果你把工具移到了别处，替换上面的目录。文件路径带空格时用引号包起来。

## 2. 常用命令

**直接翻译文字（英 → 中），不跑 OCR：**

```powershell
.\OCRTranslateCLI.exe --text "Please save the file." --direction en-zh
```

**只识别图片（英文），不翻译：**

```powershell
.\OCRTranslateCLI.exe ".\samples\en_normal.png" --ocr-only --source-language en
```

**识别图片并翻译（韩 → 中）：**

```powershell
.\OCRTranslateCLI.exe ".\samples\ko_sample.png" --direction ko-zh
```

**翻译 PDF 并保存结果：**

```powershell
.\OCRTranslateCLI.exe ".\samples\mixed.pdf" --direction en-zh --output "$env:USERPROFILE\ocr-pdf-result.jsonl"
```

PDF 默认优先读足够长的文本层，否则对页面做 OCR。如果想强制按图像识别，加 `--force-ocr`。混排 PDF 如果只读到了可选文字，可以试这个参数，但复杂排版仍要核对阅读顺序。CLI 输出文字与译文，不生成保留排版的译文 PDF。

支持 PDF、UTF-8 的 TXT/Markdown，以及 PNG、JPG/JPEG、WEBP、BMP、TIF/TIFF 图片。Markdown 作为文本读入，不保留译文排版。CLI 一次接收一个文件或一段 `--text`，两者不能同时传。不支持直接读取 DOCX/PPTX。

## 3. 输出是什么

默认在终端输出 UTF-8 **JSONL**，即每行一个 JSON 对象。PDF 每页一行。常用字段：

| 字段 | 含义 |
|---|---|
| `page` | 页码，从 1 开始 |
| `source` | 取词方式，例如 `text`、`image-ocr`、`pdf-text`、`pdf-ocr` |
| `text` | 原文或 OCR 结果 |
| `translation` | 译文；只识别时为空 |
| `blocks` | OCR 文字框；不经过 OCR 时通常为空 |

脚本如果只要译文，可以逐行解析：

```powershell
Get-Content -Encoding UTF8 -LiteralPath "$env:USERPROFILE\ocr-pdf-result.jsonl" |
    ForEach-Object { ($_ | ConvertFrom-Json).translation }
```

`--output` 的父目录须已存在，**同名输出会被覆盖**；不要把输出指向原始文件。调用结束后可读 `$LASTEXITCODE`：0 为正常退出，非 0 为报错。

## 4. 批量处理一个文件夹

下面处理一个目录直属的 PNG，不进入子目录。把输入路径改成自己的。每张图生成一个独立的 JSONL；已存在的结果会跳过。

```powershell
$inputDir = 'D:\待处理图片'
$outputDir = Join-Path $env:USERPROFILE 'ocr-batch-results'
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null

Get-ChildItem -LiteralPath $inputDir -File -Filter '*.png' | ForEach-Object {
    $outFile = Join-Path $outputDir ($_.Name + '.jsonl')
    if (-not (Test-Path -LiteralPath $outFile)) {
        $partial = "$outFile.partial"
        .\OCRTranslateCLI.exe $_.FullName --direction en-zh --output $partial
        if ($LASTEXITCODE -eq 0) {
            Move-Item -LiteralPath $partial -Destination $outFile
        } else {
            Write-Warning "处理失败：$($_.FullName)"
        }
    }
}
```

## 5. 参数速查

| 参数 | 用法 |
|---|---|
| `--direction en-zh` | 源语言在前，目标语言在后。默认英译中；可用 `zh` 中文、`en` 英文、`ja` 日文、`ko` 韩文、`fr` 法文 |
| `--ocr-only --source-language ko` | 只识别韩文。`--source-language` 只能和 `--ocr-only` 一起用；需要翻译时只设 `--direction` |
| `--upscale 2` | 小字识别不清时可尝试放大，仍受处理尺寸上限约束 |
| `--rotate-input 180` | 输入图像整体倒置时先旋转 180 度 |
| `--force-ocr` | PDF 即便有文本层也按页面图像识别 |
| `--threads 4` | 调整 CPU 线程数，可用 1–8 |
| `--assets 路径` | 指定模型资源目录；标准解压目录一般不需要 |
| `--profile 4` / `--ocr small` | 当前 4GB 成品只提供这个配置和 OCR 后端，通常都不需要手填 |
| `--help` | 查看当前 EXE 的完整参数 |

如果模型找不到，先检查 `assets` 有没有和 CLI 一起解压。中文在终端里显示乱码时，可以用 `--output` 写文件，再用支持 UTF-8 的编辑器打开。
