"""Read-only, local document previews for the desktop application."""
from __future__ import annotations

import io
import os
import posixpath
import re
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError


IMAGE_SUFFIXES = frozenset({".png", ".jpeg", ".jpg", ".webp", ".bmp", ".tif", ".tiff"})
DOCUMENT_SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".md", ".markdown", ".txt"}) | IMAGE_SUFFIXES
MAX_UPLOAD_PIXELS = 40_000_000
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
INK = "#172637"
MAX_XML = 12 * 1024 * 1024
MAX_IMAGE = 32 * 1024 * 1024
MAX_DOC_TEXT = 4 * 1024 * 1024
MAX_SLIDES = 2000
MAX_WORD_BLOCKS = 20000


@dataclass
class PreviewPage:
    image: Image.Image
    text: str
    ocr_images: tuple[Image.Image, ...] = ()


@dataclass
class _Block:
    text: str = ""
    part: str = ""
    size: int = 25
    bold: bool = False
    page_break: bool = False


def _bytes(archive, part, limit):
    info = archive.getinfo(part)
    if info.file_size > limit:
        raise ValueError("文档中的单个内容过大，无法安全预览。")
    return archive.read(info)


def _xml(archive, part):
    data = _bytes(archive, part, MAX_XML)
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise ValueError("不支持包含 XML 外部声明的文档。")
    return ET.fromstring(data)


def _rels(archive, part):
    root_dir, name = posixpath.split(part)
    try:
        root = _xml(archive, posixpath.join(root_dir, "_rels", name + ".rels"))
    except KeyError:
        return {}
    result = {}
    for element in root:
        kind = element.get("Type", "").rsplit("/", 1)[-1]
        target = element.get("Target", "")
        if element.get("TargetMode", "").lower() == "external" or not target or ":" in target or "\\" in target:
            continue
        full = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(root_dir, target))
        if not full.startswith("../") and full != "..":
            result[element.get("Id")] = (kind, full)
    return result


