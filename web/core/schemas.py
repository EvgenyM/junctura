"""Pydantic schemas for the junctura API."""
from datetime import datetime
from typing import Optional
from uuid import UUID
from ninja import Schema


# ── Source ───────────────────────────────────────────────────────────────────


class SourceCreateRequest(Schema):
    name: str
    source_kind: str
    uri: str = ""
    config: dict = {}
    is_active: bool = True
    poll_interval_minutes: Optional[int] = None


class SourceUpdateRequest(Schema):
    name: Optional[str] = None
    is_active: Optional[bool] = None
    config: Optional[dict] = None
    poll_interval_minutes: Optional[int] = None


class SourceResponse(Schema):
    id: UUID
    name: str
    source_kind: str
    uri: str
    config: dict
    is_active: bool
    poll_interval_minutes: Optional[int]
    last_polled_at: Optional[datetime]
    created_at: datetime
    content_count: int = 0


# ── Content ──────────────────────────────────────────────────────────────────


class ContentSubmitRequest(Schema):
    source_url: str
    content_type: str = "video"
    title: str = ""
    source_id: Optional[UUID] = None
    force: bool = False
    force_stages: list[str] = []


class ContentItemListResponse(Schema):
    id: UUID
    content_type: str
    content_id: str
    title: str
    processing_status: str
    source_name: str = ""
    ingested_at: datetime


class JobResponse(Schema):
    id: UUID
    stage: str
    status: str
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    error: str = ""


class BlobResponse(Schema):
    id: UUID
    blob_type: str
    bucket: str
    storage_key: str
    size_bytes: Optional[int] = None
    content_type: str = ""


class TranscriptionResponse(Schema):
    id: UUID
    model_name: str
    language: str
    speaker_count: Optional[int] = None
    segment_count: Optional[int] = None
    created_at: datetime
    # Full diarized content is large; included so the summarizer (the only
    # consumer today) does not need a second round trip. Admin detail views
    # also benefit. Drop this to a detail-only endpoint if bandwidth bites.
    content: list = []


class SummaryResponse(Schema):
    id: UUID
    model_name: str
    context_size: Optional[int] = None
    strategy: str
    raw_content: str
    cleaned_content: str
    created_at: datetime
    updated_at: datetime


class ContentItemDetailResponse(Schema):
    id: UUID
    content_type: str
    source_url: str
    content_id: str
    title: str
    language: str
    duration_seconds: Optional[float] = None
    processing_status: str
    ingested_at: datetime
    created_at: Optional[datetime] = None
    source_name: str = ""
    topics: list[str] = []
    jobs: list[JobResponse] = []
    blobs: list[BlobResponse] = []
    transcriptions: list[TranscriptionResponse] = []
    summaries: list[SummaryResponse] = []


class ContentSubmitResponse(Schema):
    content_item_id: UUID
    content_id: str
    source_id: UUID
    cached: bool = False
    jobs: list[JobResponse] = []
    message: str


# ── Worker write endpoints ───────────────────────────────────────────────────


class BlobCreateRequest(Schema):
    blob_type: str
    bucket: str
    storage_key: str
    size_bytes: Optional[int] = None
    content_type: str = ""


class BlobsCreateRequest(Schema):
    blobs: list[BlobCreateRequest]


class BlobsCreateResponse(Schema):
    blobs: list[BlobResponse]


class TranscriptionCreateRequest(Schema):
    content: list
    model_name: str = ""
    language: str = ""
    speaker_count: Optional[int] = None
    segment_count: Optional[int] = None
    duration_seconds: Optional[float] = None


class SummaryCreateRequest(Schema):
    model_name: str
    context_size: Optional[int] = None
    strategy: str
    raw_content: str
    cleaned_content: str = ""


class JobPatchRequest(Schema):
    status: str
    error: Optional[str] = None
    worker_id: Optional[str] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


# ── Topic ────────────────────────────────────────────────────────────────────


class TopicCreateRequest(Schema):
    name: str
    description: str = ""


class TopicUpdateRequest(Schema):
    name: Optional[str] = None
    description: Optional[str] = None
    add_content_ids: list[str] = []
    remove_content_ids: list[str] = []


class TopicResponse(Schema):
    id: UUID
    name: str
    slug: str
    description: str
    is_user_defined: bool
    content_count: int = 0
    created_at: datetime


class TopicDetailResponse(TopicResponse):
    content_items: list[ContentItemListResponse] = []


# ── Digest ───────────────────────────────────────────────────────────────────


class DigestCreateRequest(Schema):
    digest_type: str = "custom"
    title: str
    content: str = ""
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    source_id: Optional[UUID] = None
    topic_id: Optional[UUID] = None
    content_item_ids: list[str] = []


class DigestListResponse(Schema):
    id: UUID
    digest_type: str
    title: str
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    generated_at: datetime


class DigestDetailResponse(Schema):
    id: UUID
    digest_type: str
    title: str
    content: str
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    source_name: str = ""
    topic_name: str = ""
    model_name: str = ""
    generated_at: datetime
    content_items: list[ContentItemListResponse] = []


# ── Notification ─────────────────────────────────────────────────────────────


class NotificationCreateRequest(Schema):
    notification_type: str = "reminder"
    channel: str = "in_app"
    title: str
    body: str = ""
    content_item_id: Optional[UUID] = None
    digest_id: Optional[UUID] = None
    scheduled_at: Optional[datetime] = None


class NotificationUpdateRequest(Schema):
    is_read: Optional[bool] = None


class NotificationResponse(Schema):
    id: UUID
    notification_type: str
    channel: str
    title: str
    body: str
    is_read: bool
    scheduled_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    created_at: datetime
