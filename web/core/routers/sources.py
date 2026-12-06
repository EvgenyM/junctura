"""Sources — configured information sources (YouTube, RSS, Gmail, ...)."""
from typing import Optional
from uuid import UUID

from django.shortcuts import get_object_or_404
from ninja import Router

from ..models import Source
from ..schemas import SourceCreateRequest, SourceResponse, SourceUpdateRequest

router = Router()


def _source_response(s: Source, content_count: int) -> SourceResponse:
    return SourceResponse(
        id=s.id, name=s.name, source_kind=s.source_kind, uri=s.uri,
        config=s.config, is_active=s.is_active,
        poll_interval_minutes=s.poll_interval_minutes,
        last_polled_at=s.last_polled_at, created_at=s.created_at,
        content_count=content_count,
    )


@router.get("", response=list[SourceResponse])
def list_sources(
    request,
    source_kind: Optional[str] = None,
    is_active: Optional[bool] = None,
):
    qs = Source.objects.all()
    if source_kind:
        qs = qs.filter(source_kind=source_kind)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    return [_source_response(s, s.content_items.count()) for s in qs]


@router.post("", response=SourceResponse)
def create_source(request, payload: SourceCreateRequest):
    source = Source.objects.create(**payload.dict())
    return _source_response(source, 0)


@router.get("/{source_id}", response=SourceResponse)
def get_source(request, source_id: UUID):
    s = get_object_or_404(Source, id=source_id)
    return _source_response(s, s.content_items.count())


@router.patch("/{source_id}", response=SourceResponse)
def update_source(request, source_id: UUID, payload: SourceUpdateRequest):
    source = get_object_or_404(Source, id=source_id)
    for attr, value in payload.dict(exclude_unset=True).items():
        setattr(source, attr, value)
    source.save()
    return _source_response(source, source.content_items.count())
