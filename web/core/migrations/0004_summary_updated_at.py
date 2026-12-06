"""
Add Summary.updated_at.

Summaries are upserted on (content_item, model_name, context_size, strategy)
(see 0003's unique_summary_per_key), so a forced re-summarize with the same
knobs rewrites the row in place and created_at keeps the first-write time.
updated_at moves on every write, making a fresh in-place summary visible.

Existing rows are backfilled with their created_at rather than migration
time, so historical rows don't all look freshly written.
"""
import django.utils.timezone
from django.db import migrations, models
from django.db.models import F


def backfill_updated_at(apps, schema_editor):
    Summary = apps.get_model("core", "Summary")
    # QuerySet.update() bypasses auto_now, so the explicit value sticks.
    Summary.objects.update(updated_at=F("created_at"))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_summary_unique_constraint"),
    ]

    operations = [
        migrations.AddField(
            model_name="summary",
            name="updated_at",
            field=models.DateTimeField(
                auto_now=True, default=django.utils.timezone.now,
            ),
            preserve_default=False,
        ),
        migrations.RunPython(backfill_updated_at, migrations.RunPython.noop),
        migrations.AlterModelOptions(
            name="summary",
            options={
                "ordering": ["-updated_at"],
                "verbose_name_plural": "summaries",
            },
        ),
    ]
