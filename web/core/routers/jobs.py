"""Jobs — read-only job lookup. Worker patches live under /content."""
from uuid import UUID

from django.shortcuts import get_object_or_404
from ninja import Router

from ..models import Job
from ..pipeline import job_response
from ..schemas import JobResponse

router = Router()


@router.get("/{job_id}", response=JobResponse)
def get_job(request, job_id: UUID):
    j = get_object_or_404(Job, id=job_id)
    return job_response(j)
