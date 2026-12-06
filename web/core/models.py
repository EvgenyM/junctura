"""
Canonical data model for the junctura awareness platform.

Designed for Phase 2+ extensibility: text feeds, communications, structured data.
The model cannot be retrofitted cheaply — it must accommodate all future source
types and insight products from the start.
"""
import uuid
from django.db import models

from content_id import compute_content_id


# ── Enums (TextChoices — extensible without migrations) ──────────────────────


class SourceKind(models.TextChoices):
    YOUTUBE_CHANNEL = "youtube_channel", "YouTube Channel"
    YOUTUBE_VIDEO = "youtube_video", "YouTube Video"
    RSS_FEED = "rss_feed", "RSS Feed"
    PODCAST = "podcast", "Podcast"
    EMAIL_ACCOUNT = "email_account", "Email Account"
    SLACK_WORKSPACE = "slack_workspace", "Slack Workspace"
    CUSTOM = "custom", "Custom"


class ContentType(models.TextChoices):
    VIDEO = "video", "Video"
    AUDIO = "audio", "Audio"
    TEXT = "text", "Text"
    STRUCTURED = "structured", "Structured"
    EVENT = "event", "Event"
    METRIC = "metric", "Metric"


class ProcessingStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PROCESSING = "processing", "Processing"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"
    PARTIAL = "partial", "Partially completed"


class JobStage(models.TextChoices):
    EXTRACT = "extract", "Extract"
    TRANSCRIBE = "transcribe", "Transcribe"
    DIARIZE = "diarize", "Diarize"
    SUMMARIZE = "summarize", "Summarize"
    CHUNK = "chunk", "Chunk"
    EMBED = "embed", "Embed"
    NORMALIZE = "normalize", "Normalize"


class JobStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    RUNNING = "running", "Running"
    DONE = "done", "Done"
    FAILED = "failed", "Failed"


class BlobType(models.TextChoices):
    SOURCE_VIDEO = "source_video", "Source Video"
    SOURCE_AUDIO = "source_audio", "Source Audio"
    EXTRACTED_AUDIO = "extracted_audio", "Extracted Audio"
    SOURCE_DOCUMENT = "source_document", "Source Document"
    SOURCE_IMAGE = "source_image", "Source Image"


class DigestType(models.TextChoices):
    DAILY_BRIEFING = "daily_briefing", "Daily Briefing"
    WEEKLY_REPORT = "weekly_report", "Weekly Report"
    TOPIC_SUMMARY = "topic_summary", "Topic Summary"
    SOURCE_SUMMARY = "source_summary", "Source Summary"
    CUSTOM = "custom", "Custom"


class NotificationType(models.TextChoices):
    DIGEST_READY = "digest_ready", "Digest Ready"
    NEW_CONTENT = "new_content", "New Content"
    PROCESSING_COMPLETE = "processing_complete", "Processing Complete"
    REMINDER = "reminder", "Reminder"
    ALERT = "alert", "Alert"


class NotificationChannel(models.TextChoices):
    IN_APP = "in_app", "In-App"
    EMAIL = "email", "Email"
    WEBHOOK = "webhook", "Webhook"


class RelationType(models.TextChoices):
    REPLY_TO = "reply_to", "Reply To"
    THREAD = "thread", "Thread"
    RELATED = "related", "Related"
    SUPERSEDES = "supersedes", "Supersedes"
    DERIVED_FROM = "derived_from", "Derived From"


# ── Source ───────────────────────────────────────────────────────────────────


