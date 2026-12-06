"""Digests — cross-source insight products."""
from uuid import UUID

from django.shortcuts import get_object_or_404
from ninja import Query, Router

from ..models import ContentItem, Digest
from ..schemas import (
    ContentItemListResponse, DigestCreateRequest, DigestDetailResponse,
    DigestListResponse,
)

router = Router()


def _digest_detail(d: Digest) -> DigestDetailResponse:
    items = d.content_items.select_related("source").all()
    return DigestDetailResponse(
        id=d.id, digest_type=d.digest_type, title=d.title,
        content=d.content, period_start=d.period_start,
        period_end=d.period_end,
        source_name=d.source.name if d.source else "",
        topic_name=d.topic.name if d.topic else "",
        model_name=d.model_name, generated_at=d.generated_at,
        content_items=[
            ContentItemListResponse(
                id=i.id, content_type=i.content_type, content_id=i.content_id,
                title=i.title, processing_status=i.processing_status,
                source_name=i.source.name if i.source else "",
                ingested_at=i.ingested_at,
            )
            for i in items
        ],
    )


@router.get("", response=list[DigestListResponse])
def list_digests(request, limit: int = Query(50, ge=1, le=200)):
    return [
        DigestListResponse(
            id=d.id, digest_type=d.digest_type, title=d.title,
            period_start=d.period_start, period_end=d.period_end,
            generated_at=d.generated_at,
        )
        for d in Digest.objects.all()[:limit]
    ]


@router.get("/{digest_id}", response=DigestDetailResponse)
def get_digest(request, digest_id: UUID):
    d = get_object_or_404(
        Digest.objects.select_related("source", "topic"),
        id=digest_id,
    )
    return _digest_detail(d)


@router.post("", response=DigestDetailResponse)
def create_digest(request, payload: DigestCreateRequest):
    digest = Digest.objects.create(
        digest_type=payload.digest_type,
        title=payload.title,
        content=payload.content,
        period_start=payload.period_start,
        period_end=payload.period_end,
        source_id=payload.source_id,
        topic_id=payload.topic_id,
    )
    if payload.content_item_ids:
        items = ContentItem.objects.filter(content_id__in=payload.content_item_ids)
        digest.content_items.set(items)
    return _digest_detail(
        Digest.objects.select_related("source", "topic").get(id=digest.id)
    )
