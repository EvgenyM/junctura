"""Content — ingested items plus worker-authored writes scoped under each item."""
from typing import Optional
from uuid import UUID

from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Query, Router

from ..auth import WorkerAuth
from ..models import (
    Blob, ContentItem, Job, JobStatus, ProcessingStatus, Summary, Transcription,
)
from ..pipeline import job_response, submit_content_internal
from ..schemas import (
    BlobResponse, BlobsCreateRequest, BlobsCreateResponse,
    ContentItemDetailResponse, ContentItemListResponse, ContentSubmitRequest,
    ContentSubmitResponse, JobPatchRequest, JobResponse,
    SummaryCreateRequest, SummaryResponse,
    TranscriptionCreateRequest, TranscriptionResponse,
)

router = Router()
worker_auth = WorkerAuth()


@router.get("", response=list[ContentItemListResponse])
def list_content(
    request,
    source_id: Optional[UUID] = None,
    topic_slug: Optional[str] = None,
    content_type: Optional[str] = None,
    processing_status: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    qs = ContentItem.objects.select_related("source").all()
    if source_id:
        qs = qs.filter(source_id=source_id)
    if topic_slug:
        qs = qs.filter(topics__slug=topic_slug)
    if content_type:
        qs = qs.filter(content_type=content_type)
    if processing_status:
        qs = qs.filter(processing_status=processing_status)
    return [
        ContentItemListResponse(
            id=item.id, content_type=item.content_type,
            content_id=item.content_id, title=item.title,
            processing_status=item.processing_status,
            source_name=item.source.name if item.source else "",
            ingested_at=item.ingested_at,
        )
        for item in qs[offset:offset + limit]
    ]


@router.post("", response=ContentSubmitResponse)
def submit_content(request, payload: ContentSubmitRequest):
    return submit_content_internal(payload)


@router.get("/{content_id}", response=ContentItemDetailResponse)
def get_content(request, content_id: str):
    item = get_object_or_404(
        ContentItem.objects.select_related("source"),
        content_id=content_id,
    )
    return ContentItemDetailResponse(
        id=item.id,
        content_type=item.content_type,
        source_url=item.source_url,
        content_id=item.content_id,
        title=item.title,
        language=item.language,
        duration_seconds=item.duration_seconds,
        processing_status=item.processing_status,
        ingested_at=item.ingested_at,
        created_at=item.created_at,
        source_name=item.source.name if item.source else "",
        topics=[t.name for t in item.topics.all()],
        jobs=[job_response(j) for j in item.jobs.all()],
        blobs=[
            BlobResponse(
                id=b.id, blob_type=b.blob_type, bucket=b.bucket,
                storage_key=b.storage_key, size_bytes=b.size_bytes,
                content_type=b.content_type,
            )
            for b in item.blobs.all()
        ],
        transcriptions=[
            TranscriptionResponse(
                id=t.id, model_name=t.model_name, language=t.language,
                speaker_count=t.speaker_count, segment_count=t.segment_count,
                created_at=t.created_at, content=t.content,
            )
            for t in item.transcriptions.all()
        ],
        summaries=[
            SummaryResponse(
                id=s.id, model_name=s.model_name, context_size=s.context_size,
                strategy=s.strategy, raw_content=s.raw_content,
                cleaned_content=s.cleaned_content, created_at=s.created_at,
                updated_at=s.updated_at,
            )
            for s in item.summaries.all()
        ],
    )


# ── Worker write endpoints (bearer-authed) ───────────────────────────────────


@router.post("/{content_id}/blobs", response=BlobsCreateResponse, auth=worker_auth)
def create_blobs(request, content_id: str, payload: BlobsCreateRequest):
    item = get_object_or_404(ContentItem, content_id=content_id)
    created: list[Blob] = []
    for entry in payload.blobs:
        blob, _ = Blob.objects.update_or_create(
            content_item=item, blob_type=entry.blob_type,
            defaults={
                "bucket": entry.bucket,
                "storage_key": entry.storage_key,
                "size_bytes": entry.size_bytes,
                "content_type": entry.content_type,
            },
        )
        created.append(blob)
    return BlobsCreateResponse(
        blobs=[
            BlobResponse(
                id=b.id, blob_type=b.blob_type, bucket=b.bucket,
                storage_key=b.storage_key, size_bytes=b.size_bytes,
                content_type=b.content_type,
            )
            for b in created
        ],
    )


@router.post(
    "/{content_id}/transcriptions",
    response=TranscriptionResponse,
    auth=worker_auth,
)
def create_transcription(
    request, content_id: str, payload: TranscriptionCreateRequest,
):
    item = get_object_or_404(ContentItem, content_id=content_id)
    t = Transcription.objects.create(
        content_item=item,
        content=payload.content,
        model_name=payload.model_name,
        language=payload.language,
        speaker_count=payload.speaker_count,
        segment_count=payload.segment_count,
    )
    updates = []
    if payload.language and not item.language:
        item.language = payload.language
        updates.append("language")
    if payload.duration_seconds and not item.duration_seconds:
        item.duration_seconds = payload.duration_seconds
        updates.append("duration_seconds")
    if updates:
        item.save(update_fields=updates)
    return TranscriptionResponse(
        id=t.id, model_name=t.model_name, language=t.language,
        speaker_count=t.speaker_count, segment_count=t.segment_count,
        created_at=t.created_at, content=t.content,
    )


@router.post(
    "/{content_id}/summaries",
    response=SummaryResponse,
    auth=worker_auth,
)
def create_summary(request, content_id: str, payload: SummaryCreateRequest):
    item = get_object_or_404(ContentItem, content_id=content_id)
    s, _created = Summary.objects.update_or_create(
        content_item=item,
        model_name=payload.model_name,
        context_size=payload.context_size,
        strategy=payload.strategy,
        defaults={
            "raw_content": payload.raw_content,
            "cleaned_content": payload.cleaned_content,
        },
    )
    return SummaryResponse(
        id=s.id, model_name=s.model_name, context_size=s.context_size,
        strategy=s.strategy, raw_content=s.raw_content,
        cleaned_content=s.cleaned_content, created_at=s.created_at,
        updated_at=s.updated_at,
    )


@router.patch(
    "/{content_id}/jobs/{stage}",
    response=JobResponse,
    auth=worker_auth,
)
def patch_job(
    request, content_id: str, stage: str, payload: JobPatchRequest,
):
    item = get_object_or_404(ContentItem, content_id=content_id)
    job = get_object_or_404(Job, content_item=item, stage=stage)
    job.status = payload.status
    if payload.error is not None:
        job.error = payload.error
    if payload.worker_id is not None:
        job.worker_id = payload.worker_id
    if payload.started_at is not None:
        job.started_at = payload.started_at
    if payload.finished_at is not None:
        job.finished_at = payload.finished_at
    if payload.status == JobStatus.RUNNING and job.started_at is None:
        job.started_at = timezone.now()
    if payload.status in (JobStatus.DONE, JobStatus.FAILED) and job.finished_at is None:
        job.finished_at = timezone.now()
    job.save()

    # Keep ContentItem.processing_status in sync with terminal job states.
    if payload.status == JobStatus.FAILED:
        item.processing_status = ProcessingStatus.FAILED
        item.save(update_fields=["processing_status"])
    elif payload.status == JobStatus.RUNNING:
        if item.processing_status in (ProcessingStatus.PENDING, ProcessingStatus.FAILED):
            item.processing_status = ProcessingStatus.PROCESSING
            item.save(update_fields=["processing_status"])
    elif payload.status == JobStatus.DONE:
        if not item.jobs.exclude(status=JobStatus.DONE).exists():
            item.processing_status = ProcessingStatus.COMPLETED
            item.save(update_fields=["processing_status"])

    return job_response(job)
