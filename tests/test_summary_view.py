"""
The /content/<id>/summary/ reading page.

The summarizer emits whole HTML documents (<html><body>…). The view embeds
only the body's content in its own styled page, takes the page title from
the content title or the summary's first <h1>, and links the source only
when it is a web URL. Which summary is shown (most recently updated) is
pinned in test_summary_freshness.py.
"""
import pytest
from django.test import Client

DOCUMENT = (
    "<html>\n<head><title>ignored</title></head>\n<body>\n"
    "<h1>Bakery &amp; Co. <em>review</em></h1>\n<h2>Facts</h2>\n<ul><li>thirty loaves</li></ul>\n"
    "</body>\n</html>\n"
)


def make_item(content_id, source_url, title=""):
    from core.models import ContentItem, ContentType, ProcessingStatus, Summary

    item = ContentItem.objects.create(
        content_id=content_id, content_type=ContentType.VIDEO, source_url=source_url,
        title=title, processing_status=ProcessingStatus.COMPLETED,
    )
    Summary.objects.create(
        content_item=item, model_name="qwen-test", strategy="refine",
        raw_content="", cleaned_content=DOCUMENT,
    )
    return item


def get_page(item):
    resp = Client().get(f"/content/{item.content_id}/summary/")
    assert resp.status_code == 200
    return resp.content.decode()


@pytest.mark.django_db
def test_document_body_is_embedded_in_one_styled_page():
    page = get_page(make_item("view1", "https://example.com/episode"))
    assert page.count("<html") == 1 and page.count("<body") == 1
    assert "<style>" in page
    assert "<h1>Bakery &amp; Co. <em>review</em></h1>" in page   # served as HTML, not escaped
    assert "<li>thirty loaves</li>" in page
    assert "<title>Bakery &amp; Co. review · Junctura</title>" in page   # from the <h1>, as text
    assert "ignored" not in page                                    # the document's own <head>
    assert "qwen-test · refine" in page


@pytest.mark.django_db
def test_content_title_wins_over_h1():
    page = get_page(make_item("view2", "https://example.com/x", title="Episode 12"))
    assert "<title>Episode 12 · Junctura</title>" in page


@pytest.mark.django_db
@pytest.mark.parametrize("url, linked", [
    ("https://example.com/episode", True),
    ("javascript:alert(1)", False),
    ("local-smoke://summarize/v1", False),
])
def test_source_is_linked_only_for_web_urls(url, linked):
    page = get_page(make_item("view3", url))
    assert ('href="' + url + '"' in page) is linked
    assert url in page                                              # always shown


def test_fragment_without_body_drops_document_wrappers():
    from core.views import summary_fragment

    assert summary_fragment("<!DOCTYPE html><html><head><title>t</title></head><p>x</p></html>") == "<p>x</p>"
    assert summary_fragment("<p>bare fragment</p>") == "<p>bare fragment</p>"
