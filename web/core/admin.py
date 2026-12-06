"""Django Admin configuration — organized around the awareness platform."""
import json

from django.contrib import admin
from django.utils.html import format_html
from unfold.admin import ModelAdmin, TabularInline, StackedInline

from .models import (
    Source, ContentItem, ContentType, Topic, Digest, Notification,
    Participant, ContentParticipant, ContentRelation,
    Job, Blob, Transcription, Summary,
)


# ── Inlines ──────────────────────────────────────────────────────────────────


class JobInline(TabularInline):
    model = Job
    extra = 0
    readonly_fields = ("id", "started_at", "finished_at")
    fields = ("stage", "status", "started_at", "finished_at", "error")


class BlobInline(TabularInline):
    model = Blob
    extra = 0
    readonly_fields = ("id", "size_bytes", "created_at")
    fields = ("blob_type", "bucket", "storage_key", "size_bytes", "content_type")


# Transcriptions are an audio/video-only artefact: a list of {speaker, text}
# segments produced by WhisperX + diarization. They have no meaning for text,
# structured, event, or metric content types.
TRANSCRIBABLE_TYPES = {ContentType.VIDEO, ContentType.AUDIO}


class TranscriptionInline(StackedInline):
    model = Transcription
    extra = 0
    readonly_fields = ("id", "created_at", "speaker_count", "segment_count")
    fields = ("model_name", "language", "speaker_count", "segment_count", "created_at")


class SummaryInline(TabularInline):
    model = Summary
    extra = 0
    readonly_fields = ("id", "created_at")
    fields = ("model_name", "context_size", "strategy", "created_at")
    show_change_link = True


class ContentParticipantInline(TabularInline):
    model = ContentParticipant
    extra = 0


# ── Primary views (daily use) ───────────────────────────────────────────────


@admin.register(Source)
class SourceAdmin(ModelAdmin):
    list_display = ("name", "source_kind", "is_active", "last_polled_at", "content_count")
    list_filter = ("source_kind", "is_active")
    search_fields = ("name", "uri")
    readonly_fields = ("id", "created_at")

    @admin.display(description="Content items")
    def content_count(self, obj):
        return obj.content_items.count()

    actions = ["activate_sources", "deactivate_sources"]

    @admin.action(description="Activate selected sources")
    def activate_sources(self, request, queryset):
        queryset.update(is_active=True)

    @admin.action(description="Deactivate selected sources")
    def deactivate_sources(self, request, queryset):
        queryset.update(is_active=False)


@admin.register(ContentItem)
class ContentItemAdmin(ModelAdmin):
    list_display = (
        "content_id_short", "content_type", "source", "processing_status",
        "title_short", "ingested_at",
    )
    list_filter = ("content_type", "processing_status", "source")
    search_fields = ("content_id", "source_url", "title")
    readonly_fields = ("id", "content_id", "ingested_at")
    # Order matters: Jobs and Blobs apply to every content type and show
    # first. The rest are artefact inlines that only make sense for some
    # types and are filtered by get_inline_instances() below.
    inlines = [
        JobInline, BlobInline, ContentParticipantInline,
        TranscriptionInline, SummaryInline,
    ]
    actions = ["resubmit_for_processing"]

    def get_inline_instances(self, request, obj=None):
        instances = super().get_inline_instances(request, obj)
        # For an unsaved ContentItem (the "add" view) we don't know the
        # content_type yet, so show the universal inlines only.
        if obj is None:
            return [i for i in instances
                    if not isinstance(i, (TranscriptionInline,))]
        if obj.content_type not in TRANSCRIBABLE_TYPES:
            return [i for i in instances
                    if not isinstance(i, TranscriptionInline)]
        return instances

    @admin.display(description="Content ID")
    def content_id_short(self, obj):
        return obj.content_id[:12] + "..."

    @admin.display(description="Title")
    def title_short(self, obj):
        label = obj.title or obj.source_url or ""
        return (label[:60] + "...") if len(label) > 60 else label

    @admin.action(description="Re-submit selected items for processing")
    def resubmit_for_processing(self, request, queryset):
        from core.pipeline import submit_content_internal
        from core.schemas import ContentSubmitRequest
        count = 0
        for item in queryset.filter(source_url__gt=""):
            submit_content_internal(ContentSubmitRequest(
                source_url=item.source_url,
                content_type=item.content_type,
                title=item.title,
                force=True,
            ))
            count += 1
        self.message_user(request, f"Re-submitted {count} items.")


