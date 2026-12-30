# SPDX-License-Identifier: GPL-3.0-only
# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools==4.61.1", "brotli==1.2.0"]
# ///
"""Regenerate the bundled UI subsets with `uv run tools/console_fonts.py`."""

from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

src = Path(__file__).resolve().parents[1] / "frontend/src"
out = src / "assets/fonts"
chars = set(range(0x20, 0x7F)) | set(range(0xFF01, 0xFF60))
chars.update(map(ord, "\u00a0·×–—‘’“”•…‰→←↑↓℃○●√✓≥≤⌘⇧↵\u3000、。「」《》【】暂无数据"))
for file in src.rglob("*"):
    if file.suffix in (".ts", ".vue", ".css"):
        chars.update(
            ord(c)
            for c in file.read_text(encoding="utf-8")
            if "\u4e00" <= c <= "\u9fff"
        )

for weight in ("regular", "semibold", "bold"):
    font = TTFont(
        src / "assets/fonts" / f"sarasa-ui-sc-{weight}.woff2", recalcTimestamp=False
    )
    options = subset.Options()
    options.name_IDs = ["*"]
    options.layout_features = ["*"]
    select = subset.Subsetter(options)
    select.populate(unicodes=chars.intersection(font.getBestCmap()))
    select.subset(font)
    names = font["name"]
    for item in names.names:
        if item.nameID in (1, 3, 4, 6, 16):
            item.string = (
                item.toUnicode()
                .replace("Sarasa UI SC", "Boring Console")
                .replace("Sarasa-UI-SC", "BoringConsole")
                .encode(item.getEncoding())
            )
    names.setName(
        "Licensed under the SIL Open Font License, Version 1.1.", 13, 3, 1, 0x409
    )
    names.setName(
        "https://openfontlicense.org/open-font-license-official-text/", 14, 3, 1, 0x409
    )
    font.save(out / f"boring-console-{weight}.woff2")