class Source(models.Model):
    """
    A configured information source — where content comes from.

    Phase 1: one Source per ad-hoc video submission (source_kind=youtube_video).
    Phase 2+: persistent sources with polling schedules, MCP connector config.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    source_kind = models.CharField(max_length=30, choices=SourceKind.choices)
    uri = models.TextField(
        blank=True, default="",
        help_text="Connection string, channel URL, feed URL",
    )
    config = models.JSONField(
        default=dict, blank=True,
        help_text="Source-specific config (polling filters, selectors, etc.)",
    )
    is_active = models.BooleanField(default=True)
    poll_interval_minutes = models.IntegerField(
        null=True, blank=True,
        help_text="Polling interval in minutes. Null = on-demand only.",
    )
    last_polled_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sources"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_source_kind_display()})"


# ── ContentItem ──────────────────────────────────────────────────────────────


class ContentItem(models.Model):
    """
    Canonical record for any piece of ingested content.
    One row per unique source URL or unique external_id.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        Source, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="content_items",
    )
    content_type = models.CharField(
        max_length=20, choices=ContentType.choices, default=ContentType.VIDEO,
    )
    source_url = models.TextField(blank=True, default="")
    content_id = models.CharField(
        max_length=32, unique=True, db_index=True,
        help_text="MD5 hash of source_url — matches legacy media_id",
    )

    # Phase 2+-ready fields
    title = models.CharField(max_length=500, blank=True, default="")
    language = models.CharField(max_length=10, blank=True, default="")
    duration_seconds = models.FloatField(null=True, blank=True)
    external_id = models.CharField(
        max_length=255, blank=True, default="",
        help_text="Platform-native ID (YouTube video ID, RSS GUID, etc.)",
    )
    metadata = models.JSONField(
        default=dict, blank=True,
        help_text="Source-specific structured data",
    )

    # Relationships
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="children",
        help_text="Thread parent / reply-to",
    )
    participants = models.ManyToManyField(
        "Participant", through="ContentParticipant", blank=True,
    )

    # Processing state (denormalized from jobs)
    processing_status = models.CharField(
        max_length=20, choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
    )

    # Timestamps
    created_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the content was originally created/published",
    )
    ingested_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "content_items"
        ordering = ["-ingested_at"]
        indexes = [
            models.Index(fields=["content_type", "processing_status"]),
            models.Index(fields=["ingested_at"]),
            models.Index(fields=["source", "ingested_at"]),
        ]

    def __str__(self):
        label = self.title or self.source_url or self.content_id
        return f"[{self.content_type}] {label[:80]}"

    @staticmethod
    def compute_content_id(url: str) -> str:
        return compute_content_id(url)


# ── Topic ────────────────────────────────────────────────────────────────────


class Topic(models.Model):
    """
    Cross-source content organization.

    Phase 1: manually assigned via admin.
    Phase 2+: auto-extracted during summarization, used for digest scoping.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, unique=True)
    slug = models.SlugField(max_length=200, unique=True)
    description = models.TextField(blank=True, default="")
    is_user_defined = models.BooleanField(
        default=False,
        help_text="User-created vs auto-extracted",
    )
    content_items = models.ManyToManyField(
        ContentItem, related_name="topics", blank=True,
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="children",
        help_text="Topic hierarchy",
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "topics"
        ordering = ["name"]

    def __str__(self):
        return self.name


# ── Digest ───────────────────────────────────────────────────────────────────


class Digest(models.Model):
    """
    Cross-source insight product — the primary user-facing output.

    "Here's what happened in the last 24h across your sources."

    Phase 1: created manually via admin or API.
    Phase 2+: auto-generated on schedule.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    digest_type = models.CharField(
        max_length=30, choices=DigestType.choices, default=DigestType.CUSTOM,
    )
    title = models.CharField(max_length=500)
    content = models.TextField(help_text="Generated HTML/markdown digest")

    # Scope
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    source = models.ForeignKey(
        Source, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="digests",
        help_text="If scoped to a single source",
    )
    topic = models.ForeignKey(
        Topic, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="digests",
        help_text="If scoped to a single topic",
    )

    # Linked content
    content_items = models.ManyToManyField(
        ContentItem, related_name="digests", blank=True,
    )

    # Generation metadata
    model_name = models.CharField(max_length=200, blank=True, default="")
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "digests"
        ordering = ["-generated_at"]

    def __str__(self):
        return f"[{self.get_digest_type_display()}] {self.title[:80]}"


# ── Notification ─────────────────────────────────────────────────────────────


class Notification(models.Model):
    """
    Proactive delivery of insights to the user.

    Phase 1: created by result consumer and manually via admin.
    Phase 2+: auto-generated by rules/triggers, delivered via email/webhook.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notification_type = models.CharField(
        max_length=30, choices=NotificationType.choices,
    )
    channel = models.CharField(
        max_length=20, choices=NotificationChannel.choices,
        default=NotificationChannel.IN_APP,
    )
    title = models.CharField(max_length=500)
    body = models.TextField(blank=True, default="")

    # References
    content_item = models.ForeignKey(
        ContentItem, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="notifications",
    )
    digest = models.ForeignKey(
        Digest, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="notifications",
    )

    # State
    is_read = models.BooleanField(default=False)
    scheduled_at = models.DateTimeField(
        null=True, blank=True, help_text="For reminders (future delivery)",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["is_read", "-created_at"]),
        ]

    def __str__(self):
        return f"[{self.get_notification_type_display()}] {self.title[:80]}"


# ── Participant ──────────────────────────────────────────────────────────────


class Participant(models.Model):
    """
    A person or entity that appears in content.

    Phase 1: auto-created from diarization speaker labels.
    Phase 3: resolved to real identities across sources.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    external_id = models.CharField(
        max_length=255, blank=True, default="",
        help_text="Platform-specific identifier (email, handle, etc.)",
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "participants"
        ordering = ["name"]

    def __str__(self):
        return self.name


class ContentParticipant(models.Model):
    """Through table for ContentItem <-> Participant with role."""

    class Role(models.TextChoices):
        SPEAKER = "speaker", "Speaker"
        AUTHOR = "author", "Author"
        RECIPIENT = "recipient", "Recipient"
        MENTIONED = "mentioned", "Mentioned"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_item = models.ForeignKey(ContentItem, on_delete=models.CASCADE)
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE)
    role = models.CharField(
        max_length=20, choices=Role.choices, default=Role.SPEAKER,
    )

    class Meta:
        db_table = "content_participants"
        unique_together = [("content_item", "participant", "role")]

    def __str__(self):
        return f"{self.participant.name} ({self.role}) in {self.content_item.content_id}"


