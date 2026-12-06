"""
Bearer-token auth for worker-facing write endpoints.

Workers send `Authorization: Bearer $WORKER_API_TOKEN`. The token is
compared with `secrets.compare_digest` so a typing/length difference
cannot be exploited as a timing oracle. Never log the header value —
Django's default logging does not, and the LOGGING config in
settings.py keeps it that way.
"""
import secrets as _secrets

from django.conf import settings
from ninja.security import HttpBearer


class WorkerAuth(HttpBearer):
    def authenticate(self, request, token):
        expected = getattr(settings, "WORKER_API_TOKEN", "") or ""
        if not expected:
            return None
        if _secrets.compare_digest(token or "", expected):
            return token
        return None
