import hashlib

from content_id import compute_content_id


def test_returns_lowercase_hex():
    out = compute_content_id("https://example.com/a")
    assert len(out) == 32
    assert out == out.lower()
    int(out, 16)  # raises if not hex


def test_deterministic_for_same_input():
    url = "https://www.youtube.com/watch?v=abc123"
    assert compute_content_id(url) == compute_content_id(url)


def test_different_for_different_input():
    assert compute_content_id("https://a/") != compute_content_id("https://b/")


def test_matches_md5_utf8():
    url = "https://example.com/x"
    assert compute_content_id(url) == hashlib.md5(url.encode("utf-8")).hexdigest()


def test_handles_non_ascii_url():
    out = compute_content_id("https://example.com/привет")
    assert len(out) == 32