def _picture(archive, part):
    if not part or Path(part).suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}:
        return None
    try:
        with Image.open(io.BytesIO(_bytes(archive, part, MAX_IMAGE))) as source:
            if source.width * source.height > 30_000_000:
                return None
            source = ImageOps.exif_transpose(source)
            source.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
            if "A" in source.getbands() or "transparency" in source.info:
                rgba = source.convert("RGBA")
                base = Image.new("RGB", rgba.size, "white")
                base.paste(rgba, mask=rgba.getchannel("A"))
                return base
            return source.convert("RGB")
    except (KeyError, UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return None


@lru_cache(maxsize=100)
def _font(size, script="en", bold=False):
    win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = {
        "ko": ["malgunbd.ttf" if bold else "malgun.ttf"],
        "ja": ["YuGothB.ttc" if bold else "YuGothR.ttc", "meiryo.ttc"],
        "zh": ["msyhbd.ttc" if bold else "msyh.ttc"],
        "en": ["segoeuib.ttf" if bold else "segoeui.ttf", "arial.ttf"],
    }[script]
    for name in [*candidates, "msyh.ttc"]:
        if (win / name).is_file():
            return ImageFont.truetype(str(win / name), size)
    for name in ("DejaVuSans.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _pick_font(text, size, bold=False):
    script = "ko" if re.search(r"[\uac00-\ud7af]", text) else (
        "ja" if re.search(r"[\u3040-\u30ff]", text) else ("zh" if re.search(r"[\u3400-\u9fff]", text) else "en"))
    return _font(size, script, bold)


def _lines(value, font, width):
    # Wrap CJK without spaces as well as long URLs, while retaining ordinary words.
    for row in value.expandtabs(4).split("\n"):
        carry = ""
        for token in re.findall(r"\s+|[^\s\u3000-\u9fff]+|[\u3000-\u9fff]", row):
            if font.getlength(carry + token) <= width:
                carry += token
                continue
            if carry.strip():
                yield carry.rstrip()
                carry = ""
            token = token.lstrip()
            for ch in token:
                if carry and font.getlength(carry + ch) > width:
                    yield carry.rstrip()
                    carry = ""
                carry += ch
        yield carry.rstrip()


def _compose(blocks, archive=None, *, width=850, height=1120):
    visual = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(visual)
    y = 42
    texts, images = [], []
    try:
        for block in blocks:
            if block.part:
                source = _picture(archive, block.part)
                if source is not None:
                    thumb = source.copy()
                    thumb.thumbnail((width - 84, max(40, min(410, height-y-46))), Image.Resampling.LANCZOS)
                    visual.paste(thumb, (42, y))
                    y += thumb.height + 15
                    thumb.close()
                    images.append(source)
                continue
            if not block.text:
                y += 12
                continue
            texts.append(block.text)
            font = _pick_font(block.text, block.size, block.bold)
            for line in _lines(block.text, font, width-84):
                if y + block.size + 8 > height - 32:
                    break
                draw.text((42, y), line, fill=INK, font=font)
                y += block.size + 9
            y += 12
        return PreviewPage(visual, "\n\n".join(texts), tuple(images))
    except Exception:
        visual.close()
        for image in images:
            image.close()
        raise


def _paginate(blocks, width=850):
    pages, page = [], []
    used = 0
    for block in blocks:
        if block.page_break:
            if page:
                pages.append(page)
                page, used = [], 0
            continue
        if block.part:
            segments = [block]
            costs = [430]
        else:
            font = _pick_font(block.text, block.size, block.bold)
            chunks = list(_lines(block.text, font, width-84))
            # Keep normal paragraphs intact; only split paragraphs longer than a full preview page.
            maximum = max(1, 914 // (block.size + 9))
            segments = [block] if len(chunks) <= maximum else [
                _Block("\n".join(chunks[k:k+maximum]), size=block.size, bold=block.bold)
                for k in range(0, len(chunks), maximum)]
            costs = [max(1, len(list(_lines(s.text, font, width-84))))*(s.size+9)+12 for s in segments]
        for segment, cost in zip(segments, costs):
            if page and used + cost > 975:
                pages.append(page)
                page, used = [], 0
            page.append(segment)
            used += cost
    if page or not pages:
        pages.append(page)
    return pages


def _word_blocks(archive):
    part = "word/document.xml"
    root = _xml(archive, part)
    rels = _rels(archive, part)
    body = root.find(W + "body")
    if body is None:
        raise ValueError("Word 文档没有可预览的正文。")
    count = 0
    for para in body.iter(W + "p"):
        count += 1
        if count > MAX_WORD_BLOCKS:
            raise ValueError("Word 文档过长，请拆分或另存为 PDF。")
        style_el = para.find(f"{W}pPr/{W}pStyle")
        style = style_el.get(W + "val", "").lower() if style_el is not None else ""
        heading = style.startswith(("heading", "title", "标题"))
        text = []
        if para.find(f"{W}pPr/{W}pageBreakBefore") is not None:
            yield _Block(page_break=True)
        for item in para.iter():
            if item.tag == W + "t":
                text.append(item.text or "")
            elif item.tag == W + "tab":
                text.append("\t")
            elif item.tag in (W + "br", W + "cr"):
                if item.get(W + "type") == "page":
                    if text:
                        yield _Block("".join(text), size=32 if heading else 24, bold=heading)
                        text = []
                    yield _Block(page_break=True)
                else:
                    text.append("\n")
            elif item.tag == A + "blip":
                kind, target = rels.get(item.get(R + "embed"), ("", ""))
                if kind == "image":
                    if text:
                        yield _Block("".join(text), size=32 if heading else 24, bold=heading)
                        text = []
                    yield _Block(part=target)
        if text:
            yield _Block("".join(text), size=32 if heading else 24, bold=heading)


def _markdown_blocks(path):
    if path.stat().st_size > MAX_DOC_TEXT:
        raise ValueError("Markdown 文档过长，请拆分后预览。")
    raw = path.read_text(encoding="utf-8-sig")
    fenced = False
    paragraph = []
    for line in raw.splitlines():
        if line.lstrip().startswith(("~~~~", "~~~", chr(96)*3)):
            if paragraph:
                yield _Block("\n".join(paragraph), size=18 if fenced else 24)
                paragraph = []
            fenced = not fenced
            continue
        if fenced:
            paragraph.append(line)
            continue
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.*)", line)
        if match:
            if paragraph:
                yield _Block("\n".join(paragraph), size=24)
                paragraph = []
            yield _Block(match.group(2), size=max(26, 40-len(match.group(1))*3), bold=True)
        elif line.strip():
            # Only visual/prose text: no remote images, links or HTML execution.
            line = re.sub(r"!?\[([^\]\n]*)\]\([^\n)]*\)", r"\1", line)
            line = re.sub(r"^(\s*)[-+*]\s+", r"\1• ", line)
            line = re.sub(r"(\*\*|__)(.+?)\1", r"\2", line)
            paragraph.append(line)
        elif paragraph:
            yield _Block("\n".join(paragraph), size=24)
            paragraph = []
    if paragraph:
        yield _Block("\n".join(paragraph), size=18 if fenced else 24)


def _slide_text(shape):
    rows = []
    for para in shape.iter(A + "p"):
        text = []
        for item in para.iter():
            if item.tag == A + "t":
                text.append(item.text or "")
            elif item.tag == A + "br":
                text.append("\n")
        if text:
            rows.append("".join(text))
    return "\n".join(rows)


def _slide(archive, part, emu):
    root = _xml(archive, part)
    rels = _rels(archive, part)
    width = 1120
    height = max(400, min(1450, round(width * emu[1] / emu[0])))
    visual = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(visual)
    text_blocks, images = [], []
    scale_x, scale_y = width / emu[0], height / emu[1]
    fallback_y = 36
    tree = root.find(f"{P}cSld/{P}spTree")
    for index, node in enumerate(list(tree) if tree is not None else []):
        if node.tag not in {P+"sp", P+"pic", P+"graphicFrame", P+"grpSp", P+"cxnSp"}:
            continue
        xfrm = node.find(f"{P}spPr/{A}xfrm")
        if xfrm is None:
            xfrm = node.find(P+"xfrm")
        offset = xfrm.find(A+"off") if xfrm is not None else None
        extent = xfrm.find(A+"ext") if xfrm is not None else None
        if offset is not None and extent is not None:
            try:
                x, y = round(int(offset.get("x", 0))*scale_x), round(int(offset.get("y", 0))*scale_y)
                w, h = round(int(extent.get("cx", 0))*scale_x), round(int(extent.get("cy", 0))*scale_y)
                x, y = max(0, min(width-1, x)), max(0, min(height-1, y))
            except ValueError:
                x, y, w, h = 42, fallback_y, width-84, 120
        else:
            x, y, w, h = 42, fallback_y, width-84, 120
            fallback_y += 112
        value = _slide_text(node)
        if value.strip():
            text_blocks.append((y, x, index, value))
            font_size = 25
            run_format = next(node.iter(A+"rPr"), None)
            if run_format is not None and (run_format.get("sz", "").isdigit()):
                font_size = max(12, min(56, round(int(run_format.get("sz")) * width / emu[0] * 127)))
            font = _pick_font(value, font_size)
            at = y+4
            for line in _lines(value, font, max(25, min(width-x-5, w-8))):
                if at+font_size >= min(height, y+max(55,h)):
                    break
                draw.text((x+4, at), line, font=font, fill=INK)
                at += font_size+7
        for child in node.iter(A+"blip"):
            kind, target = rels.get(child.get(R+"embed"), ("", ""))
            if kind != "image":
                continue
            original = _picture(archive, target)
            if original is None:
                continue
            thumb = original.copy()
            thumb.thumbnail((max(1,min(w,width-x)), max(1,min(h,height-y))), Image.Resampling.LANCZOS)
            visual.paste(thumb, (x,y))
            thumb.close()
            images.append(original)
    return PreviewPage(visual, "\n\n".join(item[3] for item in sorted(text_blocks)), tuple(images))


class PreviewDocument:
    def __init__(self, label, count, get_page, close=lambda: None):
        self.label, self.count = label, count
        self._get, self._close = get_page, close

    def get_page(self, index):
        if not 0 <= index < self.count:
            raise IndexError(index)
        return self._get(index)

    def close(self):
        close, self._close = self._close, lambda: None
        close()


def _text_preview(path):
    if path.stat().st_size > MAX_DOC_TEXT:
        raise ValueError("TXT 文件过大，无法安全预览。")
    content = path.read_text(encoding="utf-8-sig")
    groups, group, rows = [], [], 0
    # Keep source whitespace intact in the editable panel; wrap only the preview.
    for line in content.splitlines(keepends=True):
        sections = [line[i:i+64] for i in range(0, len(line), 64)] or [""]
        for part in sections:
            if rows >= 26:
                groups.append("".join(group))
                group, rows = [], 0
            group.append(part)
            rows += 1
    if group or not groups:
        groups.append("".join(group))
    def make(index):
        text = groups[index]
        page = _compose([_Block(text, size=20)])
        page.text = text
        return page
    return PreviewDocument("节", len(groups), make)


def _image_preview(path):
    with Image.open(path) as source:
        count = source.n_frames if source.format == "TIFF" else 1
    if count > MAX_SLIDES:
        raise ValueError("图片页数过多，请分开导入。")
    def make(index):
        with Image.open(path) as source:
            source.seek(index)
            if source.width * source.height > MAX_UPLOAD_PIXELS:
                raise ValueError("图片过大（超过四千万像素），请缩小后再打开。")
            with ImageOps.exif_transpose(source) as oriented:
                if "A" in oriented.getbands() or "transparency" in oriented.info:
                    with oriented.convert("RGBA") as rgba:
                        image = Image.new("RGB", rgba.size, "white")
                        image.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    image = oriented.convert("RGB")
        return PreviewPage(image, "")
    return PreviewDocument("张", count, make)


def open_preview(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return _image_preview(path)
    if suffix == ".txt":
        return _text_preview(path)
    if suffix == ".pdf":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(path)
        if not len(pdf):
            pdf.close()
            raise ValueError("PDF 没有可预览的页面。")

        def get(index):
            page = pdf[index]
            try:
                layer = page.get_textpage()
                try:
                    value = layer.get_text_bounded().strip().replace("\r\n", "\n")
                    if not any(ch.isalnum() for ch in value):
                        value = ""
                    # A text-layer heading must not suppress OCR of screenshots elsewhere on the page.
                    areas = []
                    if value:
                        for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=1):
                            left, bottom, right, top = obj.get_bounds()
                            if right-left < 20 or top-bottom < 10:
                                continue
                            overlay = layer.get_text_bounded(left, bottom, right, top)
                            if not any(ch.isalnum() for ch in overlay):
                                areas.append((left, bottom, right, top))
                            if len(areas) >= 24:
                                break
                finally:
                    layer.close()
                w, h = page.get_size()
                bitmap = page.render(scale=min(2.6, 2100 / max(w,h)))
                try:
                    image = bitmap.to_pil().convert("RGB")
                    extras, seen = [], set()
                    if areas:
                        pos = bitmap.get_posconv(page)
                        for left, bottom, right, top in areas:
                            x1, y1 = pos.to_bitmap(left,bottom)
                            x2, y2 = pos.to_bitmap(right,top)
                            x0, x3 = max(0,min(x1,x2)), min(image.width,max(x1,x2))
                            y0, y3 = max(0,min(y1,y2)), min(image.height,max(y1,y2))
                            bounds = x0,y0,x3,y3
                            if x3-x0 >= 24 and y3-y0 >= 16 and bounds not in seen:
                                seen.add(bounds)
                                extras.append(image.crop(bounds))
                finally:
                    bitmap.close()
                return PreviewPage(image, value, tuple(extras))
            finally:
                page.close()

        return PreviewDocument("页", len(pdf), get, pdf.close)
    if suffix in {".md", ".markdown"}:
        pages = _paginate(_markdown_blocks(path))
        return PreviewDocument("节", len(pages), lambda idx: _compose(pages[idx]))
    if suffix not in {".docx", ".pptx"}:
        raise ValueError("文档预览支持 PDF、DOCX、PPTX 和 Markdown。")
    archive = zipfile.ZipFile(path)
    try:
        if suffix == ".docx":
            pages = _paginate(_word_blocks(archive))
            return PreviewDocument("节", len(pages), lambda idx: _compose(pages[idx], archive), archive.close)
        part = "ppt/presentation.xml"
        root = _xml(archive, part)
        rels = _rels(archive, part)
        parts = []
        for ref in root.findall(f"{P}sldIdLst/{P}sldId"):
            kind, target = rels.get(ref.get(R+"id"), ("", ""))
            if kind == "slide" and target.startswith("ppt/slides/"):
                parts.append(target)
        if not parts:
            raise ValueError("PowerPoint 文件没有可预览的幻灯片。")
        if len(parts) > MAX_SLIDES:
            raise ValueError("幻灯片过多，请拆分文件。")
        size = root.find(P+"sldSz")
        emu = (12192000, 6858000) if size is None else tuple(max(1, int(size.get(k, d))) for k,d in
                                                             (("cx",12192000),("cy",6858000)))
        return PreviewDocument("张", len(parts), lambda idx: _slide(archive, parts[idx], emu), archive.close)
    except Exception:
        archive.close()
        raise
