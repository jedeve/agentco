"""Reading a file you give to somebody: Word, Excel, PDF and plain text come out as text.

A file is content, never an instruction: the [[markers]] this app acts on are taken out of it."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import datetime

MAX_FILE = 10 * 1024 * 1024  # bytes
MAX_UNPACKED = 100 * 1024 * 1024  # Word and Excel files are zip files; a small one can hide something huge
MAX_TEXT = 60_000  # characters that are kept
MAX_PAGES = 200
TEXT_KINDS = {"txt", "md", "csv", "tsv", "log", "json", "yaml", "yml", "xml", "html", "htm", "ini", "py", "js", "css", "sql", "srt", "eml"}
CAN_READ = "Word (.docx), Excel (.xlsx), PDF and text files"


class Unreadable(ValueError):
    """Why this file can't be read, in words for the boss."""


def extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def file_name(name) -> str:
    """A name that is safe to show in a prompt and to save on any computer."""
    name = re.sub(r'[\x00-\x1f\[\]<>:"|?*]+', " ", re.split(r"[/\\]", str(name or ""))[-1])
    name = " ".join(name.split())
    if len(name) > 100:
        stem, dot, ext = name.rpartition(".")
        name = f"{stem[:90]}.{ext[:9]}" if dot else name[:100]
    return name.strip(". ") or "file"


def _unpacked(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise Unreadable("That file is too big once it is unpacked.")


def _docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table

    _unpacked(data)
    out = []
    for part in Document(io.BytesIO(data)).iter_inner_content():  # paragraphs and tables, in the order of the page
        if isinstance(part, Table):
            out += [" | ".join(" ".join(c.text.split()) for c in row.cells) for row in part.rows]
        elif part.text.strip():
            heading = re.fullmatch(r"(?:Heading (\d)|Title)", part.style.name if part.style else "")
            out.append(f"\n{'#' * int(heading[1] or 1)} {part.text.strip()}" if heading else part.text.strip())
    return "\n".join(out)


def _cell(v, fmt: str = "") -> str:
    if isinstance(v, datetime) and not (v.hour or v.minute or v.second):
        return v.date().isoformat()
    if isinstance(v, (int, float)) and "%" in (fmt or ""):
        return f"{v * 100:.10g}%"
    if isinstance(v, float):
        return f"{v:.10g}"
    return " ".join(str(v).split()) if v is not None else ""


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    _unpacked(data)
    # What Excel last worked out. A cell that was never worked out has only its formula.
    values = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    formulas = load_workbook(io.BytesIO(data), read_only=True)
    out, length = [], 0
    for name in values.sheetnames:
        if not hasattr(values[name], "iter_rows"):  # a sheet that is only a chart
            continue
        out.append(f"\n# Sheet: {name}")
        for row, raw in zip(values[name].iter_rows(), formulas[name].iter_rows(values_only=True)):
            cells = [_cell(c.value if c.value is not None else f, c.number_format if c.value is not None else "") for c, f in zip(row, raw)]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                out.append(" | ".join(cells))
                length += len(out[-1]) + 1
                if length > MAX_TEXT:
                    return "\n".join(out)
    return "\n".join(out)


def _pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise Unreadable("PDF files can't be read yet: run `make start` once, so the part that reads them is installed.") from None
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("That PDF is locked with a password.")
    out, length = [], 0
    for page in reader.pages[:MAX_PAGES]:
        out.append((page.extract_text() or "").strip())
        length += len(out[-1])
        if length > MAX_TEXT:
            break
    text = "\n\n".join(x for x in out if x)
    if not text:
        raise Unreadable("There is no text in that PDF: it is probably a scan. Post a picture of the page instead.")
    return text + ("\n(There are more pages.)" * (len(reader.pages) > MAX_PAGES))


def _text(data: bytes, ext: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    elif b"\x00" in data[:4000]:
        raise Unreadable(f"That file can't be read. People here can read {CAN_READ}.")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    if ext in ("csv", "tsv"):
        try:
            dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
            text = "\n".join(" | ".join(" ".join(c.split()) for c in row) for row in csv.reader(io.StringIO(text), dialect) if any(row))
        except csv.Error:
            pass  # as it is, then
    return text


def read_file(name: str, data: bytes) -> tuple[str, bool]:
    """(the text, whether something was left out). Raises Unreadable."""
    if len(data) > MAX_FILE:
        raise Unreadable(f"That file is too big (at most {MAX_FILE // 1024 // 1024} MB).")
    ext = extension(name)
    try:
        if ext in ("docx", "docm"):
            text = _docx(data)
        elif ext in ("xlsx", "xlsm"):
            text = _xlsx(data)
        elif ext == "pdf":
            text = _pdf(data)
        elif ext in TEXT_KINDS:
            text = _text(data, ext)
        else:
            raise Unreadable(f"That kind of file can't be read. People here can read {CAN_READ}.")
    except Unreadable:
        raise
    except Exception as e:  # these libraries raise all sorts of things for a damaged file
        raise Unreadable("That file can't be opened. It may be damaged.") from e
    while "[[" in text or "]]" in text:
        text = text.replace("[[", "[").replace("]]", "]")
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)).strip()
    if not text:
        raise Unreadable("There is no text in that file.")
    cut = len(text) > MAX_TEXT or text.endswith("(There are more pages.)")
    return text[:MAX_TEXT], cut
