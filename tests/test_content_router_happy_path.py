import pytest
from django.test import Client


@pytest.fixture
def api_client():
    return Client()


@pytest.mark.django_db
def test_get_unknown_content_returns_404(api_client):
    resp = api_client.get("/api/content/notarealid")
    assert resp.status_code == 404


@pytest.mark.django_db
def test_get_existing_content_returns_detail(api_client):
    from core.models import ContentItem, ContentType, ProcessingStatus

    item = ContentItem.objects.create(
        content_id="abc123",
        content_type=ContentType.VIDEO,
        source_url="https://example.com/v",
        title="Test video",
        processing_status=ProcessingStatus.COMPLETED,
    )
    resp = api_client.get(f"/api/content/{item.content_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["content_id"] == "abc123"
    assert body["title"] == "Test video"
    assert body["processing_status"] == ProcessingStatus.COMPLETED.value
