"""Read-only HTML views for content (separate from the /api/ JSON surface).

The summarizer emits complete HTML documents into Summary.cleaned_content
(see prompt in queues/summarizer_queue_handler.py). The admin's change form
escapes that into a textarea, which is useless for reading. This view just
serves the stored HTML with the right Content-Type.
"""
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404

from .models import ContentItem


def view_summary(request: HttpRequest, content_id: str) -> HttpResponse:
    item = get_object_or_404(ContentItem, content_id=content_id)
    summary = item.summaries.order_by("-updated_at").first()
    if summary is None:
        raise Http404(f"No summary yet for content_id={content_id}")
    body = summary.cleaned_content or summary.raw_content
    # Content is host-network-only and produced by our own summarizer model;
    # served as-is. If this app is ever exposed beyond the host, sanitise.
    return HttpResponse(body, content_type="text/html; charset=utf-8")
