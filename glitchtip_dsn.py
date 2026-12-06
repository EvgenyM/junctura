"""Resolve the GlitchTip DSN from env or a bootstrap-written file.

Precedence:
  1. ``GLITCHTIP_DSN`` env var (explicit override; what existing setups use).
  2. File at ``GLITCHTIP_DSN_FILE`` (written by ``glitchtip-bootstrap``
     into a shared Docker volume mounted RO into workers + Django).

Imported by the three worker queue handlers and Django settings so the
file/env contract has one source of truth. Baked into each image via
Dockerfile COPYs.
"""
from __future__ import annotations

import os
from pathlib import Path


def resolve_glitchtip_dsn() -> str | None:
    if dsn := os.environ.get("GLITCHTIP_DSN"):
        return dsn
    path = os.environ.get("GLITCHTIP_DSN_FILE")
    if not path:
        return None
    try:
        text = Path(path).read_text().strip()
    except OSError:
        return None
    return text or None
