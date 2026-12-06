"""
Summary.updated_at — freshness of in-place re-summaries.

Summaries are upserted on (content_item, model_name, context_size, strategy),
so a forced re-run with the same knobs rewrites the row and created_at keeps
the first-write time. These tests pin that updated_at is the field that moves,
that the API exposes it, and that "latest summary" means most recently
written — the gap that let `/smoke` pass against a stale row (docs/TODO.md).

Timestamps are pushed into the past with QuerySet.update() (which bypasses
auto_now) instead of relying on wall-clock gaps between two writes.
"""
import datetime as dt
import importlib

import pytest
from django.apps import apps as django_apps
from django.test import Client
from django.utils import timezone

TOKEN = "test-worker-token"
SUMMARY_KEY = {"model_name": "qwen", "context_size": 16384, "strategy": "simple"}


@pytest.fixture
def worker_client(settings):
    settings.WORKER_API_TOKEN = TOKEN
    return Client(HTTP_AUTHORIZATION=f"Bearer {TOKEN}")


@pytest.fixture
def item():
    from core.models import ContentItem, ContentType, ProcessingStatus

    return ContentItem.objects.create(
        content_id="fresh123",
        content_type=ContentType.VIDEO,
        source_url="https://example.com/fresh",
        processing_status=ProcessingStatus.COMPLETED,
    )


def _post_summary(client, content_id, content):
    return client.post(
        f"/api/content/{content_id}/summaries",
        data={**SUMMARY_KEY, "raw_content": content, "cleaned_content": content},
        content_type="application/json",
    )


@pytest.mark.django_db
def test_resummarize_same_key_bumps_updated_at_not_created_at(worker_client, item):
    from core.models import Summary

    first = _post_summary(worker_client, item.content_id, "<p>v1</p>")
    assert first.status_code == 200
    summary_id = first.json()["id"]

    past = timezone.now() - dt.timedelta(hours=1)
    Summary.objects.filter(pk=summary_id).update(created_at=past, updated_at=past)

    second = _post_summary(worker_client, item.content_id, "<p>v2</p>")
    assert second.status_code == 200
    body = second.json()

    assert body["id"] == summary_id  # same row, upserted in place
    assert Summary.objects.count() == 1
    row = Summary.objects.get(pk=summary_id)
    assert row.cleaned_content == "<p>v2</p>"
    assert row.created_at == past
    assert row.updated_at > past
    # The JSON encoder truncates datetimes to milliseconds.
    api_updated = dt.datetime.fromisoformat(body["updated_at"])
    assert api_updated > past
    assert abs(api_updated - row.updated_at) < dt.timedelta(milliseconds=1)


@pytest.mark.django_db
def test_content_detail_lists_summaries_most_recently_updated_first(item):
    from core.models import Summary

    now = timezone.now()
    older_created = Summary.objects.create(
        content_item=item, model_name="qwen", strategy="simple", raw_content="A",
    )
    newer_created = Summary.objects.create(
        content_item=item, model_name="qwen", strategy="refine", raw_content="B",
    )
    # A was created first but rewritten last.
    Summary.objects.filter(pk=older_created.pk).update(
        created_at=now - dt.timedelta(hours=2), updated_at=now,
    )
    Summary.objects.filter(pk=newer_created.pk).update(
        created_at=now - dt.timedelta(hours=1),
        updated_at=now - dt.timedelta(hours=1),
    )

    resp = Client().get(f"/api/content/{item.content_id}")
    assert resp.status_code == 200
    summaries = resp.json()["summaries"]
    assert [s["raw_content"] for s in summaries] == ["A", "B"]
    assert all("updated_at" in s for s in summaries)


@pytest.mark.django_db
def test_summary_view_serves_most_recently_updated(item):
    from core.models import Summary

    now = timezone.now()
    rewritten = Summary.objects.create(
        content_item=item, model_name="qwen", strategy="simple",
        raw_content="", cleaned_content="<p>rewritten</p>",
    )
    untouched = Summary.objects.create(
        content_item=item, model_name="qwen", strategy="refine",
        raw_content="", cleaned_content="<p>untouched</p>",
    )
    Summary.objects.filter(pk=rewritten.pk).update(
        created_at=now - dt.timedelta(hours=2), updated_at=now,
    )
    Summary.objects.filter(pk=untouched.pk).update(
        created_at=now - dt.timedelta(hours=1),
        updated_at=now - dt.timedelta(hours=1),
    )

    resp = Client().get(f"/content/{item.content_id}/summary/")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("text/html")
    assert b"<p>rewritten</p>" in resp.content
    assert b"untouched" not in resp.content


@pytest.mark.django_db
def test_migration_backfills_updated_at_from_created_at(item):
    from core.models import Summary

    migration = importlib.import_module("core.migrations.0004_summary_updated_at")
    s = Summary.objects.create(
        content_item=item, model_name="qwen", strategy="simple", raw_content="x",
    )
    created = timezone.now() - dt.timedelta(days=30)
    Summary.objects.filter(pk=s.pk).update(created_at=created, updated_at=timezone.now())

    migration.backfill_updated_at(django_apps, schema_editor=None)

    s.refresh_from_db()
    assert s.updated_at == created
