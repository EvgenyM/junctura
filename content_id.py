"""Shared content_id derivation: md5(source_url).

Imported by both the Django service (`web/core/models.py`,
`web/core/api.py`) and the queue workers (`queues/queue_handler.py`)
so both sides compute the same identifier without Django as a worker
dependency. Baked into each image via Dockerfile COPYs.
"""
from __future__ import annotations

import hashlib


def compute_content_id(source_url: str) -> str:
    return hashlib.md5(source_url.encode("utf-8")).hexdigest()