@admin.register(Topic)
class TopicAdmin(ModelAdmin):
    list_display = ("name", "is_user_defined", "content_count", "created_at")
    list_filter = ("is_user_defined",)
    search_fields = ("name",)
    prepopulated_fields = {"slug": ("name",)}
    filter_horizontal = ("content_items",)
    readonly_fields = ("id", "created_at")

    @admin.display(description="Content items")
    def content_count(self, obj):
        return obj.content_items.count()


@admin.register(Digest)
class DigestAdmin(ModelAdmin):
    list_display = (
        "title_short", "digest_type", "period_start", "period_end",
        "source", "topic", "generated_at",
    )
    list_filter = ("digest_type",)
    search_fields = ("title",)
    filter_horizontal = ("content_items",)
    readonly_fields = ("id", "generated_at", "content_preview")

    @admin.display(description="Title")
    def title_short(self, obj):
        return (obj.title[:60] + "...") if len(obj.title) > 60 else obj.title

    @admin.display(description="Content preview")
    def content_preview(self, obj):
        return format_html("<div>{}</div>", obj.content[:2000]) if obj.content else ""


@admin.register(Notification)
class NotificationAdmin(ModelAdmin):
    list_display = (
        "title_short", "notification_type", "channel",
        "is_read", "sent_at", "created_at",
    )
    list_filter = ("notification_type", "channel", "is_read")
    search_fields = ("title",)
    readonly_fields = ("id", "created_at")
    actions = ["mark_read", "mark_unread"]

    @admin.display(description="Title")
    def title_short(self, obj):
        return (obj.title[:60] + "...") if len(obj.title) > 60 else obj.title

    @admin.action(description="Mark selected as read")
    def mark_read(self, request, queryset):
        queryset.update(is_read=True)

    @admin.action(description="Mark selected as unread")
    def mark_unread(self, request, queryset):
        queryset.update(is_read=False)


# ── Secondary views (pipeline monitoring) ────────────────────────────────────


@admin.register(Job)
class JobAdmin(ModelAdmin):
    list_display = ("content_item_id_short", "stage", "status", "started_at", "finished_at")
    list_filter = ("stage", "status")
    search_fields = ("content_item__content_id",)
    readonly_fields = ("id",)

    @admin.display(description="Content ID")
    def content_item_id_short(self, obj):
        return obj.content_item.content_id[:12]


@admin.register(Blob)
class BlobAdmin(ModelAdmin):
    list_display = ("storage_key", "blob_type", "bucket", "size_bytes", "created_at")
    list_filter = ("blob_type", "bucket")
    search_fields = ("storage_key", "content_item__content_id")


@admin.register(Transcription)
class TranscriptionAdmin(ModelAdmin):
    list_display = (
        "content_item_id_short", "model_name", "language",
        "speaker_count", "segment_count", "created_at",
    )
    search_fields = ("content_item__content_id",)
    readonly_fields = ("id", "created_at")

    @admin.display(description="Content ID")
    def content_item_id_short(self, obj):
        return obj.content_item.content_id[:12]


@admin.register(Summary)
class SummaryAdmin(ModelAdmin):
    list_display = (
        "content_item_id_short", "model_name", "context_size",
        "strategy", "created_at", "updated_at",
    )
    list_filter = ("strategy", "model_name")
    search_fields = ("content_item__content_id", "model_name")
    readonly_fields = ("id", "created_at", "updated_at")

    @admin.display(description="Content ID")
    def content_item_id_short(self, obj):
        return obj.content_item.content_id[:12]


@admin.register(Participant)
class ParticipantAdmin(ModelAdmin):
    list_display = ("name", "external_id", "created_at")
    search_fields = ("name", "external_id")
