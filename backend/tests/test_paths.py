"""路径与文件名校验。"""

from __future__ import annotations

import pytest

from app.utils.paths import is_plain_filename, is_within


@pytest.mark.parametrize("name", ["failure_1.html", "out.png", "a b.png", "x.tar.gz"])
def test_plain_filename_accepts(name: str) -> None:
    assert is_plain_filename(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "../escape.json",
        "sub/x.html",
        "sub\\x.html",
        "trailing.",
        "trailing ",
        " leading.png",
        "a<b.png",
        "a>b.png",
        "a:b.png",
        'a"b.png',
        "a|b.png",
        "a?b.png",
        "a*b.png",
        "CON",
        "con.txt",
        "NUL.png",
        "com1",
        "LPT9.log",
        None,
        123,
    ],
)
def test_plain_filename_rejects(name: object) -> None:
    assert is_plain_filename(name) is False


def test_is_within_rejects_traversal() -> None:
    base = "C:/data/screenshots"
    assert is_within(f"{base}/task_1/a.json", base) is True
    assert is_within(f"{base}/../secrets.json", base) is False
