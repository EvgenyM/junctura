import pytest

from content_id import compute_content_id
from queues.queue_handler import _resolve_content_id


def test_uses_explicit_content_id_when_present():
    cid = _resolve_content_id({"content_id": "abc", "source_url": "https://x"})
    assert cid == "abc"


def test_falls_back_to_source_url_md5():
    url = "https://example.com/y"
    assert _resolve_content_id({"source_url": url}) == compute_content_id(url)


def test_legacy_message_media_url_fallback():
    url = "https://legacy.example/z"
    assert _resolve_content_id({"message_media_url": url}) == compute_content_id(url)


def test_raises_when_neither_url_nor_content_id_present():
    with pytest.raises(ValueError, match="neither content_id nor source_url"):
        _resolve_content_id({})
