# -*- coding: utf-8 -*-
"""多格式年报文本的统一抽取层。

支持 pdf / txt / docx / md 四种格式，输出纯文本字符串；
文本清洗（零宽字符、乱码校验）与课程管线口径一致，保证
extract_mda.py 的多版式容错在抽取文本上仍然有效。
"""
from pathlib import Path

# 转码损坏阈值：源文件满屏 U+FFFD 的比例超过此值视为已损坏
BAD_RATIO = 0.02
# PDF 转文本常插零宽字符，肉眼看不到但会让标题匹配失败
ZERO_WIDTH = ["\u200b", "\u200c", "\u200d", "\ufeff"]


class TextExtractError(ValueError):
    """文本抽取失败（格式不支持、文件损坏等）。"""


def _decode_bytes(raw: bytes, source: str) -> str:
    """txt/md 的字节流解码：BOM 判 UTF-16，依次尝试 utf-8-sig / gb18030。"""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if text.count("\ufffd") / max(len(text), 1) > BAD_RATIO:
            raise TextExtractError(f"源文件已损坏：{source}")
        return text
    raise TextExtractError(f"无法解码：{source}")


def _clean(text: str) -> str:
    """去掉零宽字符与 U+FFFD，统一换行。"""
    for ch in ZERO_WIDTH:
        text = text.replace(ch, "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_txt(path: Path) -> str:
    return _clean(_decode_bytes(path.read_bytes(), str(path)))


def read_md(path: Path) -> str:
    return read_txt(path)


def read_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError as e:
        raise TextExtractError("缺少 python-docx：pip install python-docx") from e
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs]
    # 表格文本按行拼接（年报里大量指标在表格中）
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append("  ".join(cells))
    return _clean("\n".join(parts))


def read_pdf(path: Path) -> str:
    try:
        import pdfplumber
    except ImportError as e:
        raise TextExtractError("缺少 pdfplumber：pip install pdfplumber") from e
    parts = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            parts.append(page.extract_text() or "")
    text = _clean("\n".join(parts))
    if text.count("\ufffd") / max(len(text), 1) > BAD_RATIO:
        raise TextExtractError(f"PDF 抽取文本已损坏：{path}")
    return text


_READERS = {".pdf": read_pdf, ".txt": read_txt, ".docx": read_docx, ".md": read_md}

# 前端与台账可见的格式集合
SUPPORTED_FORMATS = tuple(ext.lstrip(".") for ext in _READERS)


def read_any(path: str | Path) -> str:
    """按扩展名分发抽取；不支持或文件不存在直接报错（不做兜底）。"""
    p = Path(path)
    if not p.exists():
        raise TextExtractError(f"文件不存在：{p}")
    reader = _READERS.get(p.suffix.lower())
    if reader is None:
        raise TextExtractError(f"不支持的格式 {p.suffix}（支持：{'/'.join(SUPPORTED_FORMATS)}）：{p}")
    return reader(p)
