"""Django Ninja API for the junctura awareness platform.

Per-resource routing logic lives in `core.routers.*`; this module is the
single `NinjaAPI` mount point that `web/junctura/urls.py` imports.
"""
from ninja import NinjaAPI

from .routers import content, digests, jobs, notifications, sources, topics

api = NinjaAPI(title="junctura", version="1.0.0")

api.add_router("/sources", sources.router)
api.add_router("/content", content.router)
api.add_router("/topics", topics.router)
api.add_router("/digests", digests.router)
api.add_router("/notifications", notifications.router)
api.add_router("/jobs", jobs.router)


@api.get("/health")
def healthcheck(request):
    from django.db import connection
    try:
        connection.ensure_connection()
        return {"status": "ok"}
    except Exception as e:
        return api.create_response(
            request, {"status": "error", "detail": str(e)}, status=503,
        )
