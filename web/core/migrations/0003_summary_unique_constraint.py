"""
Enforce one Summary per (content_item, model_name, context_size, strategy).
Dedupe existing duplicates first — keep the most recently created row per key.
"""
from django.db import migrations, models


def dedupe_summaries(apps, schema_editor):
    Summary = apps.get_model("core", "Summary")
    seen: dict[tuple, str] = {}
    stale: list[str] = []
    # Most recent first — keeps the latest created Summary per key
    for summary in Summary.objects.all().order_by("-created_at", "pk"):
        key = (
            summary.content_item_id,
            summary.model_name,
            summary.context_size,
            summary.strategy,
        )
        if key in seen:
            stale.append(summary.pk)
        else:
            seen[key] = summary.pk
    if stale:
        Summary.objects.filter(pk__in=stale).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_job_unique_stage"),
    ]

    operations = [
        migrations.RunPython(dedupe_summaries, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="summary",
            constraint=models.UniqueConstraint(
                fields=("content_item", "model_name", "context_size", "strategy"),
                name="unique_summary_per_key",
            ),
        ),
    ]
