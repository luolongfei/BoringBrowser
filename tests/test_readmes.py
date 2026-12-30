"""Keep the six public entry points navigable and their commands identical."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = {
    "README.md": "English",
    "README.zh-CN.md": "简体中文",
    "README.zh-TW.md": "繁體中文（台灣）",
    "README.zh-HK.md": "繁體中文（香港）",
    "README.ja-JP.md": "日本語",
    "README.ko-KR.md": "한국어",
}


def test_localized_readmes():
    expected = None
    for current, language in LANGUAGES.items():
        page = (ROOT / current).read_text()
        for target, name in LANGUAGES.items():
            entry = (
                f"<strong>{language}</strong>"
                if target == current
                else f'<a href="{target}">{name}</a>'
            )
            assert entry in page, (current, target)
        for target in re.findall(r'(?:href="|src="|\]\()([^"\) #]+)', page):
            if "://" not in target:
                assert (ROOT / target).is_file(), (current, target)
        blocks = re.findall(r"```[^\n]*\n(.*?)\n```", page, re.S)
        assert blocks and (expected is None or blocks == expected), current
        expected = blocks
