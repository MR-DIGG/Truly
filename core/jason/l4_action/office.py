"""Word and Excel files as text (ADR-0017 §6), with the standard library: both are zip files of XML.

Reading is capped so a hostile file can't blow up memory (a zip can claim any size), and macros, links and
embedded objects are never opened: only the text parts are read.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_PART_BYTES = 30_000_000        # uncompressed size of any one XML part
MAX_ROWS = 300
MAX_COLS = 40
MAX_SHEETS = 5
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


class OfficeError(Exception):
    pass


def _part(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise OfficeError(f"part of this file is too big to read ({info.file_size // 1_000_000} MB of XML)")
    data = z.read(info)
    if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data[:4000]:
        raise OfficeError("this file has XML features I don't read (it may be damaged or crafted)")
    return ET.fromstring(data)


def _open(p: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(p)
    except zipfile.BadZipFile:
        raise OfficeError(f"{p.name} isn't a valid {p.suffix[1:].upper()} file (or it's password-protected)") from None


def docx_text(p: Path) -> str:
    with _open(p) as z:
        root = _part(z, "word/document.xml")
        if root is None:
            raise OfficeError(f"{p.name} has no document text in it")
        out = []
        for para in root.iter(f"{W}p"):
            bits = []
            for el in para.iter():
                if el.tag == f"{W}t" and el.text:
                    bits.append(el.text)
                elif el.tag == f"{W}tab":
                    bits.append("\t")
                elif el.tag in (f"{W}br", f"{W}cr"):
                    bits.append("\n")
            out.append("".join(bits))
        text = "\n".join(out)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def xlsx_text(p: Path) -> str:
    """Each sheet as tab-separated rows (values as Excel last calculated them)."""
    with _open(p) as z:
        shared: list[str] = []
        sst = _part(z, "xl/sharedStrings.xml")
        if sst is not None:
            for si in sst.iter(f"{S}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{S}t")))
        wb = _part(z, "xl/workbook.xml")
        rels = _part(z, "xl/_rels/workbook.xml.rels")
        if wb is None:
            raise OfficeError(f"{p.name} has no workbook in it")
        targets = {}
        if rels is not None:
            for r in rels:
                targets[r.get("Id")] = r.get("Target", "")
        sheets = []
        for sh in wb.iter(f"{S}sheet"):
            t = targets.get(sh.get(f"{R}id"), "")
            t = t.lstrip("/")
            path = t if t.startswith("xl/") else "xl/" + t
            sheets.append((sh.get("name", "Sheet"), path))
        out = []
        for name, path in sheets[:MAX_SHEETS]:
            root = _part(z, path)
            if root is None:
                continue
            rows = []
            for row in root.iter(f"{S}row"):
                cells: dict[int, str] = {}
                for c in row.iter(f"{S}c"):
                    col = _col(c.get("r", "A"))
                    if col >= MAX_COLS:
                        continue
                    t = c.get("t", "")
                    v = c.find(f"{S}v")
                    if t == "s" and v is not None and v.text and v.text.isdigit() and int(v.text) < len(shared):
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(f"{S}t"))
                    elif t == "b" and v is not None:
                        val = "TRUE" if v.text == "1" else "FALSE"
                    else:
                        val = v.text if v is not None and v.text else ""
                    cells[col] = val.replace("\t", " ").replace("\n", " ")
                if cells:
                    width = max(cells) + 1
                    rows.append("\t".join(cells.get(i, "") for i in range(width)))
                if len(rows) >= MAX_ROWS:
                    rows.append(f"(only the first {MAX_ROWS} rows are shown)")
                    break
            out.append(f"## Sheet: {name}\n" + ("\n".join(rows) or "(empty)"))
        if len(sheets) > MAX_SHEETS:
            out.append(f"(and {len(sheets) - MAX_SHEETS} more sheets)")
        return "\n\n".join(out)
