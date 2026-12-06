"""
Enforce one Job per (content_item, stage). Dedupe existing duplicates first —
keep the row with the most recent finished_at (falling back to started_at,
falling back to pk) and delete the rest.
"""
from django.db import migrations, models


def dedupe_jobs(apps, schema_editor):
    Job = apps.get_model("core", "Job")
    seen: dict[tuple, str] = {}
    stale: list[str] = []
    # order so the "best" row wins: most recent finished_at first,
    # then started_at, then pk as final tiebreaker
    for job in Job.objects.all().order_by(
        "-finished_at", "-started_at", "pk"
    ):
        key = (job.content_item_id, job.stage)
        if key in seen:
            stale.append(job.pk)
        else:
            seen[key] = job.pk
    if stale:
        Job.objects.filter(pk__in=stale).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(dedupe_jobs, migrations.RunPython.noop),
        migrations.RemoveIndex(
            model_name="job",
            name="jobs_content_bea971_idx",
        ),
        migrations.AddConstraint(
            model_name="job",
            constraint=models.UniqueConstraint(
                fields=("content_item", "stage"),
                name="unique_job_per_stage",
            ),
        ),
    ]
