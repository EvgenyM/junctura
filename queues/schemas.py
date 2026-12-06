"""
TypedDict payload schemas shared between worker HTTP bodies and Django
request handlers. They are TypedDicts (not Pydantic) to stay lightweight
on the worker side — pydantic is already a heavy dep on Django's side
and we don't need its validation in workers.
"""
from __future__ import annotations

from typing import TypedDict


class BlobRecord(TypedDict):
    blob_type: str
    bucket: str
    storage_key: str
    size_bytes: int
    content_type: str
