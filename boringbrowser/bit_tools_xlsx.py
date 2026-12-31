# SPDX-License-Identifier: GPL-3.0-only
"""Bounded first-sheet values from one allowlisted XLSX. No extraction or evaluation."""

import io
import json
import math
import os
import re
import stat
import zipfile
import zlib
from contextlib import ExitStack
from xml.etree import ElementTree as ET

from .settings import Error, check

_MIB = 1024**2
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_STRICT = "http://purl.oclc.org/ooxml/"
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


def _limit(ok):
    check(ok, "request_too_large", 413)


def _snapshot(name):
    """Open each component relative to its parent. Never follow a renamed link."""
    parts = name[1:].split("/")
    with ExitStack() as stack:
        directory = None
        for part in ("/", *parts[:-1]):
            directory = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            stack.callback(os.close, directory)
        before = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "forbidden", 403)
        fd = os.open(
            parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory
        )
        with os.fdopen(fd, "rb") as source:
            start = os.fstat(fd)
            check(
                os.path.samestat(before, start) and start.st_nlink == 1,
                "forbidden",
                403,
            )
            _limit(start.st_size <= 2 * _MIB)
            data = source.read(2 * _MIB + 1)
            end = os.fstat(fd)
            check(
                len(data) == start.st_size == end.st_size
                and start.st_ctime_ns == end.st_ctime_ns
                and end.st_nlink == 1,
                "operation_failed",
                409,
            )
            return data


class _Tree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = self.count = 0

    def doctype(self, *args):
        raise Error("invalid_request")

    def start(self, name, attributes):
        self.depth += 1
        self.count += 1
        _limit(self.depth <= 48 and self.count <= 100_000 and len(attributes) <= 128)
        return super().start(name, attributes)

    def end(self, name):
        self.depth -= 1
        return super().end(name)


def _part(book, name):
    info = book.getinfo(name)
    _limit(info.file_size <= 4 * _MIB)
    check(
        info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        and not info.flag_bits & 1
    )
    with book.open(info) as source:
        data = source.read(info.file_size + 1)
    check(len(data) == info.file_size)
    return ET.fromstring(data, parser=ET.XMLParser(target=_Tree()))


def _parts(book):
    names = book.namelist()
    _limit(len(names) <= 512 and sum(f.file_size for f in book.infolist()) <= 16 * _MIB)
    check(len(set(names)) == len(names))
    check(not any(n.lower().endswith("vbaproject.bin") for n in names))
    workbook = _part(book, "xl/workbook.xml")
    namespace, link = _SHEET, _LINK
    if workbook.tag == f"{{{_STRICT}spreadsheetml/main}}workbook":
        namespace, link = (
            _STRICT + "spreadsheetml/main",
            _STRICT + "officeDocument/relationships",
        )
    ns = "{" + namespace + "}"
    check(workbook.tag == ns + "workbook")
    first = workbook.find(f"{ns}sheets/{ns}sheet")
    check(first is not None)
    rid = first.attrib[f"{{{link}}}id"]
    relations = _part(book, "xl/_rels/workbook.xml.rels")
    targets = {}
    for rel in relations:
        kind = rel.get("Type")
        if rel.get("Id") == rid:
            check(kind == link + "/worksheet")
            part = "sheet"
        elif kind == link + "/sharedStrings":
            part = "strings"
        else:
            continue
        check(part not in targets and rel.get("TargetMode", "Internal") == "Internal")
        value = rel.attrib["Target"]
        name = value[1:] if value.startswith("/") else "xl/" + value
        # Resolve only package members in the workbook. Never follow links.
        check(re.fullmatch(r"xl/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.xml", name))
        targets[part] = name
    return ns, targets


def _text(item, ns):
    plain = item.find(ns + "t")
    if plain is not None:
        return plain.text or ""
    return "".join(t.text or "" for t in item.findall(f"{ns}r/{ns}t"))


def _value(cell, shared, ns):
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        item = cell.find(ns + "is")
        return _text(item, ns) if item is not None else None
    raw = cell.findtext(ns + "v")
    if raw is None:
        return None
    if kind in ("str", "d", "e"):
        return raw
    if not raw:
        return None
    if kind == "s":
        check(re.fullmatch(r"[0-9]{1,7}", raw) and int(raw) < len(shared))
        return shared[int(raw)]
    if kind == "b":
        check(raw in ("0", "1", "false", "true"))
        return raw in ("1", "true")
    check(kind == "n" and len(raw) <= 64)
    if re.fullmatch(r"-?[0-9]+", raw):
        return int(raw)
    check(re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", raw))
    value = float(raw)
    check(math.isfinite(value))
    return value


def _rows(book):
    ns, targets = _parts(book)
    shared = []
    if "strings" in targets:
        items = _part(book, targets["strings"])
        check(items.tag == ns + "sst")
        shared = [_text(item, ns) for item in items.findall(ns + "si")]
        del items
    sheet = _part(book, targets["sheet"])
    check(sheet.tag == ns + "worksheet")
    data = sheet.find(ns + "sheetData")
    check(data is not None)
    rows = []
    # Budget repeated references as output bytes, not compressed input bytes.
    width = encoded = 0
    for row in data.findall(ns + "row"):
        number = int(row.get("r", len(rows) + 1))
        check(number > len(rows))
        _limit(number <= 5000 and number * width <= 50_000)
        while len(rows) < number:
            rows.append([])
        current = rows[-1]
        for cell in row.findall(ns + "c"):
            col = len(current) + 1
            if "r" in cell.attrib:
                match = _CELL.fullmatch(cell.attrib["r"])
                check(match and int(match[2]) == number)
                col = 0
                for letter in match[1]:
                    col = 26 * col + ord(letter) - 64
            check(col > len(current))
            width = max(width, col)
            _limit(width <= 256 and number * width <= 50_000)
            value = _value(cell, shared, ns)
            encoded += len(json.dumps(value))
            _limit(encoded <= _MIB)
            current.extend([None] * (col - len(current) - 1))
            current.append(value)
    for row in rows:
        row.extend([None] * (width - len(row)))
    _limit(len(json.dumps(rows)) <= _MIB)
    return rows


def read_excel(name):
    try:
        payload = _snapshot(name)
    except OSError:
        raise Error("not_found", 404) from None
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as book:
            return _rows(book)
    except Error:
        raise
    except (
        ET.ParseError,
        KeyError,
        LookupError,
        OSError,
        ValueError,
        RuntimeError,
        EOFError,
        OverflowError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        raise Error("invalid_request") from None
