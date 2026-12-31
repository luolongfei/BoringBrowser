# SPDX-License-Identifier: GPL-3.0-only
"""Only synthetic, temporary spreadsheet packages. No client or browser needed."""

import asyncio
import json
import os
import threading
import zipfile
from types import SimpleNamespace

import pytest

from boringbrowser import Error, bit_tools_xlsx, window_layout
from boringbrowser.api import API
from boringbrowser.bit_tools import BitTools
from boringbrowser.server import handle

_X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PATH = "/utils/readexcel"
_ROWS = """
<row r="1"><c t="s" r="A1"><v>0</v></c><c t="inlineStr" r="C1"><is><t>备注</t></is></c></row>
<row r="3"><c t="s" r="A3"><v>1</v></c><c t="b" r="B3"><v>1</v></c><c r="C3"><v>0</v></c></row>
<row><c><f>1+2</f><v>3</v></c><c><f>2+2</f></c><c t="n"><v>1.25e1</v></c></row>
"""
_WORDS = """
<si><r><t>测</t></r><r><t>试</t></r><rPh><t>excluded</t></rPh></si>
<si><t xml:space="preserve"> x </t></si>
"""


def book(
    path, rows=_ROWS, *, words=_WORDS, target="/xl/worksheets/form.xml", extra=None
):
    parts = {
        "xl/workbook.xml": f'<workbook xmlns="{_X}" xmlns:r="{_R}"><sheets>'
        '<sheet name="Test" sheetId="7" r:id="q"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="s" Type="{_R}/sharedStrings" Target="sharedStrings.xml"/>'
        f'<Relationship Id="q" Type="{_R}/worksheet" Target="{target}"/>'
        "</Relationships>",
        "xl/sharedStrings.xml": f'<sst xmlns="{_X}">{words}</sst>',
        "xl/worksheets/form.xml": f'<worksheet xmlns="{_X}"><sheetData>{rows}</sheetData></worksheet>',
        **(extra or {}),
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)


@pytest.fixture
def local(monkeypatch, tmp_path):
    allowed = tmp_path.resolve() / "测试.xlsx"
    monkeypatch.setenv("BB_BIT_EXCEL_FILES", json.dumps([str(allowed)]))
    monkeypatch.delenv("BB_BIT_PASTE_TARGETS", raising=False)
    monkeypatch.setattr(window_layout, "x11", lambda: True)
    drv = SimpleNamespace(store=SimpleNamespace(data={}), running={})
    return allowed, API(drv, None, desktop=True)


@pytest.mark.parametrize("path", [_PATH, "/autopaste"])
async def test_desktop_tools_require_local_wildcard_key(local, path, monkeypatch):
    name, api = local
    body = {"filepath": str(name)}
    remote = API(api.driver, None)
    with pytest.raises(Error, match="^desktop_disabled$"):
        await remote.dispatch(path, body, "*")
    for scope, admin in ((["default"], False), ("*", True)):
        with pytest.raises(Error, match="^forbidden$"):
            await api.dispatch(path, body, scope, admin)
    monkeypatch.delenv("BB_BIT_EXCEL_FILES")
    with pytest.raises(Error, match="^forbidden$"):
        await BitTools().dispatch(path, body, None)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        "[4]",
        '["relative.xlsx"]',
        '["/tmp//a.xlsx"]',
        '["/tmp/../other.xlsx"]',
        '["/tmp/other.xlsm"]',
        '["/tmp/a.xlsx\\u0000"]',
    ],
)
def test_invalid_allowlist_fails_at_startup(monkeypatch, raw):
    monkeypatch.setenv("BB_BIT_EXCEL_FILES", raw)
    with pytest.raises(Error, match="^invalid_request$"):
        BitTools()


async def test_first_sheet_rows_and_exact_grant(local, monkeypatch):
    name, api = local
    book(name)
    other = name.parent / "another.xlsx"
    monkeypatch.setenv("BB_BIT_EXCEL_FILES", json.dumps([str(other)]))
    data = {"filepath": str(name)}
    result, status = await handle(api, _PATH, data, "*", False)
    assert status == 200
    assert result == {
        "success": True,
        "data": [
            ["测试", None, "备注"],
            [None, None, None],
            [" x ", True, 0],
            [3, None, 12.5],
        ],
    }
    assert list(name.parent.iterdir()) == [name]
    # Unauthorized paths are never opened, even if the driver environment changes.
    monkeypatch.setattr(
        bit_tools_xlsx, "_snapshot", lambda _: pytest.fail("file lookup")
    )
    for invalid in (
        {},
        {"filepath": str(other)},
        {**data, "sheet": 2},
        {"filepath": []},
    ):
        result, status = await handle(api, _PATH, invalid, "*", False)
        assert status == 200 and not result["success"]
        assert result["code"] in ("forbidden", "invalid_request")
        assert str(name.parent) not in str(result)


