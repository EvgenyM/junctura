"""Topics — cross-source content organization."""
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from ninja import Router

from ..models import ContentItem, Topic
from ..schemas import (
    ContentItemListResponse, TopicCreateRequest, TopicDetailResponse,
    TopicResponse, TopicUpdateRequest,
)

router = Router()


@router.get("", response=list[TopicResponse])
def list_topics(request):
    return [
        TopicResponse(
            id=t.id, name=t.name, slug=t.slug, description=t.description,
            is_user_defined=t.is_user_defined, created_at=t.created_at,
            content_count=t.content_items.count(),
        )
        for t in Topic.objects.all()
    ]


@router.post("", response=TopicResponse)
def create_topic(request, payload: TopicCreateRequest):
    topic = Topic.objects.create(
        name=payload.name,
        slug=slugify(payload.name),
        description=payload.description,
        is_user_defined=True,
    )
    return TopicResponse(
        id=topic.id, name=topic.name, slug=topic.slug,
        description=topic.description, is_user_defined=topic.is_user_defined,
        created_at=topic.created_at, content_count=0,
    )


@router.get("/{slug}", response=TopicDetailResponse)
def get_topic(request, slug: str):
    topic = get_object_or_404(Topic, slug=slug)
    items = topic.content_items.select_related("source").all()
    return TopicDetailResponse(
        id=topic.id, name=topic.name, slug=topic.slug,
        description=topic.description, is_user_defined=topic.is_user_defined,
        created_at=topic.created_at,
        content_count=items.count(),
        content_items=[
            ContentItemListResponse(
                id=i.id, content_type=i.content_type, content_id=i.content_id,
                title=i.title, processing_status=i.processing_status,
                source_name=i.source.name if i.source else "",
                ingested_at=i.ingested_at,
            )
            for i in items[:100]
        ],
    )


@router.patch("/{slug}", response=TopicResponse)
def update_topic(request, slug: str, payload: TopicUpdateRequest):
    topic = get_object_or_404(Topic, slug=slug)
    if payload.name is not None:
        topic.name = payload.name
        topic.slug = slugify(payload.name)
    if payload.description is not None:
        topic.description = payload.description
    topic.save()
    for cid in payload.add_content_ids:
        try:
            item = ContentItem.objects.get(content_id=cid)
            topic.content_items.add(item)
        except ContentItem.DoesNotExist:
            pass
    for cid in payload.remove_content_ids:
        try:
            item = ContentItem.objects.get(content_id=cid)
            topic.content_items.remove(item)
        except ContentItem.DoesNotExist:
            pass
    return TopicResponse(
        id=topic.id, name=topic.name, slug=topic.slug,
        description=topic.description, is_user_defined=topic.is_user_defined,
        created_at=topic.created_at,
        content_count=topic.content_items.count(),
    )
