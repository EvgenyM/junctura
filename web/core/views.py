"""Read-only HTML views for content (separate from the /api/ JSON surface).

The summarizer emits complete HTML documents into Summary.cleaned_content
(see prompts/conversation.yaml). The admin's change form
escapes that into a textarea, which is useless for reading. This view embeds
the summary's body in a styled reading page (core/summary.html) with the
source, model and update time above it.
"""
import html
import re
from urllib.parse import urlparse

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.safestring import mark_safe

from .models import ContentItem

_BODY = re.compile(r"<body\b[^>]*>(.*?)</body\s*>", re.IGNORECASE | re.DOTALL)
_DOC_WRAPPERS = re.compile(
    r"<!doctype[^>]*>|<head\b.*?</head\s*>|</?html\b[^>]*>|</?body\b[^>]*>",
    re.IGNORECASE | re.DOTALL,
)
_H1 = re.compile(r"<h1\b[^>]*>(.*?)</h1\s*>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


def summary_fragment(document: str) -> str:
    """The part of a summarizer document that belongs inside our page: the
    <body>'s content, or — with no body element — the input minus any
    document wrappers (doctype, <html>, <head>)."""
    match = _BODY.search(document)
    if match:
        return match.group(1).strip()
    return _DOC_WRAPPERS.sub("", document).strip()


def page_title(item: ContentItem, fragment: str) -> str:
    """Content title, else the summary's first <h1> as plain text."""
    if item.title:
        return item.title
    match = _H1.search(fragment)
    if match:
        text = " ".join(html.unescape(_TAG.sub("", match.group(1))).split())
        if text:
            return text
    return f"Summary of {item.content_id}"


def view_summary(request: HttpRequest, content_id: str) -> HttpResponse:
    item = get_object_or_404(ContentItem, content_id=content_id)
    summary = item.summaries.order_by("-updated_at").first()
    if summary is None:
        raise Http404(f"No summary yet for content_id={content_id}")
    fragment = summary_fragment(summary.cleaned_content or summary.raw_content)
    source_url = item.source_url
    # Only link real web URLs; anything else (javascript:, internal schemes
    # such as local-smoke://) is shown as text.
    source_href = source_url if urlparse(source_url).scheme in ("http", "https") else ""
    return render(request, "core/summary.html", {
        "title": page_title(item, fragment),
        # Model-generated HTML from our own summarizer, embedded unsanitised:
        # a known gap while the app is host-only (SECURITY.md, docs/TODO.md).
        "body": mark_safe(fragment),
        "source_url": source_url,
        "source_href": source_href,
        "summary": summary,
    })