async def test_rejects_non_regular_files_and_parent_alias(local):
    name, api = local
    other = name.parent / "fixture.xlsx"
    other.write_bytes(b"fixture")
    body = {"filepath": str(name)}
    for create in (
        lambda: name.symlink_to(other),
        lambda: os.link(other, name),
        lambda: os.mkfifo(name),
        name.mkdir,
    ):
        create()
        with pytest.raises(Error, match="^forbidden$"):
            await api.dispatch(_PATH, body, "*")
        if name.is_dir():
            name.rmdir()
        else:
            name.unlink()
    alternate = name.parent / "via-link"
    alternate.symlink_to(name.parent, target_is_directory=True)
    with pytest.raises(Error, match="^not_found$"):
        bit_tools_xlsx.read_excel(str(alternate / other.name))


@pytest.mark.parametrize(
    ("options", "error"),
    [
        (dict(rows="<row><c t='s'><v>123</v></c></row>"), "invalid_request"),
        (dict(rows="<row><c><v>NaN</v></c></row>"), "invalid_request"),
        (dict(rows="<row><c><v>1e3000</v></c></row>"), "invalid_request"),
        (dict(rows="<row><c r='A1'/><c r='A1'/></row>"), "invalid_request"),
        (dict(rows="<row><c r='A2'/></row>"), "invalid_request"),
        (dict(rows="<row r='5001'/>"), "request_too_large"),
        (dict(rows="<row><c r='IW1'/></row>"), "request_too_large"),
        (dict(rows="<row r='5000'><c r='K5000'/></row>"), "request_too_large"),
        (dict(target="../external.xml"), "invalid_request"),
        (dict(target="https://example.test/shared.xml"), "invalid_request"),
        (dict(extra={"xl/vbaProject.bin": b"ignored"}), "invalid_request"),
        (
            dict(
                extra={
                    "xl/workbook.xml": "<!DOCTYPE w [<!ENTITY a 'ignored'>]><w>&a;</w>"
                }
            ),
            "invalid_request",
        ),
        (dict(extra={"xl/workbook.xml": b"<unclosed>"}), "invalid_request"),
        (
            dict(extra={"xl/workbook.xml": "<d>" * 49 + "</d>" * 49}),
            "request_too_large",
        ),
        (
            dict(
                words="<si><t>" + "s" * 4096 + "</t></si>",
                rows="<row>" + ('<c t="s"><v>0</v></c>' * 256) + "</row>",
            ),
            "request_too_large",
        ),
    ],
)
async def test_bad_workbook_is_bounded_and_sanitized(local, options, error):
    name, api = local
    book(name, **options)
    result, status = await handle(api, _PATH, {"filepath": str(name)}, "*", False)
    assert status == 200
    assert result == {"success": False, "code": error, "msg": error}


async def test_rejects_non_zip_and_sparse_oversize_files(local):
    name, api = local
    body = {"filepath": str(name)}
    name.write_bytes(b"not an xlsx")
    with pytest.raises(Error, match="^invalid_request$"):
        await api.dispatch(_PATH, body, "*")
    with name.open("wb") as stream:
        stream.truncate(2 * 1024**2 + 1)
    with pytest.raises(Error, match="^request_too_large$"):
        await api.dispatch(_PATH, body, "*")


async def test_read_lock_covers_cancelled_worker(local, monkeypatch):
    name, api = local
    body = {"filepath": str(name)}
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    leave = threading.Event()

    def read(_):
        loop.call_soon_threadsafe(entered.set)
        assert leave.wait(5)
        return []

    monkeypatch.setattr(bit_tools_xlsx, "read_excel", read)
    task = asyncio.create_task(api.dispatch(_PATH, body, "*"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        with pytest.raises(Error, match="^too_many_requests$"):
            await api.dispatch(_PATH, body, "*")
    finally:
        leave.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await api.dispatch(_PATH, body, "*") == []