# ── ContentRelation ──────────────────────────────────────────────────────────


class ContentRelation(models.Model):
    """
    Typed edge between two ContentItems.

    Phase 1: unpopulated.
    Phase 3: thread linking, cross-references.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="outgoing_relations",
    )
    target = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="incoming_relations",
    )
    relation_type = models.CharField(
        max_length=20, choices=RelationType.choices,
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "content_relations"
        unique_together = [("source", "target", "relation_type")]

    def __str__(self):
        return f"{self.source.content_id} —[{self.relation_type}]→ {self.target.content_id}"


# ── Job ──────────────────────────────────────────────────────────────────────


class Job(models.Model):
    """
    Tracks a single processing stage for a content item.
    Multiple jobs per content item (one per stage).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_item = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="jobs",
    )
    stage = models.CharField(max_length=20, choices=JobStage.choices)
    status = models.CharField(
        max_length=20, choices=JobStatus.choices, default=JobStatus.PENDING,
    )
    worker_id = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Container/host that executed this job",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    metadata = models.JSONField(
        default=dict, blank=True,
        help_text="Stage-specific params (batch_size, model, etc.)",
    )

    class Meta:
        db_table = "jobs"
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["content_item", "stage"], name="unique_job_per_stage",
            ),
        ]
        indexes = [
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.content_item.content_id} / {self.stage} / {self.status}"


# ── Blob ─────────────────────────────────────────────────────────────────────


class Blob(models.Model):
    """
    Reference to a binary object in MinIO.
    One content item may have multiple blobs (source video + extracted audio).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_item = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="blobs",
    )
    blob_type = models.CharField(max_length=30, choices=BlobType.choices)
    bucket = models.CharField(max_length=100)
    storage_key = models.TextField(help_text="MinIO object key")
    size_bytes = models.BigIntegerField(null=True, blank=True)
    content_type = models.CharField(
        max_length=100, blank=True, default="",
        help_text="MIME type",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "blobs"
        indexes = [
            models.Index(fields=["content_item", "blob_type"]),
        ]

    def __str__(self):
        return f"{self.blob_type}: {self.storage_key}"


# ── Transcription ────────────────────────────────────────────────────────────


class Transcription(models.Model):
    """
    Diarized transcription output.
    Stored as JSONB — list of {speaker, text} dicts.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_item = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="transcriptions",
    )
    content = models.JSONField(
        help_text="Diarized conversation: [{speaker, text}, ...]",
    )
    model_name = models.CharField(max_length=100, blank=True, default="")
    language = models.CharField(max_length=10, blank=True, default="")
    speaker_count = models.IntegerField(null=True, blank=True)
    segment_count = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "transcriptions"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Transcription for {self.content_item.content_id}"


# ── Summary ──────────────────────────────────────────────────────────────────


class Summary(models.Model):
    """
    Per-content-item LLM summary.
    Both raw and cleaned output stored on the same row.

    Note: Summary is a per-item output. Digest is a cross-item insight product.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_item = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="summaries",
    )
    model_name = models.CharField(max_length=200)
    context_size = models.IntegerField(null=True, blank=True)
    strategy = models.CharField(
        max_length=30,
        help_text="simple, map_reduce, refine, map_refine",
    )
    raw_content = models.TextField(help_text="Raw LLM output before cleanup")
    cleaned_content = models.TextField(
        blank=True, default="",
        help_text="Post-processed/cleaned output",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Rows are upserted on (content_item, model_name, context_size, strategy)
    # — a re-run with the same knobs rewrites content in place and leaves
    # created_at untouched. updated_at is what tells you the content is fresh.
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "summaries"
        ordering = ["-updated_at"]
        verbose_name_plural = "summaries"
        indexes = [
            models.Index(fields=["content_item", "strategy"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["content_item", "model_name", "context_size", "strategy"],
                name="unique_summary_per_key",
            ),
        ]

    def __str__(self):
        return f"{self.content_item.content_id} / {self.model_name} / {self.strategy}"
