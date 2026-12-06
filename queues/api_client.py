"""
Worker-side HTTP client for the junctura Django API.

One pooled `httpx.Client` per worker, reused across RabbitMQ messages so
TCP/HTTP connections stay warm. Bearer auth + 30s default timeout. Writes
are transactional on the Django side — a 4xx from here means we must not
carry on with the pipeline, so callers should let the exception bubble.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Optional

import httpx


DEFAULT_TIMEOUT = float(os.environ.get("WORKER_API_TIMEOUT", "30.0"))


class ApiClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        base_url = base_url or os.environ.get(
            "API_BASE_URL", "http://junctura-web:8000"
        )
        token = token if token is not None else os.environ.get(
            "WORKER_API_TOKEN", ""
        )
        if timeout is None:
            timeout = DEFAULT_TIMEOUT
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout,
        )

    def close(self) -> None:
        self._client.close()

    # ── Job state ──────────────────────────────────────────────────────────

    def patch_job(
        self,
        content_id: str,
        stage: str,
        status: str,
        *,
        error: Optional[str] = None,
        worker_id: Optional[str] = None,
        started_at: Optional[datetime] = None,
        finished_at: Optional[datetime] = None,
    ) -> dict:
        body: dict[str, Any] = {"status": status}
        if error is not None:
            body["error"] = error
        if worker_id is not None:
            body["worker_id"] = worker_id
        if started_at is not None:
            body["started_at"] = started_at.isoformat()
        if finished_at is not None:
            body["finished_at"] = finished_at.isoformat()
        resp = self._client.patch(
            f"/api/content/{content_id}/jobs/{stage}", json=body,
        )
        resp.raise_for_status()
        return resp.json()

    # ── Blob records ───────────────────────────────────────────────────────

    def post_blobs(self, content_id: str, blobs: list[dict]) -> dict:
        resp = self._client.post(
            f"/api/content/{content_id}/blobs", json={"blobs": blobs},
        )
        resp.raise_for_status()
        return resp.json()

    # ── Transcription ──────────────────────────────────────────────────────

    def post_transcription(self, content_id: str, payload: dict) -> dict:
        resp = self._client.post(
            f"/api/content/{content_id}/transcriptions", json=payload,
        )
        resp.raise_for_status()
        return resp.json()

    # ── Summary ────────────────────────────────────────────────────────────

    def post_summary(self, content_id: str, payload: dict) -> dict:
        resp = self._client.post(
            f"/api/content/{content_id}/summaries", json=payload,
        )
        resp.raise_for_status()
        return resp.json()

    # ── Content read (summarizer) ──────────────────────────────────────────

    def get_content(self, content_id: str) -> dict:
        resp = self._client.get(f"/api/content/{content_id}")
        resp.raise_for_status()
        return resp.json()
